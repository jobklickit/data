"""Opt-in PostgreSQL/pgvector tests. Only a fresh random schema is created and dropped."""

import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, select, text, update
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session
from sqlalchemy.schema import CreateSchema, DropSchema

from jobsearch.config import settings
from jobsearch.db.models import (
    Base,
    Company,
    CrawlRun,
    EmbeddingModel,
    Job,
    JobEmbedding,
    JobLocation,
    JobSource,
    Place,
)
from jobsearch.ingestion import store
from jobsearch.ingestion.normalize import normalize
from jobsearch.ingestion.store import persist, refresh_canonical
from jobsearch.search import SearchFilters, search, stop_words
from jobsearch.sources.base import CrawlResult, Location, SourceJob
from jobsearch.stats import index_summary

pytestmark = pytest.mark.integration


@pytest.fixture
def db():
    url = os.getenv("TEST_DATABASE_URL")
    if not url:
        pytest.skip("Set TEST_DATABASE_URL to enable PostgreSQL/pgvector integration tests")
    parsed = make_url(url)
    if parsed.get_backend_name() != "postgresql":
        pytest.fail("TEST_DATABASE_URL must point to PostgreSQL with pgvector installed")
    engine = create_engine(parsed.set(drivername="postgresql+psycopg"))
    schema = "test_jobsearch_" + uuid4().hex
    # Provision only our random schema; never drop existing application tables or databases.
    with engine.begin() as connection:
        version = connection.exec_driver_sql("SHOW server_version_num").scalar_one()
        if int(version) < 160000:
            pytest.fail("Integration tests require PostgreSQL 16 or later")
        connection.execute(CreateSchema(schema))
    try:
        with engine.connect() as connection, connection.begin():
            connection.execute(text(f'SET LOCAL search_path TO "{schema}", public'))
            config = Config(str(Path(__file__).parents[2] / "alembic.ini"))
            config.attributes["connection"] = connection
            config.attributes["version_table_schema"] = schema
            command.upgrade(config, "head")
            # The generated revisions, not create_all(), must create every table.
            assert set(Base.metadata.tables) <= set(
                inspect(connection).get_table_names(schema=schema)
            )
            with Session(connection, join_transaction_mode="create_savepoint") as transaction:
                yield transaction
    finally:
        with engine.begin() as connection:
            connection.execute(DropSchema(schema, cascade=True))
        engine.dispose()


def add_job(
    db,
    source_id="one",
    title="Ausbildung Fachinformatik",
    description="Netzwerke lernen.",
    offer="ausbildung",
    closed=False,
):
    raw = SourceJob(
        source_id, title, "Beispiel GmbH", description, f"https://example.org/jobs/{source_id}"
    )
    normalized = normalize(raw, "personio", [Location("Berlin", country="DE")])
    normalized.fields["offer_type"] = offer
    normalized.fields["employment_type"] = ["full_time"]
    job = Job(id=uuid4(), **normalized.fields)
    if closed:
        job.closed_at = datetime.now(UTC)
    db.add(job)
    db.flush()
    return job


def add_embedding(db, job, vector):
    db.add(
        JobEmbedding(
            job_id=job.id,
            model_key=settings().model_key,
            content_hash=job.content_hash,
            embedding=vector,
        )
    )
    db.flush()


def test_keyword_search_uses_real_german_fts_and_excludes_closed_jobs(db):
    good = add_job(db, title="Ausbildung IT", description="Computer installieren und reparieren.")
    add_job(db, source_id="closed", description="Computer installieren.", closed=True)
    add_job(
        db, source_id="unrelated", title="Ausbildung Gartenbau", description="Pflanzen pflegen."
    )
    encoder = MagicMock()
    result = search(db, encoder, SearchFilters(q="Computer"), mode="keyword")
    assert [row["id"] for row in result["results"]] == [good.id]
    encoder.query.assert_not_called()
    assert "description_text" not in result["results"][0]


def test_vector_branch_can_retrieve_a_job_without_the_keyword(db):
    config = settings()
    db.add(EmbeddingModel(model_key=config.model_key, dimensions=config.embedding_dimensions))
    db.flush()
    semantic = add_job(db, description="Netzwerke konfigurieren und Geräte warten.")
    lexical = add_job(db, source_id="lexical", title="Computer Verkauf", description="Computer.")
    stale = add_job(db, source_id="stale", description="Alte Beschreibung.")
    basis = [1.0] + [0.0] * (config.embedding_dimensions - 1)
    orthogonal = [0.0, 1.0] + [0.0] * (config.embedding_dimensions - 2)
    add_embedding(db, semantic, basis)
    add_embedding(db, lexical, orthogonal)
    add_embedding(db, stale, basis)
    stale.content_hash = "changed-since-embedding"
    db.flush()
    encoder = MagicMock()
    encoder.query.return_value = basis
    keyword = search(db, encoder, SearchFilters(q="Computer"), mode="keyword")
    vector = search(db, encoder, SearchFilters(q="Computer"), mode="vector")
    hybrid = search(db, encoder, SearchFilters(q="Computer"), mode="hybrid")
    assert [row["id"] for row in keyword["results"]] == [lexical.id]
    assert vector["results"][0]["id"] == semantic.id
    assert semantic.id in {row["id"] for row in hybrid["results"]}
    assert stale.id not in {row["id"] for row in vector["results"]}


def test_radius_and_employment_filters_apply_before_ranking(db):
    berlin = add_job(db)
    distant = add_job(db, source_id="distant")
    db.add(Place(postal_code="10115", city="Berlin", region="Berlin", lat=52.52, lon=13.405))
    for job, lat, lon in [(berlin, 52.52, 13.405), (distant, 48.78, 9.18)]:
        db.add(
            JobLocation(
                job_id=job.id,
                city="Berlin" if job == berlin else "Stuttgart",
                country="DE",
                lat=lat,
                lon=lon,
                precision="source",
            )
        )
    db.flush()
    result = search(
        db,
        MagicMock(),
        SearchFilters(location="10115", radius_km=5, employment_type="full_time"),
        mode="keyword",
    )
    assert [row["id"] for row in result["results"]] == [berlin.id]


def make_company(db, source="personio", suffix="one"):
    company = Company(
        name="Beispiel GmbH",
        ats_type=source,
        board_url=f"https://example.org/boards/{suffix}",
        discovery_source="test",
    )
    db.add(company)
    db.flush()
    return company


def run(db, company, jobs, complete=True):
    crawl = CrawlRun(company_id=company.id, scope=company.board_url)
    db.add(crawl)
    db.flush()
    persist(db, company, crawl, CrawlResult(jobs, complete=complete))
    db.flush()


