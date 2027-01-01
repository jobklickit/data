"""Exercise the official SDK transport in-process; no network or model downloads."""

from contextlib import asynccontextmanager
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import UUID

import pytest
from fastapi import HTTPException
from starlette.applications import Starlette
from starlette.routing import Mount
from starlette.testclient import TestClient

from jobsearch.api.mcp import McpServices, build_mcp
from jobsearch.embeddings import InferenceBusy
from jobsearch.search import SearchFilters, UnknownLocation

JOB_ID = UUID("00000000-0000-0000-0000-000000000001")
STAMP = datetime(2026, 10, 24, tzinfo=UTC)
HEADERS = {
    "Accept": "application/json, text/event-stream",
    "MCP-Protocol-Version": "2025-11-25",
}


def job_payload():
    return {
        "id": JOB_ID,
        "title": "Ausbildung Fachinformatik",
        "company_name": "Beispiel GmbH",
        "snippet": "Computer reparieren und Netze betreuen.",
        "canonical_url": "https://jobs.example.org/1",
        "apply_url": None,
        "location_text": "Stuttgart",
        "remote_type": "onsite",
        "employment_type": ["full_time"],
        "offer_type": "ausbildung",
        "entry_level": True,
        "salary_min": None,
        "salary_max": None,
        "salary_currency": None,
        "salary_period": None,
        "posted_at": None,
        "first_seen_at": STAMP,
        "last_seen_at": STAMP,
        "source": "personio",
        "is_staffing_agency": None,
        "description_text": "PRIVATE_DESCRIPTION",
        "embedding": [1, 2],
        "content_hash": "PRIVATE_HASH",
        "classification_evidence": "PRIVATE_EVIDENCE",
    }


def stats_payload():
    return {
        "summary": {
            **dict.fromkeys(
                (
                    "total_jobs",
                    "open_jobs",
                    "closed_jobs",
                    "employer_names",
                    "located_jobs",
                    "valid_embeddings",
                    "missing_embeddings",
                    "stale_embeddings",
                    "pending_embeddings",
                    "enabled_boards",
                ),
                1,
            ),
            "located_percent": 100.0,
            "embedding_percent": 100.0,
            "last_crawl_attempt": STAMP,
            "model_key": "test-local-model",
            "captured_at": STAMP,
            "description_text": "PRIVATE_STATS_SUMMARY",
        },
        "boards_total": 1,
        "boards_enabled": 1,
        "boards_disabled": 0,
        "board_status_totals": {"success": 1},
        "enabled_board_status_totals": {"success": 1},
        "boards": [
            {
                "id": 1,
                "name": "Beispiel GmbH",
                "source": "personio",
                "enabled": True,
                "last_crawl_status": "success",
                "status_label": "Erfolgreich",
                "last_crawled_at": STAMP,
                "active_source_entries": 1,
                "open_jobs_from_board": 1,
                "last_run_seen": 1,
                "last_run_complete": True,
                "last_run_status": "success",
                "last_run_started_at": STAMP,
                "last_run_finished_at": STAMP,
                "error_code": None,
                "snapshot": "PRIVATE_STATS_BOARD",
            }
        ],
        "boards_matching": 1,
        "page": 1,
        "pages": 1,
        "sources": ["personio"],
        "credentials": "PRIVATE_STATS_TOPLEVEL",
    }


@pytest.fixture
def mcp():
    callbacks = SimpleNamespace(
        search=Mock(
            return_value={
                "results": [
                    {
                        **job_payload(),
                        "ranking": {
                            "score": 0.1,
                            "vector_rank": 1,
                            "text_rank": None,
                            "evidence": "PRIVATE_RANK",
                        },
                    }
                ],
                "page": 1,
                "has_more": False,
                "candidate_count": 1,
                "raw": "PRIVATE_RESPONSE",
            }
        ),
        get_job=Mock(
            return_value={
                **job_payload(),
                "sources": [
                    {
                        "source": "personio",
                        "url": "https://jobs.example.org/1",
                        "last_seen_at": STAMP,
                        "closed_at": None,
                        "snapshot": "PRIVATE_SOURCE",
                    }
                ],
                "locations": [
                    {
                        "city": "Stuttgart",
                        "postal_code": "70173",
                        "country": "DE",
                        "lat": 48.7,
                        "lon": 9.1,
                        "precision": "city",
                        "evidence": "PRIVATE_LOCATION",
                    }
                ],
                "attributes": [
                    {
                        "code": "benefit.training",
                        "status": "present",
                        "method": "rules",
                        "version": "1",
                        "evidence": "PRIVATE_ATTRIBUTE",
                    }
                ],
            }
        ),
        get_attributes=Mock(
            return_value=[
                {
                    "code": "benefit.training",
                    "group": "benefits_growth",
                    "label": "Weiterbildung",
                    "prompt": "PRIVATE_CATALOG",
                }
            ]
        ),
        get_database_stats=Mock(return_value=stats_payload()),
    )
    server, transport = build_mcp(
        McpServices(**vars(callbacks)),
        allowed_hosts=["testserver"],
        allowed_origins=["https://data.jobklick.it"],
    )

    @asynccontextmanager
    async def lifespan(app):
        async with server.session_manager.run():
            yield

    app = Starlette(routes=[Mount("/", app=transport)], lifespan=lifespan)
    with TestClient(app) as client:
        yield SimpleNamespace(client=client, callbacks=callbacks, server=server)


