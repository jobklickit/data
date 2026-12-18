import { bookmarks } from "./bookmarks.svelte";

const storageKey = "jobsearch.preferences.v1";
// Only "role" (the tasks) moves similar jobs in the ranking; the others hide the job here.
export const reasons = {
  role: "Aufgaben",
  distance: "Entfernung",
  experience: "Erfahrung",
  employer: "Firma",
  contract: "Vertrag",
};
export type Reason = keyof typeof reasons;
type Rejection = { reason: Reason; title: string };
// Earlier versions stored "like", "dislike", "junior" and "senior".
const legacy: Record<string, Reason> = { dislike: "role", junior: "experience", senior: "experience" };
export type Votes = Record<string, 1 | -1>;
export const preferences = $state({
  enabled: true,
  ratings: {} as Record<string, Rejection>,
  warning: "",
  notice: null as { text: string; undo?: () => void } | null,
});
const UUID = /^[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i;

export function readPreferences() {
  preferences.enabled = true;
  preferences.ratings = {};
  preferences.warning = "";
  try {
    const data = JSON.parse(localStorage.getItem(storageKey) || "null");
    if (!data) return;
    for (const [id, value] of Object.entries(data.ratings ?? {}).slice(-30)) {
      const stored = typeof value === "string" ? { reason: value, title: "" } : (value as Rejection);
      const reason = legacy[stored?.reason] ?? stored?.reason;
      if (UUID.test(id) && Object.hasOwn(reasons, reason))
        preferences.ratings[id] = { reason, title: String(stored.title || "") };
    }
    preferences.enabled = data.enabled !== false;
  } catch {
    preferences.warning = "Bewertungen konnten nicht geladen werden.";
  }
}

function save() {
  try {
    if (preferences.enabled && !Object.keys(preferences.ratings).length)
      localStorage.removeItem(storageKey);
    else
      localStorage.setItem(
        storageKey,
        JSON.stringify({ enabled: preferences.enabled, ratings: preferences.ratings }),
      );
    preferences.warning = "";
  } catch {
    preferences.warning = "Änderungen gelten nur in diesem Tab.";
  }
}

function notify(text: string, undo?: () => void) {
  preferences.notice = { text, undo };
}

export function reject(id: string, title: string, reason?: Reason) {
  const previous = preferences.ratings;
  const ratings = { ...previous };
  delete ratings[id];
  if (reason) ratings[id] = { reason, title };
  preferences.ratings = Object.fromEntries(Object.entries(ratings).slice(-30));
  save();
  if (!reason) return;
  notify(
    reason !== "role"
      ? `Ausgeblendet wegen ${reasons[reason]}. Nur in diesem Browser.`
      : preferences.enabled
        ? "Ähnliche Stellen rücken bei der nächsten Suche nach unten."
        : "Als unpassend markiert.",
    () => {
      preferences.ratings = previous;
      save();
    },
  );
}

export function bookmarked(undo: () => void) {
  notify(
    preferences.enabled ? "Gemerkt. Ähnliche Stellen rücken bei der nächsten Suche nach oben." : "Gemerkt.",
    undo,
  );
}

export function setPersonalization(enabled: boolean, clear = false) {
  preferences.enabled = enabled;
  if (clear) preferences.ratings = {};
  save();
}

// A job hidden in this browser for a reason other than its tasks.
export function hidden(id: string) {
  const rating = preferences.ratings[id];
  return Boolean(rating && rating.reason !== "role");
}

// Saved jobs count as positive, rejections for their tasks as negative; the API takes 30.
export function votes(): Votes {
  if (!preferences.enabled) return {};
  const negative = Object.entries(preferences.ratings)
    .filter(([, rating]) => rating.reason === "role")
    .map(([id]) => [id, -1] as const);
  // A saved job marked "Passt nicht" counts as the rejection.
  const positive = bookmarks.items
    .filter((item) => !preferences.ratings[item.id])
    .map((item) => [item.id, 1] as const);
  return Object.fromEntries([...negative.slice(-10), ...positive].slice(0, 30));
}
