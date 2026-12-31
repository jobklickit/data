import asyncio
import random
import socket
import time
from collections import defaultdict
from contextvars import ContextVar
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from urllib.parse import urljoin, urlsplit, urlunsplit

import httpx

from jobsearch.config import Settings
from jobsearch.sources.base import FeedError
from jobsearch.sources.robots import RobotsPolicy
from jobsearch.sources.urls import public_host, safe_url

# Validators seen by the current crawl task; boards crawl concurrently, each in its own task.
_pending: ContextVar[dict[str, dict[str, str | None]] | None] = ContextVar("pending", default=None)


class CrawlDenied(Exception):
    """Access could not be established; never try a workaround."""


class RobotsDisallowed(CrawlDenied):
    """robots.txt says no: the one denial a permission request can change."""


class Forbidden(CrawlDenied):
    """The site answered 403 (here: for its robots.txt) or with a bot check, which we never
    solve or work around: only its owner can let us in.
    `failure_code` files a 403 for any other page under the same name."""


class RobotsUnavailable(CrawlDenied):
    """robots.txt answered neither a policy nor 404/410 (429, 5xx, an HTML page)."""


# The longest wait, in seconds, a site may ask for between two requests. Two sites with a
# Crawl-delay of an hour and a day kept every crawl from ending (Dec 2026).
MAX_PAUSE = 60


class Throttled(CrawlDenied):
    """The source asked for a pause longer than a crawl waits."""


class MovedAway(CrawlDenied):
    """A same-origin page answered with a permanent redirect (301/308) to another origin."""


class PlatformBlocked(CrawlDenied):
    """Skipped: the shared platform answered 403 earlier in this crawl. The board itself
    was not requested, so its crawl state stays as it was."""


class TenantGone(CrawlDenied):
    """The board no longer exists: its host (or the host it redirects to) has no DNS
    record, or a hosted board's robots.txt redirects to its vendor's own site, e.g.
    https://x.recruitee.com/robots.txt -> https://recruitee.com/."""


async def resolve(url: str) -> None:
    """public_host, with a name that does not resolve reported as gone."""
    try:
        await asyncio.to_thread(public_host, url)
    except socket.gaierror as exc:
        if exc.errno == socket.EAI_AGAIN:  # Temporary resolver failure: retry next crawl.
            raise
        # Offline fails every name; only a name that fails
        # while a well-known one resolves is gone.
        try:
            await asyncio.to_thread(socket.getaddrinfo, "example.com", 443)
        except OSError:
            raise exc from None
        raise TenantGone(f"Host does not resolve: {urlsplit(url).hostname}") from exc


# ponytail: tenants of these platforms share one backend (and Cloudflare, which answered
# 403 to many softgarden.io tenants crawled in parallel); they share one request slot and
# interval. Add platforms here when they throttle too.
SHARED_PLATFORMS = (".softgarden.io",)


def personio_host(url: str) -> bool:
    return (urlsplit(url).hostname or "").endswith((".jobs.personio.de", ".jobs.personio.com"))


class PersonioPace:
    """Space starts across tenants without sharing robots policies or access denials."""

    def __init__(self):
        self.lock = asyncio.Lock()
        self.interval = 0.5
        self.next_start = 0.0
        self.successes = 0

    async def acquire(self):
        async with self.lock:
            while True:
                deadline = self.next_start
                remaining = deadline - time.monotonic()
                if remaining > 60:
                    raise Throttled("Personio cooldown exceeds one minute")
                if remaining > 0:
                    await asyncio.sleep(remaining)
                # An in-flight response can extend the cooldown while we sleep.
                if deadline == self.next_start:
                    self.next_start = time.monotonic() + self.interval
                    return

    def throttle(self, wait: float):
        self.successes = 0
        self.interval = min(8.0, self.interval * 2)
        self.next_start = max(self.next_start, time.monotonic() + max(self.interval, wait))

    def success(self):
        self.successes += 1
        if self.successes >= 20:
            self.interval = max(0.5, self.interval * 0.8)
            self.successes = 0


def politeness_slot(origin: str) -> str:
    """The key requests queue on: the origin, or the platform its tenants share."""
    host = urlsplit(origin).hostname or ""
    return next(
        (f"https://{suffix[1:]}" for suffix in SHARED_PLATFORMS if host.endswith(suffix)), origin
    )


def refuse_shared_platform(url: str) -> None:
    """A 403 there stops the crawl of every tenant, so an address some employer states, or
    one it redirects to, must not lead there."""
    origin = f"https://{urlsplit(url).netloc}"
    if politeness_slot(origin) != origin:
        raise CrawlDenied(f"Not asked on a shared platform: {bare_url(url)}")


