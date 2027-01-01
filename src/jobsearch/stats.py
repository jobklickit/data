"""Read-only database counts; never select descriptions, snippets, snapshots or credentials."""

import re
import unicodedata
from collections import Counter
from datetime import UTC, datetime
from typing import Literal

from pydantic import BaseModel, Field
from sqlalchemy import and_, func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from jobsearch.config import settings
from jobsearch.db import session
from jobsearch.db.models import (
    Company,
    CrawlRun,
    Job,
    JobEmbedding,
    JobLocation,
    JobSource,
    StatsSnapshot,
)
from jobsearch.ingestion.geocode import COUNTRIES


def _iso(value: datetime | None) -> str | None:
    return value.astimezone(UTC).isoformat() if value is not None else None


def status_label(value: str | None) -> str:
    if not value:
        return "Noch nicht abgerufen"
    if value == "success":
        return "Erfolgreich"
    if value == "partial":
        return "Teilweise eingelesen"
    if value == "running":
        return "Abruf läuft"
    if value.startswith("failed"):
        return "Abruf fehlgeschlagen"
    if value == "disabled_access_unresolved":
        return "Zugriff ungeklärt"
    return "Unbekannter Status"


def _error_code(value: str | None) -> str | None:
    """Publish exception class identifiers, never arbitrary exception messages."""
    return value if value and re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,79}", value) else None


# Board statuses without open jobs that need no row of their own: never crawled, crawled
# empty, or disabled automatically for a known reason.
QUIET_STATUSES = frozenset({None, "success", "gone", "aggregator"})


def index_summary(db: Session) -> dict:
    config = settings()
    current = (
        select(JobEmbedding.job_id)
        .where(
            JobEmbedding.job_id == Job.id,
            JobEmbedding.model_key == config.model_key,
        )
        .exists()
    )
    valid = (
        select(JobEmbedding.job_id)
        .where(
            JobEmbedding.job_id == Job.id,
            JobEmbedding.model_key == config.model_key,
            JobEmbedding.content_hash == Job.content_hash,
        )
        .exists()
    )
    located = (
        select(JobLocation.id)
        .where(
            JobLocation.job_id == Job.id,
            JobLocation.lat.is_not(None),
            JobLocation.lon.is_not(None),
        )
        .exists()
    )
    open_job = Job.closed_at.is_(None)
    # Same rule as the default search, including Europe-wide remote work.
    in_dach = (
        select(JobLocation.id)
        .where(
            JobLocation.job_id == Job.id,
            or_(
                JobLocation.country.in_(COUNTRIES),
                and_(JobLocation.country == "EU", Job.remote_type == "remote"),
            ),
        )
        .exists()
    )
    placeless = ~select(JobLocation.id).where(JobLocation.job_id == Job.id).exists()
    unknown_country = (
        select(JobLocation.id)
        .where(JobLocation.job_id == Job.id, func.coalesce(JobLocation.country, "") == "")
        .exists()
    )
    enabled_boards = (
        select(func.count()).select_from(Company).where(Company.enabled.is_(True)).scalar_subquery()
    )
    last_attempt = func.coalesce(
        select(func.max(CrawlRun.started_at)).scalar_subquery(),
        select(func.max(Company.last_crawled_at)).scalar_subquery(),
    )
    counts = (
        db.execute(
            select(
                func.count(Job.id).label("total_jobs"),
                func.count(Job.id).filter(open_job).label("open_jobs"),
                func.count(Job.id).filter(Job.closed_at.is_not(None)).label("closed_jobs"),
                func.count(func.distinct(Job.company_name))
                .filter(open_job)
                .label("employer_names"),
                func.count(Job.id).filter(and_(open_job, located)).label("located_jobs"),
                func.count(Job.id)
                .filter(and_(open_job, or_(in_dach, placeless)))
                .label("default_country_jobs"),
                func.count(Job.id)
                .filter(and_(open_job, ~in_dach, unknown_country))
                .label("unknown_country_jobs"),
                func.count(Job.id).filter(and_(open_job, valid)).label("valid_embeddings"),
                func.count(Job.id).filter(and_(open_job, ~current)).label("missing_embeddings"),
                func.count(Job.id)
                .filter(and_(open_job, current, ~valid))
                .label("stale_embeddings"),
                enabled_boards.label("enabled_boards"),
                last_attempt.label("last_crawl_attempt"),
            )
        )
        .mappings()
        .one()
    )
    summary = {
        key: int(counts[key])
        for key in (
            "total_jobs",
            "open_jobs",
            "closed_jobs",
            "employer_names",
            "located_jobs",
            "default_country_jobs",
            "unknown_country_jobs",
            "valid_embeddings",
            "missing_embeddings",
            "stale_embeddings",
            "enabled_boards",
        )
    }
    open_count = summary["open_jobs"]
    return {
        **summary,
        "pending_embeddings": open_count - summary["valid_embeddings"],
        "other_country_jobs": open_count
        - summary["default_country_jobs"]
        - summary["unknown_country_jobs"],
        "located_percent": summary["located_jobs"] / open_count * 100 if open_count else None,
        "embedding_percent": summary["valid_embeddings"] / open_count * 100 if open_count else None,
        "last_crawl_attempt": _iso(counts["last_crawl_attempt"]),
        "model_key": config.model_key,
        "captured_at": datetime.now(UTC).isoformat(),
    }