def source_job(source_id="one", board="one"):
    return SourceJob(
        source_id,
        "Ausbildung Fachinformatik",
        "Beispiel GmbH",
        "Netzwerke lernen.",
        f"https://example.org/{board}/{source_id}",
        locations=[Location("Berlin", country="DE")],
    )


def test_partial_crawls_do_not_close_jobs_but_complete_disappearance_does(db):
    company = make_company(db)
    run(db, company, [source_job()])
    job = db.scalar(select(Job))
    assert job is not None
    run(db, company, [], complete=False)
    assert job.closed_at is None
    run(db, company, [], complete=True)
    assert job.closed_at is not None


def test_stored_jobs_carry_their_countries_for_the_country_filter(db):
    company = make_company(db)
    abroad = source_job("abroad")
    abroad.locations = [Location("Amsterdam", country="NL")]
    run(db, company, [source_job(), abroad])
    jobs = {job.source_job_id: job for job in db.scalars(select(Job))}
    assert jobs["one"].countries == ["DE"]
    assert jobs["abroad"].countries == ["NL"]
    default = {hit["id"] for hit in search(db, None, SearchFilters())["results"]}
    assert default == {jobs["one"].id}
    anywhere = {hit["id"] for hit in search(db, None, SearchFilters(countries=["ANY"]))["results"]}
    assert anywhere == {jobs["one"].id, jobs["abroad"].id}


def test_prepare_resyncs_countries_a_crawl_without_the_column_left_empty(db):
    from jobsearch.ingestion.prepare import countries

    company = make_company(db)
    abroad = source_job("abroad")
    abroad.locations = [Location("Amsterdam", country="NL")]
    run(db, company, [abroad])
    job = db.scalar(select(Job))
    job.countries = []  # as written by a crawl from before the column
    db.flush()
    assert {hit["id"] for hit in search(db, None, SearchFilters())["results"]} == {job.id}
    assert countries(db) == 1
    db.refresh(job)
    assert job.countries == ["NL"]
    assert search(db, None, SearchFilters())["results"] == []
    assert countries(db) == 0


def test_prepare_closes_stored_ads_the_crawl_no_longer_accepts(db, monkeypatch):
    from jobsearch.ingestion.prepare import dropped

    swedish = "Vi söker dig som vill arbeta med våra kunder och har erfarenhet av att leda. " * 3
    company = make_company(db)
    unplaced, placed = source_job("unplaced"), source_job("placed")
    unplaced.locations = []
    unplaced.description = placed.description = swedish
    template = source_job("template")
    template.title, template.description = "Initiativbewerbung", "Text"
    page = source_job("page")  # a sign-up form, with an address and a long text
    page.title, page.description = "Register | Beispiel", swedish
    monkeypatch.setattr(store, "unwanted", lambda *args, **kwargs: False)  # an older crawl
    run(db, company, [source_job(), unplaced, placed, template, page])

    touched = dropped(db)
    db.flush()
    refresh_canonical(db, touched)

    open_ids = set(db.scalars(select(JobSource.source_job_id).where(JobSource.closed_at.is_(None))))
    assert open_ids == {"one", "placed"}
    assert len(touched) == 3 and dropped(db) == set()
    assert all(db.get(Job, job_id).closed_at for job_id in touched)  # gone from the search too


def test_prepare_cleans_stored_texts_and_employers(db):
    from jobsearch.ingestion.prepare import dropped, texts

    company = make_company(db)
    markup, demo, plain = source_job("markup"), source_job("demo"), source_job("plain")
    plain.description = "Mitarbeit [Remote] im Team."
    run(db, company, [markup, demo, plain])
    for source_id, company_name, description in (
        ("markup", "optional", '[vc_row type="full"][vc_column_text]Kran führen.[/vc_column_text]'),
        ("demo", "Beispiel GmbH", "[vc_column_text]Lorem ipsum dolor sit amet.[/vc_column_text]"),
    ):  # as an older crawl stored them
        source = db.scalar(select(JobSource).where(JobSource.source_job_id == source_id))
        fields = {"company_name": company_name, "description_text": description}
        source.snapshot = {
            **source.snapshot,
            "fields": {**source.snapshot["fields"], **fields, "snippet": description},
        }
    db.flush()
    job = db.scalar(select(Job).join(JobSource).where(JobSource.source_job_id == "markup"))
    before = job.content_hash

    touched = texts(db)
    db.flush()
    refresh_canonical(db, touched)
    assert len(touched) == 2 and texts(db) == set()
    assert (job.company_name, job.description_text) == (company.name, "Kran führen.")
    assert job.snippet == "Kran führen."
    assert job.content_hash != before  # its embedding is of the old text

    refresh_canonical(db, dropped(db))
    db.flush()
    open_ids = set(db.scalars(select(JobSource.source_job_id).where(JobSource.closed_at.is_(None))))
    assert open_ids == {"markup", "plain"}


def test_unchanged_job_is_not_rederived_but_stays_fresh_and_reopens(db, monkeypatch):
    company = make_company(db)
    run(db, company, [source_job()])
    job = db.scalar(select(Job))
    first_seen = job.last_seen_at
    refreshed = []
    original = store.refresh_canonical
    monkeypatch.setattr(
        store,
        "refresh_canonical",
        lambda db, job_ids: refreshed.extend(job_ids) or original(db, job_ids),
    )
    db.expire_all()  # Compare against the snapshot as Postgres returns it (JSONB round trip).
    run(db, company, [source_job()])
    db.refresh(job)
    assert refreshed == []  # Same snapshot: no per-job re-derivation.
    assert job.last_seen_at > first_seen
    run(db, company, [], complete=True)
    assert job.closed_at is not None
    run(db, company, [source_job()])  # Back in the feed: reopened.
    db.refresh(job)
    assert job.closed_at is None


def test_cross_source_dedup_survives_loss_of_one_source(db):
    first = make_company(db, suffix="first")
    second = make_company(db, source="greenhouse", suffix="second")
    run(db, first, [source_job(board="first")])
    run(db, second, [source_job(board="second")])
    jobs = list(db.scalars(select(Job)))
    assert len(jobs) == 1
    assert len(list(db.scalars(select(JobSource)))) == 2
    run(db, first, [])
    assert jobs[0].closed_at is None
    assert jobs[0].canonical_url == "https://example.org/second/one"
    run(db, second, [])
    assert jobs[0].closed_at is not None


