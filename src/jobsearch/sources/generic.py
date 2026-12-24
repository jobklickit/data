"""Bounded, same-origin discovery from an explicitly registered career page/sitemap.

HTML discovery cannot certify a complete employer inventory. These crawls always
remain partial so redesigns, JavaScript shells and missing links never close jobs.
The one exception is a job sitemap read in full (a job post-type sitemap, or a job host's
plain sitemap of job pages): a known posting under its path that it no longer lists is
closed by URL.
"""

import asyncio
import json
import logging
import random
import re
import time
from collections import Counter, deque
from urllib.parse import urljoin, urlsplit
from xml.etree.ElementTree import ParseError

import httpx
from defusedxml.common import DefusedXmlException
from defusedxml.ElementTree import fromstring

from jobsearch.config import settings
from jobsearch.sources.base import CrawlResult, FeedError, Fetcher, Location
from jobsearch.sources.http import (
    CrawlDenied,
    Forbidden,
    MovedAway,
    PlatformBlocked,
    RobotsDisallowed,
    Throttled,
    describe,
)
from jobsearch.sources.identity import PostingIdentities
from jobsearch.sources.pagetext import (
    MARKER,
    PageDecision,
    classify_page,
    imprint_places,
    linked_vacancy,
    named_places,
    placeholder_title,
)
from jobsearch.sources.parsing import parse_html
from jobsearch.sources.schemaorg import parse_page
from jobsearch.sources.sitemaps import decode_sitemap_content
from jobsearch.sources.urls import safe_url

logger = logging.getLogger(__name__)
# Job-ish path words, plus rexx detail pages ("/Teamleiterin-Ausbildungsberatung-mwd-de-j76.html")
# and ads at the top level ("dwe.de/senior-controller-m-w-d/").
JOB_PATH = re.compile(
    r"(?:job|career|karriere|stellen|vacanc|position|recruit|ausbildung)|-j\d+\.html$"
    r"|[-_/(](?:m[-_/]?w|w[-_/]?m)[-_/]?[dx](?![a-z])",
    re.I,
)
# /karriere/ and /ausbildung/ hold menus as often as postings.
JOB_FOLDER = re.compile(r"job|stelle|vacanc|offene", re.I)
JOB_SITEMAP = re.compile(r"job|stellen|karriere|career|vacanc|offene", re.I)
# Taxonomy children of a job post type (job-category-sitemap.xml) list archives, not jobs.
JOB_TAXONOMY = re.compile(r"categor|tag|type|region|location|standort|abteilung|department", re.I)
# A sitemap of the employers a site advertises for: what job markets publish (newspaper and
# trade-magazine platforms: CompaniesProfilesSiteMap.xml, sitemap-advertiser.xml), never an
# employer's own career site (15 of each checked, Nov 2026).
EMPLOYER_INDEX = re.compile(
    r"(?:advertiser|compan(?:y|ies)-?profiles?|firmenprofil|arbeitgeberprofil|employer-?profiles?)"
    r"[^/]*\.xml(?:\.gz)?$",
    re.I,
)
EMPLOYER_INDEX_WARNING = "employer_index"
# On a job host an offer is a job offer (JobShop: karriere.bsdwest.de/offer/<title>/<id>);
# elsewhere it may be a product, so the word is not part of JOB_PATH.
JOB_HOST = re.compile(r"^(?:jobs?|karriere|bewerbung|careers?|stellen)\.", re.I)
OFFER_PATH = re.compile(r"/offers?/", re.I)
IMPRINT = re.compile(r"impressum|imprint", re.I)
ASSET = re.compile(r"\.(?:png|jpe?g|gif|svg|webp|pdf|zip|css|js|woff2?)(?:$|\?)", re.I)


def _origin(url: str) -> tuple:
    # Without www: a board listed as example.de reads the www.example.de it redirects to.
    parts = urlsplit(url)
    return parts.scheme, (parts.hostname or "").removeprefix("www."), parts.port or 443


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
    offer = JOB_HOST.match(urlsplit(url).hostname or "") and OFFER_PATH.search(path)
    if not inside_scope and not JOB_PATH.search(path) and not offer:
        return None
    return url


