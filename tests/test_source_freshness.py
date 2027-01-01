"""Regression checks for partial crawls, scoped freshness and JSON-safe salaries."""

import asyncio
import json
from contextlib import contextmanager
from datetime import UTC, datetime
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import uuid4

import httpx
import pytest
from sqlalchemy import Select, Update, create_engine
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Session

from jobsearch.db.models import Company, CrawlRun, Job, JobSource
from jobsearch.ingestion.normalize import normalize, unfilled_open_application, unwanted
from jobsearch.ingestion.store import expire_stored_sources, persist, refresh_canonical
from jobsearch.sources.base import CrawlResult, Location, SourceJob


def employer():
    return Company(
        id=7,
        name="Beispiel GmbH",
        ats_type="generic",
        board_url="https://careers.example.org/jobs",
        discovery_source="test",
    )


def salary_posting():
    return SourceJob(
        "42",
        "Ausbildung Fachinformatik",
        "Beispiel GmbH",
        "Netzwerke einrichten und Geräte warten.",
        "https://careers.example.org/jobs/42",
        locations=[Location("Berlin", country="DE")],
        posted_at=datetime(2026, 10, 20, tzinfo=UTC),
        salary_min=Decimal("1150.25"),
        salary_max=Decimal("1450.75"),
        salary_currency="EUR",
        salary_period="month",
    )


def test_salary_snapshot_is_json_safe_without_losing_decimal_amounts():
    normalized = normalize(salary_posting(), "generic", [Location("Berlin", country="DE")])
    restored = json.loads(json.dumps(normalized.snapshot()))
    assert normalized.fields["salary_min"] == Decimal("1150.25")
    assert restored["fields"]["salary_min"] == "1150.25"
    assert restored["fields"]["salary_max"] == "1450.75"
    assert restored["fields"]["salary_period"] == "month"


def test_surviving_source_keeps_job_open_and_restores_money_from_json_snapshot():
    normalized = normalize(salary_posting(), "generic", [Location("Berlin", country="DE")])
    job = Job(id=uuid4(), **normalized.fields)
    job.salary_min = job.salary_max = None
    job.closed_at = datetime.now(UTC)
    surviving = JobSource(
        company_id=8,
        source_job_id="42",
        job_id=job.id,
        canonical_url=normalized.fields["canonical_url"],
        snapshot=json.loads(json.dumps(normalized.snapshot())),
        last_seen_at=datetime.now(UTC),
        closed_at=None,
    )
    db = Mock(spec=Session)
    # The job, then the jobs whose rule observations already match this content version.
    db.scalars.side_effect = [[job], [job.id]]
    db.execute.side_effect = lambda statement: (
        [(surviving, "generic")] if isinstance(statement, Select) else Mock()
    )

    refresh_canonical(db, [job.id])

    assert job.closed_at is None
    assert job.canonical_url == surviving.canonical_url
    assert isinstance(job.salary_min, Decimal) and job.salary_min == Decimal("1150.25")
    assert isinstance(job.salary_max, Decimal) and job.salary_max == Decimal("1450.75")
    membership_query = db.execute.call_args_list[0].args[0]
    sql = str(membership_query.compile(dialect=postgresql.dialect()))
    assert "job_sources.closed_at IS NULL" in sql


def test_explicit_expiration_during_partial_crawl_is_scoped_to_board_and_source_id():
    company = employer()
    run = CrawlRun(id=11, company_id=company.id, scope=company.board_url)
    db = Mock(spec=Session)
    db.scalars.return_value = []

    persist(db, company, run, CrawlResult([], complete=False, closed_source_ids=["expired"]))

    source_updates = [
        call.args[0]
        for call in db.execute.call_args_list + db.scalars.call_args_list
        if isinstance(call.args[0], Update) and call.args[0].table.name == "job_sources"
    ]
    assert len(source_updates) == 1
    compiled = source_updates[0].compile(dialect=postgresql.dialect())
    sql = str(compiled)
    assert "job_sources.company_id =" in sql
    assert "job_sources.source_job_id IN" in sql
    assert company.id in compiled.params.values()
    assert ["expired"] in compiled.params.values()
    assert run.complete is False


TEMPLATE = "<h2>Das gibt es zu tun</h2>Text<h2>Das bringst du mit</h2>Text<h2>Recruiter</h2>Text"


