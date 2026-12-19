import runpy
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
    env = launcher["embedding_environment"](
        "/tmp/private", "p@ss#", {"EMBEDDING_MODEL": "production"}, available
    )
    assert env["EMBEDDING_DEVICE"] == device and env["DEV_READ_ONLY"] == "0"
    assert env["EMBEDDING_MODEL"] == "production" and env["EMBEDDING_INPUT"] == "current"
    url = make_url(env["DATABASE_URL"])
    assert url.password == "p@ss#" and url.query["host"] == "/tmp/private"
