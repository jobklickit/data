import math
import threading
import time
from collections.abc import Mapping
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import urlsplit
from uuid import UUID

from fastapi import Body, Depends, FastAPI, HTTPException, Query, Request
from fastapi import Path as PathParam
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError
from sqlalchemy import func, literal, select
from sqlalchemy.dialects.postgresql import ARRAY
from starlette.concurrency import run_in_threadpool

from jobsearch import index
from jobsearch.api import discovery, frontend, markdown
from jobsearch.api.auth import ip_identity, rate_limit, require_key
from jobsearch.api.mcp import McpServices, build_mcp
from jobsearch.api.schemas import JobDetail, JobPublic, SearchResponse
from jobsearch.api.web import (
    GroupedResponse,
    JobDetailView,
    MapView,
    SearchView,
    StatsView,
    WebConfig,
)
from jobsearch.attributes import TAXONOMY
from jobsearch.config import settings
from jobsearch.db import session
from jobsearch.db.attributes import JobAttribute
from jobsearch.db.models import Company, EmployerLogo, Job, JobLocation, JobSource, Place
from jobsearch.db.skills import related
from jobsearch.embeddings import InferenceBusy, QueryEncoder
from jobsearch.ingestion.geocode import region_code
from jobsearch.search import (
    MAX_COMBINED,
    PAGE_SIZE,
    REGION_LABELS,
    SearchFilters,
    UnknownLocation,
    page_of,
    public_job,
    rank,
    rank_many,
    resolve_location,
    saved_filters,
    search,
    search_areas,
    search_many,
)
from jobsearch.stats import stats_snapshot, stored_summary
from jobsearch.title_groups import label_variants
from jobsearch.web.presentation import (
    EMPLOYMENT,
    OFFERS,
    REMOTE,
    SORT_OPTIONS,
    decorate_job,
    filter_chips,
    place_label,
    search_url,
    table_sort_controls,
)

WEB = Path(__file__).parents[1] / "web"
MAP_POINT_LIMIT = 10_000
# ponytail: per-process TTL, no invalidation on crawl; counts lag up to a minute.
_minute_cache: dict[str, tuple[int, dict]] = {}


