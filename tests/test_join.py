import asyncio
import json

import httpx
import pytest

from jobsearch.sources.commoncrawl import boards
from jobsearch.sources.join import Join, employer_logo, listing


def page(items, page_count, key="initialState"):
    data = {"props": {"pageProps": {key: {"jobs": {
        "items": items, "pagination": {"page": 1, "pageCount": page_count}}}}}}  # fmt: skip
    return (
        f'<script id="__NEXT_DATA__" type="application/json">{json.dumps(data)}</script>'.encode()
    )


def posting(title):
    return (
        '<script type="application/ld+json">{"@type": "JobPosting", "title": "' + title + '",'
        ' "description": "<p>Aufgaben</p>",'
        ' "jobLocation": {"@type": "Place", "address": {"addressLocality": "Tübingen"}}}</script>'
    )


def test_listing_reads_both_next_state_locations():
    items = [{"id": 1, "idParam": "1-a"}]
    assert listing(page(items, 3)) == (items, 3)
    assert listing(page(items, 1, key="pageData")) == (items, 1)
    # The newer rendering, as served for join.com/companies/davita on 2026-11-30.
    island = {"pageData": {"jobs": {"items": items, "pagination": {"pageCount": 11}}}}
    html = f'<script type="application/json" id="island-page-data">{json.dumps(island)}</script>'
    assert listing(html.encode()) == (items, 11)
    with pytest.raises(ValueError):
        listing(b"<html></html>")


def test_join_company_pages_and_job_pages_become_postings():
    base = "https://join.com/companies/pulvermueller"
    routes = {
        base: page([{"id": 16772818, "idParam": "16772818-anlagenmechaniker"}], 2),
        base + "?page=2": page([{"id": 16756930, "idParam": "16756930-kundendienst"}], 2),
        # JOIN redirects re-posted jobs to a new id; the listing id stays the source id.
        base + "/16772818-anlagenmechaniker": (
            base + "/16879449-anlagenmechaniker",
            "Anlagenmechaniker",
        ),
        base + "/16756930-kundendienst": (base + "/16756930-kundendienst", "Kundendienstmonteur"),
    }

    class Fetcher:
        async def get(self, url, headers=None):
            value = routes[url]
            if isinstance(value, tuple):
                final, title = value
                return httpx.Response(200, text=posting(title), request=httpx.Request("GET", final))
            return httpx.Response(200, content=value, request=httpx.Request("GET", url))

    result = asyncio.run(Join().crawl(Fetcher(), base, "Pulvermüller"))
    assert result.complete
    assert [(j.source_job_id, j.title, j.canonical_url) for j in result.jobs] == [
        ("16772818", "Anlagenmechaniker", base + "/16879449-anlagenmechaniker"),
        ("16756930", "Kundendienstmonteur", base + "/16756930-kundendienst"),
    ]
    assert result.jobs[0].locations[0].city == "Tübingen"


def test_discovery_registers_join_companies():
    found = boards(
        [
            "com,join)/companies/pulvermueller 2026 {}",
            "com,join)/companies/pulvermueller/16772818-anlagenmechaniker 2026 {}",
            "com,join)/companies/sitemap.xml 2026 {}",
        ]
    )
    assert [(b.ats_type, b.board_url) for b in found] == [
        ("join", "https://join.com/companies/pulvermueller")
    ]


# As served for join.com/companies/jobbusters on 2026-12-23.
ORGANIZATION = (
    '<script type="application/ld+json" id="organization" nonce="x">{"@type": "Organization",'
    ' "name": "Test® GmbH", "logo": "https://cdn.join.com/m.png"}</script>'
).encode()


@pytest.mark.parametrize(
    "record", ["{broken", "[]", '{"name": null, "logo": "https://a.org/l.png"}', '{"name": "A"}']
)
def test_an_unusable_logo_record_never_costs_the_board(record):
    html = f'<script type="application/ld+json" id="organization">{record}</script>'.encode()
    assert employer_logo(html, "https://join.com/companies/test") == {}
    assert employer_logo(b"<html></html>", "https://join.com/companies/test") == {}


def test_join_reuses_only_identical_entries_and_still_reads_every_listing_page():
    base = "https://join.com/companies/test"
    items = [{"id": n, "idParam": f"{n}-job", "title": "Dev"} for n in (1, 2)]
    calls = []

    class Fetcher:
        async def get(self, url, headers=None):
            raise AssertionError("Validators cannot restore page bodies")

        async def get_unconditional(self, url):
            calls.append(url)
            if url == base:
                body = ORGANIZATION + page(items[:1], 2)
            elif url == base + "?page=2":
                body = page(items[1:], 2)
            else:
                body = posting("Dev").encode()
            return httpx.Response(200, content=body, request=httpx.Request("GET", url))

    first = asyncio.run(Join().crawl(Fetcher(), base, "Test"))
    assert first.complete and len(first.jobs) == 2
    calls.clear()
    items[1]["title"] = "New"
    second = asyncio.run(Join(first.listing_hashes).crawl(Fetcher(), base, "Test"))
    assert second.complete and second.reused_source_ids == {"1"}
    assert [job.source_job_id for job in second.jobs] == ["2"]
    assert calls == [base, base + "?page=2", base + "/2-job"]
    # The company page states the logo, so a board of unchanged ads has one too.
    assert second.logos == {"Test® GmbH": "https://cdn.join.com/m.png"}
    items[1] = items[0]
    assert not asyncio.run(Join(first.listing_hashes).crawl(Fetcher(), base, "Test")).complete
