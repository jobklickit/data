"""MCP integration through the real FastAPI middleware and application lifespan."""

from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from jobsearch.api import app as app_module
from jobsearch.api import auth
from jobsearch.search import SearchFilters

RPC_HEADERS = {
    "Accept": "application/json, text/event-stream",
    "MCP-Protocol-Version": "2025-11-25",
}


@pytest.fixture
def host(monkeypatch):
    db = Mock()
    sessions = []
    encoders = []

    @contextmanager
    def local_session():
        sessions.append(db)
        yield db

    def encoder_factory():
        encoder = Mock(name=f"encoder-{len(encoders)}")
        encoders.append(encoder)
        return encoder

    def authorize(key):
        if key is None:
            raise HTTPException(401, "API-Schlüssel erforderlich")
        if key == "limited-fixture-key":
            raise HTTPException(429, "Zu viele Anfragen", headers={"Retry-After": "17"})
        if key != "valid-fixture-key":
            raise HTTPException(401, "Ungültiger API-Schlüssel")

    def retrieve(connection, encoder, filters, **_):
        return {"results": [], "page": filters.page, "has_more": False, "candidate_count": 0}

    authorization = Mock(side_effect=authorize)
    budget = Mock()
    retrieval = Mock(side_effect=retrieve)
    monkeypatch.setattr(app_module.settings(), "semantic_search", True)
    monkeypatch.setattr(app_module, "QueryEncoder", encoder_factory)
    monkeypatch.setattr(app_module, "session", local_session)
    monkeypatch.setattr(auth, "session", local_session)
    monkeypatch.setattr(app_module, "require_key", authorization)
    monkeypatch.setattr(app_module, "check_ip_budget", budget)
    monkeypatch.setattr(app_module, "search", retrieval)
    return SimpleNamespace(
        app=app_module.app,
        db=db,
        sessions=sessions,
        encoders=encoders,
        authorization=authorization,
        budget=budget,
        retrieval=retrieval,
    )


def rpc(client, method="tools/list", params=None, key="valid-fixture-key", headers=None):
    request_headers = {**RPC_HEADERS, **(headers or {})}
    if key is not None:
        request_headers["X-API-Key"] = key
    return client.post(
        "/mcp",
        headers=request_headers,
        follow_redirects=False,
        json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}},
    )


def test_public_discovery_and_server_card_bypass_authentication_quotas_and_database(host):
    with TestClient(host.app, base_url="http://localhost") as client:
        for path in (
            "/llms.txt",
            "/auth.md",
            "/docs/api.md",
            "/.well-known/api-catalog",
            "/mcp/server-card",
            "/.well-known/mcp/server-card.json",
            "/.well-known/agent-skills/index.json",
            "/.well-known/ard.json",
        ):
            response = client.get(path)
            assert response.status_code == 200, path
            assert "valid-fixture-key" not in response.text
        host.authorization.assert_not_called()
        host.budget.assert_not_called()
        host.retrieval.assert_not_called()
        assert not host.sessions
        assert len(host.encoders) == 1  # lifespan prepares one shared local encoder
        host.encoders[0].query.assert_not_called()


@pytest.mark.parametrize(
    ("key", "status"), [(None, 401), ("bad-fixture-key", 401), ("limited-fixture-key", 429)]
)
def test_authentication_and_key_quota_reject_before_sdk_services(host, key, status):
    with TestClient(host.app, base_url="http://localhost") as client:
        response = rpc(client, key=key)
        assert response.status_code == status
        assert response.headers["Cache-Control"] == "no-store"
        if status == 429:
            assert response.headers["Retry-After"] == "17"
        host.authorization.assert_called_once_with(key)
        host.budget.assert_called_once()
        host.retrieval.assert_not_called()
        assert not host.sessions


