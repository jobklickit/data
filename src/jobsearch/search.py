import math
import re
import threading
from functools import partial
from typing import Annotated, Literal, get_args, get_origin
from urllib.parse import parse_qs
from uuid import UUID

import numpy as np
from pydantic import BaseModel, Field, ValidationInfo, field_validator, model_validator
from sqlalchemy import Integer, Text, cast, column, func, literal, literal_column, select, text
from sqlalchemy.dialects.postgresql import ARRAY, TSQUERY
from sqlalchemy.orm import Session, load_only

from jobsearch import index
from jobsearch.attributes import TAXONOMY
from jobsearch.config import settings
from jobsearch.db.models import Job, JobEmbedding, JobSearch, Place
from jobsearch.embeddings import Encoder
from jobsearch.index import Index
from jobsearch.ingestion.geocode import (
    DACH,
    EUROPE,
    REGION_IDS,
    REGION_LABELS,
    centroid,
    named_like,
    region_code,
    town_places,
    world_city,
)
from jobsearch.ingestion.opportunities import parse_title
from jobsearch.preferences import personalize
from jobsearch.similarity import SKILL_CHARS, SKILL_WINDOW, adjustment, role, skill_bonus, skill_set
from jobsearch.translations import language

Offer = Literal["job", "ausbildung", "dual", "praktikum", "werkstudent", "trainee"]
RemoteMode = Literal["remote", "hybrid", "onsite"]
EmploymentType = Literal["full_time", "part_time"]
Radius = Annotated[int, Field(ge=1, le=500)]
# Lower end of the website slider; below it a meaning search returns nearly every job.
MIN_SIMILARITY = 0.75
LocationText = Annotated[str, Field(max_length=100)]
TermText = Annotated[str, Field(max_length=300)]
MAX_ALTERNATIVES = 20  # each one is a full-text query
# Only standalone operators outside double-quoted phrases.
OR_OPERATOR = re.compile(r'\s+(?:oder|or)\s+(?=(?:[^"]*"[^"]*")*[^"]*$)', re.I)
SortOrder = Literal[
    "relevance",
    "newest",
    "last_seen",
    "title_asc",
    "title_desc",
    "company_asc",
    "company_desc",
    "location_asc",
    "location_desc",
    "remote_asc",
    "remote_desc",
    "salary_asc",
    "salary_desc",
]


def alternatives(term: str) -> list[str]:
    """What a text filter accepts: "Demenz oder Parkinson*" is either; a phrase that contains
    the word itself stands in quotes ("Forschung oder Entwicklung")."""
    return [re.sub(r'^"(.+)"$', r"\1", some.strip()) for some in OR_OPERATOR.split(term)]


