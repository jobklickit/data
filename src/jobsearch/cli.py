import argparse
import csv
import gzip
import hashlib
import io
import json
import logging
import os
import re
import socket
import sys
import threading
import time
import zipfile
from datetime import UTC, datetime, timedelta
from itertools import batched
from pathlib import Path

import yaml
from alembic import command
from alembic.config import Config
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import DBAPIError, OperationalError

from jobsearch.db import session
from jobsearch.db.models import Company, Place, RegistryImport, VendorCheck
from jobsearch.ingestion.geocode import COUNTRIES, region_code
from jobsearch.sources.urls import safe_url

# python -m jobsearch.cli runs as __main__, outside the jobsearch logger hierarchy.
logger = logging.getLogger("jobsearch.cli")


def links(path: Path) -> str:
    """A text file of links, one per line, without its `#` comments."""
    return re.sub(r"(?m)(^|\s)#.*$", "", path.read_text()) if path.exists() else ""


def exclusions(path: Path) -> tuple[set[str], tuple[str, ...]]:
    """What data/exclusions.txt keeps out: boards (a link to a supported ATS names one) and
    sites (any other link names its host, with the hosts below it)."""
    from urllib.parse import urlsplit

    found = document_boards(links(path))
    sites = {urlsplit(item.board_url).hostname for item in found if item.ats_type == "generic"}
    return (
        {item.board_url for item in found if item.ats_type != "generic"},
        tuple(sorted(host.removeprefix("www.") for host in sites if host)),
    )


def excluded(url: str, boards: set[str], sites: tuple[str, ...]) -> bool:
    from urllib.parse import urlsplit

    host = urlsplit(url).hostname or ""
    return url in boards or any(host == site or host.endswith("." + site) for site in sites)


def seed(
    path: Path = Path("data/sources.yaml"),
    exclusions_file: Path = Path("data/exclusions.txt"),
    *,
    use_cache: bool = False,
) -> dict:
    """Load the registry (`make sources` writes it) into the database.

    Boards are only added: one a crawl disabled stays disabled, and its name and type stay
    what the crawl made of them. Boards and sites in data/exclusions.txt are disabled; the
    next crawl closes their open jobs (see docs/sources.md).
    """
    from urllib.parse import urlsplit

    from sqlalchemy import or_, update

    from jobsearch.sources.urls import BLOCKED_DOMAINS, blocked_host

    raw = path.read_bytes()
    exclusions_data = exclusions_file.read_bytes() if exclusions_file.exists() else b""
    digest = hashlib.sha256(
        raw + b"\0" + exclusions_data + b"\0" + json.dumps(sorted(BLOCKED_DOMAINS)).encode()
    ).hexdigest()
    boards, sites = exclusions(exclusions_file)
    with session() as db:
        state = db.get(RegistryImport, 1)
        cached = (
            use_cache
            and state is not None
            and state.digest == digest
            and state.companies == db.scalar(select(func.count()).select_from(Company))
        )
        added = 0
        if not cached:
            loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
            registry = yaml.load(raw, Loader=loader)["boards"]
            # Retyped generic sites keep their feed URL instead of being added again.
            known = {urlsplit(url).hostname for url in db.scalars(select(Company.board_url))}
            rows = (
                {key: row[key] for key in ("name", "ats_type", "board_url", "discovery_source")}
                for row in registry
                if not excluded(row["board_url"], boards, sites)
                and not blocked_host(urlsplit(row["board_url"]).hostname or "")
                and (
                    row["ats_type"] != "generic" or urlsplit(row["board_url"]).hostname not in known
                )
            )
            for batch in batched(rows, 1000):
                added += len(
                    db.execute(
                        insert(Company)
                        .values(list(batch))
                        .on_conflict_do_nothing(index_elements=[Company.board_url])
                        .returning(Company.id)
                    ).all()
                )
            count = db.scalar(select(func.count()).select_from(Company))
            if state is None:
                state = RegistryImport(id=1)
                db.add(state)
            state.digest, state.boards, state.companies = digest, len(registry), count
        total = state.boards
        # Always enforce exclusions, even if a board was re-enabled by hand.
        keep_out = [Company.board_url.in_(boards)]
        if sites:
            hosts = "|".join(re.escape(site) for site in sites)
            keep_out.append(Company.board_url.op("~")(rf"^https://([^/]*\.)?({hosts})(/|$)"))
        disabled = db.execute(
            update(Company).where(Company.enabled, or_(*keep_out)).values(enabled=False)
        ).rowcount
    return {"boards": total, "added": added, "disabled": disabled, "cached": cached}