def test_ip_budget_can_reject_before_key_validation_or_protocol_processing(host):
    host.budget.side_effect = HTTPException(429, "Bitte warten", headers={"Retry-After": "11"})
    with TestClient(host.app, base_url="http://localhost") as client:
        response = rpc(client)
        assert response.status_code == 429 and response.headers["Retry-After"] == "11"
        host.authorization.assert_not_called()
        host.retrieval.assert_not_called()
        assert not host.sessions


def test_exact_mcp_endpoint_uses_existing_encoder_and_normalized_filters_without_redirect(host):
    with TestClient(host.app, base_url="http://localhost") as client:
        listing = rpc(client)
        assert listing.status_code == 200 and "Location" not in listing.headers
        assert not listing.history
        assert {tool["name"] for tool in listing.json()["result"]["tools"]} == {
            "search_jobs",
            "get_job",
            "get_attributes",
            "get_database_stats",
        }
        response = rpc(
            client,
            "tools/call",
            {
                "name": "search_jobs",
                "arguments": {
                    "filters": {
                        "q": "Computer praktisch ohne Studium",
                        "regions": ["BW"],
                        "include_remote_anywhere": True,
                        "offer_types": ["ausbildung", "praktikum"],
                        "employment_types": ["full_time", "part_time"],
                        "required_text": ["C++"],
                        "excluded_text": ["Senior"],
                        "text_scope": "description",
                        "page": 2,
                    }
                },
            },
        )
        assert response.status_code == 200, response.text
        result = response.json()["result"]
        assert not result.get("isError", False)
        assert result["structuredContent"]["page"] == 2
        connection, encoder, filters = host.retrieval.call_args.args
        assert connection is host.db and encoder is host.app.state.encoder
        assert len(host.encoders) == 1 and encoder is host.encoders[0]
        assert isinstance(filters, SearchFilters)
        assert filters.regions == ["DE-BW"] and filters.include_remote_anywhere
        assert filters.offer_types == ["ausbildung", "praktikum"]
        assert filters.employment_types == ["full_time", "part_time"]
        assert filters.required_text == ["C++"] and filters.excluded_text == ["Senior"]
        assert filters.text_scope == "description" and filters.page == 2
        assert response.headers["Cache-Control"] == "no-store"
        assert "mcp-session-id" not in response.headers
        assert host.authorization.call_count == 2 and host.budget.call_count == 2
        assert host.sessions == [host.db]


@pytest.mark.parametrize("method", ["GET", "DELETE"])
@pytest.mark.parametrize("path", ["/mcp", "/mcp/"])
def test_stateless_transport_rejects_idle_get_and_delete_streams_immediately(host, method, path):
    with TestClient(host.app, base_url="http://localhost") as client:
        response = client.request(method, path, headers=RPC_HEADERS)
        assert response.status_code == 405
        assert response.headers["Allow"] == "POST"
        host.authorization.assert_not_called()
        host.retrieval.assert_not_called()
        assert not host.sessions


@pytest.mark.parametrize(
    ("headers", "status"),
    [
        ({"Host": "attacker.example"}, 421),
        ({"Origin": "https://attacker.example"}, 403),
        ({"Origin": "http://localhost"}, 200),
    ],
)
def test_sdk_enforces_host_and_origin_after_host_authentication(host, headers, status):
    with TestClient(host.app, base_url="http://localhost") as client:
        response = rpc(client, headers=headers)
        assert response.status_code == status
        host.authorization.assert_called_once_with("valid-fixture-key")
        host.retrieval.assert_not_called()
        assert not host.sessions


def test_repeated_host_lifespans_create_fresh_sdk_managers_and_one_encoder_each(host):
    transports = []
    for index in range(2):
        with TestClient(host.app, base_url="http://localhost") as client:
            transports.append(host.app.state.mcp_http)
            response = rpc(client)
            assert response.status_code == 200
            assert len(host.encoders) == index + 1
            assert host.app.state.encoder is host.encoders[index]
    assert transports[0] is not transports[1]
    assert host.encoders[0] is not host.encoders[1]
    assert not host.sessions
