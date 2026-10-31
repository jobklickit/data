import asyncio
import json
from pathlib import Path
from types import SimpleNamespace

import httpx

from jobsearch.sources import generic
from jobsearch.sources.generic import Generic

FIXTURES = Path(__file__).parent / "fixtures"
SEED = "https://example.org/karriere"


class RecordedFetcher:
    def __init__(self, pages, known_sources=None):
        self.pages = pages
        self.known_sources = known_sources or {}
        self.calls = []

    async def get(self, url, headers=None):
        raise AssertionError("Multi-resource crawl must bypass stale individual validators")

    async def get_unconditional(self, url, *, same_origin=False):
        assert same_origin
        self.calls.append(url)
        entry = self.pages[url]
        if isinstance(entry, Exception):
            raise entry
        if isinstance(entry, httpx.Response):
            return entry
        status, body = entry if isinstance(entry, tuple) else (200, entry)
        return httpx.Response(status, content=body, request=httpx.Request("GET", url))


def job_body(identifier="42", **changes):
    data = {
        "@type": "JobPosting",
        "identifier": identifier,
        "title": "IT Praktikum",
        "description": "Computer einrichten.",
        "url": SEED + "/jobs/" + identifier,
        **changes,
    }
    return ('<script type="application/ld+json">' + json.dumps(data) + "</script>").encode()


def test_career_links_are_bounded_same_origin_and_do_not_spider_detail_pages(monkeypatch):
    monkeypatch.setattr(
        generic, "settings", lambda: SimpleNamespace(generic_max_pages=50, generic_max_depth=2)
    )
    fetcher = RecordedFetcher(
        {
            SEED: (FIXTURES / "generic/careers.html").read_bytes(),
            SEED + "/jobs/42": job_body() + b'<a href="/karriere/private">Not discovery</a>',
            SEED + "/jobs/99": (404, b"gone"),
        }
    )
    result = asyncio.run(Generic().crawl(fetcher, SEED, "Example"))
    assert len(result.jobs) == 1 and not result.complete and not result.unchanged
    assert fetcher.calls == [SEED, SEED + "/jobs/42", SEED + "/jobs/99"]
    assert result.closed_source_ids == []  # Never close arbitrary unrecognized URLs by inference.


def test_explicit_sitemap_index_follows_submaps_but_only_job_page_urls(monkeypatch):
    monkeypatch.setattr(
        generic, "settings", lambda: SimpleNamespace(generic_max_pages=50, generic_max_depth=2)
    )
    seed = "https://example.org/sitemap.xml"
    fetcher = RecordedFetcher(
        {
            seed: (FIXTURES / "generic/sitemap.xml").read_bytes(),
            SEED + "/jobs.xml": (FIXTURES / "generic/jobs.xml").read_bytes(),
            "https://example.org/products.xml": b"<urlset><url><loc>https://example.org/products/1</loc></url></urlset>",
            SEED + "/jobs/42": job_body(),
        }
    )
    result = asyncio.run(Generic().crawl(fetcher, seed, "Example"))
    assert len(result.jobs) == 1 and not result.complete
    assert len(fetcher.calls) == 4


def test_page_and_depth_budgets_cannot_claim_a_complete_board(monkeypatch):
    monkeypatch.setattr(
        generic, "settings", lambda: SimpleNamespace(generic_max_pages=1, generic_max_depth=2)
    )
    fetcher = RecordedFetcher({SEED: (FIXTURES / "generic/careers.html").read_bytes()})
    result = asyncio.run(Generic().crawl(fetcher, SEED, "Example"))
    assert fetcher.calls == [SEED] and not result.complete
    monkeypatch.setattr(
        generic, "settings", lambda: SimpleNamespace(generic_max_pages=50, generic_max_depth=0)
    )
    fetcher.calls.clear()
    assert not asyncio.run(Generic().crawl(fetcher, SEED, "Example")).complete
    assert fetcher.calls == [SEED]


def test_per_resource_304_and_empty_shell_never_mean_unchanged_complete_board():
    for body in [(304, b""), b'<div id="app"></div>']:
        result = asyncio.run(Generic().crawl(RecordedFetcher({SEED: body}), SEED, "Example"))
        assert not result.complete and not result.unchanged and not result.jobs