def _is_sitemap(content: bytes) -> bool:
    stripped = content.lstrip()
    return bool(re.search(rb"<(?:[\w.-]+:)?(?:urlset|sitemapindex)(?:\s|>)", stripped[:2048]))


def _is_urlset(content: bytes) -> bool:
    return bool(re.search(rb"<(?:[\w.-]+:)?urlset(?:\s|>)", content.lstrip()[:2048]))


def _sitemap_url(url: str) -> bool:
    return urlsplit(url).path.lower().endswith((".xml", ".xml.gz"))


def _job_sitemap(content: bytes, url: str) -> bool:
    """A urlset whose file name says it lists one job post type (stellenanzeigen-sitemap.xml)."""
    name = urlsplit(url).path.rsplit("/", 1)[-1]
    head = content.lstrip()[:2048]
    return bool(
        JOB_SITEMAP.search(name)
        and not JOB_TAXONOMY.search(name)
        and re.search(rb"<(?:[\w.-]+:)?urlset(?:\s|>)", head)
    )


# A host that serves only job ads (JOB_HOST: jobs.caritas-hamm.de, karriere.ludwigshafen.de):
# ATSs such as MHM HR publish all postings in a plain sitemap.xml there, next to the start page.
START_PAGE = re.compile(r"^/?(?:index(?:\.\w+)?|[a-z]{2})?/?$", re.I)


def _job_host_listing(content: bytes, url: str, links: list[str]) -> list[str] | None:
    """A job host's plain urlset whose entries are all job pages but its start page: the
    postings, read like a named job sitemap (CLAUDE.md exception). None otherwise."""
    host = urlsplit(url).hostname or ""
    if not JOB_HOST.match(host) or not re.search(
        rb"<(?:[\w.-]+:)?urlset(?:\s|>)", content.lstrip()[:2048]
    ):
        return None
    # Every page the sitemap lists counts, not only ``links``: those are already cut down to
    # job paths, which hid the imprint and "Job-Alarm" pages of a WordPress page sitemap.
    pages = [
        (loc.text or "").strip()
        for entry in fromstring(content).iter()
        if entry.tag.rsplit("}", 1)[-1] == "url"
        for loc in entry
        if loc.tag.rsplit("}", 1)[-1] == "loc"
    ]
    postings = [link for link in links if not START_PAGE.match(urlsplit(link).path)]
    if not postings or not all(
        START_PAGE.match(path) or JOB_PATH.search(path)
        for path in (urlsplit(page).path for page in pages)
    ):
        return None
    return postings


# The sitemap protocol's own limit per file. Real ones are long: karriere.rewe.de lists 9,644.
MAX_SITEMAP_URLS = 50_000
MIN_FOLDER_PAGES = 20
# Listed pages read without a single posting before the rest is given up as landing pages.
MAX_BARREN_PAGES = 50


def _job_folders(links: list[str]) -> list[str]:
    """The job pages of a sitemap that lists other pages too: karriere.rewe.de has 9,500 below
    /jobs/ beside 56 menu pages. Many pages in one top folder are an inventory, not a menu."""
    folders = [urlsplit(url).path.strip("/").partition("/") for url in links]
    sizes = Counter(top for top, slash, _ in folders if slash)
    return [
        url
        for url, (top, slash, _) in zip(links, folders, strict=True)
        if slash and sizes[top] >= MIN_FOLDER_PAGES
    ]


def _linked_jobs(links: list[str]) -> list[str]:
    """The job pages of a career page that links to many in one job folder: jobs.fielmann.com
    names 1,571 below /de/stellenangebote/ and in no sitemap; as menu pages 30 were read
    (Dec 2026)."""
    links = list(dict.fromkeys(links))
    folders = []
    for url in links:
        parts = urlsplit(url).path.strip("/").split("/")
        job = next((n for n, part in enumerate(parts[:-1], 1) if JOB_FOLDER.search(part)), 0)
        folders.append("/".join(parts[:job]))
    sizes = Counter(folders)
    return [
        url
        for url, folder in zip(links, folders, strict=True)
        if folder and sizes[folder] >= MIN_FOLDER_PAGES
    ]


