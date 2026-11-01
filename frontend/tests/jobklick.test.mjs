import test from "node:test";
import assert from "node:assert/strict";
import { acceptedJobklickOrigin, takeJobklickOrigin } from "../src/lib/jobklick.ts";

test("only exact jobklick.it or local dev origins are accepted", () => {
  for (const ok of [
    "https://jobklick.it",
    "https://app.jobklick.it",
    "http://localhost:5173",
    "http://127.0.0.1:8000",
  ])
    assert.equal(acceptedJobklickOrigin(ok), ok);
  for (const bad of [
    null,
    "",
    "app.jobklick.it",
    "http://app.jobklick.it",
    "https://app.jobklick.it/",
    "https://app.jobklick.it/jobs",
    "https://app.jobklick.it.evil.example",
    "https://evil.example?https://jobklick.it",
    "https://localhost:5173",
    "http://localhost.evil.example",
    "javascript:alert(1)",
  ])
    assert.equal(acceptedJobklickOrigin(bad), null, String(bad));
});

test("the jobklick param is stripped whether accepted or not", () => {
  for (const [value, origin] of [
    ["https://app.jobklick.it", "https://app.jobklick.it"],
    ["https://evil.example", null],
  ]) {
    const url = new URL(
      "https://data.jobklick.it/?q=Python&jobklick=" + encodeURIComponent(value) + "&page=2",
    );
    assert.equal(takeJobklickOrigin(url), origin);
    assert.equal(url.search, "?q=Python&page=2");
  }
});
