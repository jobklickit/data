import type { Bookmark } from "./types";

export const STORAGE_KEY = "jobsearch.bookmarks.v1";
export const MAX_BOOKMARKS = 200;
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

function text(value: unknown, maximum: number, empty = false): string | null {
  if (typeof value !== "string" || value.length > maximum) return null;
  return value.trim() || (empty ? "" : null);
}

export function safeOriginalUrl(value: unknown): string | null {
  if (typeof value !== "string" || value.length > 2048) return null;
  try {
    const url = new URL(value);
    const host = url.hostname.toLowerCase();
    if (
      url.protocol !== "https:" ||
      url.username ||
      url.password ||
      !host.includes(".") ||
      host.endsWith(".localhost") ||
      host.endsWith(".local") ||
      /^[\d.]+$/.test(host) ||
      host.includes(":")
    )
      return null;
    return url.href;
  } catch {
    return null;
  }
}

export function validateBookmark(value: unknown): Bookmark | null {
  if (!value || typeof value !== "object" || Array.isArray(value)) return null;
  const item = value as Record<string, unknown>;
  const id = text(item.id, 36);
  const title = text(item.title, 500);
  const company = text(item.company_name, 300);
  const location = text(item.location_text, 500, true);
  const url = safeOriginalUrl(item.canonical_url);
  const seen = text(item.last_seen_at, 64);
  const date = seen && /^\d{4}-\d{2}-\d{2}T/.test(seen) ? new Date(seen) : null;
  if (
    !id ||
    !UUID.test(id) ||
    !title ||
    !company ||
    location === null ||
    !url ||
    !date ||
    !Number.isFinite(date.getTime())
  )
    return null;
  // Rebuild the allowlist: six public fields only, including for legacy storage.
  return {
    id: id.toLowerCase(),
    title,
    company_name: company,
    location_text: location,
    canonical_url: url,
    last_seen_at: date.toISOString(),
  };
}

export function parseBookmarks(raw: string | null): { items: Bookmark[]; discarded: boolean } {
  if (raw === null) return { items: [], discarded: false };
  if (raw.length > 1_000_000) throw new Error("Invalid bookmark storage");
  const values: unknown = JSON.parse(raw);
  if (!Array.isArray(values)) throw new Error("Invalid bookmark list");
  const items: Bookmark[] = [];
  const ids = new Set<string>();
  let discarded = values.length > MAX_BOOKMARKS;
  for (const value of values.slice(0, MAX_BOOKMARKS)) {
    const item = validateBookmark(value);
    if (!item || ids.has(item.id)) {
      discarded = true;
      continue;
    }
    ids.add(item.id);
    items.push(item);
  }
  return { items, discarded };
}