@pytest.mark.parametrize(
    "title,description,unfilled",
    [
        ("#Content Initiativbewerbungen", TEMPLATE, True),
        ("Initiative application (Full time)", "Lorem ipsum dolor sit amet. " * 20, True),
        ("Freelance Pool", ".", True),
        ("Initiativbewerbung (m/w/d)", "Wir freuen uns auf deine Bewerbung. " * 20, False),
        ("Praktikant HR-Business Partnering (m/w/d)", "", False),
        ("Redakteur (m/w/d)", TEMPLATE, False),
        ("Manager Initiativen", "", False),
    ],
)
def test_only_unfilled_open_applications_are_recognized(title, description, unfilled):
    job = SourceJob("1", title, "Beispiel AG", description, "https://jobs.example.com/1")
    fields = normalize(job, "personio", []).fields
    assert unfilled_open_application(fields["title"], fields["description_text"]) is unfilled


@pytest.mark.parametrize(
    "description,dropped",
    [
        ("Lorem ipsum dolor sit amet, consetetur sadipscing elitr. " * 20, True),  # Personio sample
        ("Kunden beraten und Angebote schreiben.\nLorem ipsum dolor sit amet.", False),
        ("", False),
    ],
)
def test_an_ad_of_dummy_text_is_no_vacancy(description, dropped):
    assert unwanted("SEO Marketing Manager", description, placed=True) is dropped


SWEDISH = (
    "Vill du kombinera försäljning och projektledning i en roll som är viktig för oss? "
    "Vi söker dig som vill arbeta med våra kunder och har erfarenhet av att leda projekt."
)
GERMAN = (
    "Wir suchen für die Station eine Pflegekraft und freuen uns auf Ihre Bewerbung. "
    "Schwedisch ist von Vorteil, denn wir arbeiten mit der Klinik in Karlskrona zusammen."
)


@pytest.mark.parametrize(
    "description,placed,dropped",
    [
        (SWEDISH, False, True),
        (SWEDISH, True, False),  # A stated workplace decides, not the language.
        (GERMAN, False, False),
        ("We are looking for an engineer to join our team and work with you. " * 3, False, False),
        ("Schweißer (m/w/d) Dreher (m/w/d) Fräser (m/w/d) Maler (m/w/d) " * 3, False, False),
        ("", False, False),
    ],
)
def test_foreign_language_drops_an_ad_only_without_a_workplace(description, placed, dropped):
    assert unwanted("Projektledare", description, placed=placed) is dropped


JAPANESE = (
    "学生や卒業生の就業機会を検索 求人情報を取得する 世界最大の課題の 1 つに挑戦 Siemens Energy"
)


def test_a_text_in_another_script_is_foreign():
    assert unwanted("学生 | Siemens Energy - Careers Marketplace", JAPANESE, placed=False)
    assert not unwanted("Dolmetscher Japanisch (日本語)", GERMAN, placed=False)


@pytest.mark.parametrize(
    "title,utility",
    [
        ("Register | Kienbaum", True),
        ("Registering to", True),
        ("Job Alert!", True),
        ("Kontakt - hannover.de", True),
        ("Making sure you're not a bot!", True),
        ("Registered Nurse | Night shift", False),
        ("Register your interest – locum veterinary surgeon", False),
        ("Datenschutzbeauftragter (m/w/d)", False),
        ("Kontaktlinsenspezialist - Optik", False),
    ],
)
def test_account_and_legal_pages_are_no_jobs_even_with_an_address(title, utility):
    assert unwanted(title, GERMAN, placed=True) is utility


def test_unfilled_open_application_is_not_stored_and_closes_its_copy():
    company = employer()
    run = CrawlRun(id=11, company_id=company.id, scope=company.board_url)
    db = Mock(spec=Session)
    db.scalars.return_value = []
    job = SourceJob(
        "510164",
        "#Content Initiativbewerbungen",
        "]init[ AG",
        TEMPLATE,
        "https://init-ag.jobs.personio.com/job/510164",
    )

    summary = persist(db, company, run, CrawlResult([job], complete=False))

    assert summary["seen"] == 1 and summary["accepted"] == 0
    db.add.assert_not_called()
    closing = [
        call.args[0].compile(dialect=postgresql.dialect()).params.values()
        for call in db.scalars.call_args_list
        if isinstance(call.args[0], Update)
    ]
    assert len(closing) == 1 and ["510164"] in closing[0]


