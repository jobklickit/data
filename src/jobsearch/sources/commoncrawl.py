"""Board discovery from operator-obtained Common Crawl CDX index files.

index.commoncrawl.org and data.commoncrawl.org both disallow robots, so the application
never fetches them. An operator downloads the index once per crawl release (see
docs/sources.md); this module only reads those local files.
"""

import bisect
import re
import socket
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

from jobsearch.sources.urls import blocked_host

INDEX_URL = "https://data.commoncrawl.org/cc-index/collections/{crawl}/indexes/{file}"

# SURT prefixes (reversed host) of the hosted job boards we have adapters for.
PATTERNS = {
    "personio": re.compile(r"^(de|com),personio,jobs,([a-z0-9][a-z0-9-]{0,62})\)"),
    "softgarden": re.compile(r"^de,softgarden,career,([a-z0-9][a-z0-9-]{0,62})\)"),
    # Older softgarden.io tenants have no feed; their server-rendered vacancy list links
    # JobPosting pages, which the generic JSON-LD adapter reads (always partial).
    "softgarden.io": re.compile(r"^io,softgarden,([a-z0-9][a-z0-9-]{0,62})\)/job/"),
    "recruitee": re.compile(r"^com,recruitee,([a-z0-9][a-z0-9-]{0,62})\)"),
    "dvinci": re.compile(r"^com,(dvinci-easy|dvinci-hr),([a-z0-9][a-z0-9-]{0,62})\)"),
    # Generic (JSON-LD) portals: rexx from its job list; concludis from its per-tenant
    # list page, whose hashed URL only the index knows.
    "rexx": re.compile(r"^com,rexx-systems,([a-z0-9][a-z0-9-]{0,62})\)"),
    "concludis": re.compile(
        r'^de,concludis,[a-z0-9-]+\)/prj/lst/.*"url": "(https://[a-z0-9-]+\.concludis\.de/prj/lst/'
        r'[0-9a-f]{32}/[^"?]+\.htm)'
    ),
    # The same boards also answer as `{slug}.eu3.factorialhr.de`: left out by the `)` too.
    "factorial": re.compile(r"^(de,factorialhr|ch,factorial),([a-z0-9][a-z0-9-]{0,62})\)"),
    # Regional (`{slug}.na.teamtailor.com`) tenants are left out: the pattern needs `)`.
    "teamtailor": re.compile(r"^com,teamtailor,([a-z0-9][a-z0-9-]{0,62})\)"),
    "join": re.compile(r"^com,join\)/companies/([a-z0-9][a-z0-9-]{0,99})(?:[/?\s]|$)"),
    "workable": re.compile(r"^com,workable,apply\)/([a-z0-9][a-z0-9_-]{0,99})(?:[/?\s]|$)"),
    # Employer career subdomains (karriere.example.de); the generic adapter reads them.
    "career": re.compile(
        r"^(de|at|ch),([a-z0-9][a-z0-9-]{0,62}),(karriere|jobs?|careers?|stellen|"
        r"stellenangebote|stellenmarkt|bewerbung|bewerben|recruiting|jobportal|karriereportal)\)"
    ),
    # Career pages as a path of the main site: pulvermueller.de/karriere/stellenangebote.
    "career_path": re.compile(
        r"^(de|at|ch),([a-z0-9][a-z0-9-]{0,62})(,www)?\)/"
        r"(karriere|jobs|stellenangebote|stellen|career|careers)(?:/([a-z0-9-]+))?(?:[/?.\s]|$)"
    ),
    "lever": re.compile(r"^co,lever,(eu,)?jobs\)/([a-z0-9][a-z0-9_.-]{0,99})(?:[/?\s]|$)"),
    "ashby": re.compile(r"^com,ashbyhq,jobs\)/([a-z0-9][a-z0-9_.-]{0,99})(?:[/?\s]|$)"),
    "greenhouse": re.compile(
        # Boards hosted in the EU answer on the same boards-api.greenhouse.io (Dec 2026).
        r"^io,greenhouse,(?:eu,)?(?:job-)?boards\)/([a-z0-9][a-z0-9_-]{0,99})(?:[/?\s]|$)"
    ),
}
PREFIXES = (
    "com,personio,jobs,",
    "de,personio,jobs,",
    "io,greenhouse,boards)",
    "io,greenhouse,job-boards)",
    "io,greenhouse,eu,",
    "de,softgarden,career,",
    "io,softgarden,",
    "com,recruitee,",
    "com,dvinci-easy,",
    "com,dvinci-hr,",
    "com,rexx-systems,",
    "de,concludis,",
    "com,teamtailor,",
    "de,factorialhr,",
    "ch,factorial,",
    "com,workable,apply)",
    "com,join)/companies/",
    "co,lever,jobs)/",
    "co,lever,eu,jobs)/",
    "com,ashbyhq,jobs)/",
)
# The vendors' own subdomains, which are not customer boards.
VENDOR_HOSTS = {
    "www",
    "app",
    "api",
    "blog",
    "docs",
    "support",
    "status",
    "help",
    "careers",
    "career",
    "tt",
    "integrations",
    "partner",
}
# Domains whose career subdomain is a vendor or ATS host read by its own adapter.
CAREER_VENDORS = {
    "personio", "softgarden", "concludis", "rexx-systems", "dvinci", "factorialhr", "factorial",
}  # fmt: skip
# The whole DACH part of the index, for career subdomains (about 14 GB in 2026).
CAREER_PREFIXES = ("de,", "at,", "ch,")
# Second path segments that are themselves a job list (/karriere/stellenangebote).
LIST_SEGMENTS = {"stellenangebote", "stellen", "jobs", "offene-stellen", "jobangebote", "vacancies"}
# A career path must be indexed at least this often per host: one blog post about
# "karriere" is not a career site.
MIN_CAREER_URLS = 2
# Path segments under the shared Greenhouse hosts that are not board tokens.
NOT_BOARDS = {"embed", "api", "v1", "robots.txt", "sitemap.xml", "favicon.ico", "jobs", "search"}
# Path segments under apply.workable.com that are not accounts.
NOT_WORKABLE = {"j", "api", "robots", "careers"}
# Paths under jobs.lever.co / jobs.ashbyhq.com that are not boards.
NOT_HOSTED = {"api", "robots.txt", "sitemap.xml", "favicon.ico", "b", "meeting"}


