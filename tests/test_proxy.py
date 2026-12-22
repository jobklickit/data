from pathlib import Path
from typing import cast
from unittest.mock import AsyncMock

import pytest
import yaml
from starlette.requests import Request
from uvicorn._types import Scope
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from jobsearch.api.auth import ip_identity

ROOT = Path(__file__).parents[1]


def test_forwarded_header_trust_is_paired_with_an_unpublished_application_port():
    compose = yaml.safe_load((ROOT / "compose.yaml").read_text())
    app = compose["services"]["app"]
    proxy = compose["services"]["proxy"]
    assert not app.get("ports")
    assert app["environment"]["FORWARDED_ALLOW_IPS"] == "*"
    assert proxy["ports"] == ["127.0.0.1:${PROXY_PORT:-8001}:8080"]
    config = (ROOT / "deploy/nginx/nginx.conf").read_text()
    assert "proxy_set_header X-Forwarded-For $remote_addr;" in config
    assert "proxy_set_header X-Forwarded-Proto $scheme;" in config
    assert "$proxy_add_x_forwarded_for" not in config


def test_logos_have_their_own_request_limit():
    config = (ROOT / "deploy/nginx/asset-locations.conf").read_text()
    block = config.split("location ^~ /logos/ {")[1].split("}")[0]
    assert "proxy_cache assets;" in block and "limits.conf" not in block
    assert "limit_req zone=logo_rate " in block
    assert "zone=logo_rate:" in (ROOT / "deploy/nginx/nginx.conf").read_text()


def test_preview_replaces_the_cache_configuration_instead_of_reusing_it():
    config = yaml.safe_load((ROOT / "compose.dev.yaml").read_text())
    volumes = config["services"]["proxy"]["volumes"]
    assert "./deploy/nginx/asset-locations.dev.conf:/etc/nginx/asset-locations.conf:ro" in volumes
    preview = (ROOT / "deploy/nginx/asset-locations.dev.conf").read_text()
    assert "proxy_cache assets" not in preview


@pytest.mark.parametrize("address", ["198.51.100.1", "198.51.100.2", "2001:db8::1"])
def test_sanitized_proxy_addresses_reach_existing_ip_quota_identity(address):
    """Exercise Uvicorn's actual forwarding middleware without opening sockets."""
    import asyncio

    seen = []

    async def endpoint(scope, receive, send):
        seen.append(ip_identity(Request(scope)))

    scope = cast(
        Scope,
        {
            "type": "http",
            "client": ("172.20.0.2", 1234),
            "scheme": "http",
            "headers": [(b"x-forwarded-for", address.encode()), (b"x-forwarded-proto", b"http")],
        },
    )
    asyncio.run(
        ProxyHeadersMiddleware(endpoint, trusted_hosts="*")(scope, AsyncMock(), AsyncMock())
    )
    expected = ip_identity(Request({**scope, "client": (address, 0), "headers": []}))
    proxy = ip_identity(Request({**scope, "client": ("172.20.0.2", 0), "headers": []}))
    assert seen == [expected]
    assert seen[0] != proxy
