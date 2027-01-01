from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import MagicMock
from uuid import uuid4

import numpy as np
import pytest
from pydantic import ValidationError

from jobsearch import embeddings, index, title_groups, translations
from jobsearch import search as search_module
from jobsearch.attributes import TAXONOMY
from jobsearch.config import Settings
from jobsearch.db.models import Job
from jobsearch.ingestion.normalize import normalize
from jobsearch.search import (
    SearchFilters,
    UnknownLocation,
    matching,
    public_job,
    search_areas,
    search_origin,
)
from jobsearch.sources.base import Location, SourceJob

NOW = datetime.now(UTC)


def micros(moment):
    return int(moment.timestamp() * 1_000_000)


def an_index(*jobs, described=None):
    """The in-memory index over jobs given as dicts (offices: (lat, lon, region) tuples),
    loaded through index.load from a stand-in database. `described` maps a text filter's
    term to the jobs (positions) whose description the full-text index would match."""
    rows, offices, observed = [], [], []
    for job in jobs:
        job_id = job.get("id", uuid4()).bytes
        posted = job.get("posted")
        rows.append(
            (
                job_id,
                micros(job.get("seen", NOW)),
                None if posted is None else micros(posted),
                job.get("offer", "job"),
                job.get("remote", "onsite"),
                job.get("entry", False),
                job.get("staffing", False),
                "full_time" in job.get("hours", ()),
                "part_time" in job.get("hours", ()),
                job.get("salary"),
                job.get("currency"),
                job.get("period"),
                job.get("countries", ["DE"]),
                job.get("company", "beispiel gmbh"),
                job.get("place", "berlin").lower(),
                job.get("title", "stelle").lower(),
                "content",
                job.get("key"),
                job.get("language", 0),
                micros(job.get("arrived", NOW)),
            )
        )
        offices += [(job_id, *office) for office in job.get("offices", ())]
        observed += [(job_id, code, status) for code, status in job.get("attributes", ())]
    numbers = [(row[0], number) for number, row in enumerate(rows)]
    tables = {
        index.JOBS: rows,
        index.NUMBERS: numbers,
        index.LOCATIONS: offices,
        index.ATTRIBUTES: observed,
    }

    texts = {
        statement: {uid: job.get(key, "") for (uid, *_), job in zip(rows, jobs, strict=True)}
        for statement, key in ((title_groups.SNIPPETS, "snippet"), (translations.TEXTS, "text"))
    }

    def execute(statement, parameters=None, execution_options=None):
        result = MagicMock()
        if statement in texts:
            result.all.return_value = [
                (uid, texts[statement][uid.bytes]) for uid in (parameters or {})["ids"]
            ]
            return result
        result.partitions.return_value = [tables[statement]] if tables.get(statement) else []
        result.scalar.return_value = (
            (described or {}).get((parameters or {}).get("term"), [])
            if statement is search_module.DESCRIPTION or statement is search_module.ANYWHERE
            # The prefix statements get the term without its star; `described` keeps it.
            else (described or {}).get((parameters or {}).get("term", "") + "*", [])
            if statement in (search_module.DESCRIPTION_PREFIX, search_module.ANYWHERE_PREFIX)
            else None
        )
        return result

    db = MagicMock()
    db.execute.side_effect = execute
    db.scalars.return_value = []
    return db, index.load(db)


BW, BE = (48.78, 9.18, "Baden-Württemberg"), (52.52, 13.4, "Berlin")


def passing(db, ix, **filters):
    """Positions of the jobs that pass the filters."""
    return np.flatnonzero(matching(db, ix, SearchFilters.model_validate(filters))).tolist()


def test_fusion_rewards_agreement_and_retains_explanations(monkeypatch):
    db, ix = an_index({}, {}, {})  # 0: vector only, 1: keyword only, 2: both
    found = np.full(3, np.nan)
    monkeypatch.setattr(search_module, "by_meaning", lambda *_: (np.array([0, 2]), found))
    monkeypatch.setattr(search_module, "by_words", lambda *_: np.array([1, 2]))
    monkeypatch.setattr(search_module, "publisher_groups", lambda ix, rows: {})
    ranking = search_module.rank(db, MagicMock(), SearchFilters(q="x"), ix=ix)
    assert ranking.rows[0] == 2
    assert ranking.explanation(2)["vector_rank"] == 2
    assert ranking.explanation(2)["text_rank"] == 2
    assert ranking.explanation(0)["text_rank"] is None
    assert sorted(ranking.rows.tolist()) == [0, 1, 2]


def test_fusion_ties_have_stable_job_id_order(monkeypatch):
    first, second = sorted([uuid4(), uuid4()], key=str)
    db, ix = an_index({"id": second}, {"id": first})
    found = np.full(2, np.nan)
    monkeypatch.setattr(search_module, "by_meaning", lambda *_: (np.array([0]), found))
    monkeypatch.setattr(search_module, "by_words", lambda *_: np.array([1]))
    monkeypatch.setattr(search_module, "publisher_groups", lambda ix, rows: {})
    ranking = search_module.rank(db, MagicMock(), SearchFilters(q="x"), ix=ix)
    assert ranking.ids() == [first, second]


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


def test_every_job_filter_must_pass():
    wanted = dict(
        offer="ausbildung",
        entry=True,
        remote="hybrid",
        hours=["part_time"],
        posted=NOW - timedelta(days=2),
    )
    db, ix = an_index(
        wanted,
        {**wanted, "offer": "job"},
        {**wanted, "entry": False},
        {**wanted, "remote": "onsite"},
        {**wanted, "hours": ["full_time"]},
        {**wanted, "staffing": True},
        {**wanted, "posted": NOW - timedelta(days=30)},
        {**wanted, "posted": None},
    )
    found = passing(
        db,
        ix,
        offer_type="ausbildung",
        entry_level=True,
        remote="hybrid",
        employment_type="part_time",
        exclude_staffing=True,
        posted_days=7,
    )
    assert found == [0]
    assert passing(db, ix) == list(range(8))


def test_unknown_or_ambiguous_location_never_silently_ignores_radius():
    db = MagicMock()
    db.scalars.return_value = []
    with pytest.raises(UnknownLocation):
        search_areas(db, SearchFilters(location="Unbekannt"))
    places = [
        SimpleNamespace(
            region=region, country="DE", city=f"Neustadt {n}", postal_code=code, lat=n, lon=n
        )
        for n, (region, code) in enumerate([("BW", "70000"), ("BY", "80000")], 48)
    ]
    # Two towns, one postcode each, no population data: a postcode is needed.
    db.scalars.side_effect = [places, []]
    with pytest.raises(UnknownLocation, match="70000 Neustadt 48"):
        search_areas(db, SearchFilters(location="Neustadt"))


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
    # The radius applies around the coordinates: a workplace 1 km away, one in Berlin.
    db, ix = an_index({"offices": [(48.48, 8.94, None)]}, {"offices": [BE]}, {})
    assert passing(db, ix, location="48.476123, 8.934567", countries=["ANY"]) == [0]
    db.scalars.assert_not_called()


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


