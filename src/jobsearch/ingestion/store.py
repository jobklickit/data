from dataclasses import asdict, astuple
from datetime import UTC, datetime
from decimal import Decimal
from uuid import uuid4

from sqlalchemy import delete, func, or_, select, update
from sqlalchemy.orm import Session

from jobsearch.attributes import RULE_VERSION, extract_attributes
from jobsearch.db.attributes import JobAttribute
from jobsearch.db.models import Company, CrawlRun, Job, JobLocation, JobSource
from jobsearch.ingestion.geocode import EUROPE, job_locations
from jobsearch.ingestion.normalize import NormalizedJob, normalize
from jobsearch.sources.base import CrawlResult, Location


def _snapshot_expiry(snapshot: dict) -> datetime | None:
    value = snapshot.get("valid_through")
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
    closed = list(
        db.execute(
            update(JobSource)
            .where(
                JobSource.closed_at.is_(None),
                JobSource.company_id.in_(select(Company.id).where(Company.enabled.is_(False))),
            )
            .values(closed_at=now)
            .returning(JobSource.job_id)
        )
        .scalars()
        .all()
    )
    affected = set(closed)
    expired = len(closed)
    sources = db.scalars(
        select(JobSource)
        .where(
            JobSource.closed_at.is_(None),
            JobSource.snapshot["valid_through"].astext.is_not(None),
        )
        .execution_options(yield_per=500)
    )
    for source in sources:
        expires = _snapshot_expiry(source.snapshot)
        if expires is not None and expires <= now:
            source.closed_at = now
            affected.add(source.job_id)
            expired += 1
            if expired % 500 == 0:
                db.flush()
    if affected:
        db.flush()
        for job_id in affected:
            refresh_canonical(db, job_id)
    return expired


def refresh_canonical(db: Session, job_id) -> None:
    sources = list(
        db.execute(
            select(JobSource, Company.ats_type)
            .join(Company)
            .where(JobSource.job_id == job_id, JobSource.closed_at.is_(None))
            .order_by(JobSource.first_seen_at, JobSource.company_id, JobSource.source_job_id)
        )
    )
    job = db.get(Job, job_id)
    if not job:
        return
    now = datetime.now(UTC)
    active = []
    for source, ats_type in sources:
        expires = _snapshot_expiry(source.snapshot)
        if expires is not None and expires <= now:
            source.closed_at = now
            continue
        active.append((source, ats_type))
    sources = active
    if not sources:
        if job.closed_at is None:
            job.closed_at = now
        return
    chosen, _ = min(sources, key=lambda row: row[1] == "ba")
    snapshot = chosen.snapshot
    changed = job.content_hash != snapshot["fields"]["content_hash"]
    for key, value in snapshot["fields"].items():
        if key == "posted_at" and value:
            value = datetime.fromisoformat(value)
        if key in {"salary_min", "salary_max"} and value is not None:
            value = Decimal(str(value))
        setattr(job, key, value)
    job.closed_at = None
    job.last_seen_at = max(row[0].last_seen_at for row in sources)
    db.execute(delete(JobLocation).where(JobLocation.job_id == job_id))
    for loc in snapshot["locations"]:
        # Preserve extra workplace fields in source JSON until their query model is needed.
        fields = {key: value for key, value in loc.items() if key in JobLocation.__table__.columns}
        db.add(JobLocation(job_id=job_id, **fields))
    job.countries = sorted({loc.get("country") or "" for loc in snapshot["locations"]})
    if changed:
        db.execute(delete(JobAttribute).where(JobAttribute.job_id == job_id))
    has_rules = db.scalar(
        select(JobAttribute.code)
        .where(
            JobAttribute.job_id == job_id,
            JobAttribute.method == "rule",
            JobAttribute.version == RULE_VERSION,
        )
        .limit(1)
    )
    if changed or not has_rules:
        db.execute(
            delete(JobAttribute).where(JobAttribute.job_id == job_id, JobAttribute.method == "rule")
        )
        for item in extract_attributes(job.title, job.description_text):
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
            observed_ids.add(raw.source_job_id)
            existing = db.get(JobSource, (company.id, raw.source_job_id))
            accepted += 1
            normalized: NormalizedJob = normalize(raw, company.ats_type, locations)
            if existing:
                source = existing
            else:
                # Only match across sources; different requisitions on one board stay distinct.
                job_id = db.scalar(
                    select(Job.id)
                    .where(
                        Job.exact_hash == normalized.fields["exact_hash"],
                        Job.offer_type == normalized.fields["offer_type"],
                        ~select(JobSource.job_id)
                        .where(JobSource.job_id == Job.id, JobSource.company_id == company.id)
                        .exists(),
                    )
                    .order_by(Job.first_seen_at)
                    .limit(1)
                )
                if job_id is None:
                    job_id = uuid4()
                    db.add(Job(id=job_id, **normalized.fields))
                    db.flush()
                source = JobSource(
                    company_id=company.id, source_job_id=raw.source_job_id, job_id=job_id
                )
                db.add(source)
            snapshot = normalized.snapshot()
            if not (existing and existing.closed_at is None and existing.snapshot == snapshot):
                touched.add(source.job_id)
            source.canonical_url = normalized.fields["canonical_url"]
            source.snapshot = snapshot
            source.last_seen_at = now
            source.closed_at = None
            source.last_run_id = run.id
        db.flush()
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
    db.execute(update(Job).where(Job.id.in_(open_jobs)).values(last_seen_at=now))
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
    for job_id in sorted(touched, key=str):
        refresh_canonical(db, job_id)
    run.complete, run.finished_at = result.complete, now
    run.status = "success" if result.complete else "partial"
    run.error_code = sorted(set(result.warnings))[0] if result.warnings else None
    run.seen_count = (
        len(result.jobs)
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
