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
        # Job markets of newspapers and trade magazines: postings of many employers, mostly
        # without JobPosting markup, so the employer count can't flag them. The job host only;
        # the publisher is an employer too. Each seen as a job market in search results or a
        # crawl, Nov 2026. Unlisted ones are caught by their employer index (generic.py).
        "jobs.volksstimme.de",
        "jobs.wochenspiegellive.de",
        "jobs.op-marburg.de",
        "jobs.rnz.de",
        "jobs.rnf.de",
        "jobs.sekretaria.de",
        "jobs.postbranche.de",
        "jobs.verkehrsrundschau.de",
        "jobs.kes-informationssicherheit.de",
        "jobs.lohnundgehalt-magazin.de",
        "jobs.pharmaindustrie-online.de",
        "jobs.kunststoffindustrie-online.de",
        "jobs.personalmagazin.de",
        "stellen.oeffentlicher-dienst-news.de",
        "jobs.infranken.de",
        "jobs.bnn.de",
    }
)


def blocked_host(host: str) -> bool:
    """A job board we never read (BLOCKED_DOMAINS), the host itself or below it."""
    host = host.lower().rstrip(".")
    return any(host == d or host.endswith("." + d) for d in BLOCKED_DOMAINS)


def safe_url(url: str) -> str:
    p = urlsplit(url)
    host = (p.hostname or "").lower().rstrip(".")
    if p.scheme != "https" or not host or p.username or p.password or p.port not in (None, 443):
        raise FeedError("Only public HTTPS posting URLs are accepted")
    if blocked_host(host):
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
