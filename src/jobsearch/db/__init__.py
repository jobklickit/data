from contextlib import contextmanager
from functools import lru_cache

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from jobsearch.config import settings


@lru_cache
def engine():
    url = settings().database_url.replace("postgresql://", "postgresql+psycopg://", 1)
    return create_engine(
        url, pool_size=5, max_overflow=0, pool_timeout=5, pool_pre_ping=True, hide_parameters=True
    )


@contextmanager
def session():
    with Session(engine()) as db, db.begin():
        yield db
