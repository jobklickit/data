import math
import re
from dataclasses import replace

from sqlalchemy import select
from sqlalchemy.orm import Session

from jobsearch.db.models import Place
from jobsearch.ingestion.privacy import clean_text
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


# Supported workplace countries: names a source may use, and a conservative bounding box
# (south, north, west, east) that rejects obvious foreign coordinates; not a border test.
# ponytail: three hand-written boxes; derive them from the places table if Europe grows further.
COUNTRIES = {
    "DE": (("de", "deu", "deutschland", "germany"), (47.0, 55.2, 5.5, 15.5)),
    "AT": (("at", "aut", "österreich", "oesterreich", "austria"), (46.3, 49.1, 9.4, 17.3)),
    "CH": (("ch", "che", "schweiz", "switzerland", "suisse", "svizzera"), (45.7, 47.9, 5.8, 10.6)),
}


# Countries outside COUNTRIES that sources commonly append, e.g. "Berlin, United States".
FOREIGN = {
    "united states",
    "united states of america",
    "usa",
    "us",
    "united kingdom",
    "uk",
    "canada",
    "france",
    "frankreich",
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


def country_code(value: str | None) -> str | None:
    folded = (value or "").strip().casefold()
    return next((code for code, (names, _) in COUNTRIES.items() if folded in names), None)


def country_point(country: str, lat: float, lon: float) -> bool:
    south, north, west, east = COUNTRIES[country][1]
    return south <= lat <= north and west <= lon <= east


# GeoNames postal files use local names; job feeds also use these English names.
CITY_ALIASES = {"vienna": ("AT", "Wien"), "zurich": ("CH", "Zürich")}


def lookup_places(
    db: Session, *, city: str = "", postal_code: str = "", country: str = ""
) -> list[Place]:
    alias = CITY_ALIASES.get(city.casefold())
    if alias and (not country or country == alias[0]):
        country, city = alias
    query = select(Place)
    if country:
        query = query.where(Place.country == country)
    if city:
        query = query.where(Place.city_key == city.lower())
    if postal_code:
        exact = list(db.scalars(query.where(Place.postal_code == postal_code).limit(200)))
        if exact or not city:
            return exact
    return list(db.scalars(query.limit(200)))


def unique_points(places: list[Place]) -> list[Place]:
    return list({(p.lat, p.lon, region_code(p.region)): p for p in places}.values())


def supported_locations(db: Session, locations: list[Location]) -> list[Location]:
    resolved = []
    for loc in locations:
        country = country_code(loc.country) if loc.country else None
        if loc.country and country is None:
            continue
        # Offices often contain "Berlin, Germany"; don't guess foreign/ambiguous locations.
        parts = [part.strip() for part in clean_text(loc.city).split(",")]
        if any(part.casefold() in FOREIGN for part in parts[1:]):
            continue
        named = [code for part in parts[1:] if (code := country_code(part))]
        country = country or (named[-1] if named else None)
        explicit = country is not None
        city = parts[0]
        city = re.sub(r"^(?:[A-Z]{1,2}-)?\d{4,5}\s+", "", city)
        if not city:
            continue
        # A country explicitly named by the source is sufficient for text search;
        # an incomplete coordinate lookup must not discard that vacancy.
        places = unique_points(
            lookup_places(db, city=city, postal_code=loc.postal_code or "", country=country or "")
        )
        regions = {region_code(p.region) for p in places}
        if country is None:
            countries = {p.country for p in places}
            if not places or len(regions) != 1 or len(countries) != 1:
                continue
            country = countries.pop()
        result = replace(
            loc,
            city=city,
            country=country,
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
        if valid_source and not country_point(country, loc.lat, loc.lon):
            if not explicit:
                continue
            valid_source = False
        if not valid_source:
            result = replace(result, lat=None, lon=None, precision="unknown")
        if not valid_source and places and len(regions) == 1:
            result = replace(
                result,
                lat=sum(p.lat for p in places) / len(places),
                lon=sum(p.lon for p in places) / len(places),
                region=region_code(places[0].region),
                precision="postal_centroid"
                if loc.postal_code and all(p.postal_code == loc.postal_code for p in places)
                else "city_centroid",
            )
        resolved.append(result)
    return resolved