def test_public_job_hides_zero_salary_from_older_imports():
    job = Job(salary_min=0, salary_max=0, salary_currency="EUR", salary_period="month")
    result = public_job(job)
    assert result["salary_min"] is result["salary_max"] is None
    assert result["salary_currency"] is result["salary_period"] is None
    job.salary_max = 5000
    result = public_job(job)
    assert result["salary_min"] is None and result["salary_max"] == 5000
    assert result["salary_currency"] == "EUR" and result["salary_period"] == "month"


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


def test_searches_at_once_take_turns_at_the_model():
    import threading
    import time
    from concurrent.futures import ThreadPoolExecutor

    class SlowModel:
        def encode(self, texts, **options):
            time.sleep(0.06)
            return np.ones((len(texts), 2))

    encoder = object.__new__(embeddings.Encoder)
    encoder.model, encoder.lock = SlowModel(), threading.Lock()
    with ThreadPoolExecutor(4) as pool:
        answers = list(pool.map(lambda q: encoder.encode([q], "query: "), "abcd"))
    assert answers == [[[1.0, 1.0]]] * 4


def test_a_request_waits_for_the_model_only_so_long_in_total(monkeypatch):
    import time
    from contextvars import copy_context

    class BusyLock:  # free again after 0.04 s, every time
        def acquire(self, blocking=True, timeout=0.0):
            if blocking:
                time.sleep(min(timeout, 0.04))
            return blocking and timeout >= 0.04

    monkeypatch.setattr(embeddings, "LOCK_WAIT_SECONDS", 0.1)

    def request(terms):
        for _ in range(terms):
            embeddings.take_turn(BusyLock())

    started = time.monotonic()
    with pytest.raises(embeddings.InferenceBusy):
        copy_context().run(request, 25)
    assert time.monotonic() - started < 0.5  # not 25 waits
    copy_context().run(request, 1)  # the next request starts afresh


def test_inference_contention_fails_without_an_unbounded_wait(monkeypatch):
    monkeypatch.setattr(embeddings, "LOCK_WAIT_SECONDS", 0.05)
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
        {"excluded_text": ["a" * 301]},
        {"required_text": [" oder ".join("a" * 21)]},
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
    db, ix = an_index({"remote": "remote"})
    with pytest.raises(UnknownLocation, match="Unknown"):
        passing(db, ix, excluded_locations=["Unknown"], include_remote_anywhere=True)


def test_geography_uses_same_office_for_workplace_exclusion_and_strict_mode_is_separate():
    db, ix = an_index(
        {"offices": [BW, BE]},  # 0: one office qualifies, another is excluded
        {"offices": [BE]},
        {"offices": [BW]},
        {"remote": "remote"},  # 3: fully remote, no workplace
        {"remote": "remote", "offices": [BE]},
    )
    options = dict(
        regions=["BW"], excluded_regions=["BE"], include_remote_anywhere=True, countries=["ANY"]
    )
    assert passing(db, ix, **options) == [0, 2, 3, 4]
    # Strict mode rejects the whole job for any excluded workplace, remote or not.
    assert passing(db, ix, **options, exclude_location_mode="job") == [2, 3]


def test_no_geographic_filter_does_not_require_a_location_row():
    db, ix = an_index({}, {"offices": [BW]})
    assert passing(db, ix, countries=["ANY"]) == [0, 1]
    # An exclusion alone keeps jobs without any workplace too.
    assert passing(db, ix, excluded_regions=["BW"], countries=["ANY"]) == [0]


def test_map_point_requirement_is_an_outer_and_that_remote_cannot_bypass():
    db, ix = an_index(
        {"offices": [BW]},
        {"remote": "remote"},
        {"remote": "remote", "offices": [(None, None, "Berlin")]},  # a place without a point
        {"remote": "remote", "offices": [BE]},
    )
    options = dict(regions=["BW"], include_remote_anywhere=True, countries=["ANY"])
    assert passing(db, ix, **options) == [0, 1, 2, 3]
    assert passing(db, ix, **options, located_only=True) == [0, 3]


def test_remote_anywhere_without_a_positive_area_means_fully_remote_only():
    db, ix = an_index({"offices": [BW]}, {"remote": "remote"}, {"remote": "hybrid"})
    assert passing(db, ix, include_remote_anywhere=True, countries=["ANY"]) == [1]


def test_title_terms_are_literal_and_description_terms_come_from_the_full_text_index():
    db, ix = an_index(
        {"title": "100%_ / Python Entwicklung"},
        {"title": "100 Prozent Python"},  # % and _ are no wildcards
        {"title": "Steuerberater"},
        {"title": "Reisen"},
        described={"Reisen": [1], "100%_ / Python": [2]},
    )
    assert passing(db, ix, required_text=["100%_ / Python"], text_scope="title") == [0]
    assert passing(db, ix, required_text=["BERATER"], text_scope="title") == [2]  # inside a word
    # Only the requested field: the title "Reisen" is no description match.
    assert passing(db, ix, excluded_text=["Reisen"], text_scope="description") == [0, 2, 3]
    assert passing(db, ix, required_text=["100%_ / Python"], text_scope="description") == [2]
    assert passing(db, ix, required_text=["Reisen"]) == [1, 3]  # both: either field


def test_a_trailing_star_asks_the_full_text_index_for_word_beginnings():
    db, ix = an_index(
        {"title": "Neuroradiologe"},
        {"title": "Pflegefachkraft"},
        {"title": "Fahrer"},
        described={"neuro*": [1], "neuro": []},
    )
    assert passing(db, ix, required_text=["neuro"]) == [0]  # the title; no whole word elsewhere
    assert passing(db, ix, required_text=["neuro*"]) == [0, 1]  # the title match ignores the star
    assert passing(db, ix, required_text=["neuro*"], text_scope="description") == [1]
    assert passing(db, ix, excluded_text=["neuro*"]) == [2]


def test_oder_inside_a_text_filter_accepts_either_and_quotes_keep_a_phrase():
    db, ix = an_index(
        {"title": "Demenzforschung"},
        {"title": "Laborant"},
        {"title": "Fahrer"},
        {"title": "Forschung oder Entwicklung"},
        described={"parkinson*": [1]},
    )
    assert passing(db, ix, required_text=["Demenz oder parkinson*"]) == [0, 1]
    assert passing(db, ix, required_text=["Demenz OR parkinson*", "Labor"]) == [1]
    assert passing(db, ix, excluded_text=["Demenz oder parkinson*"]) == [2, 3]
    assert passing(db, ix, required_text=['"Forschung oder Entwicklung"']) == [3]


def test_posted_days_counts_the_undated_jobs_it_alone_leaves_out():
    db, ix = an_index({"posted": NOW}, {}, {"title": "Fahrer"})

    def undated(**filters):
        return search_module.undated(db, ix, SearchFilters.model_validate(filters))

    assert undated() == 0
    assert undated(posted_days=365) == 2
    assert undated(posted_days=365, required_text=["Fahrer"]) == 1


