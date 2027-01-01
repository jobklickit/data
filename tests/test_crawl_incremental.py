"""Incremental crawl decisions across separate sessions, without network access."""

from datetime import UTC, datetime, timedelta
from unittest.mock import Mock

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from jobsearch import cli, config
from jobsearch.db.models import Company, CrawlRun, RegistryImport, VendorCheck
from jobsearch.ingestion.crawl import board_query, crawlable
from jobsearch.ingestion.store import persist
from jobsearch.sources import commoncrawl
from jobsearch.sources.base import CrawlResult


@pytest.fixture
def database(monkeypatch):
    engine = create_engine("sqlite://")
    with engine.begin() as conn:
        # SQLite autoincrements INTEGER primary keys only.
        conn.exec_driver_sql(
            "CREATE TABLE companies(id INTEGER PRIMARY KEY, board_url TEXT UNIQUE, "
            "name TEXT, ats_type TEXT, discovery_source TEXT, enabled BOOLEAN DEFAULT true, "
            "last_crawl_status TEXT, last_crawled_at DATETIME, unchanged_crawls INTEGER DEFAULT 0, "
            "empty_discoveries INTEGER DEFAULT 0)"
        )
        RegistryImport.__table__.create(conn)
        VendorCheck.__table__.create(conn)
    sessions = sessionmaker(engine)
    monkeypatch.setattr(cli, "session", sessions.begin)
    yield sessions
    engine.dispose()


def test_seed_cache_skips_yaml_and_invalidates_on_inputs_or_missing_rows(
    database, tmp_path, monkeypatch
):
    path, excluded = tmp_path / "boards.yaml", tmp_path / "excluded.txt"
    path.write_text(
        "boards:\n- {name: X, ats_type: generic, board_url: 'https://x.de/jobs', "
        "discovery_source: test}\n"
    )
    load = Mock(wraps=cli.yaml.load)
    monkeypatch.setattr(cli.yaml, "load", load)

    def sync():
        return cli.seed(path, excluded, use_cache=True)

    assert sync()["added"] == 1
    assert sync()["cached"]
    assert load.call_count == 1
    path.write_text(path.read_text().replace("name: X", "name: Updated"))
    assert not sync()["cached"]
    excluded.write_text("# new rules\n")
    assert not sync()["cached"]
    with database.begin() as db:
        db.delete(db.get(Company, 1))
    assert sync()["added"] == 1
    assert not cli.seed(path, excluded)["cached"]


def test_vendor_cache_retries_failures_and_expires(database, monkeypatch):
    monkeypatch.setattr(
        config, "settings", lambda: config.Settings(_env_file=None, crawl_vendor_cache_hours=168)
    )
    with database.begin() as db:
        for host in ["one", "two", "three"]:
            db.add(
                Company(
                    name=host,
                    ats_type="generic",
                    board_url=f"https://{host}.example/jobs",
                    discovery_source="test",
                    unchanged_crawls=5,
                )
            )

    def resolve(host):
        if host == "two.example":
            raise OSError("temporary DNS failure")
        if host == "three.example":
            return "recruitee", "https://three.example/api/offers/"
        return None

    lookup = Mock(side_effect=resolve)
    monkeypatch.setattr(commoncrawl, "vendor_feed", lookup)
    assert cli.retype() == {"generic": 3, "retyped": 1, "failed_dns": 1}
    with database.begin() as db:
        assert db.get(Company, 3).unchanged_crawls == 0
        assert list(db.scalars(select(VendorCheck.host))) == ["one.example"]
    lookup.reset_mock()
    cli.retype()
    lookup.assert_called_once_with("two.example")
    with database.begin() as db:
        db.get(VendorCheck, "one.example").checked_at = datetime.now(UTC) - timedelta(days=8)
    lookup.reset_mock()
    cli.retype()
    assert lookup.call_count == 2
    monkeypatch.setitem(commoncrawl.CNAME_FEEDS, ".example", ("test", "/feed"))
    lookup.reset_mock()
    cli.retype()
    assert lookup.call_count == 2