def per_minute(key: str, compute) -> dict:
    """Whole-table counts that change once per crawl; recompute at most once a minute."""
    bucket = int(time.monotonic() // 60)
    cached = _minute_cache.get(key)
    if cached is None or cached[0] != bucket:
        cached = _minute_cache[key] = (bucket, compute())
    return cached[1]


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Models are prepared during setup, never downloaded by a search request.
    app.state.encoder = QueryEncoder() if settings().semantic_search else None
    origin = settings().public_base_url
    parsed_origin = urlsplit(origin)
    public_host = parsed_origin.hostname
    server, transport = build_mcp(
        McpServices(
            search=mcp_search,
            get_job=lambda job_id: api_job(job_id),
            get_attributes=lambda: attribute_catalog(),
            get_database_stats=lambda: per_minute("stats", stats_snapshot),
        ),
        allowed_hosts=[
            parsed_origin.netloc,
            f"{public_host}:443",
            "localhost",
            "localhost:*",
            "127.0.0.1",
            "127.0.0.1:*",
            "[::1]",
            "[::1]:*",
        ],
        allowed_origins=[
            origin,
            "http://localhost",
            "http://localhost:*",
            "http://127.0.0.1",
            "http://127.0.0.1:*",
            "http://[::1]",
            "http://[::1]:*",
        ],
        website_url=origin,
    )
    app.state.mcp_http = transport
    # The search index loads in the background and reloads when jobs change; until the
    # first load is done, searches answer 503 (starting_handler).
    stop = threading.Event()
    if settings().index_refresh_seconds:
        index.start(stop)
    try:
        async with server.session_manager.run():
            yield
    finally:
        stop.set()


app = FastAPI(
    title="Offene Jobsuche Deutschland",
    version="0.1.0",
    lifespan=lifespan,
    docs_url=None,
    redoc_url=None,
    servers=[{"url": settings().public_base_url}],
)
app.mount("/static", StaticFiles(directory=str(WEB / "static")), name="static")
app.include_router(discovery.router)

FILTER_LABELS = {
    "q": "Suchtext",
    "location": "Ort oder Koordinaten",
    "latitude": "Breitengrad",
    "longitude": "Längengrad",
    "radius_km": "Umkreis in km",
    "locations": "Weiterer Ort",
    "location_radii": "Umkreis des weiteren Orts in km",
    "excluded_locations": "Ausgeschlossener Ort",
    "excluded_location_radii": "Ausgeschlossener Umkreis in km",
    "regions": "Bundesland",
    "excluded_regions": "Ausgeschlossenes Bundesland",
    "required_text": "Pflichttext",
    "excluded_text": "Ausgeschlossener Text",
    "text_scope": "Textbereich",
    "countries": "Land",
    "companies": "Unternehmen",
    "excluded_companies": "Ausgeschlossenes Unternehmen",
    "offer_type": "Angebotsart",
    "offer_types": "Angebotsart",
    "employment_type": "Arbeitszeit",
    "employment_types": "Arbeitszeit",
    "entry_level": "Nur Berufseinstieg",
    "remote": "Arbeitsmodell",
    "remote_modes": "Arbeitsmodell",
    "include_remote_anywhere": "Zusätzlich vollständig remote",
    "exclude_location_mode": "Ausschluss bei mehreren Arbeitsorten",
    "located_only": "Nur Stellen mit Kartenpunkt",
    "posted_days": "Veröffentlicht in den letzten Tagen",
    "seen_days": "Gesehen in den letzten Tagen",
    "salary_known": "Nur Stellen mit Gehaltsangabe",
    "sort": "Sortierung",
    "exclude_staffing": "Personaldienstleister ausschließen",
    "page": "Ergebnisseite",
    "attributes": "Merkmal",
    "attributes_absent": "Ausgeschlossenes Merkmal",
}


def filter_validation_message(error: Mapping) -> str:
    field = next((part for part in error["loc"] if part in SearchFilters.model_fields), None)
    label = FILTER_LABELS.get(field, "Suchfilter")
    kind, limits = error["type"], error.get("ctx", {})
    if kind == "value_error":
        message = error["msg"].removeprefix("Value error, ")
    elif kind in {"int_parsing", "float_parsing", "finite_number"}:
        message = "Bitte eine gültige Zahl eingeben."
    elif kind == "greater_than_equal":
        message = f"Bitte einen Wert ab {limits['ge']} eingeben."
    elif kind == "less_than_equal":
        message = f"Bitte einen Wert bis {limits['le']} eingeben."
    elif kind == "string_too_long":
        message = f"Bitte auf höchstens {limits['max_length']} Zeichen kürzen."
    elif kind == "too_long":
        message = f"Bitte höchstens {limits['max_length']} Werte auswählen."
    else:
        message = "Bitte eine gültige Auswahl oder Eingabe verwenden."
    return f"{label}: {message}"


@app.exception_handler(RequestValidationError)
async def invalid_search_filters(request: Request, exc: RequestValidationError):
    if not request.url.path.startswith("/web/"):
        return await request_validation_exception_handler(request, exc)
    return JSONResponse(
        {"detail": list(dict.fromkeys(filter_validation_message(e) for e in exc.errors()))[:20]},
        status_code=422,
    )


# An SVG opened on its own is a document of our origin; an employer's must not run or load anything.
LOGO_CSP = "default-src 'none'; style-src 'unsafe-inline'; sandbox; frame-ancestors 'none'"


@app.middleware("http")
async def headers_and_budget(request: Request, call_next):
    path = request.url.path
    is_mcp = path in {"/mcp", "/mcp/"}
    # The HTML pages are one static file and /web/config is constant, so they cost no quota:
    # Google files our 429 under "server error (5xx)" (6,339 pages, Dec 2026). The Markdown
    # form of a page queries the database.
    is_page = path in {"/", "/statistik"} or path.startswith("/jobs/")
    if (
        is_mcp
        or path == "/api/v1/search"
        or (path.startswith(("/api/v1/jobs/", "/web/")) and path != "/web/config")
        or (is_page and markdown.wants_markdown(request.headers.get("Accept", "")))
    ):
        try:
            # Run before inference, including for invalid API keys.
            await run_in_threadpool(check_ip_budget, request)
            if is_mcp:
                # This service has no subscriptions or server-initiated events.
                # Refuse SDK legacy GET streams rather than retaining idle connections.
                if request.method != "POST":
                    return JSONResponse(
                        {"detail": "MCP verwendet POST mit stateless Streamable HTTP."},
                        status_code=405,
                        headers={"Allow": "POST", "Cache-Control": "no-store"},
                    )
                await run_in_threadpool(require_key, request.headers.get("X-API-Key"))
        except HTTPException as exc:
            return JSONResponse(
                {"detail": exc.detail},
                status_code=exc.status_code,
                headers={"Cache-Control": "no-store", **(exc.headers or {})},
            )
    response = await call_next(request)
    response.headers["Content-Security-Policy"] = (
        LOGO_CSP if request.url.path.startswith("/logos/") else frontend.frontend_csp()
    )
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Cache-Control"] = frontend.cache_control(
        request.url.path, response.status_code
    )
    response.headers["Link"] = discovery.discovery_link_header()
    response.headers["Content-Signal"] = discovery.CONTENT_SIGNAL
    return response


