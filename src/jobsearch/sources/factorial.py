"""Factorial career sites (`https://{slug}.factorialhr.de/`, `.factorial.ch`).

No feed and no JobPosting, but every tenant has the same generated pages (161 job pages of 29
employers compared on 27 December 2026), so these are read by their markup: the third exception
in CLAUDE.md. robots.txt allows everything and names no API.

The sitemap is the inventory: some employers hide the list on the start page while the job
pages stay open. It also keeps closed jobs, whose page then has no link to apply.
"""

import logging
import re
from urllib.parse import urljoin

import httpx
from bs4 import BeautifulSoup

from jobsearch.ingestion.geocode import country_in_text, region_code
from jobsearch.sources.base import CrawlResult, FeedError, Fetcher, Location, SourceJob
from jobsearch.sources.http import Throttled
from jobsearch.sources.parsing import parse_html
from jobsearch.sources.schemaorg import _salary

logger = logging.getLogger(__name__)
# The sitemap names the tenant's internal host (`{slug}.eu3.factorialhr.de`): only the path counts.
JOB = re.compile(r"<loc>\s*https://[^/<\s]+(/job_posting/[^<\s?]*?-(\d+))\s*</loc>")
MAX_JOBS = 200
PLACE = re.compile(r"(Remote|Hybrid)(?: ?\((.*)\))?")
# ponytail: German pages only ("2.700 € - 3.300 € Monatlich"); on others the pay stays unknown.
PAY = re.compile(
    r"([\d.,]+) (€|CHF)(?: - ([\d.,]+) \2)? (Stündlich|Täglich|Wöchentlich|Monatlich|Jährlich)"
)
CITY_STATES = {"DE-BE", "DE-HB", "DE-HH"}
CURRENCIES = {"€": "EUR", "CHF": "CHF"}
UNITS = {
    "Stündlich": "HOUR",
    "Täglich": "DAY",
    "Wöchentlich": "WEEK",
    "Monatlich": "MONTH",
    "Jährlich": "YEAR",
}


def employer(content: bytes) -> str:
    """The start page's title: "Acme GmbH - Stellenangebote, Büros und Team"."""
    soup = BeautifulSoup(content, "html.parser")
    name = soup.title.get_text(" ", strip=True).rpartition(" - ")[0] if soup.title else ""
    if not name or not soup.find(id="jobs"):
        raise FeedError("Unexpected Factorial start page")
    return name


def _number(text: str | None) -> str | None:
    return text and text.replace(".", "").replace(",", ".")


def _place(text: str) -> tuple[str, list[Location]]:
    """ "Hybrid (Fulda, Deutschland)", "Belm, Niedersachsen, Deutschland", "Remote"."""
    if match := PLACE.fullmatch(text):
        remote, text = match[1].lower(), match[2] or ""
    else:
        remote = ""
    if not text:
        return remote, []
    *names, country = [part.strip() for part in text.split(",")]
    code = country_in_text(country)
    if not code:
        return remote, [Location(city=text)]
    # "Sachsen, Sachsen, Deutschland" is the state, not the village of that name in Bavaria.
    state = (region_code(names[0]) if names else None) or ""
    if not names or (state.startswith("DE-") and state not in CITY_STATES):
        return remote, [Location(city="", country=country)]
    return remote, [Location(city=names[0], country=code, region=(names[1:] or [None])[0])]


def parse_job(content: bytes, url: str, company: str) -> SourceJob | None:
    """The job on a page; None once it is closed ("Dieses Stellenangebot existiert nicht mehr")."""
    soup = BeautifulSoup(content, "html.parser")
    heading, text = soup.find("h1"), soup.select_one(".styledText")
    if not text and not soup.select_one("a[href*='/apply/']"):
        return None
    # Contract, hours, maybe pay, place (marked by its icon's class), maybe team.
    place = soup.select_one("li:has(> span.self-start)")
    if not heading or not text or not place:
        raise FeedError("Unexpected Factorial job page")
    facts = [
        " ".join(item.get_text(" ").split())
        for item in reversed(place.find_previous_siblings("li"))
    ]
    remote, locations = _place(" ".join(place.get_text(" ").split()))
    pay = next((match for fact in facts if (match := PAY.fullmatch(fact))), None)
    salary = pay and {
        "currency": CURRENCIES[pay[2]],
        "value": {
            "minValue": _number(pay[1]),
            "maxValue": _number(pay[3] or pay[1]),
            "unitText": UNITS[pay[4]],
        },
    }
    return SourceJob(
        source_job_id=url.rpartition("-")[2],
        title=" ".join(heading.get_text(" ").split()),
        company_name=company,
        description=text.decode_contents(),
        canonical_url=url,
        locations=locations,
        employment_hint=" ".join(facts),
        offer_hint=" ".join(facts),
        remote_hint=remote,
        **_salary(salary),
    )


class Factorial:
    async def crawl(self, fetcher: Fetcher, url: str, company: str) -> CrawlResult:
        get = getattr(fetcher, "get_unconditional", fetcher.get)
        company = await parse_html(employer, (await get(url)).content)
        sitemap = (await get(urljoin(url, "/sitemap.xml"))).text
        if "<urlset" not in sitemap:
            raise FeedError("Unexpected Factorial sitemap")
        pages = {number: urljoin(url, path) for path, number in JOB.findall(sitemap)}
        complete = len(pages) <= MAX_JOBS
        jobs = []
        for page in list(pages.values())[:MAX_JOBS]:
            try:
                job = await parse_html(parse_job, (await get(page)).content, page, company)
            except Throttled:
                complete = False
                break  # Keep what was read; the next crawl reads the rest.
            except (httpx.HTTPError, ValueError):
                logger.info("%s: no usable posting at %s", company, page)
                complete = False
                continue
            if job:
                jobs.append(job)
        return CrawlResult(
            jobs, complete=complete, warnings=[] if complete else ["factorial_partial"]
        )
