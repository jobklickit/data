import asyncio
import gzip
import socket
import zlib
from pathlib import Path

import httpx
import pytest

from jobsearch.config import Settings
from jobsearch.sources.greenhouse import Greenhouse
from jobsearch.sources.http import CrawlDenied, PoliteClient, RobotsDisallowed, TenantGone
from jobsearch.sources.robots import RobotsPolicy


@pytest.fixture
def no_network(monkeypatch):
    sleeps = []

    async def sleep(delay):
        sleeps.append(delay)

    monkeypatch.setattr("jobsearch.sources.http.public_host", lambda url: None)
    monkeypatch.setattr("jobsearch.sources.http.asyncio.sleep", sleep)
    monkeypatch.setattr("jobsearch.sources.http.random.random", lambda: 0.25)
    return sleeps


def config(**overrides):
    return Settings(_env_file=None, crawler_contact_url="https://example.org/about", **overrides)


def test_wikidata_specific_formatted_entity_allowance_beats_special_page_denial():
    # Relevant rules recorded from https://www.wikidata.org/robots.txt on 2026-10-24.
    rules = """User-agent: *
Disallow: /w/
Disallow: /wiki/Special:
Disallow: /wiki/Special%3A
Disallow: /wiki/Special:EntityData/
Allow: /wiki/Special:EntityData/*.
"""
    policy = RobotsPolicy(rules)
    assert policy.can_fetch(
        "OffeneJobsuche", "https://www.wikidata.org/wiki/Special:EntityData/Q64.json"
    )
    assert not policy.can_fetch(
        "OffeneJobsuche", "https://www.wikidata.org/wiki/Special:EntityData/Q64"
    )
    assert not policy.can_fetch(
        "OffeneJobsuche", "https://www.wikidata.org/w/api.php?action=wbgetentities"
    )
    assert not RobotsPolicy("User-agent: *\nDisallow: /sparql").can_fetch(
        "OffeneJobsuche", "https://query.wikidata.org/sparql?query=anything"
    )


def test_most_specific_agent_and_merged_matching_groups():
    policy = RobotsPolicy("""User-agent: *
Disallow: /
User-agent: Example
Disallow: /less-specific
User-agent: ExampleBot
Disallow: /private
Crawl-delay: 3
User-agent: examplebot
Allow: /private/public
Disallow: /other
Crawl-delay: 4
""")
    assert policy.can_fetch("ExampleBot/1.0", "https://example.org/less-specific")
    assert not policy.can_fetch("ExampleBot/1.0", "https://example.org/private/a")
    assert policy.can_fetch("ExampleBot/1.0", "https://example.org/private/public/a")
    assert not policy.can_fetch("ExampleBot/1.0", "https://example.org/other")
    assert not policy.can_fetch("Unrelated", "https://example.org/anything")
    assert policy.crawl_delay("ExampleBot/1.0") == 4


def test_rules_are_case_sensitive_with_allow_winning_equal_specificity():
    policy = RobotsPolicy("""User-agent: *
Allow: /same
Disallow: /same
Disallow: /Private
""")
    assert policy.can_fetch("Bot", "https://example.org/same")
    assert not policy.can_fetch("Bot", "https://example.org/Private/x")
    assert policy.can_fetch("Bot", "https://example.org/private/x")


def test_wildcards_terminal_anchor_and_query_string_matching():
    policy = RobotsPolicy("""User-agent: *
Disallow: /download/*.pdf$
Disallow: /search?secret=*
Allow: /search?secret=public$
""")
    assert not policy.can_fetch("Bot", "https://example.org/download/sub/a.pdf")
    assert policy.can_fetch("Bot", "https://example.org/download/a.pdf?version=1")
    assert not policy.can_fetch("Bot", "https://example.org/search?secret=private")
    assert policy.can_fetch("Bot", "https://example.org/search?secret=public")
    assert not policy.can_fetch("Bot", "https://example.org/search?secret=public&extra=1")


def test_percent_encoded_unreserved_utf8_and_reserved_characters():
    policy = RobotsPolicy("""User-agent: *
Disallow: /foo/bar
Disallow: /café
Disallow: /literal%2Fslash
""")
    assert not policy.can_fetch("Bot", "https://example.org/foo/%62%61%72")
    assert not policy.can_fetch("Bot", "https://example.org/caf%C3%A9")
    assert not policy.can_fetch("Bot", "https://example.org/literal%2fslash")
    assert policy.can_fetch("Bot", "https://example.org/literal/slash")


