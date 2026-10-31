from datetime import datetime

from jobsearch.sources.base import CrawlResult, FeedError, Fetcher, Location, SourceJob


class Greenhouse:
    async def crawl(self, fetcher: Fetcher, url: str, company: str) -> CrawlResult:
        response = await fetcher.get(url)
        if response.status_code == 304:
            return CrawlResult([], complete=True, unchanged=True)
        return CrawlResult(self.parse(response.json(), company), complete=True)

    @staticmethod
    def parse(data: dict, company: str) -> list[SourceJob]:
        rows = data["jobs"]
        if not isinstance(rows, list) or data.get("meta", {}).get("total", len(rows)) != len(rows):
            raise FeedError("Incomplete Greenhouse board")
        jobs = []
        for r in rows:
            if r.get("internal_job_id", 0) is None:
                continue  # Talent pools are not vacancies.
            if "content" not in r:
                raise FeedError("Greenhouse feed must include content=true")
            offices = r.get("offices", [])
            # Greenhouse sends null office/location names; an empty city is simply unknown.
            locations = [Location(city=o.get("location") or o.get("name") or "") for o in offices]
            if not any(location.city for location in locations):
                locations = [Location(city=(r.get("location") or {}).get("name") or "")]
            jobs.append(
                SourceJob(
                    source_job_id=str(r["id"]),
                    title=r["title"],
                    company_name=r.get("company_name") or company,
                    description=r["content"],
                    canonical_url=r["absolute_url"],
                    locations=locations,
                    posted_at=datetime.fromisoformat(r["first_published"].replace("Z", "+00:00"))
                    if r.get("first_published")
                    else None,
                )
            )
        return jobs
