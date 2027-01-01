from contextlib import contextmanager
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import MagicMock
from urllib.parse import parse_qs, urlsplit
from uuid import UUID

import pytest
from fastapi import HTTPException
from fastapi.responses import HTMLResponse
from fastapi.testclient import TestClient

from jobsearch.api import app as app_module
from jobsearch.api import auth
from jobsearch.db.models import Job
from jobsearch.embeddings import InferenceBusy
from jobsearch.search import UnknownLocation

JOB_ID = UUID("00000000-0000-0000-0000-000000000001")
STAMP = datetime(2026, 10, 24, 8, tzinfo=UTC)


def test_static_cache_headers_survive_conditional_requests_and_errors_do_not_cache(
    web, monkeypatch
):
    monkeypatch.setattr(app_module.frontend, "dev_origin", lambda: "")
    response = web.client.get("/static/style.css")
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "public, max-age=300, must-revalidate"
    conditional = web.client.get(
        "/static/style.css", headers={"If-None-Match": response.headers["ETag"]}
    )
    assert conditional.status_code == 304
    assert conditional.headers["Cache-Control"] == response.headers["Cache-Control"]
    assert web.client.get("/static/missing.css").headers["Cache-Control"] == "no-store"


@pytest.mark.parametrize("path", ["/", "/web/config", "/health"])
def test_proxy_facing_dynamic_responses_remain_uncacheable(web, path):
    response = web.client.get(path)
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "no-store"


def test_anonymous_search_is_briefly_cacheable(web):
    response = web.client.get("/web/search")
    assert response.status_code == 200
    assert response.headers["Cache-Control"] == "public, max-age=60"


def test_markdown_search_returns_live_public_results_and_same_encoder(web):
    web.retrieval.side_effect = None
    web.retrieval.return_value = {
        "results": [public_hit(description_text="PRIVATE_DESCRIPTION", embedding=[1, 2])],
        "page": 1,
        "has_more": False,
        "candidate_count": 1,
    }
    response = web.client.get(
        "/?q=Computer&regions=DE-BW&include_remote_anywhere=true",
        headers={"Accept": "text/markdown"},
    )
    assert response.status_code == 200
    assert response.headers["Content-Type"].startswith("text/markdown")
    assert response.headers["Vary"] == "Accept"
    assert "Ausbildung Fachinformatik" in response.text
    assert "https://example.org/jobs/1" in response.text
    assert "PRIVATE_DESCRIPTION" not in response.text
    assert "embedding" not in response.text
    _, encoder, filters = web.retrieval.call_args.args
    assert encoder is web.encoder
    assert filters.regions == ["DE-BW"] and filters.include_remote_anywhere


def test_markdown_validation_is_useful_without_javascript(web):
    response = web.client.get("/?latitude=nope&longitude=9", headers={"Accept": "text/markdown"})
    assert response.status_code == 422
    assert response.headers["Content-Type"].startswith("text/markdown")
    assert "Breitengrad" in response.text
    web.retrieval.assert_not_called()


@pytest.mark.parametrize("path", ["/", "/statistik", "/api", "/info"])
def test_html_and_markdown_discovery_headers_are_explicit_and_not_request_host_controlled(
    web, path
):
    response = web.client.get(path, headers={"Host": "attacker.example"})
    assert response.status_code == 200
    assert response.headers["Vary"] == "Accept"
    assert 'rel="api-catalog"' in response.headers["Link"]
    assert "attacker.example" not in response.headers["Link"]
    assert "ai-train=no" in response.headers["Content-Signal"]


def test_statistics_and_documentation_markdown_do_not_require_a_browser(web):
    stats = web.client.get("/statistik", headers={"Accept": "text/markdown"})
    assert stats.status_code == 200 and "198" in stats.text
    assert "INTERNAL_STATS_SECRET" not in stats.text
    docs = web.client.get("/api", headers={"Accept": "text/markdown"})
    assert docs.status_code == 200 and "/mcp" in docs.text and "X-API-Key" in docs.text


def public_hit(**overrides):
    return {
        "id": JOB_ID,
        "title": "Ausbildung Fachinformatik",
        "company_name": "Beispiel GmbH",
        "snippet": "Netzwerke kennenlernen und Computer einrichten.",
        "canonical_url": "https://example.org/jobs/1",
        "apply_url": None,
        "location_text": "Stuttgart",
        "remote_type": "unknown",
        "employment_type": [],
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
        "ranking": {"score": 0.01, "vector_rank": 1, "text_rank": None},
        **overrides,
    }