def test_bom_comments_empty_disallow_and_multiple_agent_lines():
    policy = RobotsPolicy(
        "\ufeffUser-agent: Alpha\nUser-agent: Beta\nDisallow: /secret # note\n"
        "User-agent: *\nDisallow:\nCrawl-delay: NaN\n"
    )
    assert not policy.can_fetch("Alpha", "https://example.org/secret")
    assert not policy.can_fetch("Beta", "https://example.org/secret")
    assert policy.can_fetch("Other", "https://example.org/secret")
    assert policy.can_fetch("Alpha", "https://example.org/robots.txt")
    assert policy.crawl_delay("Other") is None


def test_hosts_spread_over_clients_while_a_site_keeps_its_cookies(no_network):
    # One client for all hosts made httpx scan every cookie and idle connection per request.
    cookies = []

    def handle(request):
        cookies.append((request.url.host, request.headers.get("Cookie")))
        return httpx.Response(200, text="", headers={"Set-Cookie": "session=1; path=/"})

    async def run():
        async with PoliteClient(config(), transport=httpx.MockTransport(handle)) as client:
            for host in ("a.example.org", "a.example.org", "b.example.org"):
                await client._request(f"https://{host}/jobs", {})
            assert client.client_for("https://firma.de/") is client.client_for(
                "https://www.firma.de/karriere"
            )
            return {id(client.client_for(f"https://firma-{i}.de/")) for i in range(640)}

    assert len(asyncio.run(run())) > 32
    assert cookies == [
        ("a.example.org", None),
        ("a.example.org", "session=1"),
        ("b.example.org", None),
    ]


def test_robots_403_fails_closed_before_listing_request(no_network):
    paths = []

    def handle(request):
        paths.append(request.url.path)
        return httpx.Response(403)

    async def run():
        async with PoliteClient(config(), transport=httpx.MockTransport(handle)) as client:
            await client.get("https://example.org/jobs")

    with pytest.raises(CrawlDenied, match="Robots unavailable"):
        asyncio.run(run())
    assert paths == ["/robots.txt"]


def test_robots_disallow_prevents_listing_request(no_network):
    paths = []

    def handle(request):
        paths.append(request.url.path)
        return httpx.Response(200, text="User-agent: *\nDisallow: /jobs")

    async def run():
        async with PoliteClient(config(), transport=httpx.MockTransport(handle)) as client:
            await client.get("https://example.org/jobs")

    with pytest.raises(CrawlDenied, match="disallows"):
        asyncio.run(run())
    assert paths == ["/robots.txt"]


def test_commercial_redirect_is_rejected_without_following_it(no_network):
    requests = []

    def handle(request):
        requests.append(str(request.url))
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nAllow: /")
        return httpx.Response(302, headers={"Location": "https://www.stepstone.de/job/1"})

    async def run():
        async with PoliteClient(config(), transport=httpx.MockTransport(handle)) as client:
            await client.get("https://example.org/jobs")

    with pytest.raises(ValueError, match="Commercial"):
        asyncio.run(run())
    assert requests == ["https://example.org/robots.txt", "https://example.org/jobs"]


def test_response_byte_budget_is_enforced(no_network):
    def handle(request):
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nAllow: /")
        return httpx.Response(200, content=b"a" * 1025)

    async def run():
        async with PoliteClient(
            config(crawl_max_bytes=1024), transport=httpx.MockTransport(handle)
        ) as client:
            await client.get("https://example.org/jobs")

    with pytest.raises(CrawlDenied, match="byte budget"):
        asyncio.run(run())


