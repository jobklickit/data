"""Extract employer-provided JobPosting data without fetching linked JSON-LD contexts."""

import importlib
import json
import math
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime, time
from decimal import Decimal, InvalidOperation
from urllib.parse import urljoin

from bs4 import BeautifulSoup, Tag

from jobsearch.sources.base import FeedError, Location, SourceJob
from jobsearch.sources.urls import safe_url

try:
    LexborHTMLParser = importlib.import_module("selectolax.lexbor").LexborHTMLParser
except ModuleNotFoundError:  # Only the standalone crawler image installs selectolax.
    LexborHTMLParser = None


# What job plugins suggest for the employer field, left as it was (seen live, Jan 2027:
# "optional" on all 102 ads of one agency). The board's own name says more.
PLACEHOLDER_EMPLOYERS = {"optional", "company", "firma", "musterfirma", "unternehmen"}


@dataclass
class PostingDocument:
    jobs: list[SourceJob] = field(default_factory=list)
    recognized: bool = False
    complete: bool = True
    expired_count: int = 0
    expired_source_ids: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _objects(value):
    stack = [value]
    examined = 0
    while stack:
        current = stack.pop()
        examined += 1
        if examined > 20_000:
            raise FeedError("Structured-data object budget exceeded")
        if isinstance(current, dict):
            yield current
            stack.extend(reversed(list(current.values())))
        elif isinstance(current, list):
            stack.extend(reversed(current))


def _type(value, expected: str) -> bool:
    types = value if isinstance(value, list) else [value]
    return any(isinstance(t, str) and t.rstrip("/").rsplit("/", 1)[-1] == expected for t in types)


def _text(value) -> str:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return str(value)
    return ""


def _many(value) -> list:
    return value if isinstance(value, list) else [value] if value is not None else []


def _single(value) -> str:
    """The text of a value or of a one-item list (["CHF"]); several values stay unknown."""
    return _text(value[0] if isinstance(value, list) and len(value) == 1 else value)


def _tokens(value) -> list[str]:
    return value if isinstance(value, list) else str(value or "").split()


def _resolve(value, references: dict):
    if isinstance(value, dict) and set(value) == {"@id"}:
        return references.get(value["@id"], value)
    return value


def _date(value, *, expires: bool = False) -> datetime | None:
    text = _text(value)
    if not text:
        return None
    if expires and len(text) == 10:
        return datetime.combine(datetime.fromisoformat(text).date(), time.max, UTC)
    result = datetime.fromisoformat(text.replace("Z", "+00:00"))
    return result if result.tzinfo else result.replace(tzinfo=UTC)


def _number(value) -> float | None:
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return number if math.isfinite(number) else None


def _url(value, page_url: str) -> str | None:
    if isinstance(value, dict):
        value = value.get("url") or value.get("@id") or value.get("urlTemplate")
    if not isinstance(value, str) or not value.strip():
        return None
    return safe_url(urljoin(page_url, value.strip()))


def stated_logo(employer: dict, page_url: str, references: dict) -> str | None:
    """The logo a posting states for its employer. An unusable one never costs the posting."""
    logo = _resolve(next(iter(_many(employer.get("logo"))), None), references)
    if isinstance(logo, dict):
        logo = logo.get("url") or logo.get("contentUrl")
    try:
        return _url(logo, page_url)
    except ValueError:
        return None


