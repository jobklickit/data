import type { Votes } from "./preferences.svelte";
import type {
  Config,
  Filters,
  IndexSummary,
  JobDetailView,
  PlacesView,
  SearchView,
  StatsView,
} from "./types.ts";
import { serializeFilters } from "./filters.ts";

export class RequestError extends Error {
  status: number;
  retryAfter: string | null;
  constructor(message: string, status: number, retryAfter: string | null = null) {
    super(message);
    this.status = status;
    this.retryAfter = retryAfter;
  }
}
export async function getJSON<T>(url: string, signal?: AbortSignal, votes?: Votes): Promise<T> {
  let response: Response;
  try {
    response = await fetch(url, {
      signal,
      headers: {
        Accept: "application/json",
        ...(votes ? { "Content-Type": "application/json" } : {}),
      },
      ...(votes ? { method: "POST", body: JSON.stringify(votes) } : {}),
    });
  } catch (error) {
    if (signal?.aborted || (error instanceof DOMException && error.name === "AbortError"))
      throw error;
    throw new RequestError("Die Verbindung ist gerade nicht verfügbar. Bitte erneut versuchen.", 0);
  }
  const data = await response.json().catch(() => null);
  if (!response.ok) {
    const detail = data?.detail;
    const message =
      typeof detail === "string"
        ? detail
        : Array.isArray(detail)
          ? detail
              .map((item: string | { msg?: string; message?: string }) =>
                typeof item === "string"
                  ? item
                  : item.message || item.msg || "Ungültiger Suchfilter",
              )
              .join(" ")
          : response.status === 429
            ? "Zu viele Anfragen. Bitte kurz warten."
            : `Die Anfrage an ${url.split("?")[0]} ist fehlgeschlagen (HTTP ${response.status}).`;
    throw new RequestError(message, response.status, response.headers.get("Retry-After"));
  }
  if (data === null)
    throw new RequestError(
      "Die Antwort konnte nicht gelesen werden. Bitte erneut versuchen.",
      response.status,
    );
  return data as T;
}
export async function getConfig(): Promise<Config> {
  const data =
    typeof document !== "undefined" && document.getElementById("web-config")?.textContent;
  return data ? JSON.parse(data) : getJSON<Config>("/web/config");
}
export function getSearch(
  filters: Filters,
  selected?: string | null,
  signal?: AbortSignal,
  votes?: Votes,
) {
  const params = serializeFilters(filters);
  if (selected) params.set("selected", selected);
  if (votes && Object.keys(votes).length && filters.sort === "relevance")
    return getJSON<SearchView>("/web/personalized?" + params, signal, votes);
  return getJSON<SearchView>("/web/search?" + params, signal);
}
export const getActiveFilters = (filters: Filters, signal?: AbortSignal) =>
  getJSON<SearchView["active_filters"]>("/web/filters?" + serializeFilters(filters), signal);
export function getJob(id: string, filters?: Filters, signal?: AbortSignal) {
  return getJSON<JobDetailView>(
    "/web/jobs/" + encodeURIComponent(id) + (filters ? "?" + serializeFilters(filters) : ""),
    signal,
  );
}
export const getSummary = (signal?: AbortSignal) => getJSON<IndexSummary>("/web/summary", signal);
// Never the bare address: caches may still hold its old answer, the whole list without pages.
export const getStats = (search: string, signal?: AbortSignal) =>
  getJSON<StatsView>("/web/stats" + (search || "?page=1"), signal);
export function getPlaces(names: string[], radius: number, signal?: AbortSignal) {
  const params = new URLSearchParams(names.map((name) => ["place", name]));
  params.set("radius", String(radius));
  return getJSON<PlacesView>("/web/places?" + params, signal);
}
