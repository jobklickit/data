"""Employer logos: only what a posting states as its employer's logo (hiringOrganization.logo),
or a JOIN company page as its own, so name and picture come from the same record. Never a
favicon or a guess: on hosted boards those are the platform's, on group sites the parent
company's (sampled Dec 2026)."""

import hashlib
import logging
import re
from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta

import httpx
from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from jobsearch.db.models import EmployerLogo
from jobsearch.ingestion.privacy import clean_text
from jobsearch.sources.base import SourceJob
from jobsearch.sources.http import CrawlDenied, describe

logger = logging.getLogger(__name__)
RECHECK = timedelta(days=30)
# No image library here to shrink a picture, so a larger one is not shown.
MAX_BYTES = 150_000
# ponytail: a shared hosting board (BITE) names hundreds of employers; the rest follow in the
# next crawls.
PER_CRAWL = 20
# The same picture for this many employers on as many boards is a platform's placeholder. One
# board's subsidiaries, or one employer's boards, may share theirs. Also hides the common logo
# of associations whose members each state it; no logo beats a wrong one.
SHARED_BY = 4
REMOVED = datetime(9999, 1, 1, tzinfo=UTC)  # Taken down on request: never due again.


# Possessive and atomic throughout: with backtracking, a file of comments takes twice as long
# per comment and would hang the crawl.
SVG = re.compile(
    rb"(?:\xef\xbb\xbf)?\s*+(?:<\?xml[^>]*+>\s*+)?+"
    rb"(?>(?><!--.*?-->|<!DOCTYPE svg[^>\[]*+>)\s*+)*+<svg[\s>]",
    re.S | re.I,
)


def image_type(data: bytes) -> str | None:
    """The type by content, never by header: these bytes are served from our own origin."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if SVG.match(data):  # Can carry scripts: api/app.py serves logos with LOGO_CSP.
        return "image/svg+xml"
    return None


def due(
    db: Session, company_id: int, jobs: list[SourceJob], board: dict[str, str] | None = None
) -> list[tuple[str, str]]:
    """(employer, logo URL) pairs of this crawl that are new, changed or not checked lately.
    `board` holds those the board states itself (CrawlResult.logos)."""
    stated: dict[str, Counter[str]] = defaultdict(Counter)
    for name, url in [*((job.company_name, job.logo_url) for job in jobs), *(board or {}).items()]:
        if url:
            # The name the job is stored and shown with.
            stated[clean_text(name, remove_contact_sections=False)][url] += 1
    if not stated:
        return []
    known = {
        row.employer: row
        for row in db.scalars(select(EmployerLogo).where(EmployerLogo.company_id == company_id))
    }
    wanted = []
    cutoff = datetime.now(UTC) - RECHECK
    for employer, urls in stated.items():
        row = known.get(employer)
        # Postings of one employer may state several; keep the stored one while it is stated.
        url = row.url if row is not None and row.url in urls else urls.most_common(1)[0][0]
        if row is None or row.checked_at < cutoff or (row.url != url and row.checked_at < REMOVED):
            wanted.append((employer, url))
    return wanted[:PER_CRAWL]


async def fetch(fetcher, url: str) -> bytes | None:
    """None for whatever goes wrong; robots.txt and refusals hold as for any other request."""
    try:
        response = await fetcher.get_unconditional(url, max_bytes=MAX_BYTES, shared_platforms=False)
        response.raise_for_status()
    except (httpx.HTTPError, CrawlDenied, ValueError, OSError) as exc:
        logger.debug("No logo: %s", describe(exc))
        return None
    return response.content


def save(db: Session, company_id: int, employer: str, url: str, content: bytes | None) -> None:
    """Failures are stored too, so that they are not asked for again on every crawl; a picture
    we already have survives them."""
    media_type = image_type(content) if content else None
    digest = hashlib.sha256(content).hexdigest() if content and media_type else None
    row = {
        "url": url,
        "checked_at": datetime.now(UTC),
        "digest": digest,
        "media_type": media_type,
        "data": content if digest else None,
    }
    db.execute(
        insert(EmployerLogo)
        .values(company_id=company_id, employer=employer, **row)
        .on_conflict_do_update(
            index_elements=["company_id", "employer"],
            set_=row if digest else {key: row[key] for key in ("url", "checked_at")},
        )
    )
    if digest is None:
        return
    same = EmployerLogo.digest == digest
    names, boards, last = db.execute(
        select(
            func.count(func.distinct(func.lower(EmployerLogo.employer))),
            func.count(func.distinct(EmployerLogo.company_id)),
            func.max(EmployerLogo.checked_at),
        ).where(same)
    ).one()
    if min(names, boards) >= SHARED_BY or last >= REMOVED:
        db.execute(
            update(EmployerLogo)
            .where(same, EmployerLogo.data.is_not(None))
            .values(data=None)
            .execution_options(synchronize_session=False)
        )


def remove(db: Session, digest: str) -> list[str]:
    """Take a picture down everywhere it is shown, and keep it down."""
    return sorted(
        set(
            db.scalars(
                update(EmployerLogo)
                .where(EmployerLogo.digest == digest)
                .values(data=None, checked_at=REMOVED)
                .returning(EmployerLogo.employer)
                .execution_options(synchronize_session=False)
            )
        )
    )