def _prefix(urls: list[str]) -> str | None:
    """The post type's path ("/stellenanzeigen/") shared by all listed pages, or None."""
    paths = [[part for part in urlsplit(url).path.split("/") if part] for url in urls]
    if not paths:
        return None
    common = []
    for parts in zip(*paths, strict=False):
        if len(set(parts)) != 1:
            break
        common.append(parts[0])
    if all(path == common for path in paths):
        common = common[:-1]  # A single listed posting: its parent is the post type.
    return "/" + "/".join(common) + "/" if common else None


def _key(url: str) -> tuple:
    parts = urlsplit(url)
    return (parts.hostname or "").removeprefix("www."), parts.path.rstrip("/")


async def _text_job(content: bytes, url: str, company: str, reader=classify_page) -> PageDecision:
    if b"JobPosting" in content:
        return PageDecision("uncertain", "broken_markup")
    decision = await parse_html(reader, content, url, company)
    job = decision.job
    if job is None:
        return decision
    try:
        from jobsearch import local_model
    except ImportError:
        return decision
    try:
        # Values are verbatim from the text; the call is synchronous HTTP to a local server.
        fields = await asyncio.to_thread(local_model.posting_fields, job.description)
    except Exception:
        logger.info("Local posting model failed", exc_info=True)
        fields = {}
    if fields.get("location"):
        job.locations = [Location(city=fields["location"])]
    if fields.get("employment"):
        job.employment_hint = fields["employment"]
    return decision


def _imprint_link(hrefs: list[str], current: str) -> str | None:
    for href in hrefs:
        if IMPRINT.search(href):
            try:
                url = safe_url(urljoin(current, href))
            except ValueError:
                continue
            if _origin(url) == _origin(current):
                return url
    return None


async def _imprint(fetcher, url: str) -> list[Location]:
    try:
        response = await fetcher.get_unconditional(url, same_origin=True)
        response.raise_for_status()
    except (httpx.HTTPError, CrawlDenied, ValueError) as exc:
        logger.info("Impressum not read: %s", describe(exc))
        return []
    return await parse_html(imprint_places, response.content)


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


def _links(
    content: bytes, current: str, seed: str, data=..., *, hrefs: list[str] | None = None
) -> tuple[list[str], bool]:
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
                if len(candidates) > MAX_SITEMAP_URLS:
                    break
        urls = [
            url
            for href in candidates[:MAX_SITEMAP_URLS]
            if (url := _candidate(href, current, seed, sitemap=kind == "sitemapindex"))
        ]
        if kind == "sitemapindex":
            # A job post-type child (job-sitemap.xml, stellenanzeigen-sitemap.xml) first:
            # post/page/category children would otherwise spend the page budget.
            urls.sort(key=lambda url: not JOB_SITEMAP.search(url.rsplit("/", 1)[-1]))
        return urls, len(candidates) > MAX_SITEMAP_URLS
    if hrefs is None:
        _, hrefs = parse_page(content, current, "", links=True)
    urls = [url for href in hrefs[:5000] if (url := _candidate(href, current, seed))]
    return urls, len(hrefs) > 5000


