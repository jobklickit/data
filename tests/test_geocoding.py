import math
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from jobsearch.db.models import Company, CrawlRun, JobSource, Place
from jobsearch.ingestion.geocode import german_locations, lookup_places, unique_points
from jobsearch.search import SearchFilters, conditions
from jobsearch.sources.base import CrawlResult, Location, SourceJob


def place(city, postal_code="", lat=52.516666666667, lon=13.383333333333, region="DE-BE"):
    return Place(
        city=city, city_key=city.lower(), postal_code=postal_code, lat=lat, lon=lon, region=region
    )


def database(rows):
    """Tiny row selector: real SQLAlchemy predicates are compiled, with no live database."""
    db = Mock(spec=Session)

    def select_rows(statement):
        params = statement.compile().params
        city = next((value for key, value in params.items() if key.startswith("city_key_")), None)
        code = next(
            (value for key, value in params.items() if key.startswith("postal_code_")), None
        )
        return [
            row
            for row in rows
            if (city is None or row.city_key == city) and (code is None or row.postal_code == code)
        ]

    db.scalars.side_effect = select_rows
    return db


def test_city_lookup_prefers_city_point_over_unrelated_postal_area_centroids():
    city = place("Berlin")
    db = database([city, place("Berlin", "10115", lat=52.53), place("Berlin", "14199", lat=52.45)])
    assert lookup_places(db, city="Berlin") == [city]
    result = german_locations(db, [Location("Berlin")])[0]
    assert result.lat == city.lat
    assert result.precision == "city_point"


def test_exact_postcode_is_preferred_and_remains_distinct_from_city_fallback():
    city = place("Berlin")
    postal = place("Berlin", "10115", lat=52.53, lon=13.38)
    db = database([city, postal])
    result = german_locations(db, [Location("Berlin", postal_code="10115")])[0]
    assert (result.lat, result.lon) == (postal.lat, postal.lon)
    assert result.precision == "postal_centroid"
    fallback = german_locations(db, [Location("Berlin", postal_code="14199")])[0]
    assert (fallback.lat, fallback.lon) == (city.lat, city.lon)
    assert fallback.postal_code == "14199"  # Source fact retained, precision not invented.
    assert fallback.precision == "city_point"


def test_explicitly_foreign_country_is_never_inferred_from_a_german_city_name():
    db = database([place("Berlin")])
    assert german_locations(db, [Location("Berlin", country="US")]) == []
    db.scalars.assert_not_called()


def test_unmapped_explicit_german_location_is_preserved_without_invented_coordinates():
    result = german_locations(database([]), [Location("Unmapped Small Town", country="DE")])
    assert len(result) == 1
    assert result[0].city == "Unmapped Small Town"
    assert result[0].lat is None
    assert result[0].precision == "unknown"


@pytest.mark.parametrize("suffix", ["Germany", "Deutschland", "DE", "DEU"])
def test_country_suffix_retains_unmapped_german_town_without_coordinates(suffix):
    result = german_locations(database([]), [Location(f"Unmapped Small Town, {suffix}")])
    assert len(result) == 1
    assert result[0].city == "Unmapped Small Town"
    assert result[0].country == "DE"
    assert result[0].lat is None and result[0].lon is None
    assert result[0].precision == "unknown"


def test_unmapped_location_without_german_country_evidence_is_not_assumed_german():
    assert german_locations(database([]), [Location("Unmapped Small Town")]) == []


@pytest.mark.parametrize("coordinate", [math.nan, math.inf, -91, 91])
def test_invalid_source_coordinates_fall_back_to_offline_city_point(coordinate):
    city = place("Berlin")
    result = german_locations(
        database([city]),
        [
            Location("Berlin", country="DE", lat=coordinate, lon=13.4, precision="source"),
        ],
    )[0]
    assert (result.lat, result.lon) == (city.lat, city.lon)
    assert result.precision == "city_point"