def geonames_row(row: list[str]) -> dict | None:
    """One GeoNames postal row as a Place, or None for unusable/non-locality rows."""
    if len(row) < 12 or row[0] not in COUNTRIES or not row[9] or not row[10]:
        return None
    country, postal_code, city, region, state = row[:5]
    if country == "DE":
        # German bulk-recipient postcodes ("70131 LBS Süd") are companies, not localities;
        # GeoNames gives them a numeric instead of the two-letter state code.
        if state.isdigit():
            return None
        region = region_code(region)
    elif country == "AT":
        region = f"AT-{int(state)}" if state.isdigit() else region
    elif country == "CH":
        # Swiss rows without an accuracy value are PO boxes and firms ("8081 Zürich Helsana").
        if not row[11]:
            return None
        region = f"CH-{state}" if state else region
    return dict(
        country=country,
        postal_code=postal_code,
        city=city,
        region=region,
        lat=float(row[9]),
        lon=float(row[10]),
    )


def import_places(path: Path) -> int:
    """Replace one country's postcodes from a manually obtained GeoNames file (DE/AT/CH.zip
    or .txt from download.geonames.org/export/zip/); no online geocoding."""
    if path.suffix == ".zip":
        with zipfile.ZipFile(path) as archive:
            text = archive.read(path.stem + ".txt").decode("utf-8")
    else:
        text = path.read_text()
    records = {}
    for row in csv.reader(io.StringIO(text), delimiter="\t"):
        if place := geonames_row(row):
            records[(place["country"], place["postal_code"], place["city"])] = place
    if not records:
        raise SystemExit("No usable GeoNames rows for a supported country")
    countries = {country for country, _, _ in records}
    with session() as db:
        # Replace, so rows filtered out by a newer importer don't linger.
        db.execute(delete(Place).where(Place.country.in_(countries)))
        values = list(records.values())
        for start in range(0, len(values), 500):
            db.execute(insert(Place).values(values[start : start + 500]))
    return len(records)


CITY_NAME = re.compile(r"^[A-Za-zÀ-ɏ' .()\-]{3,60}$")


def import_cities(path: Path) -> int:
    """Replace world_cities from a manually obtained GeoNames cities1000.zip or cities15000.zip
    (download.geonames.org/export/dump/, CC BY 4.0); Latin-script name variants only. Towns
    under 15,000 are kept for DE/AT/CH only: they tell "Lindau" (Bodensee) from its villages."""
    if path.suffix == ".zip":
        with zipfile.ZipFile(path) as archive:
            text = archive.read(path.stem + ".txt").decode("utf-8")
    else:
        text = path.read_text()
    best: dict[tuple[str, str], dict] = {}
    for row in csv.reader(io.StringIO(text), delimiter="\t", quoting=csv.QUOTE_NONE):
        if len(row) < 15 or not row[8] or not row[14].isdigit():
            continue
        if int(row[14]) < 15000 and row[8] not in ("DE", "AT", "CH"):
            continue  # cities1000: small towns only where search resolves bare town names
        city = dict(country=row[8], population=int(row[14]), lat=float(row[4]), lon=float(row[5]))
        for name in {row[1], row[2], *row[3].split(",")}:
            if CITY_NAME.match(name):
                key = (name.casefold(), row[8])
                if key not in best or best[key]["population"] < city["population"]:
                    best[key] = {"name_key": key[0], **city}
    from jobsearch.db.models import WorldCity

    with session() as db:
        db.execute(delete(WorldCity))
        values = list(best.values())
        for start in range(0, len(values), 2000):
            db.execute(insert(WorldCity).values(values[start : start + 2000]))
    return len(best)


def read_lines(paths: list[Path]):
    """Lines of plain, .gz or .zip files; `-` is stdin."""
    count = 0
    for path in paths:
        if str(path) == "-":
            # Stream `cc-ranges … | sh | jobdata extract - --source …` without storing ~14 GB.
            handles = [sys.stdin]
        elif path.suffix == ".zip":
            archive = zipfile.ZipFile(path)
            handles = [
                io.TextIOWrapper(archive.open(name), "utf-8", "replace")
                for name in archive.namelist()
                if not name.endswith("/")
            ]
        else:
            opener = gzip.open if path.suffix == ".gz" else open
            handles = [opener(path, "rt", encoding="utf-8", errors="replace")]
        for handle in handles:
            with handle:
                for line in handle:
                    count += 1
                    if count % 1_000_000 == 0:
                        print(f"extract: {count:,} lines read", file=sys.stderr, flush=True)
                    yield line


# A web address in running text: with a scheme, or starting with www. Not the domain of
# "info(at)example.de". The host, the path and the query, without the fragment.
WEB_URL = re.compile(
    r"(?:https?://|\b(?=www\.))((?:[a-z0-9-]+\.)+[a-z]{2,})(/[^\s?#<>\"']*)?(\?[^\s#<>\"']*)?", re.I
)


