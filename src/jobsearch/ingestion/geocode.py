import math
import re
from collections import Counter
from dataclasses import replace

from sqlalchemy import func, or_, select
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
    "DE": (("de", "deu", "deutschland", "germany", "deutschlandweit"), (47.0, 55.2, 5.5, 15.5)),
    "AT": (
        ("at", "aut", "österreich", "oesterreich", "austria", "österreichweit"),
        (46.3, 49.1, 9.4, 17.3),
    ),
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
    # ponytail: hand list of names seen in unresolved feeds (Nov 2026); a GeoNames
    # countryInfo import if unknown countries stay frequent.
    "slovakia": "SK",
    "slowakei": "SK",
    "hungary": "HU",
    "ungarn": "HU",
    "romania": "RO",
    "rumänien": "RO",
    "bulgaria": "BG",
    "greece": "GR",
    "griechenland": "GR",
    "croatia": "HR",
    "kroatien": "HR",
    "slovenia": "SI",
    "serbia": "RS",
    "ukraine": "UA",
    "estonia": "EE",
    "latvia": "LV",
    "lithuania": "LT",
    "iceland": "IS",
    "malta": "MT",
    "cyprus": "CY",
    "türkei": "TR",
    "turkey": "TR",
    "türkiye": "TR",
    "scotland": "GB",
    "wales": "GB",
    "northern ireland": "GB",
    "great britain": "GB",
    "norwegen": "NO",
    "finnland": "FI",
    "irland": "IE",
    "spain (remote)": "ES",
    "españa": "ES",
    "brasil": "BR",
    "china": "CN",
    "taiwan": "TW",
    "south korea": "KR",
    "korea": "KR",
    "pakistan": "PK",
    "philippines": "PH",
    "vietnam": "VN",
    "thailand": "TH",
    "indonesia": "ID",
    "malaysia": "MY",
    "hong kong": "HK",
    "new zealand": "NZ",
    "south africa": "ZA",
    "nigeria": "NG",
    "kenya": "KE",
    "egypt": "EG",
    "saudi arabia": "SA",
    "qatar": "QA",
    "argentina": "AR",
    "chile": "CL",
    "colombia": "CO",
    "peru": "PE",
    "costa rica": "CR",
    "u.s.": "US",
    "u.s.a.": "US",
    "north america": "US",
    # Broad regions match individual European countries only for remote jobs.
    "europe": "EU",
    "europa": "EU",
    "european union": "EU",
    "emea": "EU",
    "dach": "EU",
}
US_STATES = {
    "alabama": "AL",
    "alaska": "AK",
    "arizona": "AZ",
    "arkansas": "AR",
    "california": "CA",
    "colorado": "CO",
    "connecticut": "CT",
    "delaware": "DE",
    "florida": "FL",
    "hawaii": "HI",
    "idaho": "ID",
    "illinois": "IL",
    "indiana": "IN",
    "iowa": "IA",
    "kansas": "KS",
    "kentucky": "KY",
    "louisiana": "LA",
    "maine": "ME",
    "maryland": "MD",
    "massachusetts": "MA",
    "michigan": "MI",
    "minnesota": "MN",
    "mississippi": "MS",
    "missouri": "MO",
    "montana": "MT",
    "nebraska": "NE",
    "nevada": "NV",
    "new hampshire": "NH",
    "new jersey": "NJ",
    "new mexico": "NM",
    "new york": "NY",
    "north carolina": "NC",
    "north dakota": "ND",
    "ohio": "OH",
    "oklahoma": "OK",
    "oregon": "OR",
    "pennsylvania": "PA",
    "rhode island": "RI",
    "south carolina": "SC",
    "south dakota": "SD",
    "tennessee": "TN",
    "texas": "TX",
    "utah": "UT",
    "vermont": "VT",
    "virginia": "VA",
    "washington": "WA",
    "west virginia": "WV",
    "wisconsin": "WI",
    "wyoming": "WY",
    "district of columbia": "DC",
}
US_STATE_PARTS = (set(US_STATES.values()) | {"GA"}) - {"DE"}
# "Annapolis, MD", "Mountain View, CA (Remote)"; not DE (Germany) or anything after a city
# a DACH place lookup already resolved.
US_STATE_CODE = re.compile(r",\s*(" + "|".join(sorted(US_STATE_PARTS)) + r")\b(?!-)")
# "57 Spring Gardens, Manchester, M2 2BY", "London EC1A 1BB".
UK_POSTCODE = re.compile(r"\b[A-Z]{1,2}\d[A-Z\d]? ?\d[A-Z]{2}\b")
FOREIGN = set(FOREIGN_CODES)
# European ISO codes (EU: a stated Europe-wide region): boards with open jobs only
# outside these are crawled less often.
EUROPE = frozenset(
    "EU AD AL AT BA BE BG BY CH CY CZ DE DK EE ES FI FO FR GB GI GR HR HU IE IS IT LI LT LU LV MC "
    "MD ME MK MT NL NO PL PT RO RS SE SI SK SM UA VA XK".split()
)