class SearchFilters(BaseModel):
    similar_to: UUID | None = Field(
        None, description="Open job to find alternatives for. A nonempty q starts a text search."
    )
    q: str = Field(
        default="",
        max_length=300,
        description="Free text, matched by keywords and by meaning. A keyword match needs "
        'every word; "or"/"oder" between words accepts either. Jobs close in meaning '
        "to any alternative (min_similarity) match too. Direct matches take priority for "
        "alternatives. Empty: filters alone, newest first.",
    )
    location: str = Field(
        default="",
        max_length=100,
        description="Town or postal code, the centre of radius_km. A place that is unknown "
        "or ambiguous is refused with 422, never ignored.",
    )
    latitude: float | None = Field(None, ge=-90, le=90, allow_inf_nan=False)
    longitude: float | None = Field(None, ge=-180, le=180, allow_inf_nan=False)
    radius_km: int = Field(
        25, ge=1, le=500, description="Straight-line distance around location, in km."
    )
    locations: list[LocationText] = Field(default_factory=list, max_length=5)
    location_radii: list[Radius] = Field(default_factory=list, max_length=5)
    excluded_locations: list[LocationText] = Field(default_factory=list, max_length=5)
    excluded_location_radii: list[Radius] = Field(default_factory=list, max_length=5)
    regions: list[str] = Field(default_factory=list, max_length=16)
    excluded_regions: list[str] = Field(default_factory=list, max_length=16)
    include_remote_anywhere: bool = False
    exclude_location_mode: Literal["workplace", "job"] = "workplace"
    located_only: bool = False
    required_text: list[TermText] = Field(
        default_factory=list,
        max_length=10,
        description="Phrases every job must contain (all of them), ignoring case. "
        '"oder"/"or" inside one accepts either: "Demenz oder Parkinson*". In titles '
        'literally, also inside a longer word; "PhD" and "Postdoc" in any spelling ("Ph.D."). '
        "In descriptions only as whole words in their stemmed form: "
        '"Neuro" does not find "Neurologie" there. End a term with * to match '
        'word beginnings everywhere: "neuro*". With q, a job must pass both.',
    )
    excluded_text: list[TermText] = Field(
        default_factory=list,
        max_length=10,
        description="Phrases no job may contain; matched like required_text.",
    )
    text_scope: Literal["both", "title", "description"] = Field(
        "both",
        description="Where required_text and excluded_text look. both: the whole posting, "
        "employer and place included.",
    )
    # Workplace countries (ISO codes). Every crawled job is stored; this default keeps the
    # DACH focus, and "ANY" includes jobs elsewhere or with an unknown country.
    countries: list[str] = Field(default_factory=lambda: ["DE", "AT", "CH"], max_length=30)
    companies: list[TermText] = Field(
        default_factory=list,
        max_length=20,
        description="Employer names exactly as results give them (company_name), ignoring "
        'case; any of them. No partial match: "Bosch" does not find "Robert Bosch GmbH". '
        "A name the index does not know comes back in hints, with similar names.",
    )
    excluded_companies: list[TermText] = Field(
        default_factory=list,
        max_length=20,
        description="Employers to leave out; exact names like companies.",
    )
    # Cosine similarity a meaning-only match must reach; keyword matches always count.
    min_similarity: float = Field(
        0.82,
        ge=MIN_SIMILARITY,
        le=1,
        description="Cosine similarity a job found by meaning alone must reach for q; "
        "keyword matches always count. Higher: fewer, closer results.",
    )
    offer_type: Offer | None = None
    offer_types: list[Offer] = Field(default_factory=list, max_length=6)
    entry_level: bool = False
    remote: RemoteMode | None = None
    remote_modes: list[RemoteMode] = Field(default_factory=list, max_length=3)
    employment_type: EmploymentType | None = None
    employment_types: list[EmploymentType] = Field(default_factory=list, max_length=2)
    posted_days: int | None = Field(
        None,
        ge=1,
        le=365,
        description="Only jobs published within this many days. Leaves out open jobs whose "
        "posting states no date; every result is open anyway, so omit it to see all.",
    )
    seen_days: int | None = Field(
        None, ge=1, le=365, description="Only jobs a crawl saw open within this many days."
    )
    salary_known: bool = False
    sort: SortOrder = "relevance"
    exclude_staffing: bool = False
    page: int = Field(1, ge=1, le=1000)
    attributes: list[str] = Field(default_factory=list, max_length=20)
    attributes_absent: list[str] = Field(default_factory=list, max_length=20)
    # Names of saved searches combined in the search bar (@Name). Saved searches live in the
    # browser, so the names only label the result; the client sends their queries as
    # `combine` (see search_many).
    s: list[Annotated[str, Field(max_length=80)]] = Field(default_factory=list, max_length=5)

    @field_validator("q", "location")
    @classmethod
    def strip_text(cls, value: str) -> str:
        # "q=++++" is an empty search, not a search for spaces (URLs, labels, input field).
        return value.strip()

    @field_validator("min_similarity", mode="before")
    @classmethod
    def similarity_floor(cls, value):
        # Older clients and bookmarks send 0–1; raise low values instead of rejecting them.
        try:
            return max(MIN_SIMILARITY, float(value))
        except (TypeError, ValueError):
            return value

    @field_validator("offer_types", "employment_types", mode="before")
    @classmethod
    def bounded_choices(cls, values, info: ValidationInfo):
        maximum = 6 if info.field_name == "offer_types" else 2
        if not isinstance(values, (list, tuple)) or len(values) > maximum:
            raise ValueError("Zu viele Auswahlwerte für Angebotsart oder Arbeitszeit")
        return [
            value.strip() if isinstance(value, str) else value
            for value in values
            if not isinstance(value, str) or value.strip()
        ]

    @field_validator("offer_types", "employment_types")
    @classmethod
    def distinct_choices(cls, values):
        return list(dict.fromkeys(values))

    @model_validator(mode="before")
    @classmethod
    def paired_locations(cls, values):
        if not isinstance(values, dict):
            return values
        values = dict(values)
        for names, radii in (
            ("locations", "location_radii"),
            ("excluded_locations", "excluded_location_radii"),
        ):
            places, distances = values.get(names, []), values.get(radii, [])
            if not isinstance(places, (list, tuple)) or not isinstance(distances, (list, tuple)):
                raise ValueError("Orte und Umkreise als Listen angeben")
            if len(places) > 5 or len(distances) > 5:
                raise ValueError("Höchstens fünf zusätzliche Orte pro Zustand")
            if distances and len(places) != len(distances):
                raise ValueError("Für jeden Ort genau einen Umkreis angeben")
            paired = []
            for position, place in enumerate(places):
                if isinstance(place, str) and not place.strip():
                    continue
                radius = distances[position] if distances else values.get("radius_km", 25)
                if radius is None or radius == "":
                    radius = values.get("radius_km", 25)
                paired.append((place.strip() if isinstance(place, str) else place, radius))
            values[names] = [place for place, _ in paired]
            values[radii] = [radius for _, radius in paired]
        return values

    @field_validator("required_text", "excluded_text", mode="before")
    @classmethod
    def literal_terms(cls, values):
        if not isinstance(values, (list, tuple)) or len(values) > 10:
            raise ValueError("Höchstens zehn Textfilter pro Zustand")
        return [
            value.strip() if isinstance(value, str) else value
            for value in values
            if value != "" and (not isinstance(value, str) or value.strip())
        ]

    @field_validator("required_text", "excluded_text")
    @classmethod
    def bounded_alternatives(cls, values):
        # After the length limit: OR_OPERATOR takes quadratic time.
        if sum(len(alternatives(value)) for value in values) > MAX_ALTERNATIVES:
            raise ValueError(f"Höchstens {MAX_ALTERNATIVES} Alternativen pro Textfilter-Liste")
        return values

    @field_validator("countries", mode="before")
    @classmethod
    def country_codes(cls, values):
        if isinstance(values, str):
            values = [values]
        codes = [str(value).strip().upper() for value in values or [] if str(value).strip()]
        if not codes or any(
            not (code == "ANY" or re.fullmatch(r"[A-Z]{2}", code)) for code in codes
        ):
            raise ValueError("Länder als ISO-Codes angeben (z. B. DE, AT) oder ANY")
        return ["ANY"] if "ANY" in codes else list(dict.fromkeys(codes))

    @field_validator("companies", "excluded_companies", mode="before")
    @classmethod
    def company_names(cls, values):
        if not isinstance(values, (list, tuple)) or len(values) > 20:
            raise ValueError("Höchstens 20 Unternehmen pro Zustand")
        names = [value.strip() if isinstance(value, str) else value for value in values]
        return list(dict.fromkeys(name for name in names if name != ""))

    @field_validator("regions", "excluded_regions")
    @classmethod
    def known_regions(cls, values):
        result = []
        for value in values:
            if not value.strip():
                continue
            canonical = region_code(value.strip())
            if canonical not in REGION_LABELS:
                raise ValueError("Unbekanntes deutsches Bundesland")
            result.append(canonical)
        return list(dict.fromkeys(result))

    @field_validator("locations", "excluded_locations")
    @classmethod
    def valid_location_coordinates(cls, values):
        for value in values:
            coordinate_values(value)
        return values

    @field_validator("attributes", "attributes_absent")
    @classmethod
    def known_attributes(cls, values):
        if any(value not in TAXONOMY for value in values):
            raise ValueError("Unbekannter Attributfilter")
        return list(dict.fromkeys(values))

    @field_validator(
        "offer_type",
        "remote",
        "employment_type",
        "posted_days",
        "seen_days",
        "latitude",
        "longitude",
        mode="before",
    )
    @classmethod
    def empty_filter(cls, value):
        return None if value == "" else value

    @model_validator(mode="after")
    def coordinate_pair(self):
        self.location = self.location.strip()
        coordinates = coordinate_values(self.location)
        if coordinates is not None:
            latitude, longitude = coordinates
            self.latitude, self.longitude, self.location = latitude, longitude, ""
        if self.location.strip():
            self.latitude = self.longitude = None
            return self
        if (self.latitude is None) != (self.longitude is None):
            raise ValueError("Breiten- und Längengrad gemeinsam angeben")
        return self


class UnknownLocation(ValueError):
    pass


def coordinate_values(value: str) -> tuple[float, float] | None:
    match = re.fullmatch(r"\s*([+-]?\d+(?:\.\d+)?)\s*,\s*([+-]?\d+(?:\.\d+)?)\s*", value)
    if match is None:
        return None
    latitude, longitude = (float(item) for item in match.groups())
    if (
        not math.isfinite(latitude)
        or not math.isfinite(longitude)
        or not -90 <= latitude <= 90
        or not -180 <= longitude <= 180
    ):
        raise ValueError("Ungültige Standortkoordinaten")
    return latitude, longitude


def resolve_location(db: Session, value: str) -> tuple[float, float]:
    coordinates = coordinate_values(value)
    if coordinates is not None:
        return coordinates
    # "70173", "70173 Stuttgart" and "CH-8000 Zürich" (AT/CH share four-digit codes).
    postal = re.fullmatch(r"(?:([A-Za-z]{2})-)?(\d{4,5})(?:\s+(.+))?", value.strip())
    if not postal:
        return town(db, value.strip())
    query = select(Place).where(Place.postal_code == postal[2])
    if postal[1]:
        query = query.where(Place.country == postal[1].upper())
    rows = list(db.scalars(query.limit(200)))
    # "72108 Rottenburg": the postcode decides, the name may be short ("Rottenburg am Neckar").
    named = [p for p in rows if named_like(p.city, (postal[3] or "").strip())]
    rows = named or rows
    if not rows or len({(p.country, region_code(p.region)) for p in rows}) != 1:
        raise UnknownLocation(
            f"Ort „{value}“ nicht eindeutig gefunden. "
            "Bitte PLZ und Ort angeben, z. B. „78224 Singen“."
        )
    return centroid(rows)


