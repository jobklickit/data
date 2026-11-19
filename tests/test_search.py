from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from pydantic import ValidationError
from sqlalchemy import and_, select
from sqlalchemy.dialects import postgresql

from jobsearch import embeddings
from jobsearch import search as search_module
from jobsearch.config import Settings
from jobsearch.db.models import Job
from jobsearch.ingestion.normalize import normalize
from jobsearch.search import (
    SearchFilters,
    UnknownLocation,
    conditions,
    public_job,
    rrf,
    search_areas,
    search_origin,
)
from jobsearch.sources.base import Location, SourceJob


def test_rrf_rewards_agreement_and_retains_explanations():
    rows = rrf(["vector-only", "shared"], ["keyword-only", "shared"])
    assert rows[0][0] == "shared"
    assert rows[0][1]["vector_rank"] == 2
    assert rows[0][1]["text_rank"] == 2
    assert {job_id for job_id, _ in rows} == {"vector-only", "keyword-only", "shared"}


def test_rrf_ties_have_stable_job_id_order():
    assert [job_id for job_id, _ in rrf(["b"], ["a"])] == ["a", "b"]


def test_empty_html_selects_are_unset_not_validation_errors():
    filters = SearchFilters.model_validate(
        {
            "offer_type": "",
            "remote": "",
            "employment_type": "",
            "posted_days": "",
        }
    )
    assert filters.offer_type is None
    assert filters.remote is None
    assert filters.employment_type is None
    assert filters.posted_days is None


@pytest.mark.parametrize(
    "values",
    [
        {"radius_km": 0},
        {"q": "a" * 301},
        {"page": 1001},
        {"min_similarity": 1.5},
        {"posted_days": -1},
        {"seen_days": 0},
        {"sort": "arbitrary"},
        {"offer_type": "arbitrary"},
    ],
)
def test_expensive_or_invalid_search_parameters_are_bounded(values):
    with pytest.raises(ValidationError):
        SearchFilters.model_validate(values)


@pytest.mark.parametrize(("sent", "used"), [(0, 0.75), ("0.6", 0.75), (0.8, 0.8)])
def test_low_similarity_is_raised_to_the_floor_not_rejected(sent, used):
    assert SearchFilters.model_validate({"min_similarity": sent}).min_similarity == used


def test_filters_are_database_predicates_before_retrieval():
    filters = SearchFilters(
        offer_type="ausbildung",
        entry_level=True,
        remote="hybrid",
        employment_type="part_time",
        exclude_staffing=True,
        posted_days=7,
    )
    compiled = and_(*conditions(MagicMock(), filters)).compile(dialect=postgresql.dialect())
    sql = str(compiled)
    assert "jobs.closed_at IS NULL" in sql
    assert "jobs.entry_level IS true" in sql
    assert "jobs.employment_type &&" in sql
    assert "jobs.is_staffing_agency IS NOT true" in sql
    assert {"hybrid"} <= {value for value in compiled.params.values() if isinstance(value, str)}
    assert ["part_time"] in compiled.params.values()
    assert ["ausbildung"] in compiled.params.values()


def test_unknown_or_ambiguous_location_never_silently_ignores_radius():
    db = MagicMock()
    db.scalars.return_value = []
    with pytest.raises(UnknownLocation):
        conditions(db, SearchFilters(location="Unbekannt"))
    places = [
        SimpleNamespace(
            region=region, country="DE", city=f"Neustadt {n}", postal_code=code, lat=n, lon=n
        )
        for n, (region, code) in enumerate([("BW", "70000"), ("BY", "80000")], 48)
    ]
    # Two towns, one postcode each, no population data: a postcode is needed.
    db.scalars.side_effect = [places, []]
    with pytest.raises(UnknownLocation, match="70000 Neustadt 48"):
        conditions(db, SearchFilters(location="Neustadt"))


def test_visible_browser_coordinates_roundtrip_without_city_lookup():
    db = MagicMock()
    filters = SearchFilters(location="48.476123, 8.934567", latitude=48, longitude=9)
    assert filters.location == ""
    assert search_origin(db, filters) == (48.476123, 8.934567)
    assert search_origin(db, SearchFilters.model_validate(filters.model_dump())) == (
        48.476123,
        8.934567,
    )
    db.execute.assert_not_called()
    db.scalars.assert_not_called()
    sql = str(and_(*conditions(db, filters)).compile(dialect=postgresql.dialect()))
    assert "job_locations.lat BETWEEN" in sql
    assert "asin" in sql


