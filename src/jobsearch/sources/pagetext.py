"""A job page without JobPosting markup, read as text (job sitemap pages only: a job
post-type sitemap, or a job host's plain sitemap of job pages; see generic.py).

Only generic page parts are used: <title>, the Organization name or og:site_name,
the main text and a postcode+city the text states. Never site-specific selectors.
"""

import html
import json
import re
from dataclasses import dataclass
from typing import Literal
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup, Tag

from jobsearch.sources.base import Location, SourceJob
from jobsearch.sources.schemaorg import _objects, _type
from jobsearch.sources.urls import safe_url

MIN_TEXT = 300
SEPARATOR = re.compile(r"\s+[–\-·|]\s+")
BLOCKS = ["p", "div", "li", "ul", "ol", "h1", "h2", "h3", "h4", "h5", "h6", "br", "tr", "section"]
# Not <form>: ASP.NET WebForms wrap the whole page in one.
NOISE = ["script", "style", "noscript", "template", "nav", "header", "footer", "aside"]
# A cookie/consent banner named as such in its id or class is page furniture, like <nav>.
BANNER = re.compile(r"cookie|consent", re.I)
# og:site_name of an ATS-hosted job site is often the portal's label, not the employer.
PORTAL_LABEL = re.compile(
    r"^(?:bewerbungs|karriere|stellen|job)?portal$|^(?:karriere|jobs?|careers?|stellenangebote)$",
    re.I,
)
# "82418 Murnau", "60311 Frankfurt am Main"; not the tail of a phone number ("069 212 48793").
POSTCODE = re.compile(
    r"(?<![\d+])(?<!\d[ /-])\b(\d{5})\s+((?:Bad |St\. )?[A-ZÄÖÜ][a-zäöüß]+(?:-[A-ZÄÖÜ][a-zäöüß]+)*"
    r"(?: (?:am|an der|im|in der|bei|ob der|vor der|unter|auf) [A-ZÄÖÜ][a-zäöüß]+)?)\b"
)


# A title is one clue. A detailed role description can outweigh generic site branding.
LISTING_WORDS = {
    "stellenangebote",
    "stellenanzeigen",
    "jobangebote",
    "jobbörse",
    "stellenmarkt",
    "stellenportal",
    "jobsuche",
    "jobs",
    "stellen",
    "vakanzen",
    "lehrberufe",
    "ausbildungsberufe",
}
TASKS = re.compile(r"\b(aufgaben|tätigkeiten|verantwortlichkeiten|responsibilities|duties)\b", re.I)
PROFILE = re.compile(
    r"\b(profil|anforderungen|qualifikationen|requirements|qualifications)\b", re.I
)
APPLY = re.compile(r"\b(bewerben|bewerbung starten|apply(?: now)?)\b", re.I)
HIRING = re.compile(r"\b(wir suchen|wir stellen ein|we are hiring|we['’]re looking for)\b", re.I)


def placeholder_title(title: str) -> bool:
    head = SEPARATOR.split(title)[0].casefold()
    return " ".join(head.replace("-", " ").split()) in {
        "test job",
        "testjob",
        "teststelle",
        "testanzeige",
        "dummy job",
        "lorem ipsum",
    }


@dataclass
class PageDecision:
    kind: Literal["vacancy", "overview", "uncertain"]
    reason: str
    job: SourceJob | None = None
    hrefs: list[str] | None = None


# One posting names who is meant: "(m/w/d)", "(w|m|d)", "(gn)", "all genders", "Kauffrau*mann".
GENDER = re.compile(
    r"\((?:[mwfdx]\s*[/|,]\s*){1,3}[mwfdx]\*?\)|\(gn\*?\)|all genders"
    r"|\w[*:](?:in|innen|mann|frau)\b",
    re.I,
)
# Archive pages of a job post type: /job-kategorie/pflege/, /job-dauer/unbefristet/.
LISTING_PATH = re.compile(
    r"/job[-_]?(?:kategorie|categor(?:y|ies)|dauer|art|typ|type|tags?|standort|location|bereich)/",
    re.I,
)


def listing_page(title: str, url: str) -> bool:
    """A page that lists jobs (its title or archive path says so) rather than being one.
    The title's last segment is often a site name _title didn't know ("Steuerassistenz –
    Mühlviertler Alm Jobs"), so only what precedes it counts."""
    head = SEPARATOR.split(title)
    head = " - ".join(head[:-1]) if len(head) > 1 else title
    words = set(re.findall(r"\w+", head.casefold()))
    return bool(LISTING_PATH.search(urlsplit(url).path)) or (
        bool(words & LISTING_WORDS) and not GENDER.search(title)
    )


def _squash(value: str) -> str:
    return " ".join(html.unescape(value).split())


def _graph(soup: BeautifulSoup) -> list[dict]:
    nodes = []
    for script in soup.find_all("script", attrs={"type": "application/ld+json"}, limit=50):
        try:
            nodes.extend(_objects(json.loads(script.string or script.get_text(), strict=False)))
        except (ValueError, TypeError, RecursionError):
            continue
    return nodes


def _title(raw: str, names: list[str]) -> str:
    title = _squash(raw)
    names = [_squash(name).casefold() for name in names if name]
    # The rightmost separator whose remainder is the site name ("Jobs - Hönninger – Bau"),
    # possibly with a tail ("… - Drachen Apotheke in Murnau").
    for match in reversed(list(SEPARATOR.finditer(title))):
        suffix = title[match.end() :].casefold()
        if any(suffix.startswith(name) for name in names if name):
            return title[: match.start()].strip()
    return title


