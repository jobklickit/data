import type { Filters } from "./types.ts";

export const defaultFilters: Filters = {
  similar_to: null,
  q: "",
  location: "",
  latitude: null,
  longitude: null,
  radius_km: 25,
  locations: [],
  location_radii: [],
  excluded_locations: [],
  excluded_location_radii: [],
  regions: [],
  excluded_regions: [],
  include_remote_anywhere: false,
  exclude_location_mode: "workplace",
  located_only: false,
  required_text: [],
  excluded_text: [],
  countries: ["DE", "AT", "CH"],
  companies: [],
  excluded_companies: [],
  text_scope: "both",
  min_similarity: 0.82,
  offer_type: null,
  offer_types: [],
  employment_type: null,
  employment_types: [],
  entry_level: false,
  remote: null,
  remote_modes: [],
  posted_days: null,
  seen_days: null,
  salary_known: false,
  sort: "relevance",
  exclude_staffing: false,
  page: 1,
  attributes: [],
  attributes_absent: [],
  s: [],
};

export function cloneFilters(filters: Filters): Filters {
  return Object.fromEntries(
    Object.entries(filters).map(([key, value]) => [key, Array.isArray(value) ? [...value] : value]),
  ) as unknown as Filters;
}

export function parseFilters(search: string, defaults: Filters = defaultFilters): Filters {
  const params = new URLSearchParams(search);
  const result = cloneFilters(defaults);
  for (const key of Object.keys(defaults) as (keyof Filters)[]) {
    if (!params.has(key)) continue;
    const value = params.get(key) ?? "";
    const baseline = defaults[key];
    let parsed: unknown;
    if (Array.isArray(baseline)) {
      parsed = params.getAll(key);
      if (key === "location_radii" || key === "excluded_location_radii") {
        parsed = params
          .getAll(key)
          .map((item) =>
            item.trim() !== "" && Number.isFinite(Number(item)) ? Number(item) : item,
          );
      }
    } else if (typeof baseline === "boolean") {
      parsed = ["true", "1", "on", "yes"].includes(value.toLowerCase())
        ? true
        : ["false", "0", "off", "no"].includes(value.toLowerCase())
          ? false
          : value;
    } else if (
      typeof baseline === "number" ||
      ["latitude", "longitude", "posted_days", "seen_days"].includes(key)
    ) {
      parsed =
        value === "" && baseline === null
          ? null
          : value.trim() !== "" && Number.isFinite(Number(value))
            ? Number(value)
            : value;
    } else parsed = value === "" && baseline === null ? null : value;
    (result as unknown as Record<string, unknown>)[key] = parsed;
  }
  return result;
}

export function serializeFilters(filters: Filters): URLSearchParams {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(filters)) {
    if (value === null || value === undefined) continue;
    if (Array.isArray(value)) for (const item of value) params.append(key, String(item));
    else params.set(key, String(value));
  }
  return params;
}

// Keep API requests explicit. Browser links only need deviations from the defaults.
export function compactParams(params: URLSearchParams, defaults: Filters = defaultFilters) {
  const result = new URLSearchParams(params);
  for (const [key, baseline] of Object.entries(defaults)) {
    if (!result.has(key)) continue;
    const values = result.getAll(key);
    if (Array.isArray(baseline)) {
      if (values.length === baseline.length && values.every((v, i) => v === String(baseline[i])))
        result.delete(key);
    } else if (values.length === 1 && baseline !== null) {
      const value = typeof baseline === "boolean" ? values[0].toLowerCase() : values[0];
      if (value === String(baseline)) result.delete(key);
    }
  }
  return result;
}

export function searchURL(
  filters: Filters,
  changes: Partial<Filters> & { selected?: string | null } = {},
): string {
  const { selected, ...rest } = changes;
  const params = serializeFilters({ ...filters, ...rest });
  if (selected) params.set("selected", selected);
  return "/?" + (compactParams(params).toString() || ALL_JOBS);
}

// "/" alone is the start page; a search without text or filters keeps an empty q.
export const ALL_JOBS = "q=";
export const isStart = (params: URLSearchParams) =>
  ![...Object.keys(defaultFilters), "selected"].some((key) => params.has(key));