def database_stats() -> dict:
    """Take one read-only PostgreSQL snapshot; loading a model or crawling is unnecessary."""
    with session() as db:
        db.connection(
            execution_options={
                "isolation_level": "REPEATABLE READ",
                "postgresql_readonly": True,
            }
        )
        summary = index_summary(db)
        membership = (
            select(
                JobSource.company_id,
                func.count().filter(JobSource.closed_at.is_(None)).label("active_entries"),
                func.count(func.distinct(JobSource.job_id))
                .filter(
                    and_(
                        JobSource.closed_at.is_(None),
                        Job.closed_at.is_(None),
                    )
                )
                .label("open_jobs"),
            )
            .join(Job)
            .group_by(JobSource.company_id)
            .subquery()
        )
        latest = (
            select(CrawlRun.company_id, func.max(CrawlRun.id).label("run_id"))
            .group_by(CrawlRun.company_id)
            .subquery()
        )
        rows = db.execute(
            select(
                Company.id,
                Company.name,
                Company.ats_type,
                Company.enabled,
                Company.last_crawl_status,
                Company.last_crawled_at,
                func.coalesce(membership.c.active_entries, 0).label("active_source_entries"),
                func.coalesce(membership.c.open_jobs, 0).label("open_jobs_from_board"),
                CrawlRun.seen_count.label("last_run_seen"),
                CrawlRun.complete.label("last_run_complete"),
                CrawlRun.status.label("last_run_status"),
                CrawlRun.started_at.label("last_run_started_at"),
                CrawlRun.finished_at.label("last_run_finished_at"),
                CrawlRun.error_code.label("last_run_error_code"),
            )
            .outerjoin(membership, membership.c.company_id == Company.id)
            .outerjoin(latest, latest.c.company_id == Company.id)
            .outerjoin(CrawlRun, CrawlRun.id == latest.c.run_id)
            .order_by(Company.enabled.desc(), Company.name, Company.id)
        ).mappings()
        boards = []
        for row in rows:
            latest_status = row["last_run_status"] or row["last_crawl_status"]
            legacy_error = (row["last_crawl_status"] or "").partition("failed:")[2]
            boards.append(
                {
                    "id": row["id"],
                    "name": row["name"],
                    "source": row["ats_type"],
                    "enabled": row["enabled"],
                    "last_crawl_status": latest_status,
                    "status_label": status_label(latest_status),
                    "last_crawled_at": _iso(row["last_run_started_at"] or row["last_crawled_at"]),
                    "active_source_entries": row["active_source_entries"],
                    "open_jobs_from_board": row["open_jobs_from_board"],
                    "last_run_seen": (
                        None if latest_status in {"running", "failed"} else row["last_run_seen"]
                    ),
                    "last_run_complete": row["last_run_complete"],
                    "last_run_status": row["last_run_status"],
                    "last_run_started_at": _iso(row["last_run_started_at"]),
                    "last_run_finished_at": _iso(row["last_run_finished_at"]),
                    "error_code": _error_code(
                        row["last_run_error_code"] if row["last_run_status"] else legacy_error
                    ),
                }
            )
        all_statuses = Counter(row["last_crawl_status"] or "not_crawled" for row in boards)
        enabled_statuses = Counter(
            row["last_crawl_status"] or "not_crawled" for row in boards if row["enabled"]
        )
        # Tens of thousands of discovered boards are never crawled or empty; listing them
        # made the page ~20 MB. Show boards with open jobs or an unexplained status; the
        # status totals above still count every board.
        listed = [
            row
            for row in boards
            if row["open_jobs_from_board"] or row["last_crawl_status"] not in QUIET_STATUSES
        ]
        return {
            "summary": summary,
            "boards_total": len(boards),
            "boards_unlisted": len(boards) - len(listed),
            "boards_enabled": sum(1 for row in boards if row["enabled"]),
            "boards_disabled": sum(1 for row in boards if not row["enabled"]),
            "board_status_totals": dict(sorted(all_statuses.items())),
            "enabled_board_status_totals": dict(sorted(enabled_statuses.items())),
            "boards": listed,
            "counting_note": (
                "Current database state, not the number added by the latest crawl. "
                "Employer names are distinct Job.company_name labels, "
                "not legal-entity verification. "
                "One canonical job can have active memberships in several source boards. "
                "Last-run seen counts are not comparable across partial, failed or unchanged runs; "
                "HTTP 304 may reuse earlier source membership counts."
            ),
        }