def _main_content(soup: BeautifulSoup) -> Tag:
    for tag in soup.find_all(NOISE):
        tag.decompose()
    for tag in soup.find_all(role=["navigation", "banner", "contentinfo"]):
        tag.decompose()
    for tag in soup.find_all(
        lambda tag: bool(
            BANNER.search(str(tag.get("id") or "")) or BANNER.search(str(tag.get("class") or ""))
        )
    ):
        tag.decompose()
    articles = soup.find_all("article")
    # Several <article>s are teasers of other jobs, not this one.
    container = soup.find("main") or (articles[0] if len(articles) == 1 else None) or soup.body
    return container or soup


def _main_text(container: Tag) -> str:
    for tag in container.find_all(BLOCKS):
        tag.insert_before("\n")  # Line breaks only between blocks, not around <strong>.
        tag.append("\n")
    lines = (" ".join(line.split()) for line in container.get_text().splitlines())
    return "\n".join(line for line in lines if line)


def postcode_places(text: str) -> list[Location]:
    # Lines stay apart: "Landwehr 1\n36100 Petersberg" is an address, not a phone number's tail.
    match = POSTCODE.search(text)
    if not match:
        return []
    return [Location(city=match.group(2), postal_code=match.group(1), country="DE")]


def classify_page(content: bytes, url: str, company: str) -> PageDecision:
    """Classify a sitemap page after structured extraction found no JobPosting."""
    soup = BeautifulSoup(content, "html.parser")
    nodes = _graph(soup)
    organization = next(
        (
            node["name"]
            for node in nodes
            if _type(node.get("@type"), "Organization") and isinstance(node.get("name"), str)
        ),
        "",
    )
    site = soup.find("meta", attrs={"property": "og:site_name"})
    site = str(site.get("content") or "") if site else ""
    title = _title(soup.title.get_text() if soup.title else "", [organization, site, company])
    if PORTAL_LABEL.match(site.strip()):
        site = ""  # "Bewerbungsportal" leaves the title, but names no employer
    canonical = url
    link = soup.select_one('link[rel="canonical"][href]')
    if link:
        try:
            candidate = safe_url(urljoin(url, str(link.get("href"))))
            if urlsplit(candidate).hostname == urlsplit(url).hostname:
                canonical = candidate
        except ValueError:
            pass
    main = _main_content(soup)
    anchors = main.find_all("a", href=True, limit=5001)
    hrefs = [str(a["href"]) for a in anchors]
    if any(_type(node.get("@type"), "CollectionPage") for node in nodes):
        return PageDecision("overview", "collection", hrefs=hrefs)
    if placeholder_title(title):
        return PageDecision("overview", "placeholder", hrefs=[])

    headings = {
        tag.get_text(" ", strip=True).casefold()
        for tag in main.find_all(["h1", "h2", "h3", "h4"], limit=500)
    }
    roles = {heading for heading in headings if GENDER.search(heading)}
    role_links = set()
    apply = False
    for anchor, href in zip(anchors, hrefs, strict=True):
        label = anchor.get_text(" ", strip=True)
        if not href.strip() or href.startswith("#"):
            continue
        try:
            target = safe_url(urljoin(url, href))
        except ValueError:
            continue
        if APPLY.search(label):
            apply = True
            continue
        segments = urlsplit(target).path.casefold().strip("/").split("/")
        detail = bool(
            {"job", "jobs", "stellen", "stellenangebote", "vacancies"} & set(segments[:-1])
        )
        if (
            GENDER.search(label)
            or (detail and label)
            or label.casefold() in {"zur stelle", "job details", "zum job"}
        ):
            role_links.add(target)

    text = _main_text(main)
    detailed = bool(TASKS.search(text) and PROFILE.search(text))
    listing = listing_page(title, canonical)
    specific = bool(
        GENDER.search(title) or (title and title.casefold() in headings and not listing)
    )
    # Related vacancies often follow a detailed posting. Keep the primary role.
    if not (specific and (detailed or apply)):
        if len(roles) >= 2 or len(role_links) >= 2:
            return PageDecision("overview", "multiple_roles", hrefs=hrefs)
        if listing and not (detailed and apply):
            path_words = set(re.findall(r"\w+", urlsplit(canonical).path.casefold()))
            if (
                role_links
                or path_words & (LISTING_WORDS - {"jobs", "stellen"})
                or LISTING_PATH.search(urlsplit(canonical).path)
            ):
                return PageDecision("overview", "listing", hrefs=hrefs)
            return PageDecision("uncertain", "listing_title")
    if not title or len(" ".join(text.split())) < MIN_TEXT:
        return PageDecision("uncertain", "insufficient_text")
    if not (
        detailed
        or (specific and (HIRING.search(text) or apply or TASKS.search(text)))
        or (apply and HIRING.search(text))
    ):
        return PageDecision("uncertain", "weak_evidence")
    job = SourceJob(
        source_job_id=canonical,  # Titles repeat across locations; the URL is the posting.
        title=title[:500],
        company_name=_squash(organization or site) or company,
        description=text,
        canonical_url=canonical,
        locations=postcode_places(text),
    )
    return PageDecision("vacancy", "role", job=job)
