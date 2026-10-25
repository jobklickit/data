import argparse
import csv
import io
import json
import logging
import zipfile
from pathlib import Path

import yaml
from alembic import command
from alembic.config import Config
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert

from jobsearch.db import session
from jobsearch.db.models import Company, Place
from jobsearch.locations import bootstrap_places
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
                    },
                )
            )
        bootstrap_places(db)
    return len(rows)


def import_places(path: Path) -> int:
    """Read a manually obtained GeoNames DE.zip/DE.txt; no online geocoding."""
    if path.suffix == ".zip":
        with zipfile.ZipFile(path) as archive:
            text = archive.read("DE.txt").decode("utf-8")
    else:
        text = path.read_text()
    records = {}
    for row in csv.reader(io.StringIO(text), delimiter="\t"):
        if len(row) < 12 or row[0] != "DE" or not row[9] or not row[10]:
            continue
        records[(row[1], row[2])] = dict(
            postal_code=row[1], city=row[2], region=row[3], lat=float(row[9]), lon=float(row[10])
        )
    with session() as db:
        values = list(records.values())
        for start in range(0, len(values), 500):
            statement = insert(Place).values(values[start : start + 500])
            db.execute(
                statement.on_conflict_do_update(
                    index_elements=[Place.postal_code, Place.city],
                    set_={
                        key: getattr(statement.excluded, key) for key in ("region", "lat", "lon")
                    },
                )
            )
    return len(records)


def main():
    logging.basicConfig(level=logging.WARNING, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    logging.getLogger("jobsearch").setLevel(logging.INFO)
    parser = argparse.ArgumentParser(description="Offene Jobsuche administration")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("migrate", help="Apply generated Alembic revisions")
    p = sub.add_parser("seed")
    p.add_argument("--file", type=Path, default=Path("data/companies.yaml"))
    p = sub.add_parser("import-places")
    p.add_argument("file", type=Path)
    p = sub.add_parser("create-key")
    p.add_argument("--label", default="local-development")
    p = sub.add_parser("revoke-key")
    p.add_argument("id")
    sub.add_parser("prepare-model")
    sub.add_parser("embed")
    sub.add_parser("crawl")
    sub.add_parser("stats", help="Read current index counts and per-board crawl status")
    sub.add_parser("bootstrap-places", help="Load the bundled offline Wikidata snapshot")
    sub.add_parser(
        "refresh-places", help="Refresh bundled city data via permitted Wikidata JSON URLs"
    )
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
    elif args.command == "import-places":
        print(json.dumps({"places": import_places(args.file)}))
    elif args.command == "bootstrap-places":
        with session() as db:
            print(json.dumps({"places": bootstrap_places(db)}))
    elif args.command == "refresh-places":
        import asyncio

        from jobsearch.config import settings
        from jobsearch.locations import refresh_snapshot
        from jobsearch.sources.http import PoliteClient

        async def refresh():
            async with PoliteClient(settings()) as client:
                return await refresh_snapshot(client)

        snapshot = asyncio.run(refresh())
        with session() as db:
            bootstrap_places(db)
        print(json.dumps({"cities": len(snapshot["places"])}))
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
    elif args.command in {"prepare-model", "embed"}:
        from jobsearch.embeddings import Encoder, embed_pending

        encoder = Encoder(download=args.command == "prepare-model")
        print("Model ready" if args.command == "prepare-model" else embed_pending(encoder))
    elif args.command == "crawl":
        from jobsearch.db import engine
        from jobsearch.embeddings import Encoder, embed_pending
        from jobsearch.enrichment import enrich_pending
        from jobsearch.ingestion.crawl import crawl
        from jobsearch.ingestion.deduplicate import merge_near_duplicates

        logger.info("Starting crawl; connecting to the database")
        with engine().connect() as lock:
            if not lock.scalar(select(func.pg_try_advisory_lock(714222))):
                raise SystemExit("Another crawl is already running")
            lock.commit()
            try:
                logger.info("Applying database migrations")
                command.upgrade(Config("alembic.ini"), "head")
                logger.info("Loading company registry and offline location data")
                seed(Path("data/companies.yaml"))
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
