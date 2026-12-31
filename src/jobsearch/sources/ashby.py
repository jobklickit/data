"""Ashby (jobs.ashbyhq.com) job boards.

`https://jobs.ashbyhq.com/{slug}` embeds its job list in `window.__appData`; each job page
`/{slug}/{id}` carries JSON-LD JobPosting. robots.txt disallows `/api/` (and the API host
answers 401), so only these two public pages are read. All tenants share one host.
"""

import json
import logging
import re

import httpx

from jobsearch.ingestion.geocode import country_code, country_in_text
from jobsearch.sources.base import CrawlResult, FeedError, Fetcher, Location, SourceJob
from jobsearch.sources.parsing import parse_html
from jobsearch.sources.schemaorg import parse_job_postings

logger = logging.getLogger(__name__)
APP_DATA = re.compile(rb"window\.__appData = (\{.*?\});\s*\n", re.S)
MAX_JOBS = 200


def listing(content: bytes) -> tuple[str, list[dict]]:
    match = APP_DATA.search(content)
    if not match:
        raise FeedError("Ashby page without __appData")
    data = json.loads(match[1])
    posts = (data.get("jobBoard") or {}).get("jobPostings")
    if not isinstance(posts, list):
        raise FeedError("Ashby page without a job list")
    return (data.get("organization") or {}).get("name") or "", posts


def _places(post: dict) -> list[str]:
    return [
        place["locationName"]
        for place in [post, *(post.get("secondaryLocations") or [])]
        if place.get("locationName")
    ]


def abroad(post: dict) -> bool:
    """Leave broad regions to the search filter after checking the detail's remote status."""
    codes = [country_in_text(name) for name in _places(post)]
    return bool(codes) and all(
        code and code != "EU" and country_code(code) is None for code in codes
    )


class Ashby:
    async def crawl(self, fetcher: Fetcher, url: str, company: str) -> CrawlResult:
        base = url.split("?")[0].rstrip("/")
        name, posts = listing((await fetcher.get(base)).content)
        company = name or company
        # ponytail: one shared host at one request per interval; jobs the listing places
        # abroad are not fetched. Raise MAX_JOBS if large DACH boards get cut off.
        wanted = [post for post in posts if not abroad(post)]
        complete = len(wanted) <= MAX_JOBS
        jobs: list[SourceJob] = []
        for post in wanted[:MAX_JOBS]:
            try:
                page = await fetcher.get(f"{base}/{post['id']}")
                postings = await parse_html(
                    parse_job_postings, page.content, f"{base}/{post['id']}", company
                )
                posting = postings[0]
            except (httpx.HTTPError, ValueError, IndexError, KeyError):
                logger.info("%s: no usable posting for Ashby job %s", company, post.get("id"))
                complete = False
                continue
            if not posting.locations:
                posting.locations = [Location(city=name) for name in _places(post)]
            posting.source_job_id = post["id"]
            posting.canonical_url = f"{base}/{post['id']}"
            posting.remote_hint = posting.remote_hint or (
                "remote" if post.get("workplaceType") == "Remote" else ""
            )
            jobs.append(posting)
        return CrawlResult(jobs, complete=complete, warnings=[] if complete else ["ashby_partial"])
