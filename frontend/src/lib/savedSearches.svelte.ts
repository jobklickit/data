import { MAX_SAVED, STORAGE_KEY, parseSaved, type SavedSearch } from "./savedSearches";

export const saved = $state<{ items: SavedSearch[]; warning: string }>({ items: [], warning: "" });

// ponytail: read once per page load; no cross-tab sync until someone keeps two tabs open.
export function loadSaved(): void {
  try {
    saved.items = parseSaved(window.localStorage.getItem(STORAGE_KEY));
  } catch {
    saved.warning = "Gespeicherte Suchen können in diesem Browser nicht gelesen werden.";
  }
}

function commit(items: SavedSearch[]): void {
  saved.items = items;
  try {
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify(items));
    saved.warning = "";
  } catch {
    saved.warning = "Nicht dauerhaft gespeichert: gilt nur bis zum Neuladen der Seite.";
  }
}

/** Saves under a name; the same name replaces the older entry. */
export function saveSearch(name: string, query: string): void {
  const label = name.trim().slice(0, 80);
  if (!label) return;
  const rest = saved.items.filter((item) => item.name !== label);
  if (rest.length >= MAX_SAVED) {
    saved.warning = `Höchstens ${MAX_SAVED} gespeicherte Suchen. Lösche zuerst eine.`;
    return;
  }
  commit([{ name: label, query }, ...rest]);
}

export function removeSearch(name: string): void {
  commit(saved.items.filter((item) => item.name !== name));
}
