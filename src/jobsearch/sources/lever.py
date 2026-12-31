from datetime import UTC, datetime

from jobsearch.sources.base import CrawlResult, FeedError, Fetcher, Location, SourceJob


class Lever:
    """`https://api.lever.co/v0/postings/{slug}?mode=json`: every published posting."""

    async def crawl(self, fetcher: Fetcher, url: str, company: str) -> CrawlResult:
        response = await fetcher.get(url)
        if response.status_code == 304:
            return CrawlResult([], complete=True, unchanged=True)
        return CrawlResult(self.parse(response.json(), company), complete=True)

    @staticmethod
    def parse(data: list, company: str) -> list[SourceJob]:
        if not isinstance(data, list):
            raise FeedError("Unexpected Lever feed")
        jobs = []
        for job in data:
            categories = job.get("categories") or {}
            places = categories.get("allLocations") or [categories.get("location") or ""]
            # The posting's own sections: intro, the titled lists, closing text.
            sections = [job.get("description") or ""]
            sections += [
                f"<h3>{part['text']}</h3><ul>{part['content']}</ul>"
                for part in job.get("lists") or []
            ]
            sections.append(job.get("additional") or "")
            jobs.append(
                SourceJob(
                    source_job_id=job["id"],
                    title=job["text"],
                    company_name=company,
                    description="\n".join(sections),
                    canonical_url=job["hostedUrl"],
                    apply_url=job.get("applyUrl"),
                    # Lever's country is the posting's primary country; it is only
                    # attached when the posting names a single place.
                    locations=[
                        Location(
                            city=place or "",
                            country=(job.get("country") or "") if len(places) == 1 else "",
                        )
                        for place in places
                        if place or (len(places) == 1 and job.get("country"))
                    ],
                    employment_hint=categories.get("commitment") or "",
                    offer_hint=categories.get("commitment") or "",
                    remote_hint="remote" if job.get("workplaceType") == "remote" else "",
                    posted_at=datetime.fromtimestamp(job["createdAt"] / 1000, UTC)
                    if job.get("createdAt")
                    else None,
                )
            )
        return jobs
