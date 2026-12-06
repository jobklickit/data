// jobklick.it links here with ?jobklick=<origin>; links back go only to these origins.
export function acceptedJobklickOrigin(value: string | null): string | null {
  try {
    const url = new URL(value ?? "");
    const local = url.protocol === "http:" && ["localhost", "127.0.0.1"].includes(url.hostname);
    const known = ["https://jobklick.it", "https://app.jobklick.it"].includes(url.origin);
    return url.origin === value && (local || known) ? url.origin : null;
  } catch {
    return null;
  }
}

/** Removes the jobklick param from `url` and returns its origin if allowed. */
export function takeJobklickOrigin(url: URL): string | null {
  const origin = acceptedJobklickOrigin(url.searchParams.get("jobklick"));
  url.searchParams.delete("jobklick");
  return origin;
}

function startup(): string | null {
  if (typeof window === "undefined") return null;
  const url = new URL(window.location.href);
  if (!url.searchParams.has("jobklick")) {
    try {
      return acceptedJobklickOrigin(sessionStorage.getItem("jobsearch.jobklick"));
    } catch {
      return null;
    }
  }
  const origin = takeJobklickOrigin(url);
  window.history.replaceState(window.history.state, "", url.pathname + url.search + url.hash);
  try {
    if (origin) sessionStorage.setItem("jobsearch.jobklick", origin);
  } catch {
    /* link back lasts for this page only */
  }
  return origin;
}

// Runs on import, before App reads window.location.
export const jobklickOrigin = startup();

// Where "Bewerbungen verwalten" and "Übernehmen" lead: the jobklick.it that sent us, else the app.
export const jobklickApp = jobklickOrigin ?? "https://app.jobklick.it";
