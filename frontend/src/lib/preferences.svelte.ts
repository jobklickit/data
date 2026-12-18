const storageKey = "jobsearch.preferences.v1";
export const reasons = {
  role: "Falscher Tätigkeitsbereich",
  distance: "Zu weit entfernt",
  junior: "Zu wenig Erfahrung",
  senior: "Zu viel Erfahrung",
  employer: "Uninteressantes Unternehmen",
  contract: "Falsche Vertragsart",
};
type Rating = "like" | "dislike" | keyof typeof reasons;
export type Votes = Record<string, 1 | -1>;
export const preferences = $state({
  enabled: false,
  ratings: {} as Record<string, Rating>,
  warning: "",
});

export function readPreferences() {
  preferences.enabled = false;
  preferences.ratings = {};
  preferences.warning = "";
  try {
    const data = JSON.parse(localStorage.getItem(storageKey) || "null");
    if (!data) return;
    for (const [id, value] of Object.entries(data.ratings).slice(-30)) {
      if (
        /^[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i.test(id) &&
        typeof value === "string" &&
        (value === "like" || value === "dislike" || Object.hasOwn(reasons, value))
      )
        preferences.ratings[id] = value as Rating;
    }
    preferences.enabled = data.enabled === true;
  } catch {
    preferences.warning = "Bewertungen konnten nicht geladen werden.";
  }
}

function save() {
  try {
    if (!preferences.enabled && !Object.keys(preferences.ratings).length)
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

export function rate(id: string, value?: Rating) {
  const ratings = { ...preferences.ratings };
  delete ratings[id];
  if (value) ratings[id] = value;
  preferences.ratings = Object.fromEntries(Object.entries(ratings).slice(-30));
  save();
}

export function setPersonalization(enabled: boolean, clear = false) {
  preferences.enabled = enabled;
  if (clear) preferences.ratings = {};
  save();
}

export function votes(): Votes {
  const result: Votes = {};
  if (preferences.enabled)
    for (const [id, rating] of Object.entries(preferences.ratings)) {
      if (rating === "like") result[id] = 1;
      if (rating === "role" || rating === "dislike") result[id] = -1;
    }
  return result;
}
