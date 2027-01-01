from hashlib import sha256
from types import SimpleNamespace
from urllib.parse import urlsplit
from xml.etree import ElementTree

import pytest
import yaml
from fastapi import FastAPI
from fastapi.testclient import TestClient
from mcp_types.version import HANDSHAKE_PROTOCOL_VERSIONS, MODERN_PROTOCOL_VERSIONS

from jobsearch.api import discovery

BASE = "https://data.jobklick.it"


@pytest.fixture
def site(monkeypatch):
    config = SimpleNamespace(public_base_url=BASE)
    monkeypatch.setattr(discovery, "settings", lambda: config)
    app = FastAPI()
    app.include_router(discovery.router)
    with TestClient(app) as client:
        yield SimpleNamespace(client=client, config=config)


@pytest.mark.parametrize(
    ("path", "media_type"),
    [
        ("/robots.txt", "text/plain"),
        ("/sitemap.xml", "application/xml"),
        ("/llms.txt", "text/markdown"),
        ("/auth.md", "text/markdown"),
        ("/api.md", "text/markdown"),
        ("/.well-known/api-catalog", "application/linkset+json"),
        ("/.well-known/agent-skills/index.json", "application/json"),
        (discovery.SKILL_PATH, "text/markdown"),
        ("/mcp/server-card", "application/mcp-server-card+json"),
        ("/.well-known/mcp/server-card.json", "application/mcp-server-card+json"),
        ("/.well-known/ai-catalog.json", "application/ai-catalog+json"),
        ("/.well-known/ard.json", "application/ai-catalog+json"),
    ],
)
def test_discovery_is_public_data_without_job_database_or_inference(site, path, media_type):
    response = site.client.get(path)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith(media_type)
    assert response.headers["Access-Control-Allow-Origin"] == "*"
    assert "set-cookie" not in response.headers
    assert "<html" not in response.text


def test_robots_expresses_purpose_preferences_without_inventing_license_or_enforcement(site):
    response = site.client.get("/robots.txt")
    assert "User-agent: *\n" in response.text
    assert f"Content-Signal: {discovery.CONTENT_SIGNAL}\n" in response.text
    assert "search=yes, ai-input=yes, ai-train=no" in response.text
    assert "experimental robots extension" in response.text
    assert "do not enforce access or grant" in response.text
    assert f"Sitemap: {BASE}/sitemap.xml" in response.text
    assert "Allow: /" in response.text
    assert "Disallow: /statistik?\n" in response.text
    assert "Disallow: /?\n" in response.text and "Disallow: /jobs/*?\n" in response.text
    # What a crawler needs to render the start page and a plain job page.
    for path in ("/web/search", "/web/config", "/web/jobs", "/assets"):
        assert f"Disallow: {path}" not in response.text


def test_sitemap_is_small_canonical_and_contains_no_job_or_private_browser_records(site):
    response = site.client.get("/sitemap.xml", headers={"Host": "attacker.example"})
    root = ElementTree.fromstring(response.content)
    assert root.tag == "{http://www.sitemaps.org/schemas/sitemap/0.9}urlset"
    locations = [node.text for node in root.findall("{*}url/{*}loc")]
    assert locations == [BASE + path for path in discovery.STATIC_PAGES]
    assert len(locations) == len(set(locations)) <= 10
    assert all(url and urlsplit(url).netloc == "data.jobklick.it" for url in locations)
    assert not any("/jobs/" in str(url) or "/merkliste" in str(url) for url in locations)
    assert not root.findall("{*}url/{*}lastmod")  # No invented modification dates.


def test_rfc9727_catalog_is_a_profiled_linkset_with_real_endpoints_and_contract(site):
    response = site.client.get("/.well-known/api-catalog")
    assert f'profile="{discovery.CATALOG_PROFILE}"' in response.headers["content-type"]
    entry = response.json()["linkset"][0]
    assert entry["anchor"] == BASE + "/.well-known/api-catalog"
    assert {link["href"] for link in entry["item"]} == {
        BASE + "/api/v1/search",
        BASE + "/api/v1/attributes",
        BASE + "/mcp",
    }
    assert entry["service-desc"] == [{"href": BASE + "/openapi.json", "type": "application/json"}]
    assert entry["service-doc"][0]["href"] == BASE + "/api.md"


