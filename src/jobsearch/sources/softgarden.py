import logging
import re
from urllib.parse import urlsplit

import httpx

from jobsearch.sources.base import CrawlResult, FeedError, Fetcher, SourceJob
from jobsearch.sources.http import bare_url
from jobsearch.sources.parsing import parse_html
from jobsearch.sources.schemaorg import _posting, parse_job_postings

logger = logging.getLogger(__name__)
# Feed items without a description are read from their own page; bounded per crawl.
MAX_DETAIL_PAGES = 25
# Words too common in employer names to tie a feed to a board.
GENERIC_WORDS = {
    "gmbh", "mbh", "gag", "ggmbh", "und", "the", "group", "gruppe", "holding", "karriere",
    "career", "careers", "jobs", "deutschland", "germany", "service", "services", "verwaltung",
}  # fmt: skip


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-zäöüß0-9]{3,}", text.casefold()) if w not in GENERIC_WORDS}


def _nodes(data: dict) -> list[dict]:
    items = data.get("dataFeedElement")
    if data.get("@type") != "DataFeed" or not isinstance(items, list):
        raise FeedError("Unexpected softgarden feed")
    if data.get("numberOfItems", len(items)) != len(items):
        raise FeedError("Incomplete softgarden feed")
    nodes = []
    for item in items:
        node = item.get("item") if isinstance(item, dict) else None
        if not isinstance(node, dict) or node.get("@type") != "JobPosting":
            raise FeedError("Unexpected softgarden feed item")
        nodes.append(node)
    return nodes


def _employers(nodes: list[dict]) -> set[str]:
    names = set()
    for node in nodes:
        for field in ("hiringOrganization", "identifier"):
            value = node.get(field)
            if isinstance(value, dict) and isinstance(value.get("name"), str):
                names.add(value["name"])
    return names


class Softgarden:
    """`https://{tenant}.career.softgarden.de/jobs.feed.json`: a schema.org DataFeed
    listing every published JobPosting of the board."""

    async def crawl(self, fetcher: Fetcher, url: str, company: str) -> CrawlResult:
        host = urlsplit(url).hostname or ""
        if host.endswith(".softgarden.io"):
            return await self._legacy(fetcher, url, company, host.split(".")[0])
        response = await fetcher.get(url)
        if response.status_code == 304:
            return CrawlResult([], complete=True, unchanged=True)
        return await self._result(fetcher, _nodes(response.json()), str(response.url), company)

    async def _legacy(self, fetcher: Fetcher, url: str, company: str, tenant: str):
        """Older softgarden.io tenants: many also publish the feed on career.softgarden.de
        (often redirected to their own domain), which replaces up to 50 page requests.
        The same tenant name there can belong to another company, so the feed is used only
        when its employer names share a distinctive word with this board's name or slug."""
        from jobsearch.sources.generic import Generic

        feed = f"https://{tenant}.career.softgarden.de/jobs.feed.json"
        try:
            response = await fetcher.get(feed)
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code not in (400, 404):
                raise
            return await Generic().crawl(fetcher, url, company)
        if response.status_code == 304:
            # Validators are stored only after a feed was accepted for this board.
            return CrawlResult([], complete=True, unchanged=True)
        nodes = _nodes(response.json())
        employers = _employers(nodes)
        if employers and not (_words(company) | _words(tenant)) & _words(" ".join(employers)):
            logger.info(
                "%s: %s belongs to %s; using the vacancy list",
                company,
                bare_url(response.url),
                ", ".join(sorted(employers))[:200],
            )
            return await Generic().crawl(fetcher, url, company)
        return await self._result(fetcher, nodes, str(response.url), company)

    async def _result(self, fetcher: Fetcher, nodes: list[dict], url: str, company: str):
        jobs, incomplete = [], []
        for node in nodes:
            try:
                jobs.append(_posting(node, url, company, {}, url))
            except ValueError:
                incomplete.append(node.get("url"))
        warnings = []
        for page in incomplete[:MAX_DETAIL_PAGES]:
            # The feed omits some descriptions that the posting's own page still carries.
            try:
                response = await fetcher.get(page)
                postings = await parse_html(
                    parse_job_postings, response.content, str(response.url), company
                )
                jobs.extend(postings[:1])
            except (httpx.HTTPError, ValueError, IndexError, TypeError):
                logger.info("%s: no usable posting at %s", company, bare_url(page))
                warnings.append("posting_incomplete")
        if len(incomplete) > MAX_DETAIL_PAGES:
            warnings.append("detail_page_budget")
        # An unread posting is not a vanished one: don't close jobs while gaps remain.
        return CrawlResult(jobs, complete=not warnings, warnings=sorted(set(warnings)))

    @staticmethod
    def parse(data: dict, url: str, company: str) -> list[SourceJob]:
        """Feed items that are complete in the feed itself (used by tests and tooling)."""
        jobs = []
        for node in _nodes(data):
            try:
                jobs.append(_posting(node, url, company, {}, url))
            except ValueError:
                continue
        return jobs
