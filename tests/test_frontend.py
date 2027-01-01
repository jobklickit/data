from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from starlette.requests import Request

from jobsearch.api import frontend


def request():
    return Request({"type": "http", "method": "GET", "path": "/", "headers": []})


def test_preview_mounts_the_development_entry_outside_the_python_source_tree():
    root = Path(__file__).parents[1]
    config = yaml.safe_load((root / "compose.dev.yaml").read_text())
    app = config["services"]["app"]
    assert app["environment"]["FRONTEND_DEV_URL"] == "http://localhost:5174"
    mounts = dict(volume.split(":")[:2] for volume in app["volumes"])
    assert mounts["./src"] == "/app/src"
    assert mounts["./frontend"] == "/app/frontend"
    assert frontend.DEV_INDEX == root / "frontend" / "index.html"
    assert frontend.DEV_INDEX.is_file()


def test_production_serves_built_entry_and_retains_strict_self_only_scripts(tmp_path, monkeypatch):
    monkeypatch.setattr(frontend, "settings", lambda: SimpleNamespace(frontend_dev_url=""))
    monkeypatch.setattr(frontend, "FRONTEND_DIST", tmp_path)
    entry = '<html lang="de"><div id="app"></div><script src="/assets/app-hash.js"></script></html>'
    (tmp_path / "index.html").write_text(entry)
    response = frontend.serve_frontend(request())
    assert response.status_code == 200
    assert bytes(response.body).decode() == entry
    policy = frontend.frontend_csp()
    assert "script-src 'self';" in policy
    assert "'unsafe-inline'" not in policy
    assert "'unsafe-eval'" not in policy


def test_every_address_of_a_page_names_the_one_without_its_search(tmp_path, monkeypatch):
    monkeypatch.setattr(frontend, "FRONTEND_DIST", tmp_path)
    monkeypatch.setattr(frontend, "dev_origin", lambda: "")
    (tmp_path / "index.html").write_text("<html><head></head></html>")
    scope = {"type": "http", "method": "GET", "headers": [], "query_string": b"q=Pflege&page=2"}
    for path in ("/", "/jobs/8e1545e3-6362-4ab3-abb5-a4e0bba37e24"):
        html = bytes(frontend.serve_frontend(Request({**scope, "path": path})).body).decode()
        assert f'<link rel="canonical" href="{frontend.absolute(path)}" /></head>' in html
        assert "Pflege" not in html


def test_vite_development_is_explicit_and_only_allows_the_local_dev_origin(tmp_path, monkeypatch):
    monkeypatch.setattr(
        frontend, "settings", lambda: SimpleNamespace(frontend_dev_url="http://localhost:5174")
    )
    path = tmp_path / "index.html"
    path.write_text('<html><head></head><script src="/src/main.ts"></script></html>')
    monkeypatch.setattr(frontend, "DEV_INDEX", path)
    html = bytes(frontend.serve_frontend(request()).body).decode()
    assert 'src="http://localhost:5174/src/main.ts"' in html
    assert 'src="http://localhost:5174/@vite/client"' in html
    policy = frontend.frontend_csp()
    assert "script-src 'self' http://localhost:5174;" in policy
    assert "ws://localhost:5174" in policy
    assert "https://cdn" not in policy


@pytest.mark.parametrize(
    "origin",
    [
        "javascript:alert(1)",
        "https://example.org",
        "http://localhost:5174/path",
        "http://user@localhost:5174",
    ],
)
def test_dev_origin_cannot_inject_scripts_or_enable_remote_runtime_dependencies(
    monkeypatch, origin
):
    monkeypatch.setattr(frontend, "settings", lambda: SimpleNamespace(frontend_dev_url=origin))
    with pytest.raises(ValueError):
        frontend.dev_origin()


def test_missing_production_build_is_a_clear_service_unavailable_response(tmp_path, monkeypatch):
    monkeypatch.setattr(frontend, "settings", lambda: SimpleNamespace(frontend_dev_url=""))
    monkeypatch.setattr(frontend, "FRONTEND_DIST", tmp_path)
    response = frontend.serve_frontend(request())
    assert response.status_code == 503
    assert "Oberfläche" in bytes(response.body).decode()


@pytest.mark.parametrize(
    ("path", "status", "expected"),
    [
        ("/assets/index-contenthash.js", 200, "public, max-age=31536000, immutable"),
        ("/static/style.css", 200, "public, max-age=300, must-revalidate"),
        ("/static/style.css", 304, "public, max-age=300, must-revalidate"),
        ("/assets/missing.js", 404, "no-store"),
        ("/logos/abc", 200, "public, max-age=86400"),
        ("/logos/abc", 404, "no-store"),
        ("/static/style.css", 503, "no-store"),
        ("/", 200, "no-store"),
        ("/web/search", 200, "public, max-age=60"),
        ("/web/suggest", 200, "public, max-age=60"),
        ("/web/places", 200, "public, max-age=60"),
        ("/web/search", 422, "no-store"),
        ("/api/v1/search", 200, "no-store"),
        ("/web/jobs/id", 200, "no-store"),
        ("/web/stats", 200, "public, max-age=300, s-maxage=600, stale-while-revalidate=3600"),
        ("/web/stats", 500, "no-store"),
        ("/web/summary", 200, "public, max-age=300, s-maxage=600, stale-while-revalidate=3600"),
        ("/health", 200, "no-store"),
    ],
)
def test_only_successful_static_assets_and_anonymous_searches_are_cacheable(
    monkeypatch, path, status, expected
):
    monkeypatch.setattr(frontend, "settings", lambda: SimpleNamespace(frontend_dev_url=""))
    assert frontend.cache_control(path, status) == expected


@pytest.mark.parametrize("path", ["/static/style.css", "/assets/app.js", "/web/search", "/"])
def test_preview_never_caches_even_successful_assets(monkeypatch, path):
    monkeypatch.setattr(
        frontend, "settings", lambda: SimpleNamespace(frontend_dev_url="http://localhost:5174")
    )
    assert frontend.cache_control(path, 200) == "no-store"


def test_initial_config_embeds_only_public_json_and_escapes_markup(tmp_path, monkeypatch):
    import json

    from jobsearch.api import app

    monkeypatch.setattr(frontend, "FRONTEND_DIST", tmp_path)
    monkeypatch.setattr(frontend, "dev_origin", lambda: "")
    (tmp_path / "index.html").write_text("<html><body></body></html>")
    monkeypatch.setitem(app.PAGES, "test", ("Test", "</script><script>unexpected()</script>"))
    payload = app.initial_config.__wrapped__()
    html = bytes(frontend.serve_frontend(request(), payload).body).decode()
    assert html.count("</script>") == 1
    assert f'<script type="application/json" id="web-config">{payload}</script>' in html
    assert json.loads(payload) == app.WebConfig.model_validate(app.web_config()).model_dump(
        mode="json"
    )