def _locations(value, references: dict) -> list[Location]:
    locations = []
    for place in _many(value):
        place = _resolve(place, references)
        if not isinstance(place, dict):
            continue
        address = _resolve(place.get("address", place), references)
        if isinstance(address, str):
            # schema.org allows plain text, e.g. "72270 Baiersbronn" or "Murgstr. 21, 72270
            # Baiersbronn": the last part is the place, a leading 4-5 digit code its postal code.
            last = _text(address).rpartition(",")[2].strip()
            code, _, rest = last.partition(" ")
            if code.isdigit() and len(code) in (4, 5) and rest.strip():
                address = {"postalCode": code, "addressLocality": rest.strip()}
            else:
                address = {"addressLocality": last}
        if not isinstance(address, dict):
            continue
        country = address.get("addressCountry", "")
        if isinstance(country, dict):
            country = country.get("name") or country.get("identifier") or ""
        city = _text(address.get("addressLocality"))
        if not city and not _text(country):
            continue
        geo = _resolve(place.get("geo", {}), references)
        geo = geo if isinstance(geo, dict) else {}
        lat, lon = _number(geo.get("latitude")), _number(geo.get("longitude"))
        if lat is None or lon is None or not -90 <= lat <= 90 or not -180 <= lon <= 180:
            lat, lon = None, None
        locations.append(
            Location(
                city=city,
                postal_code=_text(address.get("postalCode")) or None,
                country=_text(country),
                region=_text(address.get("addressRegion")) or None,
                street_address=_text(address.get("streetAddress")) or None,
                lat=lat,
                lon=lon,
                precision="source_coordinate" if lat is not None else "unknown",
            )
        )
    return locations


def _salary(value) -> dict:
    if not isinstance(value, dict):
        return {}
    quantity = value.get("value", value)
    if isinstance(quantity, dict):
        exact = _money(quantity.get("value"))
        low = _money(quantity.get("minValue"))
        high = _money(quantity.get("maxValue"))
        unit = _single(quantity.get("unitText") or value.get("unitText")).upper()
    else:
        exact, low, high = _money(quantity), None, None
        unit = _single(value.get("unitText")).upper()
    low, high = (exact, exact) if exact is not None else (low, high)
    if (low is not None and low < 0) or (high is not None and high < 0):
        return {}
    if low is not None and high is not None and low > high:
        return {}
    if low is None and high is None:
        return {}
    currency = _single(value.get("currency")).upper()
    periods = {"HOUR": "hour", "DAY": "day", "WEEK": "week", "MONTH": "month", "YEAR": "year"}
    return {
        "salary_min": low,
        "salary_max": high,
        "salary_currency": currency if len(currency) == 3 and currency.isalpha() else None,
        "salary_period": periods.get(unit),
    }


def _money(value) -> Decimal | None:
    if isinstance(value, bool):
        return None
    try:
        # Swiss sites group thousands with an apostrophe: "98'000", "1’200’000".
        number = Decimal(re.sub(r"(?<=\d)['’](?=\d{3}(?!\d))", "", str(value)))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return number if number.is_finite() and number != 0 else None


def _identity(node: dict, url: str, fallback: str) -> tuple[str, str]:
    canonical = _url(
        node.get("url") or node.get("mainEntityOfPage") or node.get("@id"), url
    ) or safe_url(fallback)
    identifier = node.get("identifier")
    if isinstance(identifier, dict):
        identifier = identifier.get("value")
    identifier = _text(identifier)
    # Some sites put the employer's URL ("https://x.softgarden.io/#organization") here,
    # identical on every posting; only a non-URL value identifies the job itself.
    if not identifier or len(identifier) > 256 or "@" in identifier or "://" in identifier:
        identifier = canonical
    return identifier, canonical


