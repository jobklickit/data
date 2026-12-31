from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from typing import Protocol


class FeedError(ValueError):
    """A source we cannot use. Its message is ours (no response content), so safe to log."""


@dataclass
class Location:
    city: str
    postal_code: str | None = None
    country: str = ""
    region: str | None = None
    lat: float | None = None
    lon: float | None = None
    precision: str = "unknown"
    street_address: str | None = None


@dataclass
class SourceJob:
    source_job_id: str
    title: str
    company_name: str
    description: str
    canonical_url: str
    locations: list[Location] = field(default_factory=list)
    apply_url: str | None = None
    employment_hint: str = ""
    offer_hint: str = ""
    remote_hint: str = ""
    posted_at: datetime | None = None
    is_staffing_agency: bool | None = None
    salary_min: Decimal | None = None
    salary_max: Decimal | None = None
    salary_currency: str | None = None
    salary_period: str | None = None
    valid_through: datetime | None = None
    # Stated beside the employer's name. Not part of the job: normalize() ignores it, and two
    # copies of a posting that differ only here are the same posting.
    logo_url: str | None = field(default=None, compare=False)


@dataclass
class CrawlResult:
    jobs: list[SourceJob]
    complete: bool
    unchanged: bool = False
    closed_source_ids: list[str] = field(default_factory=list)
    closed_urls: list[str] = field(default_factory=list)
    # Known postings no career page links to any more; closed when it happens twice in a row.
    unlinked_source_ids: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    listing_hashes: dict[str, str] = field(default_factory=dict)
    reused_source_ids: set[str] = field(default_factory=set)
    # Employer -> logo, stated together by the board itself: reused postings are not read again.
    logos: dict[str, str] = field(default_factory=dict)


class Fetcher(Protocol):
    async def get(self, url: str, headers: dict[str, str] | None = None): ...
