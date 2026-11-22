"""A job page without JobPosting markup, read as text (job sitemap pages only: a job
post-type sitemap, or a job host's plain sitemap of job pages; see generic.py).

Only generic page parts are used: <title>, the Organization name or og:site_name,
the main text and a postcode+city the text states. Never site-specific selectors.
"""

import html
import json
import re
from urllib.parse import urljoin, urlsplit

from bs4 import BeautifulSoup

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


# An overview of many jobs, not one: "Stellenangebote | Klinikum", "Stellen bei compassio",
# "Buchhalter Jobs | WochenSpiegel", "Pflege-Jobs in Harz Jobbörse", "Offene Stellen".
LISTING_TITLE = re.compile(
    r"stellenangebote|stellenanzeigen|jobangebote|jobbörse|stellenmarkt|stellenportal|jobsuche"
    r"|\bjobs\b|^(?:aktuelle |offene |freie |unsere |alle )?(?:stellen|karriere|vakanzen)\b",
    re.I,
)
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
    return bool(LISTING_PATH.search(urlsplit(url).path)) or (
        bool(LISTING_TITLE.search(head)) and not GENDER.search(title)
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


def _main_text(soup: BeautifulSoup) -> str:
    for tag in soup.find_all(NOISE):
        tag.decompose()
    for tag in soup.find_all(attrs={"role": ["navigation", "banner", "contentinfo"]}):
        tag.decompose()
    for tag in soup.find_all(
        lambda tag: any(
            BANNER.search(name) for name in [tag.get("id") or "", *tag.get("class", [])]
        )
    ):
        tag.decompose()
    articles = soup.find_all("article")
    # Several <article>s are teasers of other jobs, not this one.
    container = soup.find("main") or (articles[0] if len(articles) == 1 else None) or soup.body
    container = container or soup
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


def text_posting(content: bytes, url: str, company: str) -> SourceJob | None:
    """A posting from a page's text, or None for archives and pages with too little text."""
    soup = BeautifulSoup(content, "html.parser")
    nodes = _graph(soup)
    if any(_type(node.get("@type"), "CollectionPage") for node in nodes):
        return None  # Post-type archive (a list of jobs), not one posting.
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
    text = _main_text(soup)
    if not title or len(" ".join(text.split())) < MIN_TEXT or listing_page(title, canonical):
        return None
    return SourceJob(
        source_job_id=canonical,  # Titles repeat across locations; the URL is the posting.
        title=title[:500],
        company_name=_squash(organization or site) or company,
        description=text,
        canonical_url=canonical,
        locations=postcode_places(text),
    )