def test_unchanged_board_requires_a_complete_snapshot_of_the_same_scope():
    company = employer()
    run = CrawlRun(id=11, company_id=company.id, scope=company.board_url)
    db = Mock(spec=Session)
    db.scalar.side_effect = [True, 0]
    db.scalars.return_value = []

    persist(db, company, run, CrawlResult([], complete=True, unchanged=True))

    snapshot_query = db.scalar.call_args_list[0].args[0]
    compiled = snapshot_query.compile(dialect=postgresql.dialect())
    assert "crawl_runs.scope =" in str(compiled)
    assert company.board_url in compiled.params.values()


def test_already_closed_job_retains_its_original_closure_time():
    original = datetime(2026, 10, 1, tzinfo=UTC)
    job = Job(id=uuid4(), closed_at=original)
    db = Mock(spec=Session)
    db.scalars.return_value = [job]
    db.execute.return_value = []

    refresh_canonical(db, [job.id])

    assert job.closed_at == original


def test_stored_expiration_closes_only_due_sources_and_keeps_a_surviving_canonical():
    normalized = normalize(salary_posting(), "generic", [Location("Berlin", country="DE")])
    jobs = {uuid4(): Job(**normalized.fields), uuid4(): Job(**normalized.fields)}
    for job_id, job in jobs.items():
        job.id = job_id
    sole_id, shared_id = jobs

    def source(company, job_id, expiry):
        snapshot = normalized.snapshot()
        snapshot["valid_through"] = expiry
        return JobSource(
            company_id=company,
            source_job_id=str(company),
            job_id=job_id,
            snapshot=snapshot,
            canonical_url=normalized.fields["canonical_url"],
            last_seen_at=datetime.now(UTC),
            closed_at=None,
        )

    sources = [
        source(7, sole_id, "2000-01-01T00:00:00+00:00"),
        source(8, shared_id, "2000-01-01T00:00:00+00:00"),
        source(9, shared_id, "2999-01-01T00:00:00+00:00"),
        source(10, shared_id, "unparseable legacy date"),
    ]
    db = Mock(spec=Session)

    def scalars(statement):
        if isinstance(statement, Update):
            if "companies.enabled" in str(statement):
                return Mock(**{"all.return_value": []})
            assert "job_sources.valid_through <=" in str(statement)
            for source in sources[:2]:
                source.closed_at = datetime.now(UTC)
            return Mock(**{"all.return_value": [sole_id, shared_id]})
        return jobs.values() if statement.column_descriptions[0]["expr"] is Job else jobs

    db.scalars.side_effect = scalars

    def execute(statement):
        if not isinstance(statement, Select):
            return Mock()
        return [(s, "generic") for s in sources if s.closed_at is None]

    db.execute.side_effect = execute
    assert expire_stored_sources(db) == 2
    assert all(s.closed_at is not None for s in sources[:2])
    assert all(s.closed_at is None for s in sources[2:])
    assert jobs[sole_id].closed_at is not None
    assert jobs[shared_id].closed_at is None
    assert jobs[shared_id].canonical_url == sources[2].canonical_url


def test_deadline_sweep_uses_indexed_column_and_preserves_old_closures(monkeypatch):
    from jobsearch.ingestion import store

    engine = create_engine("sqlite://")
    refreshed = set()
    monkeypatch.setattr(store, "refresh_canonical", lambda db, jobs: refreshed.update(jobs))
    now = datetime(2026, 12, 17, tzinfo=UTC)
    with Session(engine) as db:
        sql = db.connection().exec_driver_sql
        sql("CREATE TABLE companies(id INTEGER PRIMARY KEY, enabled BOOLEAN)")
        sql(
            "CREATE TABLE job_sources(company_id INTEGER, source_job_id TEXT, job_id TEXT, "
            "valid_through DATETIME, closed_at DATETIME, PRIMARY KEY(company_id, source_job_id))"
        )
        due = "2026-12-17 00:00:00.000000"
        future = "2026-12-17 01:00:00.000000"
        rows = [(i, "same", uuid4().hex, due, None) for i in range(501)]
        expected = {row[2] for row in rows}
        rows.extend(
            [
                (0, "other", uuid4().hex, future, None),
                (502, "same", uuid4().hex, None, None),
                (503, "same", uuid4().hex, due, "2025-01-01"),
            ]
        )
        sql("INSERT INTO job_sources VALUES (?, ?, ?, ?, ?)", rows)
        assert store.expire_stored_sources(db, now=now) == 501
        assert {job.hex for job in refreshed} == expected
        assert sql("SELECT count(*) FROM job_sources WHERE closed_at IS NULL").scalar() == 2
        assert (
            sql("SELECT closed_at FROM job_sources WHERE company_id=503").scalar() == "2025-01-01"
        )
        assert store.expire_stored_sources(db, now=now) == 0