def town(db: Session, name: str) -> tuple[float, float]:
    """The point of the town a bare name means ("Frankfurt", "Halle", "Mülheim"), or
    UnknownLocation naming the candidates with a postcode when no town clearly stands out."""
    chosen, ranked = town_places(db, name)
    if chosen:
        return centroid(chosen)
    if not ranked:
        # Names the postal data spells differently: "Genf", "Giessen", "Halle (Saale)".
        big = world_city(db, name)
        if big is not None and big.country in DACH:
            return big.lat, big.lon
        raise UnknownLocation(
            f"Ort „{name}“ nicht gefunden. Bitte PLZ und Ort angeben, z. B. „78224 Singen“."
        )
    choices = ", ".join(f"{min(p.postal_code for p in rows)} {rows[0].city}" for rows in ranked[:4])
    raise UnknownLocation(f"„{name}“ gibt es mehrmals, z. B. {choices}. Bitte PLZ und Ort angeben.")


def search_origin(db: Session, filters: SearchFilters) -> tuple[float, float] | None:
    if filters.latitude is not None and filters.longitude is not None:
        return filters.latitude, filters.longitude
    return resolve_location(db, filters.location) if filters.location else None


def search_areas(db: Session, filters: SearchFilters) -> list[dict]:
    areas = []
    cache = index.origins()

    def add(label: str, radius: int, excluded: bool):
        key = label.lower()
        point = cache.get(key)
        if point is None:
            point = cache[key] = resolve_location(db, label)
        lat, lon = point
        areas.append(dict(lat=lat, lon=lon, radius_km=radius, label=label, excluded=excluded))

    if filters.latitude is not None and filters.longitude is not None:
        areas.append(
            dict(
                lat=filters.latitude,
                lon=filters.longitude,
                radius_km=filters.radius_km,
                label=f"{filters.latitude}, {filters.longitude}",
                excluded=False,
            )
        )
    elif filters.location:
        add(filters.location, filters.radius_km, False)
    for excluded, places, radii in (
        (False, filters.locations, filters.location_radii),
        (True, filters.excluded_locations, filters.excluded_location_radii),
    ):
        for place, radius in zip(places, radii, strict=True):
            add(place, radius, excluded)
    return areas


EMPTY = np.empty(0, np.int32)
# Text filters on job_search.search_vector, whose weights are A title, B employer and place,
# D offer type, C description. A weight in the query makes PostgreSQL re-read every
# candidate's whole vector (the index stores none), so only "description" asks for one.
TERM = "phraseto_tsquery('german', :term)"
WEIGHTED = f"regexp_replace({TERM}::text, :lexeme, :weighted, 'g')::tsquery"
LEXEME = r"'((''|[^'])+)'"
# The term's words anywhere in the posting. A job's own offer type does not count as a
# mention ("Job" would match every job), so those six words skip the D weight.
OFFER_WORDS = ", ".join(f"phraseto_tsquery('german', '{offer}')" for offer in get_args(Offer))
MENTIONED = "SELECT array_agg(n) FROM job_search WHERE search_vector @@ "
ANYWHERE_QUERY = f"CASE WHEN {TERM} IN ({OFFER_WORDS}) THEN {WEIGHTED} ELSE {TERM} END"
# A term ending in "*" ("neuro*") also finds longer words: its last word becomes a prefix
# ('neuro':* finds "Neurologie", "neurodegenerativ"). Nothing for a term of stop words only.
PREFIX = "regexp_replace(nullif(({})::text, ''), :last, :open)::tsquery"
LAST, OPEN = r"(:([A-D]+))?$", r":*\2"
ANYWHERE = text(MENTIONED + ANYWHERE_QUERY).bindparams(lexeme=LEXEME, weighted=r"'\1':ABC")
ANYWHERE_PREFIX = text(MENTIONED + PREFIX.format(ANYWHERE_QUERY)).bindparams(
    lexeme=LEXEME, weighted=r"'\1':ABC", last=LAST, open=OPEN
)
DESCRIPTION = text(MENTIONED + WEIGHTED).bindparams(lexeme=LEXEME, weighted=r"'\1':C")
DESCRIPTION_PREFIX = text(MENTIONED + PREFIX.format(WEIGHTED)).bindparams(
    lexeme=LEXEME, weighted=r"'\1':C", last=LAST, open=OPEN
)


def coded(codes: dict, values) -> list:
    return [codes[value] for value in values if value in codes]


# A broad keyword can keep several MiB by itself. Bound the arrays as well as
# the number of terms, and evict one cold term at a time instead of clearing all.
MATCH_BYTES = 24 * 1024**2
_match_lock = threading.Lock()


def match_bytes(key: tuple, found) -> int:
    arrays = found[:2] if isinstance(found, tuple) else (found,)
    return sum(a.nbytes for a in arrays) + sum(len(k) for k in key if isinstance(k, bytes))


def remembered(ix: Index, key: tuple, compute):
    """Reuse matches for filters and pagination within one index snapshot."""
    with _match_lock:
        found = ix.matches.pop(key, None)
        if found is not None:
            ix.matches[key] = found
            return found
    found = compute()  # never hold the lock over a database query
    size = match_bytes(key, found)
    if size > MATCH_BYTES:
        return found
    with _match_lock:
        if key in ix.matches:
            return ix.matches[key]
        used = sum(match_bytes(k, v) for k, v in ix.matches.items())
        while len(ix.matches) >= 64 or used + size > MATCH_BYTES:
            oldest = next(iter(ix.matches))
            used -= match_bytes(oldest, ix.matches.pop(oldest))
        ix.matches[key] = found
    return found


def mentions(db: Session, ix: Index, term: str, scope: str) -> np.ndarray:
    """Jobs that mention a text filter's term. In the title literally, inside a longer word
    too ("Steuerberater" for "berater"). Beyond the title as whole words in their stemmed
    form and the term's order ("Berater" finds "Beraterin", not "Steuerberater"): anywhere
    in the posting for scope "both" (employer and place included), in the description alone
    for "description". A trailing "*" opens the last word there ("neuro*" finds
    "Neurologie"). A literal description match read every description from disk, over
    60 s in benchmarks; the full-text index answers at once."""
    word = term.rstrip("* ")

    def find():
        found = np.zeros(ix.count, bool)
        if scope != "description":
            found |= ix.title_has(word)
        if scope != "title":
            if term.endswith("*"):
                words = DESCRIPTION_PREFIX if scope == "description" else ANYWHERE_PREFIX
            else:
                words = DESCRIPTION if scope == "description" else ANYWHERE
            rows = ix.rows_of_numbers(db.execute(words, {"term": word}).scalar() or [])
            found[rows[rows >= 0]] = True
        return found

    return remembered(ix, (scope, term.lower()), find)


def employer_jobs(ix: Index, terms: list[str]) -> np.ndarray | None:
    """Jobs of the employers that a search, or one of its alternatives, names."""

    def matching_rows(name):
        return np.flatnonzero(ix.at_employer(name)).astype(np.int32)

    found = None
    for term in terms:
        name = term.strip('" ').lower()
        if name:
            rows = remembered(ix, ("employer", name), partial(matching_rows, name))
            if len(rows):
                if found is None:
                    found = np.zeros(ix.count, bool)
                found[rows] = True
    return found


