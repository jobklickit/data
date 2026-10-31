import assert from "node:assert/strict";
import test from "node:test";
import { MAX_SAVED, parseSaved } from "../src/lib/savedSearches.ts";

test("saved searches keep valid named queries and drop tampered storage", () => {
  assert.deepEqual(parseSaved(null), []);
  assert.deepEqual(parseSaved("not json"), []);
  assert.deepEqual(parseSaved('{"name":"x"}'), []);
  const good = { name: "Werkstudent Stuttgart", query: "q=python&location=Stuttgart" };
  assert.deepEqual(
    parseSaved(
      JSON.stringify([
        good,
        { name: " ", query: "q=a" },
        { name: "x", query: 5 },
        { name: "y", query: "?q=a" },
        { name: "z".repeat(81), query: "" },
      ]),
    ),
    [good],
  );
  assert.equal(
    parseSaved(JSON.stringify(Array.from({ length: 60 }, (_, i) => ({ name: `s${i}`, query: "" }))))
      .length,
    MAX_SAVED,
  );
});
