import asyncio
import json
import time
from collections import defaultdict
from types import SimpleNamespace

import httpx
import pytest

from jobsearch.config import Settings
from jobsearch.ingestion import crawl, logos
from jobsearch.ingestion.normalize import normalize
from jobsearch.sources.http import PoliteClient
from jobsearch.sources.schemaorg import parse_document

URL = "https://example.org/karriere/jobs/42"
PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 40


def job(employer):
    node = {"@type": "JobPosting", "title": "IT Praktikum", "description": "Computer.", "url": URL}
    graph = [
        {**node, "hiringOrganization": employer},
        {"@type": "ImageObject", "@id": "#logo", "url": "https://cdn.example.org/ref.png"},
    ]
    html = f'<script type="application/ld+json">{json.dumps({"@graph": graph})}</script>'
    document = parse_document(html.encode(), URL, "Registry")
    assert document.complete  # A bad logo never costs the posting.
    return document.jobs[0]


@pytest.mark.parametrize(
    ("logo", "expected"),
    [
        ("/logo.png", "https://example.org/logo.png"),
        ({"@type": "ImageObject", "contentUrl": "https://a.org/l.png"}, "https://a.org/l.png"),
        (["https://a.org/1.png", "https://a.org/2.png"], "https://a.org/1.png"),
        ({"@id": "#logo"}, "https://cdn.example.org/ref.png"),
        ("http://a.org/insecure.png", None),
        ("https://127.0.0.1/logo.png", None),
        ("data:image/png;base64,AAAA", None),
        ("", None),
        (None, None),
    ],
)
def test_reads_only_the_logo_stated_for_the_employer(logo, expected):
    assert job({"name": "Beispiel GmbH", "logo": logo}).logo_url == expected


def test_a_logo_without_its_employers_name_is_not_used():
    assert job({"logo": "https://a.org/logo.png"}).logo_url is None


def test_a_logo_never_changes_the_stored_job():
    # In the snapshot it would mark every job as changed, and re-embed all of them.
    plain, logo = job({"name": "A"}), job({"name": "A", "logo": "https://a.org/logo.png"})
    assert plain == logo and logo.logo_url
    snapshots = [normalize(item, "generic", []).snapshot() for item in (plain, logo)]
    assert snapshots[0] == snapshots[1]


@pytest.mark.parametrize(
    ("data", "expected"),
    [
        (PNG, "image/png"),
        (b"\xff\xd8\xff\xe0", "image/jpeg"),
        (b"RIFF\x00\x00\x00\x00WEBPVP8 ", "image/webp"),
        (b'<?xml version="1.0"?>\n<!-- x --><svg xmlns="a">', "image/svg+xml"),
        (b"<!doctype html><html><body><svg></svg><script>1</script>", None),
        (b"", None),
    ],
)
def test_the_type_comes_from_the_content(data, expected):
    assert logos.image_type(data) == expected


def test_fetch_obeys_robots_and_the_size_limit(monkeypatch):
    async def resolves(url):
        return None

    monkeypatch.setattr("jobsearch.sources.http.resolve", resolves)
    asked = []

    def handle(request):
        asked.append(request.url.path)
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nDisallow: /private")
        return httpx.Response(
            200, content=PNG if request.url.path == "/logo.png" else b"0" * 200_000
        )

    async def run():
        config = Settings(
            crawler_contact_url="https://example.org/contact", crawl_interval_seconds=1
        )
        async with PoliteClient(config, transport=httpx.MockTransport(handle)) as client:
            client.delays = defaultdict(float)
            return [
                await logos.fetch(client, f"https://{host}.example.org/{path}")
                for host, path in (("a", "logo.png"), ("b", "huge.png"), ("c", "private/logo.png"))
            ]

    monkeypatch.setattr(asyncio, "sleep", lambda delay: resolves(""))
    assert asyncio.run(run()) == [PNG, None, None]
    assert "/private/logo.png" not in asked


def test_a_file_of_comments_cannot_hang_the_crawl():
    for filler in (b"<!---->", b"<!-- ", b"<!DOCTYPE svg>", b"<?xml ", b" "):
        started = time.perf_counter()
        assert logos.image_type(filler * (logos.MAX_BYTES // len(filler)) + b"x") is None
        assert time.perf_counter() - started < 1
    assert logos.image_type(b"<!---->" * 1000 + b"<svg>") == "image/svg+xml"


@pytest.mark.parametrize("host", ["any.softgarden.io", "hop.example.org", "robots.example.org"])
def test_a_logo_address_cannot_stop_the_crawl_of_a_shared_platform(monkeypatch, host):
    async def resolves(url):
        return None

    monkeypatch.setattr("jobsearch.sources.http.resolve", resolves)
    asked = []

    def handle(request):
        asked.append(request.url.host)
        robots = request.url.path == "/robots.txt"
        if request.url.host == "any.softgarden.io":
            return httpx.Response(403)
        if robots and host != "robots.example.org":
            return httpx.Response(404)
        return httpx.Response(302, headers={"Location": "https://any.softgarden.io/x.png"})

    async def run():
        config = Settings(crawler_contact_url="https://example.org/contact")
        async with PoliteClient(config, transport=httpx.MockTransport(handle)) as client:
            monkeypatch.setattr(asyncio, "sleep", lambda delay: resolves(""))
            assert await logos.fetch(client, f"https://{host}/logo.png") is None
            return client.blocked

    assert asyncio.run(run()) == set()
    assert "any.softgarden.io" not in asked


def test_a_failing_logo_never_reaches_the_boards_outcome(monkeypatch, caplog):
    async def fetch(fetcher, url):
        raise RuntimeError("unexpected")

    monkeypatch.setattr(logos, "fetch", fetch)
    company = SimpleNamespace(id=1, name="Beispiel")
    asyncio.run(crawl.store_logos(None, {}, company, [("Beispiel", "https://a.org/l.png")]))
    assert "Beispiel: logos not stored" in caplog.text


def test_a_logo_that_never_ends_does_not_hold_up_the_crawl(monkeypatch, caplog):
    async def fetch(fetcher, url):
        await asyncio.Event().wait()

    monkeypatch.setattr(logos, "fetch", fetch)
    monkeypatch.setattr(crawl, "BOARD_LIMIT", 0.01)
    company = SimpleNamespace(id=1, name="Beispiel")
    asyncio.run(crawl.store_logos(None, {}, company, [("Beispiel", "https://a.org/l.png")]))
    assert "Beispiel: logos not stored" in caplog.text
