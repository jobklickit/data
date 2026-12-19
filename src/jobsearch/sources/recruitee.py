from datetime import datetime

from jobsearch.sources.base import CrawlResult, FeedError, Fetcher, Location, SourceJob
from jobsearch.sources.schemaorg import _salary


def _date(value) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(str(value).replace(" UTC", "+00:00"))


class Recruitee:
    """`https://{slug}.recruitee.com/api/offers/`: every published offer of the board."""

    async def crawl(self, fetcher: Fetcher, url: str, company: str) -> CrawlResult:
        response = await fetcher.get(url)
        if response.status_code == 304:
            return CrawlResult([], complete=True, unchanged=True)
        return CrawlResult(self.parse(response.json(), company), complete=True)

    @staticmethod
    def parse(data: dict, company: str) -> list[SourceJob]:
        offers = data.get("offers")
        if not isinstance(offers, list):
            raise FeedError("Unexpected Recruitee feed")
        jobs = []
        for offer in offers:
            if offer.get("status", "published") != "published":
                continue
            places = offer.get("locations") or [offer]
            salary = offer.get("salary") or {}
            remote = "remote" if offer.get("remote") else "hybrid" if offer.get("hybrid") else ""
            jobs.append(
                SourceJob(
                    source_job_id=str(offer["id"]),
                    title=offer["title"],
                    company_name=offer.get("company_name") or company,
                    description="\n".join(
                        part
                        for part in (offer.get("description"), offer.get("requirements"))
                        if part
                    ),
                    canonical_url=offer["careers_url"],
                    locations=[
                        Location(
                            city=place.get("city") or "",
                            postal_code=place.get("postal_code") or None,
                            country=place.get("country_code") or "",
                            region=place.get("state") or None,
                        )
                        for place in places
                        if place.get("city") or place.get("country_code")
                    ],
                    employment_hint=offer.get("employment_type_code") or "",
                    offer_hint=" ".join(
                        str(offer.get(key) or "")
                        for key in ("employment_type_code", "experience_code", "category_code")
                    ),
                    remote_hint=remote,
                    posted_at=_date(offer.get("published_at")),
                    valid_through=_date(offer.get("close_at")),
                    **_salary(
                        {
                            "currency": salary.get("currency"),
                            "value": {
                                "minValue": salary.get("min"),
                                "maxValue": salary.get("max"),
                                "unitText": salary.get("period"),
                            },
                        }
                    ),
                )
            )
        return jobs
