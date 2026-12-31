from defusedxml.ElementTree import fromstring

from jobsearch.sources.base import CrawlResult, FeedError, Fetcher, Location, SourceJob


class Personio:
    async def crawl(self, fetcher: Fetcher, url: str, company: str) -> CrawlResult:
        response = await fetcher.get(url)
        if response.status_code == 304:
            return CrawlResult([], complete=True, unchanged=True)
        return CrawlResult(self.parse(response.content, url, company), complete=True)

    @staticmethod
    def parse(content: bytes, url: str, company: str) -> list[SourceJob]:
        root = fromstring(content)
        if root.tag != "workzag-jobs":
            raise FeedError("Unexpected Personio feed root")
        jobs = []
        for p in root.findall("position"):
            job_id = p.findtext("id", "").strip()
            title = p.findtext("name", "").strip()
            if not job_id or not title:
                raise FeedError("Incomplete Personio position")
            descriptions = p.findall("jobDescriptions/jobDescription")
            description = "\n".join(
                f"<h2>{d.findtext('name', '')}</h2>\n{d.findtext('value', '')}"
                for d in descriptions
            )
            offices = [p.findtext("office", "")] + [
                e.text or "" for e in p.findall("additionalOffices/office")
            ]
            jobs.append(
                SourceJob(
                    source_job_id=job_id,
                    title=title,
                    company_name=p.findtext("subcompany") or company,
                    description=description,
                    canonical_url=url.split("/xml")[0] + f"/job/{job_id}?language=de",
                    locations=[
                        Location(city=o.strip()) for o in dict.fromkeys(offices) if o.strip()
                    ],
                    employment_hint=p.findtext("schedule", ""),
                    offer_hint=" ".join(
                        p.findtext(k, "")
                        for k in ("employmentType", "seniority", "recruitingCategory")
                    ),
                )
            )
        return jobs
