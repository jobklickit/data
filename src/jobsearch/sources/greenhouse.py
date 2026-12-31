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
            # A board office can be a whole region ("Europe") for a London vacancy.
            advertised = (r.get("location") or {}).get("name") or ""
            names = [part.strip() for part in advertised.split(";") if part.strip()]
            # A work model alone does not supersede the office's country restriction.
            mode = advertised.strip().casefold()
            if not names or mode in {"remote", "hybrid", "on-site", "onsite"}:
                offices = [o.get("location") or o.get("name") for o in r.get("offices") or []]
                names = [office for office in offices if office] or names
            locations = [Location(city=name) for name in dict.fromkeys(names or [""])]
            jobs.append(
                SourceJob(
                    source_job_id=str(r["id"]),
                    title=r["title"],
                    company_name=r.get("company_name") or company,
                    description=r["content"],
                    canonical_url=r["absolute_url"],
                    locations=locations,
                    remote_hint=mode if mode in {"remote", "hybrid"} else "",
                    posted_at=datetime.fromisoformat(r["first_published"].replace("Z", "+00:00"))
                    if r.get("first_published")
                    else None,
                )
            )
        return jobs
