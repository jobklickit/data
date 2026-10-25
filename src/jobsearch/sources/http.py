import asyncio
import random
import time
from collections import defaultdict
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from urllib.parse import urljoin, urlsplit

import httpx

from jobsearch.config import Settings
from jobsearch.sources.robots import RobotsPolicy
from jobsearch.sources.urls import public_host, safe_url


class CrawlDenied(Exception):
    """Access could not be established; never try a workaround."""


class PoliteClient:
    def __init__(self, config: Settings, validators=None, transport=None):
        if not config.crawler_contact_url.startswith("https://"):
            raise CrawlDenied(
                "Set CRAWLER_CONTACT_URL in .env to a public HTTPS project/contact page, "
                "then rerun make crawl"
            )
        self.config = config
        self.user_agent = f"OffeneJobsuche/0.1 (+{config.crawler_contact_url})"
        self.client = httpx.AsyncClient(
            headers={"User-Agent": self.user_agent},
            timeout=30,
            follow_redirects=False,
            transport=transport,
        )
        self.validators = validators
        self.global_limit = asyncio.Semaphore(config.crawl_global_concurrency)
        self.locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
        self.next_request: dict[str, float] = defaultdict(float)
        self.robots: dict[str, RobotsPolicy] = {}
        self.delays: dict[str, float] = {}
        self.pending_validators: dict[str, dict[str, str | None]] = {}

    async def __aenter__(self):
        return self

    async def __aexit__(self, *args):
        await self.client.aclose()

    async def _request(self, url: str, headers: dict[str, str]) -> httpx.Response:
        origin = f"https://{urlsplit(url).netloc}"
        async with self.locks[origin]:
            delay = max(0, self.next_request[origin] - time.monotonic())
            await asyncio.sleep(delay)
            async with self.global_limit:
                await asyncio.to_thread(public_host, url)
                try:
                    async with self.client.stream("GET", url, headers=headers) as response:
                        body = bytearray()
                        async for chunk in response.aiter_bytes():
                            body.extend(chunk)
                            if len(body) > self.config.crawl_max_bytes:
                                raise CrawlDenied("Response exceeds configured byte budget")
                        # aiter_bytes already decodes HTTP compression. Rebuilding with the
                        # wire headers would decode twice and retain the wrong body length.
                        response_headers = response.headers.copy()
                        for name in ("Content-Encoding", "Content-Length", "Transfer-Encoding"):
                            response_headers.pop(name, None)
                        return httpx.Response(
                            response.status_code,
                            headers=response_headers,
                            content=bytes(body),
                            request=response.request,
                        )
                finally:
                    self.next_request[origin] = time.monotonic() + self.delays.get(
                        origin, self.config.crawl_interval_seconds
                    )

    async def _robots(self, url: str) -> None:
        origin = f"https://{urlsplit(url).netloc}"
        if origin not in self.robots:
            response = await self._request_with_retries(origin + "/robots.txt", {})
            if response.status_code in (404, 410):
                parser = RobotsPolicy("User-agent: *\nAllow: /")
            elif response.status_code == 200 and "<html" not in response.text[:200].lower():
                parser = RobotsPolicy(response.text)
            else:
                raise CrawlDenied(f"Robots unavailable: HTTP {response.status_code}")
            self.robots[origin] = parser
            self.delays[origin] = max(
                self.config.crawl_interval_seconds,
                float(parser.crawl_delay(self.user_agent) or 0),
                float(parser.crawl_delay("*") or 0),
            )
            # Apply a newly learned crawl-delay to the gap immediately after robots too.
            self.next_request[origin] = max(
                self.next_request[origin], time.monotonic() + self.delays[origin]
            )
        if not self.robots[origin].can_fetch(self.user_agent, url):
            raise CrawlDenied("Robots disallows this resource")

    async def _request_with_retries(self, url: str, headers: dict[str, str]) -> httpx.Response:
        for attempt in range(4):
            response = await self._request(url, headers)
            if response.status_code not in (429, 502, 503, 504) or attempt == 3:
                return response
            retry = response.headers.get("Retry-After", "")
            try:
                wait = float(retry)
            except ValueError:
                try:
                    wait = (parsedate_to_datetime(retry) - datetime.now(UTC)).total_seconds()
                except (ValueError, TypeError):
                    wait = 2**attempt + random.random()
            if not 0 <= wait <= 60:
                raise CrawlDenied("Invalid or long source cooldown; retry a later crawl")
            await asyncio.sleep(wait)
        raise AssertionError("Retry loop exhausted without a response")

    async def get(self, url: str, headers: dict[str, str] | None = None) -> httpx.Response:
        return await self._get(url, headers=headers, conditional=True, same_origin=False)

    async def get_unconditional(self, url: str, *, same_origin: bool = False) -> httpx.Response:
        """Fetch a multi-page source without reusing validators for uncached page bodies."""
        return await self._get(url, headers=None, conditional=False, same_origin=same_origin)

    async def _get(
        self, url: str, *, headers: dict[str, str] | None, conditional: bool, same_origin: bool
    ) -> httpx.Response:
        url = safe_url(url)
        origin = urlsplit(url).netloc
        for _ in range(5):
            await self._robots(url)
            request_headers = dict(headers or {})
            if conditional and self.validators:
                request_headers.update(self.validators.load(url))
            response = await self._request_with_retries(url, request_headers)
            if response.status_code in (301, 302, 303, 307, 308):
                target = safe_url(urljoin(url, response.headers["Location"]))
                if same_origin and urlsplit(target).netloc != origin:
                    raise CrawlDenied("Redirect leaves the configured source origin")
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
