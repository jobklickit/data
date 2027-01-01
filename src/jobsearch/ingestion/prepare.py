"""Re-derive stored jobs without crawling (`make prepare`), after a change to how fields
are normalized. Each step works on stored source snapshots and returns the canonical jobs
it changed, which are refreshed in the same transaction."""

import json
import logging
from dataclasses import asdict
from datetime import UTC, datetime
from itertools import batched

from sqlalchemy import func, select, text, tuple_, update
from sqlalchemy.orm import Session, defer

from jobsearch.attributes import RULE_VERSION
from jobsearch.db import session
from jobsearch.db.attributes import JobAttribute
from jobsearch.db.models import Company, Job, JobLocation, JobSource
from jobsearch.ingestion.geocode import DACH, EUROPE, job_locations
from jobsearch.ingestion.normalize import (
    UTILITY_PAGE,
    digest,
    exact_hash,
    remote_type,
    snippet,
    unwanted,
)
from jobsearch.ingestion.opportunities import derive_opportunity
from jobsearch.ingestion.privacy import strip_shortcodes
from jobsearch.ingestion.store import expire_stored_sources, refresh_canonical
from jobsearch.sources.base import Location
from jobsearch.sources.schemaorg import PLACEHOLDER_EMPLOYERS

logger = logging.getLogger(__name__)


def locations(db: Session) -> set:
    """Workplaces without a country, geocoded again from the office text the source gave
    (location_text). A source whose workplaces now all lie outside Europe closes, as in
    persist()."""
    sources = db.scalars(
        select(JobSource).where(
            JobSource.closed_at.is_(None),
            select(JobLocation.id)
            .where(
                JobLocation.job_id == JobSource.job_id,
                (JobLocation.country == "")
                # A DACH workplace without a point: radius searches never find it.
                | (JobLocation.lat.is_(None) & JobLocation.country.in_(DACH)),
            )
            .exists(),
        )
    ).all()
    places: dict[str, list[Location]] = {}  # 60k jobs share ~9k office strings.
    touched, closed, now = set(), 0, datetime.now(UTC)
    for source in sources:
        snapshot = source.snapshot
        unplaced = [
            loc
            for loc in snapshot["locations"]
            if loc.get("country") in DACH and loc.get("lat") is None
        ]
        kept = [loc for loc in snapshot["locations"] if loc.get("country") and loc not in unplaced]
        names = {loc["city"] for loc in kept}
        found = [Location(**loc) for loc in kept]
        for loc in unplaced:  # again from the source's own fields (city, postcode, country)
            key = repr(sorted(loc.items()))
            if key not in places:
                places[key] = job_locations(db, [Location(**loc)])
            found.extend(places[key])
            names.add(loc["city"])
        for office in snapshot["fields"]["location_text"].split("; "):
            if not office or office.split(",")[0].strip() in names:
                continue
            if office not in places:
                places[office] = job_locations(db, [Location(city=office)])
            found.extend(places[office])
        new = [asdict(loc) for loc in found]
        if new == snapshot["locations"]:
            continue
        if found and all(loc.country and loc.country not in EUROPE for loc in found):
            source.closed_at = now
            closed += 1
        else:
            source.snapshot = {**snapshot, "locations": new}  # A new dict: JSON change tracking.
        touched.add(source.job_id)
    logger.info("Locations: %d sources checked, %d closed outside Europe", len(sources), closed)
    return touched


def texts(db: Session) -> set:
    """Page builder markup and placeholder employers in stored ads. A crawl reads a page again
    only when it changed, so most would keep them. The new hash also renews the embedding."""
    fields = JobSource.snapshot["fields"]
    description = fields["description_text"].astext
    touched = set()
    for source, board in db.execute(
        select(JobSource, Company.name)
        .join(Company)
        .where(
            JobSource.closed_at.is_(None),
            description.contains("[/")
            | description.like('%[%="%')
            | func.lower(fields["company_name"].astext).in_(PLACEHOLDER_EMPLOYERS),
        )
    ):
        old = source.snapshot["fields"]
        new = dict(old)
        text_ = strip_shortcodes(old["description_text"])
        if text_ != old["description_text"]:
            lines = [" ".join(line.split()) for line in text_.splitlines()]
            new["description_text"] = "\n".join(line for line in lines if line)
            new["snippet"] = snippet(new["description_text"])
        if old["company_name"].casefold() in PLACEHOLDER_EMPLOYERS:
            new["company_name"] = board
        if new == old:
            continue
        new["exact_hash"] = exact_hash(new["title"], new["company_name"], new["location_text"])
        new["content_hash"] = digest(json.dumps(new, sort_keys=True))
        source.snapshot = {**source.snapshot, "fields": new}
        touched.add(source.job_id)
    return touched