def test_stable_schedule_preserves_new_boards_and_honors_cap(database):
    with database.begin() as db:
        sql = db.connection().exec_driver_sql
        sql("CREATE TABLE job_sources(company_id INTEGER, job_id INTEGER, closed_at DATETIME)")
        sql("CREATE TABLE job_locations(job_id INTEGER, country TEXT)")
        now = datetime.now(UTC)
        for i, (streak, hours) in enumerate(
            [(0, 0), (1, 2), (2, 19), (2, 21), (5, 26), (5, 73)], 1
        ):
            db.add(
                Company(
                    id=i,
                    name=str(i),
                    board_url=f"https://{i}.example",
                    ats_type="generic",
                    discovery_source="test",
                    last_crawl_status="success" if i > 1 else None,
                    last_crawled_at=now - timedelta(hours=hours) if i > 1 else None,
                    unchanged_crawls=streak,
                )
            )
            sql("INSERT INTO job_sources VALUES (?, ?, NULL)", (i, i))

        def ready(cap):
            return set(db.scalars(select(Company.id).where(crawlable(cap))))

        assert ready(72) == {1, 2, 4, 6}
        assert ready(24) == {1, 2, 4, 5, 6}
        assert ready(0) == {1, 2, 3, 4, 5, 6}


def test_complete_304_counts_but_partial_or_warning_resets_streak():
    db = Mock()
    db.scalars.return_value = []
    db.scalar.return_value = 1
    board = Company(id=1, name="A", unchanged_crawls=1)
    run = CrawlRun(id=1, company_id=1, scope="https://a.example")
    persist(db, board, run, CrawlResult([], complete=True, unchanged=True))
    assert board.unchanged_crawls == 2
    persist(db, board, run, CrawlResult([], complete=False))
    assert board.unchanged_crawls == 0
    board.unchanged_crawls = 5
    persist(db, board, run, CrawlResult([], complete=True, warnings=["truncated"]))
    assert board.unchanged_crawls == 0


def test_empty_backoff_priorities_and_full_discovery_rechecks(database):
    with database.begin() as db:
        sql = db.connection().exec_driver_sql
        sql("CREATE TABLE job_sources(company_id INTEGER, job_id INTEGER, closed_at DATETIME)")
        sql("CREATE TABLE job_locations(job_id INTEGER, country TEXT)")
        now = datetime.now(UTC)
        # 6 once yielded a posting. 7 is overdue. 8 has never been visited.
        for i, (streak, days) in enumerate(
            [(1, 8), (2, 9), (2, 15), (3, 16), (4, 20), (4, 9), (4, 36), (0, 0), (4, 29)], 1
        ):
            db.add(
                Company(
                    id=i,
                    name=str(i),
                    board_url=f"https://{i}.example",
                    ats_type="generic",
                    discovery_source="test",
                    empty_discoveries=streak,
                    last_crawled_at=now - timedelta(days=days) if days else None,
                    last_crawl_status="partial" if days else None,
                )
            )
        sql("INSERT INTO job_sources VALUES (6, 1, '2026-01-01')")
        rows = db.execute(board_query(72, 28)).all()
        assert [row.id for row in rows] == [8, 7, 6, 9, 4, 3, 1]
        assert {row.id for row in rows if row.light_discovery} == {3, 7, 9}
        rows = db.execute(board_query(72, 7)).all()
        assert len(rows) == 9
        assert not any(row.light_discovery for row in rows)


@pytest.mark.parametrize(
    "warning",
    [
        "resource_unavailable",
        "robots_disallowed",
        "structured_data_invalid",
        "discovery_page_budget",
        "discovery_depth_budget",
    ],
)
def test_only_clean_empty_generic_passes_extend_backoff(warning):
    db = Mock()
    db.scalars.return_value = []
    board = Company(id=1, name="A", ats_type="generic")
    run = CrawlRun(id=1, company_id=1, scope="https://a.example")
    result = CrawlResult(
        [], complete=False, warnings=["generic_partial_discovery", "structured_data_incomplete"]
    )
    for _ in range(2):
        persist(db, board, run, result)
    assert board.empty_discoveries == 2
    result.warnings.append(warning)
    persist(db, board, run, result)
    assert board.empty_discoveries == 0


def test_generated_registry_batches_and_custom_yaml_preserve_rows():
    header = b"# Generated by `make sources`\n# Source list\nboards:\n"
    generated = b"".join(f"- {{name: 'Job {i}'}}\n".encode() for i in range(1001))
    assert list(cli.registry_rows(header + generated)) == [
        {"name": f"Job {i}"} for i in range(1001)
    ]
    custom = b"- name: |\n    Multiple\n    lines\n"
    assert list(cli.registry_rows(header + custom)) == [{"name": "Multiple\nlines\n"}]
