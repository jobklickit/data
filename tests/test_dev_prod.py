import os
import runpy
import subprocess
from contextlib import nullcontext
from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException
from sqlalchemy.engine import make_url

from jobsearch import db
from jobsearch.api import auth
from jobsearch.config import settings


def test_private_socket_credentials_are_encoded_and_isolated(monkeypatch):
    launcher = runpy.run_path("scripts/dev_prod.py")
    monkeypatch.delenv("SEMANTIC_SEARCH", raising=False)
    monkeypatch.setenv("DATABASE_URL", "postgresql://localhost/other")
    password = "test#:@/?$%+"
    env = launcher["api_environment"]("/tmp/test-dir", password, "1")
    url = make_url(env["DATABASE_URL"])
    assert url.password == password
    assert url.host is None and url.query["host"] == "/tmp/test-dir"
    assert env["DEV_READ_ONLY"] == env["SEMANTIC_SEARCH"] == "1"
    assert env["FRONTEND_DEV_URL"] == "http://127.0.0.1:5175"


def test_read_only_connections_and_rate_limits(monkeypatch):
    monkeypatch.setattr(settings(), "dev_read_only", True)
    create = MagicMock()
    monkeypatch.setattr(db, "create_engine", create)
    db.engine.__wrapped__()
    assert "default_transaction_read_only=on" in create.call_args.kwargs["connect_args"]["options"]
    session = MagicMock()
    monkeypatch.setattr(auth, "_local_counts", {})
    monkeypatch.setattr(auth, "_local_minute", -1)
    monkeypatch.setattr(auth.time, "time", lambda: 60)
    auth.rate_limit(session, "test", 1)
    with pytest.raises(HTTPException) as limited:
        auth.rate_limit(session, "test", 1)
    assert limited.value.status_code == 429
    monkeypatch.setattr(auth.time, "time", lambda: 120)
    auth.rate_limit(session, "test", 1)
    assert not session.mock_calls


def test_dev_index_cache_round_trips_and_rejects_other_code(monkeypatch, tmp_path):
    from jobsearch import index

    path = tmp_path / "index.pickle"
    monkeypatch.setattr(settings(), "dev_index_cache", str(path))
    ix = index.Index()
    ix.count = 3
    index.to_cache(ix)
    cached = index.from_cache()
    assert cached is not None and cached.count == 3
    path.chmod(0o666)
    assert index.from_cache() is None
    path.chmod(0o600)
    monkeypatch.setattr(index, "cache_key", lambda: b"other code")
    assert index.from_cache() is None
    monkeypatch.setattr(settings(), "dev_index_cache", "")
    assert index.from_cache() is None


@pytest.mark.parametrize("available,device", [(True, "mps"), (False, "cpu")])
def test_embedding_worker_uses_production_model_and_socket(monkeypatch, available, device):
    launcher = runpy.run_path("scripts/dev_prod.py")
    monkeypatch.setenv("DATABASE_URL", "postgresql://localhost/other")
    monkeypatch.setenv("EMBEDDING_INPUT", "focused")
    monkeypatch.setenv("EMBEDDING_MODEL", "local")
    monkeypatch.delenv("EMBEDDING_DEVICE", raising=False)
    monkeypatch.delenv("EMBEDDING_BATCH_SIZE", raising=False)
    env = launcher["embedding_environment"](
        "/tmp/private", "p@ss#", {"EMBEDDING_MODEL": "production"}, available
    )
    assert env["EMBEDDING_BATCH_SIZE"] == ("32" if available else "16")
    assert env["EMBEDDING_DEVICE"] == device and env["DEV_READ_ONLY"] == "0"
    assert env["EMBEDDING_MODEL"] == "production" and env["EMBEDDING_INPUT"] == "current"
    url = make_url(env["DATABASE_URL"])
    assert url.password == "p@ss#" and url.query["host"] == "/tmp/private"


def test_embedding_reconnects_on_tunnel_loss_and_database_disconnect(monkeypatch):
    run = runpy.run_path("scripts/dev_prod.py")["run_embeddings"]
    tunnel = MagicMock(side_effect=[nullcontext((f"/tmp/test-{i}", MagicMock())) for i in range(3)])
    workers = [MagicMock() for _ in range(3)]
    workers[0].wait.side_effect = subprocess.TimeoutExpired("embed", 1)
    workers[1].wait.return_value = os.EX_TEMPFAIL
    workers[2].wait.return_value = 0
    launch = MagicMock(side_effect=[nullcontext(w) for w in workers])
    sleep = MagicMock()
    monkeypatch.setitem(run.__globals__, "tunnel", tunnel)
    monkeypatch.setitem(run.__globals__, "process", launch)
    monkeypatch.setattr("time.sleep", sleep)
    monkeypatch.setenv("EMBEDDING_BATCH_SIZE", "8")
    run("host", "password", {}, True)
    assert [c.args[0] for c in sleep.call_args_list] == [5, 10]
    assert tunnel.call_count == 3
    for i, call in enumerate(launch.call_args_list):
        env = call.kwargs["env"]
        assert make_url(env["DATABASE_URL"]).query["host"] == f"/tmp/test-{i}"
        assert env["EMBEDDING_BATCH_SIZE"] == "8"


