"""JOIN (join.com) company pages.

`https://join.com/companies/{slug}` embeds its job list in Next.js `__NEXT_DATA__`, or in
`island-page-data` on the pages JOIN renders the newer way (5 per page, `?page=N`); each
job page carries JSON-LD JobPosting. robots.txt only disallows `/*/lp/`. The job sitemaps
answered 403 (Cloudflare) and are not used.
"""

import hashlib
import json
import logging
import re

import httpx

from jobsearch.sources.base import CrawlResult, FeedError, Fetcher, SourceJob
from jobsearch.sources.http import bare_url
from jobsearch.sources.parsing import parse_html
from jobsearch.sources.schemaorg import parse_job_postings, stated_logo

logger = logging.getLogger(__name__)
PAGE_DATA = re.compile(
    rb'<script[^>]*\bid="(?:__NEXT_DATA__|island-page-data)"[^>]*>(.*?)</script>', re.S
)
ORGANIZATION = re.compile(
    rb'<script[^>]*\btype="application/ld\+json"[^>]*\bid="organization"[^>]*>(.*?)</script>', re.S
)
MAX_PAGES = 20
MAX_JOBS = 100


def listing(content: bytes) -> tuple[list[dict], int]:
    """Jobs of one company page and the page count; the state sits under `initialState`
    or `pageData` depending on how the page was rendered. `island-page-data` holds
    `pageData` at its top (about one company page in four, 30 Nov 2026: DaVita's 55 jobs)."""
    match = PAGE_DATA.search(content)
    if not match:
        raise FeedError("JOIN page without __NEXT_DATA__")
    data = json.loads(match[1])
    props = data.get("props", {}).get("pageProps") or data
    state = props.get("initialState") or props.get("pageData") or {}
    jobs = state.get("jobs")
    if not isinstance(jobs, dict) or not isinstance(jobs.get("items"), list):
        raise FeedError("JOIN page without a job list")
    return jobs["items"], int((jobs.get("pagination") or {}).get("pageCount") or 1)


def employer_logo(content: bytes, url: str) -> dict[str, str]:
    """The name and logo of the company page's own Organization record; every ad repeats them."""
    match = ORGANIZATION.search(content)
    try:
        employer = json.loads(match[1]) if match else None
    except ValueError:
        return {}
    if not isinstance(employer, dict) or not isinstance(name := employer.get("name"), str):
        return {}
    logo = stated_logo(employer, url, {})
    return {name: logo} if name.strip() and logo else {}


class Join:
    def __init__(self, known: dict[str, str] | None = None):
        self.known = known or {}

    async def crawl(self, fetcher: Fetcher, url: str, company: str) -> CrawlResult:
        base = url.split("?")[0].rstrip("/")
        # A validator for one page cannot establish membership for the whole board.
        get = getattr(fetcher, "get_unconditional", fetcher.get)
        response = await get(base)
        items, pages = listing(response.content)
        complete = pages <= MAX_PAGES
        for page in range(2, min(pages, MAX_PAGES) + 1):
            more, count = listing((await get(f"{base}?page={page}")).content)
            complete = complete and count == pages
            items += more
        jobs: list[SourceJob] = []
        hashes: dict[str, str] = {}
        reused: set[str] = set()
        seen: set[str] = set()
        for item in items[:MAX_JOBS]:
            if not isinstance(item, dict) or not item.get("id") or not item.get("idParam"):
                complete = False
                continue
            source_id = str(item["id"])
            if source_id in seen:
                # A shifting page boundary could also have skipped another job.
                complete = False
                continue
            seen.add(source_id)
            digest = hashlib.sha256(json.dumps([base, item], sort_keys=True).encode()).hexdigest()
            if self.known.get(source_id) == digest:
                reused.add(source_id)
                continue
            try:
                page = await get(f"{base}/{item['idParam']}")
                postings = await parse_html(
                    parse_job_postings, page.content, str(page.url), company
                )
                posting = postings[0]
            except (httpx.HTTPError, ValueError, IndexError, KeyError):
                logger.info("%s: no usable posting for JOIN job %s", company, item.get("id"))
                complete = False
                continue
            # JOIN re-posts jobs under new ids and redirects; keep the listing id stable.
            posting.source_job_id = source_id
            hashes[source_id] = digest
            posting.canonical_url = bare_url(page.url)
            jobs.append(posting)
        complete = complete and len(items) <= MAX_JOBS
        return CrawlResult(
            jobs,
            complete=complete,
            warnings=[] if complete else ["join_partial"],
            listing_hashes=hashes,
            reused_source_ids=reused,
            logos=employer_logo(response.content, base),
        )
