"""Schema source of truth. Generate changes with Alembic autogenerate."""

from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from pgvector.sqlalchemy import VECTOR
from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Computed,
    DateTime,
    ForeignKey,
    Identity,
    Index,
    Integer,
    LargeBinary,
    MetaData,
    Numeric,
    String,
    Text,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, TSVECTOR
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from jobsearch.config import settings


class Base(DeclarativeBase):
    metadata = MetaData(
        naming_convention={
            "ix": "ix_%(column_0_label)s",
            "uq": "uq_%(table_name)s_%(column_0_name)s",
            "ck": "ck_%(table_name)s_%(constraint_name)s",
            "fk": "fk_%(table_name)s_%(column_0_name)s",
            "pk": "pk_%(table_name)s",
        }
    )


class RegistryImport(Base):
    __tablename__ = "registry_import"
    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=False)
    digest: Mapped[str] = mapped_column(Text)
    boards: Mapped[int]
    companies: Mapped[int]


class VendorCheck(Base):
    """Successful DNS lookups where the host did not point to a supported feed."""

    __tablename__ = "vendor_checks"
    host: Mapped[str] = mapped_column(Text, primary_key=True)
    rules: Mapped[str] = mapped_column(Text)
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Company(Base):
    __tablename__ = "companies"
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    name: Mapped[str] = mapped_column(Text)
    ats_type: Mapped[str] = mapped_column(String(30))
    board_url: Mapped[str] = mapped_column(Text, unique=True)
    discovery_source: Mapped[str] = mapped_column(Text)
    enabled: Mapped[bool] = mapped_column(default=True, server_default=text("true"))
    empty_discoveries: Mapped[int] = mapped_column(server_default=text("0"))
    unchanged_crawls: Mapped[int] = mapped_column(server_default=text("0"))
    last_crawl_status: Mapped[str | None] = mapped_column(Text)
    last_crawled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class EmployerLogo(Base):
    """The logo an employer's postings on one board state. Keyed by both, so employers that
    share a name never share a logo. `digest` without `data` is a picture we don't show."""

    __tablename__ = "employer_logos"
    company_id: Mapped[int] = mapped_column(
        ForeignKey("companies.id", ondelete="CASCADE"), primary_key=True
    )
    employer: Mapped[str] = mapped_column(Text, primary_key=True)
    url: Mapped[str] = mapped_column(Text)
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    digest: Mapped[str | None] = mapped_column(String(64), index=True)
    media_type: Mapped[str | None] = mapped_column(Text)
    data: Mapped[bytes | None] = mapped_column(LargeBinary, deferred=True)


class CrawlRun(Base):
    __tablename__ = "crawl_runs"
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"))
    scope: Mapped[str] = mapped_column(Text)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str] = mapped_column(default="running")
    complete: Mapped[bool] = mapped_column(default=False)
    seen_count: Mapped[int] = mapped_column(default=0)
    error_code: Mapped[str | None]


