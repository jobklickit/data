import asyncio
import itertools
import logging
import time
from collections import Counter, defaultdict, deque
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from datetime import UTC, datetime, timedelta
from urllib.parse import urlsplit

import httpx
from sqlalchemy import and_, case, exists, false, or_, select, update
from sqlalchemy.dialects.postgresql import insert

from jobsearch.config import settings
from jobsearch.db import session
from jobsearch.db.models import Company, CrawlRun, HttpResource, JobLocation, JobSource
from jobsearch.ingestion import logos
from jobsearch.ingestion.geocode import EUROPE
from jobsearch.ingestion.prepare import dropped
from jobsearch.ingestion.store import expire_stored_sources, persist, refresh_canonical
from jobsearch.sources.ashby import Ashby
from jobsearch.sources.dvinci import DVinci
from jobsearch.sources.factorial import Factorial
from jobsearch.sources.generic import EMPLOYER_INDEX_WARNING, Generic
from jobsearch.sources.greenhouse import Greenhouse
from jobsearch.sources.http import (
    PlatformBlocked,
    PoliteClient,
    TenantGone,
    Throttled,
    describe,
    failure_code,
    personio_host,
    politeness_slot,
)
from jobsearch.sources.join import Join
from jobsearch.sources.lever import Lever
from jobsearch.sources.parsing import parser_pool, peak_mib
from jobsearch.sources.personio import Personio
from jobsearch.sources.recruitee import Recruitee
from jobsearch.sources.schemaorg import LexborHTMLParser
from jobsearch.sources.softgarden import Softgarden
from jobsearch.sources.successfactors import SuccessFactors
from jobsearch.sources.teamtailor import Teamtailor
from jobsearch.sources.urls import blocked_host
from jobsearch.sources.workable import Workable
from jobsearch.sources.workday import Workday

logger = logging.getLogger(__name__)


# A discovered generic site naming more employers than this is a job board or staffing
# portal, not an employer's own postings.
MAX_EMPLOYERS = 5
# No single board may keep a crawl from ending; the slowest took 96 minutes (24 Dec 2026).
# ponytail: what was read by then is lost. Let the generic adapter stop itself and keep it if
# a site that slow is ever worth it.
BOARD_LIMIT = 3 * 3600
# discovery_source of boards nobody looked at (Common Crawl, WDC, a PDF directory, where a
# listed site redirected to): judged as possible job boards. A link kept by hand (`make add`,
# txt:) is not; like them it is named by its host until the postings name the employer.
JUDGED = ("commoncrawl", "wdc", "pdf:", "moved:")
DISCOVERED = (*JUDGED, "txt:")


class Aggregator(Exception):
    pass


class SourceContext:
    """Shared polite transport plus the active URLs owned by this one registry source."""

    def __init__(
        self,
        client: PoliteClient,
        known_sources: dict[str, str],
        timings: defaultdict[str, float],
        light_discovery: bool = False,
    ):
        self.client = client
        self.known_sources = known_sources
        self.timings = timings
        self.light_discovery = light_discovery

    async def _fetch(self, request):
        start = time.monotonic()
        try:
            return await request
        finally:
            self.timings["http"] += time.monotonic() - start

    async def get(self, url: str, headers: dict[str, str] | None = None):
        return await self._fetch(self.client.get(url, headers))

    async def get_unconditional(self, url: str, **options):
        return await self._fetch(self.client.get_unconditional(url, **options))

    async def post_json(self, url: str, body: dict):
        return await self._fetch(self.client.post_json(url, body))

    async def sitemaps(self, url: str) -> list[str]:
        return await self._fetch(self.client.sitemaps(url))


def adapter_for(ats_type: str, details: dict[str, str] | None = None):
    from jobsearch.sources.ba import BA

    return {
        "personio": Personio(),
        "greenhouse": Greenhouse(),
        "ba": BA(),
        "generic": Generic(),
        "successfactors": SuccessFactors(),
        "softgarden": Softgarden(),
        "join": Join(details),
        "recruitee": Recruitee(),
        "dvinci": DVinci(),
        "teamtailor": Teamtailor(),
        "workable": Workable(),
        "lever": Lever(),
        "ashby": Ashby(),
        "factorial": Factorial(),
        "workday": Workday(details),
    }[ats_type]


