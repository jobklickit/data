import math
import re
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal, get_origin
from urllib.parse import parse_qs

from pydantic import BaseModel, Field, ValidationInfo, field_validator, model_validator
from sqlalchemy import and_, case, func, or_, select, text
from sqlalchemy.orm import Session, defer

from jobsearch.attributes import TAXONOMY
from jobsearch.config import settings
from jobsearch.db.attributes import JobAttribute
from jobsearch.db.models import Job, JobEmbedding, JobLocation, JobSource, Place
from jobsearch.embeddings import Encoder
from jobsearch.ingestion.geocode import (
    DACH,
    EUROPE,
    centroid,
    named_like,
    region_code,
    town_places,
    world_city,
)

Offer = Literal["job", "ausbildung", "dual", "praktikum", "werkstudent", "trainee"]
RemoteMode = Literal["remote", "hybrid", "onsite"]
EmploymentType = Literal["full_time", "part_time"]
Radius = Annotated[int, Field(ge=1, le=500)]
# Lower end of the website slider; below it a meaning search returns nearly every job.
MIN_SIMILARITY = 0.75
LocationText = Annotated[str, Field(max_length=100)]
REGION_LABELS = {
    "DE-BW": "Baden-Württemberg",
    "DE-BY": "Bayern",
    "DE-BE": "Berlin",
    "DE-BB": "Brandenburg",
    "DE-HB": "Bremen",
    "DE-HH": "Hamburg",
    "DE-HE": "Hessen",
    "DE-MV": "Mecklenburg-Vorpommern",
    "DE-NI": "Niedersachsen",
    "DE-NW": "Nordrhein-Westfalen",
    "DE-RP": "Rheinland-Pfalz",
    "DE-SL": "Saarland",
    "DE-SN": "Sachsen",
    "DE-ST": "Sachsen-Anhalt",
    "DE-SH": "Schleswig-Holstein",
    "DE-TH": "Thüringen",
}
SortOrder = Literal[
    "relevance",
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


class SearchFilters(BaseModel):
    q: str = Field(default="", max_length=300)
    location: str = Field(default="", max_length=100)
    latitude: float | None = Field(None, ge=-90, le=90, allow_inf_nan=False)
    longitude: float | None = Field(None, ge=-180, le=180, allow_inf_nan=False)
    radius_km: int = Field(25, ge=1, le=500)
    locations: list[LocationText] = Field(default_factory=list, max_length=5)
    location_radii: list[Radius] = Field(default_factory=list, max_length=5)
    excluded_locations: list[LocationText] = Field(default_factory=list, max_length=5)
    excluded_location_radii: list[Radius] = Field(default_factory=list, max_length=5)
    regions: list[str] = Field(default_factory=list, max_length=16)
    excluded_regions: list[str] = Field(default_factory=list, max_length=16)
    include_remote_anywhere: bool = False
    exclude_location_mode: Literal["workplace", "job"] = "workplace"
    located_only: bool = False
    required_text: list[LocationText] = Field(default_factory=list, max_length=10)
    excluded_text: list[LocationText] = Field(default_factory=list, max_length=10)
    text_scope: Literal["both", "title", "description"] = "both"
    # Workplace countries (ISO codes). Every crawled job is stored; this default keeps the
    # DACH focus, and "ANY" includes jobs elsewhere or with an unknown country.
    countries: list[str] = Field(default_factory=lambda: ["DE", "AT", "CH"], max_length=30)
    companies: list[LocationText] = Field(default_factory=list, max_length=20)
    excluded_companies: list[LocationText] = Field(default_factory=list, max_length=20)
    # Cosine similarity a meaning-only match must reach; keyword matches always count.
    min_similarity: float = Field(0.82, ge=MIN_SIMILARITY, le=1)
    offer_type: Offer | None = None
    offer_types: list[Offer] = Field(default_factory=list, max_length=6)
    entry_level: bool = False
    remote: RemoteMode | None = None
    remote_modes: list[RemoteMode] = Field(default_factory=list, max_length=3)
    employment_type: EmploymentType | None = None
    employment_types: list[EmploymentType] = Field(default_factory=list, max_length=2)
    posted_days: int | None = Field(None, ge=1, le=365)
    seen_days: int | None = Field(None, ge=1, le=365)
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
            for index, place in enumerate(places):
                if isinstance(place, str) and not place.strip():
                    continue
                radius = distances[index] if distances else values.get("radius_km", 25)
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
    cache = {}

    def add(label: str, radius: int, excluded: bool):
        key = label.lower()
        if key not in cache:
            cache[key] = resolve_location(db, label)
        lat, lon = cache[key]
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


def radius_condition(area: dict):
    lat, lon, radius = area["lat"], area["lon"], area["radius_km"]
    latitude_delta = radius / 110
    maximum_latitude = min(90, abs(lat) + latitude_delta)
    longitude_delta = radius / (110 * max(0.01, math.cos(math.radians(maximum_latitude))))
    a = func.power(func.sin(func.radians(JobLocation.lat - lat) / 2), 2) + func.cos(
        func.radians(lat)
    ) * func.cos(func.radians(JobLocation.lat)) * func.power(
        func.sin(func.radians(JobLocation.lon - lon) / 2), 2
    )
    distance = 6371 * 2 * func.asin(func.sqrt(func.least(1.0, a)))
    return and_(
        JobLocation.lat.is_not(None),
        JobLocation.lon.is_not(None),
        JobLocation.lat.between(lat - latitude_delta, lat + latitude_delta),
        JobLocation.lon.between(lon - longitude_delta, lon + longitude_delta),
        distance <= radius,
    )


def canonical_region():
    aliases = {
        "Bavaria": "DE-BY",
        "Land Berlin": "DE-BE",
        "Hesse": "DE-HE",
        "Mecklenburg-Western Pomerania": "DE-MV",
        "Lower Saxony": "DE-NI",
        "North Rhine-Westphalia": "DE-NW",
        "Rhineland-Palatinate": "DE-RP",
        "Saxony": "DE-SN",
        "Saxony-Anhalt": "DE-ST",
        "Thuringia": "DE-TH",
    }
    for code, name in REGION_LABELS.items():
        aliases.update({code: code, code[3:]: code, name: code})

    def key(value):
        value = value.lower().replace("ä", "ae").replace("ö", "oe").replace("ü", "ue")
        return re.sub(r"[^a-z]", "", value)

    expression = func.lower(JobLocation.region)
    for source, target in (("ä", "ae"), ("ö", "oe"), ("ü", "ue")):
        expression = func.replace(expression, source, target)
    expression = func.regexp_replace(expression, "[^a-z]", "", "g")
    return case({key(value): code for value, code in aliases.items()}, value=expression, else_=None)


def geography_conditions(db: Session, filters: SearchFilters) -> list:
    areas = search_areas(db, filters)
    included = [radius_condition(area) for area in areas if not area["excluded"]]
    excluded = [radius_condition(area) for area in areas if area["excluded"]]
    if filters.regions or filters.excluded_regions:
        region = canonical_region()
        if filters.regions:
            included.append(func.coalesce(region.in_(filters.regions), False))
        if filters.excluded_regions:
            excluded.append(func.coalesce(region.in_(filters.excluded_regions), False))
    where = []
    office = [JobLocation.job_id == Job.id]
    if included:
        office.append(or_(*included))
    if excluded and filters.exclude_location_mode == "workplace":
        office.append(~or_(*excluded))
    if filters.include_remote_anywhere and not included:
        where.append(Job.remote_type == "remote")
    elif included or (excluded and filters.exclude_location_mode == "workplace"):
        eligible = select(JobLocation.id).where(*office).exists()
        choices = [eligible]
        if not included:
            choices.append(~select(JobLocation.id).where(JobLocation.job_id == Job.id).exists())
        if filters.include_remote_anywhere:
            choices.append(Job.remote_type == "remote")
        where.append(or_(*choices))
    if excluded and filters.exclude_location_mode == "job":
        where.append(
            ~select(JobLocation.id).where(JobLocation.job_id == Job.id, or_(*excluded)).exists()
        )
    if filters.located_only:
        where.append(
            select(JobLocation.id)
            .where(
                JobLocation.job_id == Job.id,
                JobLocation.lat.is_not(None),
                JobLocation.lon.is_not(None),
            )
            .exists()
        )
    return where


def sort_order(value: SortOrder) -> list:
    if value in {"relevance", "last_seen"}:
        return [Job.last_seen_at.desc(), Job.id]
    column, direction = value.rsplit("_", 1)
    if column == "salary":
        amount = func.coalesce(Job.salary_min, Job.salary_max)
        ordered = amount.desc() if direction == "desc" else amount.asc()
        return [
            amount.is_(None),
            Job.salary_currency.asc().nulls_last(),
            Job.salary_period.asc().nulls_last(),
            ordered.nulls_last(),
            Job.id,
        ]
    if column == "remote":
        expression = case(
            {"hybrid": 0, "remote": 1, "onsite": 2}, value=Job.remote_type, else_=None
        )
    else:
        expression = func.nullif(
            func.lower(
                {"title": Job.title, "company": Job.company_name, "location": Job.location_text}[
                    column
                ]
            ),
            "",
        )
    ordered = expression.desc() if direction == "desc" else expression.asc()
    return [ordered.nulls_last(), Job.id]


def conditions(db: Session, filters: SearchFilters) -> list:
    where = [Job.closed_at.is_(None)]
    offers = set(filters.offer_types)
    if filters.offer_type:
        offers.add(filters.offer_type)
    if offers:
        where.append(Job.offer_type.in_(sorted(offers)))
    if filters.entry_level:
        where.append(Job.entry_level.is_(True))
    if filters.remote_modes:
        modes = set(filters.remote_modes)
        if filters.remote:
            modes.add(filters.remote)
        where.append(Job.remote_type.in_(sorted(modes)))
    elif filters.remote:
        where.append(Job.remote_type == filters.remote)
    employment = set(filters.employment_types)
    if filters.employment_type:
        employment.add(filters.employment_type)
    if employment:
        where.append(Job.employment_type.overlap(sorted(employment)))
    if filters.posted_days:
        where.append(Job.posted_at >= datetime.now(UTC) - timedelta(days=filters.posted_days))
    if filters.seen_days:
        where.append(Job.last_seen_at >= datetime.now(UTC) - timedelta(days=filters.seen_days))
    if filters.salary_known:
        where.append(Job.salary_min.is_not(None) | Job.salary_max.is_not(None))
    if filters.exclude_staffing:
        where.append(Job.is_staffing_agency.is_not(True))
    for status, codes in (("present", filters.attributes), ("absent", filters.attributes_absent)):
        for code in codes:
            matching = (
                select(JobAttribute.job_id)
                .where(
                    JobAttribute.job_id == Job.id,
                    JobAttribute.code == code,
                    JobAttribute.status == status,
                )
                .exists()
            )
            opposition = (
                select(JobAttribute.job_id)
                .where(
                    JobAttribute.job_id == Job.id,
                    JobAttribute.code == code,
                    JobAttribute.status.in_(
                        ["absent" if status == "present" else "present", "conflicting"]
                    ),
                )
                .exists()
            )
            where.extend((matching, ~opposition))
    for required, terms in ((True, filters.required_text), (False, filters.excluded_text)):
        for term in terms:
            words = term.lower()
            if filters.text_scope == "description":
                # Literal, exactly this field; reads every candidate's description.
                mentions = [func.lower(Job.description_text).contains(words, autoescape=True)]
            else:
                mentions = [func.lower(Job.title).contains(words, autoescape=True)]
            if filters.text_scope == "both" and filters.q.strip():
                # A query leaves few candidates: check their descriptions directly.
                mentions.append(func.lower(Job.description_text).contains(words, autoescape=True))
            elif filters.text_scope == "both":
                # Without a query that read every description (9.8 s for two terms). So
                # literally, but only where the full-text index has the term's words:
                # misses the term inside a longer word (Steuerberater for "Berater").
                mentions.append(
                    Job.id.in_(
                        select(Job.id).where(
                            Job.closed_at.is_(None),
                            Job.search_vector.op("@@")(func.phraseto_tsquery("german", term)),
                            func.lower(Job.description_text).contains(words, autoescape=True),
                        )
                    )
                )
            mention = or_(*mentions)
            where.append(mention if required else ~mention)
    if "ANY" not in filters.countries:
        # A workplace in a selected country, or no workplace at all (e.g. fully remote
        # without a place); jobs only in an unknown country need "ANY".
        # "Remote - Europe" (EU) is open to anyone in a European country.
        allowed = [*filters.countries, *(["EU"] if EUROPE & set(filters.countries) else [])]
        where.append(or_(Job.countries.overlap(allowed), func.cardinality(Job.countries) == 0))
    # Exact employer names, case-insensitive, as offered by the company suggestions.
    company = func.lower(Job.company_name)
    if filters.companies:
        where.append(company.in_([name.lower() for name in filters.companies]))
    if filters.excluded_companies:
        where.append(company.not_in([name.lower() for name in filters.excluded_companies]))
    where.extend(geography_conditions(db, filters))
    return where


def rrf(vector_ids: list, text_ids: list) -> list[tuple]:
    config = settings()
    scores: dict = {}
    for branch, ids, weight in (
        ("vector_rank", vector_ids, config.rrf_vector_weight),
        ("text_rank", text_ids, config.rrf_text_weight),
    ):
        for rank, job_id in enumerate(ids, 1):
            row = scores.setdefault(job_id, {"score": 0.0, "vector_rank": None, "text_rank": None})
            row["score"] += weight / (config.rrf_k + rank)
            row[branch] = rank
    if not (vector_ids and text_ids):
        return list(scores.items())  # one branch: already in its order
    return sorted(scores.items(), key=lambda x: (-x[1]["score"], str(x[0])))


PAGE_SIZE = 100
SPREAD_BLOCK = 10  # the cap holds within every 10 ranks
SPREAD_LIMIT = 1000  # ten pages of 100, the most a search returns


def publisher_groups(db: Session, job_ids: list) -> dict:
    """Job -> publisher. Boards that list the same job are one publisher: one feed under
    several addresses (m&i's clinics share three softgarden subdomains)."""
    parent: dict = {}

    def find(board):
        while parent.setdefault(board, board) != board:
            parent[board] = parent[parent[board]]
            board = parent[board]
        return board

    boards: dict = {}
    for job_id, board in db.execute(
        select(JobSource.job_id, JobSource.company_id).where(JobSource.job_id.in_(job_ids))
    ):
        if job_id in boards:
            parent[find(board)] = find(boards[job_id])
        else:
            boards[job_id] = board
    # ponytail: aliases merge only through jobs among these candidates; a global board-group
    # table refreshed per crawl would catch aliases that never share a candidate.
    return {job_id: find(board) for job_id, board in boards.items()}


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


def search(db: Session, encoder: Encoder | None, filters: SearchFilters, mode="hybrid") -> dict:
    return page_of(db, rank(db, encoder, filters, mode), filters.page)


# Beyond this a place, or beyond NARROW_REGIONS states, leaves too many jobs to compare
# exactly (radius_km goes up to 500, all of Germany): those take the capped index path.
NARROW_KM, NARROW_REGIONS = 100, 3


def narrowed(filters: SearchFilters) -> bool:
    """A filter that leaves a small share of all jobs: a nearby place, a few states or
    named employers."""
    places = filters.location or filters.latitude is not None or filters.locations
    radii = [filters.radius_km, *filters.location_radii]
    return bool(
        (places and max(radii) <= NARROW_KM)
        or 0 < len(filters.regions) <= NARROW_REGIONS
        or filters.companies
    )


def rank(db: Session, encoder: Encoder | None, filters: SearchFilters, mode="hybrid") -> list:
    """Every matching job in result order, as (job id, ranking explanation) pairs."""
    config = settings()
    where = conditions(db, filters)
    query = filters.q.strip()
    vectors, texts = [], []
    similarity: dict = {}
    if query:
        if mode != "keyword" and encoder is not None:  # None: semantic search is off
            vector = encoder.query(query)
            distance = JobEmbedding.embedding.cosine_distance(vector)
            if narrowed(filters):
                # A place, region or employer leaves few jobs: compare them all, exactly.
                similarity = {
                    job_id: 1 - float(value)
                    for job_id, value in db.execute(
                        select(Job.id, distance)
                        .join(JobEmbedding)
                        .where(
                            *where,
                            JobEmbedding.model_key == config.model_key,
                            JobEmbedding.content_hash == Job.content_hash,
                            distance <= 1 - filters.min_similarity,
                        )
                        .order_by(distance, Job.id)
                        .limit(SPREAD_LIMIT)
                    )
                }
            else:
                # Otherwise that exact sort read the whole embedding table per search (65k
                # pages at 150k jobs): the nearest SPREAD_LIMIT (all a search shows) come from
                # the HNSW index (6k pages), then the filters apply to those. The index only
                # serves a query on job_embeddings alone; joined, the planner sorts everything.
                db.execute(text("SET LOCAL hnsw.iterative_scan = relaxed_order"))
                close = {
                    job_id: float(value)
                    for job_id, value in db.execute(
                        select(JobEmbedding.job_id, distance)
                        .where(JobEmbedding.model_key == config.model_key)
                        .order_by(distance)
                        .limit(SPREAD_LIMIT)
                    )
                    if value <= 1 - filters.min_similarity
                }
                passing = set(
                    db.scalars(
                        select(Job.id)
                        .join(JobEmbedding)
                        .where(
                            Job.id.in_(close),
                            JobEmbedding.model_key == config.model_key,
                            JobEmbedding.content_hash == Job.content_hash,
                            *where,
                        )
                    )
                )
                similarity = {
                    job_id: 1 - value
                    for job_id, value in sorted(
                        close.items(), key=lambda row: (row[1], str(row[0]))
                    )
                    if job_id in passing
                }
            vectors = list(similarity)
        if mode != "vector":
            tsquery = func.websearch_to_tsquery("german", query)
            # The full rank reads each job's whole search_vector (~4 KB, out of line): for a
            # broad word that is 100+ MB from disk, 20-30 s on a memory-constrained host. So all matches
            # are first ordered by title, company and place (short, in the row), then by
            # freshness; only the first SPREAD_LIMIT, all a search shows, get the full rank.
            # Up to SPREAD_LIMIT matches the order is exactly the full rank's.
            texts = list(
                db.scalars(
                    select(Job.id)
                    .where(*where, Job.search_vector.op("@@")(tsquery))
                    .order_by(
                        func.ts_rank_cd(Job.title_vector, tsquery).desc(),
                        Job.last_seen_at.desc(),
                        Job.id,
                    )
                )
            )
            full = dict(
                db.execute(
                    select(Job.id, func.ts_rank_cd(Job.search_vector, tsquery)).where(
                        Job.id.in_(texts[:SPREAD_LIMIT])
                    )
                ).all()
            )
            head = sorted(
                texts[:SPREAD_LIMIT], key=lambda job_id: (-full.get(job_id, 0), str(job_id))
            )
            texts = head + texts[SPREAD_LIMIT:]
        ranked = rrf(vectors, texts)
        for job_id, row in ranked:
            row["similarity"] = round(similarity[job_id], 3) if job_id in similarity else None
        if filters.sort == "relevance" and config.publisher_cap:
            head = [job_id for job_id, _ in ranked[:SPREAD_LIMIT]]
            ranked = spread_publishers(ranked, publisher_groups(db, head), config.publisher_cap)
        if filters.sort != "relevance" and ranked:
            ranking = dict(ranked)
            recent_ids = db.scalars(
                select(Job.id)
                .where(Job.id.in_(ranking), *where)
                .order_by(*sort_order(filters.sort))
            )
            ranked = [(job_id, ranking[job_id]) for job_id in recent_ids]
    else:
        ids = list(db.scalars(select(Job.id).where(*where).order_by(*sort_order(filters.sort))))
        ranked = [
            (i, {"score": 0, "vector_rank": None, "text_rank": None, "similarity": None})
            for i in ids
        ]
    return ranked


def page_of(db: Session, ranked: list, page: int) -> dict:
    """One page of a ranking, with the public fields of its jobs."""
    start = (page - 1) * PAGE_SIZE
    selected = ranked[start : start + PAGE_SIZE]
    rows = {
        job.id: job
        for job in db.scalars(
            select(Job)
            # Both out of line, ~3 page reads a job, and not shown in a result list.
            .options(defer(Job.description_text), defer(Job.search_vector))
            .where(Job.id.in_([i for i, _ in selected]), Job.closed_at.is_(None))
        )
    }
    return {
        "results": [
            {**public_job(rows[job_id]), "ranking": ranks}
            for job_id, ranks in selected
            if job_id in rows
        ],
        "page": page,
        "has_more": len(ranked) > start + PAGE_SIZE,
        "candidate_count": len(ranked),
        # Every matching job in rank order, for the map; SearchResponse drops it from the API.
        "ids": [job_id for job_id, _ in ranked],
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


def search_many(
    db: Session,
    encoder: Encoder | None,
    filter_sets: list[SearchFilters],
    page: int,
    sort: SortOrder,
) -> dict:
    """Saved searches combined with OR: jobs any of them finds, in one list. Each result's
    ranking names the searches (their indexes) that found it."""
    config = settings()
    rankings = [rank(db, encoder, filters) for filters in filter_sets]
    found: dict = {}
    for index, ranked in enumerate(rankings):
        for position, (job_id, row) in enumerate(ranked, 1):
            merged = found.setdefault(
                job_id,
                {"score": 0.0, "vector_rank": None, "text_rank": None, "similarity": None},
            )
            merged.setdefault("sources", []).append(index)
            # Same fusion as keyword + vector: a job high in any search ranks high.
            merged["score"] += 1 / (config.rrf_k + position)
            if row.get("similarity") is not None:
                merged["similarity"] = max(merged["similarity"] or 0, row["similarity"])
    if sort == "relevance":
        ranked = sorted(found.items(), key=lambda item: (-item[1]["score"], str(item[0])))
        if config.publisher_cap:
            head = [job_id for job_id, _ in ranked[:SPREAD_LIMIT]]
            ranked = spread_publishers(ranked, publisher_groups(db, head), config.publisher_cap)
    else:  # one order over the union; fused ranks are no date or salary order
        ordered = db.scalars(select(Job.id).where(Job.id.in_(found)).order_by(*sort_order(sort)))
        ranked = [(job_id, found[job_id]) for job_id in ordered]
    return page_of(db, ranked, page)


def public_job(job: Job) -> dict:
    # Explicit allowlist: never serialize ORM objects/description_text as a response.
    return {
        key: getattr(job, key)
        for key in (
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
    }
