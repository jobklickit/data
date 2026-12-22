"""Bounded public SuccessFactors sitemaps and server-rendered job pages.

No authenticated OData APIs, internal /services routes or JavaScript execution.
"""

import re
from collections import deque
from dataclasses import replace
from datetime import UTC, datetime, time
from itertools import islice
from urllib.parse import unquote, urljoin, urlsplit

import httpx
from bs4 import BeautifulSoup
from defusedxml.ElementTree import fromstring

from jobsearch.config import settings
from jobsearch.ingestion.privacy import clean_text
from jobsearch.sources.base import CrawlResult, FeedError, Fetcher, Location, SourceJob
from jobsearch.sources.http import CrawlDenied, RobotsDisallowed
from jobsearch.sources.identity import PostingIdentities
from jobsearch.sources.parsing import parse_html
from jobsearch.sources.schemaorg import PostingDocument, parse_soup
from jobsearch.sources.sitemaps import decode_sitemap_content
from jobsearch.sources.urls import safe_url

RESTRICTED = {"services", "applybutton", "talentcommunity", "preapply", "reset", "unsubscribe"}


def _origin(url: str) -> tuple:
    parts = urlsplit(url)
    return parts.scheme, parts.hostname, parts.port or 443


def _local_url(value: str, base: str) -> str | None:
    try:
        result = safe_url(urljoin(base, value))
    except ValueError:
        return None
    if _origin(result) != _origin(base):
        return None
    if set(unquote(urlsplit(result).path).casefold().split("/")) & RESTRICTED:
        return None
    return result


def _job_url(url: str) -> bool:
    return "/job/" in urlsplit(url).path.casefold()


# "/job/<title>/12947-de_DE/", also without the locale: the number names the posting. The title
# part changes when a posting is renamed, and the old URL keeps answering (UKM, 2026-12).
NUMBER = re.compile(r"/(\d+)(?:-[a-z]{2}_[A-Z]{2})?/?$")
# The page title of every site is "<title> Stellendetails | <employer>"; it equalled the
# markup's hiringOrganization on all 14 pages that state both (2026-12-22).
TITLE_EMPLOYER = re.compile(r"\b(?:Stellendetails|Job Details)\s*\|\s*(\S.{0,199})$")


def _number(url: str) -> str | None:
    match = NUMBER.search(urlsplit(url).path)
    return match[1] if match else None


def _ssr_locations(soup: BeautifulSoup) -> list[Location]:
    locations = {}
    texts = [
        node.get_text(" ", strip=True) for node in soup.select(".jobGeoLocation, .jobLocation")
    ]
    if not any(texts):
        # Some sites state the place only as microdata streetAddress: "Dresden, DE" or
        # "Bielefeld, DE, 33617" (2026-12). A real street has a number before the first comma.
        texts = [
            str(node["content"])
            for node in soup.select('[itemprop="streetAddress"][content]')
            if re.match(r"[^,\d]+,(?:.*,)?\s*[A-Z]{2}\s*(?:,|$)", str(node["content"]))
        ]
    for value in texts:
        text = clean_text(value, remove_contact_sections=False)
        parts = [part.strip() for part in text.split(",") if part.strip()]
        if not parts:
            continue
        country = next(
            (part.upper() for part in reversed(parts[1:]) if re.fullmatch(r"[A-Za-z]{2}", part)), ""
        )
        if any(part.casefold() in {"germany", "deutschland", "deu"} for part in parts[1:]):
            country = "DE"
        postal = re.search(r"\b\d{5}\b", text)
        city = re.sub(r"^\d{5}\s+", "", parts[0])
        key = city, country, postal[0] if postal else None
        locations[key] = Location(city, postal_code=key[2], country=country)
    return list(locations.values())


