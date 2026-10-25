from contextlib import contextmanager
from datetime import UTC, datetime
from unittest.mock import MagicMock

import pytest

from jobsearch import stats


@pytest.mark.parametrize(
    ("run_status", "error", "expected_error"),
    [
        ("running", None, None),
        ("failed", "DecodingError", "DecodingError"),
        ("failed", "Credentials leaked: secret@example.org", None),
    ],
)
def test_latest_attempt_overrides_previous_success_without_publishing_partial_seen_count(
    monkeypatch, run_status, error, expected_error
):
    old = datetime(2026, 10, 23, tzinfo=UTC)
    started = datetime(2026, 10, 24, tzinfo=UTC)
    db = MagicMock()
    db.execute.return_value.mappings.return_value = [
        {
            "id": 1,
            "name": "Example",
            "ats_type": "personio",
            "enabled": True,
            "last_crawl_status": "success",
            "last_crawled_at": old,
            "active_source_entries": 37,
            "open_jobs_from_board": 35,
            "last_run_status": run_status,
            "last_run_started_at": started,
            "last_run_finished_at": None,
            "last_run_seen": 0,
            "last_run_complete": False,
            "last_run_error_code": error,
        }
    ]

    @contextmanager
    def session():
        yield db

    monkeypatch.setattr(stats, "session", session)
    monkeypatch.setattr(stats, "index_summary", lambda _: {})
    result = stats.database_stats()
    board = result["boards"][0]
    assert board["last_crawl_status"] == run_status
    assert board["last_crawled_at"] == started.isoformat()
    assert board["last_run_seen"] is None
    assert board["active_source_entries"] == 37
    assert board["error_code"] == expected_error
    assert result["enabled_board_status_totals"] == {run_status: 1}


def test_disabled_board_without_crawl_run_keeps_registry_status(monkeypatch):
    db = MagicMock()
    db.execute.return_value.mappings.return_value = [
        {
            "id": 1,
            "name": "BA",
            "ats_type": "ba",
            "enabled": False,
            "last_crawl_status": "disabled_access_unresolved",
            "last_crawled_at": None,
            "active_source_entries": 0,
            "open_jobs_from_board": 0,
            "last_run_status": None,
            "last_run_started_at": None,
            "last_run_finished_at": None,
            "last_run_seen": None,
            "last_run_complete": None,
            "last_run_error_code": None,
        }
    ]

    @contextmanager
    def session():
        yield db

    monkeypatch.setattr(stats, "session", session)
    monkeypatch.setattr(stats, "index_summary", lambda _: {})
    board = stats.database_stats()["boards"][0]
    assert board["last_crawl_status"] == "disabled_access_unresolved"
    assert board["status_label"] == "Zugriff ungeklärt"
    assert board["last_crawled_at"] is None
