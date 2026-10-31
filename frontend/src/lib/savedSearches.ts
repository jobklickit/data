// Named search filters, kept like the Merkliste: only in this browser's localStorage.
export interface SavedSearch {
  name: string;
  query: string;
}
export const STORAGE_KEY = "jobsearch.searches.v1";
export const MAX_SAVED = 50;

export function parseSaved(raw: string | null): SavedSearch[] {
  let value: unknown;
  try {
    value = JSON.parse(raw ?? "[]");
  } catch {
    return [];
  }
  if (!Array.isArray(value)) return [];
  return value
    .filter(
      (item): item is SavedSearch =>
        typeof item?.name === "string" &&
        item.name.trim().length > 0 &&
        item.name.length <= 80 &&
        typeof item?.query === "string" &&
        item.query.length <= 4000 &&
        !item.query.startsWith("?"),
    )
    .slice(0, MAX_SAVED);
}