def check_ip_budget(request: Request) -> None:
    path = request.url.path
    with session() as db:
        if path == "/web/suggest":
            # Typing-ahead is cheap SQL; give it its own bucket so it never eats search budget.
            rate_limit(db, "suggest:" + ip_identity(request), 120)
            return
        if path.startswith("/web/jobs/"):
            # Map popups open job pages; exploring the map must not use up the search budget.
            rate_limit(db, "job:" + ip_identity(request), 60)
            return
        if path == "/web/map":
            # One per search while the map is open; its own bucket for the same reason.
            rate_limit(db, "map:" + ip_identity(request), settings().web_requests_per_minute)
            return
        rate_limit(
            db,
            "ip:" + ip_identity(request),
            120
            if path.startswith("/api/") or path in {"/mcp", "/mcp/"}
            else settings().web_requests_per_minute,
        )


def mcp_search(filters: SearchFilters):
    # Same in-process encoder and retrieval path; no HTTP loopback or extra model copy.
    with session() as db:
        return search(db, app.state.encoder, filters)


@app.exception_handler(InferenceBusy)
async def busy_handler(request: Request, exc: InferenceBusy):
    return JSONResponse(
        {"detail": "Suche ausgelastet. Bitte gleich noch einmal versuchen."},
        status_code=503,
        headers={"Retry-After": "1"},
    )


@app.exception_handler(index.Loading)
async def starting_handler(request: Request, exc: index.Loading):
    return JSONResponse(
        {"detail": "Die Suche startet gerade. Bitte in einer Minute noch einmal versuchen."},
        status_code=503,
        headers={"Retry-After": "30"},
    )


@app.get("/health")
def health():
    with session() as db:
        db.execute(select(1))
    return {"status": "ok"}


@app.get("/api/v1/search", dependencies=[Depends(require_key)], response_model=SearchResponse)
def api_search(request: Request, filters: Annotated[SearchFilters, Query()]):
    try:
        with session() as db:
            return search(db, request.app.state.encoder, filters)
    except UnknownLocation as exc:
        raise HTTPException(422, str(exc)) from exc


@app.get("/api/v1/jobs/{job_id}", dependencies=[Depends(require_key)], response_model=JobDetail)
def api_job(job_id: UUID):
    with session() as db:
        job = db.get(Job, job_id)
        if job is None or job.closed_at is not None:
            raise HTTPException(404, "Stelle nicht gefunden")
        metadata = public_job(job)
        metadata["sources"] = [
            dict(
                source=source_type,
                url=row.canonical_url,
                last_seen_at=row.last_seen_at,
                closed_at=row.closed_at,
            )
            for row, source_type in db.execute(
                select(JobSource, Company.ats_type).join(Company).where(JobSource.job_id == job_id)
            )
        ]
        metadata["locations"] = [
            {
                key: getattr(row, key)
                for key in ("city", "postal_code", "country", "lat", "lon", "precision")
            }
            for row in db.scalars(select(JobLocation).where(JobLocation.job_id == job_id))
        ]
        metadata["attributes"] = [
            dict(code=row.code, status=row.status, method=row.method, version=row.version)
            for row in db.scalars(
                select(JobAttribute)
                .where(JobAttribute.job_id == job_id)
                .order_by(JobAttribute.code, JobAttribute.method)
            )
        ]
        return metadata


@app.get("/api/v1/attributes", dependencies=[Depends(require_key)])
def attribute_catalog():
    return [
        {"code": item.code, "group": item.group, "label": item.label} for item in TAXONOMY.values()
    ]


CONTACT_EMAIL = "jobklickit@jpkmiller.de"  # also in EmployerMailPage.svelte