class Enough(Throttled, httpx.HTTPError):
    """Ends a preview. Adapters keep what they read when a page fails in either way."""


class Preview(SourceContext):
    seconds = 45

    def __init__(self, client: PoliteClient):
        super().__init__(client, {}, defaultdict(float))
        self.end = time.monotonic() + self.seconds
        self.cut = False

    async def _fetch(self, request):
        if time.monotonic() > self.end:
            request.close()
            self.cut = True
            raise Enough("Enough read for a check")
        return await super()._fetch(request)


async def preview(ats_type: str, board_url: str, name: str) -> tuple[list, bool]:
    """The jobs a crawl of this board would find within Preview.seconds, and whether that time
    ran out. Stores nothing and needs no database."""
    async with PoliteClient(settings()) as client:
        client.begin_task()
        fetcher = Preview(client)
        result = await adapter_for(ats_type).crawl(fetcher, board_url, name)
        return result.jobs, fetcher.cut


class Validators:
    """All stored ETag/Last-Modified values, read once: a query per request blocked the
    event loop (and required a round trip each)."""

    def __init__(self):
        with session() as db:
            # Stream columns in batches to avoid building an ORM object per cached URL.
            query = select(
                HttpResource.url, HttpResource.etag, HttpResource.last_modified
            ).execution_options(yield_per=5000)
            self.rows = {
                url: {
                    k: v
                    for k, v in (
                        ("If-None-Match", etag),
                        ("If-Modified-Since", last_modified),
                    )
                    if v
                }
                for url, etag, last_modified in db.execute(query)
            }

    def load(self, url: str) -> dict[str, str]:
        return self.rows.get(url, {})


# Sync SQLAlchemy runs in threads so one board's DB work never stalls every other board's
# HTTP. CRAWL_DB_CONCURRENCY boards may save at once (set per crawl in crawl_all).
DB_SLOTS = asyncio.Semaphore(1)


async def in_db_thread(timings, phase, fn, *args):
    queued = time.monotonic()

    def run():
        started = time.monotonic()
        timings["db_queue"] += started - queued
        try:
            return fn(*args)
        finally:
            timings[phase] += time.monotonic() - started

    async with DB_SLOTS:
        return await asyncio.to_thread(run)


# Boards in flight per shared host. Its requests go one per interval however many wait;
# a few overlap so that one board's save does not idle the host.
LANE = 4


def lanes(companies: list) -> list[deque]:
    """The crawl order split by the host a board's requests queue on: first the boards with
    a host of their own, then one queue per shared host (the Greenhouse API, join.com,
    softgarden.io). Each queue gets its own workers: in one queue, round-robin by type,
    boards waiting for five shared hosts held over half of the 256 workers and paced every
    other board (Nov 2026)."""
    slots: dict[str, deque] = {}
    for company in companies:
        origin = f"https://{urlsplit(company.board_url).netloc}"
        slot = "personio" if personio_host(origin) else politeness_slot(origin)
        slots.setdefault(slot, deque()).append(company)
    shared = [boards for boards in slots.values() if len(boards) > LANE]
    # Preserve the priority order across small hosts with multiple boards.
    shared_ids = {c.id for boards in shared for c in boards}
    own = deque(c for c in companies if c.id not in shared_ids)
    return [own, *shared]


# ponytail: a board that crawled fine but holds no open job that may be in Europe is
# rechecked weekly instead of every crawl; most Greenhouse/Workable boards are foreign and
# share one rate-limited API host (Anduril: 44 MB, no European job). Jobs with an unknown
# country or no workplace count as possibly European. Per-board backoff if a week is too slow.
EMPTY_RECHECK = timedelta(days=7)


