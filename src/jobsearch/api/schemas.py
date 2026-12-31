from datetime import datetime
from decimal import Decimal
from uuid import UUID

from pydantic import BaseModel, Field


class Ranking(BaseModel):
    score: float
    vector_rank: int | None
    text_rank: int | None
    similarity: float | None = None
    # Moved down so one publisher doesn't fill the page (settings.publisher_cap).
    preference_move: int = 0
    moved_for_variety: bool = False
    # Combined saved searches: which of them (by position) found this job.
    sources: list[int] = Field(default_factory=list)


class JobPublic(BaseModel):
    id: UUID
    title: str
    company_name: str
    snippet: str
    canonical_url: str
    apply_url: str | None
    location_text: str
    remote_type: str
    employment_type: list[str]
    offer_type: str
    entry_level: bool
    salary_min: Decimal | None
    salary_max: Decimal | None
    salary_currency: str | None
    salary_period: str | None
    posted_at: datetime | None
    first_seen_at: datetime
    last_seen_at: datetime
    source: str
    is_staffing_agency: bool | None


class SearchHit(JobPublic):
    ranking: Ranking


class SearchResponse(BaseModel):
    results: list[SearchHit]
    page: int
    has_more: bool
    candidate_count: int = Field(description="Total number of matching jobs across all pages")
    hints: list[str] = Field(
        default_factory=list,
        description="Why the search may have found less than expected (German): an employer "
        "name the index does not know, with similar names; text filters that match "
        "whole words only or are filler words; undated jobs that posted_days leaves out. "
        "Empty when there is nothing to say.",
    )


class SourceLink(BaseModel):
    source: str
    url: str
    last_seen_at: datetime
    closed_at: datetime | None


class LocationPublic(BaseModel):
    city: str
    postal_code: str | None
    country: str
    lat: float | None
    lon: float | None
    precision: str


class AttributePublic(BaseModel):
    code: str
    status: str
    method: str
    version: str


class JobDetail(JobPublic):
    sources: list[SourceLink]
    locations: list[LocationPublic]
    attributes: list[AttributePublic]
