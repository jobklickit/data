"""Exercise the image's python -m entrypoint in a fresh logging environment."""

import json
import subprocess
import sys

import pytest


@pytest.mark.parametrize("log_only", [True, False])
def test_crawler_module_logs_before_connecting_and_preserves_json(log_only):
    # Run the real CLI with the network and database work stubbed out.
    script = """
import runpy
import sys
from unittest.mock import MagicMock, patch

def connect():
    print("connecting", flush=True, file=sys.stderr)
    return MagicMock()

with (
    patch("jobsearch.db.engine", connect),
    patch("jobsearch.db.session"),
    patch("alembic.command.upgrade"),
    patch("pathlib.Path.read_bytes", return_value=b"boards: []"),
    patch("jobsearch.ingestion.crawl.crawl", return_value=[{"status": "success"}]),
    patch("jobsearch.stats.save_snapshot"),
    patch("jobsearch.db.skills.refresh"),
    patch("threading.Thread"),
):
    runpy.run_module("jobsearch.cli", run_name="__main__")
"""
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            script,
            "crawl",
            "--fetch-only",
            *(["--log-only"] if log_only else []),
        ],
        capture_output=True,
        text=True,
        check=True,
        timeout=20,
    )
    logs = result.stdout if log_only else result.stderr
    assert "INFO Starting crawl" in logs
    assert "INFO Applying database migrations" in logs
    assert "INFO Crawl finished" in logs
    if log_only:
        assert '"status"' not in result.stdout
    else:
        assert logs.index("INFO Starting crawl") < logs.index("connecting\n")
        assert json.loads(result.stdout) == [{"status": "success"}]


def test_failed_worker_stops_siblings_before_http_client_closes(monkeypatch):
    import asyncio
    from collections import deque
    from contextlib import asynccontextmanager, nullcontext
    from types import SimpleNamespace
    from unittest.mock import Mock

    from jobsearch.ingestion import crawl as module

    events = []
    started = asyncio.Event()

    @asynccontextmanager
    async def client(*args, **kwargs):
        try:
            yield None
        finally:
            events.append("closed")

    async def board(client, config, position, total, company, timings):
        if position == 1:
            await started.wait()
            raise ConnectionError("database unavailable")
        started.set()
        try:
            await asyncio.Event().wait()
        finally:
            events.append("stopped")

    config = SimpleNamespace(
        crawl_empty_max_days=28,
        crawl_stable_max_hours=72,
        crawl_db_concurrency=1,
        crawl_global_concurrency=1,
    )
    db = Mock()
    db.execute.return_value = [1, 2]
    monkeypatch.setattr(module, "settings", lambda: config)
    monkeypatch.setattr(module, "session", lambda: nullcontext(db))
    monkeypatch.setattr(module, "expire_stored_sources", lambda db: 0)
    monkeypatch.setattr(module, "dropped", lambda db: set())
    monkeypatch.setattr(module, "Validators", lambda: None)
    monkeypatch.setattr(module, "PoliteClient", client)
    monkeypatch.setattr(module, "lanes", lambda boards: [deque(boards)])
    monkeypatch.setattr(module, "crawl_board", board)

    with pytest.raises(ExceptionGroup) as failure:
        asyncio.run(asyncio.wait_for(module.crawl_all(), timeout=5))
    assert isinstance(failure.value.exceptions[0], ConnectionError)
    assert events == ["stopped", "closed"]