class Job(Base):
    __tablename__ = "jobs"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    source: Mapped[str]
    source_job_id: Mapped[str]
    company_name: Mapped[str] = mapped_column(Text)
    title: Mapped[str] = mapped_column(Text)
    normalized_title: Mapped[str | None] = mapped_column(Text)
    seniority: Mapped[str | None] = mapped_column(Text)
    gender_marker: Mapped[str | None] = mapped_column(Text)
    opportunity_key: Mapped[bytes | None]
    description_text: Mapped[str] = mapped_column(Text)
    snippet: Mapped[str] = mapped_column(Text)
    canonical_url: Mapped[str] = mapped_column(Text)
    apply_url: Mapped[str | None] = mapped_column(Text)
    location_text: Mapped[str] = mapped_column(Text)
    remote_type: Mapped[str]
    employment_type: Mapped[list[str]] = mapped_column(ARRAY(Text))
    offer_type: Mapped[str]
    entry_level: Mapped[bool]
    classification_evidence: Mapped[str] = mapped_column(Text)
    salary_min: Mapped[Decimal | None] = mapped_column(Numeric)
    salary_max: Mapped[Decimal | None] = mapped_column(Numeric)
    salary_currency: Mapped[str | None]
    salary_period: Mapped[str | None]
    posted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    is_staffing_agency: Mapped[bool | None]
    exact_hash: Mapped[str] = mapped_column(index=True)
    content_hash: Mapped[str]
    # Every workplace country ("" for unknown), kept with job_locations by store.rebuild_job:
    # the country filter then reads no other table.
    countries: Mapped[list[str]] = mapped_column(ARRAY(String(2)), server_default="{}")
    # The first two parts of search_vector, small and in the row: a search ranks every
    # match by it without re-parsing titles or reading search_vector (out of line).
    title_vector: Mapped[Any] = mapped_column(
        TSVECTOR,
        Computed(
            "setweight(to_tsvector('german', title), 'A') || "
            "setweight(to_tsvector('german', company_name || ' ' || location_text), 'B')",
            persisted=True,
        ),
    )
    search_vector: Mapped[Any] = mapped_column(
        TSVECTOR,
        Computed(
            "setweight(to_tsvector('german', title), 'A') || "
            "setweight(to_tsvector('german', company_name || ' ' || location_text), 'B') || "
            "setweight(to_tsvector('german', offer_type || ' ' || description_text), 'C')",
            persisted=True,
        ),
    )
    __table_args__ = (
        CheckConstraint(
            "remote_type IN ('onsite','hybrid','remote','unknown')", name="remote_type"
        ),
        CheckConstraint(
            "offer_type IN ('job','ausbildung','dual','praktikum','werkstudent','trainee')",
            name="offer_type",
        ),
        Index(
            "ix_jobs_fts",
            "search_vector",
            postgresql_using="gin",
            postgresql_where=text("closed_at IS NULL"),
        ),
        Index(
            "ix_jobs_open_filters",
            "offer_type",
            "posted_at",
            postgresql_where=text("closed_at IS NULL"),
        ),
    )


class JobSearch(Base):
    """What a keyword search reads: one narrow row per open job, so matching and title ranking
    never touch the wide jobs rows. A trigger
    on jobs (migration b8e1f4c7a920) writes it when a job's text changes, opens or closes.
    search_vector differs from jobs.search_vector in one weight: the offer type is D, so
    'C' is the description alone (the text filters); rank with RANK_WEIGHTS for the same order.
    ponytail: jobs.search_vector, jobs.title_vector and ix_jobs_fts
    are unused by search now; drop them in a follow-up migration once this runs on prod."""

    __tablename__ = "job_search"
    # A small integer instead of the uuid: a broad word matches tens of thousands of jobs,
    # and their numbers travel to the API's in-memory index (jobsearch.index).
    n: Mapped[int] = mapped_column(Integer, Identity(), primary_key=True)
    job_id: Mapped[UUID] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"), unique=True)
    title_vector: Mapped[Any] = mapped_column(TSVECTOR)
    search_vector: Mapped[Any] = mapped_column(TSVECTOR)
    __table_args__ = (
        Index("ix_job_search_fts", "search_vector", postgresql_using="gin"),
        # Out of line above 256 bytes: the rows a match reads hold little but title_vector.
        {"postgresql_with": {"toast_tuple_target": 256}},
    )


class JobSource(Base):
    __tablename__ = "job_sources"
    company_id: Mapped[int] = mapped_column(ForeignKey("companies.id"), primary_key=True)
    source_job_id: Mapped[str] = mapped_column(primary_key=True)
    job_id: Mapped[UUID] = mapped_column(ForeignKey("jobs.id"), index=True)
    canonical_url: Mapped[str] = mapped_column(Text)
    snapshot: Mapped[dict[str, Any]] = mapped_column(JSONB)
    valid_through: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        Index(
            "ix_job_sources_open_deadline",
            "valid_through",
            postgresql_where=text("closed_at IS NULL AND valid_through IS NOT NULL"),
        ),
    )
    first_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    last_seen_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_run_id: Mapped[int | None] = mapped_column(ForeignKey("crawl_runs.id"))