PAGES = {
    "ueber": (
        "Über das Projekt",
        "Freie, nicht kommerzielle Jobsuche für den Berufseinstieg in Deutschland, "
        "Österreich und der Schweiz. "
        "Keine bezahlten Platzierungen.",
    ),
    "datenquellen": (
        "Datenquellen",
        "Originalanzeigen von Arbeitgebern und Bewerbungssystemen.\n"
        "Logos: aus den Anzeigen der Arbeitgeber, nur zur Kennzeichnung. Die Rechte liegen bei "
        "den Inhabern; auf Wunsch entfernen wir ein Logo.\n"
        "Orte und Postleitzahlen: GeoNames (https://www.geonames.org/), CC BY 4.0; "
        "Karten: © OpenStreetMap-Mitwirkende.",
    ),
    "impressum": (
        "Impressum",
        f"Josef Müller, Obere Gasse 15, 72108 Rottenburg. E-Mail: {CONTACT_EMAIL}",
    ),
    "datenschutz": (
        "Datenschutz",
        "Keine Konten, keine Tracking-Skripte und keine Cookies. "
        "Für den Missbrauchsschutz verarbeiten wir kurzlebige, pseudonymisierte "
        "IP-Kennungen. Gemerkte Stellen liegen im localStorage dieses Browsers. "
        "Auch deine letzten 30 „Passt nicht“-Bewertungen mit Grund liegen in diesem Browser. "
        "Bei der Sortierung nach Relevanz sendet die Suche die IDs von bis zu 30 gemerkten "
        "oder wegen der Aufgaben abgelehnten Stellen, solange „Bewertungen für die Sortierung "
        "nutzen“ an ist (Voreinstellung). Gründe bleiben lokal. Im Menü „Für dich sortiert“ "
        "neben den Filtern kannst du das ausschalten und Bewertungen löschen. "
        "Der Browserstandort wird nur auf deinen Klick ermittelt und bei einer Standortsuche "
        "an unseren Server gesendet; Koordinaten stehen dann auch in der URL und können im "
        "Browserverlauf bleiben. Kartenkacheln laden erst nach „Karte öffnen“ von OpenStreetMap; "
        "dabei erhält OpenStreetMap IP-Adresse, Website-Ursprung und Kartenausschnitt. "
        "Die vollständigen Angaben sind vor Veröffentlichung zu ergänzen.",
    ),
}


ATTRIBUTE_GROUP_LABELS = {
    "career": "Karrierelevel",
    "hours": "Arbeitszeit",
    "flexibility": "Flexibilität",
    "language": "Sprache",
    "contract": "Anstellungsart",
    "other": "Weitere Merkmale",
    "education": "Ausbildungsanforderungen",
    "benefits_financial": "Finanzielle Extras",
    "benefits_time": "Urlaub & Freizeit",
    "benefits_flexibility": "Flexibles Arbeiten",
    "benefits_health": "Gesundheit & Wohlbefinden",
    "benefits_growth": "Entwicklung",
    "benefits_family": "Familie & Sicherheit",
    "benefits_mobility": "Mobilität",
    "benefits_workplace": "Arbeitsumgebung",
    "benefits_team": "Team",
    "benefits_purpose": "Sinn & Nachhaltigkeit",
}


@app.get("/web/config", response_model=WebConfig, include_in_schema=False)
def web_config():
    groups: dict[str, list[dict]] = {}
    for definition in TAXONOMY.values():
        groups.setdefault(definition.group, []).append(
            {"code": definition.code, "group": definition.group, "label": definition.label}
        )
    return {
        "defaults": SearchFilters(),
        "region_labels": REGION_LABELS,
        "sort_options": [{"value": value, "label": label} for value, label in SORT_OPTIONS],
        "attribute_groups": groups,
        "attribute_group_labels": ATTRIBUTE_GROUP_LABELS,
        "info_pages": {
            slug: {"title": title, "content": content} for slug, (title, content) in PAGES.items()
        },
        **{
            key: [{"value": value, "label": label} for value, label in labels.items()]
            for key, labels in (
                ("offer_types", OFFERS),
                ("employment_types", EMPLOYMENT),
                ("remote_modes", REMOTE),
            )
        },
    }


def degree_status(db, jobs: list[dict]) -> None:
    # One query for every visible job, so the client can switch previews without refetching.
    found: dict[str, set[str]] = {}
    for row in db.scalars(
        select(JobAttribute).where(
            JobAttribute.job_id.in_([job["id"] for job in jobs]),
            JobAttribute.code == "education.university",
        )
    ):
        found.setdefault(str(row.job_id), set()).add(row.status)
    for job in jobs:
        statuses = found.get(str(job["id"]), set())
        if statuses == {"present"}:
            job["degree_label"] = "Erforderlich"
        elif statuses == {"absent"}:
            job["degree_label"] = "Nicht erforderlich"
        elif "conflicting" in statuses or {"present", "absent"} <= statuses:
            job["degree_label"] = "Widersprüchliche Angaben"