def statistics_payload():
    return {
        "summary": {
            "total_jobs": 202,
            "open_jobs": 198,
            "closed_jobs": 4,
            "employer_names": 17,
            "located_jobs": 180,
            "valid_embeddings": 190,
            "missing_embeddings": 6,
            "stale_embeddings": 2,
            "pending_embeddings": 8,
            "located_percent": 180 / 198 * 100,
            "embedding_percent": 190 / 198 * 100,
            "enabled_boards": 20,
            "last_crawl_attempt": STAMP.isoformat(),
            "model_key": "test-local-encoder",
            "captured_at": STAMP.isoformat(),
        },
        "boards_total": 20,
        "boards_enabled": 20,
        "boards_disabled": 0,
        "board_status_totals": {"success": 20},
        "enabled_board_status_totals": {"success": 20},
        "boards": [
            {
                "id": 1,
                "name": "Beispiel GmbH",
                "source": "personio",
                "enabled": True,
                "last_crawl_status": "partial",
                "status_label": "Teilweise eingelesen",
                "last_crawled_at": STAMP.isoformat(),
                "last_run_finished_at": STAMP.isoformat(),
                "error_code": None,
                "active_source_entries": 37,
                "open_jobs_from_board": 35,
                "last_run_seen": 12,
                "last_run_complete": False,
                "last_run_status": "partial",
                "description_text": "INTERNAL_STATS_SECRET",
            }
        ],
    }


@pytest.fixture
def web(monkeypatch):
    db = MagicMock()
    db.scalar.return_value = SimpleNamespace(id=JOB_ID, requests_per_minute=30)
    db.execute.return_value = []
    db.scalars.return_value = []

    @contextmanager
    def local_session():
        yield db

    encoder = MagicMock()
    monkeypatch.setattr(app_module.settings(), "semantic_search", True)
    monkeypatch.setattr(app_module, "QueryEncoder", lambda: encoder)
    monkeypatch.setattr(app_module, "session", local_session)
    monkeypatch.setattr(auth, "session", local_session)
    monkeypatch.setattr(auth, "rate_limit", lambda db, identity, limit: None)
    monkeypatch.setattr(app_module, "check_ip_budget", lambda request: None)
    statistics = MagicMock(return_value=statistics_payload())
    summary = MagicMock(return_value=statistics_payload()["summary"])
    monkeypatch.setattr(app_module, "stats_snapshot", statistics)
    monkeypatch.setattr(app_module, "stored_summary", summary)
    monkeypatch.setattr(app_module, "_minute_cache", {})
    areas = MagicMock(return_value=[])
    monkeypatch.setattr(app_module, "search_areas", areas)

    def retrieve(db, encoder, filters, **_):
        return {"results": [], "page": filters.page, "has_more": False, "candidate_count": 0}

    retrieval = MagicMock(side_effect=retrieve)
    monkeypatch.setattr(app_module, "search", retrieval)
    monkeypatch.setattr(
        app_module.frontend,
        "serve_frontend",
        lambda request, config_json: HTMLResponse('<html lang="de"><div id="app"></div></html>'),
    )
    app_module.app.openapi_schema = None
    with TestClient(app_module.app) as client:
        yield SimpleNamespace(
            client=client,
            db=db,
            retrieval=retrieval,
            encoder=encoder,
            statistics=statistics,
            summary=summary,
            areas=areas,
        )
    app_module.app.openapi_schema = None


@pytest.mark.parametrize(
    "path", ["/api/v1/search?q=IT", f"/api/v1/jobs/{JOB_ID}", "/api/v1/attributes"]
)
def test_all_public_api_routes_require_a_key(web, path):
    response = web.client.get(path)
    assert response.status_code == 401
    assert "API-Schlüssel" in response.json()["detail"]
    web.retrieval.assert_not_called()


def test_invalid_api_key_is_rejected_before_search(web):
    web.db.scalar.return_value = None
    response = web.client.get("/api/v1/search?q=IT", headers={"X-API-Key": "invalid-test-key"})
    assert response.status_code == 401
    web.retrieval.assert_not_called()


def test_attribute_catalog_exposes_stable_codes_and_german_labels(web):
    response = web.client.get("/api/v1/attributes", headers={"X-API-Key": "test-key"})
    assert response.status_code == 200
    values = {row["code"]: row for row in response.json()}
    assert values["benefit.public_transport"]["label"] == "Öffi-Tickets"
    assert values["career.junior"]["group"] == "career"
    assert all(set(row) == {"code", "group", "label"} for row in values.values())


def test_unknown_attribute_filter_is_rejected_before_retrieval(web):
    response = web.client.get(
        "/api/v1/search",
        params={"attributes": "unknown.invalid"},
        headers={"X-API-Key": "test-key"},
    )
    assert response.status_code == 422
    web.retrieval.assert_not_called()