class JobLocation(Base):
    __tablename__ = "job_locations"
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    job_id: Mapped[UUID] = mapped_column(ForeignKey("jobs.id", ondelete="CASCADE"), index=True)
    city: Mapped[str] = mapped_column(Text)
    postal_code: Mapped[str | None]
    country: Mapped[str]
    region: Mapped[str | None]
    lat: Mapped[float | None]
    lon: Mapped[float | None]
    precision: Mapped[str]
    __table_args__ = (
        CheckConstraint("lat BETWEEN -90 AND 90", name="latitude"),
        CheckConstraint("lon BETWEEN -180 AND 180", name="longitude"),
        CheckConstraint("(lat IS NULL) = (lon IS NULL)", name="coordinate_pair"),
        Index("ix_job_locations_coordinates", "lat", "lon"),
    )


class EmbeddingModel(Base):
    __tablename__ = "embedding_models"
    model_key: Mapped[str] = mapped_column(Text, primary_key=True)
    dimensions: Mapped[int]


class JobEmbedding(Base):
    __tablename__ = "job_embeddings"
    job_id: Mapped[UUID] = mapped_column(
        ForeignKey("jobs.id", ondelete="CASCADE"), primary_key=True
    )
    model_key: Mapped[str] = mapped_column(
        ForeignKey("embedding_models.model_key"), primary_key=True
    )
    content_hash: Mapped[str]
    embedding: Mapped[Any] = mapped_column(VECTOR(settings().embedding_dimensions))


class SkillLinks(Base):
    """One indexed lookup per query term, replaced atomically by the worker."""

    __tablename__ = "skill_links"
    term: Mapped[str] = mapped_column(Text, primary_key=True)
    suggestions: Mapped[list[dict]] = mapped_column(JSONB)


class StatsSnapshot(Base):
    """The statistics page, computed once after each crawl (id is always 1)."""

    __tablename__ = "stats_snapshot"
    id: Mapped[int] = mapped_column(primary_key=True)
    computed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    data: Mapped[dict] = mapped_column(JSONB)


class HttpResource(Base):
    __tablename__ = "http_resources"
    url: Mapped[str] = mapped_column(Text, primary_key=True)
    etag: Mapped[str | None] = mapped_column(Text)
    last_modified: Mapped[str | None] = mapped_column(Text)


class Place(Base):
    __tablename__ = "places"
    # AT and CH share four-digit postcodes (8000 is Graz and Zürich), so country is part of the key.
    country: Mapped[str] = mapped_column(primary_key=True, server_default="DE")
    postal_code: Mapped[str] = mapped_column(primary_key=True)
    city: Mapped[str] = mapped_column(Text, primary_key=True)
    city_key: Mapped[str] = mapped_column(Text, Computed("lower(city)", persisted=True), index=True)
    region: Mapped[str | None]
    lat: Mapped[float]
    lon: Mapped[float]


class WorldCity(Base):
    """GeoNames cities15000: name variants of cities worldwide with country and point.

    Resolves places the DACH postcode table cannot: foreign cities ("Amsterdam") and English
    names of DACH cities ("Munich")."""

    __tablename__ = "world_cities"
    name_key: Mapped[str] = mapped_column(Text, primary_key=True)
    country: Mapped[str] = mapped_column(String(2), primary_key=True)
    population: Mapped[int] = mapped_column(BigInteger)
    lat: Mapped[float]
    lon: Mapped[float]


class ApiKey(Base):
    __tablename__ = "api_keys"
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    key_hash: Mapped[str] = mapped_column(unique=True)
    label: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    requests_per_minute: Mapped[int]
    __table_args__ = (CheckConstraint("requests_per_minute > 0", name="positive_limit"),)


class RateLimitBucket(Base):
    __tablename__ = "rate_limit_buckets"
    identity: Mapped[str] = mapped_column(primary_key=True)
    minute: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    count: Mapped[int]