def add_logos(db, jobs: list[dict]) -> None:
    """The logo stated by the board whose posting is shown, for the employer it names. The same
    ad on another board could state any picture, so its logo is never used instead."""
    # One source per job, the same as store._refresh chooses for the job's fields.
    shown = (
        select(JobSource.job_id, JobSource.company_id)
        .distinct(JobSource.job_id)
        .join(Company, Company.id == JobSource.company_id)
        .where(JobSource.job_id.in_([job["id"] for job in jobs]), JobSource.closed_at.is_(None))
        .order_by(
            JobSource.job_id,
            Company.ats_type == "ba",
            JobSource.first_seen_at,
            JobSource.company_id,
            JobSource.source_job_id,
        )
        .subquery()
    )
    rows = db.execute(
        select(shown.c.job_id, EmployerLogo.digest)
        .join(Job, Job.id == shown.c.job_id)
        .join(
            EmployerLogo,
            (EmployerLogo.company_id == shown.c.company_id)
            & (EmployerLogo.employer == Job.company_name),
        )
        .where(EmployerLogo.data.is_not(None))
    )
    found = {job_id: digest for job_id, digest in rows}
    for job in jobs:
        if digest := found.get(job["id"]):
            job["logo"] = f"/logos/{digest}"


@app.get("/logos/{digest}", include_in_schema=False)
def employer_logo(digest: Annotated[str, PathParam(pattern=r"^[0-9a-f]{64}$")]):
    with session() as db:
        row = db.execute(
            select(EmployerLogo.data, EmployerLogo.media_type)
            .where(EmployerLogo.digest == digest, EmployerLogo.data.is_not(None))
            .limit(1)
        ).first()
    if row is None:
        raise HTTPException(404, "Logo nicht gefunden")
    return Response(row.data, media_type=row.media_type)


def add_distances(db, jobs: list[dict], origin: dict) -> None:
    """Straight-line km to the nearest workplace, only for a single search origin."""
    lat, lon = math.radians(origin["lat"]), origin["lon"]
    by_id = {job["id"]: job for job in jobs}
    points = db.execute(
        select(JobLocation.job_id, JobLocation.city, JobLocation.lat, JobLocation.lon).where(
            JobLocation.job_id.in_(by_id.keys()),
            JobLocation.lat.is_not(None),
            JobLocation.lon.is_not(None),
        )
    )
    for job_id, city, latitude, longitude in points:
        other = math.radians(latitude)
        a = (
            math.sin((other - lat) / 2) ** 2
            + math.cos(lat) * math.cos(other) * math.sin(math.radians(longitude - lon) / 2) ** 2
        )
        km = round(12742 * math.asin(math.sqrt(min(1, a))))
        job = by_id[job_id]
        if km < job.get("distance_km", math.inf):
            job["distance_km"] = km
            if len(job["location_names"]) > 1 and city in job["location_names"]:
                job["location_label"] = place_label(city, job["location_names"])


class InvalidSavedSearch(ValueError):
    pass


def combined_filters(combine: list[str], extra_text: str) -> list[SearchFilters]:
    """The saved searches behind the search bar's @-references, each from its URL query."""
    filter_sets = []
    for saved in combine:
        try:
            filter_sets.append(saved_filters(saved, extra_text))
        except ValueError as exc:  # pydantic's ValidationError included
            raise InvalidSavedSearch("Eine gespeicherte Suche ist ungültig") from exc
    return filter_sets


# Saved searches combined with OR (the search bar's @-references), each its URL query.
# Their own filters apply; of the outer ones only q (added to each), sort and page.
Combine = Annotated[list[str], Query(max_length=MAX_COMBINED)]


@app.get("/web/search", response_model=SearchView, include_in_schema=False)
def web_search(
    request: Request,
    filters: Annotated[SearchFilters, Query()],
    selected: UUID | None = None,
    combine: Combine = [],  # noqa: B006
):
    return render_search(request, filters, selected, combine, {})


@app.post("/web/personalized", response_model=SearchView, include_in_schema=False)
def personalized_search(
    request: Request,
    filters: Annotated[SearchFilters, Query()],
    votes: Annotated[dict[UUID, Literal[1, -1]], Body(max_length=30)],
    selected: UUID | None = None,
    combine: Combine = [],  # noqa: B006
):
    return render_search(request, filters, selected, combine, votes)