def document_boards(text: str) -> list:
    """The boards behind the links a document names (a member directory as PDF, a list of
    links kept by hand).

    A link to a supported ATS (sipgate.jobs.personio.de, boards.greenhouse.io/acme) is that
    vendor's board, as in Common Crawl discovery. Any other link is a generic board that
    starts at the page named: a bare host from its sitemap, like a WDC host.

    ponytail: an address broken across lines is cut short; `retype` still finds career
    hosts that point at a supported ATS.
    """
    from urllib.parse import parse_qsl, urlencode

    from jobsearch.sources.commoncrawl import Board, boards

    found = {}
    for host, path, query in WEB_URL.findall(text):
        host, path = host.lower(), path.rstrip(".,;:)") or "/"
        if host.endswith(".myworkdayjobs.com"):
            # Workday: robots.txt names a sitemap of JobPosting pages for each career site of
            # the tenant, where a board on the bare host starts (as WDC lists these tenants).
            # A link that filters its list is read as that list: filters are Workday's IDs.
            wanted = urlencode(
                [
                    (key, value)
                    for key, value in parse_qsl(query[1:].rstrip(".,;:)"))
                    if key == "q" or re.fullmatch(r"[0-9a-f]{32}", value)
                ]
            )
            names = [part for part in path.split("/") if part]
            if names and re.fullmatch(r"[a-z]{2}-[A-Z]{2}", names[0]):
                del names[0]  # The language of the page around the list.
            if wanted and names:
                address = f"https://{host}/{names[0]}?{wanted}"
                found.setdefault(address, Board("workday", host, address))
                continue
            path = "/"
        # The line a Common Crawl index would hold for this link.
        surt = ",".join(reversed(host.removeprefix("www.").split("."))) + ")" + path.lower()
        # Not the bare origin discovery gives a job host: the page named is where to start
        # (jobs.caritas-hamm.de/sitemap.xml; its root redirects to a login).
        origin = f"https://{host}/"
        vendor = [b for b in boards([surt]) if b.ats_type != "generic" or b.board_url != origin]
        try:
            item = (vendor or [Board("generic", host, safe_url(f"https://{host}{path}"))])[0]
        except ValueError:  # a job board or private host
            continue
        found.setdefault(item.board_url.replace("://www.", "://"), item)
    return list(found.values())


# The hosts generic.JOB_HOST reads as job hosts.
CAREER_LABELS = ("karriere", "careers", "career", "jobs", "job", "stellen", "bewerbung")


def career_hosts(found: list) -> list:
    """A directory lists company homepages, which carry no postings (BIOPRO, Nov 2026: none
    from 20). Each bare homepage is replaced by the career hosts that exist beside it
    (www.agilent.com: careers.agilent.com), asked from DNS alone, as `retype` does. Links
    to a job host, a career page or an ATS stay as they are; a website without a career
    host is dropped.
    """
    from concurrent.futures import ThreadPoolExecutor
    from urllib.parse import urlsplit

    from jobsearch.sources.commoncrawl import Board
    from jobsearch.sources.generic import JOB_PATH

    def addresses(host: str) -> list[str] | None:
        try:
            return sorted(socket.gethostbyname_ex(host)[2])
        except OSError:
            return None

    def beside(item) -> list:
        url = urlsplit(item.board_url)
        domain = (url.hostname or "").removeprefix("www.")
        career = domain.split(".")[0] in CAREER_LABELS or JOB_PATH.search(url.path)
        if item.ats_type != "generic" or career:
            return [item]
        # ponytail: a zone that answers for every name is skipped whole, its answers may
        # rotate; a career host with its own record there is missed.
        if addresses("zz-no-such-host." + domain):
            return []
        # karriere. and careers. with one answer are one site: the first label stands for it.
        sites = {}
        for label in CAREER_LABELS:
            if answer := addresses(f"{label}.{domain}"):
                sites.setdefault(tuple(answer), f"{label}.{domain}")
        return [Board("generic", host, f"https://{host}/") for host in sites.values()]

    # ponytail: one resolver call per name on 32 threads, about a minute per 1,000 companies.
    with ThreadPoolExecutor(32) as pool:
        return [item for items in pool.map(beside, found) for item in items]


def registry(out: Path, exclusions_file: Path):
    """The boards listed so far, without the excluded ones: rows, by URL, by host."""
    from urllib.parse import urlsplit

    rows = []
    if out.exists():
        loader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)
        rows = yaml.load(out.read_text(), Loader=loader).get("boards") or []
    keep_out = exclusions(exclusions_file)
    read = {row["discovery_source"] for row in rows}  # before a newly excluded row goes
    rows = [row for row in rows if not excluded(row["board_url"], *keep_out)]
    listed = {row["board_url"]: row for row in rows}
    hosts = {urlsplit(url).hostname: row for url, row in listed.items()}
    return rows, listed, hosts, keep_out, read


def why_not(row: dict, listed: dict, hosts: dict, keep_out: tuple) -> str:
    """Why a board that was found does not join the registry; empty when it does."""
    from urllib.parse import urlsplit

    from jobsearch.sources.urls import blocked_host

    host = urlsplit(row["board_url"]).hostname or ""
    if excluded(row["board_url"], *keep_out):
        return "excluded in data/exclusions.txt"
    if blocked_host(host):
        return "a job portal on the blocklist"
    if known := listed.get(row["board_url"]):
        return f"already listed (from {known['discovery_source']})"
    # A career host already listed under another URL (e.g. its sitemap) is not listed twice.
    if row["ats_type"] == "generic" and (known := hosts.get(host)):
        return f"on a host already read as {known['board_url']} (from {known['discovery_source']})"
    return ""


