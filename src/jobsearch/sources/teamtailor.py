from email.utils import parsedate_to_datetime

from defusedxml.ElementTree import fromstring

from jobsearch.sources.base import CrawlResult, FeedError, Fetcher, Location, SourceJob

TT = "{https://teamtailor.com/locations}"
# The feed returns 100 items unless asked for more; a full page may be truncated.
PER_PAGE = 500


class Teamtailor:
    """`https://{slug}.teamtailor.com/jobs.rss?per_page=500`: the career site's public jobs."""

    async def crawl(self, fetcher: Fetcher, url: str, company: str) -> CrawlResult:
        response = await fetcher.get(url)
        if response.status_code == 304:
            return CrawlResult([], complete=True, unchanged=True)
        jobs = self.parse(response.content, company)
        return CrawlResult(jobs, complete=len(jobs) < PER_PAGE)

    @staticmethod
    def parse(content: bytes, company: str) -> list[SourceJob]:
        channel = fromstring(content).find("channel")
        if channel is None:
            raise FeedError("Unexpected Teamtailor feed")
        company = (channel.findtext("title") or "").strip() or company
        jobs = []
        for item in channel.findall("item"):
            remote = item.findtext("remoteStatus", "")
            published = item.findtext("pubDate")
            jobs.append(
                SourceJob(
                    source_job_id=item.findtext("guid", "").strip(),
                    title=item.findtext("title", "").strip(),
                    company_name=company,
                    description=item.findtext("description", ""),
                    canonical_url=item.findtext("link", "").strip(),
                    locations=[
                        Location(
                            city=place.findtext(f"{TT}city", "").strip(),
                            postal_code=place.findtext(f"{TT}zip") or None,
                            country=place.findtext(f"{TT}country", ""),
                        )
                        for place in item.findall(f"{TT}locations/{TT}location")
                        if place.findtext(f"{TT}city", "").strip()
                        or place.findtext(f"{TT}country", "").strip()
                    ],
                    offer_hint=" ".join(
                        item.findtext(f"{TT}{key}") or "" for key in ("department", "role")
                    ),
                    remote_hint="remote" if remote == "fully" else remote,
                    posted_at=parsedate_to_datetime(published) if published else None,
                )
            )
        if any(not job.source_job_id or not job.title for job in jobs):
            raise FeedError("Incomplete Teamtailor item")
        return jobs
