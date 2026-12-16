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
    patch("yaml.load", return_value={"boards": []}),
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