@dataclass(frozen=True)
class Board:
    ats_type: str
    slug: str
    board_url: str


def board(ats_type: str, slug: str, tld: str = "de", host: str = "") -> Board:
    if ats_type == "personio":
        url = f"https://{slug}.jobs.personio.{tld}/xml?language=de"
    elif ats_type == "softgarden":
        url = f"https://{slug}.career.softgarden.de/jobs.feed.json"
    elif ats_type == "recruitee":
        url = f"https://{slug}.recruitee.com/api/offers/"
    elif ats_type == "dvinci":
        url = f"https://{slug}.{host}.com/jobPublication/list.json"
    elif ats_type == "teamtailor":
        url = f"https://{slug}.teamtailor.com/jobs.rss?per_page=500"
    elif ats_type == "join":
        url = f"https://join.com/companies/{slug}"
    elif ats_type == "workable":
        url = f"https://apply.workable.com/api/v1/widget/accounts/{slug}?details=true"
    elif ats_type == "lever":
        url = f"https://api.{host}lever.co/v0/postings/{slug}?mode=json"
    elif ats_type == "ashby":
        url = f"https://jobs.ashbyhq.com/{slug}"
    else:
        url = f"https://boards-api.greenhouse.io/v1/boards/{slug}/jobs?content=true"
    return Board(ats_type, slug, url)


def range_commands(cluster_idx: Path, crawl: str, prefixes=PREFIXES) -> list[str]:
    """curl commands that fetch only the index blocks covering our job-board hosts."""
    rows = [line.split("\t") for line in cluster_idx.read_text().splitlines()]
    keys = [row[0].split(" ")[0] for row in rows]
    blocks = {}
    for prefix in prefixes:
        # The block starting just before the prefix can contain its first entries.
        start = max(0, bisect.bisect_left(keys, prefix) - 1)
        for row in rows[start : bisect.bisect_left(keys, prefix + "\x7f")]:
            blocks[(row[1], int(row[2]))] = int(row[3])
    # Adjacent blocks are consecutive gzip members of one file: fetch them as one range,
    # up to ~200 MB so a failed request is cheap to repeat.
    ranges = []
    for (file, offset), length in sorted(blocks.items()):
        last = ranges[-1] if ranges else None
        if last and last[0] == file and last[2] == offset and last[2] - last[1] < 200_000_000:
            last[2] = offset + length
        else:
            ranges.append([file, offset, offset + length])
    # A progress line on stderr before each download; stdout stays the CDX stream.
    total = sum(end - start for _, start, end in ranges) / 1e6
    commands, done = [], 0.0
    for number, (file, start, end) in enumerate(ranges, start=1):
        done += (end - start) / 1e6
        commands.append(
            f"echo '[{number}/{len(ranges)}] {file} · {done:,.0f} / {total:,.0f} MB' >&2; "
            f"curl -sSf -r {start}-{end - 1} {INDEX_URL.format(crawl=crawl, file=file)} | gunzip"
        )
    return commands