def test_cached_validators_only_send_available_headers(monkeypatch):
    from jobsearch.ingestion import crawl as module

    @contextmanager
    def database():
        db = Mock(spec=Session)
        db.execute.return_value = iter(
            [
                ("https://a.example", "tag", None),
                ("https://b.example", None, "date"),
                ("https://c.example", "tag", "date"),
            ]
        )
        yield db

    monkeypatch.setattr(module, "session", database)
    cache = module.Validators()
    assert cache.load("https://a.example") == {"If-None-Match": "tag"}
    assert cache.load("https://b.example") == {"If-Modified-Since": "date"}
    assert cache.load("https://c.example") == {"If-None-Match": "tag", "If-Modified-Since": "date"}
    assert cache.load("https://unknown.example") == {}


def test_offline_expiry_is_committed_before_source_http_client_creation(monkeypatch):
    from jobsearch.ingestion import crawl as module

    events = []
    db = Mock(spec=Session)
    db.execute.return_value = []

    @contextmanager
    def database():
        yield db
        events.append("committed")

    class Unavailable(Exception):
        pass

    def unavailable_client(*args, **kwargs):
        events.append("HTTP client")
        raise Unavailable

    monkeypatch.setattr(module, "session", database)
    monkeypatch.setattr(
        module,
        "settings",
        lambda: SimpleNamespace(
            crawl_empty_max_days=28, crawl_stable_max_hours=72, crawl_db_concurrency=1
        ),
    )
    monkeypatch.setattr(module, "expire_stored_sources", lambda db: events.append("expiry") or 0)
    monkeypatch.setattr(module, "PoliteClient", unavailable_client)
    with pytest.raises(Unavailable):
        asyncio.run(module.crawl_all())
    assert events == ["expiry", "committed", "committed", "HTTP client"]


def test_discovered_site_naming_many_employers_is_disabled_as_aggregator(monkeypatch):
    from jobsearch.ingestion import crawl as module

    board = SimpleNamespace(
        ats_type="generic", discovery_source="wdc:2024-12", enabled=True, last_crawl_status=None
    )
    run = SimpleNamespace(id=1, status="running")
    db = Mock(spec=Session)
    db.execute.return_value.all.return_value = []
    db.scalars.return_value = []  # Open source memberships closed with the board.
    db.get.side_effect = lambda model, _: board if model is Company else run

    @contextmanager
    def database():
        yield db

    jobs = [
        SourceJob(str(n), "Pflegekraft", f"Arbeitgeber {n}", "Text", f"https://x.de/{n}")
        for n in range(module.MAX_EMPLOYERS + 1)
    ]

    class Board:
        async def crawl(self, fetcher, url, company):
            return CrawlResult(jobs, complete=False)

    monkeypatch.setattr(module, "session", database)
    monkeypatch.setattr(module, "Generic", Board)
    monkeypatch.setattr(module, "persist", lambda *args: pytest.fail("aggregator persisted"))
    client = SimpleNamespace(begin_task=lambda: {})
    company = SimpleNamespace(id=1, name="x.de", ats_type="generic", board_url="https://x.de/")
    summary = asyncio.run(module.crawl_board(client, SimpleNamespace(), 1, 1, company))
    assert summary["status"] == "aggregator"
    assert (board.enabled, board.last_crawl_status) == (False, "aggregator")
    assert "UPDATE job_sources SET closed_at" in str(db.scalars.call_args.args[0])


def test_sweep_closes_open_sources_of_disabled_boards(monkeypatch):
    from jobsearch.ingestion import store

    job_id = uuid4()
    db = Mock(spec=Session)
    db.scalars.side_effect = [
        Mock(**{"all.return_value": [job_id]}),
        Mock(**{"all.return_value": []}),
    ]
    refreshed = []
    monkeypatch.setattr(store, "refresh_canonical", lambda db, jobs: refreshed.extend(jobs))
    assert store.expire_stored_sources(db) == 1
    sweep = str(db.scalars.call_args_list[0].args[0].compile(dialect=postgresql.dialect()))
    assert sweep.startswith("UPDATE job_sources SET closed_at")
    assert "companies.enabled IS false" in sweep
    assert refreshed == [job_id]