def extract(
    root: Path = Path("sources"),
    out: Path = Path("data/sources.yaml"),
    exclusions_file: Path = Path("data/exclusions.txt"),
    files: list[Path] | None = None,
    source: str | None = None,
    min_postings: int = 1,
    max_employers: int = 5,
) -> dict:
    """Write the registry `seed` loads: every board the raw inputs in `root` name.

    The list only grows: an input adds the boards not listed yet and is read once; text and
    CSV files are read every time. The input names its discovery_source:
    `commoncrawl/CC-MAIN-2026-43.cdx` is `commoncrawl:CC-MAIN-2026-43`, a WDC release
    folder `wdc:2024-12`, a document `pdf:<name>` or `txt:<name>`; the rows of a CSV file
    (a database export: name, ats_type, board_url, discovery_source) keep their own. Text
    files come first, so a link kept by hand wins over what discovery makes of its host.
    `files` with `source` reads those instead (a stream that is not stored). Boards and
    sites in data/exclusions.txt leave the list. No database is involved.

    ponytail: "read" means its source has a row, so an input without any new board is
    read again each time; keep a list of read inputs if that gets slow.
    """
    import subprocess
    from urllib.parse import urlsplit

    from jobsearch.sources.commoncrawl import Board, boards
    from jobsearch.sources.wdc import sites

    rows, listed, hosts, keep_out, read = registry(out, exclusions_file)
    if files:
        if not source:
            raise SystemExit("extract FILES needs --source, e.g. commoncrawl:CC-MAIN-2026-43")
        inputs = [(source, files)]
        read = set()  # asked for by name: read it, even into a source that has rows
    else:
        inputs = [
            (f"{path.parent.name}:{path.name.split('.cdx')[0]}", [path])
            for path in root.glob("*/*")
            if path.name.endswith((".cdx", ".cdx.gz", ".cdx.zip"))
        ]
        inputs += [
            ("wdc:" + release.name, sorted(release.glob("part_*.gz")))
            for release in root.glob("wdc/*")
            if release.is_dir()
        ]
        inputs += [
            (f"{path.suffix[1:]}:{path.stem}", [path])
            for suffix in ("pdf", "txt", "csv")
            for path in root.rglob("*." + suffix)
        ]
        unread = {path for path in root.rglob("*") if path.is_file()}
        unread -= {path for _, paths in inputs for path in paths}
        if unread := sorted(p for p in unread if not p.name.startswith(".") and p.suffix != ".idx"):
            logger.warning("Not an input (see docs/sources.md): %s", ", ".join(map(str, unread)))
    added = {}
    superseded = set()
    for tag, paths in sorted(inputs, key=lambda item: (not item[0].startswith("txt:"), item[0])):
        if (tag in read and not tag.startswith(("txt:", "csv:"))) or not paths:
            continue
        logger.info("Reading %s", tag)
        if tag.startswith("csv:"):
            found = []
            for path in paths:
                with path.open(newline="") as handle:
                    found += [
                        {
                            key: row[key]
                            for key in ("name", "ats_type", "board_url", "discovery_source")
                        }
                        for row in csv.DictReader(handle)
                    ]
        else:
            if tag.startswith("wdc"):
                # ponytail: few distinct hiringOrganization names = one employer; job boards
                # and staffing portals name many. Hosts without names pass; the crawl
                # filters further.
                items = [
                    Board("generic", site.host, f"https://{site.host}/")
                    for site in sites(read_lines(paths))
                    if site.postings >= min_postings and site.employers <= max_employers
                ]
            elif tag.startswith("pdf:"):
                # poppler's pdftotext: required for PDF extraction, not in the image.
                items = career_hosts(
                    document_boards(
                        "\n".join(
                            subprocess.run(
                                ["pdftotext", str(path), "-"],
                                check=True,
                                capture_output=True,
                                text=True,
                            ).stdout
                            for path in paths
                        )
                    )
                )
            elif tag.startswith("txt:"):
                items = document_boards("\n".join(links(path) for path in paths))
            else:
                items = boards(read_lines(paths))
            found = [
                dict(
                    name=item.slug,
                    ats_type=item.ats_type,
                    board_url=item.board_url,
                    discovery_source=tag,
                )
                for item in items
            ]
        added[tag] = 0
        for row in found:
            host = urlsplit(row["board_url"]).hostname
            generic = hosts.get(host)
            if (
                tag.startswith("csv:")
                and row["ats_type"] != "generic"
                and generic
                and generic["ats_type"] == "generic"
                and row["board_url"] not in listed
            ):
                # The database read this career host through its vendor feed since (`retype`):
                # the feed stands for the host.
                superseded.add(id(listed.pop(generic["board_url"])))
            elif why_not(row, listed, hosts, keep_out):
                continue
            listed[row["board_url"]] = hosts[host] = row
            rows.append(row)
            added[tag] += 1
    rows = [row for row in rows if id(row) not in superseded]
    text = (
        "# Generated by `make sources` from sources/; do not edit. One row per board.\n"
        "# Add a board with `make add`, keep one out in data/exclusions.txt. See docs/sources.md.\n"
        + yaml.safe_dump(
            {"boards": rows},
            default_flow_style=None,
            width=10**6,
            allow_unicode=True,
            sort_keys=False,
        )
    )
    # Written whole or not at all: listed boards outlive their raw inputs.
    temporary = out.with_name(out.name + ".tmp")
    temporary.write_text(text)
    temporary.replace(out)
    return {"boards": len(rows), "added": added}