def _posting(node: dict, url: str, company: str, references: dict, fallback: str) -> SourceJob:
    title, description = _text(node.get("title")), _text(node.get("description"))
    if not title or not description:
        raise FeedError("Incomplete JobPosting")
    identifier, canonical = _identity(node, url, fallback)
    employer = _resolve(node.get("hiringOrganization", {}), references)
    logo = stated_logo(employer, url, references) if isinstance(employer, dict) else None
    # Also plain text, as on every SuccessFactors page ("ZURZACH Care"); not a bare URL or
    # a paragraph about the employer.
    employer = _text(employer.get("name") if isinstance(employer, dict) else employer)
    if "://" in employer or len(employer) > 200 or employer.casefold() in PLACEHOLDER_EMPLOYERS:
        employer = ""
    # Without its own name there is nothing to tie the logo to.
    logo = logo if employer else None
    employment = " ".join(_text(item) for item in _many(node.get("employmentType")))
    remote = " ".join(_text(item) for item in _many(node.get("jobLocationType")))
    if "TELECOMMUTE" in remote.upper():
        remote += " remote"
    locations = _locations(node.get("jobLocation"), references)
    if "TELECOMMUTE" in remote.upper():
        # A remote posting can name a company office outside the allowed hiring area.
        requirements = []
        for area in _many(node.get("applicantLocationRequirements")):
            area = _resolve(area, references)
            name = _text(area.get("name")) if isinstance(area, dict) else _text(area)
            if name.casefold() in {"de", "deu", "germany", "deutschland"}:
                requirements.append(Location(city="Deutschland", country="DE"))
            elif name:
                requirements.append(Location(city=name))
        if requirements:
            locations = requirements
    apply_url = None
    for action in _many(node.get("potentialAction")):
        if isinstance(action, dict) and _type(action.get("@type"), "ApplyAction"):
            apply_url = _url(action.get("target"), url)
    return SourceJob(
        source_job_id=identifier,
        title=title,
        description=description,
        company_name=employer or company,
        canonical_url=canonical,
        apply_url=apply_url,
        locations=locations,
        employment_hint=employment,
        offer_hint=employment,
        remote_hint=remote,
        posted_at=_date(node.get("datePosted")),
        valid_through=_date(node.get("validThrough"), expires=True),
        logo_url=logo,
        **_salary(node.get("baseSalary")),
    )


def _microdata(scope: Tag, depth: int = 0) -> dict:
    if depth >= 32:
        raise FeedError("Microdata nesting budget exceeded")
    result: dict = {"@type": _tokens(scope.get("itemtype"))}
    for element in scope.select("[itemprop]"):
        if element.find_parent(attrs={"itemscope": True}) is not scope:
            continue
        if element.has_attr("itemscope"):
            value = _microdata(element, depth + 1)
        else:
            value = next(
                (
                    element.get(key)
                    for key in ("content", "datetime", "href", "src", "value")
                    if element.has_attr(key)
                ),
                None,
            )
            if value is None:
                value = (
                    element.decode_contents()
                    if "description" in _tokens(element.get("itemprop"))
                    else element.get_text(" ", strip=True)
                )
        for name in _tokens(element.get("itemprop")):
            if name in result:
                result[name] = _many(result[name]) + [value]
            else:
                result[name] = value
    return result


def parse_document(
    content: bytes | str, url: str, company: str, *, now: datetime | None = None
) -> PostingDocument:
    """Invalid records make completeness uncertain; expired jobs are intentionally omitted."""
    if isinstance(content, str):
        content = content.encode()
    return parse_page(content, url, company, now=now)[0]


def parse_page(
    content: bytes, url: str, company: str, *, links: bool = False, now: datetime | None = None
) -> tuple[PostingDocument, list[str]]:
    """Extract navigation links only for non-postings. Never retain a DOM across requests."""
    # Keep the existing microdata walker and encoding detection for legacy HTML.
    # Bound the input to Lexbor's eager CSS result lists on unusually large pages.
    if (
        LexborHTMLParser is not None
        and 0 < len(content) <= 2_097_152
        and b"\x00" not in content
        and not re.search(rb"itemscope|charset\s*=(?!\s*['\"]?utf-?8)", content, re.I)
    ):
        try:
            tree = LexborHTMLParser(content.decode("utf-8-sig"))
        except ValueError:
            pass
        else:
            scripts = tree.css('script[type="application/ld+json"]')[:501]
            canonical = tree.css_first('link[rel="canonical"][href]')
            document = _extract(
                [node.text() for node in scripts],
                canonical.attributes["href"] if canonical is not None else None,
                url,
                company,
                now,
            )
            hrefs = []
            if links and not document.recognized:
                hrefs = [node.attributes["href"] or "" for node in tree.css("a[href]")[:5001]]
            return document, hrefs

    soup = BeautifulSoup(content, "html.parser")
    document = parse_soup(soup, url, company, now=now)
    hrefs = []
    if links and not document.recognized:
        hrefs = [str(a.get("href", "")) for a in soup.find_all("a", href=True, limit=5001)]
    return document, hrefs