def test_employer_suggestions_rank_exact_then_prefix_then_substring_without_queries():
    db, ix = an_index(
        *[
            {"company": name}
            for name in [
                "Robert Bosch GmbH",
                "Robert Bosch GmbH",
                "Robert Bosch GmbH",
                "Bosch Engineering",
                "BOSCH ENGINEERING",
                "Bosch",
                "Elsewhere",
            ]
        ]
    )
    db.reset_mock()
    assert ix.suggest_companies(" BOSCH ") == [
        ("Bosch", 1),
        ("Bosch Engineering", 2),
        ("Robert Bosch GmbH", 3),
    ]
    assert ix.suggest_companies("bosch", limit=1) == [("Bosch", 1)]
    assert ix.suggest_companies("   ") == []
    assert ix.suggest_companies("%_") == []
    assert not db.mock_calls


def test_title_suggestions_offer_starts_compounds_and_each_name_once():
    _, ix = an_index({})
    ix.common_titles = [
        "Facharzt für Neurologie",
        "Facharzt Radiologie",
        "Arzthelfer",
        "Mitarbeiter Logistik",
        "Arzt / Ärztin",
        "Ärztin / Arzt",
        "Kinder- und Jugendarzt",
        "Arzthelfer*in",
        "IT-Berater",
        "C++ Entwickler",
    ]
    assert ix.suggest_titles(" ARZT ") == [
        "Arzt",  # what is typed comes first, however rare
        "Arzthelfer",
        "Facharzt",
        "Ärztin / Arzt",
        "Jugendarzt",
    ]
    assert ix.suggest_titles("facharzt") == ["Facharzt für Neurologie", "Facharzt Radiologie"]
    assert ix.suggest_titles("it") == ["IT-Berater"]  # not Mitarbeiter
    assert ix.suggest_titles("c++") == ["C++ Entwickler"]
    assert ix.suggest_titles("arzt", limit=1) == ["Arzt", "Arzthelfer"]
    assert ix.suggest_titles(" ") == ix.suggest_titles("(") == []
    # Places are left for compounds when many titles start with the text.
    ix.common_titles = [*(f"Leiter {n}" for n in "ABCDEF"), "Bauleiter"]
    assert ix.suggest_titles("leiter") == [
        "Leiter A", "Leiter B", "Leiter C", "Bauleiter", "Leiter D", "Leiter E"
    ]  # fmt: skip
    assert index.spelled("it-berater sap", "Junior IT-Berater (m/w/d) SAP") == "IT-Berater SAP"


def test_hints_name_what_a_client_cannot_see_and_stay_silent_otherwise():
    _, ix = an_index({"company": "Robert Bosch GmbH", "title": "Neuroradiologe"})

    def said(found, undated=0, stop_words=(), **filters):
        values = SearchFilters.model_validate(filters)
        return search_module.hints(ix, values, found, undated=undated, stop_words=stop_words)

    assert said(1) == said(0) == []
    assert said(1, companies=["robert bosch gmbh"], required_text=["x"]) == []
    assert "Ähnlich: Robert Bosch GmbH" in said(0, companies=["Bosch"])[0]
    (unknown,) = said(0, companies=["CeGaT"])
    assert "CeGaT" in unknown and "deckt nicht alle Arbeitgeber ab" in unknown
    # Nothing found with a text filter: say how it matches, and that q narrows it further.
    assert len(said(0, q="Forschung", required_text=["Neuro"])) == 2
    (whole_words,) = said(0, required_text=["Neuro"])
    assert "neuro*" in whole_words
    assert said(0, required_text=["neuro*"]) == []
    assert said(0, required_text=["Neuro"], text_scope="title") == []
    assert said(3, q="Forschung", required_text=["Neuro"]) == []
    # Also when something was found: these filters hide jobs or match the wrong ones.
    assert "4 passende Stellen ohne" in said(3, undated=4, posted_days=365)[0]
    assert "Offene Stellen ohne" in said(3, undated=4, posted_days=365, q="Forschung")[0]
    assert "„ALS“" in said(3, stop_words=["ALS"], required_text=["ALS"])[0]


def test_oder_between_keywords_means_either_like_or():
    assert search_module.OR_OPERATOR.sub(" or ", "Demenz oder Alzheimer ODER Parkinson") == (
        "Demenz or Alzheimer or Parkinson"
    )
    assert search_module.OR_OPERATOR.sub(" or ", "Moderator Koder") == "Moderator Koder"


@pytest.mark.parametrize(
    "query, terms",
    [
        (
            "Elektrophysiologie oder Electrophysiology oder Multielectrode Array",
            ["Elektrophysiologie", "Electrophysiology", "Multielectrode Array"],
        ),
        (
            "neuroscience OR Neurowissenschaften OR Neurobiologie OR neurobiology",
            ["neuroscience", "Neurowissenschaften", "Neurobiologie", "neurobiology"],
        ),
        ('"A oder B" or C', ['"A oder B"', "C"]),
    ],
)
def test_alternatives_keep_semantic_results_after_direct_hits(monkeypatch, query, terms):
    db, ix = an_index({}, {}, {})
    encoder = MagicMock()
    encoder.query.return_value = [1.0, 0.0]
    monkeypatch.setattr(search_module, "by_words", lambda *_: np.array([1, 2]))
    monkeypatch.setattr(search_module, "publisher_groups", lambda *_: {})
    monkeypatch.setattr(
        search_module,
        "by_meaning",
        MagicMock(return_value=(np.array([0]), np.array([0.84, np.nan, np.nan]))),
    )
    ranking = search_module.rank(db, encoder, SearchFilters(q=query), ix=ix)
    assert [call.args[0] for call in encoder.query.call_args_list] == terms
    assert ranking.rows.tolist() == [1, 2, 0]
    assert ranking.explanation(0)["similarity"] == 0.84


def test_an_employer_searched_by_name_goes_first_despite_the_publisher_cap(monkeypatch):
    hela = [{"company": "Hela Gewürzwerk GmbH", "title": f"Stelle {i}"} for i in range(5)]
    db, ix = an_index(
        *[{"company": f"Firma {i}", "title": "Projektledare"} for i in range(8)],
        *hela,
        {"company": "Koch Pac-Systeme GmbH", "title": "Mechaniker"},
        {"company": "Michela GmbH", "title": "Koch"},
        {"company": "Gasthof", "title": "Koch (m/w/d)"},
    )
    own = list(range(8, 13))
    everything = np.arange(ix.count)
    monkeypatch.setattr(search_module, "by_words", lambda *_: everything.copy())
    monkeypatch.setattr(
        search_module, "publisher_groups", lambda ix, rows: dict.fromkeys(own, "hela")
    )

    def rows(q, **filters):
        return search_module.rank(db, None, SearchFilters(q=q, **filters), ix=ix).rows.tolist()

    # The others keep their order behind the employer's jobs.
    assert rows("Hela") == own + [row for row in everything if row not in own]
    assert rows('Projektledare oder "Hela"')[:5] == own
    # "Koch" is a job title more often than an employer, and "Hela" is no part of "Michela".
    assert rows("Koch")[:8] == list(range(8))
    assert not ix.at_employer("Koch").any()
    assert np.flatnonzero(ix.at_employer("hela")).tolist() == own