@pytest.mark.parametrize("encoding,compress", [("gzip", gzip.compress), ("deflate", zlib.compress)])
def test_compressed_robots_and_greenhouse_feed_are_decoded_once(no_network, encoding, compress):
    fixture = (Path(__file__).parent / "fixtures" / "greenhouse.json").read_bytes()

    class CompressedStream(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield self.content

        def __init__(self, content):
            self.content = compress(content)

    def handle(request):
        body = b"User-agent: *\nAllow: /" if request.url.path == "/robots.txt" else fixture
        stream = CompressedStream(body)
        return httpx.Response(
            200,
            stream=stream,
            headers={
                "Content-Encoding": encoding,
                "Content-Length": str(len(stream.content)),
                "ETag": '"compressed-feed"',
                "Last-Modified": "Fri, 23 Oct 2026 10:00:00 GMT",
            },
        )

    async def run():
        async with PoliteClient(config(), transport=httpx.MockTransport(handle)) as client:
            result = await Greenhouse().crawl(client, "https://example.org/jobs", "Beispiel")
            assert result.complete and len(result.jobs) == 2
            assert client.pending_validators["https://example.org/jobs"] == {
                "etag": '"compressed-feed"',
                "last_modified": "Fri, 23 Oct 2026 10:00:00 GMT",
            }

    asyncio.run(run())


def test_429_uses_exponential_backoff_then_honors_retry_after(no_network):
    statuses = iter([429, 429, 429, 200])

    def handle(request):
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nAllow: /")
        code = next(statuses)
        return httpx.Response(
            code,
            headers={"Retry-After": "7"}
            if code == 429 and len([x for x in no_network if x in (1.25, 2.25)]) >= 2
            else {},
        )

    async def run():
        async with PoliteClient(config(), transport=httpx.MockTransport(handle)) as client:
            return await client.get("https://example.org/jobs")

    assert asyncio.run(run()).status_code == 200
    assert 1.25 in no_network
    assert 2.25 in no_network
    assert 7 in no_network


def test_a_dropped_connection_is_asked_once_more_then_given_up(no_network):
    asked = []

    def response(request):
        asked.append(request.url.path)
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="")
        if request.url.path == "/down" or asked.count(request.url.path) == 1:
            raise httpx.RemoteProtocolError("Server disconnected without sending a response.")
        return httpx.Response(200, text="ok")

    async def crawl():
        async with PoliteClient(config(), transport=httpx.MockTransport(response)) as client:
            assert (await client.get("https://jobs.example.com/reused")).text == "ok"
            assert max(no_network) > 0  # The second try keeps the pause between requests.
            with pytest.raises(httpx.RemoteProtocolError):
                await client.get("https://jobs.example.com/down")

    asyncio.run(crawl())
    assert asked == ["/robots.txt", "/reused", "/reused", "/down", "/down"]


def test_conditional_304_preserves_membership_semantics(no_network):
    seen_headers = []

    class Validators:
        def load(self, url):
            return {"If-None-Match": '"recorded-etag"'}

    def handle(request):
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nAllow: /")
        seen_headers.append(dict(request.headers))
        return httpx.Response(304)

    async def run():
        async with PoliteClient(
            config(), validators=Validators(), transport=httpx.MockTransport(handle)
        ) as client:
            response = await client.get("https://example.org/jobs")
            assert client.pending_validators == {}
            return response

    assert asyncio.run(run()).status_code == 304
    assert seen_headers[0]["if-none-match"] == '"recorded-etag"'


def test_multipage_sources_fetch_bodies_without_stored_conditional_headers(no_network):
    class Validators:
        def load(self, url):
            raise AssertionError(
                "Multi-page sources must not reuse validators without cached bodies"
            )

    def handle(request):
        assert "if-none-match" not in request.headers
        assert "if-modified-since" not in request.headers
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nAllow: /")
        return httpx.Response(200, text="Fresh body", headers={"ETag": '"new"'})

    async def run():
        async with PoliteClient(
            config(), validators=Validators(), transport=httpx.MockTransport(handle)
        ) as client:
            response = await client.get_unconditional("https://example.org/jobs", same_origin=True)
            assert response.text == "Fresh body"

    asyncio.run(run())


def test_same_origin_discovery_rejects_redirect_before_contacting_another_origin(no_network):
    requests = []

    def handle(request):
        requests.append(str(request.url))
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nAllow: /")
        return httpx.Response(302, headers={"Location": "https://other.example.org/jobs"})

    async def run():
        async with PoliteClient(config(), transport=httpx.MockTransport(handle)) as client:
            with pytest.raises(CrawlDenied, match="configured source origin"):
                await client.get_unconditional("https://example.org/jobs", same_origin=True)

    asyncio.run(run())
    assert requests == ["https://example.org/robots.txt", "https://example.org/jobs"]