def with_scheme(link: str) -> str:
    """People paste `jobs.example.de` as well."""
    link = link.strip()
    return link if "://" in link else "https://" + link


def check_board(ats_type: str, board_url: str) -> tuple[int, str]:
    """How many jobs a crawl would find there (read live for up to 45 seconds), and what to
    say about it."""
    import asyncio
    from urllib.parse import urlsplit

    from jobsearch.ingestion.crawl import preview
    from jobsearch.sources.commoncrawl import vendor_feed
    from jobsearch.sources.http import describe

    logging.getLogger("jobsearch.sources").setLevel(logging.WARNING)
    host = urlsplit(board_url).hostname or ""
    try:
        feed = vendor_feed(host) if ats_type == "generic" else None
    except OSError:
        return 0, f"the address {host} does not exist or does not answer"
    if feed:
        ats_type, board_url = feed  # As the crawl reads it after `retype`.
    try:
        jobs, cut = asyncio.run(preview(ats_type, board_url, host))
    except Exception as exc:
        return 0, f"could not be read ({describe(exc)})"
    if not jobs:
        return 0, "no jobs found" + (" within 45 seconds" if cut else "")
    examples = "; ".join(
        f"{job.title} ({', '.join(place.city for place in job.locations[:2] if place.city)})"
        if any(place.city for place in job.locations[:2])
        else f"{job.title} (no place)"
        for job in jobs[:3]
    )
    count = f"{len(jobs)} job{'s' * (len(jobs) != 1)}"
    return len(jobs), f"{'at least ' if cut else ''}{count} found, e.g. {examples}"


def add(
    link: str,
    root: Path = Path("sources"),
    out: Path = Path("data/sources.yaml"),
    exclusions_file: Path = Path("data/exclusions.txt"),
    anyway: bool = False,
    check=check_board,
) -> str:
    """`make add`: a career page link joins sources/links.txt and the registry, if a crawl
    would find jobs there. Says what became of it."""
    from urllib.parse import urlsplit

    link = with_scheme(link)
    found = document_boards(link)
    if not found:
        return "Not added: not a link to a public https site, or a job portal on the blocklist."
    _, listed, hosts, keep_out, _ = registry(out, exclusions_file)
    report, new = [], []
    for item in found:
        row = dict(ats_type=item.ats_type, board_url=item.board_url)
        if reason := why_not(row, listed, hosts, keep_out):
            report.append(f"Not added: {item.board_url} is {reason}.")
            host = urlsplit(item.board_url).hostname
            if known := listed.get(item.board_url) or hosts.get(host):
                report.append(f"Check: {check(known['ats_type'], known['board_url'])[1]}.")
            continue
        short, whole = (
            url.lower().partition("://")[2].removeprefix("www.").rstrip("/")
            for url in (item.board_url, link)
        )
        if item.ats_type == "generic" and short != whole:
            report.append(f"Note: only {item.board_url} is read, not the rest of your link.")
        jobs, said = check(item.ats_type, item.board_url)
        if jobs or anyway:
            new.append(item)
            report.append(f"Check: {said}.")
        else:
            report.append(
                f"Not added: {item.board_url}: {said}. If that is only for now: make add ANYWAY=1"
            )
    if new:
        root.mkdir(parents=True, exist_ok=True)
        with (root / "links.txt").open("a") as handle:
            handle.write(link.strip() + "\n")
        extract(root, out, exclusions_file)
        kinds = {"generic": "website"}
        report += [
            f"Added: {item.board_url} (read as {kinds.get(item.ats_type, item.ats_type)})."
            for item in new
        ]
    return "\n".join(report)


def exclude(
    link: str,
    reason: str,
    root: Path = Path("sources"),
    out: Path = Path("data/sources.yaml"),
    exclusions_file: Path = Path("data/exclusions.txt"),
) -> str:
    """`make exclude`: a board or site joins data/exclusions.txt with why and when, and leaves
    the registry. `jobdata seed` disables it in the database; the next crawl closes its jobs."""
    import datetime

    link = with_scheme(link)
    found = document_boards(link)
    if not found:
        return "Not excluded: not a link to a public https site, or a job portal on the blocklist."
    if all(excluded(item.board_url, *exclusions(exclusions_file)) for item in found):
        return f"Already excluded in {exclusions_file}."
    rows = registry(out, exclusions_file)[0]
    month = datetime.date.today().strftime("%b %Y")
    with exclusions_file.open("a") as handle:
        handle.write(f"# {reason.strip()} ({month})\n{link.strip()}\n")
    keep_out = exclusions(exclusions_file)
    gone = sum(excluded(row["board_url"], *keep_out) for row in rows)
    extract(root, out, exclusions_file)
    return f"Excluded: {', '.join(item.board_url for item in found)}; {gone} left the registry."


