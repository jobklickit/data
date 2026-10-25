import math
import re
from dataclasses import replace

from sqlalchemy import select
from sqlalchemy.orm import Session

from jobsearch.db.models import Place
from jobsearch.ingestion.privacy import clean_text
from jobsearch.locations import is_wikidata_city_point
from jobsearch.sources.base import Location


def region_code(value: str | None) -> str | None:
    if not value:
        return None

    def key(text):
        text = text.casefold().replace("ä", "ae").replace("ö", "oe").replace("ü", "ue")
        return re.sub(r"[^a-z]", "", text)

    regions = {
        "BW": ("Baden-Württemberg",),
        "BY": ("Bayern", "Bavaria"),
        "BE": ("Berlin", "Land Berlin"),
        "BB": ("Brandenburg",),
        "HB": ("Bremen",),
        "HH": ("Hamburg",),
        "HE": ("Hessen", "Hesse"),
        "MV": ("Mecklenburg-Vorpommern", "Mecklenburg-Western Pomerania"),
        "NI": ("Niedersachsen", "Lower Saxony"),
        "NW": ("Nordrhein-Westfalen", "North Rhine-Westphalia"),
        "RP": ("Rheinland-Pfalz", "Rhineland-Palatinate"),
        "SL": ("Saarland",),
        "SN": ("Sachsen", "Saxony"),
        "ST": ("Sachsen-Anhalt", "Saxony-Anhalt"),
        "SH": ("Schleswig-Holstein",),
        "TH": ("Thüringen", "Thuringia"),
    }
    for code, names in regions.items():
        if key(value) in {key(name) for name in (code, "DE-" + code, *names)}:
            return "DE-" + code
    return value


def germany_point(lat: float, lon: float) -> bool:
    # Conservative bounding box rejects obvious foreign matches; not an address boundary test.
    return 47.0 <= lat <= 55.2 and 5.5 <= lon <= 15.5


def lookup_places(db: Session, *, city: str = "", postal_code: str = "") -> list[Place]:
    query = select(Place)
    if city:
        query = query.where(Place.city_key == city.lower())
    if postal_code:
        exact = list(db.scalars(query.where(Place.postal_code == postal_code).limit(200)))
        if exact or not city:
            return exact
    if city:
        city_rows = list(db.scalars(query.where(Place.postal_code == "").limit(100)))
        if city_rows:
            return city_rows
    return list(db.scalars(query.limit(200)))


def unique_points(places: list[Place]) -> list[Place]:
    return list({(p.lat, p.lon, region_code(p.region)): p for p in places}.values())


def german_locations(db: Session, locations: list[Location]) -> list[Location]:
    resolved = []
    for loc in locations:
        if loc.country and loc.country.upper() not in {"DE", "DEU", "DEUTSCHLAND", "GERMANY"}:
            continue
        # Offices often contain "Berlin, Germany"; don't guess foreign/ambiguous locations.
        parts = [part.strip() for part in clean_text(loc.city).split(",")]
        foreign = {
            "united states",
            "united states of america",
            "usa",
            "us",
            "united kingdom",
            "uk",
            "canada",
            "france",
            "frankreich",
            "austria",
            "österreich",
            "switzerland",
            "schweiz",
            "netherlands",
            "niederlande",
            "spain",
            "spanien",
            "poland",
            "polen",
            "italy",
            "italien",
            "portugal",
            "belgium",
            "belgien",
        }
        if any(part.casefold() in foreign for part in parts[1:]):
            continue
        # A country explicitly named by the source is sufficient for text search;
        # an incomplete coordinate lookup must not discard that German vacancy.
        explicit_german = bool(loc.country) or parts[-1].casefold() in {
            "de",
            "deu",
            "deutschland",
            "germany",
        }
        city = parts[0]
        city = re.sub(r"^\d{5}\s+", "", city)
        if not city:
            continue
        places = unique_points(lookup_places(db, city=city, postal_code=loc.postal_code or ""))
        regions = {region_code(p.region) for p in places}
        if not explicit_german and (not places or len(regions) != 1):
            continue
        result = replace(
            loc,
            city=city,
            country="DE",
            region=region_code(loc.region),
            street_address=clean_text(loc.street_address) if loc.street_address else None,
        )
        if result.region is None and places and len(regions) == 1:
            result = replace(result, region=region_code(places[0].region))
        valid_source = (
            loc.lat is not None
            and loc.lon is not None
            and math.isfinite(loc.lat)
            and math.isfinite(loc.lon)
            and -90 <= loc.lat <= 90
            and -180 <= loc.lon <= 180
        )
        if valid_source and not germany_point(loc.lat, loc.lon):
            if not explicit_german:
                continue
            valid_source = False
        if not valid_source:
            result = replace(result, lat=None, lon=None, precision="unknown")
        if not valid_source and places and len(regions) == 1:
            is_city = any(
                not p.postal_code or is_wikidata_city_point(p.city, p.postal_code, p.lat, p.lon)
                for p in places
            )
            result = replace(
                result,
                lat=sum(p.lat for p in places) / len(places),
                lon=sum(p.lon for p in places) / len(places),
                region=region_code(places[0].region),
                precision="city_point"
                if is_city
                else ("postal_centroid" if loc.postal_code else "city_centroid"),
            )
        resolved.append(result)
    return resolved