class Generic:
    async def crawl(self, fetcher: Fetcher, url: str, company: str) -> CrawlResult:
        seed = safe_url(url)
        config = settings()
        max_pages = getattr(config, "generic_max_pages", 50)
        max_depth = getattr(config, "generic_max_depth", 2)
        # Keep the seed and advertised sitemaps (at most five). A truncated pass
        # records discovery_page_budget and restores full exploration next time.
        if getattr(fetcher, "light_discovery", False) and not getattr(fetcher, "known_sources", {}):
            max_pages = min(max_pages, 8)
        # Pages a job sitemap lists are postings, not exploration: their own queue, served
        # first, with their own budget, so menu pages can't crowd them out (kitafrankfurt:
        # 25 of 50 fetches went to /jobs-und-ausbildung/ overview pages, Nov 2026).
        max_job_pages = getattr(config, "generic_max_job_pages", 500)
        job_deadline = time.monotonic() + 60 * getattr(config, "generic_max_job_minutes", 60)
        job_queue: deque = deque()
        job_fetched = 0
        productive = False  # A listed page held a posting, open or expired.
        queue = deque([(seed, 0)])
        guessed_sitemap = None
        warnings = {"generic_partial_discovery"}
        sitemaps = getattr(fetcher, "sitemaps", None)
        if urlsplit(seed).path in {"", "/"} and sitemaps:
            # A bare origin (WDC discovery) starts from its advertised sitemaps, else the
            # conventional one; the home page itself stays the last fallback.
            advertised = [u for u in await sitemaps(seed) if _origin(u) == _origin(seed)]
            if not advertised:
                guessed_sitemap = urljoin(seed, "/sitemap.xml")
                advertised = [guessed_sitemap]
            if len(advertised) > 5:
                warnings.add("discovery_sitemap_budget")
            queue.extendleft((u, 0) for u in reversed(advertised[:5]))
        scheduled = {url for url, _ in queue}
        jobs = {}
        closed = set()
        closed_urls = set()
        known_sources = getattr(fetcher, "known_sources", {})
        identities = PostingIdentities(known_sources)
        # New postings first, then the longest unseen. In sitemap order a board with more pages
        # than the budget had the same first 500 read in every crawl (Dec 2026).
        age = {_key(known_url): number for number, known_url in enumerate(known_sources)}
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
        job_pages: dict[tuple, str | None] = {}  # Page key -> its job sitemap's post-type path.
        job_listings: dict[str, tuple[list[str], str | None]] = {}
        listing_cut = False
        unsorted = False
        linked: set[tuple] = set()  # What the pages that are no ads themselves link to.
        linked_ads: list[tuple] = []  # (job, requested URL, final URL, page title)
        unproven: dict[str, str] = {}  # Known postings whose page reads as no ad: URL -> ID.
        imprint = None
        unreachable = False  # A page failed for now, and may have linked to more.
        unread_html: dict[tuple, str] = {}  # HTML pages read before a job sitemap listed them.
        while True:
            job_turn = bool(
                job_queue and job_fetched < max_job_pages and time.monotonic() < job_deadline
            )
            page_turn = bool(queue or known_queue) and fetched < max_pages
            if not job_turn and not page_turn:
                break
            # All sitemaps before the first job page, or the first one's pages use up the budget.
            sitemap_next = page_turn and bool(queue) and _sitemap_url(queue[0][0])
            listed_page = job_turn and not sitemap_next
            if listed_page:
                if unsorted:
                    pages = list(job_queue)
                    if len(pages) > max_job_pages:
                        # Pages that hold no posting stay "new": without a new order they
                        # would take the same places in every crawl.
                        random.shuffle(pages)
                    job_queue = deque(sorted(pages, key=lambda item: age.get(_key(item[0]), -1)))
                    unsorted = False
                if job_fetched >= MAX_BARREN_PAGES and not productive and not known_sources:
                    warnings.add("job_pages_barren")
                    job_queue.clear()
                    listing_cut = True
                    continue
                current, depth = job_queue.popleft()
            # Alternate discovery and membership refresh so existing entries cannot
            # consume the entire budget before newly advertised jobs are visited.
            elif queue and (sitemap_next or not known_queue or fetched == 0 or fetched % 2 == 1):
                current, depth = queue.popleft()
            else:
                current, depth = known_queue.popleft()
            if current in visited:
                continue
            visited.add(current)
            if listed_page:
                job_fetched += 1
            else:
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
                hrefs = None
                recognized = False
                data = _json(content)
                job_sitemap = _job_sitemap(content, final_url)
                if not _is_sitemap(content) and data is None:
                    document, hrefs = await parse_html(
                        parse_page,
                        content,
                        final_url,
                        company,
                        links=depth < max_depth and _key(current) not in job_pages,
                    )
                    recognized = document.recognized
                    productive = productive or (listed_page and recognized)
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
                    if not recognized and _key(current) in job_pages:
                        prefix = job_pages[_key(current)]
                        archive = prefix and urlsplit(current).path.rstrip("/") + "/" == prefix
                        decision = (
                            PageDecision("overview", "archive", hrefs=[])
                            if archive
                            else await _text_job(content, final_url, company)
                        )
                        if decision.job is not None:
                            productive = True
                            identities.merge(
                                jobs, [decision.job], current, final_url, allow_rebind=True
                            )
                            warnings.add("text_extracted")
                            continue
                        warnings.add("text_extraction_skipped")
                        warnings.add(f"text_{decision.kind}_{decision.reason}")
                        if decision.kind == "uncertain":
                            continue
                        if current in known_sources:
                            closed.add(known_sources[current])
                            closed_urls.add(current)
                        # Reuse the normal same-origin, depth and discovery budgets.
                        hrefs = decision.hrefs
                    elif not recognized:
                        unread_html[_key(current)] = current
                        known = current in known_sources
                        if current != seed and (known or MARKER.search(content.decode("latin-1"))):
                            decision = await _text_job(content, final_url, company, linked_vacancy)
                            if decision.job is not None:
                                productive = productive or listed_page
                                linked_ads.append(
                                    (decision.job, current, final_url, decision.page_title)
                                )
                                continue
                            if known and decision.reason != "broken_markup":
                                unproven[current] = known_sources[current]
                if depth >= max_depth or recognized:
                    if depth >= max_depth and not recognized:
                        warnings.add("discovery_depth_budget")
                    continue  # Detail pages are leaves, never a springboard into other site areas.
                links, truncated = _links(content, final_url, seed, data, hrefs=hrefs)
                if truncated:
                    warnings.add("discovery_link_budget")
                imprint = imprint or _imprint_link(hrefs or [], final_url)
                if any(EMPLOYER_INDEX.search(urlsplit(link).path) for link in links):
                    warnings.add(EMPLOYER_INDEX_WARNING)
                job_host = False
                if not job_sitemap and (listed := _job_host_listing(content, final_url, links)):
                    job_sitemap, job_host, links = True, True, listed
                # A plain urlset that lists only job URLs (BITE's sitemap.xml.gz): postings,
                # so they get the job queue and budget too. Text extraction and closures
                # stay with named job sitemaps (CLAUDE.md exception).
                inventory = job_sitemap or (
                    bool(links)
                    and _is_urlset(content)
                    and len(re.findall(rb"<(?:[\w.-]+:)?loc[\s>]", content)) == len(links)
                    and all(JOB_PATH.search(urlsplit(url).path) for url in links)
                )
                postings = links if inventory else []
                if not inventory and _is_urlset(content):
                    postings = _job_folders(links)
                elif hrefs is not None:
                    postings = _linked_jobs(links)
                if postings:
                    if job_sitemap:
                        prefix = "/" if job_host else _prefix(links)  # the whole host is jobs
                        job_listings[current] = (links, prefix)
                        listing_cut = listing_cut or truncated
                    for target in postings:
                        if job_sitemap:
                            job_pages.setdefault(_key(target), prefix)
                        if job_sitemap and (read := unread_html.pop(_key(target), None)):
                            # Read before its listing was known: read once more as a listed page.
                            visited.discard(read)
                            job_queue.append((read, depth + 1))
                        elif target not in scheduled:
                            scheduled.add(target)  # Known postings too: a full read can close.
                            job_queue.append((target, depth + 1))
                    unsorted = True
                if inventory:
                    continue
                if not _is_sitemap(content):
                    linked.update(map(_key, links))
                for target in links:
                    if target in known_sources:
                        continue  # Refresh existing postings in oldest-observation order instead.
                    if target not in scheduled:
                        scheduled.add(target)
                        queue.append((target, depth + 1))
                        if len(queue) > max_pages:
                            break
            except (
                httpx.HTTPError,
                CrawlDenied,
                ValueError,
                ParseError,
                DefusedXmlException,
            ) as exc:
                # Gone, or moved to another origin for good (301/308): a posting that can
                # never be read here again must not stay open. Not the board itself, and
                # not a temporary redirect (karriere.blutspende.de/offer-redirect, Nov 2026).
                gone = isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code in (
                    404,
                    410,
                )
                if (gone or (isinstance(exc, MovedAway) and current != seed)) and (
                    current in known_sources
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
                unreachable = unreachable or not (gone or isinstance(exc, RobotsDisallowed))
                if isinstance(exc, (Forbidden, PlatformBlocked)) or (
                    isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code == 403
                ):
                    raise  # The site refused us; don't keep asking for its other pages.
                if isinstance(exc, Throttled) or (
                    isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code == 429
                ):
                    # Asked to slow down, retries included (Workday after about 100 pages):
                    # keep what was read, the rest waits for the next crawl.
                    warnings |= {"throttled", "resource_unavailable"}
                    listing_cut = True
                    break
                if isinstance(exc, RobotsDisallowed):
                    # The start page is allowed, the pages behind it are not: the board ends
                    # partial, and only this warning says that asking could change it.
                    warnings.add("robots_disallowed")
                # The bare-origin home page is only the last fallback: once postings came
                # from its sitemap, its 404 or off-origin redirect is no missing coverage.
                fallback = current == seed and bool(jobs)
                (logger.debug if fallback else logger.info)(
                    "%s: skipped %s", company, describe(exc)
                )
                if not fallback:
                    warnings.add("resource_unavailable")
                    listing_cut = listing_cut or _sitemap_url(current)
        placeless = [
            (job, title)
            for job, requested, _, title in linked_ads
            if not job.locations and _key(requested) in linked and _key(requested) not in job_pages
        ]
        if placeless and imprint and "throttled" not in warnings:
            addresses = await _imprint(fetcher, imprint)
            for job, title in placeless:
                ad = f"{title}\n{job.description}"
                job.locations = await parse_html(named_places, ad, addresses)
        # Decided last: a known ad may be read before the career page that links to it.
        for job, requested, actual, _ in linked_ads:
            if _key(requested) in job_pages:
                continue  # Read again as a listed page.
            if _key(requested) in linked:
                identities.merge(jobs, [job], requested, actual, allow_rebind=True)
                warnings.add("text_linked")
            elif requested in known_sources:
                unproven[requested] = known_sources[requested]
        if not linked or unreachable or "resource_304_without_body" in warnings:
            unproven.clear()  # The career page itself may be what is missing.
        if queue or known_queue:
            warnings.add("discovery_page_budget")
        if job_queue:
            warnings.add("job_page_budget")
        # Every sitemap read in full (Yoast splits job-sitemap.xml/job-sitemap2.xml): a known
        # posting under a listed post-type path that none lists any more is gone, whether or
        # not the budget reached the pages they do list.
        if job_listings and not listing_cut and not any(_sitemap_url(url) for url, _ in queue):
            listed = {_key(url) for urls, _ in job_listings.values() for url in urls}
            scopes = {
                (_key(urls[0])[0], prefix) for urls, prefix in job_listings.values() if prefix
            }
            for known_url, source_id in known_sources.items():
                host, path = _key(known_url)
                if (host, path) not in listed and any(
                    host == scope_host and (path + "/").startswith(prefix) and path + "/" != prefix
                    for scope_host, prefix in scopes
                ):
                    closed.add(source_id)
                    closed_urls.add(known_url)
        # Explicit test postings also occur in otherwise valid structured data.
        for source_id, job in list(jobs.items()):
            if placeholder_title(job.title):
                warnings.add("placeholder_title")
                del jobs[source_id]
                closed.add(source_id)
                closed_urls.add(job.canonical_url)
        return CrawlResult(
            list(jobs.values()),
            complete=False,
            closed_source_ids=sorted(closed - jobs.keys()),
            closed_urls=sorted(closed_urls),
            unlinked_source_ids=sorted(
                {source_id for page, source_id in unproven.items() if _key(page) not in job_pages}
                - jobs.keys()
            ),
            warnings=sorted(warnings),
        )
