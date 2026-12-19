"""One bounded HTML process pool per crawl, inherited by its asyncio tasks."""

import asyncio
import multiprocessing
import resource
import sys
import time
from collections.abc import Callable
from concurrent.futures import ProcessPoolExecutor
from contextlib import contextmanager
from contextvars import ContextVar


def peak_mib() -> float:
    rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return rss / (1024**2 if sys.platform == "darwin" else 1024)


def _parse(fn, args, kwargs):
    # No HTTP client, DB session or DOM crosses the process boundary.
    start = time.monotonic()
    cpu = time.process_time()
    result = fn(*args, **kwargs)
    return result, start, time.monotonic() - start, time.process_time() - cpu, peak_mib()


class ParserPool:
    def __init__(self, processes: int, queue_size: int):
        # Spawn even on Linux: fork would inherit live threads and database sockets.
        self.executor = ProcessPoolExecutor(
            max_workers=processes, mp_context=multiprocessing.get_context("spawn")
        )
        self.slots = asyncio.Semaphore(processes + queue_size)
        self.pages = 0
        self.wait = self.elapsed = self.cpu = self.peak = 0.0

    async def submit(self, fn, args, kwargs):
        queued = time.monotonic()
        await self.slots.acquire()
        try:
            future = self.executor.submit(_parse, fn, args, kwargs)
        except BaseException:
            self.slots.release()
            raise
        # A cancelled board can leave work running. Return its slot only when
        # the underlying process future finishes or is actually cancelled.
        loop = asyncio.get_running_loop()
        future.add_done_callback(lambda _: loop.call_soon_threadsafe(self.slots.release))
        result, start, elapsed, cpu, peak = await asyncio.wrap_future(future)
        self.pages += 1
        self.wait += start - queued
        self.elapsed += elapsed
        self.cpu += cpu
        self.peak = max(self.peak, peak)
        return result


_active: ContextVar[ParserPool | None] = ContextVar("parser_pool", default=None)


@contextmanager
def parser_pool(processes: int, queue_size: int):
    pool = ParserPool(processes, queue_size) if processes else None
    token = _active.set(pool)
    try:
        yield pool
    finally:
        _active.reset(token)
        if pool:
            pool.executor.shutdown(wait=True, cancel_futures=True)


async def parse_html[**P, T](fn: Callable[P, T], *args: P.args, **kwargs: P.kwargs) -> T:
    pool = _active.get()
    if pool is None:
        return fn(*args, **kwargs)
    return await pool.submit(fn, args, kwargs)