def test_public_counts_do_not_inflate_multilocation_jobs_or_include_closed_embeddings(db):
    config = settings()
    db.add(EmbeddingModel(model_key=config.model_key, dimensions=config.embedding_dimensions))
    db.flush()
    current = add_job(db)
    stale = add_job(db, source_id="stale")
    stale.company_name = "Anderer Arbeitgeber"
    add_job(db, source_id="missing")
    closed = add_job(db, source_id="closed", closed=True)
    vector = [1.0] + [0.0] * (config.embedding_dimensions - 1)
    for job in [current, stale, closed]:
        add_embedding(db, job, vector)
    stale.content_hash = "changed-after-embedding"
    for job, city, lat in [
        (current, "Berlin", 52.52),
        (current, "Potsdam", 52.4),
        (closed, "Berlin", 52.52),
    ]:
        db.add(
            JobLocation(
                job_id=job.id, city=city, country="DE", lat=lat, lon=13.4, precision="source"
            )
        )
    make_company(db, suffix="enabled-one")
    make_company(db, suffix="enabled-two")
    make_company(db, suffix="disabled").enabled = False
    db.flush()

    counts = index_summary(db)
    assert counts["total_jobs"] == 4
    assert counts["open_jobs"] == 3
    assert counts["closed_jobs"] == 1
    assert counts["employer_names"] == 2
    assert counts["enabled_boards"] == 2
    assert counts["located_jobs"] == 1
    assert counts["valid_embeddings"] == 1
    assert counts["missing_embeddings"] == 1
    assert counts["stale_embeddings"] == 1
    assert counts["pending_embeddings"] == 2


def test_without_text_jobs_are_ordered_by_when_they_came_in(db):
    now = datetime.now(UTC)
    jobs = {}
    for name, posted, first_seen in (
        ("old", 900, 1),  # its board is new to us, the ad is not
        ("undated", None, 5),
        ("fresh", 2, 2),
        ("future", -400, 3),  # a wrong date
        ("renewed", 0, 10),  # the employer moves its date forward every day
    ):
        job = jobs[name] = add_job(db, source_id=name)
        job.posted_at = None if posted is None else now - timedelta(days=posted)
        job.first_seen_at = now - timedelta(days=first_seen)
    db.flush()
    found = [hit["id"] for hit in search(db, None, SearchFilters())["results"]]
    assert found == [jobs[name].id for name in ("fresh", "future", "undated", "renewed", "old")]


def test_newest_lists_jobs_named_in_the_title_before_those_that_only_mention_it(db, monkeypatch):
    monkeypatch.setattr("jobsearch.search.CLOSE", 0)
    now = datetime.now(UTC)
    ids = []
    for days, title, description in (
        (1, "Koch (m/w/d)", "Küche."),
        (3, "Koch in Teilzeit", "Küche."),
        (0, "Sozialassistenz", "Mit den Kindern kochen."),
    ):
        job = add_job(db, source_id=title, title=title, description=description)
        job.posted_at = now - timedelta(days=days)
        ids.append(job.id)
    db.flush()
    found = search(db, None, SearchFilters(q="Koch", sort="newest"))["results"]
    assert [hit["id"] for hit in found] == ids


def test_last_seen_sort_and_salary_filters_apply_to_open_retrieval_candidates(db):
    from datetime import timedelta

    config = settings()
    db.add(EmbeddingModel(model_key=config.model_key, dimensions=config.embedding_dimensions))
    db.flush()
    old = add_job(db, source_id="old")
    old.last_seen_at = datetime.now(UTC) - timedelta(days=10)
    recent = add_job(db, source_id="recent")
    recent.last_seen_at = datetime.now(UTC) - timedelta(hours=1)
    recent.salary_min, recent.salary_currency, recent.salary_period = 1150, "EUR", "month"
    closed = add_job(db, source_id="closed", closed=True)
    closed.salary_min = 100_000
    vector = [1.0] + [0.0] * (config.embedding_dimensions - 1)
    for job in [old, recent, closed]:
        add_embedding(db, job, vector)
    db.flush()
    encoder = MagicMock()
    encoder.query.return_value = vector
    ordered = search(db, encoder, SearchFilters(q="Computer", sort="last_seen"), mode="vector")
    assert [hit["id"] for hit in ordered["results"]] == [recent.id, old.id]
    filtered = search(
        db, encoder, SearchFilters(q="Computer", seen_days=7, salary_known=True), mode="vector"
    )
    assert [hit["id"] for hit in filtered["results"]] == [recent.id]


def test_work_model_choices_match_any_selected_mode_and_unknown_counts_as_on_site(db):
    ids = {}
    for mode in ["onsite", "hybrid", "remote", "unknown"]:
        job = add_job(db, source_id=mode)
        job.remote_type = mode
        ids[mode] = job.id
    db.flush()
    matches = search(db, MagicMock(), SearchFilters(remote_modes=["hybrid", "remote"]))
    assert {hit["id"] for hit in matches["results"]} == {ids["hybrid"], ids["remote"]}
    combined = search(db, MagicMock(), SearchFilters(remote="onsite", remote_modes=["remote"]))
    assert {hit["id"] for hit in combined["results"]} == {
        ids["onsite"],
        ids["unknown"],
        ids["remote"],
    }


def add_office(db, job, city, region, lat=None, lon=None):
    db.add(
        JobLocation(
            job_id=job.id,
            city=city,
            country="DE",
            region=region,
            lat=lat,
            lon=lon,
            precision="source" if lat is not None else "unknown",
        )
    )


def hit_ids(db, filters):
    return {hit["id"] for hit in search(db, MagicMock(), filters)["results"]}


def test_bw_or_fully_remote_keeps_literal_keywords_outside_the_geography_union(db):
    bw = add_job(db, source_id="bw", description="Python Computer reparieren.")
    bw.remote_type = "onsite"
    add_office(db, bw, "Stuttgart", "Baden-Württemberg", 48.78, 9.18)
    remote = add_job(db, source_id="remote", description="Python Computer reparieren.")
    remote.remote_type = "remote"
    add_office(db, remote, "Berlin", "DE-BE", 52.52, 13.4)
    hybrid = add_job(db, source_id="hybrid", description="Python Computer reparieren.")
    hybrid.remote_type = "hybrid"
    add_office(db, hybrid, "Berlin", "BE", 52.52, 13.4)
    unrelated = add_job(db, source_id="garden", description="Pflanzen pflegen.")
    unrelated.remote_type = "remote"
    senior = add_job(db, source_id="senior", title="Senior Python", description="Python.")
    senior.remote_type = "remote"
    db.flush()
    filters = SearchFilters(
        regions=["BW"],
        include_remote_anywhere=True,
        required_text=["python"],
        excluded_text=["senior"],
    )
    assert hit_ids(db, filters) == {bw.id, remote.id}
    # Coordinates and regions are a union, while an explicit work-model filter remains AND.
    city_union = SearchFilters(regions=["BW"], locations=["52.52, 13.4"], location_radii=[5])
    assert hit_ids(db, city_union) == {bw.id, remote.id, hybrid.id}


