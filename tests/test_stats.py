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


def test_quiet_boards_are_counted_but_not_listed(monkeypatch):
    def board(board_id, status, open_jobs):
        return {
            "id": board_id,
            "name": f"B{board_id}",
            "ats_type": "generic",
            "enabled": True,
            "last_crawl_status": status,
            "last_crawled_at": None,
            "active_source_entries": open_jobs,
            "open_jobs_from_board": open_jobs,
            "last_run_status": None,
            "last_run_started_at": None,
            "last_run_finished_at": None,
            "last_run_seen": None,
            "last_run_complete": None,
            "last_run_error_code": None,
        }

    db = MagicMock()
    db.execute.return_value.mappings.return_value = [
        board(1, "success", 3),
        board(2, "success", 0),
        board(3, None, 0),
        board(4, "gone", 0),
        board(5, "failed:CrawlDenied", 0),
    ]

    @contextmanager
    def session():
        yield db

    monkeypatch.setattr(stats, "session", session)
    monkeypatch.setattr(stats, "index_summary", lambda _: {})
    result = stats.database_stats()
    assert [row["id"] for row in result["boards"]] == [1, 5]
    assert (result["boards_total"], result["boards_unlisted"]) == (5, 3)
    assert result["board_status_totals"]["not_crawled"] == 1


def test_snapshot_is_served_without_recomputing(monkeypatch):
    from contextlib import contextmanager
    from unittest.mock import Mock

    from jobsearch import stats

    stored = {"data": None}
    db = Mock()
    db.scalar.side_effect = lambda *_: stored["data"]
    db.execute.side_effect = lambda statement: stored.update(
        data=statement.compile().params["data"]
    )

    @contextmanager
    def database():
        yield db

    live = Mock(return_value={"summary": {"open_jobs": 1}})
    monkeypatch.setattr(stats, "session", database)
    monkeypatch.setattr(stats, "database_stats", live)
    assert stats.stats_snapshot() == {"summary": {"open_jobs": 1}}  # no snapshot yet: live
    stats.save_snapshot()
    statement = db.execute.call_args.args[0]
    assert list(statement.compile().params.values()).count(stored["data"]) == 1
    assert "data = excluded.data" in str(statement.compile())
    assert stats.stats_snapshot() == {"summary": {"open_jobs": 1}}
    assert live.call_count == 2  # once for the fallback, once for the save; none after


def test_a_crawl_that_stops_early_still_stores_the_statistics_page(monkeypatch):
    import sys
    from unittest.mock import MagicMock

    import pytest

    from jobsearch import cli, db

    stored = []
    monkeypatch.setattr(db, "engine", MagicMock())  # the advisory lock is granted
    monkeypatch.setattr(stats, "save_snapshot", lambda: stored.append(True))
    monkeypatch.setattr(cli.command, "upgrade", MagicMock(side_effect=KeyboardInterrupt))
    monkeypatch.setattr(sys, "argv", ["jobdata", "crawl"])
    with pytest.raises(KeyboardInterrupt):
        cli.main()
    assert stored == [True]


def test_disconnect_during_unlock_preserves_original_crawl_failure(monkeypatch):
    import sys

    from sqlalchemy.exc import OperationalError

    from jobsearch import cli, db

    engine = MagicMock()
    lock = engine.return_value.connect.return_value.__enter__.return_value
    lock.execute.side_effect = OperationalError(None, None, OSError(), connection_invalidated=True)
    monkeypatch.setattr(db, "engine", engine)
    monkeypatch.setattr(stats, "save_snapshot", MagicMock())
    monkeypatch.setattr(cli.command, "upgrade", MagicMock(side_effect=RuntimeError("crawl failed")))
    monkeypatch.setattr(sys, "argv", ["jobdata", "crawl"])
    with pytest.raises(RuntimeError, match="crawl failed"):
        cli.main()
    lock.execute.assert_called_once()