def test_each_alternative_places_its_own_best_jobs_first():
    ix = MagicMock(count=5, id_rank=np.arange(5), matches={})
    # A's similarities are higher throughout. Job 4 is second for B, and too far from A to
    # take a place there.
    similarities = {"A": [0.90, 0.89, 0.88, 0.70, 0.81], "B": [0.70, 0.70, 0.70, 0.84, 0.83]}
    ix.nearest.side_effect = lambda term, rows: (rows, np.array(similarities[term])[rows])
    encoder = MagicMock()
    encoder.query.side_effect = lambda term: term
    args = (ix, encoder, ["A", "B"], np.ones(5, bool), 0.82)
    rows, similarity = search_module.semantic_matches(*args)
    assert rows.tolist() == [0, 3, 1, 4, 2]
    assert similarity[[0, 3, 4]] == pytest.approx([0.90, 0.84, 0.83])
    # More than five alternatives share five vectors.
    encoder.query.reset_mock()
    ix.nearest.side_effect = lambda term, rows: (rows[:0], np.empty(0))
    rows, _ = search_module.semantic_matches(ix, encoder, list("abcdefg"), np.ones(5, bool), 0.82)
    asked = [call.args[0] for call in encoder.query.call_args_list]
    assert asked == ["a b", "c d", "e", "f", "g"] and not len(rows)


def test_title_filters_find_every_spelling_of_phd_and_postdoc():
    titles = ["PhD Student", "Ph.D. position", "Ph. D."]
    titles += ["Post-Doc", "Postdoctoral Fellow", "Post Doc"]
    titles += ["Graph-Datenbank", "Graph Database Engineer", "Post Dortmund"]
    titles += ["Masseur mit Lymphdrainage"]
    db, ix = an_index(*[{"title": title} for title in titles])
    for term, rows in {
        "PhD": [0, 1, 2],
        "Ph.D.": [0, 1, 2],
        "phd student": [0],
        "Ph.D. position": [1],
        "Postdoc": [3, 4, 5],
        "post-doc": [3, 4, 5],
        "Lymphdrainage": [9],
    }.items():
        assert passing(db, ix, required_text=[term], text_scope="title") == rows, term
    assert passing(db, ix, excluded_text=["PhD", "Postdoc"], text_scope="title") == [6, 7, 8, 9]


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
    db, ix = an_index(
        {"offer": "ausbildung", "hours": ["part_time"], "title": "Python", "offices": [BW]},
        {"offer": "praktikum", "hours": ["full_time"], "title": "Python", "remote": "remote"},
        {"offer": "job", "hours": ["full_time"], "title": "Python", "offices": [BW]},
        {"offer": "praktikum", "hours": [], "title": "Python", "offices": [BW]},
        {"offer": "praktikum", "hours": ["full_time"], "title": "Java", "offices": [BW]},
        {"offer": "praktikum", "hours": ["full_time"], "title": "Python", "offices": [BE]},
    )
    found = passing(
        db,
        ix,
        offer_type="ausbildung",
        offer_types=["praktikum"],
        employment_type="full_time",
        employment_types=["part_time"],
        regions=["BW"],
        include_remote_anywhere=True,
        required_text=["Python"],
        text_scope="title",
        countries=["ANY"],
    )
    assert found == [0, 1]  # offer OR-group AND hours OR-group AND text AND geography


def test_company_filters_trim_dedupe_and_match_exact_names_case_insensitively():
    filters = SearchFilters(companies=[" Celonis ", "", "Celonis"], excluded_companies=["Randstad"])
    assert filters.companies == ["Celonis"]
    db, ix = an_index({"company": "CELONIS"}, {"company": "Celonis SE"}, {"company": "Randstad"})
    assert passing(db, ix, companies=["celonis"]) == [0]
    # Some sites put a whole slogan in the name (238 characters, Dec 2026); the website links it.
    assert passing(db, ix, companies=["x" * 238]) == []
    assert passing(db, ix, excluded_companies=["RANDSTAD", "Unbekannt"]) == [0, 1]
    with pytest.raises(ValueError):
        SearchFilters(companies=[f"c{i}" for i in range(21)])


def test_broad_regions_only_match_individual_european_countries_for_remote_work():
    db, ix = an_index(
        {"countries": ["US", "EU"], "remote": "unknown"},
        {"countries": ["EU"], "remote": "hybrid"},
        {"countries": ["EU"], "remote": "onsite"},
        {"countries": ["EU"], "remote": "remote"},
        {"countries": ["EU", "AT"]},
        {"countries": ["US"], "remote": "remote"},
    )
    assert passing(db, ix) == [3, 4]
    assert passing(db, ix, countries=["FR"]) == [3]
    assert passing(db, ix, include_remote_anywhere=True) == [3]
    assert passing(db, ix, countries=["ANY"]) == list(range(6))


def test_countries_default_to_dach_or_no_location_and_any_lifts_the_restriction():
    db, ix = an_index(
        {"countries": ["DE"]},
        {"countries": ["US", "CH"]},
        {"countries": ["EU"], "remote": "remote"},
        {"countries": []},  # no workplace at all
        {"countries": ["US"]},
        {"countries": [""]},  # only an unknown country
    )
    assert passing(db, ix) == [0, 1, 2, 3]
    assert passing(db, ix, countries=["US"]) == [1, 3, 4]  # not European: no EU
    assert passing(db, ix, countries=["ANY"]) == list(range(6))
    assert SearchFilters(countries=["nl", "NL", "de"]).countries == ["NL", "DE"]
    assert SearchFilters(countries=["any", "DE"]).countries == ["ANY"]
    with pytest.raises(ValueError):
        SearchFilters(countries=["Germany"])


CODE = next(iter(TAXONOMY))


def test_attribute_filters_need_the_status_and_no_contradiction():
    db, ix = an_index(
        {"attributes": [(CODE, "present")]},
        {"attributes": [(CODE, "present"), (CODE, "conflicting")]},
        {"attributes": [(CODE, "absent")]},
        {},
    )
    assert passing(db, ix, attributes=[CODE]) == [0]
    assert passing(db, ix, attributes_absent=[CODE]) == [2]


def test_a_degree_the_ad_does_not_state_is_not_required():
    degree = "education.university"
    db, ix = an_index(
        {"attributes": [(degree, "present")]},
        {"attributes": [(degree, "conflicting")]},
        {"attributes": [(degree, "absent")]},
        {},
    )
    assert passing(db, ix, attributes_absent=[degree]) == [2, 3]


def test_on_site_includes_ads_that_name_no_work_model():
    db, ix = an_index(
        {"remote": "onsite"},
        {"remote": "unknown"},
        {"remote": "unknown", "attributes": [("flex.homeoffice", "present")]},
        {"remote": "unknown", "attributes": [("flex.remote", "present")]},
        {"remote": "unknown", "attributes": [("flex.homeoffice", "absent")]},
        {"remote": "hybrid"},
        {"remote": "remote"},
    )
    assert passing(db, ix, remote_modes=["onsite"]) == [0, 1, 4]
    assert passing(db, ix, remote_modes=["onsite", "hybrid"]) == [0, 1, 4, 5]
    assert passing(db, ix, remote_modes=["remote"]) == [6]