class SuccessFactors:
    def __init__(self, max_pages: int | None = None):
        self.max_pages = (
            max_pages
            if max_pages is not None
            else getattr(settings(), "successfactors_max_pages", 500)
        )
        if self.max_pages < 1:
            raise FeedError("SuccessFactors needs a positive page budget")

    @staticmethod
    def parse(content: bytes, url: str, company: str) -> PostingDocument:
        soup = BeautifulSoup(content, "html.parser")
        link = soup.select_one('link[rel="canonical"][href]')
        if link is not None and str(link["href"]).endswith("/job///"):
            # A removed posting: status 200, the site's frame and no title, text or number.
            return PostingDocument(recognized=True, expired_count=1, expired_source_ids=[url])
        if soup.title and (
            employer := TITLE_EMPLOYER.search(" ".join(soup.title.get_text().split()))
        ):
            company = employer[1]  # Only the fallback: the markup's own employer comes first.
        # Public RMK pages use Java-style UTC timestamps instead of ISO dates.
        for node in soup.select('[itemprop="datePosted"], [itemprop="validThrough"]'):
            value = str(node.get("content") or node.get_text(" ", strip=True))
            if not re.search(r"\sUTC\s\d{4}$", value):
                continue
            try:
                parsed = datetime.strptime(value, "%a %b %d %H:%M:%S %Z %Y").replace(tzinfo=UTC)
            except ValueError:
                continue
            node["content"] = parsed.isoformat()
        # Some RMK sites (Vonovia, 2026-11) render JobPosting microdata without a title
        # property; the page's own og:title names the posting.
        posting = soup.select_one('[itemtype$="schema.org/JobPosting"]')
        og_title = soup.select_one('meta[property="og:title"][content]')
        if posting and og_title and not posting.select_one('[itemprop="title"]'):
            posting.append(
                soup.new_tag(
                    "meta", attrs={"itemprop": "title", "content": str(og_title["content"])}
                )
            )
        document = parse_soup(soup, url, company)
        locations = _ssr_locations(soup)
        if document.jobs:
            if len(document.jobs) == 1 and locations:
                job = document.jobs[0]
                if not job.locations or not any(
                    loc.city or loc.postal_code for loc in job.locations
                ):
                    document.jobs[0] = replace(job, locations=locations)
            return document
        if document.recognized or soup.find("script", attrs={"type": "application/ld+json"}):
            # Invalid or expired structured records must not be revived by an HTML fallback.
            return document
        # Standard RMK server-rendered markup also exists without valid JobPosting metadata.
        title_node = soup.select_one("h1 [itemprop=title], h1, .jobtitle")
        description = soup.select_one(".jobdescription, #jobdescription")
        if title_node is None or description is None:
            return document
        title = clean_text(title_node.get_text(" ", strip=True), remove_contact_sections=False)
        text = clean_text(str(description))
        if len(title) < 3 or len(text) < 40:
            return document
        canonical = url
        if link is not None:
            canonical = _local_url(str(link["href"]), url) or url
        expires = None
        expiry_node = soup.select_one('[itemprop="validThrough"]')
        if expiry_node is not None:
            value = str(expiry_node.get("content") or expiry_node.get_text(" ", strip=True))
            try:
                expires = (
                    datetime.combine(datetime.fromisoformat(value).date(), time.max, UTC)
                    if len(value) == 10
                    else datetime.fromisoformat(value.replace("Z", "+00:00"))
                )
                if expires.tzinfo is None:
                    expires = expires.replace(tzinfo=UTC)
            except ValueError:
                return document
            if expires < datetime.now(UTC):
                return PostingDocument(
                    recognized=True,
                    complete=True,
                    expired_count=1,
                    expired_source_ids=[canonical],
                )
        posted = None
        date = soup.select_one('[itemprop="datePosted"]')
        if date is not None:
            value = str(date.get("content") or date.get_text(" ", strip=True))
            try:
                posted = datetime.fromisoformat(value.replace("Z", "+00:00"))
                if posted.tzinfo is None:
                    posted = posted.replace(tzinfo=UTC)
            except ValueError:
                pass
        return PostingDocument(
            jobs=[
                SourceJob(
                    canonical,
                    title,
                    company,
                    text,
                    canonical,
                    locations=locations,
                    posted_at=posted,
                    valid_through=expires,
                )
            ],
            recognized=True,
            complete=document.complete or not document.recognized,
        )

    async def crawl(self, fetcher: Fetcher, url: str, company: str) -> CrawlResult:
        url = safe_url(url)
        if not _job_url(url) and not urlsplit(url).path.casefold().endswith((".xml", ".xml.gz")):
            raise FeedError("Configure an explicit public sitemap XML or job-page URL")
        maps: deque[str] = deque()
        pages: deque[str] = deque()
        queued: set[str] = set()
        visited: set[str] = set()
        warnings: set[str] = set()
        jobs: dict[str, SourceJob] = {}
        closed: set[str] = set()
        closed_urls: set[str] = set()
        complete = True
        enumerated = _job_url(url)
        known = getattr(fetcher, "known_sources", {})
        known = {
            safe: source_id
            for value, source_id in known.items()
            if (safe := _local_url(value, url))
        }
        identities = PostingIdentities(known)
        # Stored postings by number, freshest last: that one stays, its duplicates close.
        stored: dict[str, list[tuple[str, str]]] = {}
        for value, source_id in known.items():
            if number := _number(value):
                stored.setdefault(number, []).append((value, source_id))
        read_numbers: set[str] = set()
        known_pages = deque(islice((value for value in known if _job_url(value)), self.max_pages))
        if len(known) > self.max_pages:
            complete = False
            warnings.add("page_limit")

        def enqueue(value: str, *, sitemap: bool) -> None:
            nonlocal complete
            target = _local_url(value, url)
            if target is None:
                complete = False
                warnings.add("out_of_scope_link")
                return
            if target in queued:
                return
            if not sitemap and target in known:
                return
            queue = maps if sitemap else pages
            if len(queue) >= self.max_pages:
                complete = False
                warnings.add("page_limit")
                return
            queued.add(target)
            queue.append(target)

        if _job_url(url):
            enqueue(url, sitemap=False)
        else:
            enqueue(url, sitemap=True)
        detail_turn = 0
        while maps or pages or known_pages:
            if len(visited) >= self.max_pages:
                complete = False
                warnings.add("page_limit")
                break
            sitemap = bool(maps)
            if sitemap:
                requested = maps.popleft()
            else:
                # New discoveries get two slots; oldest known pages get one recheck slot.
                # Context preserves last-seen order, so large boards do not starve either.
                requested = (
                    pages if pages and (not known_pages or detail_turn % 3 != 2) else known_pages
                ).popleft()
                detail_turn += 1
            if requested in visited or (requested in known and _number(requested) in read_numbers):
                continue  # Sitemap URLs redirect, so a stored posting was just read as new.
            visited.add(requested)
            try:
                unconditional = getattr(fetcher, "get_unconditional", None)
                response = (
                    await unconditional(requested, same_origin=True)
                    if unconditional
                    else await fetcher.get(requested)
                )
                if response.status_code in (404, 410):
                    if requested in known:
                        closed.add(known[requested])
                        closed_urls.add(requested)
                    complete = False
                    warnings.add("missing_resource")
                    continue
                if response.status_code == 304:
                    complete = False
                    warnings.add("unexpected_not_modified")
                    continue
                response.raise_for_status()
                actual = _local_url(str(response.url), url)
                if actual is None:
                    complete = False
                    warnings.add("out_of_scope_redirect")
                    continue
                if sitemap:
                    root = fromstring(
                        decode_sitemap_content(response.content, settings().crawl_max_bytes)
                    )
                    kind = root.tag.rsplit("}", 1)[-1]
                    if kind not in {"urlset", "sitemapindex"}:
                        raise FeedError("Unsupported SuccessFactors sitemap")
                    if kind == "urlset":
                        enumerated = True
                    entries = list(root)
                    found = 0
                    for entry in entries:
                        loc = next(
                            (
                                child.text
                                for child in entry
                                if child.tag.rsplit("}", 1)[-1] == "loc"
                            ),
                            None,
                        )
                        if not loc:
                            complete = False
                            warnings.add("invalid_sitemap_entry")
                            continue
                        target = urljoin(actual, loc.strip())
                        if kind == "sitemapindex" or _job_url(target):
                            found += 1
                            if kind == "sitemapindex" and target in visited:
                                complete = False
                                warnings.add("sitemap_cycle")
                                continue
                            enqueue(target, sitemap=kind == "sitemapindex")
                    if entries and not found:
                        complete = False
                        warnings.add("no_job_links")
                    continue
                document = await parse_html(self.parse, response.content, actual, company)
                closed.update(document.expired_source_ids)
                if (
                    document.expired_count
                    and document.complete
                    and not document.jobs
                    and requested in known
                ):
                    closed.add(known[requested])
                    closed_urls.add(requested)
                if not document.recognized or not document.complete:
                    complete = False
                    warnings.add("unusable_job_html")
                    if b"csb-loader" in response.content:
                        warnings.add("javascript_job_shell")
                accepted = []
                for job in document.jobs:
                    if _local_url(job.canonical_url, url) is None:
                        complete = False
                        warnings.add("out_of_scope_canonical")
                        continue
                    number = _number(job.canonical_url)
                    if number and job.source_job_id == job.canonical_url:
                        read_numbers.add(number)
                        if number in stored:
                            job = replace(job, source_job_id=stored[number][-1][1])
                            for twin_url, twin_id in stored[number]:
                                if twin_id != job.source_job_id:
                                    closed.add(twin_id)
                                    closed_urls.add(twin_url)
                        else:
                            stored[number] = [(job.canonical_url, job.source_job_id)]
                    accepted.append(job)
                identities.merge(
                    jobs,
                    accepted,
                    requested,
                    actual,
                    allow_rebind=document.complete and len(document.jobs) == 1,
                )
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code in (404, 410) and requested in known:
                    closed.add(known[requested])
                    closed_urls.add(requested)
                complete = False
                warnings.add("http_" + str(exc.response.status_code))
            except CrawlDenied as exc:
                complete = False
                if isinstance(exc, RobotsDisallowed) and not sitemap:
                    # One posting only: removed ones can redirect to a disallowed /errorpage/.
                    warnings.add("page_disallowed")
                    continue
                warnings.add("source_access_denied")
                break  # Do not repeat a refused robots/protection request for each known job.
            except Exception as exc:
                # Never expose HTML bodies, provider payloads, contact details or URL queries.
                complete = False
                warnings.add("resource_error:" + type(exc).__name__)
        return CrawlResult(
            list(jobs.values()),
            complete=complete and enumerated,
            closed_source_ids=sorted(closed - jobs.keys()),
            warnings=sorted(warnings),
            closed_urls=sorted(closed_urls),
        )