def test_workplace_region_exclusions_and_whole_job_exclusions_have_distinct_semantics(db):
    multi = add_job(db, source_id="multi")
    add_office(db, multi, "Stuttgart", "BW", 48.78, 9.18)
    add_office(db, multi, "Berlin", "Land Berlin", 52.52, 13.4)
    remote = add_job(db, source_id="remote")
    remote.remote_type = "remote"
    add_office(db, remote, "Berlin", "BE", 52.52, 13.4)
    db.flush()
    options = dict(regions=["DE-BW"], excluded_regions=["Berlin"], include_remote_anywhere=True)
    assert hit_ids(db, SearchFilters.model_validate(options)) == {multi.id, remote.id}
    assert (
        hit_ids(db, SearchFilters.model_validate({**options, "exclude_location_mode": "job"}))
        == set()
    )


def test_workplace_radius_exclusion_applies_to_the_same_matching_office(db):
    multi = add_job(db, source_id="multi")
    add_office(db, multi, "Stuttgart", "DE-BW", 48.78, 9.18)
    add_office(db, multi, "Berlin", "DE-BE", 52.52, 13.4)
    outside_exclusion = add_job(db, source_id="outside-inner-circle")
    add_office(db, outside_exclusion, "Nearby", "DE-BW", 48.84, 9.18)
    unknown = add_job(db, source_id="unknown-coordinates")
    add_office(db, unknown, "BW town", "Baden-Württemberg")
    unlocated = add_job(db, source_id="unlocated")
    db.flush()
    excluded = dict(excluded_locations=["48.78, 9.18"], excluded_location_radii=[5])
    assert hit_ids(db, SearchFilters.model_validate({**excluded, "regions": ["BW"]})) == {
        outside_exclusion.id,
        unknown.id,
    }
    # Berlin must not rescue the multi-office job: it is outside the positive circle.
    assert hit_ids(
        db,
        SearchFilters.model_validate(
            {**excluded, "locations": ["48.78, 9.18"], "location_radii": [10]}
        ),
    ) == {outside_exclusion.id}
    # Without a positive filter, Berlin is eligible and missing coordinates are retained.
    assert hit_ids(db, SearchFilters.model_validate(excluded)) == {
        multi.id,
        outside_exclusion.id,
        unknown.id,
        unlocated.id,
    }
    assert hit_ids(
        db, SearchFilters.model_validate({**excluded, "exclude_location_mode": "job"})
    ) == {
        outside_exclusion.id,
        unknown.id,
        unlocated.id,
    }


def test_located_only_is_an_independent_coordinate_requirement_even_for_remote_anywhere(db):
    mapped = add_job(db, source_id="mapped")
    add_office(db, mapped, "Berlin", "DE-BE", 52.52, 13.4)
    mapped.remote_type = "remote"
    no_point = add_job(db, source_id="remote-without-point")
    no_point.remote_type = "remote"
    add_office(db, no_point, "Deutschland", None)
    unlocated = add_job(db, source_id="without-location")
    db.flush()
    assert hit_ids(db, SearchFilters()) == {mapped.id, no_point.id, unlocated.id}
    assert hit_ids(db, SearchFilters(include_remote_anywhere=True)) == {mapped.id, no_point.id}
    assert hit_ids(db, SearchFilters(regions=["BW"], include_remote_anywhere=True)) == {
        mapped.id,
        no_point.id,
    }
    assert hit_ids(
        db, SearchFilters(regions=["BW"], include_remote_anywhere=True, located_only=True)
    ) == {mapped.id}


def test_text_filters_match_titles_literally_and_descriptions_by_whole_words(db):
    title = add_job(
        db,
        source_id="title",
        title="Python Ausbildung",
        description="Keine Reisen erforderlich. 100% Praxis im Steuerbüro.",
    )
    description = add_job(
        db,
        source_id="description",
        title="IT Supportberater",
        description="PYTHON mit 1000 Praxistests. Eine Ausbildung ist erforderlich.",
        offer="job",
    )
    other = add_job(db, source_id="other", title="Test_100%", description="Viel Reise, kein Büro.")

    def hits(scope, **terms):
        return hit_ids(db, SearchFilters(text_scope=scope, **terms))

    assert hits("both", required_text=["python"]) == {title.id, description.id}
    # "both" finds the words anywhere in the posting, but a job's own offer type is no mention.
    assert hits("both", required_text=["Ausbildung"]) == {title.id, description.id}
    assert hits("both", required_text=["Beispiel GmbH"]) == {title.id, description.id, other.id}
    assert hits("title", required_text=["python"]) == {title.id}
    assert hits("description", required_text=["python"]) == {description.id}
    # Titles literally: inside a longer word, and % and _ are characters, not wildcards.
    assert hits("title", required_text=["BERATER"]) == {description.id}
    assert hits("title", required_text=["_100%"]) == {other.id}
    assert hits("title", required_text=["t%"]) == set()
    # Descriptions by whole words in their stemmed form: "Reise" is "Reisen", but "Praxis"
    # is not "Praxistests" and "Büro" is not "Steuerbüro".
    assert hits("description", required_text=["Reise"]) == {title.id, other.id}
    assert hits("description", required_text=["Praxis"]) == {title.id}
    assert hits("description", required_text=["Büro"]) == {other.id}
    assert hits("description", excluded_text=["reisen"]) == {description.id}
    # A phrase keeps its order; a job's offer type is not part of its description.
    assert hits("description", required_text=["Ausbildung ist erforderlich"]) == {description.id}
    assert hits("description", required_text=["erforderlich Ausbildung"]) == set()
    assert hits("description", required_text=["Ausbildung"]) == {description.id}
    assert hits("description", required_text=["der und"]) == set()  # only stop words
    # A trailing * opens the last word: beginnings of longer words, in each scope.
    assert hits("description", required_text=["Prax*"]) == {title.id, description.id}
    assert hits("description", required_text=["Steuerbü*"]) == {title.id}
    assert hits("both", required_text=["Support*"]) == {description.id}  # the title, literally
    assert hits("description", required_text=["Support*"]) == set()
    assert hits("description", excluded_text=["reis*"]) == {description.id}
    assert hits("description", required_text=["der*"]) == set()  # a stop word: nothing, no error
    assert hits("description", required_text=["Büro oder Praxis"]) == {title.id, other.id}
    assert stop_words(db, SearchFilters(required_text=["ALS oder Praxis"])) == ["ALS"]