def region_mask(ix: Index, regions: list[str]) -> np.ndarray:
    selected = np.zeros(len(REGION_IDS) + 1, bool)
    selected[coded(REGION_IDS, regions)] = True
    return selected[ix.region]


def geography(db: Session, ix: Index, filters: SearchFilters) -> np.ndarray:
    areas = search_areas(db, filters)

    # Accumulate one mask per side, even for eleven circles and two region lists.
    def offices(excluded: bool, regions: list[str]):
        mask = region_mask(ix, regions) if regions else None
        for area in areas:
            if area["excluded"] == excluded:
                inside = ix.within(area["lat"], area["lon"], area["radius_km"])
                if mask is None:
                    mask = inside
                else:
                    mask |= inside
        return mask

    included = offices(False, filters.regions)
    excluded = offices(True, filters.excluded_regions)
    workplace = filters.exclude_location_mode == "workplace"
    if filters.include_remote_anywhere and included is None:
        passing = ix.remote == ix.remotes.get("remote", -1)
    elif included is not None:
        if workplace and excluded is not None:
            included &= ~excluded
        passing = ix.flag(ix.location_row[included])
        if filters.include_remote_anywhere:
            passing |= ix.remote == ix.remotes.get("remote", -1)
    elif workplace and excluded is not None:
        passing = ix.flag(ix.location_row[~excluded]) | ~ix.has_location
    else:
        passing = np.ones(ix.count, bool)
    if excluded is not None and not workplace:
        passing[ix.location_row[excluded]] = False
    if filters.located_only:
        passing &= ix.has_point
    return passing


def matching(db: Session, ix: Index, filters: SearchFilters) -> np.ndarray:
    """The jobs that pass every filter: one yes/no per job of the index."""
    passing = np.ones(ix.count, bool)
    offers = {*filters.offer_types, *([filters.offer_type] if filters.offer_type else [])}
    if offers:
        passing &= np.isin(ix.offer, coded(ix.offers, offers))
    if filters.entry_level:
        passing &= ix.entry
    modes = {*filters.remote_modes, *([filters.remote] if filters.remote else [])}
    if modes:
        chosen = np.isin(ix.remote, coded(ix.remotes, modes))
        if "onsite" in modes:
            # Ads name remote and hybrid work but hardly ever the office: silence means on
            # site, unless the text offers home office or remote work.
            silent = np.isin(ix.remote, coded(ix.remotes, ["unknown"]))
            for code in ("flex.homeoffice", "flex.remote"):
                silent[ix.attributes.get((code, "present"), EMPTY)] = False
            chosen |= silent
        passing &= chosen
    employment = {
        *filters.employment_types,
        *([filters.employment_type] if filters.employment_type else []),
    }
    if employment:
        hours = np.zeros(ix.count, bool)
        if "full_time" in employment:
            hours |= ix.full_time
        if "part_time" in employment:
            hours |= ix.part_time
        passing &= hours
    if filters.posted_days:
        passing &= ix.since(ix.posted, filters.posted_days)
    if filters.seen_days:
        passing &= ix.since(ix.last_seen, filters.seen_days)
    if filters.salary_known:
        passing &= ~np.isnan(ix.amount)
    if filters.exclude_staffing:
        passing &= ~ix.staffing
    for status, codes in (("present", filters.attributes), ("absent", filters.attributes_absent)):
        for code in codes:
            # Education codes are requirements: one the ad doesn't state isn't required.
            if status == "present" or not code.startswith("education."):
                passing &= ix.flag(ix.attributes.get((code, status), EMPTY))
            for against in ("absent" if status == "present" else "present", "conflicting"):
                passing[ix.attributes.get((code, against), EMPTY)] = False
    for required, terms in ((True, filters.required_text), (False, filters.excluded_text)):
        for term in terms:
            first, *rest = alternatives(term)
            mention = mentions(db, ix, first, filters.text_scope)
            if rest:
                mention = mention.copy()
                for some in rest:
                    mention |= mentions(db, ix, some, filters.text_scope)
            passing &= mention if required else ~mention
    if "ANY" not in filters.countries:
        # A workplace in a selected country, or no workplace at all (e.g. fully remote
        # without a place); jobs only in an unknown country need "ANY".
        allowed = ix.no_country.copy()
        for code in filters.countries:
            allowed[ix.countries.get(code, EMPTY)] = True
        # A regional office label alone says nothing about eligibility in Germany.
        if EUROPE.intersection(filters.countries):
            europe = ix.countries.get("EU", EMPTY)
            allowed[europe] |= ix.remote[europe] == ix.remotes.get("remote", -1)
        passing &= allowed
    # Exact employer names, case-insensitive, as offered by the company suggestions.
    if filters.companies:
        names = [name.lower() for name in filters.companies]
        passing &= np.isin(ix.company, coded(ix.companies, names))
    if filters.excluded_companies:
        names = [name.lower() for name in filters.excluded_companies]
        passing &= ~np.isin(ix.company, coded(ix.companies, names))
    if (
        filters.location
        or filters.latitude is not None
        or filters.locations
        or filters.excluded_locations
        or filters.regions
        or filters.excluded_regions
        or filters.include_remote_anywhere
    ):
        passing &= geography(db, ix, filters)
    elif filters.located_only:
        passing &= ix.has_point
    return passing


PAGE_SIZE = 100
SPREAD_BLOCK = 10  # the cap holds within every 10 ranks
SPREAD_LIMIT = 1000  # ten pages of 100, the most a search returns
CLOSE = 200  # best matches that "newest" keeps ahead of the loose ones, see Ranking.by


def publisher_groups(ix: Index, rows: list[int]) -> dict:
    """Job -> publisher. Boards that list the same job are one publisher: one feed under
    several addresses (m&i's clinics share three softgarden subdomains)."""
    parent: dict = {}

    def find(board):
        while parent.setdefault(board, board) != board:
            parent[board] = parent[parent[board]]
            board = parent[board]
        return board

    boards: dict = {}
    listed = ix.flag(rows)[ix.source_row]
    for row, board in zip(
        ix.source_row[listed].tolist(), ix.source_board[listed].tolist(), strict=True
    ):
        if row in boards:
            parent[find(board)] = find(boards[row])
        else:
            boards[row] = board
    return {row: find(board) for row, board in boards.items()}


def spread_publishers(ranked: list[tuple], groups: dict, cap: int) -> list[tuple]:
    """Within every SPREAD_BLOCK ranks at most `cap` jobs per publisher; the others move down
    to the next block in their order, never out. A block fills up regardless when too few
    publishers are left. Moved jobs carry moved_for_variety for the ranking explanation."""
    position = {job_id: rank for rank, (job_id, _) in enumerate(ranked)}
    out, waiting = [], ranked[:SPREAD_LIMIT]
    while waiting:
        counts: dict = {}
        taken, left = [], []
        for item in waiting:
            group = groups.get(item[0], item[0])
            if len(taken) < SPREAD_BLOCK and counts.get(group, 0) < cap:
                taken.append(item)
                counts[group] = counts.get(group, 0) + 1
            else:
                left.append(item)
        fill = SPREAD_BLOCK - len(taken)
        taken += left[:fill]
        left = left[fill:]
        taken.sort(key=lambda item: position[item[0]])  # rank order within the block
        for offset, (job_id, row) in enumerate(taken):
            row["moved_for_variety"] = len(out) + offset > position[job_id]
        out += taken
        waiting = left
    return out + ranked[SPREAD_LIMIT:]