def test_response_model_drops_internal_fields_even_if_service_accidentally_returns_them(web):
    web.retrieval.side_effect = None
    web.retrieval.return_value = {
        "results": [
            public_hit(
                description_text="INTERNAL_ONLY", embedding=[1.0], content_hash="internal-hash"
            )
        ],
        "page": 1,
        "has_more": False,
        "candidate_count": 1,
        "raw_response": "INTERNAL_ONLY",
    }
    response = web.client.get("/api/v1/search?q=IT", headers={"X-API-Key": "test-key"})
    assert response.status_code == 200
    assert response.json()["results"][0]["snippet"] == public_hit()["snippet"]
    assert response.json()["results"][0]["ranking"]["vector_rank"] == 1
    for forbidden in (
        "description_text",
        "embedding",
        "content_hash",
        "INTERNAL_ONLY",
        "raw_response",
    ):
        assert forbidden not in response.text


def test_job_detail_uses_metadata_allowlist_and_original_source_links(web):
    values = public_hit()
    values.pop("ranking")
    job = Job(
        **values,
        description_text="INTERNAL_ONLY",
        content_hash="private",
        exact_hash="private",
        classification_evidence="rule",
    )
    web.db.get.return_value = job
    web.db.execute.return_value = [
        (
            SimpleNamespace(canonical_url=job.canonical_url, last_seen_at=STAMP, closed_at=None),
            "personio",
        )
    ]
    response = web.client.get(f"/api/v1/jobs/{JOB_ID}", headers={"X-API-Key": "test-key"})
    assert response.status_code == 200
    body = response.json()
    assert body["sources"][0]["url"] == job.canonical_url
    assert body["locations"] == []
    assert "description_text" not in body
    assert "INTERNAL_ONLY" not in response.text


def test_closed_job_is_not_publicly_available(web):
    web.db.get.return_value = SimpleNamespace(closed_at=STAMP)
    response = web.client.get(f"/api/v1/jobs/{JOB_ID}", headers={"X-API-Key": "test-key"})
    assert response.status_code == 404


def detail_record(**changes):
    values = public_hit(**changes)
    values.pop("ranking")
    return Job(
        **values,
        description_text="INTERNAL_FULL_JOB_DESCRIPTION",
        content_hash="INTERNAL_CONTENT_HASH",
        exact_hash="INTERNAL_EXACT_HASH",
        classification_evidence="private rule evidence",
    )


def test_inference_capacity_error_has_retry_guidance(web):
    web.retrieval.side_effect = InferenceBusy("busy")
    response = web.client.get("/api/v1/search?q=IT", headers={"X-API-Key": "test-key"})
    assert response.status_code == 503
    assert response.headers["Retry-After"] == "1"


@pytest.mark.parametrize(
    "path", ["/", "/statistik", "/merkliste", "/api", "/info", f"/jobs/{JOB_ID}"]
)
def test_known_frontend_routes_serve_shell_without_filter_or_database_work(web, path):
    response = web.client.get(path, params={"radius_km": "invalid"})
    assert response.status_code == 200
    assert '<div id="app">' in response.text
    assert "set-cookie" not in response.headers
    assert response.headers["Referrer-Policy"] == "no-referrer"
    assert "script-src 'self'" in response.headers["Content-Security-Policy"]
    web.db.get.assert_not_called()
    web.retrieval.assert_not_called()
    web.statistics.assert_not_called()
    web.summary.assert_not_called()


def test_unknown_pages_are_the_websites_404_and_old_api_pages_moved(web):
    page = web.client.get("/gibt-es-nicht", headers={"Accept": "text/html"})
    assert page.status_code == 404 and '<div id="app">' in page.text
    assert '<div id="app">' not in web.client.get("/gibt-es-nicht").text
    for old, new in {"/docs": "/api", "/docs/api.md": "/api.md"}.items():
        moved = web.client.get(old, follow_redirects=False)
        assert moved.status_code == 308 and moved.headers["Location"] == new


def test_the_info_texts_are_one_page_and_their_old_addresses_lead_there(web):
    text = web.client.get("/info", headers={"Accept": "text/markdown"}).text
    assert all(f"# {title}\n" in text for title in ("Impressum", "Datenschutz", "Datenquellen"))
    moved = web.client.get("/info/impressum", follow_redirects=False)
    assert moved.status_code == 308 and moved.headers["Location"] == "/info#impressum"


