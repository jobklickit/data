"""Explicit public browser payloads. Unknown nested fields are deliberately discarded."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field

from jobsearch.api.schemas import JobPublic, Ranking, SearchHit
from jobsearch.search import SearchFilters


class BookmarkPublic(BaseModel):
    id: UUID
    title: str
    company_name: str
    location_text: str
    canonical_url: str
    last_seen_at: datetime


class GroupMember(SearchHit):
    language: str | None = None  # names the rows of an ad published in two languages


class GroupedHit(GroupMember):
    alternatives: list[GroupMember] = Field(default_factory=list)


class GroupedResponse(BaseModel):
    results: list[GroupedHit]
    candidate_count: int
    has_more: bool


class VacancyView(JobPublic):
    title_variant: str | None = None
    family_title: str | None = None
    distance_km: int | None = None
    ranking: Ranking | None = None
    offer_label: str
    employment_label: str
    remote_label: str
    salary_label: str
    location_label: str
    location_names: list[str]
    rank_label: str
    ranking_explanation: list[str]
    degree_label: str
    detail_url: str
    select_url: str
    similar_url: str
    bookmark_data: BookmarkPublic
    logo: str | None = None


class JobView(VacancyView):
    alternatives: list[VacancyView] = Field(default_factory=list)


class IndexSummary(BaseModel):
    total_jobs: int
    open_jobs: int
    closed_jobs: int
    employer_names: int
    located_jobs: int
    # Open jobs the default (DACH) search covers, those only abroad, and those whose
    # workplace country is unknown; the three add up to open_jobs.
    default_country_jobs: int = 0
    other_country_jobs: int = 0
    unknown_country_jobs: int = 0
    valid_embeddings: int
    missing_embeddings: int
    stale_embeddings: int
    pending_embeddings: int
    enabled_boards: int
    located_percent: float | None
    embedding_percent: float | None
    last_crawl_attempt: datetime | None
    model_key: str
    captured_at: datetime


class FilterChip(BaseModel):
    label: str
    url: str


class SortControl(BaseModel):
    url: str
    label: str
    aria_sort: str
    direction: str


class MapOrigin(BaseModel):
    lat: float
    lon: float


class MapArea(MapOrigin):
    radius_km: int
    label: str
    excluded: bool


class RelatedSkill(BaseModel):
    term: str
    jobs: int
    employers: int


class SearchView(BaseModel):
    related_titles: list[RelatedSkill] = Field(default_factory=list)
    related_skills: list[RelatedSkill] = Field(default_factory=list)
    filters: SearchFilters
    results: list[JobView]
    selected_job: VacancyView | None
    index_summary: IndexSummary | None
    active_filters: list[FilterChip]
    table_sort: dict[str, SortControl]
    next_url: str
    previous_url: str
    reset_url: str
    page: int
    has_more: bool
    candidate_count: int
    result_count: int
    map_areas: list[MapArea]
    map_origin: MapOrigin | None
    error: str | None


class FoundPlace(BaseModel):
    lat: float | None = None
    lon: float | None = None
    error: str | None = None


class Town(MapOrigin):
    name: str


class PlacesView(BaseModel):
    places: list[FoundPlace]  # in the order asked
    towns: list[Town]  # largest first


class JobDetailView(BaseModel):
    job: JobView
    back_url: str


class BoardStats(BaseModel):
    id: int
    name: str
    source: str
    enabled: bool
    last_crawl_status: str | None
    status_label: str
    last_crawled_at: datetime | None
    active_source_entries: int
    open_jobs_from_board: int
    last_run_seen: int | None
    last_run_complete: bool | None
    last_run_status: str | None
    last_run_started_at: datetime | None = None
    last_run_finished_at: datetime | None
    error_code: str | None


class StatsView(BaseModel):
    summary: IndexSummary
    boards_total: int
    boards_enabled: int
    boards_disabled: int
    boards_unlisted: int = 0
    board_status_totals: dict[str, int]
    enabled_board_status_totals: dict[str, int]
    # One page of the boards that match the filters, see stats.BoardFilters.
    boards: list[BoardStats]
    boards_matching: int
    page: int
    pages: int
    sources: list[str]
    counting_note: str = ""


class AttributeDefinition(BaseModel):
    code: str
    group: str
    label: str


class InfoPage(BaseModel):
    title: str
    content: str


class Option(BaseModel):
    value: str
    label: str


class WebConfig(BaseModel):
    defaults: SearchFilters
    region_labels: dict[str, str]
    sort_options: list[Option]
    attribute_groups: dict[str, list[AttributeDefinition]]
    attribute_group_labels: dict[str, str]
    info_pages: dict[str, InfoPage]
    offer_types: list[Option] = Field(default_factory=list)
    employment_types: list[Option] = Field(default_factory=list)
    remote_modes: list[Option] = Field(default_factory=list)
