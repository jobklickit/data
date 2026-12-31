import logging
from collections import defaultdict
from dataclasses import asdict, astuple
from datetime import UTC, datetime
from decimal import Decimal
from itertools import batched
from uuid import uuid4

from sqlalchemy import delete, func, insert, or_, select, update
from sqlalchemy.orm import Session

from jobsearch.attributes import RULE_VERSION, extract_attributes
from jobsearch.db.attributes import JobAttribute
from jobsearch.db.models import Company, CrawlRun, Job, JobLocation, JobSource
from jobsearch.ingestion.geocode import EUROPE, job_locations
from jobsearch.ingestion.normalize import NormalizedJob, normalize, unwanted
from jobsearch.ingestion.opportunities import derive_opportunity
from jobsearch.sources.base import CrawlResult, Location, SourceJob

logger = logging.getLogger(__name__)


def _snapshot_expiry(value: object) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        expires = datetime.fromisoformat(value)
    except ValueError:
        return None
    return expires.replace(tzinfo=UTC) if expires.tzinfo is None else expires


def expire_stored_sources(db: Session, *, now: datetime | None = None) -> int:
    """Apply explicit stored deadlines even when their source is disabled or unavailable,
    and close what disabled boards still list: they are never crawled again, so nothing
    else would (a board in data/exclusions.txt, or disabled by hand)."""
    now = now or datetime.now(UTC)
    affected = set()
    expired = 0
    # Separate statements let PostgreSQL use the company key and partial deadline
    # index independently. A row closed by the first statement cannot match twice.
    for condition in (
        JobSource.company_id.in_(select(Company.id).where(Company.enabled.is_(False))),
        JobSource.valid_through <= now,
    ):
        closed = db.scalars(
            update(JobSource)
            .where(JobSource.closed_at.is_(None), condition)
            .values(closed_at=now)
            .returning(JobSource.job_id)
        ).all()
        affected.update(closed)
        expired += len(closed)
    if affected:
        logger.info("Refreshing %d jobs after source closures", len(affected))
        refresh_canonical(db, affected)
    return expired


def refresh_canonical(db: Session, job_ids) -> None:
    """Re-derive jobs from their open sources. A handful of queries per 1000 jobs: asked
    per job it was ~7 round trips each, most of a board's save over a remote connection."""
    for batch in batched(sorted(set(job_ids), key=str), 1000):
        _refresh(db, list(batch))