def test_logo_is_served_as_a_document_that_cannot_run_scripts(web):
    svg = b"<svg><script>alert(1)</script></svg>"
    web.db.execute.return_value = MagicMock()
    web.db.execute.return_value.first.return_value = SimpleNamespace(
        data=svg, media_type="image/svg+xml"
    )
    response = web.client.get("/logos/" + "a" * 64)
    assert response.content == svg and response.headers["Content-Type"] == "image/svg+xml"
    policy = response.headers["Content-Security-Policy"]
    assert "default-src 'none'" in policy and "sandbox" in policy
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    web.db.execute.return_value.first.return_value = None
    assert web.client.get("/logos/" + "b" * 64).status_code == 404
    assert web.client.get("/logos/../etc").status_code == 404
    assert web.client.get("/logos/nope").status_code == 422


@pytest.mark.parametrize("path", ["/info/nonexistent", "/unknown", "/jobs/not-a-uuid"])
def test_frontend_shell_does_not_mask_unknown_routes_or_invalid_ids(web, path):
    assert web.client.get(path).status_code in (404, 422)


def test_public_config_contains_only_static_public_labels_and_defaults(web):
    response = web.client.get("/web/config")
    assert response.status_code == 200
    body = response.json()
    assert body["defaults"]["page"] == 1
    assert body["region_labels"]["DE-BW"] == "Baden-Württemberg"
    assert {"value": "relevance", "label": "Beste Passung"} in body["sort_options"]
    assert body["info_pages"]["ueber"]["title"] == "Über das Projekt"
    assert any(
        item["code"] == "benefit.training" for item in body["attribute_groups"]["benefits_growth"]
    )
    assert all(
        set(item) == {"code", "group", "label"}
        for group in body["attribute_groups"].values()
        for item in group
    )
    assert "api_key" not in response.text and "database_url" not in response.text
    web.retrieval.assert_not_called()


def test_public_search_allowlists_jobs_ranks_bookmarks_stats_and_map_metadata(web):
    hit = public_hit(
        description_text="PRIVATE_DESCRIPTION",
        embedding=[1.0],
        content_hash="PRIVATE_HASH",
        ranking={"score": 0.1, "vector_rank": 1, "text_rank": 2, "evidence": "PRIVATE_EVIDENCE"},
    )
    web.retrieval.side_effect = None
    web.retrieval.return_value = {
        "results": [hit],
        "page": 1,
        "has_more": False,
        "candidate_count": 17,
        "internal": "PRIVATE_TOPLEVEL",
    }
    web.summary.return_value["description_text"] = "PRIVATE_SUMMARY"
    web.areas.return_value = [
        {
            "lat": 48.7,
            "lon": 9.1,
            "radius_km": 25,
            "label": "Stuttgart",
            "excluded": False,
            "evidence": "PRIVATE_AREA",
        }
    ]
    response = web.client.get("/web/search?q=Computer")
    assert response.status_code == 200
    body = response.json()
    assert body["result_count"] == 1 and body["candidate_count"] == 17
    job = body["results"][0]
    assert job["id"] == str(JOB_ID) and job["ranking"]["text_rank"] == 2
    assert job["bookmark_data"]["last_seen_at"] == STAMP.isoformat().replace("+00:00", "Z")
    assert body["selected_job"]["id"] == str(JOB_ID)
    assert body["index_summary"]["open_jobs"] == 198
    assert body["map_origin"] == {"lat": 48.7, "lon": 9.1}
    for forbidden in ("PRIVATE_", "description_text", 'embedding"', "content_hash", "evidence"):
        assert forbidden not in response.text
    assert "set-cookie" not in response.headers


def test_searches_answer_503_until_the_first_index_load_is_done(web, monkeypatch):
    from jobsearch import index

    monkeypatch.setattr(index, "_starting", True)
    with pytest.raises(index.Loading):
        index.current(MagicMock())
    web.retrieval.side_effect = index.Loading()
    response = web.client.get("/web/search?q=IT")
    assert response.status_code == 503 and response.headers["Retry-After"] == "30"
    assert "startet" in response.json()["detail"]
    assert response.headers["Cache-Control"] == "no-store"
    assert web.client.get("/health").status_code == 200  # the container is healthy meanwhile


def test_public_search_selection_falls_back_to_visible_results_and_degree_conflicts_are_explicit(
    web,
):
    second_id = UUID("00000000-0000-0000-0000-000000000002")
    web.retrieval.side_effect = None
    web.retrieval.return_value = {
        "results": [public_hit(), public_hit(id=second_id)],
        "page": 1,
        "has_more": False,
        "candidate_count": 2,
    }
    web.db.scalars.return_value = [
        SimpleNamespace(job_id=second_id, status="present"),
        SimpleNamespace(job_id=second_id, status="absent"),
    ]
    response = web.client.get("/web/search", params={"selected": str(second_id)})
    assert response.json()["selected_job"]["id"] == str(second_id)
    assert response.json()["selected_job"]["degree_label"] == "Widersprüchliche Angaben"
    response = web.client.get(
        "/web/search", params={"selected": "00000000-0000-0000-0000-000000000003"}
    )
    assert response.json()["selected_job"]["id"] == str(JOB_ID)


