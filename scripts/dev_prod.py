"""Run local search against production over a private Unix socket, without migrations."""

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


def api_environment(directory: str, password: str, semantic: str) -> dict[str, str]:
    url = URL.create(
        "postgresql",
        username="jobsearch",
        password=password,
        database="jobsearch",
        query={"host": directory, "port": "5432"},
    )
    return {
        **os.environ,
        "DATABASE_URL": url.render_as_string(hide_password=False),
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