def _refresh(db: Session, job_ids: list) -> None:
    jobs = {job.id: job for job in db.scalars(select(Job).where(Job.id.in_(job_ids)))}
    open_sources = defaultdict(list)
    for source, ats_type in db.execute(
        select(JobSource, Company.ats_type)
        .join(Company)
        .where(JobSource.job_id.in_(job_ids), JobSource.closed_at.is_(None))
        .order_by(JobSource.first_seen_at, JobSource.company_id, JobSource.source_job_id)
    ):
        open_sources[source.job_id].append((source, ats_type))
    now = datetime.now(UTC)
    live = {}  # Job id -> the snapshot it shows now; jobs without an open source close.
    changed = set()
    for job_id, job in jobs.items():
        sources = []
        for source, ats_type in open_sources[job_id]:
            expires = _snapshot_expiry(source.snapshot.get("valid_through"))
            if expires is not None and expires <= now:
                source.closed_at = now
            else:
                sources.append((source, ats_type))
        if not sources:
            if job.closed_at is None:
                job.closed_at = now
            continue
        chosen, _ = min(sources, key=lambda row: row[1] == "ba")
        snapshot = live[job_id] = chosen.snapshot
        if job.content_hash != snapshot["fields"]["content_hash"]:
            changed.add(job_id)
        for key, value in snapshot["fields"].items():
            if key == "posted_at" and value:
                value = datetime.fromisoformat(value)
            if key in {"salary_min", "salary_max"} and value is not None:
                value = Decimal(str(value))
            setattr(job, key, value)
        derive_opportunity(job)
        job.closed_at = None
        job.last_seen_at = max(row[0].last_seen_at for row in sources)
        job.countries = sorted({loc.get("country") or "" for loc in snapshot["locations"]})
    if not live:
        return
    db.execute(delete(JobLocation).where(JobLocation.job_id.in_(list(live))))
    for job_id, snapshot in live.items():
        for loc in snapshot["locations"]:
            # Preserve extra workplace fields in source JSON until their query model is needed.
            fields = {k: v for k, v in loc.items() if k in JobLocation.__table__.columns}
            db.add(JobLocation(job_id=job_id, **fields))
    if changed:
        db.execute(delete(JobAttribute).where(JobAttribute.job_id.in_(changed)))
    ruled = set(
        db.scalars(
            select(JobAttribute.job_id).where(
                JobAttribute.job_id.in_(list(live)),
                JobAttribute.method == "rule",
                JobAttribute.version == RULE_VERSION,
            )
        )
    )
    stale = [job_id for job_id in live if job_id in changed or job_id not in ruled]
    if not stale:
        return
    db.execute(
        delete(JobAttribute).where(JobAttribute.job_id.in_(stale), JobAttribute.method == "rule")
    )
    for job_id in stale:
        for item in extract_attributes(jobs[job_id].title, jobs[job_id].description_text):
            db.add(
                JobAttribute(
                    job_id=job_id,
                    code=item.code,
                    status=item.status,
                    method=item.method,
                    version=item.version,
                    evidence=[asdict(e) for e in item.evidence],
                )
            )


