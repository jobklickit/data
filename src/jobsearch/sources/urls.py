import ipaddress
import socket
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from jobsearch.sources.base import FeedError

BLOCKED_DOMAINS = frozenset(
    {
        "linkedin.com",
        "stepstone.de",
        "stepstone.com",
        "indeed.com",
        "indeed.de",
        "monster.de",
        "monster.com",
        "xing.com",
        "meinestadt.de",
        "stellenanzeigen.de",
        "jobware.de",
        "jobvector.de",
        "kimeta.de",
        "stellenonline.de",
        "jooble.org",
        "adzuna.de",
        "talent.com",
        "joblift.de",
        "jobrapido.com",
        "jobs.de",
    }
)


def safe_url(url: str) -> str:
    p = urlsplit(url)
    host = (p.hostname or "").lower().rstrip(".")
    if p.scheme != "https" or not host or p.username or p.password or p.port not in (None, 443):
        raise FeedError("Only public HTTPS posting URLs are accepted")
    if any(host == d or host.endswith("." + d) for d in BLOCKED_DOMAINS):
        raise FeedError("Commercial job-board URL rejected")
    if host == "localhost" or host.endswith((".local", ".internal")):
        raise FeedError("Private host rejected")
    try:
        if not ipaddress.ip_address(host).is_global:
            raise FeedError("Private address rejected")
    except ValueError as exc:
        if "Private address" in str(exc):
            raise
    params = [
        (k, v)
        for k, v in parse_qsl(p.query, keep_blank_values=True)
        if not k.lower().startswith(("utm_", "referrer", "tracking"))
    ]
    if any("@" in v for _, v in params) or "@" in p.path:
        raise FeedError("Contact-bearing URL rejected")
    return urlunsplit(("https", host, p.path or "/", urlencode(params), ""))


def public_host(url: str) -> None:
    """Check every resolved address before an outbound request, including redirects."""
    host = urlsplit(safe_url(url)).hostname
    for info in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM):
        if not ipaddress.ip_address(info[4][0]).is_global:
            raise FeedError("DNS resolved to a private address")
