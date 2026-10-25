import asyncio
import logging
from datetime import UTC, datetime

from sqlalchemy import select

from jobsearch.config import settings
from jobsearch.db import session
from jobsearch.db.models import Company, CrawlRun, HttpResource, JobSource
from jobsearch.ingestion.store import expire_stored_sources, persist
from jobsearch.sources.base import Fetcher
from jobsearch.sources.generic import Generic
from jobsearch.sources.greenhouse import Greenhouse
from jobsearch.sources.http import PoliteClient
from jobsearch.sources.personio import Personio
from jobsearch.sources.successfactors import SuccessFactors

logger = logging.getLogger(__name__)


class SourceContext:
    """Shared polite transport plus the active URLs owned by this one registry source."""

    def __init__(self, client: PoliteClient, known_sources: dict[str, str]):
        self.client = client
        self.known_sources = known_sources

    async def get(self, url: str, headers: dict[str, str] | None = None):
        return await self.client.get(url, headers)

    async def get_unconditional(self, url: str, *, same_origin: bool = False):
        return await self.client.get_unconditional(url, same_origin=same_origin)


class Validators:
    def load(self, url: str) -> dict[str, str]:
        with session() as db:
            row = db.get(HttpResource, url)
            if not row:
                return {}
            return {
                k: v
                for k, v in (("If-None-Match", row.etag), ("If-Modified-Since", row.last_modified))
                if v
            }


async def crawl_all() -> list[dict]:
    from jobsearch.sources.ba import BA

    config = settings()
    with session() as db:
        expired = expire_stored_sources(db)
        companies = list(
            db.execute(
                select(Company.id, Company.name, Company.ats_type, Company.board_url)
                .where(Company.enabled.is_(True))
                .order_by(Company.id)
            )
        )
    report = []
    logger.info("Closed %d expired source memberships from stored deadlines", expired)
    logger.info("Crawling %d enabled company boards", len(companies))
    async with PoliteClient(config, validators=Validators()) as client:
        for position, company in enumerate(companies, start=1):
            logger.info(
                "[%d/%d] %s (%s): starting",
                position,
                len(companies),
                company.name,
                company.ats_type,
            )
            if company.ats_type == "ba" and not (config.ba_enabled and config.ba_access_confirmed):
                report.append({"company": company.name, "status": "disabled_access_unresolved"})
                logger.info("%s: skipped; source access is not enabled", company.name)
                continue
            with session() as db:
                run = CrawlRun(company_id=company.id, scope=company.board_url)
                db.add(run)
                db.flush()
                run_id = run.id
            try:
                adapter = {
                    "personio": Personio(),
                    "greenhouse": Greenhouse(),
                    "ba": BA(),
                    "generic": Generic(),
                    "successfactors": SuccessFactors(),
                }[company.ats_type]
                fetcher: Fetcher = client
                if company.ats_type in {"generic", "successfactors"}:
                    with session() as db:
                        known = dict(
                            db.execute(
                                select(JobSource.canonical_url, JobSource.source_job_id)
                                .where(
                                    JobSource.company_id == company.id,
                                    JobSource.closed_at.is_(None),
                                )
                                .order_by(JobSource.last_seen_at, JobSource.source_job_id)
                            ).all()
                        )
                    fetcher = SourceContext(client, known)
                client.pending_validators.clear()
                result = await adapter.crawl(fetcher, company.board_url, company.name)
                logger.info("%s: feed received; saving jobs", company.name)
                with session() as db:
                    board = db.get(Company, company.id)
                    run = db.get(CrawlRun, run_id)
                    if board is None or run is None:
                        raise RuntimeError("Crawl registry entry disappeared")
                    summary = persist(db, board, run, result)
                    # Save validators atomically with membership, never before parsing/ingestion.
                    if result.complete:
                        for url, values in client.pending_validators.items():
                            db.merge(HttpResource(url=url, **values))
                report.append(summary)
                for warning in result.warnings:
                    logger.warning("%s: %s", company.name, warning)
                logger.info(
                    "%s: %s, %d jobs seen", company.name, summary["status"], summary["seen"]
                )
                if not result.unchanged:
                    logger.info(
                        "%s: %d accepted, %d skipped (foreign or unresolved location)",
                        company.name,
                        summary["accepted"],
                        summary["skipped_no_german_location"],
                    )
            except Exception as exc:
                # Never log bodies, contact data, descriptions, or query strings.
                with session() as db:
                    run = db.get(CrawlRun, run_id)
                    board = db.get(Company, company.id)
                    if run is not None:
                        run.status, run.error_code = "failed", type(exc).__name__
                        run.finished_at = datetime.now(UTC)
                    if board is not None:
                        board.last_crawl_status = "failed:" + type(exc).__name__
                        board.last_crawled_at = datetime.now(UTC)
                report.append(
                    {"company": company.name, "status": "failed", "error": type(exc).__name__}
                )
                logger.warning("%s: failed (%s)", company.name, type(exc).__name__)
    return report


def crawl():
    return asyncio.run(crawl_all())
