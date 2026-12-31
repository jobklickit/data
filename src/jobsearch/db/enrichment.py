from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import DateTime, ForeignKey, Numeric
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from jobsearch.db.models import Base


class ExtractionRun(Base):
    __tablename__ = "extraction_runs"
    job_id: Mapped[UUID] = mapped_column(
        ForeignKey("jobs.id", ondelete="CASCADE"), primary_key=True
    )
    extractor_key: Mapped[str] = mapped_column(primary_key=True)
    content_hash: Mapped[str]
    status: Mapped[str]
    attempted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error_code: Mapped[str | None]


class ExtractionUsage(Base):
    __tablename__ = "extraction_usage"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    extractor_key: Mapped[str]
    reserved_usd: Mapped[Decimal] = mapped_column(Numeric(14, 8))
    charged_usd: Mapped[Decimal | None] = mapped_column(Numeric(14, 8))
    status: Mapped[str]
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class DecisionAudit(Base):
    __tablename__ = "decision_audits"
    job_id: Mapped[UUID] = mapped_column(
        ForeignKey("jobs.id", ondelete="CASCADE"), primary_key=True
    )
    extractor_key: Mapped[str] = mapped_column(primary_key=True)
    content_hash: Mapped[str]
    judgments: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)
    observed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