def site(url: str) -> str:
    """The host a same-origin rule compares: example.de and www.example.de are one site
    (a third of the registry is listed without www, and many of those sites redirect there)."""
    parts = urlsplit(url)
    return f"{(parts.hostname or '').removeprefix('www.')}:{parts.port or 443}"


def bare_url(url) -> str:
    """URL for logs: no query string or fragment, which may carry tokens or contact data."""
    parts = urlsplit(str(url))
    return urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))


def redirect_target(response: httpx.Response) -> str:
    """Where a redirect leads, always over https: 683 boards failed because one step of a
    redirect named http://, and 53 of 60 followed ended on a working https page (Dec 2026)."""
    parts = urlsplit(urljoin(str(response.url), response.headers.get("Location", "")))
    if parts.scheme == "http":
        parts = parts._replace(scheme="https", netloc=parts.netloc.removesuffix(":80"))
    return safe_url(urlunsplit(parts))


def failure_code(exc: Exception) -> str:
    """What crawl_runs.error_code and companies.last_crawl_status keep of a failure: the
    exception class, and Forbidden for every 403, which the dashboard lists to ask."""
    forbidden = isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code == 403
    return "Forbidden" if forbidden else type(exc).__name__


def describe(exc: Exception) -> str:
    """A log-safe reason with the URL involved, e.g. "HTTP 403 https://host/path"."""
    if isinstance(exc, httpx.HTTPStatusError):
        return f"HTTP {exc.response.status_code} {bare_url(exc.request.url)}"
    if isinstance(exc, httpx.RequestError):
        try:
            return f"{type(exc).__name__} {bare_url(exc.request.url)}"
        except RuntimeError:  # httpx raises when no request is attached
            return type(exc).__name__
    if isinstance(exc, (CrawlDenied, FeedError)):
        # Our own messages: they name URLs and limits, never response content. A plain
        # ValueError (int(), fromisoformat()) can quote feed values, so only its class.
        return f"{type(exc).__name__}: {str(exc)[:300]}"
    return type(exc).__name__


# On every request httpx scans all cookies and (quadratically) all idle connections its client
# holds. One client for the whole crawl spent 48 ms CPU per request, 145 ms after 17k hosts,
# and pinned the event loop at 7-20 requests/s (Dec 2026). Hosts are spread over this many.
CLIENTS = 64