@pytest.mark.parametrize(
    "invalid,message",
    [
        ({"radius_km": "0"}, "Wert ab 1"),
        ({"location": "91, 9"}, "Ungültige Standortkoordinaten"),
        ({"selected": "invalid"}, "gültige Auswahl"),
    ],
)
def test_invalid_browser_filters_return_german_json_before_retrieval(web, invalid, message):
    response = web.client.get("/web/search", params=invalid)
    assert response.status_code == 422
    assert message in str(response.json()["detail"])
    web.retrieval.assert_not_called()
    web.summary.assert_not_called()


@pytest.mark.parametrize("path", ["/web/search", "/api/v1/search"])
def test_browser_and_keyed_search_share_complete_validated_filter_contract(web, path):
    params = [
        ("q", "IT & Ausbildung"),
        ("page", "2"),
        ("locations", "Stuttgart"),
        ("locations", "Tübingen"),
        ("location_radii", "15"),
        ("location_radii", "40"),
        ("excluded_locations", "Berlin"),
        ("excluded_location_radii", "10"),
        ("regions", "BW"),
        ("excluded_regions", "BE"),
        ("include_remote_anywhere", "true"),
        ("exclude_location_mode", "job"),
        ("required_text", "Computer"),
        ("excluded_text", "Senior"),
        ("text_scope", "description"),
        ("offer_types", "ausbildung"),
        ("offer_types", "werkstudent"),
        ("employment_types", "full_time"),
        ("employment_types", "part_time"),
        ("remote_modes", "remote"),
        ("remote_modes", "hybrid"),
        ("attributes", "benefit.training"),
        ("attributes_absent", "extra.travel"),
    ]
    response = web.client.get(path, params=params, headers={"X-API-Key": "test-key"})
    assert response.status_code == 200
    filters = web.retrieval.call_args.args[2]
    assert filters.regions == ["DE-BW"] and filters.excluded_regions == ["DE-BE"]
    assert filters.locations == ["Stuttgart", "Tübingen"] and filters.location_radii == [15, 40]
    assert filters.offer_types == ["ausbildung", "werkstudent"]
    assert filters.employment_types == ["full_time", "part_time"]
    assert filters.required_text == ["Computer"] and filters.excluded_text == ["Senior"]
    assert filters.include_remote_anywhere and filters.exclude_location_mode == "job"
    if path.startswith("/web/"):
        for name, page in (("next_url", "3"), ("previous_url", "1")):
            values = parse_qs(urlsplit(response.json()[name]).query)
            assert values["page"] == [page] and values["offer_types"] == filters.offer_types
            assert values["attributes_absent"] == ["extra.travel"]


def test_unknown_area_returns_explicit_browser_error_without_misleading_map_or_search(web):
    web.areas.side_effect = UnknownLocation("Ort Neustadt nicht eindeutig gefunden.")
    response = web.client.get("/web/search?location=Neustadt")
    assert response.status_code == 200
    body = response.json()
    assert "Neustadt" in body["error"]
    assert body["results"] == [] and body["map_areas"] == []
    assert body["map_origin"] is None
    web.retrieval.assert_not_called()


def test_keyed_search_unknown_location_is_json_422(web):
    web.retrieval.side_effect = UnknownLocation("Ort nicht gefunden.")
    response = web.client.get(
        "/api/v1/search?location=Unbekannt", headers={"X-API-Key": "test-key"}
    )
    assert response.status_code == 422 and "Ort" in response.json()["detail"]


def test_public_detail_uses_only_public_metadata_and_preserves_back_link(web):
    web.db.get.return_value = detail_record(location_text="Stuttgart; Berlin; Hamburg")
    response = web.client.get(
        f"/web/jobs/{JOB_ID}",
        params=[
            ("page", "3"),
            ("offer_types", "praktikum"),
            ("offer_types", "ausbildung"),
            ("regions", "BW"),
        ],
    )
    assert response.status_code == 200
    body = response.json()
    assert body["job"]["location_names"] == ["Stuttgart", "Berlin", "Hamburg"]
    assert body["job"]["ranking_explanation"] == [] and body["job"]["rank_label"] == "—"
    assert body["job"]["bookmark_data"]["id"] == str(JOB_ID)
    back = urlsplit(body["back_url"])
    assert back.path == "/" and back.fragment == f"job-{JOB_ID}"
    assert parse_qs(back.query)["offer_types"] == ["praktikum", "ausbildung"]
    assert parse_qs(back.query)["page"] == ["3"]
    assert "INTERNAL_" not in response.text and "description_text" not in response.text
    web.retrieval.assert_not_called()
    web.areas.assert_not_called()