def test_editing_browser_location_to_a_city_replaces_the_old_coordinates():
    filters = SearchFilters(location="Rottenburg", latitude=48.47, longitude=8.93)
    assert filters.location == "Rottenburg"
    assert filters.latitude is None and filters.longitude is None


@pytest.mark.parametrize(
    "values",
    [
        {"latitude": 48},
        {"longitude": 9},
        {"latitude": float("nan"), "longitude": 9},
        {"latitude": 91, "longitude": 9},
        {"location": "91, 9"},
        {"location": "48, 181"},
    ],
)
def test_browser_location_requires_finite_coordinates_in_range(values):
    with pytest.raises(ValidationError):
        SearchFilters.model_validate(values)


def test_metadata_serialization_cannot_include_internal_description_or_vector():
    raw = SourceJob(
        "1",
        "Ausbildung IT",
        "Beispiel",
        "Nur intern: Server administrieren.",
        "https://example.org/job/1",
    )
    job = Job(id=uuid4(), **normalize(raw, "personio", [Location("Berlin", country="DE")]).fields)
    job.description_text = "INTERNAL_DESCRIPTION_MUST_NOT_LEAK"
    result = public_job(job)
    assert "description_text" not in result
    assert "embedding" not in result
    assert "content_hash" not in result
    assert "classification_evidence" not in result
    assert "INTERNAL_DESCRIPTION_MUST_NOT_LEAK" not in str(result)
    assert result["canonical_url"] == "https://example.org/job/1"


def test_query_cache_uses_normalized_input_and_eviction_without_loading_real_models(monkeypatch):
    calls = []
    config = Settings(_env_file=None, query_cache_size=1)

    class Model:
        max_seq_length = 0

        def get_embedding_dimension(self):
            return config.embedding_dimensions

        def encode(self, texts, **kwargs):
            calls.append(texts)
            return SimpleNamespace(tolist=lambda: [[float(len(calls))]])

    model = Model()
    constructor = MagicMock(return_value=model)
    original = embeddings.importlib.import_module

    def load(name):
        if name == "torch":
            return SimpleNamespace(set_num_threads=lambda count: None)
        if name == "sentence_transformers":
            return SimpleNamespace(SentenceTransformer=constructor)
        return original(name)

    monkeypatch.setattr(embeddings, "settings", lambda: config)
    monkeypatch.setattr(embeddings.importlib, "import_module", load)
    encoder = embeddings.Encoder()
    assert constructor.call_args.kwargs["local_files_only"] is True
    assert constructor.call_args.kwargs["device"] == "cpu"
    assert encoder.query("Ｃomputer   lernen") == encoder.query("Computer lernen")
    assert calls == [["query: Computer lernen"]]
    encoder.query("Garten")
    encoder.query("Computer lernen")
    assert len(calls) == 3
    assert model.max_seq_length == 512


def test_inference_contention_fails_without_an_unbounded_wait():
    encoder = object.__new__(embeddings.Encoder)
    import threading

    encoder.lock = threading.Lock()
    encoder.lock.acquire()
    try:
        with pytest.raises(embeddings.InferenceBusy):
            encoder.encode(["query"], "query: ")
    finally:
        encoder.lock.release()


def test_blank_location_rows_keep_their_own_radii_and_defaults_roundtrip():
    filters = SearchFilters(
        radius_km=40,
        locations=[" Berlin ", "", "Stuttgart", "", ""],
        location_radii=[10, 25, 30, 25, 25],
        excluded_locations=[" Hamburg ", ""],
    )
    assert filters.locations == ["Berlin", "Stuttgart"]
    assert filters.location_radii == [10, 30]
    assert filters.excluded_locations == ["Hamburg"]
    assert filters.excluded_location_radii == [40]
    assert SearchFilters.model_validate(filters.model_dump()) == filters
    duplicates = SearchFilters(locations=["Berlin", "Berlin"], location_radii=[5, 50])
    assert duplicates.location_radii == [5, 50]