def test_redirect_credentials_not_forwarded_and_new_host_robots_are_checked(no_network):
    requests = []

    def handle(request):
        requests.append((str(request.url), request.headers.get("X-API-Key")))
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nAllow: /")
        if request.url.host == "example.org":
            return httpx.Response(302, headers={"Location": "https://other.example.org/jobs"})
        return httpx.Response(200, json={"jobs": []})

    async def run():
        async with PoliteClient(config(), transport=httpx.MockTransport(handle)) as client:
            return await client.get("https://example.org/jobs", {"X-API-Key": "test-public-key"})

    assert asyncio.run(run()).status_code == 200
    assert requests == [
        ("https://example.org/robots.txt", None),
        ("https://example.org/jobs", "test-public-key"),
        ("https://other.example.org/robots.txt", None),
        ("https://other.example.org/jobs", None),
    ]


def test_crawl_delay_is_honored(no_network):
    def handle(request):
        return httpx.Response(200, text="User-agent: *\nAllow: /\nCrawl-delay: 9")

    async def run():
        async with PoliteClient(config(), transport=httpx.MockTransport(handle)) as client:
            await client.get("https://example.org/jobs")
            await client.get("https://example.org/jobs2")

    asyncio.run(run())
    assert no_network[1] > 8  # First listing request already honors the robots delay.
    assert any(delay > 8 for delay in no_network)


def test_a_crawl_delay_longer_than_a_crawl_waits_ends_the_board_at_once(no_network):
    # jobs.lindt.ch asked for a day, careers.ostem.org for an hour: no crawl ended (Dec 2026).
    from jobsearch.sources.http import Throttled

    asked = []

    def handle(request):
        asked.append(str(request.url))
        if request.url.host in ("a.example.org", "b.example.org"):
            return httpx.Response(302, headers={"Location": "https://day.softgarden.io/robots.txt"})
        slow = "day" in request.url.host
        return httpx.Response(200, text=f"User-agent: *\nCrawl-delay: {86400 if slow else 60}")

    async def run():
        async with PoliteClient(config(), transport=httpx.MockTransport(handle)) as client:
            for request in (client.get, client.get_unconditional, client.sitemaps):
                with pytest.raises(Throttled, match="86400 s"):
                    await request("https://day.softgarden.io/jobs")
            # Neither a minute's delay nor another tenant of the platform is refused.
            await client.get("https://other.softgarden.io/jobs")
            # A redirect to the refused robots.txt does not bring its delay back.
            for host in ("a", "b"):
                with pytest.raises(Throttled):
                    await client.get(f"https://{host}.example.org/jobs")
            await client.get("https://other.softgarden.io/jobs")
            del asked[3:]

    asyncio.run(run())
    assert asked == [
        "https://day.softgarden.io/robots.txt",
        "https://other.softgarden.io/robots.txt",
        "https://other.softgarden.io/jobs",
    ]
    assert max(no_network) <= 60


def test_robots_redirect_is_followed_and_its_policy_applies(no_network):
    requests = []

    def handler(request):
        requests.append(str(request.url))
        if request.url.host == "old.example.org" and request.url.path == "/robots.txt":
            return httpx.Response(301, headers={"Location": "https://new.example.org/robots.txt"})
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nDisallow: /private")
        return httpx.Response(200, json={"jobs": []})

    async def run():
        async with PoliteClient(config(), transport=httpx.MockTransport(handler)) as client:
            await client.get("https://old.example.org/jobs")
            with pytest.raises(CrawlDenied):
                await client.get("https://old.example.org/private")

    asyncio.run(run())
    assert requests == [
        "https://old.example.org/robots.txt",
        "https://new.example.org/robots.txt",
        "https://old.example.org/jobs",
    ]


def test_robots_sitemap_records_are_global():
    from jobsearch.sources.robots import RobotsPolicy

    policy = RobotsPolicy(
        "Sitemap: https://a.de/s.xml\nUser-agent: *\nDisallow: /x\nSitemap: https://a.de/t.xml"
    )
    assert policy.sitemaps == ["https://a.de/s.xml", "https://a.de/t.xml"]