def persist(db: Session, company: Company, run: CrawlRun, result: CrawlResult) -> dict:
    now = datetime.now(UTC)
    accepted, outside = 0, 0
    closed_ids = set(result.closed_source_ids)
    observed_ids = set()
    # Only jobs whose source changed are re-derived; refreshing every job of the board
    # cost ~6 queries per job each crawl (minutes per large board over a remote connection).
    touched = set()
    places: dict[tuple, list[Location]] = {}  # A board names the same few workplaces.
    if result.unchanged:
        # Membership is reusable only for a board previously committed successfully.
        if not db.scalar(
            select(CrawlRun.id)
            .where(
                CrawlRun.company_id == company.id,
                CrawlRun.scope == run.scope,
                CrawlRun.complete.is_(True),
                CrawlRun.id != run.id,
            )
            .limit(1)
        ):
            raise ValueError("304 received without a committed board snapshot")
        db.execute(
            update(JobSource)
            .where(JobSource.company_id == company.id, JobSource.closed_at.is_(None))
            .values(last_seen_at=now, last_run_id=run.id)
        )
    else:
        fresh: list[tuple[SourceJob, NormalizedJob]] = []
        for raw in result.jobs:
            expires = raw.valid_through
            if expires is not None:
                expires = expires.replace(tzinfo=UTC) if expires.tzinfo is None else expires
                if expires <= now:
                    closed_ids.add(raw.source_job_id)
                    continue
            # Only European (or possibly European) jobs are kept: a job whose known
            # workplaces all lie outside Europe is neither stored nor embedded, and an
            # earlier copy closes like any job that left the feed.
            locations = []
            for loc in raw.locations:
                if (key := astuple(loc)) not in places:
                    places[key] = job_locations(db, [loc])
                locations.extend(places[key])
            if locations and all(loc.country and loc.country not in EUROPE for loc in locations):
                outside += 1
                closed_ids.add(raw.source_job_id)  # Also on partial crawls: it moved abroad.
                continue
            normalized = normalize(raw, company.ats_type, locations)
            fields = normalized.fields
            if unwanted(fields["title"], fields["description_text"], placed=bool(locations)):
                closed_ids.add(raw.source_job_id)
                continue
            observed_ids.add(raw.source_job_id)
            fresh.append((raw, normalized))
        reused = result.reused_source_ids - observed_ids - closed_ids
        accepted = len(fresh) + len(reused)
        # The board's stored sources and its cross-source matches in one query each, not
        # two per job (round trips, see refresh_canonical).
        # ponytail: plain IN lists; chunk them if a board ever lists over 65k jobs (bind limit).
        sources = {
            source.source_job_id: source
            for source in db.scalars(
                select(JobSource).where(
                    JobSource.company_id == company.id,
                    JobSource.source_job_id.in_(sorted(observed_ids)),
                )
            )
        }
        hashes = {n.fields["exact_hash"] for raw, n in fresh if raw.source_job_id not in sources}
        matches = defaultdict(list)  # (exact_hash, offer_type) -> other boards' jobs, oldest first
        if hashes:
            for job_id, exact_hash, offer_type in db.execute(
                select(Job.id, Job.exact_hash, Job.offer_type)
                .where(
                    Job.exact_hash.in_(sorted(hashes)),
                    ~select(JobSource.job_id)
                    .where(JobSource.job_id == Job.id, JobSource.company_id == company.id)
                    .exists(),
                )
                .order_by(Job.first_seen_at)
            ):
                matches[exact_hash, offer_type].append(job_id)
        created = []
        observed_ids.update(reused)
        unchanged = list(reused)
        # Keep the last snapshot for a repeated source ID, as the ORM loop did.
        unique = {raw.source_job_id: normalized for raw, normalized in fresh}
        for source_id, normalized in unique.items():
            source = sources.get(source_id)
            snapshot = normalized.snapshot()
            previous = source.snapshot if source is not None else None
            if source_id in result.listing_hashes:
                if previous is not None:
                    previous = previous.copy()
                    previous.pop("join_listing", None)
                same = previous == snapshot
                snapshot["join_listing"] = {
                    "digest": result.listing_hashes[source_id],
                    "checked": now.isoformat(),
                }
            else:
                same = previous == snapshot
            if source is not None and source.closed_at is None and same:
                if source_id in result.listing_hashes:
                    source.snapshot = snapshot
                unchanged.append(source_id)
                continue
            deadline = _snapshot_expiry(snapshot["valid_through"])
            if source is None:
                # Only match across sources; different requisitions on one board stay
                # distinct, so each matched job is taken once.
                match = matches[normalized.fields["exact_hash"], normalized.fields["offer_type"]]
                if match:
                    job_id = match.pop(0)
                else:
                    job_id = uuid4()
                    db.add(Job(id=job_id, **normalized.fields))
                created.append(
                    dict(
                        company_id=company.id,
                        source_job_id=source_id,
                        job_id=job_id,
                        canonical_url=normalized.fields["canonical_url"],
                        snapshot=snapshot,
                        valid_through=deadline,
                        last_seen_at=now,
                        last_run_id=run.id,
                    )
                )
                touched.add(job_id)
            else:
                touched.add(source.job_id)
                source.canonical_url = normalized.fields["canonical_url"]
                source.snapshot = snapshot
                source.valid_through = deadline
                source.last_seen_at = now
                source.closed_at = None
                source.last_run_id = run.id
        db.flush()  # Job foreign keys must exist before inserting source memberships.
        for batch in batched(created, 500):
            db.execute(insert(JobSource).values(list(batch)))
        for ids in batched(unchanged, 5000):
            db.execute(
                update(JobSource)
                .where(
                    JobSource.company_id == company.id,
                    JobSource.source_job_id.in_(ids),
                )
                .values(last_seen_at=now, last_run_id=run.id)
            )
        if result.complete:
            touched.update(
                db.scalars(
                    update(JobSource)
                    .where(
                        JobSource.company_id == company.id,
                        JobSource.last_run_id.is_distinct_from(run.id),
                        JobSource.closed_at.is_(None),
                    )
                    .values(closed_at=now)
                    .returning(JobSource.job_id)
                )
            )
    if result.unlinked_source_ids:
        # Unseen in an earlier successful run too: gone, not one odd page.
        closed_ids.update(
            db.scalars(
                select(JobSource.source_job_id).where(
                    JobSource.company_id == company.id,
                    JobSource.source_job_id.in_(result.unlinked_source_ids),
                    select(CrawlRun.id)
                    .where(
                        CrawlRun.company_id == company.id,
                        CrawlRun.id > func.coalesce(JobSource.last_run_id, 0),
                        CrawlRun.id < run.id,
                        CrawlRun.status.in_(("success", "partial")),
                    )
                    .exists(),
                )
            )
        )
    closed_ids.difference_update(observed_ids)
    if closed_ids or result.closed_urls:
        closing = (
            update(JobSource)
            .where(
                JobSource.company_id == company.id,
                or_(
                    JobSource.source_job_id.in_(sorted(closed_ids)),
                    JobSource.canonical_url.in_(result.closed_urls),
                ),
                JobSource.source_job_id.not_in(sorted(observed_ids)),
                JobSource.closed_at.is_(None),
            )
            .values(closed_at=now)
            .returning(JobSource.job_id)
        )
        touched.update(db.scalars(closing))
    db.flush()
    open_jobs = (
        select(JobSource.job_id)
        .where(JobSource.company_id == company.id, JobSource.closed_at.is_(None))
        .scalar_subquery()
    )
    # A job seen unchanged only gets fresher; this source was just seen, so it is the newest.
    # Only jobs of this run: a partial board leaves some unread, and users see the date.
    seen_now = select(JobSource.job_id).where(
        JobSource.company_id == company.id,
        JobSource.closed_at.is_(None),
        JobSource.last_run_id == run.id,
    )
    db.execute(update(Job).where(Job.id.in_(seen_now)).values(last_seen_at=now))
    # Generic discovery never claims a complete feed. Only count a search that
    # exhausted its candidates without errors, truncation or known closures.
    if (
        company.ats_type == "generic"
        and not result.jobs
        and not result.unchanged
        and not result.closed_source_ids
        and not result.closed_urls
        and "generic_partial_discovery" in result.warnings
        and set(result.warnings) <= {"generic_partial_discovery", "structured_data_incomplete"}
    ):
        company.empty_discoveries = (company.empty_discoveries or 0) + 1
    else:
        company.empty_discoveries = 0
    # Rule upgrades can re-derive a job without a change at the source.
    if result.complete and not touched and not result.warnings:
        company.unchanged_crawls = min(5, (company.unchanged_crawls or 0) + 1)
    else:
        company.unchanged_crawls = 0
    # Jobs without rules of the current version (RULE_VERSION bumped) are re-derived too.
    touched.update(
        db.scalars(
            select(Job.id).where(
                Job.id.in_(open_jobs),
                ~select(JobAttribute.job_id)
                .where(
                    JobAttribute.job_id == Job.id,
                    JobAttribute.method == "rule",
                    JobAttribute.version == RULE_VERSION,
                )
                .exists(),
            )
        )
    )
    refresh_canonical(db, touched)
    run.complete, run.finished_at = result.complete, now
    run.status = "success" if result.complete else "partial"
    # One warning fits the column: the one the dashboard acts on, else the first by name.
    run.error_code = (
        min(set(result.warnings), key=lambda name: (name != "robots_disallowed", name))
        if result.warnings
        else None
    )
    run.seen_count = (
        len(result.jobs) + len(result.reused_source_ids)
        if not result.unchanged
        else (
            db.scalar(
                select(func.count()).where(
                    JobSource.company_id == company.id, JobSource.closed_at.is_(None)
                )
            )
            or 0
        )
    )
    company.last_crawl_status, company.last_crawled_at = run.status, now
    return {
        "company": company.name,
        "status": run.status,
        "seen": run.seen_count,
        "unchanged": result.unchanged,
        "accepted": None if result.unchanged else accepted,
        "outside_europe": None if result.unchanged else outside,
        "warnings": sorted(set(result.warnings)),
    }
