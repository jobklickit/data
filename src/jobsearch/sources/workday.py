"""Workday career sites with a filter (`{tenant}.wd{n}.myworkdayjobs.com/{site}?{filter}`).

The career page holds no jobs: it asks `POST /wday/cxs/{tenant}/{site}/jobs` for its list, 20
at a time, and the query of its own link is the filter (`hiringCompany=<id>`, `q=<text>`). Each
job page carries JSON-LD JobPosting. A bare tenant host is read from its sitemaps instead
(generic.py), which cannot filter.
"""

import hashlib
import json
import logging
from urllib.parse import parse_qs, urlsplit

import httpx

from jobsearch.ingestion.geocode import country_code
from jobsearch.sources.ashby import abroad
from jobsearch.sources.base import CrawlResult, FeedError, Fetcher, Location, SourceJob
from jobsearch.sources.http import Throttled
from jobsearch.sources.parsing import parse_html
from jobsearch.sources.schemaorg import parse_job_postings

logger = logging.getLogger(__name__)
PAGE = 20  # Workday refuses more.
# ponytail: Workday answers 429 after about 100 requests, so a longer list needs a filter
# by country in its link.
MAX_JOBS = 200


class Workday:
    def __init__(self, known: dict[str, str] | None = None):
        self.known = known or {}

    async def crawl(self, fetcher: Fetcher, url: str, company: str) -> CrawlResult:
        parts = urlsplit(url)
        host, site = parts.netloc, parts.path.strip("/")
        filters = parse_qs(parts.query)
        search = filters.pop("q", [""])[0]
        items: list[dict] = []
        total = None
        while total is None or len(items) < min(total, MAX_JOBS):
            response = await fetcher.post_json(
                f"https://{host}/wday/cxs/{host.split('.')[0]}/{site}/jobs",
                {
                    "appliedFacets": filters,
                    "limit": PAGE,
                    "offset": len(items),
                    "searchText": search,
                },
            )
            answer = response.json()
            if not isinstance(page := answer.get("jobPostings"), list):
                raise FeedError("Workday answer without a job list")
            if total is None:  # Later pages may say 0.
                total = int(answer.get("total") or 0)
            if not page:
                break
            items += page
        complete = len(items) == total
        jobs: list[SourceJob] = []
        hashes: dict[str, str] = {}
        reused: set[str] = set()
        warnings: set[str] = set()
        for item in items:
            path = item.get("externalPath") or ""
            source_id = path.rpartition("_")[2]
            if not source_id or source_id in hashes or source_id in reused:
                complete = False  # A shifting page boundary could also have skipped a job.
                continue
            if abroad({"locationName": item.get("locationsText")}):
                continue
            # "Posted 2 Days Ago" changes daily, the job does not.
            stated = {key: value for key, value in item.items() if key != "postedOn"}
            digest = hashlib.sha256(json.dumps([url, stated], sort_keys=True).encode()).hexdigest()
            if self.known.get(source_id) == digest:
                reused.add(source_id)
                continue
            try:
                page = await fetcher.get_unconditional(f"https://{host}/{site}{path}")
                [posting, *_] = await parse_html(
                    parse_job_postings, page.content, str(page.url), company
                )
            except (Throttled, httpx.HTTPError, ValueError) as exc:
                complete = False
                refused = isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code
                if isinstance(exc, Throttled) or refused in (403, 429):
                    warnings.add("throttled")
                    break  # Keep what was read; the next crawl reads the rest.
                logger.info("%s: no usable posting for Workday job %s", company, source_id)
                continue
            # The list says "Altendorf, Switzerland", the page often an internal name:
            # "LCH - CHE - Plant - Altendorf - Plant" (Lindt, Dec 2026).
            city, _, country = (item.get("locationsText") or "").rpartition(", ")
            if city and country_code(country) and not any(p.postal_code for p in posting.locations):
                posting.locations = [Location(city=city, country=country)]
            posting.source_job_id = source_id
            posting.canonical_url = f"https://{host}/{site}{path}"
            hashes[source_id] = digest
            jobs.append(posting)
        if not complete:
            warnings.add("workday_partial")
        return CrawlResult(
            jobs,
            complete=complete,
            warnings=sorted(warnings),
            listing_hashes=hashes,
            reused_source_ids=reused,
        )
