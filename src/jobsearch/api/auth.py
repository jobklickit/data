import hashlib
import hmac
import secrets
import threading
import time
from uuid import uuid4

from fastapi import HTTPException, Request, Security
from fastapi.security import APIKeyHeader
from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from jobsearch.config import settings
from jobsearch.db import session
from jobsearch.db.models import ApiKey, RateLimitBucket

api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)


def create_key(label: str) -> str:
    key = "jobs_" + secrets.token_urlsafe(32)
    with session() as db:
        db.add(
            ApiKey(
                id=uuid4(),
                label=label,
                key_hash=hashlib.sha256(key.encode()).hexdigest(),
                requests_per_minute=settings().api_requests_per_minute,
            )
        )
    return key


# Production-backed local development must not write rate counters to the VPS.
_local_counts: dict[str, int] = {}
_local_minute = -1
_local_lock = threading.Lock()


def local_count(identity: str, minute: int) -> int:
    global _local_minute
    with _local_lock:
        if minute != _local_minute:
            _local_counts.clear()
            _local_minute = minute
        _local_counts[identity] = _local_counts.get(identity, 0) + 1
        return _local_counts[identity]


def rate_limit(db: Session, identity: str, limit: int) -> None:
    minute = int(time.time()) // 60
    if settings().dev_read_only:
        count = local_count(identity, minute)
    else:
        statement = insert(RateLimitBucket).values(identity=identity, minute=minute, count=1)
        count = db.scalar(
            statement.on_conflict_do_update(
                index_elements=[RateLimitBucket.identity, RateLimitBucket.minute],
                set_={"count": RateLimitBucket.count + 1},
            ).returning(RateLimitBucket.count)
        )
        db.execute(delete(RateLimitBucket).where(RateLimitBucket.minute < minute - 2))
    if count is None or count > limit:
        raise HTTPException(
            429,
            "Zu viele Anfragen. Bitte kurz warten.",
            headers={"Retry-After": str(60 - int(time.time()) % 60)},
        )


def ip_identity(request: Request) -> str:
    # Read only the ASGI client address. In Compose, Uvicorn trusts the internal
    # network and Nginx overwrites forwarded headers; the app port is not published.
    address = request.client.host if request.client else "unknown"
    return hmac.new(settings().rate_limit_secret.encode(), address.encode(), "sha256").hexdigest()


def require_key(key: str | None = Security(api_key_header)) -> None:
    if not key or len(key) > 200:
        raise HTTPException(401, "API-Schlüssel erforderlich")
    with session() as db:
        record = db.scalar(
            select(ApiKey).where(
                ApiKey.key_hash == hashlib.sha256(key.encode()).hexdigest(),
                ApiKey.revoked_at.is_(None),
            )
        )
        if record is None:
            raise HTTPException(401, "Ungültiger API-Schlüssel")
        rate_limit(db, "key:" + str(record.id), record.requests_per_minute)
