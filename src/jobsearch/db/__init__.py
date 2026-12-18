from contextlib import contextmanager
from functools import lru_cache

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from jobsearch.config import settings


@lru_cache
def engine():
    url = settings().database_url.replace("postgresql://", "postgresql+psycopg://", 1)
    # Crawl DB slots plus the crawl's advisory-lock connection and one spare.
    size = max(5, settings().crawl_db_concurrency + 2)
    options = "-c jit=off"
    if settings().dev_read_only:
        options += " -c default_transaction_read_only=on"
    return create_engine(
        url,
        pool_size=size,
        max_overflow=0,
        pool_timeout=5,
        pool_pre_ping=True,
        hide_parameters=True,
        # JIT compiled every broad search for ~12 ms+ and won nothing on queries this short.
        connect_args={"options": options},
    )


@contextmanager
def session():
    with Session(engine()) as db, db.begin():
        yield db
