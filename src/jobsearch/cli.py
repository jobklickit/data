import argparse
import csv
import gzip
import io
import json
import logging
import re
import sys
import threading
import time
import zipfile
from pathlib import Path

import yaml
from alembic import command
from alembic.config import Config
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert

from jobsearch.db import session
from jobsearch.db.models import Company, Place
from jobsearch.ingestion.geocode import COUNTRIES, region_code
from jobsearch.sources.urls import safe_url

logger = logging.getLogger(__name__)


def seed(path: Path) -> int:
    rows = yaml.safe_load(path.read_text())["companies"]
    with session() as db:
        for row in rows:
            statement = insert(Company).values(
                name=row["name"],
                ats_type=row["ats_type"],
                board_url=safe_url(row["board_url"]),
                discovery_source=row["discovery_source"],
                enabled=row.get("enabled", True),
            )
            db.execute(
                statement.on_conflict_do_update(
                    index_elements=[Company.board_url],
                    set_={
                        "name": row["name"],
                        "ats_type": row["ats_type"],
                        "discovery_source": row["discovery_source"],
                        # The registry is authoritative: re-enables a board a crawl disabled.
                        "enabled": row.get("enabled", True),
                    },
                )
            )
    return len(rows)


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


def discover(paths: list[Path], source: str, min_postings: int = 1, max_employers: int = 5) -> dict:
    """Register discovered boards; existing registry rows are left untouched.

    `wdc:*` sources read Web Data Commons JobPosting quads and register each employer
    career host as a generic board; anything else reads Common Crawl CDX lines.
    """
    from urllib.parse import urlsplit

    from jobsearch.sources.commoncrawl import Board, boards
    from jobsearch.sources.wdc import sites

    def lines():
        count = 0
        for line in raw_lines():
            count += 1
            if count % 1_000_000 == 0:
                print(f"discover: {count:,} index lines read", file=sys.stderr, flush=True)
            yield line

    def raw_lines():
        for path in paths:
            if str(path) == "-":
                # Stream `cc-ranges … | sh | jobdata discover -` without storing ~14 GB.
                yield from sys.stdin
                continue
            opener = gzip.open if path.suffix == ".gz" else open
            with opener(path, "rt", encoding="utf-8", errors="replace") as handle:
                yield from handle

    from jobsearch.sources.urls import blocked_host

    with session() as db:
        known = {urlsplit(url).hostname for url in db.scalars(select(Company.board_url))}
    if source.startswith("wdc"):
        # ponytail: few distinct hiringOrganization names = one employer; job boards and
        # staffing portals name many. Hosts without names pass; the crawl filters further.
        found = [
            Board("generic", site.host, f"https://{site.host}/")
            for site in sites(lines())
            if site.postings >= min_postings
            and site.employers <= max_employers
            and site.host not in known
            and not blocked_host(site.host)
        ]
    else:
        # A career host already registered under another URL (e.g. its sitemap) is skipped.
        found = [
            item
            for item in boards(lines())
            if (item.ats_type != "generic" or urlsplit(item.board_url).hostname not in known)
            and not blocked_host(urlsplit(item.board_url).hostname or "")
        ]
    with session() as db:
        added = 0
        for item in found:
            added += (
                db.execute(
                    insert(Company)
                    .values(
                        name=item.slug,
                        ats_type=item.ats_type,
                        board_url=item.board_url,
                        discovery_source=source,
                    )
                    .on_conflict_do_nothing(index_elements=[Company.board_url])
                    .returning(Company.id)
                ).first()
                is not None
            )
    return {"found": len(found), "added": added}


def retype() -> dict:
    """Switch generic boards whose host CNAMEs to a supported ATS to that vendor's feed.

    Only this direction, and only the type and URL: `enabled` and crawl history stay.
    The first vendor crawl closes the old URL-keyed jobs and stores each posting anew.
    """
    from concurrent.futures import ThreadPoolExecutor
    from urllib.parse import urlsplit

    from jobsearch.sources.commoncrawl import vendor_feed

    with session() as db:
        rows = db.execute(
            select(Company.id, Company.board_url).where(Company.ats_type == "generic")
        ).all()
        hosts = {urlsplit(url).hostname for _, url in rows}
        # ponytail: one DNS lookup per host on 32 threads; dead hosts wait for resolver timeouts.
        with ThreadPoolExecutor(32) as pool:
            feeds = dict(zip(hosts, pool.map(vendor_feed, hosts), strict=True))
        taken = set(db.scalars(select(Company.board_url)))
        changed = 0
        for company_id, url in rows:
            feed = feeds[urlsplit(url).hostname]
            if feed is None or feed[1] in taken:
                continue
            taken.add(feed[1])
            board = db.get(Company, company_id)
            board.ats_type, board.board_url = feed
            changed += 1
    return {"generic": len(rows), "retyped": changed}