@pytest.mark.parametrize(
    "values",
    [
        {"locations": ["Berlin", "Stuttgart"], "location_radii": [10]},
        {"location_radii": [10]},
        {"locations": ["Berlin"], "location_radii": [501]},
        {"excluded_locations": ["Berlin"], "excluded_location_radii": [0]},
        {"locations": [""] * 6},
        {"excluded_locations": ["Berlin"] * 6},
        {"locations": ["91, 9"]},
        {"excluded_locations": ["48, -181"]},
        {"locations": ["a" * 101]},
        {"regions": ["Deutschland"]},
        {"excluded_regions": ["FR"]},
        {"required_text": ["a"] * 11},
        {"excluded_text": ["a" * 101]},
        {"text_scope": "sql"},
        {"exclude_location_mode": "all"},
    ],
)
def test_new_location_region_and_literal_text_filters_are_bounded(values):
    with pytest.raises(ValidationError):
        SearchFilters.model_validate(values)


def test_regions_and_literal_terms_are_canonicalized_without_dropping_negation():
    filters = SearchFilters(
        regions=["BW", "Baden-Württemberg", "", "DE-BY"],
        excluded_regions=["Land Berlin"],
        required_text=["  Python  ", "", " "],
        excluded_text=["Reisen"],
    )
    assert filters.regions == ["DE-BW", "DE-BY"]
    assert filters.excluded_regions == ["DE-BE"]
    assert filters.required_text == ["Python"]
    assert filters.excluded_text == ["Reisen"]


def test_search_areas_resolve_each_named_origin_once_and_preserve_coordinates(monkeypatch):
    calls = []

    def lookup(db, name):
        calls.append((name, ""))
        return 48.78, 9.18

    monkeypatch.setattr(search_module, "town", lookup)
    filters = SearchFilters(
        location="Stuttgart",
        locations=["Stuttgart", "Berlin"],
        location_radii=[5, 30],
        excluded_locations=["Berlin"],
        excluded_location_radii=[10],
    )
    areas = search_areas(MagicMock(), filters)
    assert calls == [("Stuttgart", ""), ("Berlin", "")]
    assert [(area["label"], area["radius_km"], area["excluded"]) for area in areas] == [
        ("Stuttgart", 25, False),
        ("Stuttgart", 5, False),
        ("Berlin", 30, False),
        ("Berlin", 10, True),
    ]
    gps = search_areas(MagicMock(), SearchFilters(latitude=48.476123, longitude=8.934567))
    assert (gps[0]["lat"], gps[0]["lon"]) == (48.476123, 8.934567)


def test_unknown_excluded_origin_is_not_silently_ignored_even_for_remote_jobs():
    db = MagicMock()
    db.scalars.return_value = []
    with pytest.raises(UnknownLocation, match="Unknown"):
        conditions(db, SearchFilters(excluded_locations=["Unknown"], include_remote_anywhere=True))


def test_geography_uses_same_office_for_workplace_exclusion_and_strict_mode_is_separate():
    options = dict(regions=["BW"], excluded_regions=["BE"], include_remote_anywhere=True)
    sql = str(
        select(Job.id)
        .where(
            *conditions(
                MagicMock(), SearchFilters.model_validate({**options, "countries": ["ANY"]})
            )
        )
        .compile(dialect=postgresql.dialect())
    )
    assert sql.count("EXISTS") == 1
    assert "regexp_replace" in sql and "coalesce" in sql
    assert " OR jobs.remote_type =" in sql
    strict = str(
        select(Job.id)
        .where(
            *conditions(
                MagicMock(),
                SearchFilters.model_validate(
                    {**options, "exclude_location_mode": "job", "countries": ["ANY"]}
                ),
            )
        )
        .compile(dialect=postgresql.dialect())
    )
    assert strict.count("EXISTS") == 2
    assert "AND NOT (EXISTS" in strict


def test_no_geographic_filter_does_not_require_a_location_row():
    sql = str(
        select(Job.id)
        .where(*conditions(MagicMock(), SearchFilters(countries=["ANY"])))
        .compile(dialect=postgresql.dialect())
    )
    assert "job_locations" not in sql


def test_map_point_requirement_is_an_outer_and_that_remote_cannot_bypass():
    filters = SearchFilters(
        regions=["BW"], include_remote_anywhere=True, located_only=True, countries=["ANY"]
    )
    expressions = conditions(MagicMock(), filters)
    assert len(expressions) == 3  # Open job AND geographic union AND a known map point.
    geography = str(expressions[1].compile(dialect=postgresql.dialect()))
    point = str(expressions[2].compile(dialect=postgresql.dialect()))
    assert "OR jobs.remote_type =" in geography
    assert "job_locations.lat IS NOT NULL" in point
    assert "job_locations.lon IS NOT NULL" in point
    assert "remote_type" not in point