def test_keyword_matches_are_those_of_postgres_whichever_way_they_are_read(db):
    texts = {
        "title": ("DevOps Engineer", "Docker."),
        "text": ("Admin", "Wir suchen einen DevOps Engineer."),
        "apart": ("Admin DevOps", "Als Engineer mit Docker."),
        "reversed": ("Engineer DevOps", "Senior."),
        "ruled out": ("DevOps Engineer", "Kein Senior."),
        "docker": ("Admin", "Docker und Kubernetes."),
    }
    names = {
        add_job(db, source_id=name, title=title, description=description).id: name
        for name, (title, description) in texts.items()
    }
    expected = {
        '"DevOps Engineer"': {"title", "text", "ruled out"},
        'Kubernetes oder "DevOps Engineer"': {"title", "text", "ruled out", "docker"},
        '"DevOps Engineer" -Senior': {"title", "text"},
        'Admin -"DevOps Engineer"': {"apart", "docker"},
        'Docker "DevOps Engineer"': {"title"},
        "DevOps-Engineer": set(),
        '"DevOps Engineer oder Docker': set(),
        "und": set(),
    }
    for query, found in expected.items():
        hits = search(db, None, SearchFilters(q=query), mode="keyword")["results"]
        assert {names[hit["id"]] for hit in hits} == found, query
        plain = db.scalars(
            text(
                "SELECT job_id FROM job_search"
                " WHERE search_vector @@ websearch_to_tsquery('german', :query)"
            ),
            {"query": query.replace(" oder ", " or ")},
        )
        assert {names[job_id] for job_id in plain} == found, query


def test_the_keyword_table_follows_a_job_through_change_close_reopen_and_delete(db):
    job = add_job(db, title="Ausbildung IT", description="Computer reparieren.")

    def row():
        db.expire_all()
        return db.execute(
            text("SELECT n, search_vector::text FROM job_search WHERE job_id = :id"),
            {"id": job.id},
        ).one_or_none()

    def finds(word):
        return bool(hit_ids(db, SearchFilters(q=word)))

    first = row()
    assert first is not None and finds("Computer")
    # A crawl that only confirms the job leaves its row alone.
    job.last_seen_at = datetime(2030, 1, 1, tzinfo=UTC)
    db.flush()
    assert row() == first
    job.description_text = "Netzwerke verlegen."
    db.flush()
    assert row().n == first.n and finds("Netzwerke") and not finds("Computer")
    job.closed_at = datetime.now(UTC)
    db.flush()
    assert row() is None and not finds("Netzwerke")
    job.closed_at = None
    db.flush()
    assert row() is not None and finds("Netzwerke")
    db.delete(job)
    db.flush()
    assert row() is None


def test_reloading_the_index_follows_changes_and_reuses_unchanged_vectors(db):
    import numpy as np

    from jobsearch import index

    config = settings()
    db.add(EmbeddingModel(model_key=config.model_key, dimensions=config.embedding_dimensions))
    db.flush()
    rng = np.random.default_rng(1)

    def embedded(source_id):
        job = add_job(db, source_id=source_id, title=source_id)
        vector = rng.normal(size=config.embedding_dimensions).tolist()
        add_embedding(db, job, vector)
        return job, vector

    (same, _), (edited, _), (closed, _), (redone, _) = (
        embedded(name) for name in ("same", "edited", "closed", "redone")
    )
    first = index.load(db)

    def at(ix, job):  # the job's row, or None
        row = ix.rows_of(*index.halves(job.id.bytes))[0]
        return None if row < 0 else int(row)

    assert (first.line >= 0).all() and first.count == 4
    # A crawl: one job appears, one changes without a new vector yet, one changes and is
    # embedded again, one closes.
    new, new_vector = embedded("new")
    edited.content_hash = "edited"
    redone.content_hash = "redone"
    redone_vector = rng.normal(size=config.embedding_dimensions).tolist()
    stored = db.get(JobEmbedding, (redone.id, config.model_key))
    stored.content_hash, stored.embedding = "redone", redone_vector
    closed.closed_at = datetime.now(UTC)
    db.flush()
    second = index.load(db, first)

    assert second.count == 4 and at(second, closed) is None
    assert second.mean is first.mean  # stored bits and query bits share one mean
    assert second.vectors is first.vectors  # nor is there a second copy of the vectors
    assert second.line[at(second, same)] == first.line[at(first, same)] >= 0
    assert second.line[at(second, edited)] == -1
    for job, vector in ((new, new_vector), (redone, redone_vector)):
        line = second.line[at(second, job)]
        assert line >= 0 and line not in first.line  # searches may still read the first index
        exact = np.array([vector], np.float32)
        assert (second.vectors[line] == index.quantized(exact)[0]).all()
        close = index.unit(second.vectors[[line]])[0] @ exact[0] / np.linalg.norm(exact)
        assert close == pytest.approx(1, abs=1e-3)
    # And the reloaded index holds the same jobs and vectors as a fresh one.
    fresh = index.load(db)
    rows = second.rows_of(fresh.high, fresh.low)
    assert (rows >= 0).all() and ((second.line[rows] >= 0) == (fresh.line >= 0)).all()


def test_a_meaning_search_ranks_by_exact_similarity_within_the_filters(db):
    config = settings()
    db.add(EmbeddingModel(model_key=config.model_key, dimensions=config.embedding_dimensions))
    db.flush()

    def vector(*head):
        return [*head] + [0.0] * (config.embedding_dimensions - len(head))

    near = add_job(db, source_id="near", title="Nah")
    nearer = add_job(db, source_id="nearer", title="Näher", offer="job")
    far = add_job(db, source_id="far", title="Fern")
    add_job(db, source_id="none", title="Ohne Vektor")
    add_embedding(db, near, vector(1.0, 0.3))
    add_embedding(db, nearer, vector(1.0, 0.1))
    add_embedding(db, far, vector(0.0, 1.0))
    encoder = MagicMock()
    encoder.query.return_value = vector(1.0)
    found = search(db, encoder, SearchFilters(q="x"), mode="vector")["results"]
    assert [hit["id"] for hit in found] == [nearer.id, near.id]  # far: below min_similarity
    assert found[0]["ranking"]["similarity"] == pytest.approx(0.995, abs=1e-3)
    only = search(db, encoder, SearchFilters(q="x", offer_types=["ausbildung"]), mode="vector")
    assert [hit["id"] for hit in only["results"]] == [near.id]


def test_alternatives_find_by_meaning_what_each_finds_alone(db):
    config = settings()
    db.add(EmbeddingModel(model_key=config.model_key, dimensions=config.embedding_dimensions))
    db.flush()

    def vector(*head):
        return [*head] + [0.0] * (config.embedding_dimensions - len(head))

    for name, head in {"a": (1.0, 0.1), "b": (0.2, 1.0), "neither": (1.0, 1.0)}.items():
        add_embedding(db, add_job(db, source_id=name, title=name), vector(*head))
    encoder = MagicMock()
    encoder.query.side_effect = {"x": vector(1.0), "y": vector(0.0, 1.0)}.__getitem__

    def found(q):
        hits = search(db, encoder, SearchFilters(q=q, min_similarity=0.9), mode="vector")
        return {hit["title"]: hit["ranking"]["similarity"] for hit in hits["results"]}

    alone = found("x") | found("y")
    assert set(alone) == {"a", "b"}
    assert found("x oder y") == alone  # averaged, no job reaches 0.9