# job_search.search_vector has the offer type as D; weighted like C it ranks as before.
RANK_WEIGHTS = literal_column("'{0.2, 0.2, 0.4, 1.0}'::real[]")
UNRANKED = {"score": 0, "vector_rank": None, "text_rank": None, "similarity": None}


class Ranking:
    """Every matching job in result order, as rows of the index it was ranked on. A job's
    ranking explanation is built only for the page shown."""

    def __init__(self, ix: Index, rows, score=None, vector_rank=None, text_rank=None):
        self.index, self.rows = ix, np.asarray(rows, np.int32)
        self.score, self.vector_rank, self.text_rank = score, vector_rank, text_rank
        self.similarity: np.ndarray | None = None
        self.preference_moves: dict[int, int] = {}
        self.moved: dict[int, bool] = {}
        self.sources: list[np.ndarray] | None = None  # combined searches: who found a job

    def __len__(self) -> int:
        return len(self.rows)

    def ids(self, limit: int | None = None) -> list:
        return self.index.ids(self.rows[:limit])

    def explanation(self, row: int) -> dict:
        if self.score is None or self.vector_rank is None or self.text_rank is None:
            return {**UNRANKED, "preference_move": self.preference_moves.get(row, 0)}
        out = {
            "score": float(self.score[row]),
            "vector_rank": int(self.vector_rank[row]) or None,
            "text_rank": int(self.text_rank[row]) or None,
            "similarity": None,
        }
        if self.similarity is not None and not np.isnan(self.similarity[row]):
            out["similarity"] = round(float(self.similarity[row]), 3)
        if self.sources is not None:
            out["sources"] = [i for i, found in enumerate(self.sources) if found[row]]
        if row in self.preference_moves:
            out["preference_move"] = self.preference_moves[row]
        if row in self.moved:
            out["moved_for_variety"] = self.moved[row]
        return out

    def by(self, db: Session, sort: str, titled: np.ndarray = EMPTY) -> None:
        """Reorder: the same jobs, in the order of a sort key over the whole index. "newest"
        lists the CLOSE best and the `titled` jobs before the rest: by date alone, "Koch"
        began with today's care jobs that mention cooking."""
        closest = self.rows[:CLOSE]
        order = self.index.order(db, sort)
        self.rows = order[self.index.flag(self.rows)[order]]
        if sort == "newest":
            close = self.index.flag(np.concatenate([closest, titled]))
            first = close[self.rows]
            self.rows = np.concatenate([self.rows[first], self.rows[~first]])

    def spread(self, first: np.ndarray | None = None) -> None:
        """The publisher cap over the first SPREAD_LIMIT ranks (spread_publishers). Jobs of an
        employer searched by name go `first`: the cap spreads them among themselves only."""
        lead = 0
        if first is not None:
            named = first[self.rows]
            self.rows = np.concatenate([self.rows[named], self.rows[~named]])
            lead = int(named.sum())
        cap = settings().publisher_cap
        head = self.rows[:SPREAD_LIMIT].tolist()
        if not cap or not head:
            return
        boards = publisher_groups(self.index, head)
        # A job without a known board is its own publisher (board ids are positive).
        groups = {row: boards.get(row, -1 - row) for row in head}
        ranked: list[tuple] = [(row, {}) for row in head]
        spread = spread_publishers(ranked[:lead], groups, cap)
        spread += spread_publishers(ranked[lead:], groups, cap)
        self.rows[: len(head)] = [row for row, _ in spread]
        self.moved = {row: moved["moved_for_variety"] for row, moved in spread}


def search(
    db: Session, encoder: Encoder | None, filters: SearchFilters, mode="hybrid", *, grouped=False
) -> dict:
    ranking = rank(db, encoder, filters, mode)
    return {
        **page_of(db, ranking, filters.page, grouped=grouped),
        "hints": hints(
            ranking.index,
            filters,
            len(ranking),
            undated=undated(db, ranking.index, filters),
            stop_words=stop_words(db, filters),
        ),
    }


def undated(db: Session, ix: Index, filters: SearchFilters) -> int:
    """Jobs that posted_days alone leaves out, because their posting states no date."""
    if not filters.posted_days:
        return 0
    others = matching(db, ix, filters.model_copy(update={"posted_days": None}))
    return int((others & (ix.posted == index.NEVER)).sum())


def stop_words(db: Session, filters: SearchFilters) -> list[str]:
    """Text filters that full text drops as filler words: "ALS" is the German "als"."""
    terms = [some for term in filters.required_text for some in alternatives(term)]
    if not terms or filters.text_scope == "title":
        return []
    query = text(
        "SELECT term FROM unnest(CAST(:terms AS text[])) term "
        "WHERE numnode(phraseto_tsquery('german', term)) = 0"
    )
    return list(db.execute(query, {"terms": terms}).scalars())


def hints(
    ix: Index, filters: SearchFilters, found: int, *, undated: int = 0, stop_words=()
) -> list[str]:
    """Why a search found less than its sender may expect, for API clients and agents: they
    see neither the website's name suggestions nor its filter labels, and read "0 jobs" as
    "no such jobs" (a Nov 2026 chat transcript: "CeGaT" and "Neuro" found nothing, so the
    assistant reported an empty market). Only what the index itself shows."""
    notes = []
    unknown = [name for name in filters.companies if name.lower() not in ix.companies]
    for name in unknown[:3]:
        similar = [company for company, _ in ix.suggest_companies(name, limit=5)]
        if similar:
            notes.append(
                f"Kein Arbeitgeber heißt im Index genau „{name}“; companies verlangt den "
                f"vollen Namen. Ähnlich: {'; '.join(similar)}."
            )
        else:
            notes.append(
                f"Kein Arbeitgeber mit „{name}“ im Namen hat gerade eine offene Stelle im "
                "Index. Der Index deckt nicht alle Arbeitgeber ab; ob dort Stellen offen "
                "sind, sagt das nicht."
            )
    for term in stop_words:
        notes.append(
            f"„{term}“ gilt in der Volltextsuche als Füllwort: Es trifft nur Titel, in denen "
            "diese Buchstaben vorkommen, keine Beschreibung. Den Begriff ausschreiben."
        )
    if undated:
        # The search text is not applied to the count.
        which = "Offene Stellen" if wanted(filters.q.strip()) else f"{undated} passende Stellen"
        notes.append(
            f"{which} ohne Veröffentlichungsdatum fehlen, weil posted_days gesetzt ist. Alle "
            "Treffer sind offen; ohne posted_days suchen, um auch diese zu sehen."
        )
    if not found and filters.required_text:
        if wanted(filters.q.strip()):
            notes.append(
                "Suchtext und Pflichttext zusammen finden nichts: Eine Stelle muss jeden "
                "Pflichttext enthalten und zusätzlich zum Suchtext passen. Eines von beiden "
                "weglassen."
            )
        if filters.text_scope != "title" and not all(
            term.endswith("*") for term in filters.required_text
        ):
            notes.append(
                "Pflichttext trifft in der Beschreibung nur ganze Wörter. Für Wortanfänge "
                "einen Stern anhängen, z. B. „neuro*“."
            )
    return notes