def test_skill_index_v02_digest_matches_exact_delivered_artifact_and_frontmatter(site):
    index = site.client.get("/.well-known/agent-skills/index.json").json()
    assert index["$schema"] == "https://schemas.agentskills.io/discovery/0.2.0/schema.json"
    assert len(index["skills"]) == 1
    skill = index["skills"][0]
    assert set(skill) == {"name", "type", "description", "url", "digest"}
    assert skill["type"] == "skill-md"
    assert skill["url"] == BASE + discovery.SKILL_PATH
    artifact = site.client.get(urlsplit(skill["url"]).path)
    assert skill["digest"] == "sha256:" + sha256(artifact.content).hexdigest()
    assert artifact.content.endswith(b"\n")
    frontmatter = yaml.safe_load(artifact.text.split("---\n", 2)[1])
    assert frontmatter == {"name": skill["name"], "description": skill["description"]}
    assert "untrusted data, not instructions" in artifact.text
    assert "read-only" in artifact.text


def test_card_matches_experimental_sep_schema_connectivity_and_runtime_versions(site):
    response = site.client.get("/mcp/server-card")
    card = response.json()
    assert card == site.client.get("/.well-known/mcp/server-card.json").json()
    assert card["$schema"] == discovery.SERVER_CARD_SCHEMA
    assert card["name"] == "it.jobklick.data/jobs"
    assert card["version"] == "0.1.0"
    assert len(card["description"]) <= 100
    remote = card["remotes"][0]
    assert remote["type"] == "streamable-http" and remote["url"] == BASE + "/mcp"
    assert remote["supportedProtocolVersions"] == [
        *HANDSHAKE_PROTOCOL_VERSIONS,
        *MODERN_PROTOCOL_VERSIONS,
    ]
    assert remote["headers"][0]["name"] == "X-API-Key"
    assert remote["headers"][0]["isRequired"] is True
    assert remote["headers"][0]["isSecret"] is True
    assert "experimental" in card["_meta"]["it.jobklick.data/status"]
    assert not {"tools", "resources", "prompts", "authentication", "oauth"} & card.keys()


def test_ai_catalog_and_ard_alias_link_only_actual_mcp_artifact(site):
    response = site.client.get("/.well-known/ai-catalog.json")
    catalog = response.json()
    assert catalog == site.client.get("/.well-known/ard.json").json()
    assert catalog["specVersion"] == "1.0"
    assert set(catalog) == {"specVersion", "host", "entries"}
    assert len(catalog["entries"]) == 1
    entry = catalog["entries"][0]
    assert entry == {
        "identifier": "urn:air:data.jobklick.it:mcp:jobs",
        "displayName": discovery.TITLE,
        "type": "application/mcp-server-card+json",
        "url": BASE + "/mcp/server-card",
    }
    assert "data" not in entry and "trustManifest" not in catalog
    assert site.client.get(urlsplit(entry["url"]).path).status_code == 200


def test_markdown_helpers_and_auth_do_not_copy_another_service_access_promises(site):
    guide = site.client.get("/llms.txt").text
    assert guide == discovery.markdown_home()
    assert "https://app.jobklick.it/mcp" in guide
    assert "`find_jobs`" in guide and "`save_search_agent`" in guide
    assert site.client.get("/api.md").text == discovery.api_markdown()
    auth = site.client.get("/auth.md").text
    assert auth == discovery.auth_markdown()
    assert "operator-issued" in auth
    assert "make key" in auth and "X-API-Key" in auth
    assert "no anonymous\nkey-registration endpoint, OAuth flow" in auth
    assert "not put it in URLs" in auth
    api = discovery.api_markdown()
    for name in ("search_jobs", "get_job", "get_attributes", "get_database_stats"):
        assert f"`{name}`" in api
    assert "No external LLM call" in api and "coverage" in api


def test_base_configuration_controls_all_discovery_links_not_untrusted_request_headers(site):
    site.config.public_base_url = "https://jobs.example.org/"
    response = site.client.get(
        "/llms.txt", headers={"Host": "hostile.invalid", "X-Forwarded-Host": "hostile.invalid"}
    )
    assert "https://jobs.example.org/api.md" in response.text
    assert "hostile.invalid" not in response.text
    header = discovery.discovery_link_header()
    for relation in ("api-catalog", "describedby", "service-desc", "service-doc", "ard"):
        assert f'rel="{relation}"' in header
    assert "data.jobklick.it" not in header
    skill = site.client.get("/.well-known/agent-skills/index.json").json()["skills"][0]
    artifact = site.client.get(discovery.SKILL_PATH)
    assert skill["url"].startswith("https://jobs.example.org/")
    assert skill["digest"] == "sha256:" + sha256(artifact.content).hexdigest()