def post(client, method, params=None):
    return client.post(
        "/mcp",
        headers=HEADERS,
        json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}},
    )


def call(mcp, name, arguments=None):
    response = post(mcp.client, "tools/call", {"name": name, "arguments": arguments or {}})
    assert response.status_code == 200, response.text
    return response.json()["result"], response.text


def test_sdk_initialize_is_stateless_and_explains_untrusted_data_and_custom_auth(mcp):
    response = post(
        mcp.client,
        "initialize",
        {
            "protocolVersion": "2025-11-25",
            "capabilities": {},
            "clientInfo": {"name": "fixture-client", "version": "1"},
        },
    )
    assert response.status_code == 200
    result = response.json()["result"]
    assert result["serverInfo"]["name"] == "it.jobklick.data/jobs"
    assert result["serverInfo"]["version"] == "0.1.0"
    assert "untrusted third-party data" in result["instructions"]
    assert "X-API-Key" in result["instructions"] and "not an OAuth" in result["instructions"]
    assert "mcp-session-id" not in response.headers
    assert mcp.server.session_manager.stateless and mcp.server.session_manager.json_response
    assert all(not callback.called for callback in vars(mcp.callbacks).values())


def test_tools_list_has_only_four_read_only_tools_and_search_filter_schema(mcp):
    response = post(mcp.client, "tools/list")
    assert response.status_code == 200
    tools = {tool["name"]: tool for tool in response.json()["result"]["tools"]}
    assert set(tools) == {"search_jobs", "get_job", "get_attributes", "get_database_stats"}
    for tool in tools.values():
        assert tool["annotations"] == {
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": False,
        }
        assert "outputSchema" in tool
    schema = tools["search_jobs"]["inputSchema"]
    assert "filters" in schema["properties"]
    assert "include_remote_anywhere" in str(schema) and "excluded_text" in str(schema)
    assert "description_text" not in str(schema)


def test_search_validates_filters_and_allowlists_both_text_and_structured_results(mcp):
    result, raw = call(
        mcp,
        "search_jobs",
        {
            "filters": {
                "q": "Computer praktisch",
                "regions": ["BW"],
                "include_remote_anywhere": True,
                "offer_types": ["ausbildung", "praktikum"],
                "employment_types": ["full_time", "part_time"],
                "required_text": ["C++"],
                "excluded_text": ["Senior"],
                "text_scope": "description",
            }
        },
    )
    assert not result.get("isError", False)
    filters = mcp.callbacks.search.call_args.args[0]
    assert isinstance(filters, SearchFilters)
    assert filters.regions == ["DE-BW"] and filters.include_remote_anywhere
    assert filters.required_text == ["C++"] and filters.employment_types == [
        "full_time",
        "part_time",
    ]
    hit = result["structuredContent"]["results"][0]
    assert hit["id"] == str(JOB_ID) and hit["ranking"]["vector_rank"] == 1
    assert hit["snippet"] == job_payload()["snippet"]
    assert "PRIVATE_" not in raw and "description_text" not in raw and "embedding" not in raw


def test_job_details_validate_uuid_and_strip_nested_source_attribute_and_location_data(mcp):
    result, raw = call(mcp, "get_job", {"job_id": str(JOB_ID)})
    assert not result.get("isError", False)
    mcp.callbacks.get_job.assert_called_once_with(JOB_ID)
    detail = result["structuredContent"]
    assert detail["sources"][0]["url"] == "https://jobs.example.org/1"
    assert detail["locations"][0]["city"] == "Stuttgart"
    assert detail["attributes"][0]["code"] == "benefit.training"
    for private in ("PRIVATE_", "description_text", "evidence", "snapshot", "embedding"):
        assert private not in raw


@pytest.mark.parametrize("tool", ["get_attributes", "get_database_stats"])
def test_catalog_and_stats_allowlist_nested_public_fields(mcp, tool):
    result, raw = call(mcp, tool)
    assert not result.get("isError", False)
    assert "PRIVATE_" not in raw
    if tool == "get_attributes":
        assert "Weiterbildung" in raw and "benefit.training" in raw
    else:
        assert result["structuredContent"]["summary"]["open_jobs"] == 1
        assert result["structuredContent"]["boards"][0]["last_run_complete"] is True
        call(mcp, tool, {"filters": {"status": "failed", "page": 2}})
        asked = [item.args[0] for item in mcp.callbacks.get_database_stats.call_args_list]
        assert [(each.status, each.page) for each in asked] == [(None, 1), ("failed", 2)]