def test_remote_anywhere_without_a_positive_area_means_fully_remote_only():
    expressions = conditions(
        MagicMock(), SearchFilters(include_remote_anywhere=True, countries=["ANY"])
    )
    compiled = select(Job.id).where(*expressions).compile(dialect=postgresql.dialect())
    assert "remote" in compiled.params.values()
    assert "jobs.remote_type =" in str(compiled)
    assert "job_locations" not in str(compiled)


def test_literal_text_filters_escape_like_wildcards_and_use_only_requested_fields():
    filters = SearchFilters(
        required_text=["100%_ / Python"], excluded_text=["Reisen"], text_scope="description"
    )
    compiled = (
        select(Job.id)
        .where(*conditions(MagicMock(), filters))
        .compile(dialect=postgresql.dialect())
    )
    sql = str(compiled)
    assert "lower(jobs.description_text) LIKE" in sql
    assert "lower(jobs.title)" not in sql
    assert "ESCAPE '/'" in sql
    assert "100/%/_ // python" in compiled.params.values()
    assert "reisen" in compiled.params.values()


def test_plural_offer_and_hour_filters_trim_blanks_and_deduplicate_valid_choices():
    filters = SearchFilters(
        offer_types=["ausbildung", "praktikum", "ausbildung", ""],
        employment_types=["part_time", " part_time "],
    )
    assert filters.offer_types == ["ausbildung", "praktikum"]
    assert filters.employment_types == ["part_time"]
    assert SearchFilters(offer_types=[""], employment_types=[" "]).offer_types == []


@pytest.mark.parametrize(
    "values",
    [
        {"offer_types": ["invalid"]},
        {"offer_types": ["job"] * 7},
        {"employment_types": ["minijob"]},
        {"employment_types": ["full_time"] * 3},
        {"offer_types": [{"unexpected": "object"}]},
        {"employment_types": "full_time"},
    ],
)
def test_plural_offer_and_hour_filters_reject_invalid_or_oversized_choices(values):
    with pytest.raises(ValidationError):
        SearchFilters.model_validate(values)


def test_legacy_and_plural_choices_union_within_groups_but_keep_other_filters_and():
    filters = SearchFilters(
        offer_type="ausbildung",
        offer_types=["praktikum"],
        employment_type="full_time",
        employment_types=["part_time"],
        regions=["BW"],
        include_remote_anywhere=True,
        required_text=["Python"],
        countries=["ANY"],
    )
    predicates = conditions(MagicMock(), filters)
    compiled = select(Job.id).where(*predicates).compile(dialect=postgresql.dialect())
    assert ["ausbildung", "praktikum"] in compiled.params.values()
    assert ["full_time", "part_time"] in compiled.params.values()
    assert "jobs.offer_type IN" in str(compiled)
    assert "jobs.employment_type &&" in str(compiled)
    assert "jobs.employment_type @>" not in str(compiled)
    assert len(predicates) == 5  # Open AND offer OR-group AND hours OR-group AND text AND geo.


def test_company_filters_trim_dedupe_and_match_exact_names_case_insensitively():
    filters = SearchFilters(companies=[" Celonis ", "", "Celonis"], excluded_companies=["Randstad"])
    assert filters.companies == ["Celonis"]
    sql = " ".join(
        str(item.compile(compile_kwargs={"literal_binds": True}))
        for item in conditions(MagicMock(), filters)
    )
    assert "lower(jobs.company_name) IN ('celonis')" in sql
    assert "(lower(jobs.company_name) NOT IN ('randstad'))" in sql
    with pytest.raises(ValueError):
        SearchFilters(companies=[f"c{i}" for i in range(21)])


def test_countries_default_to_dach_or_no_location_and_any_lifts_the_restriction():
    compiled = (
        select(Job.id)
        .where(*conditions(MagicMock(), SearchFilters()))
        .compile(dialect=postgresql.dialect())
    )
    assert "jobs.countries &&" in str(compiled)
    assert "cardinality(jobs.countries) =" in str(compiled)
    assert ["DE", "AT", "CH", "EU"] in compiled.params.values()
    assert SearchFilters(countries=["nl", "NL", "de"]).countries == ["NL", "DE"]
    assert SearchFilters(countries=["any", "DE"]).countries == ["ANY"]
    with pytest.raises(ValueError):
        SearchFilters(countries=["Germany"])