def test_describe_names_status_and_url_without_query():
    from jobsearch.sources.base import FeedError
    from jobsearch.sources.http import describe

    request = httpx.Request("GET", "https://jobs.example.de/stellen/1?token=secret&mail=a@b.de")
    error = httpx.HTTPStatusError("x", request=request, response=httpx.Response(403))
    assert describe(error) == "HTTP 403 https://jobs.example.de/stellen/1"
    assert describe(httpx.ConnectTimeout("x", request=request)) == (
        "ConnectTimeout https://jobs.example.de/stellen/1"
    )
    assert describe(CrawlDenied("robots.txt disallows https://a.de/x")) == (
        "CrawlDenied: robots.txt disallows https://a.de/x"
    )
    assert describe(KeyError("secret body")) == "KeyError"
    # Parsing errors quote feed values; only our own FeedError messages are logged.
    assert describe(ValueError("Invalid isoformat string: 'secret'")) == "ValueError"
    assert describe(FeedError("Unexpected Workable feed")) == (
        "FeedError: Unexpected Workable feed"
    )


def test_softgarden_io_tenants_share_one_request_slot():
    from jobsearch.sources.http import politeness_slot

    assert politeness_slot("https://dkrz.softgarden.io") == "https://softgarden.io"
    assert politeness_slot("https://aga.softgarden.io") == "https://softgarden.io"
    assert (
        politeness_slot("https://dkrz.career.softgarden.de") == "https://dkrz.career.softgarden.de"
    )
    assert politeness_slot("https://x.jobs.personio.de") == "https://x.jobs.personio.de"


def test_second_softgarden_tenant_waits_for_the_shared_interval(no_network):
    def handler(request):
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nAllow: /")
        return httpx.Response(200, json={})

    async def run():
        async with PoliteClient(config(), transport=httpx.MockTransport(handler)) as client:
            await client.get("https://a.softgarden.io/de/vacancies")
            await client.get("https://b.softgarden.io/de/vacancies")

    asyncio.run(run())
    # a: robots, page; b: robots, page. Every request after the first waits ~2 s,
    # also across tenants; separate origins would not wait before b's robots.txt.
    assert len([delay for delay in no_network if delay > 1]) == 3


def test_platform_403_stops_all_its_tenants_for_the_crawl(no_network):
    hits = []

    def handler(request):
        hits.append(str(request.url))
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nAllow: /")
        return httpx.Response(403)

    async def run():
        async with PoliteClient(config(), transport=httpx.MockTransport(handler)) as client:
            with pytest.raises(httpx.HTTPStatusError):
                await client.get("https://a.softgarden.io/de/vacancies")
            with pytest.raises(CrawlDenied):
                await client.get("https://b.softgarden.io/de/vacancies")
            # A 403 from a single origin does not block other origins.
            with pytest.raises(httpx.HTTPStatusError):
                await client.get("https://c.recruitee.com/api/offers/")

    asyncio.run(run())
    assert not any("b.softgarden.io" in url for url in hits)


def test_a_site_that_only_redirects_to_www_is_read_there_under_its_rules(no_network):
    # currenta.de sends every address, robots.txt included, to www.currenta.de/ (Dec 2026).
    requests = []

    def handle(request):
        requests.append(str(request.url))
        if not request.url.host.startswith("www."):
            home = f"http://www.{request.url.host}/"  # http: as many such sites do
            return httpx.Response(301, headers={"Location": home})
        if request.url.path == "/robots.txt" and request.url.host != "www.closed.example":
            rules = "User-agent: *\nDisallow: /private\nSitemap: https://www.a.example/jobs.xml"
            return httpx.Response(200, text=rules)
        return httpx.Response(200, html="<html>page</html>")

    async def run():
        async with PoliteClient(config(), transport=httpx.MockTransport(handle)) as client:
            page = await client.get_unconditional("https://a.example/jobs?x=1", same_origin=True)
            assert str(page.url) == "https://www.a.example/jobs?x=1"
            assert await client.sitemaps("https://a.example/") == ["https://www.a.example/jobs.xml"]
            with pytest.raises(RobotsDisallowed):
                await client.get("https://a.example/private")
            with pytest.raises(CrawlDenied, match="Robots unavailable"):
                await client.get("https://closed.example/jobs")

    asyncio.run(run())
    assert requests.count("https://a.example/robots.txt") == 1
    assert not any("private" in url or url.startswith("http:") for url in requests)