def test_excluded_boards_and_sites_leave_the_registry_and_are_disabled(monkeypatch, tmp_path):
    """Jobgether reposts other employers' jobs; Svetness floods with near-identical postings.
    Discovery found both; data/exclusions.txt keeps them out, and whole sites by their host."""
    from pathlib import Path
    from unittest.mock import MagicMock

    import yaml
    from sqlalchemy.dialects import postgresql

    from jobsearch import cli

    data = Path(__file__).parents[1] / "data"
    boards, sites = cli.exclusions(data / "exclusions.txt")
    assert {
        "https://api.lever.co/v0/postings/jobgether?mode=json",
        "https://boards-api.greenhouse.io/v1/boards/svetness/jobs?content=true",
    } <= boards
    assert {"derjobmarkt.de", "flagma.ch"} <= set(sites)
    assert cli.excluded("https://jobs.derjobmarkt.de/x", boards, sites)
    assert not cli.excluded("https://notderjobmarkt.de/", boards, sites)
    registry = yaml.load((data / "sources.yaml").read_text(), Loader=yaml.CSafeLoader)["boards"]
    assert not [row for row in registry if cli.excluded(row["board_url"], boards, sites)]

    db = MagicMock()
    db.scalars.return_value = []
    monkeypatch.setattr(cli, "session", lambda: MagicMock(__enter__=lambda _: db))
    sample = tmp_path / "sources.yaml"
    sample.write_text(yaml.safe_dump({"boards": []}))
    cli.seed(sample, data / "exclusions.txt")
    disable = db.execute.call_args.args[0].compile(
        dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}
    )
    assert str(disable).startswith("UPDATE companies SET enabled=false WHERE companies.enabled")
    assert "postings/jobgether" in str(disable) and "flagma\\.ch" in str(disable)


def test_board_is_disabled_only_after_a_second_consecutive_404(monkeypatch):
    import httpx

    from jobsearch.ingestion import crawl as module

    board = SimpleNamespace(enabled=True, last_crawl_status=None)
    run = SimpleNamespace(id=1, status="running")
    db = Mock(spec=Session)
    db.scalars.return_value = []
    db.get.side_effect = lambda model, _: board if model is Company else run

    @contextmanager
    def database():
        yield db

    class Removed:
        async def crawl(self, fetcher, url, company):
            request = httpx.Request("GET", url)
            raise httpx.HTTPStatusError("x", request=request, response=httpx.Response(404))

    monkeypatch.setattr(module, "session", database)
    monkeypatch.setattr(module, "Greenhouse", Removed)
    client = SimpleNamespace(begin_task=lambda: {})
    company = SimpleNamespace(id=1, name="g", ats_type="greenhouse", board_url="https://g.io/")
    asyncio.run(module.crawl_board(client, SimpleNamespace(), 1, 1, company))
    assert (board.enabled, board.last_crawl_status) == (True, "gone")
    asyncio.run(module.crawl_board(client, SimpleNamespace(), 1, 1, company))
    assert (board.enabled, board.last_crawl_status) == (False, "gone")


def test_a_preview_keeps_what_an_adapter_read_when_the_time_runs_out(monkeypatch):
    from jobsearch.ingestion import crawl as module

    class Client:
        def __init__(self, config):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            pass

        def begin_task(self):
            pass

        async def get_unconditional(self, url, **options):
            if url.endswith("/test"):
                items = [{"id": n, "idParam": f"{n}-job"} for n in (1, 2)]
                body = {"pageData": {"jobs": {"items": items, "pagination": {"pageCount": 1}}}}
                text = f'<script id="island-page-data">{json.dumps(body)}</script>'
            else:
                await asyncio.sleep(0.2)  # Longer than the preview lasts.
                text = (
                    '<script type="application/ld+json">{"@type": "JobPosting", "title": "Dev",'
                    ' "description": "Aufgaben"}</script>'
                )
            return httpx.Response(200, text=text, request=httpx.Request("GET", url))

    monkeypatch.setattr(module, "PoliteClient", Client)
    monkeypatch.setattr(module.Preview, "seconds", 0.1)
    jobs, cut = asyncio.run(module.preview("join", "https://join.com/companies/test", "x"))
    assert [job.title for job in jobs] == ["Dev"] and cut