def by_meaning(ix: Index, vectors: list, passing: np.ndarray, floor: float):
    """The SPREAD_LIMIT passing jobs closest in meaning to any of the vectors, and each one's
    best similarity. Reads nothing from the database."""
    # Pagination, map and sort changes can reuse the same shortlist. Match the
    # exact eligibility mask (even for time-sensitive filters) before any votes.
    queries = np.asarray(vectors)
    key = (
        "semantic",
        floor,
        queries.shape,
        queries.dtype.str,
        queries.tobytes(),
        np.packbits(passing).tobytes(),
    )
    found, best = remembered(ix, key, partial(closest_matches, ix, vectors, passing, floor))
    similarity = np.full(ix.count, np.nan)
    similarity[found] = best
    return found.copy(), similarity


def closest_matches(ix: Index, vectors: list, passing: np.ndarray, floor: float):
    # Each vector ranks the jobs it finds, and a job keeps its best place. Similarities of
    # different terms are not comparable: by the highest one, "Elektrophysiologie" (0.85 for
    # any Elektroniker) would fill the page before the first job for "Parkinson" (0.83).
    rows = np.flatnonzero(passing)
    # With one term, descending cosine already gives the same order as best place.
    if len(vectors) == 1:
        near, cosines = ix.nearest(vectors[0], rows)
        keep = cosines >= floor
        near, cosines = near[keep], cosines[keep]
        order = np.lexsort((ix.id_rank[near], -cosines))[:SPREAD_LIMIT]
        return near[order], cosines[order]
    place, closest = np.full(ix.count, ix.count, np.int32), np.full(ix.count, -np.inf)
    for vector in vectors:
        near, cosines = ix.nearest(vector, rows)
        keep = cosines >= floor
        near, cosines = near[keep], cosines[keep]
        place[near] = np.minimum(place[near], np.searchsorted(np.sort(-cosines), -cosines))
        closest[near] = np.maximum(closest[near], cosines)
    found = np.flatnonzero(place < ix.count)
    order = np.lexsort((ix.id_rank[found], -closest[found], place[found]))[:SPREAD_LIMIT]
    found = found[order]
    return found, closest[found]


MAX_SEMANTIC_TERMS = 5


def semantic_matches(ix, encoder, terms, passing, floor):
    # Bound inference work for long lists without dropping any terms: neighbours share a vector.
    if len(terms) > MAX_SEMANTIC_TERMS:
        terms = [" ".join(some) for some in np.array_split(terms, MAX_SEMANTIC_TERMS)]
    return by_meaning(ix, [encoder.query(term) for term in terms], passing, floor)


# A search reads some thousand scattered pages. One after the other they take seconds on a disk
# busy with a crawl (3 ms each), so several workers read at once: as many as the tables allow
# (parallel_workers). The planner uses them for so few rows only when told that a row is
# expensive; it does not count the reads of out-of-line vectors either.
EAGER = text("""
    SELECT set_config(name, value, true) FROM (VALUES
        ('max_parallel_workers_per_gather', '4'), ('cpu_tuple_cost', '10'),
        ('parallel_setup_cost', '0'), ('parallel_tuple_cost', '0')
    ) AS setting (name, value)
""")  # until the end of the transaction


# "DevOps Engineer" as a tsquery: 'devops' <-> 'engine'.
PHRASE = re.compile(r"<(?:-|\d+)>")


def numbers(db: Session, *where) -> set[int]:
    return set(db.scalar(select(func.array_agg(JobSearch.n)).where(*where)) or [])


def word_matches(db: Session, query: str) -> tuple[set[int], dict[int, float]]:
    """The numbers of all jobs that match a websearch query, and the title rank of those that
    match it by title, employer and place alone; it is 0 for the others.

    The full-text index knows the words of a job but not their order. Asked for a phrase,
    PostgreSQL reads the whole search_vector (~4 KB, out of line) of every job that has the
    words, and of any other match beside one on disk: 900 MB for "Kubernetes or Docker or
    "DevOps Engineer"" at 440k jobs. So a phrase's words are looked up without their order,
    and only jobs nothing else has confirmed are read."""
    parts = OR_OPERATOR.split(query)
    whole, *parsed = db.scalars(
        select(cast(func.websearch_to_tsquery("german", column("q")), Text))
        .select_from(
            func.unnest(literal([query, *parts], ARRAY(Text)))
            .table_valued("q", with_ordinality="position")
            .render_derived()
        )
        .order_by(column("position"))
    )
    parsed = [part for part in parsed if part]
    if " | ".join(parsed) != whole:  # an unbalanced quotation mark
        parsed = [whole]
    tsquery = cast(literal(whole), TSQUERY)
    listed, ranks = db.execute(
        select(
            func.array_agg(JobSearch.n),
            func.array_agg(func.ts_rank_cd(JobSearch.title_vector, tsquery)),
        ).where(JobSearch.title_vector.op("@@")(tsquery))
    ).one()
    titles = dict(zip(listed or [], ranks or [], strict=True))
    # A negated phrase without its order would lose jobs that match.
    phrases = [part for part in parsed if PHRASE.search(part) and "!" not in part]
    # A word the search rules out may be missing in the title and still occur below it.
    found = set() if "!" in whole else set(titles)
    if words := " | ".join(part for part in parsed if part not in phrases):
        found |= numbers(db, JobSearch.search_vector.op("@@")(cast(literal(words), TSQUERY)))
    if phrases:
        exact = " | ".join(phrases)
        loose = cast(literal(PHRASE.sub("&", exact)), TSQUERY)
        open_ = numbers(db, JobSearch.search_vector.op("@@")(loose)) - found
        found |= numbers(
            db,
            JobSearch.n == func.any(literal(sorted(open_), ARRAY(Integer))),
            # The function behind @@: with the operator the full-text index would be used,
            # and every job that has the words read after all.
            func.ts_match_vq(JobSearch.search_vector, cast(literal(exact), TSQUERY)),
        )
    return found, titles