def render_search(request, filters, selected, combine, votes):
    results: list[dict] = []
    summary, selected_job, origin, error = None, None, None, None
    source_title = None
    suggestions = []
    areas: list[dict] = []
    has_more, candidate_count = False, 0
    with session() as db:
        # check_ip_budget charged one search; each extra combined search costs one more.
        for _ in combine[1:]:
            rate_limit(db, "ip:" + ip_identity(request), settings().web_requests_per_minute)
        summary = per_minute("summary", lambda: stored_summary(db))
        try:
            filter_sets = combined_filters(combine, filters.q)
            if filters.similar_to and not filters.q.strip() and not filter_sets:
                source_title = db.scalar(
                    select(Job.title).where(Job.id == filters.similar_to, Job.closed_at.is_(None))
                )
                if not source_title:
                    error = "Die Ausgangsstelle ist nicht mehr verfügbar."
            areas = [area for each in filter_sets or [filters] for area in search_areas(db, each)]
            first_area = next((area for area in areas if not area["excluded"]), None)
            if first_area is not None:
                origin = {key: first_area[key] for key in ("lat", "lon")}
            # Validate before decoration: its dict expansion must never copy internal fields.
            encoder = request.app.state.encoder
            if votes and filters.sort == "relevance":
                ranking = (
                    rank_many(db, encoder, filter_sets, filters.sort, votes=votes)
                    if filter_sets
                    else rank(db, encoder, filters, votes=votes)
                )
                found = page_of(db, ranking, filters.page, grouped=True)
            elif filter_sets:
                found = search_many(db, encoder, filter_sets, filters.page, filters.sort)
            else:
                found = search(db, encoder, filters, grouped=True)
            payload = GroupedResponse.model_validate(found)
            if filters.q.strip() and not filter_sets and filters.page == 1:
                suggestions = related(db, filters.q)
            vacancies = []
            for position, hit in enumerate(
                payload.results, start=(filters.page - 1) * PAGE_SIZE + 1
            ):
                job = decorate_job(hit.model_dump(exclude={"alternatives"}), filters, position)
                job["alternatives"] = [
                    decorate_job(other.model_dump(), filters, position)
                    for other in hit.alternatives
                ]
                members = [job, *job["alternatives"]]
                label_variants(members)
                results.append(job)
                vacancies.extend(members)
            has_more, candidate_count = payload.has_more, payload.candidate_count
            if results:
                degree_status(db, vacancies)
                add_logos(db, vacancies)
                if origin and sum(not area["excluded"] for area in areas) == 1:
                    add_distances(db, vacancies, origin)
                selected_job = next((job for job in vacancies if job["id"] == selected), results[0])
        except (UnknownLocation, InvalidSavedSearch) as exc:
            error = str(exc)
            areas, origin = [], None
    return {
        "filters": filters,
        "results": results,
        "selected_job": selected_job,
        "index_summary": summary,
        "related_skills": [x for x in suggestions if not x.get("occupation")],
        "related_titles": [x for x in suggestions if x.get("occupation")],
        "active_filters": filter_chips(filters, source_title),
        "table_sort": table_sort_controls(filters),
        "next_url": search_url(filters, page=filters.page + 1),
        "previous_url": search_url(filters, page=max(1, filters.page - 1)),
        "reset_url": search_url(SearchFilters(q=filters.q)),
        "page": filters.page,
        "has_more": has_more,
        "candidate_count": candidate_count,
        "result_count": len(results),
        "map_areas": areas,
        "map_origin": origin,
        "error": error,
    }


@app.get("/web/map", response_model=MapView, include_in_schema=False)
def web_map(
    request: Request,
    filters: Annotated[SearchFilters, Query()],
    combine: Combine = [],  # noqa: B006
):
    """The workplaces of every matching job, not just one page; the map clusters them
    client-side. Asked for when the map is open: it was part of every search response
    (up to 2.5 MB and 10,000 row reads) with the map closed.
    No source URLs: keyless clients would get up to MAP_POINT_LIMIT links per request."""
    points: list[dict] = []
    with session() as db:
        # As in web_search: check_ip_budget charged one; each extra combined search one more.
        for _ in combine[1:]:
            rate_limit(db, "map:" + ip_identity(request), settings().web_requests_per_minute)
        try:
            filter_sets = combined_filters(combine, filters.q)
            ranking = (
                rank_many(db, request.app.state.encoder, filter_sets, filters.sort)
                if filter_sets
                else rank(db, request.app.state.encoder, filters)
            )
        except (UnknownLocation, InvalidSavedSearch):
            return {"points": []}  # the search response carries the message
        ids = ranking.ids(MAP_POINT_LIMIT)
        if ids:
            # Rank order before the limit, so the cap drops the least relevant rows; one
            # array parameter joined WITH ORDINALITY (array_position per row is O(n²)).
            ranked = (
                func.unnest(literal(ids, ARRAY(JobLocation.job_id.type)))
                .table_valued("job_id", with_ordinality="position")
                .render_derived()
            )
            rows = db.execute(
                select(
                    JobLocation.job_id,
                    Job.title,
                    Job.company_name,
                    JobLocation.lat,
                    JobLocation.lon,
                    JobLocation.city,
                    JobLocation.precision,
                )
                .join(ranked, ranked.c.job_id == JobLocation.job_id)
                .join(Job, Job.id == JobLocation.job_id)
                .where(
                    JobLocation.lat.is_not(None),
                    JobLocation.lon.is_not(None),
                    Job.closed_at.is_(None),  # the index may be minutes old; jobs is not
                )
                .order_by(ranked.c.position, JobLocation.id)
                # Jobs can list many workplaces; bound the rows, not just the job ids.
                .limit(MAP_POINT_LIMIT)
            )
            for job_id, title, company, lat, lon, city, precision in rows:
                points.append(
                    {
                        "id": job_id,
                        "title": title,
                        "company_name": company,
                        "location_text": city,
                        "lat": float(lat),
                        "lon": float(lon),
                        "precision": precision,
                    }
                )
    return {"points": points}