def boards(lines: Iterable[str]) -> list[Board]:
    """Distinct boards seen in CDX lines; a Personio slug on both TLDs keeps the .de host."""
    found: dict[tuple[str, str], Board] = {}
    career_paths: dict[str, list[str]] = {}
    for line in lines:
        if (match := PATTERNS["career_path"].match(line)) and match[2] not in CAREER_VENDORS:
            tld, name, www, first, second = match.groups()
            host = f"{'www.' if www else ''}{name}.{tld}"
            path = f"/{first}/{second}" if second in LIST_SEGMENTS else f"/{first}"
            career_paths.setdefault(host, []).append(path)
            continue
        if match := PATTERNS["personio"].match(line):
            tld, slug = match.groups()
            if ("personio", slug) not in found or tld == "de":
                found[("personio", slug)] = board("personio", slug, tld)
        elif (match := PATTERNS["recruitee"].match(line)) and match[1] not in VENDOR_HOSTS:
            found.setdefault(("recruitee", match[1]), board("recruitee", match[1]))
        elif (match := PATTERNS["dvinci"].match(line)) and match[2] not in VENDOR_HOSTS:
            host, slug = match.groups()
            found.setdefault(("dvinci", slug), board("dvinci", slug, host=host))
        elif (match := PATTERNS["rexx"].match(line)) and "intranet" not in match[1]:
            url = f"https://{match[1]}.rexx-systems.com/stellenangebote.html"
            found.setdefault(("generic", url), Board("generic", match[1], url))
        elif match := PATTERNS["concludis"].match(line):
            slug = match[1].split("//")[1].split(".")[0]
            found.setdefault(("generic", slug + ".concludis"), Board("generic", slug, match[1]))
        elif match := PATTERNS["softgarden"].match(line):
            found.setdefault(("softgarden", match[1]), board("softgarden", match[1]))
        elif match := PATTERNS["softgarden.io"].match(line):
            url = f"https://{match[1]}.softgarden.io/de/vacancies"
            found.setdefault(("softgarden", match[1] + ".io"), Board("softgarden", match[1], url))
        elif (match := PATTERNS["teamtailor"].match(line)) and match[1] not in VENDOR_HOSTS:
            found.setdefault(("teamtailor", match[1]), board("teamtailor", match[1]))
        elif (match := PATTERNS["factorial"].match(line)) and match[2] not in VENDOR_HOSTS:
            domain = ".".join(reversed(match[1].split(",")))
            url = f"https://{match[2]}.{domain}/"
            found.setdefault(("factorial", match[2]), Board("factorial", match[2], url))
        elif (match := PATTERNS["join"].match(line)) and match[1] != "sitemap":
            found.setdefault(("join", match[1]), board("join", match[1]))
        elif (match := PATTERNS["workable"].match(line)) and match[1] not in NOT_WORKABLE:
            found.setdefault(("workable", match[1]), board("workable", match[1]))
        elif (match := PATTERNS["lever"].match(line)) and match[2] not in NOT_HOSTED:
            found.setdefault(
                ("lever", match[2]), board("lever", match[2], host="eu." if match[1] else "")
            )
        elif (match := PATTERNS["ashby"].match(line)) and match[1] not in NOT_HOSTED:
            found.setdefault(("ashby", match[1]), board("ashby", match[1]))
        elif (match := PATTERNS["career"].match(line)) and match[2] not in CAREER_VENDORS:
            host = f"{match[3]}.{match[2]}.{match[1]}"
            if blocked_host(host):  # jobs.meinestadt.de, a newspaper's job market
                continue
            found.setdefault(("generic", host), Board("generic", host, f"https://{host}/"))
        elif (match := PATTERNS["greenhouse"].match(line)) and match[1] not in NOT_BOARDS:
            found.setdefault(("greenhouse", match[1]), board("greenhouse", match[1]))
    for host, paths in career_paths.items():
        if len(paths) < MIN_CAREER_URLS or blocked_host(host):
            continue
        # The deepest list path seen (/karriere/stellenangebote beats /karriere).
        path = max(paths, key=lambda value: (value.count("/"), paths.count(value)))
        found.setdefault(("generic", host), Board("generic", host, f"https://{host}{path}"))
    return sorted(found.values(), key=lambda item: (item.ats_type, item.slug))


# Career domains of employers that point (CNAME) at an ATS we read; the vendor's feed
# also answers on the employer's domain (verified 2026-10-31 for each one).
CNAME_FEEDS = {
    ".recruitee.com": ("recruitee", "/api/offers/"),
    ".career.softgarden.de": ("softgarden", "/jobs.feed.json"),
    ".dvinci-hr.com": ("dvinci", "/jobPublication/list.json"),
    ".dvinci-easy.com": ("dvinci", "/jobPublication/list.json"),
    ".teamtailor.com": ("teamtailor", "/jobs.rss?per_page=500"),
    # SuccessFactors Recruiting Marketing (RMK) career sites; sitemap of microdata pages.
    ".jobs2web.com": ("successfactors", "/sitemap.xml"),
}


def vendor_feed(host: str) -> tuple[str, str] | None:
    """(ats_type, feed URL) when `host` is a CNAME to a supported ATS, else None.

    karriere.example.de crawled as a generic site is partial; the vendor feed on the same
    host is the complete board, so its closed jobs drop out instead of going stale.
    """
    canonical, aliases, _ = socket.gethostbyname_ex(host)
    for name in [canonical, *aliases]:
        for suffix, (ats_type, path) in CNAME_FEEDS.items():
            if name.rstrip(".").endswith(suffix):
                return ats_type, f"https://{host}{path}"
    return None