def test_a_redirect_through_http_is_followed_over_https(no_network):
    requests = []
    targets = {
        "/jobs": "http://example.org:80/stellen",
        "/private": "http://127.0.0.1/",
        "/loop": "http://example.org/loop",
        "/nowhere": None,
    }

    def handle(request):
        requests.append(str(request.url))
        if request.url.path in targets:
            target = targets[request.url.path]
            return httpx.Response(301, headers={"Location": target} if target else {})
        return httpx.Response(200, text="")

    async def run():
        async with PoliteClient(config(), transport=httpx.MockTransport(handle)) as client:
            page = await client.get("https://example.org/jobs")
            assert str(page.url) == "https://example.org/stellen"
            with pytest.raises(ValueError, match="Private address"):
                await client.get("https://example.org/private")
            for path in ("/loop", "/nowhere"):
                with pytest.raises(CrawlDenied, match="Too many redirects"):
                    await client.get("https://example.org" + path)

    asyncio.run(run())
    assert all(url.startswith("https://example.org/") for url in requests)


def test_a_post_asks_robots_first_and_is_repeated_whole(no_network):
    requests = []

    def handle(request):
        requests.append((request.method, request.url.path, request.content))
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nDisallow: /private")
        return httpx.Response(429 if len(requests) == 2 else 200, json={})

    async def run():
        async with PoliteClient(config(), transport=httpx.MockTransport(handle)) as client:
            await client.post_json("https://example.org/list", {"offset": 20})
            with pytest.raises(RobotsDisallowed):
                await client.post_json("https://example.org/private", {})

    asyncio.run(run())
    asked = ("POST", "/list", b'{"offset":20}')
    assert requests == [("GET", "/robots.txt", b""), asked, asked]


def test_robots_redirect_to_the_vendor_marks_a_tenant_gone(no_network):
    def handler(request):
        if request.url.host == "recruitee.com":
            return httpx.Response(200, html="<html>Recruitee</html>")
        if request.url.host == "own.example":
            return httpx.Response(200, html="<html>home</html>")
        target = (
            "https://recruitee.com/"
            if request.url.host == "dead.recruitee.com"
            else "https://own.example/"
        )
        return httpx.Response(301, headers={"Location": target})

    async def run():
        async with PoliteClient(config(), transport=httpx.MockTransport(handler)) as client:
            with pytest.raises(TenantGone):
                await client.get("https://dead.recruitee.com/api/offers/")
            # A custom domain without a robots file is unavailable, not gone.
            with pytest.raises(CrawlDenied) as denied:
                await client.get("https://moved.recruitee.com/api/offers/")
            assert not isinstance(denied.value, TenantGone)

    asyncio.run(run())


def test_a_host_without_dns_is_gone_but_a_resolving_move_is_denied(no_network, monkeypatch):
    def public_host(url):
        if "dead" in url:
            raise socket.gaierror(socket.EAI_NONAME, "nodename nor servname provided")

    def handler(request):
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nAllow: /")
        target = (
            "https://dead.example.net/jobs"
            if "rexx" in request.url.host
            else "https://new.example.net/"
        )
        return httpx.Response(301, headers={"Location": target})

    online = True

    def getaddrinfo(host, *args, **kwargs):  # The offline guard's well-known name.
        if not online:
            raise socket.gaierror(socket.EAI_NONAME, "offline")
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.215.14", 443))]

    monkeypatch.setattr("jobsearch.sources.http.public_host", public_host)
    monkeypatch.setattr("jobsearch.sources.http.socket.getaddrinfo", getaddrinfo)

    async def run():
        nonlocal online
        async with PoliteClient(config(), transport=httpx.MockTransport(handler)) as client:
            online = False  # Every name fails: the crawler is offline, nothing is gone.
            with pytest.raises(socket.gaierror):
                await client.get("https://dead.example.org/jobs")
            online = True
            with pytest.raises(TenantGone, match="does not resolve: dead.example.net"):
                await client.get_unconditional("https://k.rexx.example/jobs", same_origin=True)
            with pytest.raises(TenantGone, match="does not resolve: dead.example.org"):
                await client.get("https://dead.example.org/jobs")
            with pytest.raises(CrawlDenied, match="configured source origin") as denied:
                await client.get_unconditional("https://moved.example.org/jobs", same_origin=True)
            assert not isinstance(denied.value, TenantGone)

    asyncio.run(run())


