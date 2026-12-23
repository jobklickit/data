"""A job page without JobPosting markup, read as text: pages of a job sitemap (a job
post-type sitemap, or a job host's plain sitemap of job pages), and under stricter rules
(`linked_vacancy`) pages the career page links to; see generic.py.

Only generic page parts are used: <title>, the Organization name or og:site_name,
the main text and a postcode+city the text states. Never site-specific selectors.
"""

import html
import json
import re
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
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
# "82418 Murnau", "60311 Frankfurt am Main"; not the tail of a phone number ("069 212 48793")
# nor a standard ("IATF 16949 Erstzertifizierung").
POSTCODE = re.compile(
    r"(?<![\d+])(?<!\d[ /-])(?<!IATF )(?<!ISO )(?<!DIN )(?<!EN )\b(\d{5})\s+"
    r"((?:Bad |St\. |Neu )?[A-ZÄÖÜ][a-zäöüß]+(?:-[A-ZÄÖÜ][a-zäöüß]+)*"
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
HIRING = re.compile(
    r"\b(wir suchen|suchen wir|wir stellen ein|we are hiring|we['’]re looking for)\b", re.I
)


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
    page_title: str = ""  # A linked ad's <title>, which may name the town its heading leaves out.


# One posting names who is meant: "(m/w/d)", "(w|m|d)", "(gn)", "all genders", "Kauffrau*mann".
GENDER = re.compile(
    r"\((?:[mwfdx]\s*[/|,]\s*){1,3}[mwfdx]\*?\)|\(gn\*?\)|all genders"
    r"|\w[*:](?:in|innen|mann|frau)\b",
    re.I,
)
# The explicit marker alone: "Lerne die Kolleg*innen kennen" is no vacancy.
MARKER = re.compile(r"\((?:[mwfdxi]\s*[/|,]\s*){1,3}[mwfdxi]\*?\)|\(gn\*?\)|all genders", re.I)
OPEN_APPLICATION = re.compile(r"\b(?:initiativ|spontan|blind)[- ]?bewerbung", re.I)
# "bereits erfolgreich besetzt – Projektmanager:in (m/w/d)" stays online on relevant-mb.de.
FILLED = re.compile(
    r"\b(?:bereits|schon|leider|erfolgreich|aktuell|derzeit|ist) (?:\w+ )?besetzt\b"
    r"|\bnicht mehr (?:verfügbar|ausgeschrieben|vakant|aktuell)\b",
    re.I,
)
# A site for other employers' ads; its pages don't say whose job it is in any generic part.
PORTAL_HOST = re.compile(
    r"job-?(?:portal|b(?:oe|ö)rse|markt|anzeiger)|stellen-?(?:markt|b(?:oe|ö)rse|anzeiger)", re.I
)
# An ad found by its link only, untouched for longer, is more likely forgotten than open.
MAX_UNCHANGED = timedelta(days=365)
# "Verkäuferin (m/w/d) in Ingolstadt", "Einsatzort: Helmbrechts".
_TOWN = (
    r"((?:Bad |St\. |Sankt )?[A-ZÄÖÜ][a-zäöüß]{2,}(?:-[A-ZÄÖÜ][a-zäöüß]+)*"
    r"(?: (?:am|an der|im|in der|bei|ob der|vor der) [A-ZÄÖÜ][a-zäöüß]+)?)"
)
# Not "Techniker*in Verfahrenstechnik". A label's value must be all there is.
TITLE_TOWN = re.compile(r"(?<![\w*:/_-])(?:in|Raum|Standort) " + _TOWN)
LABELLED_TOWN = re.compile(
    r"\b(?:Einsatzort|Arbeitsort|Dienstort|Standort)(?:e|\(e\))?[ \t]*:\s*(?:\d{5} )?"
    + _TOWN
    + r"(?=[ \t]*(?:$|[,(/|]))",
    re.M,
)
# What else follows "in" in a German job title.
NO_TOWN = re.compile(
    r"^(?:Voll|Teil|Eltern|Dauer|Alters|Gleit)?zeit|^(?:Voll|Teil)$|^(?:Fest|Direkt)?anstellung"
    r"|^(?:Vertretung|Schicht|Ausbildung|Leitung|Führung|Kooperation|Kombination|Deutschland)",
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


def stated_places(title: str, text: str) -> list[Location]:
    """The town the title or a label names; the first address in the text often is the head
    office (astorga.de: Springe for a job in Ingolstadt), so it counts only without one."""
    address = postcode_places(text)
    for match in (TITLE_TOWN.search(title), LABELLED_TOWN.search(text)):
        if match and not NO_TOWN.search(match.group(1)):
            town = match.group(1)
            same = address and town.split()[0] in (address[0].city or "")
            return address if same else [Location(city=town)]
    return address


# Untrusted pages: every address is searched in every ad. The longest of 121 ads had 8,826
# characters; 20,000 addresses against one of 1.4 million were not done after two minutes.
MAX_IMPRINT_PLACES = 50
MAX_AD_SEARCH = 50_000


def imprint_places(content: bytes) -> list[Location]:
    """The postal addresses on the site's Impressum, those of authorities included."""
    soup = BeautifulSoup(content, "html.parser")
    for tag in soup.find_all(["script", "style"]):
        tag.decompose()
    places: dict[str, Location] = {}
    # Within a line: "USt-IdNr. DE 123 4 17128\nUmsatzsteuer" is no address.
    for line in _main_text(soup).splitlines():
        for code, town in POSTCODE.findall(line):
            places.setdefault(town, Location(city=town, postal_code=code, country="DE"))
            if len(places) == MAX_IMPRINT_PLACES:
                return list(places.values())
    return list(places.values())


def named_places(ad: str, addresses: list[Location]) -> list[Location]:
    """The addresses whose town the ad itself names ("Vollzeit | Unterthingau"). One it does
    not name proves nothing: arnsbergerbund.de sits in Arnsberg, the job is in Wesel."""
    ad = ad[:MAX_AD_SEARCH]
    return [
        place
        for place in addresses
        # "Frankfurt am Main" is named by "Frankfurt" too.
        if re.search(rf"(?<!\w){re.escape(re.split(r' (?=[a-z])', place.city)[0])}(?!\w)", ad)
    ]


def _page_dates(soup: BeautifulSoup, nodes: list[dict]) -> tuple[datetime | None, datetime | None]:
    """When the page says it was published and last changed."""
    stated: dict[str, list[datetime]] = {"published": [], "modified": []}
    values = [
        ("modified" if "modified" in name or "updated" in name else "published", tag.get("content"))
        for tag in soup.find_all("meta", property=True)
        if (name := str(tag["property"]))
        in {"article:published_time", "article:modified_time", "og:updated_time"}
    ]
    for node in nodes:
        values += [("published", node.get("datePublished")), ("modified", node.get("dateModified"))]
    for kind, value in values:
        try:
            moment = datetime.fromisoformat(str(value).strip())
        except ValueError:
            continue
        stated[kind].append(moment if moment.tzinfo else moment.replace(tzinfo=UTC))
    published, modified = (max(stated[kind], default=None) for kind in ("published", "modified"))
    return published, modified or published


def linked_vacancy(
    content: bytes, url: str, company: str, *, now: datetime | None = None
) -> PageDecision:
    """An ad only a link leads to (no sitemap lists it, no JobPosting): stricter than
    `classify_page`, since any page of the site can be linked."""
    if PORTAL_HOST.search(urlsplit(url).hostname or ""):
        return PageDecision("uncertain", "portal_host")
    decision = classify_page(content, url, company)
    if decision.job is None:
        return decision
    soup = BeautifulSoup(content, "html.parser")
    heading = soup.find("h1")
    heading = _squash(heading.get_text(" ")) if heading else ""
    title = decision.job.title
    if MARKER.search(heading) and (not MARKER.search(title) or title.startswith(heading)):
        title = heading[:500]  # alpenhain.de titles every page "Alpenhain"
    if not MARKER.search(title):
        return PageDecision("uncertain", "no_marker")
    if OPEN_APPLICATION.search(title):
        return PageDecision("overview", "open_application", hrefs=[])
    if FILLED.search(f"{title} {heading}") or FILLED.search(decision.job.description[:500]):
        return PageDecision("uncertain", "filled")
    published, changed = _page_dates(soup, _graph(soup))
    if changed and changed < (now or datetime.now(UTC)) - MAX_UNCHANGED:
        return PageDecision("uncertain", "unchanged_for_a_year")
    text = decision.job.description
    job = replace(
        decision.job,
        title=title,
        posted_at=published,
        locations=stated_places(f"{decision.job.title} {heading}", text),
    )
    return PageDecision("vacancy", "linked", job=job, page_title=decision.job.title)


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
