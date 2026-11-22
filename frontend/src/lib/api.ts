import type { Config, Filters, JobDetailView, SearchView, StatsView } from "./types.ts";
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
export async function getJSON<T>(url: string, signal?: AbortSignal): Promise<T> {
  let response: Response;
  try {
    response = await fetch(url, { signal, headers: { Accept: "application/json" } });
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
            : "Die Anfrage konnte nicht verarbeitet werden.";
    throw new RequestError(message, response.status, response.headers.get("Retry-After"));
  }
  if (data === null)
    throw new RequestError(
      "Die Antwort konnte nicht gelesen werden. Bitte erneut versuchen.",
      response.status,
    );
  return data as T;
}
export const getConfig = () => getJSON<Config>("/web/config");
export function getSearch(
  filters: Filters,
  selected?: string | null,
  signal?: AbortSignal,
  combine: string[] = [], // the saved queries behind filters.s, in the same order
) {
  const params = serializeFilters(filters);
  if (selected) params.set("selected", selected);
  for (const query of combine) params.append("combine", query);
  return getJSON<SearchView>("/web/search?" + params, signal);
}
// The query of /web/map for a search: every page of it has the same map points.
export function mapQuery(filters: Filters, combine: string[] = []) {
  const params = serializeFilters(filters);
  params.delete("page");
  for (const query of combine) params.append("combine", query);
  return params.toString();
}
export function getJob(id: string, filters?: Filters, signal?: AbortSignal) {
  return getJSON<JobDetailView>(
    "/web/jobs/" + encodeURIComponent(id) + (filters ? "?" + serializeFilters(filters) : ""),
    signal,
  );
}
export const getStats = (signal?: AbortSignal) => getJSON<StatsView>("/web/stats", signal);