def test_plural_offers_and_working_hours_are_or_groups_and_preserve_geography_and_text(db):
    training = add_job(db, source_id="training", offer="ausbildung", description="Python.")
    training.employment_type = ["full_time"]
    add_office(db, training, "Stuttgart", "BW", 48.78, 9.18)
    internship = add_job(db, source_id="internship", offer="praktikum", description="Python.")
    internship.employment_type = ["part_time"]
    add_office(db, internship, "Stuttgart", "BW", 48.78, 9.18)
    remote = add_job(db, source_id="remote", offer="praktikum", description="Python.")
    remote.remote_type = "remote"
    remote.employment_type = ["part_time"]
    add_office(db, remote, "Berlin", "BE", 52.52, 13.4)
    outside = add_job(db, source_id="outside", offer="praktikum", description="Python.")
    outside.employment_type = ["part_time"]
    add_office(db, outside, "Berlin", "BE", 52.52, 13.4)
    wrong_text = add_job(db, source_id="garden", offer="praktikum", description="Gartenbau.")
    wrong_text.employment_type = ["part_time"]
    add_office(db, wrong_text, "Stuttgart", "BW", 48.78, 9.18)
    wrong_offer = add_job(db, source_id="other", offer="job", description="Python.")
    add_office(db, wrong_offer, "Stuttgart", "BW", 48.78, 9.18)
    no_hours = add_job(db, source_id="no-hours", offer="praktikum", description="Python.")
    no_hours.employment_type = []
    add_office(db, no_hours, "Stuttgart", "BW", 48.78, 9.18)
    db.flush()
    values = dict(
        offer_type="ausbildung",
        offer_types=["praktikum"],
        employment_type="full_time",
        employment_types=["part_time"],
        regions=["BW"],
        include_remote_anywhere=True,
        required_text=["python"],
    )
    assert hit_ids(db, SearchFilters.model_validate(values)) == {
        training.id,
        internship.id,
        remote.id,
    }
    plural_only = {
        **values,
        "offer_type": None,
        "offer_types": ["ausbildung", "praktikum"],
        "employment_type": None,
        "employment_types": ["full_time", "part_time"],
    }
    assert hit_ids(db, SearchFilters.model_validate(plural_only)) == {
        training.id,
        internship.id,
        remote.id,
    }


def test_a_bare_town_name_means_the_clearly_larger_town_or_asks(db):
    from jobsearch.db.models import WorldCity
    from jobsearch.search import UnknownLocation, resolve_location

    # GeoNames postal rows (few of each) and cities15000 populations, Nov 2026.
    for code, city, region, lat, lon in [
        ("60311", "Frankfurt am Main", "Hessen", 50.11, 8.68),
        ("60313", "Frankfurt am Main", "Hessen", 50.12, 8.69),
        ("15230", "Frankfurt (Oder)", "Brandenburg", 52.34, 14.55),
        ("45468", "Mülheim an der Ruhr", "Nordrhein-Westfalen", 51.43, 6.88),
        ("56218", "Mülheim", "Rheinland-Pfalz", 49.91, 7.02),
        ("72108", "Rottenburg am Neckar", "Baden-Württemberg", 48.48, 8.94),
        ("84056", "Rottenburg an der Laaber", "Bayern", 48.70, 12.03),
        ("67433", "Neustadt an der Weinstraße", "Rheinland-Pfalz", 49.35, 8.14),
        ("31535", "Neustadt am Rübenberge", "Niedersachsen", 52.50, 9.46),
        ("60329", "Frankfurter Allee", "Hessen", 50.0, 8.0),  # not a "Frankfurt"
    ]:
        db.add(Place(postal_code=code, city=city, region=region, lat=lat, lon=lon))
    for key, population, lat, lon in [
        ("frankfurt am main", 650_000, 50.11, 8.68),
        ("frankfurt", 650_000, 50.11, 8.68),
        ("frankfurt (oder)", 57_000, 52.34, 14.55),
        ("mülheim an der ruhr", 170_000, 51.43, 6.88),
        ("rottenburg am neckar", 42_700, 48.48, 8.94),
        ("rottenburg", 42_700, 48.48, 8.94),
        ("neustadt an der weinstraße", 54_000, 49.35, 8.14),
        ("neustadt", 54_000, 49.35, 8.14),
        ("neustadt am rübenberge", 44_000, 52.50, 9.46),
        ("genf", 183_000, 46.20, 6.15),
        ("zürich", 400_000, 47.37, 8.55),
        ("kleinstadt", 15_000, 54.0, 10.0),  # cities15000's smallest: unlisted towns are smaller
    ]:
        country = "CH" if key in ("genf", "zürich") else "DE"
        db.add(WorldCity(name_key=key, country=country, population=population, lat=lat, lon=lon))
    db.flush()
    assert resolve_location(db, "Frankfurt") == pytest.approx((50.115, 8.685))
    assert resolve_location(db, "Mülheim") == (51.43, 6.88)  # not the village on the Mosel
    assert resolve_location(db, "Rottenburg") == (48.48, 8.94)
    assert resolve_location(db, "72108 Rottenburg") == (48.48, 8.94)
    assert resolve_location(db, "84056 Rottenburg") == (48.70, 12.03)
    assert resolve_location(db, "Genf") == (46.20, 6.15)  # postal data says "Genève"
    with pytest.raises(UnknownLocation, match="67433 Neustadt an der Weinstraße, 31535"):
        resolve_location(db, "Neustadt")  # 54,000 vs 44,000: ask
    with pytest.raises(UnknownLocation, match="nicht gefunden"):
        resolve_location(db, "Atlantis")

    # Job workplaces use the same choice; an unclear name gets no point instead of a guess.
    from jobsearch.ingestion.geocode import job_locations

    def point(city, **fields):
        [found] = job_locations(db, [Location(city, **fields)])
        return found.country, found.lat, found.lon

    assert point("Mülheim", country="DE") == ("DE", 51.43, 6.88)
    assert point("Frankfurt") == ("DE", pytest.approx(50.115), pytest.approx(8.685))
    assert point("Rottenburg am Neckar", postal_code="72108") == ("DE", 48.48, 8.94)
    assert point("Neustadt", country="DE") == ("DE", None, None)
    # The region a posting states decides; a workplace needs a town ten times the next.
    assert point("Frankfurt", country="DE", region="Brandenburg") == ("DE", 52.34, 14.55)
    assert point("Mülheim", country="DE", region="DE-RP") == ("DE", 49.91, 7.02)
    assert point("Rottenburg", country="DE") == ("DE", None, None)  # 42,700: under 10 × 15,000