@pytest.mark.parametrize("status,attempts", [(1, 1), (os.EX_TEMPFAIL, 7)])
def test_embedding_retry_limit(monkeypatch, status, attempts):
    run = runpy.run_path("scripts/dev_prod.py")["run_embeddings"]
    worker = MagicMock()
    worker.wait.return_value = status
    monkeypatch.setitem(run.__globals__, "tunnel", lambda host: nullcontext(("/tmp/test", None)))
    monkeypatch.setitem(run.__globals__, "process", lambda *a, **kw: nullcontext(worker))
    monkeypatch.setattr("time.sleep", MagicMock())
    with pytest.raises(SystemExit) as stopped:
        run("host", "password", {}, True)
    assert stopped.value.code and worker.wait.call_count == attempts


@pytest.mark.parametrize(
    "state,status", [(None, os.EX_TEMPFAIL), ("08006", os.EX_TEMPFAIL), ("28P01", 1)]
)
def test_embedding_errors_hide_bulk_sql(monkeypatch, caplog, state, status):
    from sqlalchemy.exc import OperationalError

    from jobsearch import cli, embeddings

    class DatabaseError(Exception):
        sqlstate = state

    original = DatabaseError("private data")
    error = OperationalError("INSERT INTO job_embeddings", {}, original)
    monkeypatch.setattr("sys.argv", ["jobdata", "embed"])
    monkeypatch.setattr(embeddings, "Encoder", MagicMock())
    monkeypatch.setattr(embeddings, "embed_pending", MagicMock(side_effect=error))
    with pytest.raises(SystemExit) as stopped:
        cli.main()
    assert stopped.value.code == status
    assert "Committed pages" in caplog.text
    assert "INSERT" not in caplog.text and "private data" not in caplog.text


def test_discovery_writes_through_the_tunnel_and_reports_its_status(monkeypatch):
    run = runpy.run_path("scripts/dev_prod.py")["discover_skills"]
    worker = MagicMock()
    worker.wait.return_value = 1
    launch = MagicMock(return_value=nullcontext(worker))
    monkeypatch.setitem(run.__globals__, "tunnel", lambda host: nullcontext(("/tmp/test", None)))
    monkeypatch.setitem(run.__globals__, "process", launch)
    monkeypatch.setenv("DEV_READ_ONLY", "1")
    assert run("host", "password") == 1
    assert launch.call_args.args[0][-1] == "discover-skills"
    env = launch.call_args.kwargs["env"]
    assert make_url(env["DATABASE_URL"]).query["host"] == "/tmp/test"
    assert env["DEV_READ_ONLY"] == "0"


def test_mac_prevents_idle_sleep_until_worker_exits(monkeypatch, capsys):
    battery = subprocess.CompletedProcess([], 0, "Now drawing from 'Battery Power'")
    monkeypatch.setattr(subprocess, "run", MagicMock(return_value=battery))
    main = runpy.run_path("scripts/dev_prod.py")["main"]
    monkeypatch.setattr("sys.argv", ["dev_prod.py", "--embed"])
    monkeypatch.setattr("sys.platform", "darwin")
    monkeypatch.setitem(main.__globals__["sys"].modules, "torch", MagicMock())
    monkeypatch.setenv("PROD_SSH", "host")
    monkeypatch.setitem(
        main.__globals__, "dotenv_values", lambda *a, **kw: {"POSTGRES_PASSWORD": "test"}
    )
    guard = MagicMock()
    launch = MagicMock(return_value=guard)
    monkeypatch.setitem(main.__globals__, "process", launch)
    monkeypatch.setitem(
        main.__globals__, "run_embeddings", MagicMock(side_effect=KeyboardInterrupt)
    )
    with pytest.raises(KeyboardInterrupt):
        main()
    launch.assert_called_once_with(["caffeinate", "-i", "-w", str(os.getpid())])
    guard.__exit__.assert_called_once()
    assert "running on battery" in capsys.readouterr().err


def test_mac_power_check_is_quiet_on_ac_and_optional(monkeypatch, capsys):
    check = runpy.run_path("scripts/dev_prod.py")["warn_on_battery"]
    ac = subprocess.CompletedProcess([], 0, "Now drawing from 'AC Power'")
    monkeypatch.setattr(
        subprocess,
        "run",
        MagicMock(side_effect=[ac, subprocess.TimeoutExpired("pmset", 3), FileNotFoundError()]),
    )
    check()
    assert not capsys.readouterr().err
    for _ in range(2):
        check()
        assert "Could not check power source" in capsys.readouterr().err