def test_sort_orders_put_missing_values_last_and_break_ties_by_id(monkeypatch):
    ids = sorted([uuid4() for _ in range(5)], key=str)
    db, ix = an_index(
        {"id": ids[3], "title": "b", "salary": 10.0, "currency": "EUR", "seen": NOW},
        {"id": ids[1], "title": "a", "salary": None, "seen": NOW - timedelta(days=1)},
        {"id": ids[0], "title": "", "salary": 30.0, "currency": "EUR", "seen": NOW},
        {"id": ids[2], "title": "b", "salary": 20.0, "currency": "CHF", "remote": "hybrid"},
        {"id": ids[4], "title": "c", "salary": 20.0, "currency": "EUR", "remote": "remote"},
    )
    # The database collates text keys; here: plain order.
    monkeypatch.setattr(
        index, "collated", lambda db, values: {v: float(i) for i, v in enumerate(sorted(values))}
    )
    order = lambda sort: ix.order(db, sort).tolist()  # noqa: E731
    assert order("title_asc") == [1, 3, 0, 4, 2]  # equal titles by id; the empty one last
    assert order("title_desc") == [4, 3, 0, 1, 2]
    assert order("salary_desc") == [3, 2, 4, 0, 1]  # by currency, then amount; none last
    assert order("salary_asc") == [3, 0, 4, 2, 1]
    assert order("remote_asc")[:2] == [3, 4]  # hybrid, remote, then on site
    assert order("last_seen")[-1] == 1


