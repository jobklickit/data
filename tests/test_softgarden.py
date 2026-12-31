import pytest

from jobsearch.sources.softgarden import Softgarden

POSTING = {
    "@type": "JobPosting",
    "title": "ERP Anwendungsentwickler (m/w/d)",
    "url": "https://hoenle.career.softgarden.de/jobs/64228263/ERP-Anwendungsentwickler/",
    "datePosted": "2026-04-20T14:24:00.791+02:00",
    "identifier": {"@type": "PropertyValue", "name": "Hoenle AG", "value": 64228263},
    "description": "<b>Deine Aufgaben</b><ul><li>ERP betreuen</li></ul>",
    "employmentType": "FULL_TIME",
    "hiringOrganization": {"@type": "Organization", "name": "Hoenle AG"},
    "jobLocation": {
        "@type": "Place",
        "address": {
            "@type": "PostalAddress",
            "postalCode": "82205",
            "addressRegion": "Bayern",
            "addressCountry": "Deutschland",
            "addressLocality": "Gilching",
        },
    },
}


def feed(items, count=None):
    return {
        "@type": "DataFeed",
        "numberOfItems": len(items) if count is None else count,
        "dataFeedElement": [{"@type": "DataFeedItem", "item": item} for item in items],
    }


def test_softgarden_feed_maps_jobposting_items():
    url = "https://hoenle.career.softgarden.de/jobs.feed.json"
    [job] = Softgarden.parse(feed([POSTING]), url, "hoenle")
    assert job.source_job_id == "64228263"
    assert job.company_name == "Hoenle AG"
    assert job.canonical_url == POSTING["url"]
    assert (job.locations[0].city, job.locations[0].postal_code) == ("Gilching", "82205")
    assert job.employment_hint == "FULL_TIME"


def test_softgarden_feed_rejects_incomplete_or_unexpected_feeds():
    url = "https://x.career.softgarden.de/jobs.feed.json"
    with pytest.raises(ValueError):
        Softgarden.parse(feed([POSTING], count=2), url, "x")
    with pytest.raises(ValueError):
        Softgarden.parse(feed([{"@type": "Event"}]), url, "x")
    with pytest.raises(ValueError):
        Softgarden.parse({"jobs": []}, url, "x")


class Fetcher:
    def __init__(self, routes):
        self.routes, self.requested, self.known_sources = routes, [], {}

    async def get(self, url, headers=None):
        self.requested.append(url)
        import httpx

        response = httpx.Response(
            self.routes.get(url, 404),
            json=feed([POSTING]) if self.routes.get(url) == 200 else {},
            request=httpx.Request("GET", url),
        )
        response.raise_for_status()
        return response


def test_softgarden_io_tenant_uses_feed_when_published():
    import asyncio

    fetcher = Fetcher({"https://hoenle.career.softgarden.de/jobs.feed.json": 200})
    result = asyncio.run(
        Softgarden().crawl(fetcher, "https://hoenle.softgarden.io/de/vacancies", "x")
    )
    assert result.complete and len(result.jobs) == 1
    assert fetcher.requested == ["https://hoenle.career.softgarden.de/jobs.feed.json"]


def test_softgarden_io_tenant_without_feed_falls_back_to_vacancy_list(monkeypatch):
    import asyncio

    from jobsearch.sources.base import CrawlResult

    calls = []

    async def generic(self, fetcher, url, company):
        calls.append(url)
        return CrawlResult([], complete=False)

    monkeypatch.setattr("jobsearch.sources.generic.Generic.crawl", generic)
    fetcher = Fetcher({"https://old.career.softgarden.de/jobs.feed.json": 400})
    result = asyncio.run(Softgarden().crawl(fetcher, "https://old.softgarden.io/de/vacancies", "x"))
    assert not result.complete
    assert calls == ["https://old.softgarden.io/de/vacancies"]


def test_one_incomplete_posting_does_not_fail_the_whole_feed():
    broken = {**POSTING, "description": "", "url": "https://x.career.softgarden.de/jobs/2/"}
    jobs = Softgarden.parse(feed([POSTING, broken]), "https://x.career.softgarden.de/", "x")
    assert [job.source_job_id for job in jobs] == ["64228263"]


def test_softgarden_io_tenant_ignores_a_namesake_feed_of_another_company(monkeypatch):
    import asyncio

    from jobsearch.sources.base import CrawlResult

    calls = []

    async def generic(self, fetcher, url, company):
        calls.append(url)
        return CrawlResult([], complete=False)

    monkeypatch.setattr("jobsearch.sources.generic.Generic.crawl", generic)
    fetcher = Fetcher({"https://aga.career.softgarden.de/jobs.feed.json": 200})
    asyncio.run(
        Softgarden().crawl(fetcher, "https://aga.softgarden.io/de/vacancies", "AGAPLESION gAG")
    )
    assert calls == ["https://aga.softgarden.io/de/vacancies"]  # feed employer is "Hoenle AG"
    fetcher = Fetcher({"https://hoenle.career.softgarden.de/jobs.feed.json": 200})
    result = asyncio.run(
        Softgarden().crawl(fetcher, "https://hoenle.softgarden.io/de/vacancies", "hoenle")
    )
    assert len(result.jobs) == 1 and len(calls) == 1


def test_feed_item_without_description_is_read_from_its_page():
    import asyncio

    import httpx

    page = (
        '<script type="application/ld+json">{"@type": "JobPosting", "title": "Hydraulik",'
        ' "description": "<p>Montage</p>", "identifier": {"value": 58217682},'
        ' "jobLocation": {"@type": "Place", "address": {"addressLocality": "Berlin"}}}</script>'
    )
    broken = {**POSTING, "description": "", "url": "https://x.career.softgarden.de/jobs/2/"}

    class Feed:
        known_sources = {}

        async def get(self, url, headers=None):
            request = httpx.Request("GET", url)
            if url.endswith("jobs.feed.json"):
                return httpx.Response(200, json=feed([POSTING, broken]), request=request)
            return httpx.Response(200, text=page, request=request)

    result = asyncio.run(
        Softgarden().crawl(Feed(), "https://x.career.softgarden.de/jobs.feed.json", "x")
    )
    assert sorted(job.source_job_id for job in result.jobs) == ["58217682", "64228263"]
    assert result.complete
