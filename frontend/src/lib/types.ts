export interface Option {
  value: string;
  label: string;
  disabled?: boolean;
}
export interface Filters {
  similar_to: string | null;
  q: string;
  location: string;
  latitude: number | null;
  longitude: number | null;
  radius_km: number;
  locations: string[];
  location_radii: number[];
  excluded_locations: string[];
  excluded_location_radii: number[];
  regions: string[];
  excluded_regions: string[];
  include_remote_anywhere: boolean;
  exclude_location_mode: "workplace" | "job";
  located_only: boolean;
  required_text: string[];
  excluded_text: string[];
  countries: string[];
  companies: string[];
  excluded_companies: string[];
  text_scope: "both" | "title" | "description";
  min_similarity: number;
  offer_type: string | null;
  offer_types: string[];
  employment_type: string | null;
  employment_types: string[];
  entry_level: boolean;
  remote: string | null;
  remote_modes: string[];
  posted_days: number | null;
  seen_days: number | null;
  salary_known: boolean;
  sort: string;
  exclude_staffing: boolean;
  page: number;
  attributes: string[];
  attributes_absent: string[];
  s: string[]; // saved searches combined in the search bar (@Name), by name
}
export interface AttributeDefinition {
  code: string;
  label: string;
  group: string;
  description?: string;
}
export interface Config {
  defaults: Filters;
  region_labels: Record<string, string>;
  sort_options: Option[];
  offer_types: Option[];
  employment_types: Option[];
  remote_modes: Option[];
  attribute_groups: Record<string, AttributeDefinition[]>;
  attribute_group_labels: Record<string, string>;
  info_pages: Record<string, { title: string; content: string }>;
}
export interface Bookmark {
  id: string;
  title: string;
  company_name: string;
  location_text: string;
  canonical_url: string;
  last_seen_at: string;
}
export interface JobView extends Bookmark {
  alternatives?: JobView[];
  logo?: string | null; // what the posting states as its employer's logo, served by us
  title_variant?: string | null;
  family_title?: string | null;
  distance_km?: number | null;
  apply_url: string | null;
  snippet: string;
  remote_type: string;
  employment_type: string[];
  offer_type: string;
  entry_level: boolean;
  salary_min: string | number | null;
  salary_max: string | number | null;
  salary_currency: string | null;
  salary_period: string | null;
  posted_at: string | null;
  first_seen_at: string;
  is_staffing_agency: boolean | null;
  source: string;
  offer_label: string;
  employment_label: string;
  remote_label: string;
  salary_label: string;
  location_label: string;
  location_names: string[];
  rank_label: string;
  degree_label: string;
  ranking_explanation: string[];
  select_url: string;
  detail_url: string;
  similar_url: string;
  bookmark_data: Bookmark;
  ranking?: {
    score: number;
    vector_rank: number | null;
    text_rank: number | null;
    similarity?: number | null; // semantic search hits only, 0–1
    sources?: number[]; // combined searches: positions in filters.s that found this job
  } | null;
}
export interface MapArea {
  lat: number;
  lon: number;
  radius_km: number;
  label: string;
  excluded: boolean;
}
export interface PlacesView {
  places: { lat: number | null; lon: number | null; error: string | null }[]; // as asked
  towns: { name: string; lat: number; lon: number }[]; // largest first
}
export interface IndexSummary {
  total_jobs: number;
  open_jobs: number;
  closed_jobs: number;
  employer_names: number;
  enabled_boards: number;
  located_jobs: number;
  default_country_jobs: number;
  other_country_jobs: number;
  unknown_country_jobs: number;
  valid_embeddings: number;
  missing_embeddings: number;
  stale_embeddings: number;
  pending_embeddings: number;
  located_percent: number | null;
  embedding_percent: number | null;
  captured_at: string;
  last_crawl_attempt: string | null;
  model_key: string;
}
export interface SortControl {
  url: string;
  label: string;
  aria_sort: "none" | "ascending" | "descending";
  direction: string;
}
export interface SearchView {
  related_titles?: { term: string; jobs: number; employers: number }[];
  related_skills: { term: string; jobs: number; employers: number }[];
  filters: Filters;
  results: JobView[];
  selected_job: JobView | null;
  index_summary: IndexSummary | null;
  active_filters: { label: string; url: string }[];
  table_sort: Record<string, SortControl>;
  result_count: number;
  page: number;
  has_more: boolean;
  candidate_count: number;
  next_url: string;
  previous_url: string;
  reset_url: string;
  map_areas: MapArea[];
  map_origin: { lat: number; lon: number } | null;
  error: string | null;
}
export interface JobDetailView {
  job: JobView;
  back_url: string;
}
export interface BoardStats {
  id: number;
  name: string;
  source: string;
  enabled: boolean;
  status_label: string;
  last_crawl_status: string | null;
  last_crawled_at: string | null;
  error_code: string | null;
  last_run_finished_at: string | null;
  active_source_entries: number;
  open_jobs_from_board: number;
  last_run_seen: number | null;
  last_run_complete: boolean | null;
  last_run_status: string | null;
}
export interface StatsView {
  summary: IndexSummary;
  boards: BoardStats[]; // one page of those that match the filters in the address
  boards_matching: number;
  page: number;
  pages: number;
  sources: string[];
  boards_total: number;
  boards_enabled: number;
  boards_disabled: number;
  boards_unlisted: number;
  board_status_totals: Record<string, number>;
  enabled_board_status_totals: Record<string, number>;
}