def test_board_save_stores_and_replaces_page_validators(db, monkeypatch):
    from contextlib import contextmanager

    from jobsearch.db.models import HttpResource
    from jobsearch.ingestion import crawl

    @contextmanager
    def session():
        yield db

    monkeypatch.setattr(crawl, "session", session)
    company = make_company(db)

    def save(pending):
        run = CrawlRun(company_id=company.id, scope=company.board_url)
        db.add(run)
        db.flush()
        crawl.store(company, run.id, CrawlResult([source_job()], complete=True), pending)
        db.expire_all()
        return {row.url: (row.etag, row.last_modified) for row in db.scalars(select(HttpResource))}

    a, b = "https://example.org/a", "https://example.org/b"
    first = {a: {"etag": '"1"', "last_modified": None}, b: {"etag": None, "last_modified": "Mon"}}
    assert save(first) == {a: ('"1"', None), b: (None, "Mon")}
    # A validator the page no longer sends is dropped, not kept from the last crawl.
    assert save({a: {"etag": None, "last_modified": "Tue"}}) == {a: (None, "Tue"), b: (None, "Mon")}
    assert save({}) == {a: (None, "Tue"), b: (None, "Mon")}


def test_grouped_search_preserves_individual_vacancies(db):
    from jobsearch.ingestion.opportunities import derive_opportunity

    for city in ("Stuttgart", "Berlin", "Wien"):
        job = add_job(db, source_id=city, description="Netzwerke betreuen. " * 20)
        job.location_text = city
        job.countries = ["AT" if city == "Wien" else "DE"]
        derive_opportunity(job)
    db.flush()
    filters = SearchFilters(countries=["DE"])
    assert search(db, None, filters)["candidate_count"] == 2
    result = search(db, None, filters, grouped=True)
    assert result["candidate_count"] == 1
    (hit,) = result["results"]
    (other,) = hit["alternatives"]
    assert hit["id"] != other["id"]
    assert {hit["location_text"], other["location_text"]} == {"Stuttgart", "Berlin"}


def test_recommendations_use_stored_embedding_and_hide_source_group(db):
    from jobsearch.ingestion.opportunities import derive_opportunity

    config = settings()
    db.add(EmbeddingModel(model_key=config.model_key, dimensions=config.embedding_dimensions))
    db.flush()
    vector = [1.0] + [0.0] * (config.embedding_dimensions - 1)
    source = add_job(db, description="Netzwerke betreuen. " * 20)
    clone = add_job(db, source_id="duplicate", description=source.description_text)
    clone.location_text = "Bonn"
    match = add_job(db, source_id="related", title="IT-Systemelektroniker")
    other = add_job(db, source_id="other", title="Fachinformatik", offer="job")
    for item in (source, clone, match, other):
        derive_opportunity(item)
        add_embedding(db, item, vector)
    encoder = MagicMock()
    filters = SearchFilters(similar_to=source.id, offer_types=["ausbildung"])
    results = search(db, encoder, filters, grouped=True)["results"]
    assert [row["id"] for row in results] == [match.id]
    assert results[0]["ranking"]["similarity"] == pytest.approx(1.0)
    encoder.query.assert_not_called()


def test_discover_skills_refreshes_open_jobs_only(db, monkeypatch):
    from contextlib import nullcontext

    from jobsearch.db import skills

    monkeypatch.setattr(skills, "session", lambda: nullcontext(db))
    for i in range(6):
        job = add_job(
            db, source_id=str(i), title="Cloud Engineer", description="Profil: Python SQL"
        )
        job.company_name = f"Company {i}"
    other = add_job(db, source_id="other", title="Bäcker")
    db.flush()
    assert skills.refresh()["opportunities"] == 7
    assert skills.related(db, "Python")[0]["jobs"] == 6
    other.closed_at = datetime.now(UTC)
    db.flush()
    assert skills.refresh()["linked_terms"] == 0
    assert skills.related(db, "Python") == []


def test_bulk_ingestion_deadline_replacement_and_stability(db):
    from datetime import timedelta

    company = make_company(db)
    items = [source_job(str(i)) for i in range(501)]
    deadline = datetime.now(UTC) + timedelta(days=1)
    items[0].valid_through = deadline
    run(db, company, [*items, items[0]])
    assert len(list(db.scalars(select(JobSource)))) == 501
    source = db.get(JobSource, (company.id, "0"))
    assert source.valid_through == deadline
    original_run = source.last_run_id
    for _ in range(2):
        run(db, company, items)
    db.refresh(source)
    assert source.last_run_id != original_run
    assert company.unchanged_crawls == 2

    items[0].valid_through = None
    items[1].valid_through = deadline
    run(db, company, items)
    assert company.unchanged_crawls == 0
    assert source.valid_through is None
    assert store.expire_stored_sources(db, now=deadline) == 1
    assert source.closed_at is None
    assert db.get(JobSource, (company.id, "1")).closed_at == deadline


def test_an_unlinked_ad_closes_after_two_crawls_and_unread_ones_keep_their_date(db):
    company = make_company(db, "generic")

    def crawl(jobs, unlinked=(), status=None):
        entry = CrawlRun(company_id=company.id, scope=company.board_url)
        db.add(entry)
        db.flush()
        if status:
            entry.status = status  # A failed crawl saves nothing.
        else:
            result = CrawlResult(jobs, complete=False, unlinked_source_ids=list(unlinked))
            persist(db, company, entry, result)
        db.flush()

    crawl([source_job("1"), source_job("2")])
    seen = {key: db.get(JobSource, (company.id, key)) for key in ("1", "2")}
    before = db.get(Job, seen["2"].job_id).last_seen_at
    crawl([], status="failed")
    crawl([source_job("1")], unlinked=["2"])
    db.expire_all()
    assert seen["2"].closed_at is None  # Missing once, a failed crawl does not count.
    assert db.get(Job, seen["2"].job_id).last_seen_at == before
    assert db.get(Job, seen["1"].job_id).last_seen_at > before
    crawl([source_job("1")], unlinked=["2"])
    db.expire_all()
    assert seen["2"].closed_at is not None and seen["1"].closed_at is None