def us_state(part: str) -> bool:
    """Whether a part of a place text is a US state: "PA", "Washington". Not "New York":
    "Berlin, New York" lists two cities."""
    return part in US_STATE_PARTS or (part.casefold() in US_STATES and part != "New York")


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
CITY_ALIASES = {
    "vienna": ("AT", "Wien"),
    "zurich": ("CH", "Zürich"),
    "munich": ("DE", "München"),
    "cologne": ("DE", "Köln"),
    "nuremberg": ("DE", "Nürnberg"),
    "geneva": ("CH", "Genève"),
}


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


def centroid(rows: list) -> tuple[float, float]:
    rows = unique_points(rows)
    return sum(p.lat for p in rows) / len(rows), sum(p.lon for p in rows) / len(rows)


def named_like(city: str, name: str) -> bool:
    """ "Frankfurt" names "Frankfurt am Main" and "Frankfurt (Oder)", not "Frankfurter Allee"."""
    city, name = city.lower(), name.lower()
    return bool(name) and (city == name or city.startswith((name + " ", name + "(")))


def kilometres(a: tuple[float, float], b: tuple[float, float]) -> float:
    (lat1, lon1), (lat2, lon2) = (map(math.radians, point) for point in (a, b))
    h = (
        math.sin((lat2 - lat1) / 2) ** 2
        + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    )
    return 6371 * 2 * math.asin(math.sqrt(min(1.0, h)))


DACH = ("DE", "AT", "CH")
# A name meant for one town: the largest by population at least twice the next one (a town
# missing from world_cities is smaller than its smallest imported town: 15,000 with GeoNames
# cities15000, 1,000 with cities1000); without population data, the one with at least four
# times the postcodes (Frankfurt am Main 41, Frankfurt (Oder) 4). That is for a search, where
# an unclear name can be asked about. A job's workplace has no one to ask, so only a town
# ten times the next one counts (Frankfurt, Halle, Münster; not Borken, 42,000 vs 12,600).
SIZE_RATIO, POSTCODE_RATIO = 2, 4
WORKPLACE_RATIOS = (10, 10)
WORLD_CITY_KM = 20


def town_places(
    db: Session,
    name: str,
    country: str = "",
    region: str | None = None,
    ratios: tuple[int, int] = (SIZE_RATIO, POSTCODE_RATIO),
) -> tuple[list[Place], list[list]]:
    """The postcode rows of the town a bare name means ("Frankfurt" → Frankfurt am Main,
    "Mülheim" → an der Ruhr, not the village on the Mosel) and every candidate town, largest
    first. No rows chosen when no town clearly stands out (Neustadt, Weil). A stated region
    (ISO code) keeps only its towns: "Halle" in DE-NW is Halle (Westf.)."""
    alias = CITY_ALIASES.get(name.casefold())
    if alias and (not country or country == alias[0]):
        country, name = alias
    key = name.lower()
    query = select(Place).where(
        or_(
            Place.city_key == key,
            Place.city_key.startswith(key + " ", autoescape=True),
            Place.city_key.startswith(key + "(", autoescape=True),
        )
    )
    if country:
        query = query.where(Place.country == country)
    towns: dict[tuple, list] = {}
    for place in db.scalars(query.limit(5000)):
        towns.setdefault((place.country, region_code(place.region), place.city), []).append(place)
    if region:
        towns = {town: rows for town, rows in towns.items() if town[1] == region}
    if len(towns) < 2:
        rows = list(towns.values())
        return (rows[0] if rows else []), rows
    middles = {town: centroid(rows) for town, rows in towns.items()}
    # Population by place, not by name: world_cities keeps one row per name and country
    # ("landsberg" is Landsberg am Lech), so each city goes to the nearest candidate.
    population: dict[tuple, int] = {}
    names = {name.casefold(), *(town[2].casefold() for town in towns)}
    for big in db.scalars(
        select(WorldCity).where(
            WorldCity.name_key.in_(names), WorldCity.country.in_({t[0] for t in towns})
        )
    ):
        distance, nearest = min(
            (kilometres(middles[t], (big.lat, big.lon)), t) for t in towns if t[0] == big.country
        )
        if distance <= WORLD_CITY_KM:
            population[nearest] = max(population.get(nearest, 0), big.population)
    if population:
        unlisted = db.scalar(
            select(func.min(WorldCity.population)).where(WorldCity.country.in_(DACH))
        )
        size = {t: population.get(t, max(1, unlisted or 1)) for t in towns}
        ratio = ratios[0]
    else:
        size = {t: len({p.postal_code for p in rows}) for t, rows in towns.items()}
        ratio = ratios[1]
    ranked = sorted(towns, key=lambda t: -size[t])
    first, second = ranked[:2]
    clear = (first in population or not population) and size[first] >= ratio * size[second]
    return (towns[first] if clear else []), [towns[t] for t in ranked]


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
        # "Malta" alone is the country, not the village in Carinthia ("9854 Malta").
        if not explicit and not loc.postal_code and parts[0].casefold() in FOREIGN:
            continue
        city = parts[0]
        city = re.sub(r"^(?:[A-Z]{1,2}-)?\d{4,5}\s+", "", city)
        if not city:
            continue
        # A country explicitly named by the source is sufficient for text search;
        # an incomplete coordinate lookup must not discard that vacancy.
        places = unique_points(
            lookup_places(db, city=city, postal_code=loc.postal_code or "", country=country or "")
        )
        # "Philadelphia, PA" is no village in Brandenburg; "Herisau, AR" is the canton's.
        if (
            not explicit
            and len(parts) > 1
            and us_state(parts[1])
            and all(p.region != f"CH-{parts[1]}" for p in places)
        ):
            continue
        exact = candidates = places
        code = (loc.postal_code or "").strip()
        if not (code and places and all(p.postal_code == code for p in places)):
            # "63071 Offenbach am Main": the postcode decides; GeoNames says "Offenbach".
            query = select(Place).where(Place.postal_code == code)
            if country:
                query = query.where(Place.country == country)
            coded = [
                p
                for p in (db.scalars(query.limit(50)) if code else ())
                if named_like(p.city, city) or named_like(city, p.city)
            ]
            if len({(p.country, region_code(p.region)) for p in coded}) == 1:
                places = candidates = unique_points(coded)
            else:
                # A bare name ("Frankfurt", "Mülheim"): the clearly larger town, as in search;
                # none when no town stands out ("Neustadt"), never the first exact village.
                stated = region_code(loc.region) if loc.region else None
                chosen, ranked = town_places(db, city, country or "", stated, WORKPLACE_RATIOS)
                if ranked:
                    places = unique_points(chosen)
                    candidates = [p for rows in ranked for p in rows]
        regions = {region_code(p.region) for p in places}
        if country is None:
            countries = {p.country for p in exact or candidates}
            # Same-name places within one country (Frankfurt am Main / Frankfurt (Oder))
            # still fix the country; coordinates below need a single state.
            if not countries or len(countries) != 1:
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
    # "Remote DE", "Remote - EU", "AT (Homeoffice)": a capital code beside a remote word.
    if re.search(r"(?i)remote|home ?office", whole) and (
        match := re.search(r"\b(DE|AT|CH|EU)\b", whole)
    ):
        return match[1]
    # Georgia is also a country: only its code ("Atlanta, GA") counts.
    # A state name only as its own part: "Texas", "Remote - California", not "Crans-Montana".
    parts = {p.strip() for p in re.split(r"[,;(]|\s[-–]\s", whole.casefold().rstrip(")"))}
    if US_STATE_CODE.search(whole) or parts & set(US_STATES):
        return "US"
    if UK_POSTCODE.search(whole):
        return "GB"
    return ""


