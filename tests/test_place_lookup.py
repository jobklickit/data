import re
from contextlib import nullcontext
from zipfile import ZipFile

import pytest
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import Session

from jobsearch.api import app as app_module
from jobsearch.cli import import_places
from jobsearch.db.models import Base, Place, WorldCity
from jobsearch.ingestion.geocode import lookup_places, supported_locations
from jobsearch.search import SearchFilters, search_origin
from jobsearch.sources.base import Location


@pytest.fixture
def places_db():
    """Exercise lookup and suggestion queries against actual rows without a job index."""
    engine = create_engine("sqlite://")
    event.listen(
        engine,
        "connect",
        lambda db, _: db.create_function(
            "regexp_replace", 3, lambda text, old, new: re.sub(old, new, text)
        ),
    )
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


def test_town_suggestions_put_large_towns_first_and_count_villages_of_the_same_name(
    places_db, monkeypatch
):
    Base.metadata.tables["world_cities"].create(places_db.get_bind())
    for code, city, region, lat, lon in (
        ("82335", "Berg", "DE-BY", 47.97, 11.35),
        ("10115", "Berlin", "DE-BE", 52.53, 13.38),
        ("06108", "Halle", "DE-ST", 51.48, 11.97),
        ("37620", "Halle", "DE-NI", 51.99, 9.56),
    ):
        places_db.add(
            Place(country="DE", postal_code=code, city=city, region=region, lat=lat, lon=lon)
        )
    for key, population, lat, lon in (
        ("berlin", 3400000, 52.52, 13.41),
        ("halle", 230000, 51.48, 11.97),
    ):
        places_db.add(
            WorldCity(name_key=key, country="DE", population=population, lat=lat, lon=lon)
        )
    places_db.flush()
    monkeypatch.setattr(app_module, "session", lambda: nullcontext(places_db))

    def suggested(prefix, **options):
        return [item["value"] for item in app_module.place_suggestions(prefix, **options)]

    assert suggested("ber") == ["Berlin", "Berg"]
    assert suggested("berg") == ["Berg"]
    assert suggested("ber", towns=True) == ["Berlin"]
    assert suggested("hal") == ["06108 Halle", "37620 Halle"]
    # The village is left out, but its town still needs the postcode to be found.
    assert suggested("hal", towns=True) == ["06108 Halle"]


def test_towns_are_found_under_the_shorter_and_casefolded_geonames_names(places_db, monkeypatch):
    Base.metadata.tables["world_cities"].create(places_db.get_bind())
    for code, city, lat, lon in (
        ("72108", "Rottenburg am Neckar", 48.48, 8.95),
        ("84056", "Rottenburg an der Laaber", 48.7, 12.03),
        ("4742", "Rotten", 48.23, 13.58),
        ("35390", "Gießen", 50.58, 8.67),
        ("71263", "Weil der Stadt", 48.75, 8.87),
        ("71093", "Weil im Schönbuch", 48.62, 9.06),
        ("16909", "Wittstock/Dosse", 53.16, 12.49),
        ("16909", "Wittstock/Dosse Goldbeck", 53.19, 12.5),
    ):
        places_db.add(
            Place(country="DE", postal_code=code, city=city, region="DE-BW", lat=lat, lon=lon)
        )
    for key, lat, lon in (
        ("rottenburg", 48.476, 8.935),
        ("giessen", 50.587, 8.676),
        ("weil", 48.75, 8.87),
        ("weil der stadt", 48.75, 8.87),
        ("wittstock", 53.16, 12.49),
    ):
        places_db.add(WorldCity(name_key=key, country="DE", population=20000, lat=lat, lon=lon))
    places_db.flush()
    monkeypatch.setattr(app_module, "session", lambda: nullcontext(places_db))

    def towns(prefix, limit=10):
        return [item["value"] for item in app_module.place_suggestions(prefix, limit, towns=True)]

    assert towns("rotten") == ["Rottenburg am Neckar"]  # the other is far from that point
    assert towns("rotten", 1) == ["Rottenburg am Neckar"]  # nor does the village Rotten count
    assert towns("gie") == ["Gießen"]
    assert towns("weil") == ["Weil der Stadt"]
    assert towns("witt") == ["Wittstock/Dosse"]


def test_map_places_resolve_like_a_search_and_name_the_largest_towns_around(places_db, monkeypatch):
    Base.metadata.tables["world_cities"].create(places_db.get_bind())
    for city, key, population, lat, lon in (
        ("Tübingen", "tübingen", 91000, 48.52, 9.05),
        ("Stuttgart", "stuttgart", 630000, 48.78, 9.18),
        ("Rottenburg", "rottenburg", 43000, 48.48, 8.93),
        ("Rottenburg am Neckar", "rottenburg am neckar", 43000, 48.48, 8.93),
        ("Hamburg", "hamburg", 1800000, 53.55, 9.99),
    ):
        places_db.add(
            Place(country="DE", postal_code=key[:5], city=city, region="DE-BW", lat=lat, lon=lon)
        )
        places_db.add(
            WorldCity(name_key=key, country="DE", population=population, lat=lat, lon=lon)
        )
    places_db.flush()
    monkeypatch.setattr(app_module, "session", lambda: nullcontext(places_db))
    view = app_module.web_places(["Tübingen", "Nirgendwo", "48.5, 9.1", "95, 9"], 25)
    assert view["places"][0] == {"lat": 48.52, "lon": 9.05}
    assert "nicht gefunden" in view["places"][1]["error"]
    assert view["places"][2] == {"lat": 48.5, "lon": 9.1}
    assert "error" in view["places"][3]
    # One name per town, largest first; Hamburg is far outside the map.
    assert [town["name"] for town in view["towns"]] == ["Stuttgart", "Tübingen", "Rottenburg"]
    assert app_module.web_places(["Nirgendwo"], 25)["towns"] == []