def keyword_matches(db: Session, ix: Index, query: str) -> tuple[np.ndarray, np.ndarray, dict]:
    """Rows in preliminary order and whether the title, company or place matched.
    The last item holds full ranks by job number, filled in as filters and
    pages ask for them."""
    query = OR_OPERATOR.sub(" or ", query)

    def match():
        found, titles = word_matches(db, query)
        numbers = np.fromiter(found, np.int32, len(found))
        del found
        numbers.sort()
        rows = ix.rows_of_numbers(numbers)
        del numbers
        rows = rows[rows >= 0]
        # The preliminary order is independent of every filter and page. Keep a
        # single flag for newest sorting once the actual title ranks have been used.
        if len(rows) < max(4096, ix.count // 32):
            ranks = np.array([titles.get(n, 0) for n in ix.number[rows].tolist()], float)
            order = np.lexsort((ix.id_rank[rows], -ix.last_seen[rows], -ranks))
        else:
            # For broad matches, filter the existing freshness/UUID order once
            # and stable-sort only by title rank (PostgreSQL ts_rank_cd is real).
            fresh = ix.orders["last_seen"]
            rows = fresh[ix.flag(rows)[fresh]]
            ranks = np.zeros(ix.count + 1, np.float32)
            # The extra slot absorbs title matches absent from this snapshot (-1).
            titled = ix.rows_of_numbers(np.fromiter(titles, np.int32, len(titles)))
            ranks[titled] = np.fromiter(titles.values(), np.float32, len(titles))
            ranks = ranks[rows]
            order = np.argsort(-ranks, kind="stable")
        return rows[order], ranks[order] > 0, {}

    return remembered(ix, ("q", query), match)


def by_words(db: Session, ix: Index, query: str, passing: np.ndarray) -> np.ndarray:
    """Passing jobs that match the keywords, best first. All matches are ordered by title,
    company and place (title_vector, short and in the row), then by freshness; only the
    first SPREAD_LIMIT, all a search shows, get the full rank, which reads each job's whole
    search_vector (~4 KB, out of line). Up to SPREAD_LIMIT matches the order is exactly the
    full rank's."""
    # "Demenz oder Alzheimer": websearch syntax knows only "or"; "oder" is a German stop
    # word, dropped, which left both words required.
    query = OR_OPERATOR.sub(" or ", query)
    db.execute(EAGER)
    tsquery = func.websearch_to_tsquery("german", query)
    rows, _, full = keyword_matches(db, ix, query)
    rows = rows[passing[rows]]  # private copy for reordering the head
    head = rows[:SPREAD_LIMIT]
    wanted_ranks = ix.number[head].tolist()
    with _match_lock:
        known = {n: full[n] for n in wanted_ranks if n in full}
    if len(known) < len(wanted_ranks):
        unread = [n for n in wanted_ranks if n not in known]
        known.update(
            db.execute(
                select(
                    JobSearch.n, func.ts_rank_cd(RANK_WEIGHTS, JobSearch.search_vector, tsquery)
                ).where(JobSearch.n == func.any(literal(unread, ARRAY(Integer))))
            ).all()
        )
        with _match_lock:
            # A different filter can select another thousand jobs on every request.
            full.update(known)
            if len(full) > 2 * SPREAD_LIMIT:
                full.clear()
                full.update(known)
    ranks = np.array([known.get(number, 0) for number in wanted_ranks], float)
    rows[: len(head)] = head[np.lexsort((ix.id_rank[head], -ranks))]
    return rows


# "ohne Studium", "kein Praktikum": a kind of offer the search rules out must not attract
# it (the model reads "Studium", and every keyword has to occur in the posting). Only words
# for a kind of offer: "ohne Erfahrung" is what postings themselves say, and dropping it
# put "Produktionsleiter" first (evaluation queries, Nov 2026).
NEGATED = re.compile(
    r"\b(?:ohne|kein(?:e[mnrs]?)?)\s+\S*(?:studi|ausbild|praktik|trainee)\S*", re.I
)


def wanted(query: str) -> str:
    """The query without what it rules out; all of it when nothing else is left."""
    return " ".join(NEGATED.sub(" ", query).split()) or query


def similar_jobs(
    db: Session,
    ix: Index,
    filters: SearchFilters,
    source_id: UUID,
    passing: np.ndarray,
    *,
    semantic: bool,
    votes=None,
) -> Ranking:
    source = int(ix.rows_of(*index.halves(source_id.bytes))[0])
    if source < 0:
        return Ranking(ix, EMPTY)
    # A refreshed listing can still have a vector from its previous description.
    record = db.execute(
        select(Job.title, JobEmbedding.embedding)
        .outerjoin(
            JobEmbedding,
            (JobEmbedding.job_id == Job.id)
            & (JobEmbedding.model_key == settings().model_key)
            & (JobEmbedding.content_hash == Job.content_hash),
        )
        .where(Job.id == source_id, Job.closed_at.is_(None))
    ).one_or_none()
    if record is None:
        return Ranking(ix, EMPTY)
    title, vector = record
    passing &= ix.opportunity != ix.opportunity[source]
    score = np.zeros(ix.count)
    vectors = np.zeros(ix.count, np.int32)
    texts = np.zeros(ix.count, np.int32)
    similarity = None
    if semantic and vector is not None:
        rows, similarity = by_meaning(ix, [vector], passing, filters.min_similarity)
        vectors[rows] = np.arange(1, len(rows) + 1)
        score[rows] = similarity[rows]
    else:
        query = parse_title(title).core[:300]
        if not query:
            return Ranking(ix, EMPTY)
        rows = by_words(db, ix, query, passing)[:SPREAD_LIMIT]
        texts[rows] = np.arange(1, len(rows) + 1)
        score[rows] = 1 / (settings().rrf_k + texts[rows])
    anchor = role(title, int(ix.offer[source]))
    for row in rows:
        candidate = ix.title_at(int(row))
        score[row] += adjustment(anchor, role(candidate, int(ix.offer[row])))
    if settings().similar_skill_weight and filters.sort == "relevance" and len(rows) > 1:
        head = rows[:SKILL_WINDOW]
        ids = ix.ids(head)
        skills = {
            job_id: skill_set(name, description, company)
            for job_id, name, description, company in db.execute(
                select(
                    Job.id,
                    Job.title,
                    func.left(Job.description_text, SKILL_CHARS),
                    Job.company_name,
                ).where(Job.id.in_([source_id, *ids]), Job.closed_at.is_(None))
            )
        }
        if source_id in skills:
            for row, job_id in zip(head, ids, strict=True):
                if job_id in skills:
                    score[row] += skill_bonus(skills[source_id], skills[job_id])
    # Preserve the retrieval order for equal adjusted scores.
    ordered = rows[np.argsort(-score[rows], kind="stable")]
    ranking = Ranking(ix, ordered, score, vectors, texts)
    ranking.similarity = similarity
    if filters.sort == "relevance":
        personalize(ranking, votes)
        ranking.spread()
    else:
        ranking.by(db, filters.sort)
    return ranking


def rank(
    db: Session,
    encoder: Encoder | None,
    filters: SearchFilters,
    mode="hybrid",
    ix: Index | None = None,
    votes=None,
) -> Ranking:
    """Every matching job in result order."""
    config = settings()
    ix = ix or index.current(db)
    passing = matching(db, ix, filters)
    query = wanted(filters.q.strip())
    if filters.similar_to and not query:
        return similar_jobs(
            db,
            ix,
            filters,
            filters.similar_to,
            passing,
            votes=votes,
            semantic=encoder is not None and mode != "keyword",
        )
    if not query:
        order = ix.order(db, filters.sort)
        ranking = Ranking(ix, order[passing[order]])
        if filters.sort == "relevance":
            personalize(ranking, votes)
        return ranking
    terms = list(dict.fromkeys(OR_OPERATOR.split(query)))
    vectors, texts, similarity = EMPTY, EMPTY, None
    if mode != "keyword" and encoder is not None:  # None: semantic search is off
        vectors, similarity = semantic_matches(ix, encoder, terms, passing, filters.min_similarity)
    if mode != "vector":
        texts = by_words(db, ix, query, passing)
    # Reciprocal rank fusion: a job high in either branch ranks high, in both higher.
    score = np.zeros(ix.count)
    ranks = []
    for rows, weight in ((vectors, config.rrf_vector_weight), (texts, config.rrf_text_weight)):
        positions = np.arange(1, len(rows) + 1)
        score[rows] += weight / (config.rrf_k + positions)
        ranks.append(np.zeros(ix.count, np.int32))
        ranks[-1][rows] = positions
    if len(vectors) and len(texts):
        # Both branches are unique. Append only vector-only jobs, then sort
        # once by the final score and UUID.
        rows = np.concatenate([texts, vectors[ranks[1][vectors] == 0]])
        keys = (ix.id_rank[rows], -score[rows])
        if len(terms) > 1:
            keys += (ranks[1][rows] == 0,)
        rows = rows[np.lexsort(keys)]
    else:
        rows = np.concatenate([vectors, texts])  # one branch: already in its order
    ranking = Ranking(ix, rows, score, *ranks)
    ranking.similarity = similarity
    if filters.sort == "relevance":
        personalize(ranking, votes)
        ranking.spread(employer_jobs(ix, terms))
    else:
        titled = EMPTY
        if filters.sort == "newest" and mode != "vector":
            matches, title_ranks, _ = keyword_matches(db, ix, query)
            titled = matches[title_ranks > 0]
        ranking.by(db, filters.sort, titled)
    return ranking


def grouped_page(ranking: Ranking, start: int) -> tuple[list, dict, int, int]:
    """Choose the first passing member of each group in final sort order."""
    rows, ix = ranking.rows, ranking.index
    groups = ix.display_group[rows]
    first = np.full(ix.count, len(rows), np.int32)
    np.minimum.at(first, groups, np.arange(len(rows), dtype=np.int32))
    representatives = rows[first[groups] == np.arange(len(rows))]
    page = representatives[start : start + PAGE_SIZE]
    selected = ix.flag(ix.display_group[page])
    others = rows[selected[groups] & ~ix.flag(page)[rows]]
    members: dict[int, list] = {}
    for row in others:
        members.setdefault(int(rows[first[ix.display_group[row]]]), []).append(int(row))
    return page.tolist(), members, len(representatives), len(np.unique(groups[:20]))


# Read only the fields displayed. In particular, skip both full-text vectors, the
# description and the crawler's classification evidence even for a single job.
PUBLIC_FIELDS = (
    "id",
    "title",
    "company_name",
    "snippet",
    "canonical_url",
    "apply_url",
    "location_text",
    "remote_type",
    "employment_type",
    "offer_type",
    "entry_level",
    "salary_min",
    "salary_max",
    "salary_currency",
    "salary_period",
    "posted_at",
    "first_seen_at",
    "last_seen_at",
    "source",
    "is_staffing_agency",
)
PUBLIC_COLUMNS = load_only(*(getattr(Job, key) for key in PUBLIC_FIELDS), Job.closed_at)


def page_of(db: Session, ranking: Ranking, page: int, *, grouped=False) -> dict:
    """One page of a ranking, with the public fields of its jobs."""
    start = (page - 1) * PAGE_SIZE
    members: dict[int, list] = {}
    count = len(ranking)
    diagnostics = {}
    if grouped:
        selected, members, count, distinct = grouped_page(ranking, start)
        diagnostics = {"distinct_before_grouping_at_20": distinct, "raw_count": len(ranking)}
    else:
        selected = ranking.rows[start : start + PAGE_SIZE].tolist()
    page_rows = selected + [row for group in members.values() for row in group]
    ids = ranking.index.ids(page_rows)
    db.execute(EAGER)
    rows = {
        job.id: job
        for job in db.scalars(
            select(Job).options(PUBLIC_COLUMNS).where(Job.id.in_(ids), Job.closed_at.is_(None))
        )
    }
    hits = {
        row: {**public_job(rows[job_id]), "ranking": ranking.explanation(row)}
        for row, job_id in zip(page_rows, ids, strict=True)
        if job_id in rows
    }
    if grouped:
        for row, hit in hits.items():
            hit["language"] = language(ranking.index, row)
    results = []
    for row in selected:
        # A vacancy may have closed since the index was built.
        group = [hits[i] for i in [row, *members.get(row, [])] if i in hits]
        if group:
            if grouped:
                group[0]["alternatives"] = group[1:]
            results.append(group[0])
    return {
        "results": results,
        "page": page,
        "has_more": count > start + PAGE_SIZE,
        "candidate_count": count,
        **diagnostics,
    }


MAX_COMBINED = 5
MAX_SAVED_QUERY = 4000  # the browser's saved-search limit


def saved_filters(saved: str, extra_text: str = "") -> SearchFilters:
    """A saved search's URL query as filters. Words typed next to the @-references in the
    search bar apply to every saved search, after its own text."""
    if len(saved) > MAX_SAVED_QUERY:
        raise ValueError("Gespeicherte Suche ist zu lang")
    params = parse_qs(saved.removeprefix("?"), keep_blank_values=True)
    values: dict = {}
    for key, field in SearchFilters.model_fields.items():
        if key in params and key != "page":  # a saved search starts at page 1
            values[key] = params[key] if get_origin(field.annotation) is list else params[key][-1]
    filters = SearchFilters.model_validate(values)
    if extra_text.strip():
        filters.q = f"{filters.q} {extra_text}".strip()
    return filters


def rank_many(
    db: Session,
    encoder: Encoder | None,
    filter_sets: list[SearchFilters],
    sort: SortOrder,
    votes=None,
) -> Ranking:
    """Saved searches combined with OR: jobs any of them finds, in one list. Each result's
    ranking names the searches (their indexes) that found it."""
    config = settings()
    ix = index.current(db)
    sources = []
    score = np.zeros(ix.count)
    similarity = np.full(ix.count, np.nan)
    for filters in filter_sets:
        ranking = rank(db, encoder, filters, ix=ix)
        # Same fusion as keyword + vector: a job high in any search ranks high.
        score[ranking.rows] += 1 / (config.rrf_k + np.arange(1, len(ranking) + 1))
        if ranking.similarity is not None:
            np.fmax(similarity, ranking.similarity, out=similarity)
        sources.append(ix.flag(ranking.rows))
        # Release the full score and rank columns before running the next search.
        del ranking
    # Each included job received a positive reciprocal rank above.
    rows = np.flatnonzero(score)
    none = np.zeros(ix.count, np.int32)
    merged = Ranking(ix, rows[np.lexsort((ix.id_rank[rows], -score[rows]))], score, none, none)
    merged.similarity, merged.sources = similarity, sources
    if sort == "relevance":
        personalize(merged, votes)
        merged.spread()
    else:  # one order over the union; fused ranks are no date or salary order
        merged.by(db, sort)
    return merged


def search_many(
    db: Session,
    encoder: Encoder | None,
    filter_sets: list[SearchFilters],
    page: int,
    sort: SortOrder,
) -> dict:
    return page_of(db, rank_many(db, encoder, filter_sets, sort), page, grouped=True)


def public_job(job: Job) -> dict:
    # Explicit allowlist: never serialize ORM objects/description_text as a response.
    result = {key: getattr(job, key) for key in PUBLIC_FIELDS}
    # Older imports can contain zero placeholders from the publisher.
    for key in ("salary_min", "salary_max"):
        if result[key] == 0:
            result[key] = None
    if result["salary_min"] is None and result["salary_max"] is None:
        result["salary_currency"] = result["salary_period"] = None
    return result