def test_existing_source_404_410_and_explicit_expiry_close_only_matching_memberships():
    gone, expired = SEED + "/jobs/gone", SEED + "/jobs/expired"
    fetcher = RecordedFetcher(
        {
            SEED: b"<h1>Karriere</h1>",
            gone: (410, b"gone"),
            expired: job_body("expired", validThrough="2000-01-01"),
        },
        known_sources={gone: "prior-gone-id", expired: "expired"},
    )
    result = asyncio.run(Generic().crawl(fetcher, SEED, "Example"))
    assert result.closed_source_ids == ["expired", "prior-gone-id"]
    assert result.closed_urls == sorted([expired, gone])
    assert not result.complete


def test_transient_failure_or_unrecognized_html_does_not_close_existing_jobs():
    transient, shell = SEED + "/jobs/transient", SEED + "/jobs/shell"
    fetcher = RecordedFetcher(
        {SEED: b"<h1>Karriere</h1>", transient: (503, b"later"), shell: b'<div id="app"></div>'},
        known_sources={transient: "one", shell: "two", "https://other.example.org/jobs/1": "other"},
    )
    result = asyncio.run(Generic().crawl(fetcher, SEED, "Example"))
    assert result.closed_source_ids == [] and not result.complete
    assert "https://other.example.org/jobs/1" not in fetcher.calls


def test_known_memberships_cannot_starve_new_job_discovery(monkeypatch):
    monkeypatch.setattr(
        generic, "settings", lambda: SimpleNamespace(generic_max_pages=3, generic_max_depth=2)
    )
    old = {SEED + f"/jobs/old-{i}": f"old-{i}" for i in range(10)}
    listing = b"".join(f'<a href="{url}">Existing job</a>'.encode() for url in old)
    pages = {
        SEED: listing + b'<a href="/karriere/jobs/new">New job</a>',
        SEED + "/jobs/new": job_body("new"),
    }
    pages.update({url: job_body(identifier) for url, identifier in old.items()})
    fetcher = RecordedFetcher(pages, known_sources=old)
    result = asyncio.run(Generic().crawl(fetcher, SEED, "Example"))
    assert [job.source_job_id for job in result.jobs] == ["new", "old-0"]
    assert len(fetcher.calls) == 3 and not result.complete
    assert "discovery_page_budget" in result.warnings


def test_large_anchor_lists_have_a_separate_bounded_frontier(monkeypatch):
    monkeypatch.setattr(
        generic, "settings", lambda: SimpleNamespace(generic_max_pages=2, generic_max_depth=2)
    )
    body = b"".join(f'<a href="/karriere/jobs/{i}">{i}</a>'.encode() for i in range(5001))
    fetcher = RecordedFetcher({SEED: body, SEED + "/jobs/0": job_body("0")})
    result = asyncio.run(Generic().crawl(fetcher, SEED, "Example"))
    assert len(fetcher.calls) == 2 and not result.complete
    assert "discovery_link_budget" in result.warnings


def test_opaque_child_sitemap_names_are_followed_without_broad_html_crawling(monkeypatch):
    monkeypatch.setattr(
        generic, "settings", lambda: SimpleNamespace(generic_max_pages=4, generic_max_depth=2)
    )
    seed = "https://example.org/sitemap.xml"
    child = "https://example.org/sitemap-1.xml"
    fetcher = RecordedFetcher(
        {
            seed: f"<sitemapindex><sitemap><loc>{child}</loc></sitemap></sitemapindex>".encode(),
            child: (FIXTURES / "generic/jobs.xml").read_bytes(),
            SEED + "/jobs/42": job_body(),
        }
    )
    result = asyncio.run(Generic().crawl(fetcher, seed, "Example"))
    assert len(result.jobs) == 1 and fetcher.calls == [seed, child, SEED + "/jobs/42"]


def test_redirected_fallback_posting_keeps_known_id_even_when_new_url_was_discovered_first():
    old, new = SEED + "/jobs/old", SEED + "/jobs/current"
    body = job_body(identifier="", url=new)
    redirect = httpx.Response(200, content=body, request=httpx.Request("GET", new))
    fetcher = RecordedFetcher(
        {SEED: f'<a href="{new}">Current job</a>'.encode(), new: body, old: redirect},
        known_sources={old: old},
    )
    result = asyncio.run(Generic().crawl(fetcher, SEED, "Example"))
    assert fetcher.calls == [SEED, new, old]
    assert [(job.source_job_id, job.canonical_url) for job in result.jobs] == [(old, new)]
    assert result.closed_source_ids == []


