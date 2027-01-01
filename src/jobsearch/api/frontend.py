"""Serve the compiled Svelte entry, or a local Vite entry during development."""

from html import escape
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import Request
from fastapi.responses import HTMLResponse

from jobsearch.api.discovery import absolute
from jobsearch.config import settings

WEB = Path(__file__).parents[1] / "web"
FRONTEND_DIST = WEB / "dist"
DEV_INDEX = Path(__file__).parents[3] / "frontend" / "index.html"


def dev_origin() -> str:
    value = settings().frontend_dev_url.rstrip("/")
    if not value:
        return ""
    parsed = urlsplit(value)
    if (
        parsed.scheme not in {"http", "https"}
        or parsed.hostname not in {"localhost", "127.0.0.1", "::1"}
        or parsed.username
        or parsed.password
        or parsed.path
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("FRONTEND_DEV_URL must be a local HTTP(S) origin")
    return value


def frontend_csp() -> str:
    origin = dev_origin()
    script = "'self'" + (f" {origin}" if origin else "")
    style = "'self'" + (" 'unsafe-inline'" if origin else "")
    socket = origin.replace("https://", "wss://").replace("http://", "ws://")
    connect = "'self'" + (f" {origin} {socket}" if origin else "")
    return (
        f"default-src 'self'; script-src {script}; style-src {style}; "
        "img-src 'self' data:; "
        f"connect-src {connect}; object-src 'none'; base-uri 'self'; frame-ancestors 'none'"
    )


SHORT_LIVED = frozenset({"/web/search", "/web/suggest", "/web/places"})


def cache_control(path: str, status_code: int) -> str:
    """Only successful static resources may enter browser/reverse-proxy caches."""
    if status_code not in {200, 304} or dev_origin():
        return "no-store"
    if path.startswith("/assets/"):
        # Vite filenames contain a content hash; a changed build changes the URL.
        return "public, max-age=31536000, immutable"
    if path.startswith("/logos/"):
        # The address is the picture's hash, but it can be taken down on request.
        return "public, max-age=86400"
    if path.startswith("/static/"):
        # Unhashed CSS/vendor URLs are stable; keep their freshness short.
        return "public, max-age=300, must-revalidate"
    if path in {"/web/stats", "/web/summary"}:
        # The stored snapshot changes once per crawl and is the same for everyone; shared
        # HTTP caches may keep it 10 minutes and serve it stale while refreshing.
        return "public, max-age=300, s-maxage=600, stale-while-revalidate=3600"
    if path in SHORT_LIVED:
        # Anonymous, identical for everyone and refreshed once per crawl: a minute of
        # staleness lets the proxy answer repeated searches without the model or database.
        return "public, max-age=60"
    return "no-store"


def serve_frontend(request: Request, config_json: str = "") -> HTMLResponse:
    origin = dev_origin()
    entry = DEV_INDEX if origin else FRONTEND_DIST / "index.html"
    if not entry.is_file():
        return HTMLResponse(
            '<!doctype html><html lang="de"><meta charset="utf-8">'
            "<title>Offene Jobsuche</title><h1>Offene Jobsuche</h1>"
            "<p>Die Oberfläche wird gerade vorbereitet. Bitte später erneut versuchen.</p></html>",
            status_code=503,
        )
    # Every page is this same file; without a canonical address Google filed 28,731 of them as
    # duplicates (Dec 2026). The query is a search or a way back, never another page.
    canonical = escape(absolute(request.url.path), quote=True)
    html = entry.read_text().replace(
        "</head>", f'<link rel="canonical" href="{canonical}" /></head>', 1
    )
    if origin:
        safe_origin = escape(origin, quote=True)
        html = html.replace('src="/src/main.ts"', f'src="{safe_origin}/src/main.ts"').replace(
            "</head>",
            f'<script type="module" src="{safe_origin}/@vite/client"></script></head>',
        )
    elif config_json:
        # The app can start its first search as soon as the bundle loads.
        data = f'<script type="application/json" id="web-config">{config_json}</script>'
        html = html.replace("</body>", data + "</body>", 1)
    return HTMLResponse(html)