def test_active_filters_need_neither_a_search_nor_the_database(web):
    response = web.client.get("/web/filters", params={"q": "Koch", "remote_modes": "remote"})
    assert response.status_code == 200
    assert [chip["label"] for chip in response.json()] == ["Remote"]
    web.retrieval.assert_not_called()
    web.db.execute.assert_not_called()
    assert web.client.get("/web/filters", params={"radius_km": "-1"}).status_code == 422


def test_the_start_page_count_needs_neither_a_search_nor_the_board_list(web):
    response = web.client.get("/web/summary")
    assert response.status_code == 200
    assert response.json()["open_jobs"] == 198 and "boards" not in response.json()
    web.retrieval.assert_not_called()
    web.statistics.assert_not_called()


@pytest.mark.parametrize("record", [None, SimpleNamespace(closed_at=STAMP)])
def test_public_browser_detail_rejects_closed_or_missing_jobs(web, record):
    web.db.get.return_value = record
    assert web.client.get(f"/web/jobs/{JOB_ID}").status_code == 404


def test_stats_recursively_exclude_internal_fields(web):
    web.statistics.return_value["summary"]["embedding"] = "PRIVATE_VECTOR"
    web.statistics.return_value["database_password"] = "PRIVATE_PASSWORD"
    response = web.client.get("/web/stats")
    assert response.status_code == 200
    body = response.json()
    assert body["summary"]["open_jobs"] == 198 and body["summary"]["employer_names"] == 17
    assert body["boards"][0]["last_run_complete"] is False
    assert body["boards"][0]["active_source_entries"] == 37
    assert "INTERNAL_STATS_SECRET" not in response.text and "PRIVATE_" not in response.text
    assert "description_text" not in response.text


def test_the_source_table_is_filtered_and_paged_by_the_address(web):
    board = web.statistics.return_value["boards"][0]
    web.statistics.return_value["boards"] = [{**board, "name": f"B{n}"} for n in range(60)]
    body = web.client.get("/web/stats", params={"q": "b", "page": 2}).json()
    assert (body["boards_matching"], body["page"], body["pages"]) == (60, 2, 2)
    assert [row["name"] for row in body["boards"]] == [f"B{n}" for n in range(50, 60)]
    assert web.client.get("/web/stats?status=failed").json()["boards"] == []
    assert web.client.get("/web/stats?sort=id").status_code == 422

    accept = {"Accept": "text/markdown"}
    text = web.client.get("/statistik?q=b", headers=accept).text
    assert "Quellen: 60, Seite 1 von 2." in text and "/statistik?q=b&page=2)" in text
    assert "## B49\n" in text and "## B50\n" not in text
    assert web.client.get("/statistik?page=x", headers=accept).status_code == 422


@pytest.mark.parametrize(
    ("path", "accept"),
    [
        ("/web/search", "*/*"),
        ("/web/stats", "*/*"),
        (f"/web/jobs/{JOB_ID}", "*/*"),
        ("/", "text/markdown"),
        ("/statistik", "text/markdown"),
        (f"/jobs/{JOB_ID}", "text/markdown"),
    ],
)
def test_website_ip_budget_runs_before_search_stats_or_detail(web, monkeypatch, path, accept):
    def exhausted(request):
        raise HTTPException(429, "Bitte warten", headers={"Retry-After": "30"})

    monkeypatch.setattr(app_module, "check_ip_budget", exhausted)
    response = web.client.get(path, headers={"Accept": accept})
    assert response.status_code == 429 and response.headers["Retry-After"] == "30"
    web.retrieval.assert_not_called()
    web.statistics.assert_not_called()
    web.db.get.assert_not_called()


@pytest.mark.parametrize(
    "path", ["/", "/?q=Pflege", "/statistik", f"/jobs/{JOB_ID}?q=Pflege", "/web/config"]
)
def test_static_html_pages_cost_no_ip_budget_so_crawlers_never_see_a_429(web, monkeypatch, path):
    budget = MagicMock(side_effect=HTTPException(429, "Bitte warten"))
    monkeypatch.setattr(app_module, "check_ip_budget", budget)
    assert web.client.get(path, headers={"Accept": "text/html"}).status_code == 200
    budget.assert_not_called()
    web.db.get.assert_not_called()