def test_join_reuse_preserves_membership_without_extending_detail_age(db):
    from jobsearch.ingestion.crawl import recent_join_details

    company = make_company(db, "join")

    def save(result):
        crawl = CrawlRun(company_id=company.id, scope=company.board_url)
        db.add(crawl)
        db.flush()
        summary = persist(db, company, crawl, result)
        db.flush()
        db.expire_all()
        return summary

    save(CrawlResult([source_job(), source_job("two")], True, listing_hashes={"one": "hash"}))
    assert recent_join_details(db, company.id, 72) == {"one": "hash"}
    assert recent_join_details(db, company.id, 0) == {}
    one = db.scalar(select(JobSource).where(JobSource.source_job_id == "one"))
    before = one.snapshot["join_listing"]["checked"]
    summary = save(CrawlResult([], True, reused_source_ids={"one"}))
    assert summary["seen"] == summary["accepted"] == 1
    assert one.closed_at is None and one.snapshot["join_listing"]["checked"] == before
    assert db.scalar(select(JobSource).where(JobSource.source_job_id == "two")).closed_at
    one.snapshot = {**one.snapshot, "join_listing": {"checked": "2020-01-01", "digest": "hash"}}
    db.flush()
    assert recent_join_details(db, company.id, 72) == {}
    save(CrawlResult([source_job()], True, listing_hashes={"one": "updated"}))
    assert recent_join_details(db, company.id, 72) == {"one": "updated"}


def test_binary_embedding_insert_and_update_without_hnsw(db):
    from jobsearch.embeddings import _upsert_embeddings

    indexes = inspect(db.connection()).get_indexes("job_embeddings")
    assert all(index["name"] != "ix_job_embeddings_hnsw" for index in indexes)
    config = settings()
    key = config.model_key
    db.add(EmbeddingModel(model_key=key, dimensions=config.embedding_dimensions))
    jobs = [add_job(db, source_id=str(i)) for i in range(2)]
    for version in (1, 2):
        rows = [
            dict(
                job_id=job.id,
                model_key=key,
                content_hash=f"v{version}",
                embedding=[(i + version) / 4] * config.embedding_dimensions,
            )
            for i, job in enumerate(jobs)
        ]
        _upsert_embeddings(db, rows)
        actual = {
            job_id: (digest, vector)
            for job_id, digest, vector in db.execute(
                select(JobEmbedding.job_id, JobEmbedding.content_hash, JobEmbedding.embedding)
            )
        }
        assert actual == {r["job_id"]: (r["content_hash"], r["embedding"]) for r in rows}


def test_logos_belong_to_an_employer_on_a_board_and_placeholders_disappear(db):
    from jobsearch.api.app import add_logos
    from jobsearch.db.models import EmployerLogo
    from jobsearch.ingestion import logos

    def board(n):
        company = Company(
            name=f"B{n}",
            ats_type="join",
            board_url=f"https://b{n}.example.org",
            discovery_source="t",
        )
        db.add(company)
        db.flush()
        return company.id

    def stated(name, url):
        return SourceJob("1", "T", name, "D", "https://example.org/1", logo_url=url)

    def shown(digest):
        query = select(EmployerLogo.employer).where(
            EmployerLogo.digest == digest, EmployerLogo.data.is_not(None)
        )
        return sorted(db.scalars(query))

    def digest(company_id, employer):
        return db.scalar(
            select(EmployerLogo.digest).where(
                EmployerLogo.company_id == company_id, EmployerLogo.employer == employer
            )
        )

    png = b"\x89PNG\r\n\x1a\n"
    first = board(1)
    jobs = [stated("Acme &amp; Co", "https://a.org/1.png"), stated("None", None)]
    assert logos.due(db, first, jobs) == [("Acme & Co", "https://a.org/1.png")]
    logos.save(db, first, "Acme & Co", "https://a.org/1.png", png + b"acme")
    assert logos.due(db, first, jobs) == []
    # A timeout or a 500 at the next check keeps the picture we have.
    logos.save(db, first, "Acme & Co", "https://a.org/1.png", None)
    assert shown(digest(first, "Acme & Co")) == ["Acme & Co"]
    # A failure is remembered as well; a new address is asked at once.
    logos.save(db, first, "Other", "https://a.org/x.png", b"<html>")
    assert digest(first, "Other") is None
    assert logos.due(db, first, [stated("Other", "https://a.org/x.png")]) == []
    assert logos.due(db, first, [stated("Other", "https://a.org/y.png")])

    # Subsidiaries on one board may share a picture, four employers on four boards may not.
    for n in range(5):
        logos.save(db, first, f"Group {n}", "https://a.org/g.png", png + b"group")
    assert len(shown(digest(first, "Group 0"))) == 5
    for n in range(2, 6):
        logos.save(db, board(n), f"Tenant {n}", "https://a.org/p.png", png + b"placeholder")
        assert len(shown(logos.hashlib.sha256(png + b"placeholder").hexdigest())) == (
            n - 1 if n < 5 else 0
        )

    # Shown only for the employer and board it was stated on.
    ours, theirs = uuid4(), uuid4()
    for job_id, name in ((ours, "Acme & Co"), (theirs, "Else")):
        raw = SourceJob(str(job_id), "T", name, "D", "https://example.org/1")
        db.add(Job(id=job_id, **normalize(raw, "join", []).fields))
        db.flush()
        db.add(
            JobSource(
                company_id=first,
                source_job_id=str(job_id),
                job_id=job_id,
                canonical_url="https://example.org/1",
                snapshot={},
            )
        )
    db.flush()
    view = [{"id": ours}, {"id": theirs}]
    add_logos(db, view)
    acme = digest(first, "Acme & Co")
    assert view == [{"id": ours, "logo": f"/logos/{acme}"}, {"id": theirs}]

    # The same ad on a board seen later cannot put its own picture beside the employer's name.
    copycat = board(8)
    logos.save(db, copycat, "Acme & Co", "https://b.org/fake.png", png + b"fake")
    db.add(
        JobSource(
            company_id=copycat,
            source_job_id="copy",
            job_id=ours,
            canonical_url="https://example.org/1",
            snapshot={},
            first_seen_at=datetime.now(UTC) + timedelta(days=1),
        )
    )
    db.flush()
    view = [{"id": ours}]
    add_logos(db, view)
    assert view[0]["logo"] == f"/logos/{acme}"
    db.execute(update(EmployerLogo).where(EmployerLogo.digest == acme).values(data=None))
    view = [{"id": ours}]
    add_logos(db, view)
    assert view == [{"id": ours}]  # none, rather than the other board's

    # Taken down everywhere, for good, also when another board states it later.
    assert logos.remove(db, acme) == ["Acme & Co"]
    assert shown(acme) == []
    assert logos.due(db, first, [stated("Acme & Co", "https://a.org/new.png")]) == []
    logos.save(db, board(9), "Acme", "https://a.org/1.png", png + b"acme")
    assert shown(acme) == []