def recently_outside_europe():
    """Boards to skip this crawl: checked within EMPTY_RECHECK and without any open job
    that may be in Europe."""
    return and_(
        Company.last_crawl_status.in_(("success", "partial")),
        Company.last_crawled_at > datetime.now(UTC) - EMPTY_RECHECK,
        ~exists().where(
            JobSource.company_id == Company.id,
            JobSource.closed_at.is_(None),
            or_(
                exists().where(
                    JobLocation.job_id == JobSource.job_id,
                    or_(JobLocation.country.in_(EUROPE), JobLocation.country == ""),
                ),
                ~exists().where(JobLocation.job_id == JobSource.job_id),
            ),
        ),
    )


def crawlable(stable_max_hours: int = 72):
    """Enabled boards this crawl visits. IS NOT TRUE, not NOT: a never-crawled board has a
    NULL status and time, and NOT NULL silently dropped all of them (42k boards, Nov 2026)."""
    eligible = and_(Company.enabled.is_(True), recently_outside_europe().is_not(True))
    if not stable_max_hours:
        return eligible
    now = datetime.now(UTC)
    stable = and_(
        Company.last_crawl_status == "success",
        or_(
            and_(
                Company.unchanged_crawls >= 2,
                # Not 24: a crawl that starts at the same time every night would skip a board
                # it reached an hour in, so stable boards were read every second night.
                Company.last_crawled_at > now - timedelta(hours=min(20, stable_max_hours)),
            ),
            and_(
                Company.unchanged_crawls >= 5,
                Company.last_crawled_at > now - timedelta(hours=stable_max_hours),
            ),
        ),
    )
    return and_(eligible, stable.is_not(True))


def board_query(stable_max_hours: int, empty_max_days: int):
    now = datetime.now(UTC)
    productive = exists().where(JobSource.company_id == Company.id)
    empty = and_(Company.ats_type == "generic", Company.empty_discoveries >= 2, ~productive)
    query = select(
        Company.id,
        Company.name,
        Company.ats_type,
        Company.board_url,
        and_(empty, Company.empty_discoveries % 2 == 0).label("light_discovery")
        if empty_max_days > 7
        else false().label("light_discovery"),
    ).where(crawlable(stable_max_hours))
    if empty_max_days > 7:
        waiting = and_(
            empty,
            Company.last_crawl_status == "partial",
            or_(
                Company.last_crawled_at > now - timedelta(days=min(14, empty_max_days)),
                and_(
                    Company.empty_discoveries >= 4,
                    Company.last_crawled_at > now - timedelta(days=empty_max_days),
                ),
            ),
        )
        query = query.where(waiting.is_not(True))
    # New boards first. After 35 days, age takes priority even for a board
    # without any previous jobs, so interrupted runs cannot starve it.
    priority = case(
        (Company.last_crawled_at.is_(None), 0),
        (or_(Company.last_crawled_at <= now - timedelta(days=35), productive), 1),
        else_=2,
    )
    return query.order_by(priority, Company.last_crawled_at, Company.id)


