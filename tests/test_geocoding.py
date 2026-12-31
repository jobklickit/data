import math
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from jobsearch.db.models import Company, CrawlRun, JobSource, Place
from jobsearch.ingestion.geocode import (
    job_locations,
    lookup_places,
    supported_locations,
    unique_points,
)
from jobsearch.search import SearchFilters, search_areas
from jobsearch.sources.base import CrawlResult, Location, SourceJob


def place(city, postal_code="10115", lat=52.516666666667, lon=13.383333333333, region="DE-BE"):
    return Place(
        country="DE",
        city=city,
        city_key=city.lower(),
        postal_code=postal_code,
        lat=lat,
        lon=lon,
        region=region,
    )


def database(rows, cities=()):
    """Tiny row selector: real SQLAlchemy predicates are compiled, with no live database."""
    db = Mock(spec=Session)

    def select_rows(statement):
        params = statement.compile().params
        if "world_cities" in str(statement):
            name = next(v for k, v in params.items() if k.startswith("name_key_"))
            country = next((v for k, v in params.items() if k.startswith("country_")), None)
            matches = [c for c in cities if c.name_key == name and country in (None, c.country)]
            return sorted(matches, key=lambda c: -c.population)[:2]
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


def test_city_lookup_averages_imported_postal_points():
    rows = [place("Berlin", "10115", lat=52.53), place("Berlin", "14199", lat=52.45)]
    db = database(rows)
    assert lookup_places(db, city="Berlin") == rows
    result = supported_locations(db, [Location("Berlin")])[0]
    assert result.lat == pytest.approx(52.49)
    assert result.precision == "city_centroid"


def test_exact_postcode_is_preferred_and_remains_distinct_from_city_fallback():
    city = place("Berlin", "10117")
    postal = place("Berlin", "10115", lat=52.53, lon=13.38)
    db = database([city, postal])
    result = supported_locations(db, [Location("Berlin", postal_code="10115")])[0]
    assert (result.lat, result.lon) == (postal.lat, postal.lon)
    assert result.precision == "postal_centroid"
    fallback = supported_locations(db, [Location("Berlin", postal_code="14199")])[0]
    assert fallback.lat == pytest.approx((city.lat + postal.lat) / 2)
    assert fallback.lon == pytest.approx((city.lon + postal.lon) / 2)
    assert fallback.postal_code == "14199"  # Source fact retained, precision not invented.
    assert fallback.precision == "city_centroid"


def test_explicitly_foreign_country_is_never_inferred_from_a_german_city_name():
    db = database([place("Berlin")])
    assert supported_locations(db, [Location("Berlin", country="US")]) == []
    db.scalars.assert_not_called()


def test_unmapped_explicit_german_location_is_preserved_without_invented_coordinates():
    result = supported_locations(database([]), [Location("Unmapped Small Town", country="DE")])
    assert len(result) == 1
    assert result[0].city == "Unmapped Small Town"
    assert result[0].lat is None
    assert result[0].precision == "unknown"


@pytest.mark.parametrize("suffix", ["Germany", "Deutschland", "DE", "DEU"])
def test_country_suffix_retains_unmapped_german_town_without_coordinates(suffix):
    result = supported_locations(database([]), [Location(f"Unmapped Small Town, {suffix}")])
    assert len(result) == 1
    assert result[0].city == "Unmapped Small Town"
    assert result[0].country == "DE"
    assert result[0].lat is None and result[0].lon is None
    assert result[0].precision == "unknown"


def test_unmapped_location_without_german_country_evidence_is_not_assumed_german():
    assert supported_locations(database([]), [Location("Unmapped Small Town")]) == []


@pytest.mark.parametrize("coordinate", [math.nan, math.inf, -91, 91])
def test_invalid_source_coordinates_fall_back_to_imported_city_centroid(coordinate):
    city = place("Berlin")
    result = supported_locations(
        database([city]),
        [
            Location("Berlin", country="DE", lat=coordinate, lon=13.4, precision="source"),
        ],
    )[0]
    assert (result.lat, result.lon) == (city.lat, city.lon)
    assert result.precision == "city_centroid"