@app.get("/web/jobs/{job_id}", response_model=JobDetailView, include_in_schema=False)
def web_job(job_id: UUID, filters: Annotated[SearchFilters, Query()]):
    with session() as db:
        record = db.get(Job, job_id)
        if record is None or record.closed_at is not None:
            raise HTTPException(404, "Stelle nicht gefunden")
        metadata = JobPublic.model_validate(public_job(record)).model_dump()
        job = decorate_job(metadata, filters, position=0)
        job.update(rank_label="—", ranking_explanation=[])
        degree_status(db, [job])
        add_logos(db, [job])
    return {"job": job, "back_url": search_url(filters, selected=str(job_id)) + f"#job-{job_id}"}


@app.get("/web/suggest", include_in_schema=False)
def web_suggest(
    kind: Literal["place", "text", "company"],
    q: Annotated[str, Query(min_length=2, max_length=100)],
) -> list[dict]:
    prefix = q.strip().lower()
    if kind == "place":
        return place_suggestions(prefix)
    if kind == "company":
        with session() as db:
            rows = index.current(db).suggest_companies(prefix)
        return [{"value": name, "label": f"{count} offen"} for name, count in rows]
    else:
        # ponytail: splits open job titles per request; precompute a word table if jobs reach ~100k.
        word = (
            select(func.regexp_split_to_table(Job.title, r"[^[:alnum:]+#.-]+").label("word"))
            .where(Job.closed_at.is_(None))
            .subquery()
        )
        query = (
            select(word.c.word, literal(None))
            .where(func.lower(word.c.word).startswith(prefix, autoescape=True))
            .group_by(word.c.word)
            .order_by(func.count().desc(), word.c.word)
        )
    with session() as db:
        rows = db.execute(query.limit(10))
        return [{"value": value, "label": label} for value, label in rows]


COUNTRY_LABELS = {"AT": "Österreich", "CH": "Schweiz"}


def area_label(country: str, region: str | None) -> str | None:
    return COUNTRY_LABELS.get(country) or REGION_LABELS.get(region_code(region), region)


def place_suggestions(prefix: str) -> list[dict]:
    """Every suggestion shows its postcode; the value includes it whenever the bare name is
    ambiguous, so choosing a suggestion always resolves to one place."""
    postal = func.nullif(Place.postal_code, "")
    if prefix.isdigit():
        # Shortest name per postcode: "70173 Stuttgart", not "Landeshauptstadt Stuttgart".
        matches = (
            select(
                Place.postal_code,
                Place.city,
                Place.country,
                Place.region,
                func.row_number()
                .over(
                    partition_by=(Place.postal_code, Place.country),
                    order_by=(func.length(Place.city), Place.city),
                )
                .label("name_rank"),
            )
            .where(Place.postal_code.startswith(prefix, autoescape=True))
            .subquery()
        )
        query = (
            select(matches.c.postal_code, matches.c.city, matches.c.country, matches.c.region)
            .where(matches.c.name_rank == 1)
            # A complete code wins; partial input lists German five-digit codes first.
            .order_by(
                (matches.c.postal_code == prefix).desc(),
                func.length(matches.c.postal_code).desc(),
                matches.c.postal_code,
                matches.c.country,
            )
        )
        with session() as db:
            rows = db.execute(query.limit(10)).all()
            return [
                located(db, {"value": f"{code} {city}", "label": area_label(country, region)})
                for code, city, country, region in rows
            ]
    homonyms = func.count().over(partition_by=Place.city_key)
    query = (
        select(
            Place.city, Place.country, Place.region, func.min(postal), func.max(postal), homonyms
        )
        .where(Place.city_key.startswith(prefix, autoescape=True))
        .group_by(Place.city, Place.city_key, Place.country, Place.region)
        .order_by(func.length(Place.city), Place.city, func.min(postal))
    )
    result = []
    with session() as db:
        for city, country, region, low, high, count in db.execute(query.limit(10)).all():
            codes = f"{low}–{high}" if low and high and low != high else low
            area = area_label(country, region)
            # A bare name only works when it means one place; otherwise prefix the postcode.
            value = city if count == 1 or not low else f"{low} {city}"
            label = " · ".join(part for part in (codes, area) if part)
            result.append(located(db, {"value": value, "label": label}))
    return result