def test_openapi_keeps_key_security_and_metadata_response_models(web):
    schema = web.client.get("/openapi.json").json()
    assert schema["components"]["securitySchemes"]["APIKeyHeader"]["name"] == "X-API-Key"
    for path, methods in schema["paths"].items():
        if path.startswith("/api/v1/"):
            assert methods["get"]["security"] == [{"APIKeyHeader": []}]
    assert not any(path.startswith("/web/") for path in schema["paths"])
    for name in ("JobDetail", "SearchHit"):
        assert "description_text" not in schema["components"]["schemas"][name]["properties"]
    # An agent reads only this document: it has to say how the filters match.
    parameters = schema["paths"]["/api/v1/search"]["get"]["parameters"]
    described = {p["name"]: p.get("description", "") for p in parameters}
    assert "neuro*" in described["required_text"] and "No partial match" in described["companies"]
    assert "oder" in described["q"]
    assert "hints" in schema["components"]["schemas"]["SearchResponse"]["properties"]


def test_browser_response_allowlists_decoration_and_nested_bookmark_extras(web, monkeypatch):
    original = app_module.decorate_job

    def decorated(*args, **kwargs):
        result = original(*args, **kwargs)
        result["description_text"] = "PRIVATE_DECORATOR"
        result["bookmark_data"]["evidence"] = "PRIVATE_BOOKMARK"
        return result

    monkeypatch.setattr(app_module, "decorate_job", decorated)
    web.db.get.return_value = detail_record()
    web.retrieval.side_effect = None
    web.retrieval.return_value = {
        "results": [public_hit()],
        "page": 1,
        "has_more": False,
        "candidate_count": 1,
    }
    for path in ("/web/search", f"/web/jobs/{JOB_ID}"):
        response = web.client.get(path)
        assert response.status_code == 200
        assert "PRIVATE_" not in response.text
        assert "description_text" not in response.text and "evidence" not in response.text


def test_suggestions_return_value_label_pairs_and_reject_short_input(web, monkeypatch):
    monkeypatch.setattr("jobsearch.api.app.resolve_location", lambda db, value: (48.77, 9.18))
    web.db.execute.return_value = MagicMock()
    web.db.execute.return_value.all.return_value = [("70173", "Stuttgart", "DE", "DE-BW")]
    response = web.client.get("/web/suggest", params={"kind": "place", "q": "701"})
    assert response.json() == [
        {"value": "70173 Stuttgart", "label": "Baden-Württemberg", "lat": 48.77, "lon": 9.18}
    ]
    web.db.execute.return_value.all.return_value = [
        ("Singen", "DE", "DE-BW", "78224", "78224", 1, 45000),
        ("Neudorf", "AT", "AT-3", "3335", "5231", 2, None),
    ]
    response = web.client.get("/web/suggest", params={"kind": "place", "q": "Sin"})
    assert [(row["value"], row["label"]) for row in response.json()] == [
        ("Singen", "78224 · Baden-Württemberg"),
        ("3335 Neudorf", "3335–5231 · Österreich"),
    ]
    assert [row["value"] for row in app_module.place_suggestions("n", towns=True)] == ["Singen"]
    assert web.client.get("/web/suggest", params={"kind": "place", "q": "7"}).status_code == 422
    assert web.client.get("/web/suggest", params={"kind": "other", "q": "70"}).status_code == 422


def test_search_box_suggests_titles_employers_and_places(web, monkeypatch):
    ix = MagicMock()
    ix.suggest_titles.side_effect = lambda q: ["Koch", "Beikoch"] if q == "koch" else []
    ix.suggest_companies.side_effect = lambda q, limit: [("Kochhaus", 3)] if q == "koch" else []
    asked = []

    def places(prefix, limit, towns=False):
        asked.append((prefix, towns))
        if prefix.startswith("stutt"):
            return [{"value": "Stuttgart", "label": "70173"}]
        village = prefix in ("koch", "kochh", "mit") and not towns
        return [{"value": "Kochholz", "label": "3642"}] if village else []

    monkeypatch.setattr(app_module.index, "current", lambda db: ix)
    monkeypatch.setattr(app_module, "place_suggestions", places)

    def suggested(q):
        rows = web.client.get("/web/suggest", params={"kind": "any", "q": q}).json()
        return [(row["kind"], row["value"], row["q"]) for row in rows]

    assert suggested("Koch") == [
        ("title", "Koch", "Koch"),
        ("title", "Beikoch", "Beikoch"),
        ("company", "Kochhaus", ""),
    ]
    assert suggested("Kochh") == [("place", "Kochholz", "")]  # a village, as nothing else fits
    assert suggested("Stutt") == suggested("in Stutt") == [("place", "Stuttgart", "")]
    # Only a last word of four letters or more is tried as a place; the rest stays the text.
    # A town comes before employers with the text somewhere in their name.
    ix.suggest_companies.side_effect = lambda q, limit: [("Café Krottenbach", 1)]
    assert suggested("Stutt") == [("place", "Stuttgart", ""), ("company", "Café Krottenbach", "")]
    ix.suggest_companies.side_effect = lambda q, limit: []
    assert suggested("Koch in Stutt") == [("place", "Stuttgart", "Koch")]
    assert suggested("Koch Stutt") == [("place", "Stuttgart", "Koch")]
    asked.clear()
    assert suggested("Reparieren mit") == []
    assert {prefix for prefix, _ in asked} == {"reparieren mit"}