def retype() -> dict:
    """Switch generic boards whose host CNAMEs to a supported ATS to that vendor's feed.

    Keep enabled state and historical runs. Schedule the new feed immediately.
    The first vendor crawl closes the old URL-keyed jobs and stores each posting anew.
    """
    from concurrent.futures import ThreadPoolExecutor
    from urllib.parse import urlsplit

    from jobsearch.config import settings
    from jobsearch.sources.commoncrawl import CNAME_FEEDS, vendor_feed

    rules = hashlib.sha256(json.dumps(CNAME_FEEDS, sort_keys=True).encode()).hexdigest()
    hours = settings().crawl_vendor_cache_hours
    now = datetime.now(UTC)
    with session() as db:
        rows = db.execute(
            select(Company.id, Company.board_url).where(Company.ats_type == "generic")
        ).all()
        cached = (
            set(
                db.scalars(
                    select(VendorCheck.host).where(
                        VendorCheck.rules == rules,
                        VendorCheck.checked_at > now - timedelta(hours=hours),
                    )
                )
            )
            if hours
            else set()
        )
    by_host = [(company_id, urlsplit(url).hostname) for company_id, url in rows]
    hosts = {host for _, host in by_host}
    pending = hosts - cached
    logger.info(
        "Checking %d hosts for vendor feeds (%d cached)", len(pending), len(hosts) - len(pending)
    )

    def lookup(host):
        try:
            return host, vendor_feed(host)
        except OSError:
            # Resolver failures are not evidence of an unsupported host.
            return None

    feeds = {}
    if pending:
        with ThreadPoolExecutor(32) as pool:
            for n, result in enumerate(pool.map(lookup, pending), 1):
                if result is not None:
                    host, feed = result
                    feeds[host] = feed
                if n % 500 == 0:
                    logger.info("Vendor DNS checks: %d/%d hosts", n, len(pending))
    with session() as db:
        if hours:
            misses = (
                {"host": host, "checked_at": now, "rules": rules}
                for host, feed in feeds.items()
                if feed is None
            )
            for batch in batched(misses, 1000):
                db.execute(
                    insert(VendorCheck)
                    .values(list(batch))
                    .on_conflict_do_update(
                        index_elements=[VendorCheck.host], set_={"checked_at": now, "rules": rules}
                    )
                )
        taken = set(db.scalars(select(Company.board_url))) if any(feeds.values()) else set()
        changed = 0
        for company_id, host in by_host:
            feed = feeds.get(host)
            if feed is None or feed[1] in taken:
                continue
            taken.add(feed[1])
            board = db.get(Company, company_id)
            board.ats_type, board.board_url = feed
            board.empty_discoveries = 0
            board.unchanged_crawls = 0
            board.last_crawled_at = None
            changed += 1
    return {"generic": len(rows), "retyped": changed, "failed_dns": len(pending) - len(feeds)}