def test_valid_workplace_coordinates_and_clean_address_are_preserved():
    result = german_locations(
        database([place("Berlin")]),
        [
            Location(
                "Berlin",
                country="DE",
                lat=52.521,
                lon=13.405,
                precision="source",
                street_address="<p>Musterstraße 12</p>",
            )
        ],
    )[0]
    assert result.lat == 52.521
    assert result.lon == 13.405
    assert result.street_address == "Musterstraße 12"
    assert result.precision == "source"
    assert result.region == "DE-BE"


def test_explicit_state_is_canonicalized_without_coordinate_or_city_coverage():
    result = german_locations(
        database([]), [Location("Small town", country="DE", region="Baden-Württemberg")]
    )[0]
    assert result.region == "DE-BW"
    assert result.lat is None and result.lon is None


def test_ambiguous_city_does_not_invent_a_state_for_source_coordinates():
    result = german_locations(
        database([place("Neustadt", region="DE-BW"), place("Neustadt", region="DE-BY")]),
        [Location("Neustadt", country="DE", lat=48.5, lon=9.1, precision="source")],
    )[0]
    assert result.region is None
    assert result.lat == 48.5 and result.precision == "source"


def test_duplicate_alias_coordinates_do_not_skew_radius_origin():
    a = place("Berlin", "10115")
    b = place("Berlin City", "10115")
    c = place("Berlin", "10117", lat=52.52)
    assert len(unique_points([a, b, c])) == 2


def test_country_suffix_is_checked_before_german_city_name_lookup():
    assert (
        german_locations(
            database([place("Berlin")]),
            [
                Location("Berlin, Connecticut, United States"),
            ],
        )
        == []
    )


def test_foreign_source_coordinates_do_not_turn_berlin_us_into_a_german_workplace():
    assert (
        german_locations(
            database([place("Berlin")]),
            [
                Location("Berlin", lat=41.62, lon=-72.75, precision="source"),
            ],
        )
        == []
    )


def test_explicit_german_country_with_outside_coordinates_uses_local_fallback():
    city = place("Berlin")
    result = german_locations(
        database([city]),
        [
            Location("Berlin", country="DE", lat=0, lon=0, precision="source"),
        ],
    )[0]
    assert (result.lat, result.lon) == (city.lat, city.lon)
    assert result.precision == "city_point"


def test_postcode_search_does_not_confuse_iso_and_geonames_state_names():
    rows = [
        place("Stuttgart", "70173", lat=48.78, lon=9.18, region="Baden-Württemberg"),
        place("Stuggart", "70173", lat=48.78, lon=9.18, region="DE-BW"),
    ]
    # Same physical place with source-specific region names must remain searchable.
    assert conditions(database(rows), SearchFilters(location="70173"))


def test_unresolved_live_location_does_not_mean_source_job_disappeared(monkeypatch):
    from jobsearch.ingestion.store import persist

    previous_seen = datetime.now(UTC) - timedelta(days=1)
    source = JobSource(
        company_id=1,
        source_job_id="live-job",
        job_id=uuid4(),
        canonical_url="https://example.org/jobs/live-job",
        snapshot={},
        last_seen_at=previous_seen,
        closed_at=None,
        last_run_id=1,
    )
    company = Company(
        id=1,
        name="Employer",
        ats_type="personio",
        board_url="https://example.org/xml",
        discovery_source="seed",
    )
    run = CrawlRun(id=2, company_id=1, scope=company.board_url)
    db = Mock(spec=Session)
    db.get.return_value = source
    db.scalars.return_value = []
    monkeypatch.setattr("jobsearch.ingestion.store.german_locations", lambda db, locations: [])
    raw = SourceJob(
        "live-job",
        "Junior IT",
        "Employer",
        "Repair computers.",
        source.canonical_url,
        locations=[Location("Unknown small town")],
    )
    summary = persist(db, company, run, CrawlResult([raw], complete=True))
    assert source.closed_at is None
    assert source.last_run_id == run.id
    assert source.last_seen_at > previous_seen
    assert summary["seen"] == 1
    assert summary["accepted"] == 0
    assert summary["skipped_no_german_location"] == 1
