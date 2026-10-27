from contextlib import nullcontext
from zipfile import ZipFile

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from jobsearch.api import app as app_module
from jobsearch.cli import import_places
from jobsearch.db.models import Base, Place
from jobsearch.ingestion.geocode import lookup_places, supported_locations
from jobsearch.search import SearchFilters, search_origin
from jobsearch.sources.base import Location


@pytest.fixture
def places_db():
    """Exercise lookup and suggestion queries against actual rows without a job index."""
    engine = create_engine("sqlite://")
    Base.metadata.tables["places"].create(engine)
    with Session(engine) as db:
        db.add_all(
            [
                Place(
                    country="AT",
                    postal_code="1010",
                    city="Wien",
                    region="AT-9",
                    lat=48.2,
                    lon=16.37,
                ),
                Place(
                    country="CH",
                    postal_code="8000",
                    city="Zürich",
                    region="CH-ZH",
                    lat=47.37,
                    lon=8.54,
                ),
            ]
        )
        db.flush()
        yield db
    engine.dispose()


@pytest.mark.parametrize(
    "english,local,country,postcode,point",
    [
        ("Vienna", "Wien", "AT", "1010", (48.2, 16.37)),
        ("Zurich", "Zürich", "CH", "8000", (47.37, 8.54)),
    ],
)
def test_english_feed_names_get_coordinates_and_resolve_for_radius_search(
    places_db, english, local, country, postcode, point
):
    for source in (
        Location(english),
        Location(english, country=country),
        Location(f"{english}, {country}", postal_code=postcode),
    ):
        result = supported_locations(places_db, [source])
        assert len(result) == 1
        assert result[0].city == english
        assert result[0].country == country
        assert (result[0].lat, result[0].lon) == point
        expected_precision = "postal_centroid" if source.postal_code else "city_centroid"
        assert result[0].precision == expected_precision
    for value in (english.upper(), f"{country}-{postcode} {english}", local):
        assert search_origin(places_db, SearchFilters(location=value)) == point


@pytest.mark.parametrize("city", ["Vienna", "Zurich"])
def test_aliases_respect_explicit_country_and_foreign_suffixes(places_db, city):
    assert lookup_places(places_db, city=city, country="DE") == []
    assert supported_locations(places_db, [Location(f"{city}, United States")]) == []
    assert supported_locations(places_db, [Location(city, country="US")]) == []


@pytest.mark.parametrize("extension", ["txt", "zip"])
def test_import_replaces_country_with_postal_data_and_preserves_other_countries(
    places_db, monkeypatch, tmp_path, extension
):
    places_db.add_all(
        [
            Place(country="DE", postal_code="", city="Berlin", region="DE-BE", lat=52.52, lon=13.4),
            Place(
                country="DE",
                postal_code="10115",
                city="Berlin",
                region="DE-BE",
                lat=52.52,
                lon=13.4,
            ),
        ]
    )
    places_db.flush()
    row = "\t".join(
        [
            "DE",
            "78224",
            "Singen",
            "Baden-Württemberg",
            "BW",
            "",
            "",
            "",
            "",
            "47.76",
            "8.84",
            "4",
        ]
    )
    source = tmp_path / f"DE.{extension}"
    if extension == "zip":
        with ZipFile(source, "w") as archive:
            archive.writestr("DE.txt", row)
    else:
        source.write_text(row)
    monkeypatch.setattr("jobsearch.cli.session", lambda: nullcontext(places_db))

    assert import_places(source) == 1
    rows = places_db.scalars(select(Place).order_by(Place.country)).all()
    assert [(p.country, p.postal_code, p.city) for p in rows] == [
        ("AT", "1010", "Wien"),
        ("CH", "8000", "Zürich"),
        ("DE", "78224", "Singen"),
    ]
    assert (rows[-1].lat, rows[-1].lon) == (47.76, 8.84)


def test_postcode_suggestions_rank_before_limiting_and_prefer_a_complete_code(
    places_db, monkeypatch
):
    for country, region in (("AT", "AT-3"), ("CH", "CH-GR")):
        for code in range(7010, 7020):
            places_db.add(
                Place(
                    country=country,
                    postal_code=str(code),
                    city=f"{country} Ort {code}",
                    region=region,
                    lat=47.5,
                    lon=9.5,
                )
            )
    for name in ("Stuttgart", "Landeshauptstadt Stuttgart"):
        places_db.add(
            Place(
                country="DE",
                postal_code="70173",
                city=name,
                region="DE-BW",
                lat=48.78,
                lon=9.18,
            )
        )
    places_db.flush()
    monkeypatch.setattr(app_module, "session", lambda: nullcontext(places_db))

    suggestions = app_module.place_suggestions("701")
    assert len(suggestions) == 10
    assert suggestions[0] == {
        "value": "70173 Stuttgart",
        "label": "Baden-Württemberg",
        "lat": 48.78,
        "lon": 9.18,
    }
    assert sum(item["value"] == "70173 Stuttgart" for item in suggestions) == 1
    exact = app_module.place_suggestions("7017")
    assert [item["value"] for item in exact] == [
        "7017 AT Ort 7017",
        "7017 CH Ort 7017",
        "70173 Stuttgart",
    ]
    assert [item["label"] for item in exact[:2]] == ["Österreich", "Schweiz"]
