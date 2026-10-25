from collections.abc import Mapping
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated
from urllib.parse import urlsplit
from uuid import UUID

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError
from sqlalchemy import select
from starlette.concurrency import run_in_threadpool

from jobsearch.api import discovery, frontend, markdown
from jobsearch.api.auth import ip_identity, rate_limit, require_key
from jobsearch.api.mcp import McpServices, build_mcp
from jobsearch.api.schemas import JobDetail, JobPublic, SearchResponse
from jobsearch.api.web import JobDetailView, SearchView, StatsView, WebConfig
from jobsearch.attributes import TAXONOMY
from jobsearch.config import settings
from jobsearch.db import session
from jobsearch.db.attributes import JobAttribute
from jobsearch.db.models import Company, Job, JobLocation, JobSource
from jobsearch.embeddings import Encoder, InferenceBusy
from jobsearch.search import (
    REGION_LABELS,
    SearchFilters,
    UnknownLocation,
    public_job,
    search,
    search_areas,
)
from jobsearch.stats import database_stats, index_summary
from jobsearch.web.presentation import (
    EMPLOYMENT,
    OFFERS,
    REMOTE,
    SORT_OPTIONS,
    decorate_job,
    filter_chips,
    search_url,
    table_sort_controls,
)

WEB = Path(__file__).parents[1] / "web"


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Models are prepared during setup, never downloaded by a search request.
    app.state.encoder = Encoder()
    origin = settings().public_base_url
    parsed_origin = urlsplit(origin)
    public_host = parsed_origin.hostname
    server, transport = build_mcp(
        McpServices(
            search=mcp_search,
            get_job=lambda job_id: api_job(job_id),
            get_attributes=lambda: attribute_catalog(),
            get_database_stats=lambda: database_stats(),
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
    async with server.session_manager.run():
        yield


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


@app.middleware("http")
async def headers_and_budget(request: Request, call_next):
    is_mcp = request.url.path in {"/mcp", "/mcp/"}
    if (
        is_mcp
        or request.url.path in ("/", "/statistik", "/api/v1/search")
        or request.url.path.startswith(("/api/v1/jobs/", "/jobs/", "/web/"))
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
    response.headers["Content-Security-Policy"] = frontend.frontend_csp()
    response.headers["Referrer-Policy"] = "no-referrer"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Cache-Control"] = frontend.cache_control(
        request.url.path, response.status_code
    )
    response.headers["Link"] = discovery.discovery_link_header()
    response.headers["Content-Signal"] = discovery.CONTENT_SIGNAL
    return response


def check_ip_budget(request: Request) -> None:
    with session() as db:
        rate_limit(
            db,
            "ip:" + ip_identity(request),
            120
            if request.url.path.startswith("/api/") or request.url.path in {"/mcp", "/mcp/"}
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


PAGES = {
    "ueber": (
        "Über das Projekt",
        "Freie, nicht kommerzielle Jobsuche für den Berufseinstieg in Deutschland. "
        "Keine bezahlten Platzierungen.",
    ),
    "datenquellen": (
        "Datenquellen",
        "Originalanzeigen von Arbeitgebern und Bewerbungssystemen. "
        "BA: Zugriff ungeklärt, deshalb deaktiviert. Volltexte bleiben intern.",
    ),
    "impressum": (
        "Impressum",
        "Josef Müller, Obere Gasse 15, 72108 Rottenburg. Kontakt: https://jobklick.it",
    ),
    "datenschutz": (
        "Datenschutz",
        "Keine Konten, keine Tracking-Skripte und keine Cookies. "
        "Für den Missbrauchsschutz verarbeiten wir kurzlebige, pseudonymisierte "
        "IP-Kennungen. Gemerkte Stellen liegen im localStorage dieses Browsers. "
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


def degree_status(db, job: dict) -> None:
    statuses = set(
        db.scalars(
            select(JobAttribute.status).where(
                JobAttribute.job_id == job["id"], JobAttribute.code == "education.university"
            )
        )
    )
    if statuses == {"present"}:
        job["degree_label"] = "Erforderlich"
    elif statuses == {"absent"}:
        job["degree_label"] = "Nicht erforderlich"
    elif "conflicting" in statuses or {"present", "absent"} <= statuses:
        job["degree_label"] = "Widersprüchliche Angaben"


@app.get("/web/search", response_model=SearchView, include_in_schema=False)
def web_search(
    request: Request,
    filters: Annotated[SearchFilters, Query()],
    selected: UUID | None = None,
):
    results: list[dict] = []
    summary, selected_job, origin, error = None, None, None, None
    points: list[dict] = []
    areas: list[dict] = []
    has_more, candidate_count = False, 0
    with session() as db:
        summary = index_summary(db)
        try:
            areas = search_areas(db, filters)
            first_area = next((area for area in areas if not area["excluded"]), None)
            if first_area is not None:
                origin = {key: first_area[key] for key in ("lat", "lon")}
            # Validate before decoration: its dict expansion must never copy internal fields.
            payload = SearchResponse.model_validate(search(db, request.app.state.encoder, filters))
            results = [
                decorate_job(hit.model_dump(), filters, (filters.page - 1) * 20 + position)
                for position, hit in enumerate(payload.results, start=1)
            ]
            has_more, candidate_count = payload.has_more, payload.candidate_count
            if results:
                selected_job = next((job for job in results if job["id"] == selected), results[0])
                degree_status(db, selected_job)
            visible = {job["id"]: job for job in results}
            if visible:
                for job_id, lat, lon, city, precision in db.execute(
                    select(
                        JobLocation.job_id,
                        JobLocation.lat,
                        JobLocation.lon,
                        JobLocation.city,
                        JobLocation.precision,
                    )
                    .where(
                        JobLocation.job_id.in_(visible),
                        JobLocation.lat.is_not(None),
                        JobLocation.lon.is_not(None),
                    )
                    .order_by(JobLocation.job_id, JobLocation.id)
                    .limit(200)
                ):
                    job = visible[job_id]
                    points.append(
                        {
                            "id": job_id,
                            "title": job["title"],
                            "company_name": job["company_name"],
                            "location_text": city,
                            "canonical_url": job["canonical_url"],
                            "lat": float(lat),
                            "lon": float(lon),
                            "precision": precision,
                        }
                    )
        except UnknownLocation as exc:
            error = str(exc)
            areas, points, origin = [], [], None
    return {
        "filters": filters,
        "results": results,
        "selected_job": selected_job,
        "index_summary": summary,
        "active_filters": filter_chips(filters),
        "table_sort": table_sort_controls(filters),
        "next_url": search_url(filters, page=filters.page + 1),
        "previous_url": search_url(filters, page=max(1, filters.page - 1)),
        "reset_url": search_url(SearchFilters(q=filters.q)),
        "page": filters.page,
        "has_more": has_more,
        "candidate_count": candidate_count,
        "result_count": len(results),
        "map_points": points,
        "map_areas": areas,
        "map_origin": origin,
        "error": error,
    }


@app.get("/web/jobs/{job_id}", response_model=JobDetailView, include_in_schema=False)
def web_job(job_id: UUID, filters: Annotated[SearchFilters, Query()]):
    with session() as db:
        record = db.get(Job, job_id)
        if record is None or record.closed_at is not None:
            raise HTTPException(404, "Stelle nicht gefunden")
        metadata = JobPublic.model_validate(public_job(record)).model_dump()
        job = decorate_job(metadata, filters, position=0)
        job.update(rank_label="—", ranking_explanation=[])
        degree_status(db, job)
    return {"job": job, "back_url": search_url(filters, selected=str(job_id)) + f"#job-{job_id}"}


@app.get("/web/stats", response_model=StatsView, include_in_schema=False)
def web_statistics():
    return database_stats()


@app.get("/", response_class=HTMLResponse, include_in_schema=False)
@app.get("/statistik", response_class=HTMLResponse, include_in_schema=False)
@app.get("/merkliste", response_class=HTMLResponse, include_in_schema=False)
@app.get("/docs", response_class=HTMLResponse, include_in_schema=False)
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
                markdown.stats_document(StatsView.model_validate(database_stats()))
            )
        if request.url.path == "/docs":
            return markdown.response(discovery.api_markdown())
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