REMOTE_WORDS = {"remote", "hybrid", "home office", "homeoffice", "field", "office"}


def place_candidates(text: str) -> list[str]:
    """The place inside noisy office strings: "Berlin (Hybrid)", "DE-Berlin",
    "Synapticon HQ - Schönaich", "Böblingen & Remote", "Klünenberg 15, 49401 Damme"."""
    bare = re.sub(r"\s*\([^)]*\)", "", text).strip()
    bare = re.sub(r"^[A-Z]{2}-(?=[A-ZÄÖÜ][a-zäöüß])", "", bare)
    pieces = re.split(r"\s+(?:-|–|&|und|and|/|bei|near)\s+|\s*/\s*|,\s*", bare)
    # A US state stays with its town ("Hospital - Bozeman, Montana") and is no place itself.
    pieces = [
        f"{piece}, {after}" if us_state(after) else piece
        for piece, after in zip(pieces, [*pieces[1:], ""], strict=True)
        if not us_state(piece)
    ]
    postcode = [m[0] for m in re.finditer(r"\b\d{5}\s+[A-ZÄÖÜ][\wäöüß. -]+", bare)]
    return list(dict.fromkeys(p.strip() for p in [bare, *postcode, *pieces] if p.strip()))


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
        # Country-only remote restrictions must not turn into placeless vacancies.
        if loc.country and not (loc.city or "").strip():
            code = country_code(loc.country) or foreign_code(loc.country)
            result.append(Location(city=loc.country, country=code))
            continue
        resolved = supported_locations(db, [loc])
        # A DACH country without a point: the place may sit inside the text, as for a
        # country-less one ("Germany - Frankfurt am Main", "Munich (Hybrid)").
        pointless = loc.country in DACH and all(found.lat is None for found in resolved)
        if (not resolved and not loc.country) or pointless:
            text = clean_text(loc.city or "")
            for candidate in place_candidates(text):
                if candidate == text or candidate.casefold() in REMOTE_WORDS:
                    continue
                found = supported_locations(db, [replace(loc, city=candidate)])
                if found and (not pointless or found[0].lat is not None):
                    resolved = found
                    break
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
        # A DACH place name the postcodes can't settle ("Neustadt": DE or AT) stays
        # unknown; the largest same-named city abroad is no answer.
        known = not country and town_places(db, parts[0])[1]
        city = None if known else world_city(db, parts[0], country)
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
