import asyncio
import os
from concurrent.futures import Future
from pathlib import Path

import httpx
import pytest
from pydantic import ValidationError

from jobsearch.config import Settings
from jobsearch.sources.generic import Generic
from jobsearch.sources.parsing import parse_html, parser_pool
from jobsearch.sources.schemaorg import parse_page
from jobsearch.sources.successfactors import SuccessFactors

FIXTURES = Path(__file__).parent / "fixtures"
SEED = "https://example.org/karriere"


def test_real_processes_match_inline_extraction():
    class Recorded:
        async def get(self, url, headers=None):
            page = "generic/careers.html" if url == SEED else "schemaorg/graph.html"
            return httpx.Response(
                200, content=(FIXTURES / page).read_bytes(), request=httpx.Request("GET", url)
            )

    async def extract():
        return await asyncio.gather(
            Generic().crawl(Recorded(), SEED, "Example"),
            parse_html(
                SuccessFactors.parse,
                (FIXTURES / "successfactors_sap.html").read_bytes(),
                SEED,
                "Example",
            ),
            parse_html(
                parse_page,
                (FIXTURES / "schemaorg/microdata.html").read_bytes(),
                SEED,
                "Example",
                links=True,
            ),
        )

    async def run():
        with parser_pool(0, 0):
            expected = await extract()
            assert expected[0].jobs
        with parser_pool(2, 0) as pool:
            assert await parse_html(os.getpid) != os.getpid()
            assert await extract() == expected
            assert pool is not None and pool.pages >= 5
            assert pool.elapsed > 0 and pool.peak > 0
            with pytest.raises(ValueError):
                await parse_html(int, "invalid")
            assert await parse_html(int, "1") == 1
        assert await parse_html(os.getpid) == os.getpid()

    asyncio.run(asyncio.wait_for(run(), timeout=30))


def test_cancelled_running_parse_holds_slot_until_finished(monkeypatch):
    futures = []

    def submit(*args):
        future = Future()
        future.set_running_or_notify_cancel()
        futures.append(future)
        return future

    async def run():
        with parser_pool(2, 1) as pool:
            assert pool is not None
            monkeypatch.setattr(pool.executor, "submit", submit)
            tasks = [asyncio.create_task(parse_html(int, i)) for i in range(4)]
            await asyncio.sleep(0)
            assert len(futures) == 3
            tasks[0].cancel()
            with pytest.raises(asyncio.CancelledError):
                await tasks[0]
            await asyncio.sleep(0)
            assert len(futures) == 3
            futures[0].set_result((0, 0, 0, 0, 0))
            while len(futures) < 4:
                await asyncio.sleep(0)
            for i, future in enumerate(futures[1:], 1):
                future.set_result((i, 0, 0, 0, 0))
            assert await asyncio.gather(*tasks[1:]) == [1, 2, 3]

    asyncio.run(asyncio.wait_for(run(), timeout=5))


def test_parser_settings(monkeypatch):
    monkeypatch.setenv("CRAWL_PARSE_PROCESSES", "2")
    monkeypatch.setenv("CRAWL_PARSE_QUEUE_SIZE", "8")
    config = Settings()
    assert (config.crawl_parse_processes, config.crawl_parse_queue_size) == (2, 8)
    for name in ("CRAWL_PARSE_PROCESSES", "CRAWL_PARSE_QUEUE_SIZE"):
        with monkeypatch.context() as patch:
            patch.setenv(name, "-1")
            with pytest.raises(ValidationError):
                Settings()
