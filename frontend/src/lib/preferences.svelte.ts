import { bookmarks } from "./bookmarks.svelte";

const storageKey = "jobsearch.preferences.v1";
export type Votes = Record<string, 1>;
// Saved jobs move similar ones up in the ranking, unless switched off on the Merkliste.
export const preferences = $state({
  enabled: true,
  warning: "",
  notice: null as { text: string; undo?: () => void } | null,
});

export function readPreferences() {
  preferences.enabled = true;
  preferences.warning = "";
  try {
    const data = JSON.parse(localStorage.getItem(storageKey) || "null");
    preferences.enabled = data?.enabled !== false;
    if (data?.ratings) save(); // drops "Passt nicht" ratings, a feature removed in December 2026
  } catch {
    preferences.warning = "Einstellung konnte nicht geladen werden.";
  }
}

function save() {
  try {
    if (preferences.enabled) localStorage.removeItem(storageKey);
    else localStorage.setItem(storageKey, JSON.stringify({ enabled: false }));
    preferences.warning = "";
  } catch {
    preferences.warning = "Änderungen gelten nur in diesem Tab.";
  }
}

export function bookmarked(undo: () => void) {
  preferences.notice = {
    text: preferences.enabled
      ? "Gemerkt. Ähnliche Stellen rücken bei der nächsten Suche nach oben."
      : "Gemerkt.",
    undo,
  };
}

export function setPersonalization(enabled: boolean) {
  preferences.enabled = enabled;
  save();
}

// The API takes 30.
export function votes(): Votes {
  if (!preferences.enabled) return {};
  return Object.fromEntries(bookmarks.items.slice(0, 30).map((item) => [item.id, 1] as const));
}
