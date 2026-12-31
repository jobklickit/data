import type { Bookmark } from "./types";
import { MAX_BOOKMARKS, STORAGE_KEY, parseBookmarks, validateBookmark } from "./bookmarks";

export const bookmarks = $state<{ items: Bookmark[]; warning: string }>({ items: [], warning: "" });
let storageAvailable = true;
let initialized = false;

function readStored(): void {
  try {
    const result = parseBookmarks(window.localStorage.getItem(STORAGE_KEY));
    bookmarks.items = result.items;
    storageAvailable = true;
    bookmarks.warning = result.discarded
      ? "Einige gespeicherte Einträge sind ungültig und werden nicht angezeigt."
      : "";
  } catch {
    storageAvailable = false;
    bookmarks.warning =
      "Die Merkliste kann nicht gelesen werden. Änderungen gelten vorübergehend nur für diesen Seitenaufruf.";
  }
}

export function initializeBookmarks(): () => void {
  if (initialized) return () => {};
  initialized = true;
  readStored();
  const changed = (event: StorageEvent) => {
    if (storageAvailable && (event.key === STORAGE_KEY || event.key === null)) readStored();
  };
  window.addEventListener("storage", changed);
  return () => {
    window.removeEventListener("storage", changed);
    initialized = false;
  };
}

function commit(items: Bookmark[]): void {
  bookmarks.items = items;
  try {
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify(items));
    storageAvailable = true;
    bookmarks.warning = "";
  } catch {
    storageAvailable = false;
    bookmarks.warning =
      "Nicht dauerhaft gespeichert: Diese Änderung gilt nur für diesen Seitenaufruf. Nach erneutem Laden können Einträge fehlen oder wieder erscheinen.";
  }
}

export function isBookmarked(id: string): boolean {
  return bookmarks.items.some((item) => item.id === id.toLowerCase());
}

export function toggleBookmark(value: Bookmark): void {
  const item = validateBookmark(value);
  if (!item) {
    bookmarks.warning = "Diese Stelle kann nicht sicher gemerkt werden.";
    return;
  }
  if (storageAvailable) readStored();
  if (isBookmarked(item.id)) commit(bookmarks.items.filter((existing) => existing.id !== item.id));
  else if (bookmarks.items.length >= MAX_BOOKMARKS)
    bookmarks.warning = `Die Merkliste enthält bereits ${MAX_BOOKMARKS} Stellen. Entferne zuerst einen Eintrag.`;
  else commit([item, ...bookmarks.items]);
}

export function removeBookmark(id: string): void {
  if (storageAvailable) readStored();
  commit(bookmarks.items.filter((item) => item.id !== id.toLowerCase()));
}
