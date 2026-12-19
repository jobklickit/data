"""Run read-only search or write embeddings through a private production SSH tunnel."""

import argparse
import os
import signal
import subprocess
import sys
import time
from contextlib import ExitStack, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

from dotenv import dotenv_values
from sqlalchemy.engine import URL

VITE = "http://127.0.0.1:5175"


def database_url(directory: str, password: str) -> str:
    url = URL.create(
        "postgresql",
        username="jobsearch",
        password=password,
        database="jobsearch",
        query={"host": directory, "port": "5432"},
    )
    return url.render_as_string(hide_password=False)


def embedding_environment(directory, password, production, mps_available):
    from jobsearch.config import Settings

    env = {**os.environ, "DATABASE_URL": database_url(directory, password), "DEV_READ_ONLY": "0"}
    # A local experiment must never select the production model or passage format.
    for field in ("model", "revision", "dimensions", "input", "query_prefix", "passage_prefix"):
        name = f"EMBEDDING_{field.upper()}"
        default = Settings.model_fields[f"embedding_{field}"].default
        env[name] = production.get(name) or str(default)
    env.setdefault("EMBEDDING_DEVICE", "mps" if mps_available else "cpu")
    env.setdefault("EMBEDDING_BATCH_SIZE", "16")
    return env


def api_environment(directory: str, password: str, semantic: str) -> dict[str, str]:
    return {
        **os.environ,
        "DATABASE_URL": database_url(directory, password),
        "DEV_READ_ONLY": "1",
        "SEMANTIC_SEARCH": os.getenv("SEMANTIC_SEARCH", semantic),
        "FRONTEND_DEV_URL": VITE,
        "PUBLIC_BASE_URL": "http://127.0.0.1:8002",
        # Restarts reuse the last index instead of a 2-minute scan; it refreshes in the background.
        "DEV_INDEX_CACHE": os.getenv(
            "DEV_INDEX_CACHE", str(Path.home() / ".cache/jobklick/dev-index.pickle")
        ),
    }


@contextmanager
def process(args, **options):
    child = subprocess.Popen(args, **options)
    try:
        yield child
    finally:
        if child.poll() is None:
            child.terminate()
            try:
                child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                child.kill()
                child.wait()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--embed", action="store_true", help="Write pending production embeddings")
    args = parser.parse_args()
    host = os.getenv("PROD_SSH") or dotenv_values(".env").get("PROD_SSH")
    production = dotenv_values(".env.production", interpolate=False)
    password = production.get("POSTGRES_PASSWORD")
    if not host or host.startswith("-") or not password:
        sys.exit("Set PROD_SSH in .env and POSTGRES_PASSWORD in .env.production.")
    with TemporaryDirectory(dir="/tmp", prefix="jk-") as directory, ExitStack() as stack:
        socket = Path(directory) / ".s.PGSQL.5432"
        ssh = stack.enter_context(
            process(
                [
                    "ssh",
                    "-N",
                    "-S",
                    "none",
                    "-o",
                    "ExitOnForwardFailure=yes",
                    "-o",
                    "ConnectTimeout=10",
                    "-o",
                    "ServerAliveInterval=20",
                    "-L",
                    f"{socket}:127.0.0.1:5432",
                    host,
                ]
            )
        )
        for _ in range(300):
            if ssh.poll() is not None:
                sys.exit("Production SSH tunnel failed. No database was started or migrated.")
            if socket.is_socket():
                break
            time.sleep(0.1)
        else:
            sys.exit("Timed out opening the production SSH tunnel.")
        if args.embed:
            import torch

            env = embedding_environment(
                directory, password, production, torch.backends.mps.is_available()
            )
            print(f"Writing production embeddings on {env['EMBEDDING_DEVICE']}", flush=True)
            with process([sys.executable, "-m", "jobsearch.cli", "embed"], env=env) as worker:
                sys.exit(worker.wait())
        env = api_environment(directory, password, production.get("SEMANTIC_SEARCH") or "0")
        # Verify the actual database session before starting either development server.
        subprocess.run(
            [
                sys.executable,
                "-c",
                "from jobsearch.db import engine\n"
                "with engine().connect() as db:\n"
                "    if db.exec_driver_sql('SHOW transaction_read_only').scalar() != 'on':\n"
                "        raise SystemExit('Expected read-only PostgreSQL')",
            ],
            env=env,
            check=True,
        )
        print("Production search (read-only) at http://127.0.0.1:8002", flush=True)
        vite = stack.enter_context(
            process(
                ["node_modules/.bin/vite", "--host", "127.0.0.1", "--port", "5175"],
                cwd="frontend",
                env={**os.environ, "FRONTEND_DEV_URL": VITE},
            )
        )
        api = stack.enter_context(
            process(
                [
                    sys.executable,
                    "-m",
                    "uvicorn",
                    "jobsearch.api.app:app",
                    "--host",
                    "127.0.0.1",
                    "--port",
                    "8002",
                    "--no-access-log",
                ],
                env=env,
            )
        )
        while True:
            for child in (ssh, vite, api):
                if child.poll() is not None:
                    sys.exit(child.returncode or 1)
            time.sleep(0.25)


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, signal.default_int_handler)
    try:
        main()
    except KeyboardInterrupt:
        pass