def test_valid_workplace_coordinates_and_clean_address_are_preserved():
    result = supported_locations(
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
    result = supported_locations(
        database([]), [Location("Small town", country="DE", region="Baden-Württemberg")]
    )[0]
    assert result.region == "DE-BW"
    assert result.lat is None and result.lon is None


def test_ambiguous_city_does_not_invent_a_state_for_source_coordinates():
    result = supported_locations(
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
        supported_locations(
            database([place("Berlin")]),
            [
                Location("Berlin, Connecticut, United States"),
            ],
        )
        == []
    )


def test_foreign_source_coordinates_do_not_turn_berlin_us_into_a_german_workplace():
    assert (
        supported_locations(
            database([place("Berlin")]),
            [
                Location("Berlin", lat=41.62, lon=-72.75, precision="source"),
            ],
        )
        == []
    )


def test_explicit_german_country_with_outside_coordinates_uses_local_fallback():
    city = place("Berlin")
    result = supported_locations(
        database([city]),
        [
            Location("Berlin", country="DE", lat=0, lon=0, precision="source"),
        ],
    )[0]
    assert (result.lat, result.lon) == (city.lat, city.lon)
    assert result.precision == "city_centroid"


def test_postcode_search_does_not_confuse_iso_and_geonames_state_names():
    rows = [
        place("Stuttgart", "70173", lat=48.78, lon=9.18, region="Baden-Württemberg"),
        place("Stuggart", "70173", lat=48.78, lon=9.18, region="DE-BW"),
    ]
    # Same physical place with source-specific region names must remain searchable.
    assert search_areas(database(rows), SearchFilters(location="70173"))


def test_unresolved_location_is_kept_as_possibly_european(monkeypatch):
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
    # The board's stored sources; nothing else closes or lacks rules.
    db.scalars.side_effect = [[source], [], []]
    monkeypatch.setattr("jobsearch.ingestion.store.job_locations", lambda db, locations: [])
    monkeypatch.setattr("jobsearch.ingestion.store.refresh_canonical", lambda db, job_ids: None)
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
    # An unknown place may be European: kept.
    assert summary["accepted"] == 1
    assert summary["outside_europe"] == 0


def test_geonames_rows_skip_company_postcodes_and_code_regions():
    from jobsearch.cli import geonames_row

    def row(*fields, accuracy="4"):
        return [*fields, "", "", "", "", "47.5", "9.5", accuracy]

    assert geonames_row(row("DE", "70131", "LBS Süd", "Baden-Württemberg", "01")) is None
    for fields, expected_region in (
        (("DE", "78224", "Singen", "Baden-Württemberg", "BW"), "DE-BW"),
        (("AT", "8000", "Graz", "Steiermark", "06"), "AT-6"),
        (("CH", "8000", "Zürich", "Kanton Zürich", "ZH"), "CH-ZH"),
    ):
        place = geonames_row(row(*fields))
        assert place is not None
        assert place["region"] == expected_region
    helsana = row("CH", "8081", "Zürich Helsana", "Kanton Zürich", "ZH", accuracy="")
    assert geonames_row(helsana) is None
    assert geonames_row(row("FR", "75001", "Paris", "Île-de-France", "11")) is None


def test_austrian_and_swiss_workplaces_are_kept_but_other_countries_are_not():
    wien = place("Wien", lat=48.2, lon=16.37, region="AT-9")
    wien.country = "AT"
    db = database([wien])
    assert supported_locations(db, [Location("Wien, Austria")])[0].country == "AT"
    assert supported_locations(db, [Location("Wien")])[0].country == "AT"
    assert supported_locations(db, [Location("Zürich", country="CH")])[0].country == "CH"
    assert supported_locations(db, [Location("Paris", country="FR")]) == []
    assert supported_locations(db, [Location("Wien, France")]) == []


def test_malta_is_the_country_not_the_village_in_carinthia():

    village = place("Malta", "9854", lat=46.95, lon=13.5, region="AT-2")
    village.country = "AT"
    db = database([village])
    db.execute.return_value.all.return_value = []
    assert [loc.country for loc in job_locations(db, [Location("Malta")])] == ["MT"]
    assert supported_locations(db, [Location("Malta, Austria")])[0].country == "AT"
    assert supported_locations(db, [Location("Malta", country="AT")])[0].country == "AT"
    assert supported_locations(db, [Location("Malta", postal_code="9854")])[0].country == "AT"


def test_job_locations_keep_every_named_workplace():

    berlin = place("Berlin")
    berlin.country = "DE"
    from jobsearch.db.models import WorldCity

    def city(name, country, population, lat=1.0):
        return WorldCity(name_key=name, country=country, population=population, lat=lat, lon=2.0)

    cities = [
        city("munich", "DE", 1_260_000, lat=48.14),
        city("amsterdam", "NL", 741_000),
        city("paris", "FR", 2_100_000),
        city("paris", "US", 25_000),
        city("springfield", "US", 167_000),
        city("springfield", "US2", 155_000),
        city("geneva", "CH", 200_000),
    ]
    result = job_locations(
        database([berlin], cities),
        [
            Location("Berlin"),
            Location("Warszawa", country="PL"),
            Location("Rom, Italien"),
            Location("Paris, France"),
            Location("Dänemark Remote"),
            Location("Munich"),
            Location("Amsterdam"),
            Location("Remote - United States"),
            Location("DEU"),
            Location("Springfield"),
            Location("Geneva, GE"),
            Location("Sankt Gallen, SG"),
            Location(""),
        ],
    )
    assert [(loc.city, loc.country) for loc in result] == [
        ("Berlin", "DE"),
        ("Warszawa", "PL"),
        ("Rom", "IT"),
        ("Paris", "FR"),
        ("Dänemark Remote", "DK"),
        ("Munich", "DE"),
        ("Amsterdam", "NL"),
        ("Remote - United States", "US"),
        ("DEU", "DE"),
        ("Springfield", ""),  # two similar-sized cities: stays unknown
        ("Geneva", "CH"),  # canton GE, not Georgia
        ("Sankt Gallen", ""),  # canton SG, not Singapore: kept as possibly European
    ]
    assert result[0].lat is not None and result[1].lat is None
    assert (result[5].lat, result[5].precision) == (48.14, "city_point")


def test_city_name_maps_to_its_dominant_state():
    from jobsearch.ingestion.geocode import dominant

    def row(region, i):
        p = place("Hamburg", f"2{i:04d}", region=region)
        p.country = "DE"
        return p

    hamburg = [row("DE-HH", i) for i in range(30)] + [row("DE-SH", 99)]
    assert {p.region for p in dominant(hamburg)} == {"DE-HH"}
    neudorf = [row("DE-SN", 1), row("DE-ST", 2), row("DE-BY", 3)]
    assert dominant(neudorf) == neudorf


def test_same_name_places_in_one_country_give_the_country_without_coordinates():
    def row(region, lat):
        p = place("Frankfurt", "", lat=lat, region=region)
        p.country = "DE"
        return p

    db = database([row("DE-HE", 50.11), row("DE-BB", 52.34)])
    [frankfurt] = supported_locations(db, [Location("Frankfurt")])
    assert (frankfurt.country, frankfurt.lat, frankfurt.region) == ("DE", None, None)


def test_jobs_only_outside_europe_are_not_stored(monkeypatch):
    from jobsearch.ingestion.store import persist

    places = {
        "Costa Mesa": [Location("Costa Mesa", country="US")],
        "Berlin": [Location("Berlin", country="DE")],
    }
    monkeypatch.setattr(
        "jobsearch.ingestion.store.job_locations",
        lambda db, locations: [p for loc in locations for p in places[loc.city]],
    )
    stored = []
    monkeypatch.setattr(
        "jobsearch.ingestion.store.normalize",
        lambda raw, *args: stored.append(raw.source_job_id) or (_ for _ in ()).throw(StopIteration),
    )
    company = Company(
        id=1, name="E", ats_type="greenhouse", board_url="https://e/x", discovery_source="s"
    )
    db = Mock(spec=Session)
    db.get.return_value = None
    db.scalars.return_value = []

    def job(job_id, *cities):
        return SourceJob(
            job_id,
            "Engineer",
            "E",
            "Text",
            f"https://e/{job_id}",
            locations=[Location(c) for c in cities],
        )

    us_only, mixed = job("us", "Costa Mesa"), job("mixed", "Costa Mesa", "Berlin")
    try:
        persist(
            db,
            company,
            CrawlRun(id=2, company_id=1, scope="x"),
            CrawlResult([us_only, mixed], complete=True),
        )
    except StopIteration:
        pass
    assert stored == ["mixed"]  # the US-only job never reaches normalization or storage


def test_unresolved_feed_places_name_their_country_or_region():
    from jobsearch.ingestion.geocode import country_in_text, place_candidates

    cases = {
        "China": "CN",
        "Slovakia": "SK",
        "Texas": "US",
        "Annapolis, MD": "US",
        "Remote - California": "US",
        "57 Spring Gardens, Manchester, M2 2BY": "GB",
        "Remote - Europe": "EU",
        "EMEA": "EU",
        "deutschlandweit": "DE",
        "Crans-Montana": "",
        "Georgia": "",
        "Remote": "",
        "Worldwide - Remote": "",  # unknown: often a US company's "anywhere in the US"
        "Remote US": "US",  # remote, but only from the US: never in a DACH search
        "Remote (US only)": "US",
        "Remote DE": "DE",
        "Remote - EU": "EU",
        "Detmold Homeoffice": "",  # "de" inside a word is no code
        "Field": "",
        "Berlin, DE": "",
    }
    assert {text: country_in_text(text) for text in cases} == cases
    assert place_candidates("Berlin (Hybrid)") == ["Berlin"]
    assert "Schönaich" in place_candidates("Synapticon HQ - Schönaich")
    assert "49401 Damme" in place_candidates("Klünenberg 15, 49401 Damme")


def test_office_text_states_the_work_model():
    from jobsearch.ingestion.normalize import remote_type

    assert remote_type("Solutions Architect Remote - Europe") == "remote"
    assert remote_type("Engineer Berlin (Hybrid)") == "hybrid"
    assert remote_type("Engineer Cambridge, England") == "unknown"


def test_a_us_state_after_a_town_rules_out_the_same_named_dach_village():
    village = place("Philadelphia", "15859", region="DE-BB")
    canton = place("Herisau", "9100", region="CH-AR")
    canton.country = "CH"
    code = place("IN", "4680", region="AT-4")
    code.country = "AT"
    db = database([village, canton, code, place("Berlin")])

    def countries(text):
        return [loc.country for loc in job_locations(db, [Location(text)])]

    for text in (
        "Philadelphia, PA",
        "Philadelphia, Pennsylvania",
        "Philadelphia, PA, United States",
        "Clinic - Philadelphia, PA",
        "Indianapolis, IN",
    ):
        assert countries(text) == ["US"], text
    assert countries("Philadelphia") == ["DE"]
    assert countries("Herisau, AR") == ["CH"]  # the canton, not Arkansas
    assert countries("Berlin, New York") == ["DE"]  # two cities
    assert countries("Berlin / New York, NY") == ["DE"]
