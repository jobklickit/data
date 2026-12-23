import re
from datetime import datetime
from urllib.parse import urlsplit

from jobsearch.sources.base import CrawlResult, FeedError, Fetcher, Location, SourceJob


def _date(value) -> datetime | None:
    return datetime.fromisoformat(value.replace("Z", "+00:00")) if value else None


def _names(items) -> str:
    return " ".join(item.get("name", "") for item in items or [] if isinstance(item, dict))


def _employer(opening: dict, url: str) -> str:
    """The company a job states. Without one, the org unit counts only if the site's address
    shares a word with it ("Desitin" on jobs.desitin.de): most units are a department, a town
    ("Bonn" on jobs.dzne.de) or "Global". Otherwise the site itself, as discovery names it."""
    if company := (opening.get("company") or {}).get("name"):
        return company
    host = urlsplit(url).hostname or ""
    unit = (opening.get("orgUnit") or {}).get("name") or ""
    if any(word in host for word in re.findall(r"\w{3,}", unit.casefold())):
        return unit
    return re.sub(r"\.dvinci-(?:easy|hr)\.com$", "", host)


class DVinci:
    """`https://{slug}.dvinci-easy.com/jobPublication/list.json`: the portal's published jobs.

    Only listed fields are read. The feed also carries the responsible recruiter's name,
    e-mail and phone (`jobOpening.responsibleUser`), which must never be ingested.
    """

    async def crawl(self, fetcher: Fetcher, url: str, company: str) -> CrawlResult:
        response = await fetcher.get(url)
        if response.status_code == 304:
            return CrawlResult([], complete=True, unchanged=True)
        return CrawlResult(self.parse(response.json(), company), complete=True)

    @staticmethod
    def parse(data: list, company: str) -> list[SourceJob]:
        if not isinstance(data, list):
            raise FeedError("Unexpected d.vinci feed")
        jobs = []
        for item in data:
            opening = item.get("jobOpening") or {}
            locations = []
            for place in opening.get("locations") or []:
                address = place.get("address") or {}
                country = (address.get("country") or place.get("country") or {}).get("isoA2", "")
                locations.append(
                    Location(
                        city=address.get("city") or place.get("name") or "",
                        postal_code=address.get("zipCode") or None,
                        country=country,
                    )
                )
            jobs.append(
                SourceJob(
                    source_job_id=str(item["id"]),
                    title=item["position"],
                    company_name=_employer(opening, item["jobPublicationURL"]) or company,
                    description="\n".join(
                        item.get(key) or ""
                        for key in ("introduction", "tasks", "profile", "weOffer", "closingText")
                    ),
                    canonical_url=item["jobPublicationURL"],
                    locations=[
                        location for location in locations if location.city or location.country
                    ],
                    employment_hint=_names(opening.get("workingTimes")),
                    offer_hint=" ".join(
                        (_names(opening.get("targetGroups")), _names(opening.get("categories")))
                    ),
                    posted_at=_date(item.get("startDate")),
                    valid_through=_date(item.get("endDate")),
                )
            )
        return jobs
