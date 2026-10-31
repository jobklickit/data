import math
import re
from collections import Counter
from dataclasses import replace

from sqlalchemy import select
from sqlalchemy.orm import Session

from jobsearch.db.models import Place, WorldCity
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


# Countries outside COUNTRIES that sources commonly name, e.g. "Berlin, United States".
# Their jobs are stored with that country (no coordinates) and filtered at search time.
FOREIGN_CODES = {
    "united states": "US",
    "united states of america": "US",
    "usa": "US",
    "us": "US",
    "united kingdom": "GB",
    "uk": "GB",
    "england": "GB",
    "canada": "CA",
    "france": "FR",
    "frankreich": "FR",
    "netherlands": "NL",
    "the netherlands": "NL",
    "niederlande": "NL",
    "spain": "ES",
    "spanien": "ES",
    "poland": "PL",
    "polen": "PL",
    "italy": "IT",
    "italien": "IT",
    "portugal": "PT",
    "belgium": "BE",
    "belgien": "BE",
    "luxembourg": "LU",
    "luxemburg": "LU",
    "denmark": "DK",
    "dänemark": "DK",
    "sweden": "SE",
    "schweden": "SE",
    "norway": "NO",
    "finland": "FI",
    "ireland": "IE",
    "czech republic": "CZ",
    "czechia": "CZ",
    "tschechien": "CZ",
    "india": "IN",
    "singapore": "SG",
    "australia": "AU",
    "japan": "JP",
    "brazil": "BR",
    "mexico": "MX",
    "israel": "IL",
    "united arab emirates": "AE",
}
FOREIGN = set(FOREIGN_CODES)
# European ISO codes: boards with open jobs only outside these are crawled less often.
EUROPE = frozenset(
    "AD AL AT BA BE BG BY CH CY CZ DE DK EE ES FI FO FR GB GI GR HR HU IE IS IT LI LT LU LV MC "
    "MD ME MK MT NL NO PL PT RO RS SE SI SK SM UA VA XK".split()
)


def foreign_code(value: str | None) -> str:
    """ISO code for a non-DACH country name or code, else ""."""
    text = (value or "").strip()
    if len(text) == 2 and text.isalpha() and country_code(text) is None:
        return text.upper()
    return FOREIGN_CODES.get(text.casefold(), "")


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
    return dominant(list(db.scalars(query.limit(500))))


def dominant(places: list[Place]) -> list[Place]:
    """A bare city name maps to one state when ≥90% of its postcode rows lie there:
    GeoNames lists one border postcode of Schleswig-Holstein as "Hamburg" too. Names
    spread over several states (Neudorf, Neustadt) stay ambiguous."""
    groups = Counter((p.country, region_code(p.region)) for p in places)
    if len(groups) < 2:
        return places
    (top, count), total = groups.most_common(1)[0], len(places)
    if count / total < 0.9:
        return places
    return [p for p in places if (p.country, region_code(p.region)) == top]


def unique_points(places: list[Place]) -> list[Place]:
    return list({(p.lat, p.lon, region_code(p.region)): p for p in places}.values())


def supported_locations(db: Session, locations: list[Location]) -> list[Location]:
    resolved = []
    for loc in locations:
        country = country_code(loc.country) if loc.country else None
        if loc.country and country is None:
            continue
        # Offices often contain "Berlin, Germany"; don't guess foreign/ambiguous locations.
        parts = [part.strip() for part in clean_text(loc.city or "").split(",")]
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
            # Same-name places within one country (Frankfurt am Main / Frankfurt (Oder))
            # still fix the country; coordinates below need a single state.
            if not places or len(countries) != 1:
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


# Names longer than a code; the longest named one wins, as before precompiling.
COUNTRY_NAMES = {n: c for n, c in FOREIGN_CODES.items() if len(n) > 3} | {
    n: code for code, (aliases, _) in COUNTRIES.items() for n in aliases if len(n) > 3
}
COUNTRY_NAME = re.compile(
    r"(?<![a-zäöü])("
    + "|".join(re.escape(n) for n in sorted(COUNTRY_NAMES, key=len, reverse=True))
    + r")(?![a-zäöü])"
)


def country_in_text(text: str) -> str:
    """Country named by a free-text place: "United States", "DEU", "Remote - United States",
    "Remote-Friendly US (Travel Required)"; "" if none."""
    whole = text.strip()
    if code := foreign_code(whole) or country_code(whole):
        return code
    if name := max(COUNTRY_NAME.findall(whole.casefold()), key=len, default=""):
        return COUNTRY_NAMES[name]
    # Short codes only in capitals, so "de"/"us" inside ordinary words never match.
    if match := re.search(r"\b(USA|US|UK)\b", whole):
        return {"UK": "GB"}.get(match[1], "US")
    return ""


def world_city(db: Session, name: str, country: str = "") -> WorldCity | None:
    """The city a name most likely means: the largest match, if at least twice as large
    as the next one (Paris → FR, not Paris, Texas); restricted to `country` if known."""
    query = select(WorldCity).where(WorldCity.name_key == name.strip().casefold())
    if country:
        query = query.where(WorldCity.country == country)
    rows = list(db.scalars(query.order_by(WorldCity.population.desc()).limit(2)))
    if rows and (len(rows) == 1 or rows[0].population >= 2 * rows[1].population):
        return rows[0]
    return None


def job_locations(db: Session, locations: list[Location]) -> list[Location]:
    """Every workplace a source names: DACH places resolved via the postcode table, other
    cities via GeoNames cities15000 (country and city point), the rest with the country
    the text names, or none. Nothing is dropped here; search filters by country instead."""
    result = []
    for loc in locations:
        resolved = supported_locations(db, [loc])
        if resolved:
            result.extend(resolved)
            continue
        text = clean_text(loc.city or "")
        parts = [part.strip() for part in text.split(",") if part.strip()]
        if not parts:
            continue
        country = foreign_code(loc.country) or (country_code(loc.country) if loc.country else "")
        # Free-text parts need a full name: "GE"/"SG"/"FR" there are usually cantons or
        # states, not Georgia/Singapore/France. world_city settles bare city names.
        country = country or next(
            (code for part in reversed(parts[1:]) if (code := FOREIGN_CODES.get(part.casefold()))),
            "",
        )
        country = country or country_in_text(text) or ""
        city = world_city(db, parts[0], country)
        if city is not None:
            result.append(
                Location(
                    city=parts[0],
                    postal_code=loc.postal_code,
                    country=city.country,
                    lat=city.lat,
                    lon=city.lon,
                    precision="city_point",
                )
            )
            continue
        result.append(Location(city=parts[0], postal_code=loc.postal_code, country=country or ""))
    return list({(loc.city, loc.country, loc.lat, loc.lon): loc for loc in result}.values())