def test_verified_expired_redirect_closes_the_known_source_identity():
    old, new = SEED + "/jobs/old", SEED + "/jobs/current"
    response = httpx.Response(
        200,
        content=job_body(identifier="", url=new, validThrough="2000-01-01"),
        request=httpx.Request("GET", new),
    )
    fetcher = RecordedFetcher({old: response}, known_sources={old: "original-id"})
    result = asyncio.run(Generic().crawl(fetcher, old, "Example"))
    assert result.jobs == [] and not result.complete
    assert set(result.closed_source_ids) == {new, "original-id"}
    assert result.closed_urls == [old]


def test_expired_record_plus_invalid_record_does_not_close_entire_known_generic_page():
    body = job_body("expired", validThrough="2000-01-01") + (
        b'<script type="application/ld+json">'
        b'{"@type":"JobPosting","title":"Missing fields"}</script>'
    )
    result = asyncio.run(
        Generic().crawl(
            RecordedFetcher({SEED: body}, known_sources={SEED: "known"}), SEED, "Example"
        )
    )
    assert result.closed_source_ids == ["expired"]
    assert result.closed_urls == []


def test_json_index_links_are_detail_candidates():
    from jobsearch.sources.generic import _links

    index = (
        b'{"filter": {"city": ["Stuttgart"]}, "results": ['
        b'{"title": "Koch", "city": "Stuttgart",'
        b' "detaillink": "https://www.example.de/de/stellenangebot/1/"},'
        b'{"title": "Fremd", "detaillink": "https://other.example/de/stellenangebot/2/"},'
        b'{"title": "Shop", "detaillink": "https://www.example.de/de/damen/"},'
        b'{"fieldofwork": "Ausbildung / Studium", "detaillink": "/de/stellenangebot/3/"}]}'
    )
    seed = "https://www.example.de/de/joboffers.json"
    assert _links(index, seed, seed) == (
        [
            "https://www.example.de/de/stellenangebot/1/",
            "https://www.example.de/de/stellenangebot/3/",
        ],
        False,
    )


def test_bare_origin_starts_from_robots_sitemaps_and_survives_a_broken_home_page(monkeypatch):
    monkeypatch.setattr(
        generic, "settings", lambda: SimpleNamespace(generic_max_pages=50, generic_max_depth=2)
    )
    root = "https://example.org/"
    sitemap = "https://example.org/jobs-sitemap.xml"

    class RobotsFetcher(RecordedFetcher):
        async def sitemaps(self, url):
            return ["https://elsewhere.org/sitemap.xml", sitemap]

    fetcher = RobotsFetcher(
        {
            sitemap: f"<urlset><url><loc>{SEED}/jobs/42</loc></url></urlset>".encode(),
            SEED + "/jobs/42": job_body(),
            root: (500, b"down"),
        }
    )
    result = asyncio.run(Generic().crawl(fetcher, root, "Example"))
    assert len(result.jobs) == 1
    assert fetcher.calls == [sitemap, root, SEED + "/jobs/42"]


def test_missing_guessed_sitemap_is_not_reported_as_unavailable():
    import asyncio

    import httpx

    from jobsearch.sources.generic import Generic

    class Portal:
        known_sources = {}

        async def sitemaps(self, url):
            return []

        async def get(self, url, headers=None):
            request = httpx.Request("GET", url)
            if url.endswith("/sitemap.xml"):
                raise httpx.HTTPStatusError("x", request=request, response=httpx.Response(404))
            return httpx.Response(200, text="<html><body>Karriere</body></html>", request=request)

    result = asyncio.run(Generic().crawl(Portal(), "https://portal.example.de/", "x"))
    assert "resource_unavailable" not in result.warnings


def test_rexx_detail_pages_count_as_job_links():
    from jobsearch.sources.generic import _candidate

    seed = "https://ihk-rheinhessen-portal.rexx-systems.com/stellenangebote.html"
    detail = (
        "https://ihk-rheinhessen-portal.rexx-systems.com/Teamleiterin-Ausbildung-mwd-de-j76.html"
    )
    assert _candidate(detail, seed, seed) == detail
    assert _candidate("/impressum.html", seed, seed) is None
