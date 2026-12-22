"""Search read-only, or write embeddings and related terms, through a production SSH tunnel."""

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
    env.setdefault("EMBEDDING_BATCH_SIZE", "32" if env["EMBEDDING_DEVICE"] == "mps" else "16")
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


class TunnelError(Exception):
    pass


@contextmanager
def tunnel(host):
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
                raise TunnelError("Production SSH tunnel failed.")
            if socket.is_socket():
                break
            time.sleep(0.1)
        else:
            raise TunnelError("Timed out opening the production SSH tunnel.")
        yield directory, ssh


def run_embeddings(host, password, production, mps_available):
    # Restart with a fresh socket and connection pool. Committed content hashes
    # are the checkpoint, including when a commit acknowledgement was lost.
    delays = (5, 10, 20, 40, 80, 160)
    for attempt in range(len(delays) + 1):
        try:
            with tunnel(host) as (directory, ssh):
                env = embedding_environment(directory, password, production, mps_available)
                print(f"Writing production embeddings on {env['EMBEDDING_DEVICE']}", flush=True)
                with process([sys.executable, "-m", "jobsearch.cli", "embed"], env=env) as worker:
                    while True:
                        try:
                            status = worker.wait(timeout=1)
                        except subprocess.TimeoutExpired:
                            if ssh.poll() is not None:
                                raise TunnelError("SSH tunnel disconnected.") from None
                            continue
                        if status == 0:
                            return
                        if status != os.EX_TEMPFAIL:
                            sys.exit(status)
                        raise TunnelError("Temporary database failure.")
        except TunnelError as exc:
            if attempt == len(delays):
                sys.exit(f"{exc} Retry limit reached. Run make embed-prod to resume.")
            delay = delays[attempt]
            print(
                f"{exc} Reconnecting in {delay}s (retry {attempt + 1}/{len(delays)}).",
                file=sys.stderr,
            )
            time.sleep(delay)


def discover_skills(host, password):
    # One transaction: a lost tunnel rolls back and keeps the previous suggestions.
    with tunnel(host) as (directory, _):
        env = {
            **os.environ,
            "DATABASE_URL": database_url(directory, password),
            "DEV_READ_ONLY": "0",
        }
        print("Learning related terms from all open production jobs", flush=True)
        with process([sys.executable, "-m", "jobsearch.cli", "discover-skills"], env=env) as worker:
            return worker.wait()


def warn_on_battery():
    try:
        power = subprocess.run(
            ["pmset", "-g", "batt"], capture_output=True, text=True, timeout=3, check=True
        )
    except (OSError, subprocess.SubprocessError):
        print("Could not check power source. Keep the Mac plugged in.", file=sys.stderr)
        return
    if "Battery Power" in power.stdout:
        print(
            "Warning: running on battery. Plug in your Mac for long runs. "
            "Low battery can put it to sleep even with caffeinate.",
            file=sys.stderr,
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--embed", action="store_true", help="Write pending production embeddings")
    parser.add_argument(
        "--discover-skills", action="store_true", help="Refresh production related terms"
    )
    args = parser.parse_args()
    host = os.getenv("PROD_SSH") or dotenv_values(".env").get("PROD_SSH")
    production = dotenv_values(".env.production", interpolate=False)
    password = production.get("POSTGRES_PASSWORD")
    if not host or host.startswith("-") or not password:
        sys.exit("Set PROD_SSH in .env and POSTGRES_PASSWORD in .env.production.")
    if args.embed or args.discover_skills:
        with ExitStack() as stack:
            if sys.platform == "darwin":
                warn_on_battery()
                stack.enter_context(process(["caffeinate", "-i", "-w", str(os.getpid())]))
            if args.discover_skills:
                sys.exit(discover_skills(host, password))
            import torch

            run_embeddings(host, password, production, torch.backends.mps.is_available())
        return

    with tunnel(host) as (directory, ssh), ExitStack() as stack:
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
    except TunnelError as exc:
        sys.exit(str(exc))
    except KeyboardInterrupt:
        sys.exit(130)