def located(db, suggestion: dict) -> dict:
    """Add the point a search for this value resolves to, so the picker map can show it."""
    try:
        suggestion["lat"], suggestion["lon"] = resolve_location(db, suggestion["value"])
    except UnknownLocation:
        pass
    return suggestion


@app.get("/web/stats", response_model=StatsView, include_in_schema=False)
def web_statistics():
    return per_minute("stats", stats_snapshot)


@app.get("/", response_class=HTMLResponse, include_in_schema=False)
@app.get("/statistik", response_class=HTMLResponse, include_in_schema=False)
@app.get("/merkliste", response_class=HTMLResponse, include_in_schema=False)
@app.get("/docs", response_class=HTMLResponse, include_in_schema=False)
@app.get("/vorschlagen", response_class=HTMLResponse, include_in_schema=False)
@app.get("/entfernen", response_class=HTMLResponse, include_in_schema=False)
def frontend_page(request: Request):
    if markdown.wants_markdown(request.headers.get("Accept", "")):
        if request.url.path == "/":
            try:
                filters = markdown.query_filters(request)
                payload = SearchResponse.model_validate(api_search(request, filters))
            except ValidationError as exc:
                errors = "\n".join(
                    "- " + markdown.text(filter_validation_message(error)) for error in exc.errors()
                )
                return markdown.response("# Ungültige Suchfilter\n\n" + errors + "\n", 422)
            return markdown.response(
                markdown.search_document(payload, filters, settings().public_base_url)
            )
        if request.url.path == "/statistik":
            return markdown.response(
                markdown.stats_document(
                    StatsView.model_validate(per_minute("stats", stats_snapshot))
                )
            )
        if request.url.path == "/docs":
            return markdown.response(discovery.api_markdown())
        if request.url.path == "/vorschlagen":
            return markdown.response(
                f"# Arbeitgeber vorschlagen\n\nSchick die https-Adresse der Karriereseite an "
                f"{CONTACT_EMAIL}.\n"
            )
        if request.url.path == "/entfernen":
            return markdown.response(
                f"# Arbeitgeber entfernen\n\nArbeitgeber schreiben von einer Adresse ihrer "
                f"eigenen Domain an {CONTACT_EMAIL}; dann entfernen wir ihre Stellen oder ihr "
                "Logo.\n"
            )
        return markdown.response(
            "# Merkliste\n\nGemerkte Stellen sind ausschließlich im localStorage deines Browsers. "
            "Es gibt keine serverseitige Merkliste und keinen API-Zugriff darauf.\n"
        )
    response = frontend.serve_frontend(request)
    response.headers["Vary"] = "Accept"
    return response


@app.get("/jobs/{job_id}", response_class=HTMLResponse, include_in_schema=False)
def frontend_job(request: Request, job_id: UUID):
    if markdown.wants_markdown(request.headers.get("Accept", "")):
        job = JobDetail.model_validate(api_job(job_id))
        return markdown.response("\n".join(markdown.job_lines(job, heading="#")))
    response = frontend.serve_frontend(request)
    response.headers["Vary"] = "Accept"
    return response


@app.get("/info/{slug}", response_class=HTMLResponse, include_in_schema=False)
def frontend_info(request: Request, slug: str):
    if slug not in PAGES:
        raise HTTPException(404)
    if markdown.wants_markdown(request.headers.get("Accept", "")):
        title, content = PAGES[slug]
        return markdown.response(f"# {markdown.text(title)}\n\n{content}\n")
    response = frontend.serve_frontend(request)
    response.headers["Vary"] = "Accept"
    return response


app.mount(
    "/assets",
    StaticFiles(directory=str(WEB / "dist" / "assets"), check_dir=False),
    name="frontend-assets",
)


async def mcp_transport(scope, receive, send):
    # The SDK owns protocol parsing and version negotiation. Its exact /mcp route
    # avoids redirecting POSTs. Recreated per parent lifespan for safe test/restarts.
    await app.state.mcp_http(scope, receive, send)


app.mount("/", mcp_transport, name="mcp-transport")