def test_employer_pages_point_to_the_contact_address(web):
    for path in ("/vorschlagen", "/entfernen"):
        page = web.client.get(path, headers={"Accept": "text/markdown"})
        assert page.status_code == 200
        assert "jobklickit@jpkmiller.de" in page.text


def test_combined_saved_searches_run_through_search_many(web, monkeypatch):
    calls = []

    def many(db, encoder, filter_sets, page, sort):
        calls.append(([f.q for f in filter_sets], [f.locations for f in filter_sets], page, sort))
        return {"results": [], "page": page, "has_more": False, "candidate_count": 0}

    monkeypatch.setattr(app_module, "search_many", many)
    charged = []
    monkeypatch.setattr(app_module, "rate_limit", lambda db, who, limit: charged.append(who))
    response = web.client.get(
        "/web/search",
        params=[
            ("q", "Teilzeit"),
            ("sort", "last_seen"),
            ("combine", "q=Pflege&locations=T%C3%BCbingen"),
            ("combine", "q=Werkstudent+Python"),
        ],
    )
    assert response.status_code == 200 and response.json()["error"] is None
    assert calls == [
        (["Pflege Teilzeit", "Werkstudent Python Teilzeit"], [["Tübingen"], []], 1, "last_seen")
    ]
    web.retrieval.assert_not_called()  # no ordinary search on top
    assert len(charged) == 1 and charged[0].startswith("ip:")  # second combined search paid
    assert web.client.get("/web/search", params=[("combine", "q=a")] * 6).status_code == 422
    invalid = web.client.get("/web/search", params={"combine": "radius_km=nonsense"}).json()
    assert invalid["error"] == "Eine gespeicherte Suche ist ungültig"


def test_related_skills_do_not_change_query_or_expose_internal_scores(web):
    web.db.scalars.return_value = [[dict(term="SQL", jobs=8, employers=4, npmi=0.5)]]
    result = web.client.get("/web/search?q=Python&location=Berlin").json()
    assert result["related_skills"] == [dict(term="SQL", jobs=8, employers=4)]
    assert result["filters"]["q"] == "Python"
    assert web.client.get("/web/search?q=Python&page=2").json()["related_skills"] == []


def test_group_member_is_selectable_with_its_own_distance_and_details(web):
    other_id = UUID("00000000-0000-0000-0000-000000000002")
    other = public_hit(id=other_id, location_text="Tübingen", description_text="private")
    web.retrieval.side_effect = None
    web.retrieval.return_value = {
        "results": [public_hit(alternatives=[other])],
        "has_more": False,
        "candidate_count": 1,
    }
    web.areas.return_value = [
        {"lat": 48.5, "lon": 9.0, "radius_km": 50, "label": "Tübingen", "excluded": False}
    ]
    web.db.execute.side_effect = [
        [(other_id, "a" * 64)],  # logos
        [(other_id, "Tübingen", 48.52, 9.0)],  # distances
    ]
    web.db.scalars.return_value = [SimpleNamespace(job_id=other_id, status="absent")]
    view = web.client.get("/web/search", params={"selected": str(other_id)}).json()
    member = view["results"][0]["alternatives"][0]
    assert view["selected_job"] == member
    assert member["distance_km"] == 2
    assert member["logo"] == "/logos/" + "a" * 64 and view["results"][0]["logo"] is None
    assert member["degree_label"] == "Nicht erforderlich"
    assert member["bookmark_data"]["id"] == str(other_id)
    assert str(other_id) in member["select_url"]
    assert "description_text" not in member


def test_personalized_requests_are_bounded_and_uncached(web, monkeypatch):
    ranked = MagicMock()
    monkeypatch.setattr(app_module, "rank", ranked)
    monkeypatch.setattr(
        app_module, "page_of", lambda *a, **kw: dict(results=[], candidate_count=0, has_more=False)
    )
    path = "/web/personalized?q=Terraform&countries=DE"
    response = web.client.post(path, json={str(JOB_ID): -1})
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert ranked.call_args.kwargs["votes"] == {JOB_ID: -1}
    assert ranked.call_args.args[2].countries == ["DE"]
    assert str(JOB_ID) not in response.text
    for invalid in [{"fake": 1}, {str(JOB_ID): 0}, {str(UUID(int=i)): 1 for i in range(31)}]:
        assert web.client.post(path, json=invalid).status_code == 422
    ranked.assert_called_once()