def test_a_board_that_never_ends_fails_instead_of_holding_up_the_crawl(monkeypatch):
    from jobsearch.ingestion import crawl as module

    board = SimpleNamespace(
        ats_type="lever", discovery_source="commoncrawl", enabled=True, last_crawl_status=None
    )
    run = SimpleNamespace(id=1, status="running")
    db = Mock(spec=Session)
    db.get.side_effect = lambda model, _: board if model is Company else run

    @contextmanager
    def database():
        yield db

    class Endless:
        async def crawl(self, *args):
            await asyncio.Event().wait()

    monkeypatch.setattr(module, "session", database)
    monkeypatch.setattr(module, "Lever", Endless)
    monkeypatch.setattr(module, "BOARD_LIMIT", 0.01)
    client = SimpleNamespace(begin_task=dict, sitemaps=None)
    company = SimpleNamespace(id=1, name="x", ats_type="lever", board_url="https://x.example.org/")
    summary = asyncio.run(module.crawl_board(client, SimpleNamespace(), 1, 1, company))
    assert summary["status"] == run.status == "failed"
    assert board.last_crawl_status == "failed:TimeoutError" and board.enabled


def test_a_registered_board_later_blocked_is_disabled_without_a_request(monkeypatch):
    from jobsearch.ingestion import crawl as module

    board = SimpleNamespace(
        ats_type="generic", discovery_source="commoncrawl", enabled=True, last_crawl_status=None
    )
    run = SimpleNamespace(id=1, status="running")
    db = Mock(spec=Session)
    db.scalars.return_value = []
    db.get.side_effect = lambda model, _: board if model is Company else run

    @contextmanager
    def database():
        yield db

    monkeypatch.setattr(module, "session", database)
    monkeypatch.setattr(module, "Generic", lambda: pytest.fail("a blocked board was requested"))
    company = SimpleNamespace(
        id=1,
        name="jobs.volksstimme.de",
        ats_type="generic",
        board_url="https://jobs.volksstimme.de/",
    )
    summary = asyncio.run(module.crawl_board(SimpleNamespace(), SimpleNamespace(), 1, 1, company))
    assert summary["status"] == "aggregator" and board.enabled is False
    assert "UPDATE job_sources SET closed_at" in str(db.scalars.call_args.args[0])


def test_a_discovered_site_with_an_employer_index_is_a_job_market(monkeypatch):
    from jobsearch.ingestion import crawl as module

    def run(discovery_source):
        board = SimpleNamespace(
            ats_type="generic", discovery_source=discovery_source, enabled=True, name="x"
        )
        db = Mock(spec=Session)
        db.get.side_effect = lambda model, _: board if model is Company else SimpleNamespace()

        @contextmanager
        def database():
            yield db

        monkeypatch.setattr(module, "session", database)
        monkeypatch.setattr(module, "persist", lambda *args: {"stored": True})
        job = SourceJob("1", "Pflegekraft (m/w/d)", "jobs.rnz.de", "Text", "https://x.de/1")
        result = CrawlResult([job], complete=False, warnings=[module.EMPLOYER_INDEX_WARNING])
        return module.store(SimpleNamespace(id=1), 1, result, {})

    with pytest.raises(module.Aggregator):
        run("commoncrawl:CC-MAIN-2026-43")
    assert run("companies.yaml") == {"stored": True}  # a curated board is never judged


def test_validator_query_skips_empty_rows_without_losing_either_header(monkeypatch):
    from sqlalchemy.orm import sessionmaker

    from jobsearch.db.models import HttpResource
    from jobsearch.ingestion import crawl

    engine = create_engine("sqlite://")
    HttpResource.metadata.tables["http_resources"].create(engine)
    sessions = sessionmaker(engine)
    with sessions.begin() as db:
        db.add_all(
            [
                HttpResource(url="cleared", etag=None, last_modified=None),
                HttpResource(url="blank", etag="", last_modified=None),
                HttpResource(url="etag", etag="abc", last_modified=None),
                HttpResource(url="modified", etag="", last_modified="Mon"),
                HttpResource(url="both", etag="xyz", last_modified="Tue"),
            ]
        )
    monkeypatch.setattr(crawl, "session", sessions.begin)
    cache = crawl.Validators()
    assert set(cache.rows) == {"etag", "modified", "both"}
    assert cache.load("cleared") == cache.load("blank") == {}
    assert cache.load("etag") == {"If-None-Match": "abc"}
    assert cache.load("modified") == {"If-Modified-Since": "Mon"}
    assert cache.load("both") == {"If-None-Match": "xyz", "If-Modified-Since": "Tue"}
