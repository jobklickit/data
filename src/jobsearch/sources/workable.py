from datetime import UTC, datetime

from jobsearch.sources.base import CrawlResult, FeedError, Fetcher, Location, SourceJob


class Workable:
    """`https://apply.workable.com/api/v1/widget/accounts/{slug}?details=true`: published jobs."""

    async def crawl(self, fetcher: Fetcher, url: str, company: str) -> CrawlResult:
        response = await fetcher.get(url)
        if response.status_code == 304:
            return CrawlResult([], complete=True, unchanged=True)
        return CrawlResult(self.parse(response.json(), company), complete=True)

    @staticmethod
    def parse(data: dict, company: str) -> list[SourceJob]:
        if not isinstance(data, dict) or not isinstance(data.get("jobs"), list):
            raise FeedError("Unexpected Workable feed")
        company = data.get("name") or company
        jobs = []
        for job in data["jobs"]:
            places = [p for p in job.get("locations") or [job] if not p.get("hidden")]
            published = job.get("published_on") or job.get("created_at")
            jobs.append(
                SourceJob(
                    source_job_id=job["shortcode"],
                    title=job["title"],
                    company_name=company,
                    description=job.get("description") or "",
                    canonical_url=job["url"],
                    apply_url=job.get("application_url"),
                    locations=[
                        Location(
                            city=place["city"],
                            postal_code=place.get("zip_code") or None,
                            country=place.get("countryCode") or place.get("country") or "",
                            region=place.get("region") or place.get("state") or None,
                        )
                        for place in places
                        if place.get("city")
                    ],
                    employment_hint=job.get("employment_type") or "",
                    offer_hint=" ".join(
                        job.get(key) or "" for key in ("employment_type", "experience", "function")
                    ),
                    remote_hint="remote" if job.get("telecommuting") else "",
                    posted_at=datetime.fromisoformat(published).replace(tzinfo=UTC)
                    if published
                    else None,
                )
            )
        return jobs
