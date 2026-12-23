import hashlib
from decimal import Decimal
from functools import lru_cache
from typing import Literal
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    public_base_url: str = "https://data.jobklick.it"
    frontend_dev_url: str = ""
    dev_read_only: bool = False
    # Development only: reuse the last search index across API restarts.
    dev_index_cache: str = ""
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")
    database_url: str = "postgresql://jobsearch:local-development-only@localhost:5432/jobsearch"
    crawler_contact_url: str = ""
    crawl_empty_max_days: int = Field(28, ge=7, le=28)
    crawl_stable_max_hours: int = Field(72, ge=0, le=72)
    crawl_vendor_cache_hours: int = Field(168, ge=0, le=720)
    crawl_interval_seconds: float = Field(2, ge=1)
    # Requests in flight across all hosts; each host still gets one per crawl_interval, so
    # this (x4 = boards in flight) is what bounds the many single-host career sites.
    # At 96 slots the crawler can run 384 independent boards plus shared platforms.
    crawl_global_concurrency: int = Field(64, ge=1, le=96)
    crawl_parse_processes: int = Field(0, ge=0, le=16)
    crawl_parse_queue_size: int = Field(8, ge=0, le=128)
    # Boards saving to the database at once. 1 keeps writes serialized (no two boards race
    # on a shared canonical job); raise it when the database is remote. A write conflict
    # fails one board's save, retried next crawl.
    crawl_db_concurrency: int = Field(1, ge=1, le=16)
    # Large Greenhouse boards with content=true reach ~45 MB (Anduril, 2026-10). Peak crawl
    # memory is at worst 2 x crawl_max_bytes x crawl_global_concurrency; in practice far less,
    # since only Greenhouse sends bodies that large and it shares one host slot. Lower either
    # if the crawl container is tight.
    crawl_max_bytes: int = Field(67_108_864, ge=1024)
    generic_max_pages: int = Field(50, ge=1, le=500)
    generic_max_depth: int = Field(2, ge=0, le=5)
    # Pages a sitemap lists as jobs, per crawl. At 500, 90 boards ended at the limit, some with
    # thousands more (Dec 2026). The minutes keep a slow host from holding up the pass.
    generic_max_job_pages: int = Field(2000, ge=0, le=5000)
    generic_max_job_minutes: int = Field(60, ge=1, le=600)
    # At 100, 104 of 224 boards read the same first pages of their sitemap every crawl (Dec 2026).
    successfactors_max_pages: int = Field(500, ge=1, le=500)
    ba_enabled: bool = False
    ba_access_confirmed: bool = False
    ba_page_limit: int = Field(5, ge=1, le=1000)
    # Off: German full-text search only, no model in RAM.
    # On (SEMANTIC_SEARCH=1): the API loads the int8 query model and fuses both rankings.
    semantic_search: bool = False
    # The API's int8 query model (scripts/quantize_query_model.py); /app/query-model in the image.
    query_model_dir: str = "query-model"
    embedding_input: Literal["current", "focused"] = "current"
    embedding_model: str = "intfloat/multilingual-e5-small"
    embedding_revision: str = "97e13e802c05f5dbe5a86832df6d6f68b252e885"
    embedding_dimensions: int = Field(384, ge=1, le=2000)
    embedding_batch_size: int = Field(16, ge=1, le=128)
    embedding_threads: int = Field(2, ge=1, le=16)
    # "mps" (Apple GPU) or "cuda" speed up `jobdata embed` when supported.
    embedding_device: Literal["cpu", "mps", "cuda"] = "cpu"
    embedding_query_prefix: str = "query: "
    embedding_passage_prefix: str = "passage: "
    near_duplicate_similarity: float = Field(0.985, ge=0.9, le=1)
    query_cache_size: int = Field(512, ge=0, le=10000)
    # How often the API checks whether jobs changed and reloads its in-memory search index
    # (jobsearch.index): a stored job is searchable at most this much later, or nine times what
    # a reload takes if that is longer. 0: no index is kept and every search loads its own (tests).
    index_refresh_seconds: int = Field(600, ge=0, le=86400)
    rrf_vector_weight: float = Field(1, ge=0)
    rrf_text_weight: float = Field(1, ge=0)
    similar_skill_weight: float = Field(0.0, ge=0, le=1)
    similar_title_weight: float = Field(0.045, ge=0, le=1)
    similar_offer_weight: float = Field(0.015, ge=0, le=1)
    similar_seniority_weight: float = Field(0.01, ge=0, le=1)
    rrf_k: int = Field(60, ge=1)
    # Relevance order: at most this many jobs per publisher in every 10 ranks; 0 turns it off.
    publisher_cap: int = Field(2, ge=0, le=10)
    api_requests_per_minute: int = Field(30, ge=1)
    web_requests_per_minute: int = Field(20, ge=1)
    rate_limit_secret: str = "replace-before-public-use"
    extraction_enabled: bool = False
    extraction_backend: Literal["chat", "decisions"] = "chat"
    extraction_decision_threshold: float = Field(0.9, ge=0, le=1)
    extraction_base_url: str = ""
    extraction_model: str = ""
    extraction_api_key: SecretStr = SecretStr("")
    extraction_max_jobs: int = Field(10, ge=1, le=1000)
    extraction_timeout_seconds: int = Field(60, ge=1, le=120)
    extraction_budget_usd: Decimal = Field(Decimal("0.25"), ge=0)
    extraction_input_usd_per_million: Decimal = Field(Decimal("0.50"), ge=0)
    extraction_output_usd_per_million: Decimal = Field(Decimal("2.00"), ge=0)
    # On-device model for posting fields during native crawls (jobsearch.local_model):
    # an OpenAI-compatible base URL on this machine, e.g. http://127.0.0.1:8088/v1.
    # Empty = disabled. Separate from extraction_*: no budget ledger, never remote.
    local_model_url: str = ""
    local_model_name: str = ""
    local_model_timeout_seconds: float = Field(20, gt=0, le=120)

    @field_validator("public_base_url")
    @classmethod
    def public_origin(cls, value: str) -> str:
        value = value.rstrip("/")
        parsed = urlsplit(value)
        local = parsed.hostname in {"localhost", "127.0.0.1", "::1"}
        if (
            not parsed.hostname
            or parsed.scheme not in ({"https", "http"} if local else {"https"})
            or parsed.username
            or parsed.password
            or parsed.path
            or parsed.query
            or parsed.fragment
            or any(char in value for char in '<>"\\')
            or any(char.isspace() or ord(char) < 32 for char in value)
        ):
            raise ValueError("PUBLIC_BASE_URL must be an HTTPS origin (HTTP only on localhost)")
        # Force malformed ports to fail configuration, rather than failing discovery later.
        _ = parsed.port
        return value

    @property
    def model_key(self) -> str:
        version = "v1" if self.embedding_input == "current" else "focused-v1"
        preprocessing = hashlib.sha256(
            f"{version}:512:{self.embedding_query_prefix}:{self.embedding_passage_prefix}".encode()
        ).hexdigest()[:12]
        return f"{self.embedding_model}@{self.embedding_revision}:{preprocessing}"


@lru_cache
def settings() -> Settings:
    return Settings()