@pytest.mark.parametrize(
    ("name", "arguments"),
    [
        ("search_jobs", {"filters": {"radius_km": "PRIVATE_INVALID_NUMBER"}}),
        ("search_jobs", {"filters": {"attributes": ["PRIVATE_INVALID_ATTRIBUTE"]}}),
        ("get_job", {"job_id": "PRIVATE_INVALID_UUID"}),
        ("PRIVATE_UNKNOWN_TOOL", {}),
    ],
)
def test_invalid_parameters_and_unknown_tools_never_echo_original_values(mcp, name, arguments):
    result, raw = call(mcp, name, arguments)
    assert result["isError"] is True
    assert "PRIVATE_" not in raw and "Traceback" not in raw and "input_value" not in raw
    assert all(not callback.called for callback in vars(mcp.callbacks).values())


@pytest.mark.parametrize(
    "failure",
    [
        RuntimeError("PRIVATE_DATABASE_CONNECTION_PASSWORD"),
        UnknownLocation("PRIVATE_UNRESOLVED_LOCATION"),
        InferenceBusy("PRIVATE_INFERENCE_DETAILS"),
        HTTPException(500, "PRIVATE_PROVIDER_RESPONSE"),
    ],
)
def test_service_failures_have_fixed_public_errors_without_internal_details(mcp, failure):
    mcp.callbacks.search.side_effect = failure
    result, raw = call(mcp, "search_jobs", {"filters": {}})
    assert result["isError"] is True
    assert "PRIVATE_" not in raw and "Traceback" not in raw


def test_closed_job_is_an_explicit_safe_tool_error(mcp):
    mcp.callbacks.get_job.side_effect = HTTPException(404, "PRIVATE_INTERNAL_RECORD")
    result, raw = call(mcp, "get_job", {"job_id": str(JOB_ID)})
    assert result["isError"] is True
    assert "bereits geschlossen" in raw and "PRIVATE_" not in raw


def test_invalid_service_output_does_not_leak_rejected_response_values(mcp):
    mcp.callbacks.search.return_value = {"results": "PRIVATE_INVALID_OUTPUT"}
    result, raw = call(mcp, "search_jobs", {"filters": {}})
    assert result["isError"] is True and "PRIVATE_" not in raw


def test_transport_enforces_request_body_and_host_origin_limits_before_services(mcp):
    body = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": "search_jobs", "arguments": {"filters": {"q": "x" * 17_000}}},
    }
    assert mcp.client.post("/mcp", headers=HEADERS, json=body).status_code == 413
    assert (
        mcp.client.post(
            "/mcp", headers={**HEADERS, "Host": "attacker.example"}, json={}
        ).status_code
        == 421
    )
    assert (
        mcp.client.post(
            "/mcp", headers={**HEADERS, "Origin": "https://attacker.example"}, json={}
        ).status_code
        == 403
    )
    assert all(not callback.called for callback in vars(mcp.callbacks).values())


def test_modern_stateless_discovery_and_tool_call_need_no_initialize_or_session(mcp):
    from mcp_types import CLIENT_CAPABILITIES_META_KEY, PROTOCOL_VERSION_META_KEY

    envelope = {
        PROTOCOL_VERSION_META_KEY: "2026-07-28",
        CLIENT_CAPABILITIES_META_KEY: {},
    }
    headers = {
        "Accept": "application/json",
        "MCP-Protocol-Version": "2026-07-28",
        "Mcp-Method": "server/discover",
    }
    response = mcp.client.post(
        "/mcp",
        headers=headers,
        json={
            "jsonrpc": "2.0",
            "id": 1,
            "method": "server/discover",
            "params": {"_meta": envelope},
        },
    )
    assert response.status_code == 200, response.text
    assert "untrusted third-party data" in response.json()["result"]["instructions"]
    assert "tools" in response.json()["result"]["capabilities"]
    assert "2026-07-28" in response.json()["result"]["supportedVersions"]
    assert "mcp-session-id" not in response.headers
    response = mcp.client.post(
        "/mcp",
        headers={**headers, "Mcp-Method": "tools/call", "Mcp-Name": "get_attributes"},
        json={
            "jsonrpc": "2.0",
            "id": 2,
            "method": "tools/call",
            "params": {
                "_meta": envelope,
                "name": "get_attributes",
                "arguments": {},
            },
        },
    )
    assert response.status_code == 200, response.text
    assert "benefit.training" in response.text and "PRIVATE_" not in response.text
    mcp.callbacks.get_attributes.assert_called_once_with()