def discover_pending(root: Path = Path("data")) -> None:
    """Register boards from discovery files not imported yet (see docs/sources.md).

    Each CDX file (`data/commoncrawl/`, `data/join/` from `make discover-join`) and WDC
    release is read once; a `.imported` marker next to it records that, since a WDC
    release takes minutes to parse. The folder names the source: `join:2026-11-20`.
    """
    inputs = [(cdx, [cdx], f"{cdx.parent.name}:{cdx.stem}") for cdx in root.glob("*/*.cdx")]
    inputs += [
        (release, sorted(release.glob("part_*.gz")), "wdc:" + release.name)
        for release in root.glob("wdc/*")
        if release.is_dir()
    ]
    for path, files, source in sorted(inputs):
        marker = path.with_name(path.name + ".imported")
        if not files or marker.exists():
            continue
        logger.info("Discovering boards from %s", path)
        logger.info("%s: %s", source, discover(files, source))
        logger.info("CNAME vendor feeds: %s", retype())
        try:
            marker.touch()
        except OSError:
            logger.warning("Cannot mark %s as imported; it is read again next crawl", path)


def main():
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    logging.getLogger("jobsearch").setLevel(logging.INFO)
    parser = argparse.ArgumentParser(description="Offene Jobsuche administration")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("migrate", help="Apply generated Alembic revisions")
    p = sub.add_parser("seed")
    p.add_argument("--file", type=Path, default=Path("data/companies.yaml"))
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
    p = sub.add_parser("discover", help="Register job boards from Common Crawl or WDC files")
    p.add_argument("files", type=Path, nargs="+")
    p.add_argument("--source", default="commoncrawl", help="Recorded discovery_source")
    p.add_argument("--min-postings", type=int, default=1, help="WDC: postings per host")
    p.add_argument("--max-employers", type=int, default=5, help="WDC: distinct employers")
    sub.add_parser("retype", help="Read generic boards hosted on a supported ATS via its feed")
    p = sub.add_parser("create-key")
    p.add_argument("--label", default="local-development")
    p = sub.add_parser("revoke-key")
    p.add_argument("id")
    sub.add_parser("prepare-model")
    sub.add_parser("embed")
    sub.add_parser("crawl")
    sub.add_parser("prepare", help="Re-derive stored jobs (geocoding) without crawling")
    sub.add_parser("stats", help="Read current index counts and per-board crawl status")
    sub.add_parser("enrich", help="Run optional crawl-time attribute extraction")
    p = sub.add_parser("evaluate")
    p.add_argument("--file", type=Path, default=Path("evaluation/queries.yaml"))
    args = parser.parse_args()
    if args.command == "migrate":
        command.upgrade(Config("alembic.ini"), "head")
    elif args.command == "seed":
        print(json.dumps({"companies": seed(args.file)}))
    elif args.command == "stats":
        from jobsearch.stats import database_stats

        print(json.dumps(database_stats(), ensure_ascii=False, indent=2))
    elif args.command == "cc-ranges":
        from jobsearch.sources.commoncrawl import CAREER_PREFIXES, PREFIXES, range_commands

        prefixes = CAREER_PREFIXES if args.career_sites else PREFIXES
        print("\n".join(range_commands(args.cluster_idx, args.crawl, prefixes)))
    elif args.command == "discover":
        print(json.dumps(discover(args.files, args.source, args.min_postings, args.max_employers)))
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

        print(embed_pending(Encoder()))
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
    elif args.command == "crawl":
        from jobsearch.db import engine
        from jobsearch.embeddings import Encoder, embed_pending
        from jobsearch.enrichment import enrich_pending
        from jobsearch.ingestion.crawl import crawl
        from jobsearch.ingestion.deduplicate import merge_near_duplicates
        from jobsearch.stats import save_snapshot

        logger.info("Starting crawl; connecting to the database")
        with engine().connect() as lock:
            if not lock.scalar(select(func.pg_try_advisory_lock(714222))):
                raise SystemExit("Another crawl is already running")
            lock.commit()
            finished = threading.Event()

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
                store_statistics()
                while not finished.wait(3600):
                    store_statistics()

            try:
                logger.info("Applying database migrations")
                command.upgrade(Config("alembic.ini"), "head")
                logger.info("Loading company registry")
                seed(Path("data/companies.yaml"))
                discover_pending()
                threading.Thread(target=hourly, daemon=True).start()
                print(json.dumps(crawl(), ensure_ascii=False, indent=2))
                logger.info("Loading the local CPU embedding model")
                encoder = Encoder()
                logger.info("Embedding new and changed jobs")
                embedded = embed_pending(encoder)
                logger.info("Checking near-duplicates")
                with session() as db:
                    merged = merge_near_duplicates(db)
                embedded += embed_pending(encoder)
                print(json.dumps({"embedded": embedded, "merged": merged}))
                logger.info("Checking optional attribute enrichment")
                print(json.dumps({"extraction": enrich_pending()}))
                logger.info("Crawl finished")
            finally:
                finished.set()
                store_statistics()  # also after a crawl that was stopped or failed
                lock.execute(select(func.pg_advisory_unlock(714222)))
                lock.commit()
    elif args.command == "enrich":
        from jobsearch.enrichment import enrich_pending

        print(json.dumps(enrich_pending()))
    elif args.command == "evaluate":
        from jobsearch.evaluation import evaluate

        print(json.dumps(evaluate(args.file), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