def test_keyword_only_search_runs_without_an_encoder_or_vector_query():
    db = MagicMock()
    job_id = uuid4()
    db.scalars.side_effect = [[job_id], []]  # full-text ids, then the page's job rows
    found = search_module.search(db, None, SearchFilters(q="Pflege"))
    # No vector query; the only db.execute left is the publisher lookup for the cap.
    assert all("job_embeddings" not in str(c.args[0]) for c in db.execute.call_args_list)
    assert found["ids"] == [job_id]


def test_publisher_cap_spreads_the_top_and_keeps_every_job():
    from jobsearch.search import publisher_groups, spread_publishers

    # Jobs 0-5 from publisher A (boards 1 and 2 are aliases: job 0 is on both), 6-14 others.
    class FakeDb:
        def execute(self, _):
            return [(0, 1), (0, 2), *((j, 1 if j % 2 else 2) for j in range(1, 6))] + [
                (j, 100 + j) for j in range(6, 15)
            ]

    groups = publisher_groups(FakeDb(), list(range(15)))
    assert len({groups[j] for j in range(6)}) == 1  # aliases merged into one publisher
    ranked = [(j, {}) for j in range(15)]
    spread = spread_publishers(ranked, groups, cap=2)
    order = [j for j, _ in spread]
    assert sorted(order) == list(range(15))  # moved down, never out
    assert order[:10] == [0, 1, 6, 7, 8, 9, 10, 11, 12, 13]  # A twice, then the others
    # Next block: only A and one other publisher are left, so it fills up in rank order.
    assert order[10:] == [2, 3, 4, 5, 14]
    moved = {j for j, row in spread if row["moved_for_variety"]}
    assert moved == {2, 3, 4, 5}


def test_saved_search_query_becomes_filters_with_the_bars_extra_words():
    from jobsearch.search import saved_filters

    filters = saved_filters(
        "q=Pflege&locations=T%C3%BCbingen&locations=Reutlingen&radius_km=30&page=7&sort=title_asc",
        "Teilzeit",
    )
    assert filters.q == "Pflege Teilzeit"
    assert filters.locations == ["Tübingen", "Reutlingen"] and filters.radius_km == 30
    assert filters.page == 1 and filters.sort == "title_asc"  # a saved search starts on page 1
    with pytest.raises(ValueError):
        saved_filters("q=" + "x" * 5000)
    with pytest.raises(ValueError):
        saved_filters("radius_km=nonsense")


def test_combined_searches_are_or_merged_and_name_their_sources(monkeypatch):
    from jobsearch.search import search_many

    lists = {"A": [(1, {}), (2, {})], "B": [(3, {}), (2, {})]}
    monkeypatch.setattr(search_module, "rank", lambda db, enc, f: lists[f.q])
    monkeypatch.setattr(search_module, "page_of", lambda db, ranked, page: ranked)
    monkeypatch.setattr(search_module, "publisher_groups", lambda db, ids: {})
    ranked = search_many(None, None, [SearchFilters(q="A"), SearchFilters(q="B")], 1, "relevance")
    order = [job_id for job_id, _ in ranked]
    assert order[0] == 2  # found by both searches
    assert sorted(order) == [1, 2, 3]  # OR: everything either search found, once
    sources = {job_id: row["sources"] for job_id, row in ranked}
    assert sources == {1: [0], 2: [0, 1], 3: [1]}


def test_only_unnarrowed_semantic_searches_take_the_capped_index_path():
    from jobsearch.search import narrowed

    assert not narrowed(SearchFilters(q="Pflege"))
    for filters in [
        SearchFilters(location="Stuttgart"),
        SearchFilters(latitude=48.7, longitude=9.2),
        SearchFilters(regions=["DE-BW"]),
        SearchFilters(companies=["Bosch"]),
    ]:
        assert narrowed(filters)  # few jobs left: exact comparison, nothing capped away
    # A 500 km radius or many states leave most jobs: the capped index path, not a full scan.
    assert not narrowed(SearchFilters(location="Stuttgart", radius_km=500))
    assert not narrowed(
        SearchFilters(location="Stuttgart", locations=["Berlin"], location_radii=[300])
    )
    assert not narrowed(SearchFilters(regions=["DE-BW", "DE-BY", "DE-HE", "DE-NW"]))