async def crawl_all() -> list[dict]:
    global DB_SLOTS
    config = settings()
    DB_SLOTS = asyncio.Semaphore(config.crawl_db_concurrency)
    start = time.monotonic()
    logger.info("Checking disabled boards and stored deadlines")
    with session() as db:
        expired = expire_stored_sources(db)
        # Also on boards this crawl cannot reach, which would keep such ads forever.
        rejected = dropped(db)
        refresh_canonical(db, rejected)
        selected_at = time.monotonic()
        logger.info(
            "Closed %d expired and %d unwanted sources in %.2fs, selecting boards",
            expired,
            len(rejected),
            selected_at - start,
        )
        companies = list(
            db.execute(board_query(config.crawl_stable_max_hours, config.crawl_empty_max_days))
        )
    loading_at = time.monotonic()
    logger.info(
        "Selected %d boards and committed in %.2fs, loading HTTP validators",
        len(companies),
        loading_at - selected_at,
    )
    validators = Validators()
    logger.info("Loaded HTTP validators in %.2fs", time.monotonic() - loading_at)
    report = []
    outcomes = Counter()
    totals = defaultdict(float)
    seen = accepted = 0

    processes = getattr(config, "crawl_parse_processes", 0)
    queue_size = getattr(config, "crawl_parse_queue_size", 8)
    max_lag = 0.0
    loop = asyncio.get_running_loop()

    def sample_lag(due):
        nonlocal max_lag, timer
        now = loop.time()
        max_lag = max(max_lag, now - due)
        timer = loop.call_at(now + 1, sample_lag, now + 1)

    def progress():
        elapsed = time.monotonic() - started
        logger.info(
            "Completed %d/%d boards, %d jobs seen, %d accepted, outcomes %s, %.1f boards/min",
            len(report),
            len(companies),
            seen,
            accepted,
            dict(outcomes),
            60 * len(report) / elapsed if elapsed else 0,
        )
        if report:
            logger.info(
                "Mean seconds per board: HTTP %.3f, parsing/adapter %.3f, "
                "DB queue %.3f, DB setup %.3f, persistence %.3f",
                *(
                    totals[key] / len(report)
                    for key in ("http", "parse", "db_queue", "setup", "save")
                ),
            )

        logger.info(
            "Main CPU %.1f%%, peak RSS %.0f MiB, max event loop lag %.3fs",
            100 * (time.process_time() - cpu_start) / max(elapsed, 0.001),
            peak_mib(),
            max_lag,
        )
        if parsers and parsers.pages:
            logger.info(
                "HTML pool: %d pages, mean wait %.3fs, mean parse %.3fs, "
                "parser CPU %.1f%%, peak per worker %.0f MiB",
                parsers.pages,
                parsers.wait / parsers.pages,
                parsers.elapsed / parsers.pages,
                100 * parsers.cpu / max(elapsed, 0.001),
                parsers.peak,
            )
        if client and client.requests_timed:
            logger.info(
                "HTTP: %d requests, mean wait %.3fs, DNS %.3fs, transfer %.3fs",
                client.requests_timed,
                client.request_wait / client.requests_timed,
                client.dns_time / client.requests_timed,
                client.transfer_time / client.requests_timed,
            )

    logger.info("Crawling %d enabled company boards", len(companies))
    async with PoliteClient(config, validators=validators) as client:
        # DNS checks (two per request), httpx's own lookups and DB saves all run in the default
        # executor; its stock size (cpu + 4) would cap requests in flight below the global limit.
        threads = config.crawl_global_concurrency * 2 + config.crawl_db_concurrency + 4
        asyncio.get_running_loop().set_default_executor(ThreadPoolExecutor(threads))
        logger.info(
            "Crawl limits: HTTP=%d, DB=%d, HTML=%s, parse processes=%d, queue=%d",
            config.crawl_global_concurrency,
            config.crawl_db_concurrency,
            "Lexbor + BeautifulSoup" if LexborHTMLParser else "BeautifulSoup",
            processes,
            queue_size,
        )
        started = time.monotonic()
        cpu_start = time.process_time()
        position = itertools.count(1)

        async def worker(queue: deque):
            nonlocal seen, accepted
            while queue:
                company = queue.popleft()
                timings = defaultdict(float)
                summary = await crawl_board(
                    client, config, next(position), len(companies), company, timings
                )
                for phase, seconds in timings.items():
                    totals[phase] += seconds
                report.append(summary)
                outcomes[summary["status"]] += 1
                seen += summary.get("seen") or 0
                accepted += summary.get("accepted") or 0
                if len(report) % 100 == 0 and len(report) < len(companies):
                    progress()

        # ponytail: whole-board workers on top of the client's request limits; HTTP stays
        # capped by crawl_global_concurrency and per-origin intervals.
        own, *shared = lanes(companies)
        # If a database failure escapes a worker, stop its siblings before closing
        # the shared client. Otherwise they can record shutdown errors against boards.
        with parser_pool(processes, queue_size) as parsers:
            timer = loop.call_later(1, sample_lag, loop.time() + 1)
            try:
                async with asyncio.TaskGroup() as workers:
                    for _ in range(config.crawl_global_concurrency * 4):
                        workers.create_task(worker(own))
                    for queue in shared:
                        for _ in range(LANE):
                            workers.create_task(worker(queue))
            finally:
                timer.cancel()
    progress()
    return report