def save_snapshot() -> None:
    """Store the page once after a crawl; the data only changes while crawling."""
    data = database_stats()
    # Bind the multi-megabyte JSON only once, including on updates.
    snapshot = insert(StatsSnapshot).values(id=1, data=data)
    with session() as db:
        db.execute(
            snapshot.on_conflict_do_update(
                index_elements=["id"],
                set_={"data": snapshot.excluded.data, "computed_at": func.now()},
            )
        )


_stored: tuple[datetime, dict] | None = None


def stats_snapshot() -> dict:
    """The stored page; computed live only before the first crawl stored one.

    Kept in memory until a crawl stores the next: it is 33 MB, and every filter and page
    of the board table asks for it."""
    global _stored
    with session() as db:
        computed_at = db.scalar(select(StatsSnapshot.computed_at).where(StatsSnapshot.id == 1))
        if computed_at is None:
            return database_stats()
        if _stored is None or _stored[0] != computed_at:
            data = db.scalar(select(StatsSnapshot.data).where(StatsSnapshot.id == 1))
            _stored = (computed_at, data)
        return _stored[1]


BOARDS_PER_PAGE = 50
BOARD_COLUMNS = (
    "name",
    "enabled",
    "active_source_entries",
    "open_jobs_from_board",
    "status_label",
    "last_crawled_at",
    "last_run_seen",
)


class BoardFilters(BaseModel):
    """Which source boards to list, 50 per page."""

    q: str = Field("", max_length=100, description="Part of a board's name or error code.")
    status: Literal["success", "partial", "failed", "running"] | None = Field(
        None, description="Result of the latest crawl."
    )
    source: str = Field("", max_length=40, description="Applicant system, one of `sources`.")
    enabled: bool | None = Field(None, description="Whether the board is still crawled.")
    sort: str = Field(
        "-open_jobs_from_board",
        pattern=f"^-?({'|'.join(BOARD_COLUMNS)})$",
        description=f"One of {', '.join(BOARD_COLUMNS)}; a leading - sorts descending.",
    )
    page: int = Field(1, ge=1)


def _folded(value: str) -> str:
    return unicodedata.normalize("NFKD", value).casefold()  # "Ä" sorts within A, not after Z


def stats_page(data: dict, filters: BoardFilters) -> dict:
    """The statistics with one page of the matching boards instead of all of them."""
    text = _folded(filters.q.strip())
    boards = [
        board
        for board in data["boards"]
        if (text in _folded(board["name"]) or text in _folded(board["error_code"] or ""))
        and filters.status in (None, (board["last_crawl_status"] or "").partition(":")[0])
        and filters.source in ("", board["source"])
        and filters.enabled in (None, board["enabled"])
    ]
    column = filters.sort.removeprefix("-")

    def key(board: dict):
        value = board[column]
        return _folded(value) if isinstance(value, str) else value

    # Boards without a value come last in both directions.
    known = [board for board in boards if board[column] is not None]
    known.sort(key=key, reverse=filters.sort.startswith("-"))
    boards = known + [board for board in boards if board[column] is None]
    pages = max(1, -(-len(boards) // BOARDS_PER_PAGE))
    page = min(filters.page, pages)
    return {
        **data,
        "boards": boards[(page - 1) * BOARDS_PER_PAGE : page * BOARDS_PER_PAGE],
        "boards_matching": len(boards),
        "page": page,
        "pages": pages,
        "sources": sorted({board["source"] for board in data["boards"]}),
    }


def stored_summary(db: Session) -> dict:
    """Only the index counts from the stored page, for the search page header."""
    data = db.scalar(select(StatsSnapshot.data["summary"]).where(StatsSnapshot.id == 1))
    return data if data is not None else index_summary(db)