def given_vectors(ix, vectors):
    """Put the vectors into the index, a line per job."""
    ix.line, ix.vectors = np.arange(len(vectors), dtype=np.int32), index.quantized(vectors)
    ix.mean = vectors.mean(axis=0).astype(np.float32)
    ix.bits = index.pack((vectors - ix.mean)[:, : vectors.shape[1] // 64 * 64])


def test_meaning_shortlist_holds_the_truly_nearest_jobs(monkeypatch):
    monkeypatch.setattr(index, "WIDE", 2000)
    rng = np.random.default_rng(0)
    count, dimensions = 6000, search_module.settings().embedding_dimensions
    _, ix = an_index(*[{}] * count)
    drift = rng.normal(size=dimensions)  # what all job vectors share
    vectors = rng.normal(size=(count, dimensions)) + 3 * drift
    alike = rng.choice(np.arange(50, count), 20, replace=False)
    vectors[alike] = vectors[7] + rng.normal(size=(20, dimensions))
    vectors /= np.linalg.norm(vectors, axis=1, keepdims=True)
    given_vectors(ix, vectors)
    ix.line[7] = -1
    query = vectors[7] + 0.005 * rng.normal(size=dimensions)
    query /= np.linalg.norm(query)
    exact = vectors @ query
    rows, similarity = ix.nearest(query.tolist(), np.arange(count))
    assert len(rows) == index.WIDE and 7 not in rows  # no vector, never listed
    assert set(alike.tolist()) <= set(rows.tolist())
    # int8 keeps the similarity of the stored vectors.
    np.testing.assert_allclose(similarity, exact[rows], atol=1e-3)
    # A filter that leaves few jobs: all of them are compared.
    assert ix.nearest(query, np.arange(50))[0].tolist() == [*range(7), *range(8, 50)]


def test_keyword_only_search_runs_without_an_encoder_or_vector_query(monkeypatch):
    db, ix = an_index({}, {})
    monkeypatch.setattr(search_module, "by_meaning", MagicMock(side_effect=AssertionError))
    monkeypatch.setattr(search_module, "by_words", lambda *_: np.array([1]))
    monkeypatch.setattr(search_module, "publisher_groups", lambda ix, rows: {})
    ranking = search_module.rank(db, None, SearchFilters(q="Pflege"), ix=ix)
    assert ranking.rows.tolist() == [1]
    assert ranking.explanation(1)["text_rank"] == 1


def test_publisher_cap_spreads_the_top_and_keeps_every_job():
    from jobsearch.search import publisher_groups, spread_publishers

    # Jobs 0-5 from publisher A (boards 1 and 2 are aliases: job 0 is on both), 6-14 others.
    _, ix = an_index(*[{}] * 16)
    listed = [(0, 1), (0, 2), *((j, 1 if j % 2 else 2) for j in range(1, 6))]
    listed += [(j, 100 + j) for j in range(6, 16)]
    ix.source_row, ix.source_board = np.array(listed).T
    groups = publisher_groups(ix, list(range(15)))
    assert sorted(groups) == list(range(15))  # job 15 was not asked for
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
    from jobsearch.search import Ranking, rank_many

    db, ix = an_index({}, {}, {})
    lists = {"A": [0, 1], "B": [2, 1]}
    monkeypatch.setattr(index, "current", lambda db: ix)
    monkeypatch.setattr(search_module, "rank", lambda db, enc, f, ix: Ranking(ix, lists[f.q]))
    monkeypatch.setattr(search_module, "publisher_groups", lambda ix, rows: {})
    merged = rank_many(db, None, [SearchFilters(q="A"), SearchFilters(q="B")], "relevance")
    order = merged.rows.tolist()
    assert order[0] == 1  # found by both searches
    assert sorted(order) == [0, 1, 2]  # OR: everything either search found, once
    assert {row: merged.explanation(row)["sources"] for row in order} == {0: [0], 1: [0, 1], 2: [1]}


def test_a_kind_of_offer_a_search_rules_out_does_not_attract_matches():
    from jobsearch.search import wanted

    assert wanted("Computer reparieren ohne Studium") == "Computer reparieren"
    assert wanted("IT-Support, kein Informatikstudium") == "IT-Support,"
    assert wanted("Handwerk keine Praktika, kein Praktikum") == "Handwerk"
    assert wanted("Lagerhelfer OHNE Ausbildung Hamburg") == "Lagerhelfer Hamburg"
    # What postings say themselves stays, and so does a search with nothing else in it.
    assert wanted("Ohne Erfahrung in der Produktion") == "Ohne Erfahrung in der Produktion"
    assert wanted("ohne Studium") == "ohne Studium"
    assert wanted("Studium ohne NC") == "Studium ohne NC"


def test_grouping_keeps_rank_and_paginates_after_filters(monkeypatch):
    monkeypatch.setattr(search_module, "PAGE_SIZE", 1)
    db, ix = an_index(
        {"key": b"same", "place": "Wien", "countries": ["AT"]},
        {"key": b"same", "place": "Berlin"},
        {"key": b"same", "place": "Stuttgart"},
        {"place": "Stuttgart"},
    )
    filters = SearchFilters(countries=["DE"])
    ranked = search_module.rank(db, None, filters, ix=ix)
    assert sorted(ranked.rows) == [1, 2, 3]
    ranking = search_module.Ranking(ix, [2, 3, 1])
    assert search_module.grouped_page(ranking, 0) == ([2], {2: [1]}, 2, 2)
    assert search_module.grouped_page(ranking, 1) == ([3], {}, 2, 2)
    assert search_module.grouped_page(ranking, 2) == ([], {}, 2, 2)
    assert search_module.grouped_page(search_module.Ranking(ix, []), 0) == ([], {}, 0, 0)


def test_same_place_requisitions_and_unprocessed_jobs_stay_separate():
    _, ix = an_index({"key": b"same"}, {"key": b"same"}, {"key": b"same", "place": "Bonn"}, {}, {})
    assert ix.opportunity.tolist() == list(range(5))


def test_similar_jobs_use_source_vector_after_exclusions(monkeypatch):
    source = uuid4()
    db, ix = an_index(
        dict(id=source, title="Senior DevOps Engineer", key=b"same"),
        dict(key=b"same", place="Hamburg"),
        dict(title="Junior DevOps Engineer"),
        dict(title="Senior DevOps Engineer (m/w/d)"),
        dict(title="Senior DevOps Engineer", staffing=True),
        dict(title="Senior DevOps Engineer", offer="ausbildung"),
    )
    db.execute.side_effect = None
    db.execute.return_value.one_or_none.return_value = ("Senior DevOps Engineer", [0.1, 0.2])

    def closest(ix, vector, passing, floor):
        assert vector == [[0.1, 0.2]] and floor == 0.84
        assert np.flatnonzero(passing).tolist() == [2, 3, 5]
        return np.array([5, 2, 3]), np.array([np.nan, np.nan, 0.89, 0.88, np.nan, 0.89])

    monkeypatch.setattr(search_module, "by_meaning", closest)
    monkeypatch.setattr(search_module, "publisher_groups", lambda ix, rows: {})
    encoder = MagicMock()
    ranked = search_module.rank(
        db,
        encoder,
        SearchFilters(similar_to=source, exclude_staffing=True, min_similarity=0.84),
        ix=ix,
    )
    assert ranked.rows.tolist() == [3, 5, 2]
    assert ranked.explanation(3)["similarity"] == 0.88
    assert ranked.explanation(3)["vector_rank"] == 3
    encoder.query.assert_not_called()


def test_similar_jobs_missing_vector_uses_normalized_title(monkeypatch):
    source = uuid4()
    db, ix = an_index(dict(id=source), dict(title="DevOps Engineer"))
    db.execute.side_effect = None
    db.execute.return_value.one_or_none.return_value = ("Senior DevOps Engineer (m/w/d)", None)

    def words(db, ix, query, passing):
        assert query == "devops engineer"
        assert passing.tolist() == [False, True]
        return np.array([1])

    monkeypatch.setattr(search_module, "by_words", words)
    monkeypatch.setattr(search_module, "publisher_groups", lambda ix, rows: {})
    result = search_module.rank(db, MagicMock(), SearchFilters(similar_to=source), ix=ix)
    assert result.rows.tolist() == [1]
    assert result.explanation(1)["text_rank"] == 1
    assert not search_module.rank(db, None, SearchFilters(similar_to=uuid4()), ix=ix)


def test_generic_title_and_year_do_not_imply_occupational_similarity():
    from jobsearch.similarity import adjustment, role

    care = role("Ausbildung Pflege 2027", "ausbildung")
    sales = role("Ausbildung Verkäufer 2027", "ausbildung")
    assert adjustment(care, sales) == search_module.settings().similar_offer_weight
    assert adjustment(care, care) > adjustment(care, sales)
    assert role("C++ Entwickler", "job") != role("C# Entwickler", "job")


def test_personalization_only_reorders_filtered_results_with_vectors():
    from jobsearch.preferences import personalize, preference_vector

    liked, rejected, closed = uuid4(), uuid4(), uuid4()
    votes = {liked: 1, rejected: -1}
    examples = [(liked, [2, 0]), (rejected, [0, 3])]
    np.testing.assert_allclose(preference_vector(examples, votes), [1, -0.6])
    assert preference_vector([(liked, [0, 0])], votes) is None
    _, ix = an_index({}, {}, {}, {}, {"id": liked}, {"id": rejected})
    given_vectors(ix, np.array([[0, 1], [1, 0], [1, 0], [1, 0], [2, 0], [0, 3]], float))
    ix.line[2] = -1
    ranking = search_module.Ranking(ix, [0, 2, 3])
    personalize(ranking, {**votes, closed: 1})  # a job no longer open has no say
    assert ranking.rows.tolist() == [3, 2, 0]
    assert ranking.explanation(3)["preference_move"] == 2
    assert ranking.explanation(0)["preference_move"] == -2
    assert ranking.explanation(2)["preference_move"] == 0


def test_preference_vectors_never_override_explicit_sort():
    db, ix = an_index({}, {})
    before = db.execute.call_count
    ranking = search_module.rank(
        db, None, SearchFilters(sort="last_seen"), ix=ix, votes={uuid4(): 1}
    )
    assert np.array_equal(ranking.rows, ix.orders["last_seen"])
    assert db.execute.call_count == before


def test_without_text_the_newest_jobs_come_first_not_the_last_checked():
    old, new = NOW - timedelta(days=900), NOW - timedelta(days=1)
    db, ix = an_index({"arrived": old, "seen": NOW}, {"arrived": new, "seen": new})

    def order(**filters):
        return search_module.rank(db, None, SearchFilters(**filters), ix=ix).rows.tolist()

    assert order() == order(sort="newest") == [1, 0]
    assert order(sort="last_seen") == [0, 1]


def test_newest_keeps_loose_matches_behind_the_close_ones(monkeypatch):
    db, ix = an_index(*({"arrived": NOW - timedelta(days=age)} for age in (3, 0, 2, 1)))
    monkeypatch.setattr(search_module, "CLOSE", 1)
    monkeypatch.setattr(search_module, "by_words", lambda *_: np.array([0, 1, 2, 3]))
    # 0 is the best match, 2 has the words in its title, 1 and 3 only somewhere.
    monkeypatch.setattr(
        search_module, "keyword_matches", lambda *_: (np.array([2, 3]), np.array([0.5, 0]), {})
    )
    ranking = search_module.rank(db, None, SearchFilters(q="x", sort="newest"), ix=ix)
    assert ranking.rows.tolist() == [2, 0, 1, 3]


def test_recurring_titles_are_grouped_before_paging_without_merging_opportunities(monkeypatch):
    monkeypatch.setattr(search_module, "PAGE_SIZE", 2)
    body = (
        "Evaluate the quality of generated responses and provide "
        "structured feedback to improve our models in "
    )

    def trainer(language, **kwargs):
        return dict(title="AI Trainers Network - " + language, snippet=body + language, **kwargs)

    db, ix = an_index(
        trainer("Georgian", countries=["GE"]),
        trainer("Kannada"),
        {"title": "Another role"},
        trainer("Traditional Chinese (Taiwan)"),
        trainer("German"),
        trainer("French", company="Another employer"),
        trainer("Russian", remote="remote"),
        trainer("Malay", staffing=True),
        trainer("Serbian", offer="praktikum"),
        {
            "title": "AI Trainers Network - English",
            "snippet": "Teach employees how to handle industrial machines "
            "in a regulated factory setting without supervision.",
        },
    )
    assert ix.opportunity.tolist() == list(range(10))
    assert len(set(ix.display_group[:5])) == 2
    assert ix.display_group[5:].tolist() == list(range(5, 10))
    passing = matching(db, ix, SearchFilters(countries=["DE"]))
    ranking = search_module.Ranking(ix, np.flatnonzero(passing))
    assert search_module.grouped_page(ranking, 0) == ([1, 2], {1: [3, 4]}, 7, 7)
    assert search_module.grouped_page(ranking, 2)[0] == [5, 6]


def test_title_patterns_are_employer_specific_and_need_advertisement_evidence():
    body = (
        "Design novel optical instruments with our international team "
        "and validate the equipment in clinical trials."
    )
    titles = [
        "Orbital Sensing Fellow – Photon",
        "Orbital Sensing Fellow – Radar",
        "English to Serbian (Cyrillic) Review Lead for UI, Marketing & Product Content",
        "English to Ukrainian Review Lead for UI, Marketing & Product Content",
        "Junior Orbital Sensing Fellow",
        "Senior Orbital Sensing Fellow",
        "AI Trainers Network - Kannada",
        "AI Trainers Network - Ukrainian",
    ]
    _, ix = an_index(
        *(
            dict(title=title, snippet=body if i < 6 else "Too short")
            for i, title in enumerate(titles)
        )
    )
    assert ix.display_group[0] == ix.display_group[1]
    assert ix.display_group[2] == ix.display_group[3]
    assert ix.display_group[4:].tolist() == [4, 5, 6, 7]
    members = [dict(title=t) for t in titles[2:4]]
    title_groups.label_variants(members)
    assert (
        members[0]["family_title"] == "English to … Review Lead for UI, Marketing & Product Content"
    )
    assert [item["title_variant"] for item in members] == ["Serbian (Cyrillic)", "Ukrainian"]
    members = [
        dict(title="Speaker Booking Assistant (US-based, Remote)"),
        dict(title="Speaker Booking Assistant (Toronto-based, Remote)"),
    ]
    title_groups.label_variants(members)
    assert members[0]["family_title"] == "Speaker Booking Assistant (…, Remote)"
    assert [item["title_variant"] for item in members] == ["US-based", "Toronto-based"]
    members = [
        dict(title="AI Trainers Network - Georgian"),
        dict(title="AI Trainers Network - Lao"),
    ]
    title_groups.label_variants(members)
    assert members[0]["family_title"] == "AI Trainers Network"
    assert [item["title_variant"] for item in members] == ["Georgian", "Lao"]
    members = [
        dict(title="Ausbildung: Fachinformatiker für Systemintegration (m/w/d)"),
        dict(title="Ausbildung: Fachinformatiker für Digitale Vernetzung (m/w/d)"),
    ]
    title_groups.label_variants(members)
    assert members[0]["family_title"] == "Ausbildung: Fachinformatiker für …"


GERMAN = """Wissenschaftliche Mitarbeit (m/w/d) Kognitive Neurophysiologie
Wir suchen zum 01.03.2027 Verstärkung für die Arbeitsgruppe von Prof. Christian Beste.
Ihre Aufgaben
Sie planen EEG-Studien und werten die Daten mit MATLAB und Python aus.
Sie betreuen die Teilnehmenden und schreiben Berichte für die Förderer.
Ihr Profil
Abgeschlossenes Studium der Psychologie oder Informatik, gern mit Promotion.
Vergütung nach TV-L E13, befristet auf 36 Monate.
Rückfragen beantwortet Paul Wendiggensen."""
ENGLISH = """Research Associate (m/f/d) Cognitive Neurophysiology Lab
We are looking for support in the group of Prof. Christian Beste from 01.03.2027.
Your tasks
You plan EEG studies and analyse the data with MATLAB and Python.
You look after the participants and write reports for the funders.
Your profile
A degree in psychology or computer science, ideally with a doctorate.
Payment according to TV-L E13, limited to 36 months.
Please send questions to Paul Wendiggensen."""


def test_the_german_and_the_english_ad_of_a_vacancy_are_one_result():
    day = datetime(2026, 12, 9, tzinfo=UTC)
    other = (
        "Nursing Assistant\nWe care for our patients on ward 7 and need you.\nYour tasks\n"
        "You help patients to eat and wash.\nYour profile\nYou are friendly.\nApply to Eva Kern."
    )

    def ads(**changes):
        return an_index(
            {
                "title": "Wissenschaftliche Mitarbeit (m/w/d)",
                "language": 5,
                "text": GERMAN,
                "posted": day,
            },
            {"title": "Nursing Assistant", "language": -4, "text": other, "posted": day},
            {
                "title": "Research Associate (m/f/d) Lab",
                "language": -5,
                "text": ENGLISH,
                "posted": day,
                **changes,
            },
        )[1].display_group.tolist()

    assert ads() == [0, 1, 0]
    # Another day, place, employer or kind of offer is another vacancy, as is one language.
    assert ads(posted=day + timedelta(days=1)) == [0, 1, 2]
    assert ads(place="Bonn") == [0, 1, 2]
    assert ads(company="Andere GmbH") == [0, 1, 2]
    assert ads(offer="praktikum") == [0, 1, 2]
    assert ads(language=1) == [0, 1, 2]
    # Two ads that match equally well name no counterpart.
    db, ix = an_index(
        *(
            {"title": title, "language": language, "text": body, "posted": day}
            for title, language, body in (
                ("Mitarbeit", 5, GERMAN),
                ("Associate one", -5, ENGLISH),
                ("Associate two", -5, ENGLISH),
            )
        )
    )
    assert ix.display_group.tolist() == [0, 1, 2]
    members = [
        {"title": "Research Associate (m/f/d) Lab", "language": "Englisch"},
        {"title": "Wissenschaftliche Mitarbeit (m/w/d)", "language": "Deutsch"},
    ]
    title_groups.label_variants(members)
    assert [item["title_variant"] for item in members] == ["Englisch", "Deutsch"]
    assert {item["family_title"] for item in members} == {"Research Associate (m/f/d) Lab"}


def test_an_endless_ad_cannot_exhaust_the_pairing():
    assert len(translations.layout("Zeile\n" * 100_000)) == translations.MOST_LINES


def test_variant_labels_survive_characters_whose_lowercase_is_longer():
    members = [dict(title="Mitarbeiter İzmir Büro"), dict(title="Mitarbeiter Berlin Büro")]
    title_groups.label_variants(members)
    assert [item["title_variant"] for item in members] == ["İzmir", "Berlin"]
    # One title is the whole end of the other: nothing varies on its side, so no label.
    members = [dict(title="Berlin Büro"), dict(title="Mitarbeiter Berlin Büro")]
    title_groups.label_variants(members)
    assert "title_variant" not in members[0]


def test_slow_index_reloads_are_spaced_out(monkeypatch):
    monkeypatch.setattr(index, "refresh", lambda: None)
    monkeypatch.setattr(index, "settings", lambda: SimpleNamespace(index_refresh_seconds=600))
    stop = MagicMock()
    stop.wait.return_value = True
    for serving, seconds, pause in ((object(), 5, 600), (object(), 120, 1080), (None, 0, 15)):
        monkeypatch.setattr(index, "_serving", serving)
        monkeypatch.setattr(index, "_load_seconds", seconds)
        index.keep_fresh(stop)
        stop.wait.assert_called_with(pause)


def test_single_term_keeps_ties_at_the_floor_in_id_order(monkeypatch):
    ix = MagicMock(count=5, id_rank=np.array([2, 1, 0, 4, 3]), matches={})
    ix.nearest.return_value = (np.array([3, 0, 1, 2, 4]), np.array([0.75, 0.75, 0.74, 0.9, 0.75]))
    monkeypatch.setattr(search_module, "SPREAD_LIMIT", 3)
    passing = np.ones(5, bool)
    rows, scores = search_module.by_meaning(ix, ["A"], passing, 0.75)
    assert rows.tolist() == [2, 0, 4]
    np.testing.assert_array_equal(scores, [0.75, np.nan, 0.9, np.nan, 0.75])


@pytest.mark.parametrize("dimensions", [384, 1024, 2000])
def test_vector_normalization_matches_dense_calculation(dimensions):
    rng = np.random.default_rng(42)
    lines = rng.integers(-128, 128, size=(100, dimensions), dtype=np.int8)
    lines[0], lines[1] = 0, -128
    values = lines.astype(np.float32)
    expected = values / np.maximum(np.linalg.norm(values, axis=1, keepdims=True), 1e-30)
    np.testing.assert_array_equal(index.unit(lines), expected)


def test_batched_sign_comparison_preserves_shortlist_and_shared_index(monkeypatch):
    monkeypatch.setattr(index, "WIDE", 17)
    monkeypatch.setattr(index, "CHUNK", 7)
    rng = np.random.default_rng(1)
    ix = index.Index()
    given_vectors(ix, rng.normal(size=(64, 384)).astype(np.float32))
    ix.line[4] = -1
    bits = ix.bits.copy()
    rows = rng.permutation(64)
    query = rng.normal(size=384).astype(np.float32)
    assert ix.mean is not None
    signs = index.pack(query / np.linalg.norm(query) - ix.mean)
    eligible = rows[ix.line[rows] >= 0]
    distance = np.bitwise_count(bits[ix.line[eligible]] ^ signs).sum(axis=1)
    expected = eligible[np.argpartition(distance, index.WIDE)[: index.WIDE]]
    actual, _ = ix.nearest(query, rows)
    np.testing.assert_array_equal(actual, expected)
    np.testing.assert_array_equal(ix.bits, bits)


def test_radius_rejects_box_corners_across_batches(monkeypatch):
    monkeypatch.setattr(index, "CHUNK", 2)
    ix = index.Index()
    ix.lat = np.array([0, np.nan, 0.2, 1, 0.1, 0.2])
    ix.lon = np.array([0, np.nan, 0.2, 0, 0.1, -0.2])
    assert ix.within(0, 0, 25).tolist() == [True, False, False, False, True, False]


def test_reload_reads_only_missing_vectors_in_bounded_batches(monkeypatch):
    db, ix = an_index(*[{} for _ in range(7)])
    ix.mean = np.zeros(384)
    ix.line[:] = [-1, 0, -1, -1, -1, 1, -1]
    monkeypatch.setattr(index, "CHUNK", 2)
    monkeypatch.setattr(index, "chunks", lambda db, stmt, params: [params["ids"]])
    batches = list(index.vector_chunks(db, ix, "current"))
    assert [len(batch) for batch in batches] == [2, 2, 1]
    assert [job for batch in batches for job in batch] == sorted(ix.ids([0, 2, 3, 4, 6]))
    ix.line[:] = 1
    assert list(index.vector_chunks(db, ix, "current")) == []


def test_text_cache_keeps_recent_matches_within_budget(monkeypatch):
    _, ix = an_index()
    monkeypatch.setattr(search_module, "MATCH_BYTES", 8)
    for term in ("one", "two", "one", "three", "oversize"):
        size = 9 if term == "oversize" else 4
        result = search_module.remembered(ix, (term,), lambda size=size: np.ones(size, bool))
        assert result.nbytes == size
    assert list(ix.matches) == [("one",), ("three",)]


@pytest.mark.parametrize("count", [10, 4100])
def test_cached_keyword_order_survives_filters_and_rank_eviction(monkeypatch, count):
    db, ix = an_index(*({"seen": NOW - timedelta(days=i % 4)} for i in range(count)))
    # A title match ruled out by the full text and a job new since the snapshot.
    titles = {n: (n % 5) / 10 for n in range(0, count + 1, 2)}
    found = set(range(1, count + 1))
    monkeypatch.setattr(search_module, "word_matches", lambda *_: (found, titles))
    monkeypatch.setattr(search_module, "SPREAD_LIMIT", 2)
    rows, titled, full = search_module.keyword_matches(db, ix, "test")
    expected = sorted(
        range(1, count), key=lambda n: (-titles.get(n, 0), -ix.last_seen[n], ix.id_rank[n])
    )
    assert rows.tolist() == expected
    assert titled.tolist() == [titles.get(n, 0) > 0 for n in expected]

    db.execute.side_effect = None
    for start in range(0, 6, 2):
        a, b = expected[start : start + 2]
        db.execute.return_value.all.return_value = [(a, 0.1), (b, 0.9)]
        mask = ix.flag([a, b])
        assert search_module.by_words(db, ix, "test", mask).tolist() == [b, a]
        assert len(full) <= 4
        # A repeat needs no rank query, even after evicting old ranks.
        db.execute.reset_mock()
        assert search_module.by_words(db, ix, "test", mask).tolist() == [b, a]
        db.execute.assert_called_once_with(search_module.EAGER)
    assert rows.tolist() == expected


def test_semantic_cache_reuses_only_identical_candidates_vectors_and_floor(monkeypatch):
    _, ix = an_index({}, {}, {})
    given_vectors(ix, np.array([[1.0, 0.0], [0.0, 1.0], [0.8, 0.6]]))
    nearest = MagicMock(wraps=ix.nearest)
    monkeypatch.setattr(ix, "nearest", nearest)
    passing = np.ones(3, bool)
    query = [[1.0, 0.0]]
    first, similarity = search_module.by_meaning(ix, query, passing, 0.5)
    assert first.tolist() == [0, 2]
    first[:] = 1
    similarity[:] = 0
    repeat, scores = search_module.by_meaning(ix, query, passing.copy(), 0.5)
    assert repeat.tolist() == [0, 2]
    assert scores[0] == 1
    assert nearest.call_count == 1
    passing[0] = False
    assert search_module.by_meaning(ix, query, passing, 0.5)[0].tolist() == [2]
    assert search_module.by_meaning(ix, query, passing, 0.9)[0].tolist() == []
    assert search_module.by_meaning(ix, [[0.0, 1.0]], passing, 0.9)[0].tolist() == [1]
    assert nearest.call_count == 4