def store(company, run_id: int, result, pending) -> dict:
    """Persist one crawled board; raises Aggregator before anything is stored."""
    with session() as db:
        board = db.get(Company, company.id)
        run = db.get(CrawlRun, run_id)
        if board is None or run is None:
            raise RuntimeError("Crawl registry entry disappeared")
        if (
            board.ats_type == "generic"
            and board.discovery_source.startswith(JUDGED)
            and (
                len({job.company_name.casefold() for job in result.jobs}) > MAX_EMPLOYERS
                # Page text names no employer, so a job market's own index of them counts.
                or EMPLOYER_INDEX_WARNING in result.warnings
            )
        ):
            raise Aggregator
        summary = persist(db, board, run, result)
        if board.discovery_source.startswith(DISCOVERED) and result.jobs:
            # Discovered boards are registered under their URL slug; adopt the
            # employer name the feed itself reports.
            names = Counter(job.company_name for job in result.jobs)
            board.name = names.most_common(1)[0][0][:300]
        if summary.get("accepted"):
            summary["logos"] = logos.due(db, board.id, result.jobs, result.logos)
        # Save validators atomically with membership, never before parsing/ingestion.
        if result.complete and pending:
            # One statement: merge() asked for every URL first, a round trip per page.
            upsert = insert(HttpResource)
            db.execute(
                upsert.on_conflict_do_update(
                    index_elements=["url"],
                    set_={name: upsert.excluded[name] for name in ("etag", "last_modified")},
                ),
                [{"url": url, **values} for url, values in pending.items()],
            )
    return summary


async def store_logos(fetcher, timings, company, wanted: list[tuple[str, str]]) -> None:
    """After the board is committed, so that a logo can never change a board's outcome."""

    def save(*args):
        with session() as db:
            logos.save(db, company.id, *args)

    contents: dict[str, bytes | None] = {}  # Subsidiaries often state one picture.
    try:
        async with asyncio.timeout(BOARD_LIMIT):
            for employer, url in wanted:
                if url not in contents:
                    contents[url] = await logos.fetch(fetcher, url)
                await in_db_thread(timings, "save", save, employer, url, contents[url])
    except Exception:
        logger.warning("%s: logos not stored", company.name, exc_info=True)


def recent_join_details(db, company_id, max_hours: int) -> dict[str, str]:
    if not max_hours:
        return {}
    now = datetime.now(UTC)
    cutoff = now - timedelta(hours=min(48, max_hours))
    metadata = JobSource.snapshot["join_listing"]
    return dict(
        db.execute(
            select(JobSource.source_job_id, metadata["digest"].astext).where(
                JobSource.company_id == company_id,
                JobSource.closed_at.is_(None),
                or_(JobSource.valid_through.is_(None), JobSource.valid_through > now),
                metadata["checked"].astext > cutoff.isoformat(),
            )
        ).all()
    )