class PoliteClient:
    def __init__(self, config: Settings, validators=None, transport=None):
        if not config.crawler_contact_url.startswith("https://"):
            raise CrawlDenied(
                "Set CRAWLER_CONTACT_URL in .env to a public HTTPS project/contact page, "
                "then rerun make crawl"
            )
        self.config = config
        self.user_agent = f"OffeneJobsuche/0.1 (+{config.crawler_contact_url})"
        verify = httpx.create_ssl_context()  # Shared: loading the CA bundle is slow.
        self.clients = [
            httpx.AsyncClient(
                headers={"User-Agent": self.user_agent},
                timeout=30,
                # Keep connections warm between a board's requests. The semaphore below
                # caps active requests, and each host has at most one at a time.
                limits=httpx.Limits(
                    max_connections=None, max_keepalive_connections=None, keepalive_expiry=10
                ),
                follow_redirects=False,
                verify=verify,
                transport=transport,
            )
            for _ in range(CLIENTS)
        ]
        self.validators = validators
        self.requests_timed = 0
        self.request_wait = self.dns_time = self.transfer_time = 0.0
        self.personio = PersonioPace()
        self.global_limit = asyncio.Semaphore(config.crawl_global_concurrency)
        self.locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
        self.next_request: dict[str, float] = defaultdict(float)
        self.robots: dict[str, RobotsPolicy] = {}
        # One robots.txt fetch per origin, even when many boards on a shared host start at once.
        self.robots_locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
        self.delays: dict[str, float] = {}
        # Origins that only redirect to their www. twin, robots.txt included.
        self.moved: set[str] = set()
        # Shared platforms that answered 403: not asked again in this crawl (no hammering).
        self.blocked: set[str] = set()

    @property
    def pending_validators(self) -> dict[str, dict[str, str | None]]:
        if (pending := _pending.get()) is None:
            pending = self.begin_task()
        return pending

    @staticmethod
    def begin_task() -> dict[str, dict[str, str | None]]:
        """Start collecting validators for the calling task only, e.g. one board crawl."""
        pending: dict[str, dict[str, str | None]] = {}
        _pending.set(pending)
        return pending

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        for client in self.clients:
            await client.aclose()

    def client_for(self, url: str) -> httpx.AsyncClient:
        """Always the same client for a site, so it keeps its connection and cookies."""
        return self.clients[hash(site(url)) % CLIENTS]

    async def _request(
        self,
        url: str,
        headers: dict[str, str],
        max_bytes: int | None = None,
        body: dict | None = None,
    ) -> httpx.Response:
        origin = f"https://{urlsplit(url).netloc}"
        slot = politeness_slot(origin)
        if slot in self.blocked:
            raise PlatformBlocked(f"{slot} answered 403 earlier in this crawl")
        queued = time.monotonic()
        async with self.locks[slot]:
            if slot in self.blocked:
                raise PlatformBlocked(f"{slot} answered 403 earlier in this crawl")
            delay = max(0, self.next_request[slot] - time.monotonic())
            await asyncio.sleep(delay)
            if personio_host(origin):
                await self.personio.acquire()
            async with self.global_limit:
                resolving = time.monotonic()
                self.requests_timed += 1
                self.request_wait += resolving - queued
                try:
                    await resolve(url)
                finally:
                    fetching = time.monotonic()
                    self.dns_time += fetching - resolving
                try:
                    method = "GET" if body is None else "POST"
                    async with self.client_for(url).stream(
                        method, url, headers=headers, json=body
                    ) as response:
                        content = bytearray()
                        async for chunk in response.aiter_bytes():
                            content.extend(chunk)
                            if len(content) > (max_bytes or self.config.crawl_max_bytes):
                                raise CrawlDenied("Response exceeds configured byte budget")
                        # aiter_bytes already decodes HTTP compression. Rebuilding with the
                        # wire headers would decode twice and retain the wrong body length.
                        if response.status_code == 403 and slot != origin:
                            # A platform-wide block, e.g. Cloudflare.
                            self.blocked.add(slot)
                        response_headers = response.headers.copy()
                        for name in ("Content-Encoding", "Content-Length", "Transfer-Encoding"):
                            response_headers.pop(name, None)
                        return httpx.Response(
                            response.status_code,
                            headers=response_headers,
                            content=bytes(content),
                            request=response.request,
                        )
                finally:
                    finished = time.monotonic()
                    self.transfer_time += finished - fetching
                    # Capped: another host's robots.txt may redirect to one refused for its delay.
                    self.next_request[slot] = finished + min(
                        self.delays.get(origin, self.config.crawl_interval_seconds), MAX_PAUSE
                    )

    async def _robots(self, url: str, *, shared_platforms: bool = True) -> str:
        """Raise unless robots.txt allows the URL. Returns the URL to read: currenta.de sends
        every address, robots.txt included, to the start page of www.currenta.de, so the page
        is read there, under the rules found there (257 boards, Dec 2026)."""
        parts = urlsplit(url)
        origin = f"https://{parts.netloc}"
        www = "" if parts.netloc.startswith("www.") else f"www.{parts.netloc}"
        async with self.robots_locks[origin]:
            if origin not in self.robots:
                response = await self._request_with_retries(origin + "/robots.txt", {})
                # RFC 9309 §2.3.1.2: follow at least five redirects; the policy found there
                # applies to the original host. Each hop passes the same URL safety checks.
                for _ in range(5):
                    if response.status_code not in (301, 302, 303, 307, 308):
                        break
                    target = redirect_target(response)
                    if not shared_platforms:
                        refuse_shared_platform(target)
                    response = await self._request_with_retries(target, {})
                if response.status_code in (404, 410):
                    parser = RobotsPolicy("User-agent: *\nAllow: /")
                elif response.status_code == 200 and "<html" not in response.text[:200].lower():
                    parser = RobotsPolicy(response.text)
                elif response.status_code == 200 and urlsplit(str(response.url)).netloc == www:
                    parser = RobotsPolicy("")  # Never asked: the twin has its own.
                    self.moved.add(origin)
                else:
                    # Name where redirects ended: a hosted tenant that no longer exists sends its
                    # robots.txt to the vendor's home page (e.g. https://recruitee.com/).
                    ended = bare_url(response.url)
                    via = "" if ended == origin + "/robots.txt" else f" (redirected to {ended})"
                    kind = "HTML" if response.status_code == 200 else f"HTTP {response.status_code}"
                    vendor = urlsplit(ended).hostname or ""
                    if (urlsplit(origin).hostname or "").endswith("." + vendor):
                        raise TenantGone(f"Tenant redirects to its vendor: {origin} -> {ended}")
                    raise (Forbidden if response.status_code == 403 else RobotsUnavailable)(
                        f"Robots unavailable ({kind}): {origin}/robots.txt{via}"
                    )
                self.robots[origin] = parser
                self.delays[origin] = max(
                    self.config.crawl_interval_seconds,
                    float(parser.crawl_delay(self.user_agent) or 0),
                    float(parser.crawl_delay("*") or 0),
                )
                # Apply a newly learned crawl-delay to the gap immediately after robots too.
                # A refused one must not hold up the other tenants of a shared platform.
                slot = politeness_slot(origin)
                if self.delays[origin] <= MAX_PAUSE:
                    self.next_request[slot] = max(
                        self.next_request[slot], time.monotonic() + self.delays[origin]
                    )
        if origin in self.moved:
            twin = urlunsplit(parts._replace(netloc=www))
            return await self._robots(twin, shared_platforms=shared_platforms)
        if self.delays[origin] > MAX_PAUSE:
            raise Throttled(f"robots.txt asks for {self.delays[origin]:.0f} s between requests")
        if not self.robots[origin].can_fetch(self.user_agent, url):
            raise RobotsDisallowed(f"robots.txt disallows {bare_url(url)}")
        return url

    async def _request_with_retries(
        self,
        url: str,
        headers: dict[str, str],
        max_bytes: int | None = None,
        body: dict | None = None,
    ) -> httpx.Response:
        for attempt in range(4):
            try:
                response = await self._request(url, headers, max_bytes, body)
            except httpx.RemoteProtocolError:
                # Usually a kept connection the site closed just as it was reused. That
                # connection is gone from the pool, so asking once more opens a new one.
                response = await self._request(url, headers, max_bytes, body)
            shared = personio_host(url)
            if shared and response.status_code in (200, 304):
                self.personio.success()
            if response.status_code not in (429, 502, 503, 504):
                return response
            if attempt == 3 and not (shared and response.status_code == 429):
                return response
            retry = response.headers.get("Retry-After", "")
            try:
                wait = float(retry)
            except ValueError:
                try:
                    wait = (parsedate_to_datetime(retry) - datetime.now(UTC)).total_seconds()
                except (ValueError, TypeError):
                    wait = 2**attempt + random.random()
            if shared and response.status_code == 429:
                self.personio.throttle(wait)
                if attempt == 3:
                    return response
            if not 0 <= wait <= MAX_PAUSE:
                raise Throttled("Invalid or long source cooldown; retry a later crawl")
            await asyncio.sleep(wait)
        raise AssertionError("Retry loop exhausted without a response")

    async def sitemaps(self, url: str) -> list[str]:
        """Sitemap URLs the origin's robots.txt advertises."""
        url = await self._robots(url)
        return self.robots[f"https://{urlsplit(url).netloc}"].sitemaps

    async def post_json(self, url: str, body: dict) -> httpx.Response:
        """A list its site gives only as the answer to a POST (Workday). It changes nothing
        there, and robots.txt, pauses and limits hold as for every page."""
        url = await self._robots(safe_url(url))
        response = await self._request_with_retries(url, {}, body=body)
        response.raise_for_status()
        return response

    async def get(self, url: str, headers: dict[str, str] | None = None) -> httpx.Response:
        return await self._get(url, headers=headers, conditional=True, same_origin=False)

    async def get_unconditional(
        self,
        url: str,
        *,
        same_origin: bool = False,
        max_bytes: int | None = None,
        shared_platforms: bool = True,
    ) -> httpx.Response:
        """Fetch a multi-page source without reusing validators for uncached page bodies."""
        return await self._get(
            url,
            headers=None,
            conditional=False,
            same_origin=same_origin,
            max_bytes=max_bytes,
            shared_platforms=shared_platforms,
        )

    async def _get(
        self,
        url: str,
        *,
        headers: dict[str, str] | None,
        conditional: bool,
        same_origin: bool,
        max_bytes: int | None = None,
        shared_platforms: bool = True,
    ) -> httpx.Response:
        url = safe_url(url)
        origin = site(url)
        for _ in range(5):
            if not shared_platforms:
                refuse_shared_platform(url)
            url = await self._robots(url, shared_platforms=shared_platforms)
            request_headers = dict(headers or {})
            if conditional and self.validators:
                request_headers.update(self.validators.load(url))
            response = await self._request_with_retries(url, request_headers, max_bytes)
            if response.status_code in (301, 302, 303, 307, 308):
                target = redirect_target(response)
                if urlsplit(target).path.startswith("/.within.website/"):  # Anubis
                    raise Forbidden(f"Bot check instead of the page: {bare_url(url)}")
                if same_origin and site(target) != origin:
                    await resolve(target)  # A dead target means a dead site, not a move.
                    permanent = response.status_code in (301, 308)
                    raise (MovedAway if permanent else CrawlDenied)(
                        f"Redirect leaves the configured source origin: {bare_url(target)}"
                    )
                if urlsplit(target).hostname != urlsplit(url).hostname:
                    headers = None  # Do not forward BA's key to another host.
                url = target
                continue
            if response.status_code == 304:
                return response
            response.raise_for_status()
            self.pending_validators[url] = {
                "etag": response.headers.get("ETag"),
                "last_modified": response.headers.get("Last-Modified"),
            }
            return response
        raise CrawlDenied("Too many redirects")
