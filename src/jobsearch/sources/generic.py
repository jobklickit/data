"""Bounded, same-origin discovery from an explicitly registered career page/sitemap.

HTML discovery cannot certify a complete employer inventory. These crawls always
remain partial so redesigns, JavaScript shells and missing links never close jobs.
"""

import json
import logging
import re
from collections import deque
from urllib.parse import urljoin, urlsplit
from xml.etree.ElementTree import ParseError

import httpx
from bs4 import BeautifulSoup
from defusedxml.common import DefusedXmlException
from defusedxml.ElementTree import fromstring

from jobsearch.config import settings
from jobsearch.sources.base import CrawlResult, FeedError, Fetcher
from jobsearch.sources.http import CrawlDenied, describe
from jobsearch.sources.identity import PostingIdentities
from jobsearch.sources.schemaorg import parse_document
from jobsearch.sources.sitemaps import decode_sitemap_content
from jobsearch.sources.urls import safe_url

logger = logging.getLogger(__name__)
# Job-ish path words, plus rexx detail pages ("/Teamleiterin-Ausbildungsberatung-mwd-de-j76.html").
JOB_PATH = re.compile(
    r"(?:job|career|karriere|stellen|vacanc|position|recruit|ausbildung)|-j\d+\.html$", re.I
)
ASSET = re.compile(r"\.(?:png|jpe?g|gif|svg|webp|pdf|zip|css|js|woff2?)(?:$|\?)", re.I)


def _origin(url: str) -> tuple:
    parts = urlsplit(url)
    return parts.scheme, parts.hostname, parts.port or 443


def _candidate(href: str, current: str, seed: str, *, sitemap: bool = False) -> str | None:
    if not href.strip() or href.startswith("#"):
        return None
    try:
        url = safe_url(urljoin(current, href))
    except ValueError:
        return None
    if _origin(url) != _origin(seed) or ASSET.search(url):
        return None
    path = urlsplit(url).path
    if sitemap:
        # An explicitly listed same-origin child sitemap may have an opaque name.
        # Its eventual page URLs still pass the career/job-path restrictions below.
        return url if path.lower().endswith((".xml", ".xml.gz")) else None
    seed_path = urlsplit(seed).path.rstrip("/")
    # A configured career subtree is bounded; a root/company sitemap is not a
    # license to spider arbitrary products, people, news or legal pages.
    inside_scope = bool(
        seed_path
        and not seed_path.lower().endswith((".xml", ".xml.gz"))
        and (path == seed_path or path.startswith(seed_path + "/"))
    )
    if not inside_scope and not JOB_PATH.search(path):
        return None
    return url


def _is_sitemap(content: bytes) -> bool:
    stripped = content.lstrip()
    return bool(re.search(rb"<(?:[\w.-]+:)?(?:urlset|sitemapindex)(?:\s|>)", stripped[:2048]))


def _json(content: bytes):
    """A JSON job index such as Breuninger's /de/joboffers.json, or None."""
    if content.lstrip()[:1] not in (b"{", b"["):
        return None
    try:
        return json.loads(content)
    except ValueError:
        return None


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _strings(item)


def _links(content: bytes, current: str, seed: str, data=...) -> tuple[list[str], bool]:
    if data is ...:  # Callers that already parsed pass the result; large indexes parse once.
        data = _json(content)
    if data is not None:
        # Any same-origin job-path URL in the index is a candidate detail page.
        # Only URL-shaped strings: filter labels such as "Ausbildung / Studium" also
        # contain slashes but are not links.
        candidates = [
            value
            for value in _strings(data)
            if value.startswith(("https://", "http://", "/")) and not re.search(r"\s", value)
        ][:5001]
        return [url for href in candidates[:5000] if (url := _candidate(href, current, seed))], len(
            candidates
        ) > 5000
    if _is_sitemap(content):
        root = fromstring(content)
        kind = root.tag.rsplit("}", 1)[-1]
        if kind not in {"urlset", "sitemapindex"}:
            raise FeedError("Unexpected sitemap root")
        candidates = []
        for element in root.iter():
            if element.tag.rsplit("}", 1)[-1] == "loc":
                candidates.append(element.text or "")
                if len(candidates) > 5000:
                    break
        return [
            url
            for href in candidates[:5000]
            if (url := _candidate(href, current, seed, sitemap=kind == "sitemapindex"))
        ], len(candidates) > 5000
    soup = BeautifulSoup(content, "html.parser")
    candidates = soup.find_all("a", href=True, limit=5001)
    return [
        url
        for anchor in candidates[:5000]
        if (url := _candidate(str(anchor.get("href", "")), current, seed))
    ], len(candidates) > 5000