def test_only_a_permanent_redirect_to_another_origin_counts_as_moved_away(no_network):
    from jobsearch.sources.http import MovedAway

    def handle(request):
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text="User-agent: *\nAllow: /")
        status = 301 if request.url.path == "/moved" else 302
        return httpx.Response(status, headers={"Location": "https://other.example.org/jobs"})

    async def run(path):
        async with PoliteClient(config(), transport=httpx.MockTransport(handle)) as client:
            await client.get_unconditional("https://example.org" + path, same_origin=True)

    with pytest.raises(MovedAway):
        asyncio.run(run("/moved"))
    with pytest.raises(CrawlDenied) as denied:
        asyncio.run(run("/away"))
    assert not isinstance(denied.value, MovedAway)


def test_same_origin_discovery_follows_the_www_twin_under_its_own_robots(no_network):
    # A third of the registry is listed without www; 22 of 25 sampled "MovedAway" boards
    # only redirected to www.<same host> (Nov 2026).
    requests = []

    def handle(request):
        requests.append(str(request.url))
        if request.url.path == "/robots.txt":
            www = request.url.host.startswith("www.")
            return httpx.Response(200, text="User-agent: *\nDisallow: /private" if www else "")
        if request.url.host == "example.org":
            target = f"https://www.example.org{request.url.path}"
            return httpx.Response(301, headers={"Location": target})
        return httpx.Response(200, text="jobs")

    async def run():
        async with PoliteClient(config(), transport=httpx.MockTransport(handle)) as client:
            response = await client.get_unconditional("https://example.org/jobs", same_origin=True)
            assert str(response.url) == "https://www.example.org/jobs"
            with pytest.raises(RobotsDisallowed):
                await client.get_unconditional("https://example.org/private", same_origin=True)

    asyncio.run(run())
    assert "https://www.example.org/private" not in requests


def test_every_403_is_filed_as_forbidden(no_network):
    from jobsearch.sources.http import failure_code

    def handle(request):
        return httpx.Response(403 if request.url.host == "robots.example.org" else 200)

    async def run():
        async with PoliteClient(config(), transport=httpx.MockTransport(handle)) as client:
            with pytest.raises(CrawlDenied) as denied:
                await client.get("https://robots.example.org/jobs")
            return denied.value

    request = httpx.Request("GET", "https://example.org/jobs")
    page = httpx.HTTPStatusError("", request=request, response=httpx.Response(403))
    gone = httpx.HTTPStatusError("", request=request, response=httpx.Response(404))
    codes = [failure_code(exc) for exc in (asyncio.run(run()), page, gone)]
    assert codes == ["Forbidden", "Forbidden", "HTTPStatusError"]


def test_a_bot_check_is_a_refusal_and_never_requested(no_network):
    # intew.de, Dec 2026: Anubis answered 200 here and its page was stored as four jobs.
    from jobsearch.sources.http import Forbidden

    requests = []

    def handle(request):
        requests.append(request.url.path)
        if request.url.path == "/karriere/a/":
            check = "/.within.website/?redir=https%3A%2F%2Fexample.org%2Fkarriere%2Fa%2F"
            return httpx.Response(307, headers={"Location": check})
        return httpx.Response(200, text="")

    async def run():
        async with PoliteClient(config(), transport=httpx.MockTransport(handle)) as client:
            with pytest.raises(Forbidden):
                await client.get_unconditional("https://example.org/karriere/a/", same_origin=True)

    asyncio.run(run())
    assert requests == ["/robots.txt", "/karriere/a/"]


def test_personio_cooldown_shared_across_tenants_but_robots_are_separate(no_network):
    from jobsearch.sources.http import Throttled

    paths = []

    def handle(request):
        paths.append(str(request.url))
        if request.url.host.startswith("one."):
            return httpx.Response(429, headers={"Retry-After": "120"})
        return httpx.Response(200, text="User-agent: *\nAllow: /")

    async def run():
        async with PoliteClient(config(), transport=httpx.MockTransport(handle)) as client:
            for host in ("one.jobs.personio.com", "two.jobs.personio.de"):
                with pytest.raises(Throttled):
                    await client.get(f"https://{host}/xml")
            assert paths == ["https://one.jobs.personio.com/robots.txt"]
            await client.get("https://example.org/xml")
            assert client.personio.interval == 1
            client.personio.next_start = 0
            await client.get("https://two.jobs.personio.de/xml")
            assert paths[-2] == "https://two.jobs.personio.de/robots.txt"
            for _ in range(18):
                client.personio.success()
            assert client.personio.interval == 0.8

    asyncio.run(run())
