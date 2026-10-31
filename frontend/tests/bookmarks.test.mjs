import assert from "node:assert/strict";
import test from "node:test";
import {
  MAX_BOOKMARKS,
  STORAGE_KEY,
  parseBookmarks,
  safeOriginalUrl,
  validateBookmark,
} from "../src/lib/bookmarks.ts";

const job = (overrides = {}) => ({
  id: "ABCDEF00-0000-0000-0000-000000000001",
  title: " Ausbildung IT ",
  company_name: "Beispiel",
  location_text: "",
  canonical_url: "https://jobs.example.org/1",
  last_seen_at: "2026-10-24T08:00:00Z",
  ...overrides,
});

test("legacy bookmark key and six-field public allowlist stay compatible", () => {
  assert.equal(STORAGE_KEY, "jobsearch.bookmarks.v1");
  const value = validateBookmark(
    job({ description_text: "INTERNAL", embedding: [1], unknown: "discard" }),
  );
  assert.deepEqual(value, {
    id: "abcdef00-0000-0000-0000-000000000001",
    title: "Ausbildung IT",
    company_name: "Beispiel",
    location_text: "",
    canonical_url: "https://jobs.example.org/1",
    last_seen_at: "2026-10-24T08:00:00.000Z",
  });
});

test("malformed metadata, timestamps and unsafe URLs never become stored links", () => {
  for (const override of [
    { id: "not-a-uuid" },
    { title: "" },
    { company_name: " " },
    { title: "a".repeat(501) },
    { location_text: null },
    { last_seen_at: "yesterday" },
    { last_seen_at: "2026-99-99T00:00:00Z" },
    { canonical_url: "javascript:alert(1)" },
    { canonical_url: "https://user:secret@example.org/job" },
  ])
    assert.equal(validateBookmark(job(override)), null);
  for (const value of [
    "http://jobs.example.org",
    "https://127.0.0.1",
    "https://[::1]",
    "https://company.local",
    "https://company.localhost",
    "/job",
  ]) {
    assert.equal(safeOriginalUrl(value), null, value);
  }
  assert.equal(
    safeOriginalUrl("https://jobs.example.org/path?a=1"),
    "https://jobs.example.org/path?a=1",
  );
});

test("legacy arrays preserve order, discard duplicates and report invalid entries", () => {
  const second = job({ id: "00000000-0000-0000-0000-000000000002", title: "Zweite Stelle" });
  const result = parseBookmarks(JSON.stringify([job(), job(), { private: true }, second]));
  assert.equal(result.discarded, true);
  assert.deepEqual(
    result.items.map((item) => item.title),
    ["Ausbildung IT", "Zweite Stelle"],
  );
  assert.deepEqual(parseBookmarks(null), { items: [], discarded: false });
});

test("storage parsing is bounded and never silently accepts another schema", () => {
  const values = Array.from({ length: MAX_BOOKMARKS + 1 }, (_, index) =>
    job({
      id: `00000000-0000-0000-0000-${String(index).padStart(12, "0")}`,
    }),
  );
  const result = parseBookmarks(JSON.stringify(values));
  assert.equal(result.items.length, 200);
  assert.equal(result.discarded, true);
  for (const raw of ["{", "{}", "null", " ".repeat(1_000_001)])
    assert.throws(() => parseBookmarks(raw));
});
