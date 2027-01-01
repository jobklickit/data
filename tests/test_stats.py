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

    stored = {"data": None, "computed_at": None}
    reads = []
    db = Mock()

    def scalar(statement):
        (column,) = statement.selected_columns.keys()
        reads.append(column)
        return stored[column]

    db.scalar.side_effect = scalar
    db.execute.side_effect = lambda statement: stored.update(
        data=statement.compile().params["data"], computed_at=datetime.now(UTC)
    )

    @contextmanager
    def database():
        yield db

    live = Mock(return_value={"summary": {"open_jobs": 1}})
    monkeypatch.setattr(stats, "session", database)
    monkeypatch.setattr(stats, "database_stats", live)
    monkeypatch.setattr(stats, "_stored", None)
    assert stats.stats_snapshot() == {"summary": {"open_jobs": 1}}  # no snapshot yet: live
    stats.save_snapshot()
    statement = db.execute.call_args.args[0]
    assert list(statement.compile().params.values()).count(stored["data"]) == 1
    assert "data = excluded.data" in str(statement.compile())
    assert stats.stats_snapshot() == {"summary": {"open_jobs": 1}}
    assert live.call_count == 2  # once for the fallback, once for the save; none after
    stats.stats_snapshot()
    assert reads.count("data") == 1  # 33 MB: read once per stored snapshot
    live.return_value = {"summary": {"open_jobs": 2}}
    stats.save_snapshot()
    assert stats.stats_snapshot() == {"summary": {"open_jobs": 2}}


def test_boards_are_filtered_sorted_and_paged():
    def board(name, open_jobs=0, seen=None, **other):
        return {
            "name": name,
            "source": "generic",
            "enabled": True,
            "last_crawl_status": "success",
            "error_code": None,
            "open_jobs_from_board": open_jobs,
            "last_run_seen": seen,
            **other,
        }

    data = {
        "boards_total": 99,
        "boards": [
            board("Zahnrad AG", 5, 2),
            board("Ärztehaus", 9),
            board("Bau GmbH", 7, 1, source="personio", last_crawl_status="failed:CrawlDenied"),
            board("Alt GmbH", enabled=False, last_crawl_status="failed", error_code="TenantGone"),
        ],
    }

    def names(**filters):
        page = stats.stats_page(data, stats.BoardFilters(**filters))
        assert page["boards_matching"] == len(page["boards"]) and page["boards_total"] == 99
        assert page["sources"] == ["generic", "personio"]  # all, or a choice couldn't be changed
        return [row["name"].split()[0] for row in page["boards"]]

    assert names() == ["Ärztehaus", "Bau", "Zahnrad", "Alt"]  # most open jobs first
    assert names(sort="name") == ["Alt", "Ärztehaus", "Bau", "Zahnrad"]
    assert names(sort="last_run_seen")[:2] == ["Bau", "Zahnrad"]  # no value: last, both ways
    assert names(sort="-last_run_seen")[:2] == ["Zahnrad", "Bau"]
    assert names(q=" ÄRZTE ") == ["Ärztehaus"] and names(q="tenantgone") == ["Alt"]
    assert names(status="failed") == ["Bau", "Alt"]
    assert names(status="failed", enabled=True) == ["Bau"] == names(source="personio")
    assert names(q="nichts") == []
    with pytest.raises(ValueError):
        stats.BoardFilters(sort="id")

    data["boards"] = [board(f"B{n}", 200 - n) for n in range(120)]
    last = stats.stats_page(data, stats.BoardFilters(page=9))  # past the end: the last page
    assert (last["page"], last["pages"], last["boards_matching"]) == (3, 3, 120)
    assert [row["name"] for row in last["boards"]] == [f"B{n}" for n in range(100, 120)]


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