def main():
    parser = argparse.ArgumentParser(description="Offene Jobsuche administration")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("migrate", help="Apply generated Alembic revisions")
    p = sub.add_parser("seed", help="Load data/sources.yaml; disable data/exclusions.txt")
    p.add_argument("--file", type=Path, default=Path("data/sources.yaml"))
    p = sub.add_parser("import-cities", help="Load GeoNames cities15000 for city → country")
    p.add_argument("file", type=Path)
    p = sub.add_parser("import-places")
    p.add_argument("file", type=Path)
    p = sub.add_parser("cc-ranges", help="Print curl commands for the Common Crawl index blocks")
    p.add_argument("cluster_idx", type=Path)
    p.add_argument("--crawl", required=True, help="Crawl ID, e.g. CC-MAIN-2026-43")
    p.add_argument(
        "--career-sites", action="store_true", help="All DACH hosts, for career subdomains"
    )
    p = sub.add_parser("add", help="Add a career page link to sources/links.txt and the registry")
    p.add_argument("link")
    p.add_argument("--anyway", action="store_true", help="Also when no jobs are found there now")
    p = sub.add_parser("exclude", help="Keep a board or site out (data/exclusions.txt)")
    p.add_argument("link")
    p.add_argument("reason")
    p = sub.add_parser("remove-logo", help="Take an employer's logo down for good")
    p.add_argument("logo", help="Address of the picture on the website (…/logos/<hash>)")
    p = sub.add_parser("extract", help="Write data/sources.yaml from the raw inputs in sources/")
    p.add_argument("files", type=Path, nargs="*", help="Read these instead (- is stdin)")
    p.add_argument("--source", help="discovery_source of FILES, e.g. commoncrawl:CC-MAIN-2026-43")
    p.add_argument("--min-postings", type=int, default=1, help="WDC: postings per host")
    p.add_argument("--max-employers", type=int, default=5, help="WDC: distinct employers")
    sub.add_parser("retype", help="Read generic boards hosted on a supported ATS via its feed")
    p = sub.add_parser("create-key")
    p.add_argument("--label", default="local-development")
    p = sub.add_parser("revoke-key")
    p.add_argument("id")
    sub.add_parser("prepare-model")
    sub.add_parser("embed")
    p = sub.add_parser("crawl")
    p.add_argument(
        "--fetch-only", action="store_true", help="Skip model work and near-duplicate merging"
    )
    p.add_argument(
        "--log-only", action="store_true", help="Stream progress to stdout without JSON reports"
    )
    sub.add_parser("postprocess", help="Finish a fetch-only crawl on a model-equipped machine")
    sub.add_parser("prepare", help="Re-derive stored jobs (geocoding) without crawling")
    p = sub.add_parser("discover-skills", help="Refresh related terms or inspect a local snapshot")
    p.add_argument(
        "--snapshot", type=Path, help="Analyze a benchmark snapshot without database access"
    )
    sub.add_parser("stats", help="Read current index counts and per-board crawl status")
    sub.add_parser("dashboard", help="Write data/dashboard.html: lost boards, access requests")
    sub.add_parser("enrich", help="Run optional crawl-time attribute extraction")
    p = sub.add_parser("evaluate")
    p.add_argument("--file", type=Path, default=Path("evaluation/queries.yaml"))
    args = parser.parse_args()
    log_only = args.command == "crawl" and args.log_only
    logging.basicConfig(
        level=logging.WARNING,
        stream=sys.stdout if log_only else sys.stderr,
        format="%(asctime)s %(levelname)s %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    logging.getLogger("jobsearch").setLevel(logging.INFO)
    if args.command == "migrate":
        command.upgrade(Config("alembic.ini"), "head")
    elif args.command == "seed":
        print(json.dumps(seed(args.file)))
    elif args.command == "discover-skills":
        if args.snapshot:
            from jobsearch.skills import learn

            docs = json.loads(args.snapshot.read_text(encoding="utf-8"))["docs"]
            result = learn(docs.values())
        else:
            from jobsearch.db.skills import refresh

            result = refresh()
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif args.command == "stats":
        from jobsearch.stats import database_stats

        print(json.dumps(database_stats(), ensure_ascii=False, indent=2))
    elif args.command == "dashboard":
        from jobsearch.dashboard import write

        print(f"Open {write().resolve()}")
    elif args.command == "cc-ranges":
        from jobsearch.sources.commoncrawl import CAREER_PREFIXES, PREFIXES, range_commands

        prefixes = CAREER_PREFIXES if args.career_sites else PREFIXES
        print("\n".join(range_commands(args.cluster_idx, args.crawl, prefixes)))
    elif args.command == "add":
        print(add(args.link, anyway=args.anyway))
    elif args.command == "exclude":
        print(exclude(args.link, args.reason))
    elif args.command == "remove-logo":
        from jobsearch.ingestion.logos import remove

        with session() as db:
            names = remove(db, args.logo.rstrip("/").rsplit("/", 1)[-1])
        print(f"Removed for: {', '.join(names)}" if names else "No logo with this address.")
    elif args.command == "extract":
        result = extract(
            files=args.files,
            source=args.source,
            min_postings=args.min_postings,
            max_employers=args.max_employers,
        )
        print(json.dumps(result))
    elif args.command == "retype":
        print(json.dumps(retype()))
    elif args.command == "import-cities":
        print(json.dumps({"names": import_cities(args.file)}))
    elif args.command == "import-places":
        print(json.dumps({"places": import_places(args.file)}))
    elif args.command == "create-key":
        from jobsearch.api.auth import create_key

        print(create_key(args.label))
    elif args.command == "revoke-key":
        from uuid import UUID

        from jobsearch.db.models import ApiKey

        with session() as db:
            record = db.get(ApiKey, UUID(args.id))
            if record is None:
                raise SystemExit("Key ID not found")
            record.revoked_at = func.now()
    elif args.command == "prepare-model":
        # Download only, no torch: init runs on every deploy next to the running API, and
        # loading it here would duplicate the model in memory. The API checks
        # the dimensions when it loads the model.
        from huggingface_hub import snapshot_download

        from jobsearch.config import settings

        config = settings()
        if config.semantic_search:
            snapshot_download(
                config.embedding_model,
                revision=config.embedding_revision,
                ignore_patterns=["onnx/*", "openvino/*", "*.onnx", "*.h5", "*.msgpack", "*.ot"],
            )
            print("Model ready")
        else:
            print("Semantic search is off; no model needed")
    elif args.command == "embed":
        from jobsearch.embeddings import Encoder, embed_pending

        try:
            print(embed_pending(Encoder()))
        except DBAPIError as exc:
            # Keep bulk SQL and job parameters out of terminal logs.
            state = getattr(exc.orig, "sqlstate", None)
            transient = (
                exc.connection_invalidated
                or (isinstance(exc, OperationalError) and state is None)
                or (state or "").startswith("08")
                or state in {"40001", "40P01", "57P01", "57P02", "57P03"}
            )
            logger.error(
                "Embedding database error: %s (SQLSTATE %s). Committed pages are preserved.",
                type(exc.orig).__name__,
                state or "unknown",
            )
            sys.exit(os.EX_TEMPFAIL if transient else 1)
    elif args.command == "prepare":
        from jobsearch.db import engine
        from jobsearch.ingestion.prepare import prepare

        with engine().connect() as lock:
            if not lock.scalar(select(func.pg_try_advisory_lock(714222))):
                raise SystemExit("A crawl is running; prepare after it")
            lock.commit()
            try:
                print(json.dumps(prepare()))
            finally:
                lock.execute(select(func.pg_advisory_unlock(714222)))
    elif args.command in {"crawl", "postprocess"}:
        from jobsearch.db import engine
        from jobsearch.ingestion.crawl import crawl
        from jobsearch.stats import save_snapshot

        started_at = time.monotonic()
        logger.info("Starting %s, connecting to the database", args.command)
        with engine().connect() as lock:
            if not lock.scalar(select(func.pg_try_advisory_lock(714222))):
                raise SystemExit("Another crawl is already running")
            lock.commit()
            finished = threading.Event()

            phase = "initializing"

            def start_phase(name: str):
                nonlocal phase
                phase = name
                logger.info("%s", name)

            def heartbeat():
                while not finished.wait(60):
                    logger.info(
                        "%s running for %.0f s, %s",
                        args.command,
                        time.monotonic() - started_at,
                        phase,
                    )

            def store_statistics():
                started = time.monotonic()
                try:
                    save_snapshot()
                    logger.info("Statistics page stored in %.0f s", time.monotonic() - started)
                except Exception:
                    logger.exception("Statistics page not stored")

            def hourly():
                # A full crawl runs for days and what it stores is live at once; a page
                # stored only at its end stayed three weeks old (Nov 2026).
                # Leave startup capacity for expiry and board selection. Short runs
                # still publish the final snapshot in the cleanup path.
                while not finished.wait(3600):
                    store_statistics()

            try:
                threading.Thread(target=heartbeat, daemon=True).start()
                if args.command == "crawl":
                    start_phase("Applying database migrations")
                    command.upgrade(Config("alembic.ini"), "head")
                    start_phase("Loading company registry")
                    logger.info("Registry: %s", seed(use_cache=True))
                    # Not in seed: the init container runs that on every deploy.
                    start_phase("Checking vendor DNS records")
                    logger.info("CNAME vendor feeds: %s", retype())
                    start_phase("Crawling boards")
                    threading.Thread(target=hourly, daemon=True).start()
                    report = crawl()
                    if not log_only:
                        print(json.dumps(report, ensure_ascii=False, indent=2))
                    del report
                if args.command == "postprocess" or not args.fetch_only:
                    from jobsearch.embeddings import Encoder, embed_pending
                    from jobsearch.enrichment import enrich_pending
                    from jobsearch.ingestion.deduplicate import merge_near_duplicates

                    start_phase("Loading the embedding model")
                    encoder = Encoder()
                    start_phase("Embedding new and changed jobs")
                    embedded = embed_pending(encoder)
                    start_phase("Checking near-duplicates")
                    with session() as db:
                        merged = merge_near_duplicates(db)
                    start_phase("Embedding merged jobs")
                    embedded += embed_pending(encoder)
                    if log_only:
                        logger.info("Embedded %d jobs, merged %d duplicates", embedded, merged)
                    else:
                        print(json.dumps({"embedded": embedded, "merged": merged}))
                    start_phase("Checking optional attribute enrichment")
                    extraction = enrich_pending()
                    if not log_only:
                        print(json.dumps({"extraction": extraction}))
                from jobsearch.db.skills import refresh

                start_phase("Discovering related skills")
                try:
                    logger.info("Skill discovery: %s", refresh())
                except Exception:
                    logger.exception("Skill discovery failed. Previous suggestions retained.")
            finally:
                finished.set()
                store_statistics()  # also after a crawl that was stopped or failed
                # A disconnected Postgres session already lost its advisory lock.
                # Preserve the crawl failure instead of masking it with a second traceback.
                failed = sys.exception() is not None
                try:
                    lock.execute(select(func.pg_advisory_unlock(714222)))
                    lock.commit()
                except DBAPIError as exc:
                    if not failed or not exc.connection_invalidated:
                        raise
                    logger.warning("Crawl lock connection lost during cleanup")
        logger.info(
            "%s finished in %.1f s", args.command.capitalize(), time.monotonic() - started_at
        )
    elif args.command == "enrich":
        from jobsearch.enrichment import enrich_pending

        print(json.dumps(enrich_pending()))
    elif args.command == "evaluate":
        from jobsearch.evaluation import evaluate

        print(json.dumps(evaluate(args.file), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