class Generic:
    async def crawl(self, fetcher: Fetcher, url: str, company: str) -> CrawlResult:
        seed = safe_url(url)
        config = settings()
        max_pages = getattr(config, "generic_max_pages", 50)
        max_depth = getattr(config, "generic_max_depth", 2)
        queue = deque([(seed, 0)])
        guessed_sitemap = None
        if urlsplit(seed).path in {"", "/"} and hasattr(fetcher, "sitemaps"):
            # A bare origin (WDC discovery) starts from its advertised sitemaps, else the
            # conventional one; the home page itself stays the last fallback.
            advertised = [u for u in await fetcher.sitemaps(seed) if _origin(u) == _origin(seed)]
            if not advertised:
                guessed_sitemap = urljoin(seed, "/sitemap.xml")
                advertised = [guessed_sitemap]
            queue.extendleft((u, 0) for u in reversed(advertised[:5]))
        scheduled = {url for url, _ in queue}
        jobs = {}
        closed = set()
        closed_urls = set()
        warnings = {"generic_partial_discovery"}
        known_sources = getattr(fetcher, "known_sources", {})
        identities = PostingIdentities(known_sources)
        known_queue = deque()
        for known_url in known_sources:
            try:
                target = safe_url(known_url)
            except ValueError:
                continue
            if _origin(target) == _origin(seed) and target != seed:
                known_queue.append((target, 0))
                if len(known_queue) >= max_pages + 1:
                    break
        fetched = 0
        visited = set()
        while (queue or known_queue) and fetched < max_pages:
            # Alternate discovery and membership refresh so existing entries cannot
            # consume the entire budget before newly advertised jobs are visited.
            if queue and (not known_queue or fetched == 0 or fetched % 2 == 1):
                current, depth = queue.popleft()
            else:
                current, depth = known_queue.popleft()
            if current in visited:
                continue
            visited.add(current)
            fetched += 1
            try:
                unconditional = getattr(fetcher, "get_unconditional", None)
                response = (
                    await unconditional(current, same_origin=True)
                    if unconditional
                    else await fetcher.get(current)
                )
                if response.status_code == 304:
                    warnings.add("resource_304_without_body")
                    continue  # No complete board can be reconstructed from per-resource validators.
                response.raise_for_status()
                content = decode_sitemap_content(
                    response.content, getattr(config, "crawl_max_bytes", 8_388_608)
                )
                final_url = str(response.url)
                if _origin(final_url) != _origin(seed):
                    raise CrawlDenied("Generic source redirected outside its registered origin")
                recognized = False
                data = _json(content)
                if not _is_sitemap(content) and data is None:
                    document = parse_document(content, final_url, company)
                    recognized = document.recognized
                    warnings.update(document.warnings)
                    closed.update(document.expired_source_ids)
                    if (
                        document.expired_count
                        and document.complete
                        and not document.jobs
                        and current in known_sources
                    ):
                        closed.add(known_sources[current])
                        closed_urls.add(current)
                    identities.merge(
                        jobs,
                        document.jobs,
                        current,
                        final_url,
                        allow_rebind=document.complete,
                    )
                if depth >= max_depth or recognized:
                    if depth >= max_depth and not recognized:
                        warnings.add("discovery_depth_budget")
                    continue  # Detail pages are leaves, never a springboard into other site areas.
                links, truncated = _links(content, final_url, seed, data)
                if truncated:
                    warnings.add("discovery_link_budget")
                for target in links:
                    if target in known_sources:
                        continue  # Refresh existing postings in oldest-observation order instead.
                    if target not in scheduled:
                        scheduled.add(target)
                        queue.append((target, depth + 1))
                        if len(scheduled) >= max_pages + 1:
                            break
            except (
                httpx.HTTPError,
                CrawlDenied,
                ValueError,
                ParseError,
                DefusedXmlException,
            ) as exc:
                if (
                    isinstance(exc, httpx.HTTPStatusError)
                    and exc.response.status_code in (404, 410)
                    and current in known_sources
                ):
                    closed.add(known_sources[current])
                    closed_urls.add(current)
                    continue
                if (
                    current == guessed_sitemap
                    and isinstance(exc, httpx.HTTPStatusError)
                    and exc.response.status_code in (404, 410)
                ):
                    continue  # Only a conventional guess; many portals simply have none.
                if current == seed and not jobs and not queue:
                    raise
                if isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code == 403:
                    raise  # The site refused us; don't keep asking for its other pages.
                logger.info("%s: skipped %s", company, describe(exc))
                warnings.add("resource_unavailable")
        if queue or known_queue:
            warnings.add("discovery_page_budget")
        return CrawlResult(
            list(jobs.values()),
            complete=False,
            closed_source_ids=sorted(closed - jobs.keys()),
            closed_urls=sorted(closed_urls),
            warnings=sorted(warnings),
        )