def dropped(db: Session) -> set:
    """Closes stored ads the crawl no longer accepts, also on boards it doesn't reach."""
    fields = JobSource.snapshot["fields"]
    places = func.jsonb_array_length(JobSource.snapshot["locations"])
    description = fields["description_text"].astext
    rows = db.execute(
        select(
            JobSource.company_id,
            JobSource.source_job_id,
            JobSource.job_id,
            fields["title"].astext,
            func.left(description, 5000),  # The language shows in the first 600 words.
            places,
        )
        .where(
            JobSource.closed_at.is_(None),
            (places == 0)
            | (func.length(description) < 200)
            | description.ilike("%lorem ipsum%")
            | fields["title"].astext.regexp_match(UTILITY_PAGE, flags="i"),
        )
        .execution_options(yield_per=2000)
    )
    found = [
        (company_id, source_id, job_id)
        for company_id, source_id, job_id, title, text_, count in rows
        if unwanted(title, text_, placed=count > 0)
    ]
    for batch in batched(found, 1000):
        db.execute(
            update(JobSource)
            .where(
                tuple_(JobSource.company_id, JobSource.source_job_id).in_(
                    [(company_id, source_id) for company_id, source_id, _ in batch]
                )
            )
            .values(closed_at=datetime.now(UTC))
        )
    return {job_id for *_, job_id in found}


def remote(db: Session) -> set:
    """Work model from title and office text for sources still classified unknown."""
    touched = set()
    sources = db.scalars(
        select(JobSource).where(
            JobSource.closed_at.is_(None),
            JobSource.snapshot["fields"]["remote_type"].astext == "unknown",
        )
    )
    for source in sources:
        fields = source.snapshot["fields"]
        value = remote_type(fields["title"] + " " + fields["location_text"])
        if value != "unknown":
            source.snapshot = {**source.snapshot, "fields": {**fields, "remote_type": value}}
            touched.add(source.job_id)
    return touched


def rules(db: Session) -> set:
    """Open jobs whose rule attributes predate RULE_VERSION, also on boards not crawled."""
    return set(
        db.scalars(
            select(Job.id).where(
                Job.closed_at.is_(None),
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


def countries(db: Session) -> int:
    """jobs.countries again from job_locations where they differ: a crawl started before the
    column existed wrote jobs without it, and those showed up everywhere as "no workplace"."""
    return db.execute(
        text(
            "UPDATE jobs SET countries = located.countries FROM ("
            " SELECT jobs.id, coalesce((SELECT array_agg(DISTINCT coalesce(country, '')"
            "  ORDER BY coalesce(country, '')) FROM job_locations WHERE job_id = jobs.id),"
            "  '{}') AS countries FROM jobs WHERE closed_at IS NULL) located"
            " WHERE jobs.id = located.id AND jobs.countries IS DISTINCT FROM located.countries"
        )
    ).rowcount


STEPS = {
    "expired": None,
    "locations": locations,
    "texts": texts,  # before "dropped", which judges the cleaned text
    "dropped": dropped,
    "remote": remote,
    "rules": rules,
    "countries": countries,
}


def prepare_opportunities() -> int:
    """Commit bounded batches so an interrupted backfill resumes at the next job."""
    total = 0
    after = None
    while True:
        with session() as db:
            query = select(Job).where(Job.closed_at.is_(None), Job.normalized_title.is_(None))
            if after is not None:
                query = query.where(Job.id > after)
            jobs = list(
                db.scalars(query.options(defer(Job.search_vector)).order_by(Job.id).limit(500))
            )
            if not jobs:
                return total
            for job in jobs:
                derive_opportunity(job)
            total += len(jobs)
            after = jobs[-1].id


def prepare() -> dict:
    """Each step commits on its own (with its refreshed jobs), so an aborted run over a
    remote connection keeps the steps already done; rerunning skips what is already prepared."""
    report = {}
    for name, step in STEPS.items():
        with session() as db:
            if step is None:
                report[name] = expire_stored_sources(db)  # Refreshes its own jobs.
            else:
                changed = step(db)
                if isinstance(changed, int):  # updated in place, nothing to refresh
                    report[name] = changed
                else:
                    db.flush()
                    refresh_canonical(db, changed)
                    report[name] = len(changed)
        logger.info("Prepare %s: %d committed", name, report[name])
    report["opportunities"] = prepare_opportunities()
    return report