def parse_soup(
    soup: BeautifulSoup, url: str, company: str, *, now: datetime | None = None
) -> PostingDocument:
    scripts = soup.find_all("script", attrs={"type": "application/ld+json"}, limit=501)
    canonical = soup.select_one('link[rel="canonical"][href]')
    return _extract(
        [script.string or script.get_text() for script in scripts],
        str(canonical["href"]) if canonical else None,
        url,
        company,
        now,
        soup,
    )


def _extract(
    scripts: list[str],
    canonical: str | None,
    url: str,
    company: str,
    now: datetime | None,
    soup: BeautifulSoup | None = None,
) -> PostingDocument:
    result = PostingDocument()
    objects: list[dict] = []
    if len(scripts) > 500:
        result.complete = False
        result.warnings.append("structured_script_budget")
    for script in scripts[:500]:
        try:
            # strict=False: CMS output often has raw control characters inside strings.
            for node in _objects(json.loads(script, strict=False)):
                objects.append(node)
                if len(objects) >= 20_000:
                    raise FeedError("Structured-data object budget exceeded")
        except (ValueError, TypeError, RecursionError):
            result.complete = False
        if len(objects) >= 20_000:
            result.warnings.append("structured_object_budget")
            break
    references = {
        node["@id"]: node for node in objects if isinstance(node.get("@id"), str) and len(node) > 1
    }
    postings = [node for node in objects if _type(node.get("@type"), "JobPosting")]
    if not postings and soup is not None:
        try:
            scopes = soup.find_all(True, attrs={"itemscope": True, "itemtype": True}, limit=2001)
            if len(scopes) > 2000:
                result.complete = False
                result.warnings.append("structured_record_budget")
            postings = [
                _microdata(scope)
                for scope in scopes[:2000]
                if _type(_tokens(scope.get("itemtype")), "JobPosting")
            ]
        except (ValueError, RecursionError):
            result.complete = False
    if len(postings) > 2000:
        result.complete = False
        result.warnings.append("structured_record_budget")
        postings = postings[:2000]
    result.recognized = bool(postings)
    fallback = url
    if canonical is not None:
        try:
            fallback = _url(canonical, url) or url
        except ValueError:
            result.complete = False
    seen = {}
    now = now or datetime.now(UTC)
    for node in postings:
        try:
            expires = _date(node.get("validThrough"), expires=True)
            if expires is not None and expires < now:
                result.expired_count += 1
                result.expired_source_ids.append(_identity(node, url, fallback)[0])
                continue
            job = _posting(node, url, company, references, fallback)
        except (ValueError, TypeError, OverflowError):
            result.complete = False
            continue
        if job.source_job_id not in seen:
            result.jobs.append(job)
            seen[job.source_job_id] = job
        elif seen[job.source_job_id] != job:
            result.complete = False  # Ambiguous listing identity must never imply full coverage.
    result.expired_source_ids = sorted(set(result.expired_source_ids) - seen.keys())
    # An ordinary navigation page without postings is different from a parse failure.
    if not result.complete:
        result.warnings.append("structured_data_invalid")
    result.complete = result.complete and result.recognized
    if not result.complete:
        result.warnings.append("structured_data_incomplete")
    return result


def parse_job_postings(content: bytes, url: str, company: str) -> list[SourceJob]:
    return parse_document(content, url, company).jobs