async def crawl_board(
    client: PoliteClient,
    config,
    position: int,
    total: int,
    company,
    timings: defaultdict[str, float] | None = None,
) -> dict:
    logger.info("[%d/%d] %s (%s): starting", position, total, company.name, company.ats_type)
    if company.ats_type == "ba" and not (config.ba_enabled and config.ba_access_confirmed):
        logger.info("%s: skipped; source access is not enabled", company.name)
        return {"company": company.name, "status": "disabled_access_unresolved"}

    def start_run() -> tuple[int, dict[str, str]]:
        with session() as db:
            run = CrawlRun(company_id=company.id, scope=company.board_url)
            db.add(run)
            db.flush()
            details = {}
            if company.ats_type in ("join", "workday"):
                details = recent_join_details(db, company.id, config.crawl_stable_max_hours)
            return run.id, details

    if timings is None:
        timings = defaultdict(float)
    run_id, details = await in_db_thread(timings, "setup", start_run)
    try:
        if blocked_host(urlsplit(company.board_url).hostname or ""):
            # A job board added to BLOCKED_DOMAINS after registration: disabled and its jobs
            # closed, like any board found to name many employers.
            raise Aggregator
        adapter = adapter_for(company.ats_type, details)
        known = {}
        if company.ats_type in {"generic", "successfactors", "softgarden"}:

            def load_known() -> dict[str, str]:
                with session() as db:
                    return dict(
                        db.execute(
                            select(JobSource.canonical_url, JobSource.source_job_id)
                            .where(
                                JobSource.company_id == company.id,
                                JobSource.closed_at.is_(None),
                            )
                            .order_by(JobSource.last_seen_at, JobSource.source_job_id)
                        ).all()
                    )

            known = await in_db_thread(timings, "setup", load_known)
        fetcher = SourceContext(client, known, timings, getattr(company, "light_discovery", False))
        pending = client.begin_task()
        started = time.monotonic()
        try:
            async with asyncio.timeout(BOARD_LIMIT):
                result = await adapter.crawl(fetcher, company.board_url, company.name)
        finally:
            timings["parse"] += time.monotonic() - started - timings["http"]
        summary = await in_db_thread(timings, "save", store, company, run_id, result, pending)
        logger.info(
            "%s: %s, %s seen, %s accepted%s",
            company.name,
            summary["status"],
            summary["seen"],
            "unchanged" if summary["unchanged"] else summary["accepted"],
            f" ({', '.join(sorted(result.warnings))})" if result.warnings else "",
        )
        await store_logos(fetcher, timings, company, summary.pop("logos", []))
        return summary
    except BrokenProcessPool:
        # A crashed worker invalidates the entire pool, not the source.
        raise
    except Exception as exc:
        # A removed board answers 404/410 or sends robots.txt to its vendor (TenantGone);
        # disable it instead of requesting it every crawl. crawl_runs.error_code keeps which.
        gone = isinstance(exc, TenantGone) or (
            isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code in (404, 410)
        )
        status = "aggregator" if isinstance(exc, Aggregator) else "gone" if gone else "failed"
        # Never log bodies, contact data, descriptions, or query strings.
        await in_db_thread(timings, "save", record_failure, company, run_id, status, exc)
        logger.warning("%s: %s, %s", company.name, status, describe(exc))
        return {
            "company": company.name,
            "status": status,
            "error": failure_code(exc),
        }


def record_failure(company, run_id: int, status: str, exc: Exception) -> None:
    with session() as db:
        now = datetime.now(UTC)
        run = db.get(CrawlRun, run_id)
        board = db.get(Company, company.id)
        if run is not None:
            run.status, run.error_code = "failed", failure_code(exc)
            run.finished_at = now
        if board is not None and not isinstance(exc, PlatformBlocked):
            # A skipped board keeps its last crawl time, so the stalest-first order
            # tries it early next crawl.
            # One 404 can be a single page or a blip; only a second "gone" in a row
            # disables the board.
            disable = status == "aggregator" or (
                status == "gone" and board.last_crawl_status == "gone"
            )
            board.empty_discoveries = 0
            board.unchanged_crawls = 0
            board.last_crawl_status = (
                "failed:" + failure_code(exc) if status == "failed" else status
            )
            board.last_crawled_at = now
            if disable:
                board.enabled = False
                # Never crawled again, so nothing else would close its jobs.
                job_ids = set(
                    db.scalars(
                        update(JobSource)
                        .where(JobSource.company_id == company.id, JobSource.closed_at.is_(None))
                        .values(closed_at=now)
                        .returning(JobSource.job_id)
                    )
                )
                db.flush()
                refresh_canonical(db, job_ids)


def crawl():
    return asyncio.run(crawl_all())
