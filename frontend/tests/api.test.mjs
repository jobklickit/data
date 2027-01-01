import test from "node:test";
import assert from "node:assert/strict";
import { getConfig, getJSON, getSearch, RequestError } from "../src/lib/api.ts";
import { cloneFilters, defaultFilters } from "../src/lib/filters.ts";

test("browser requests use same-origin public endpoints without an API key", async () => {
  const original = globalThis.fetch;
  let request;
  globalThis.fetch = async (url, options) => {
    request = { url, options };
    return new Response("{}", { headers: { "Content-Type": "application/json" } });
  };
  try {
    const filters = cloneFilters(defaultFilters);
    filters.regions = ["DE-BW"];
    filters.include_remote_anywhere = true;
    await getSearch(filters, "selected-id");
    assert.ok(request.url.startsWith("/web/search?"));
    assert.equal(new URL(request.url, "https://example.org").searchParams.get("regions"), "DE-BW");
    assert.equal(request.options.headers["X-API-Key"], undefined);
    assert.equal(request.options.headers.Accept, "application/json");
  } finally {
    globalThis.fetch = original;
  }
});

test("German validation messages and source cooldown are retained", async () => {
  const original = globalThis.fetch;
  globalThis.fetch = async () =>
    new Response(JSON.stringify({ detail: ["Umkreis: Bitte einen Wert ab 1 eingeben."] }), {
      status: 422,
    });
  try {
    await assert.rejects(
      getJSON("/web/search"),
      (error) =>
        error instanceof RequestError && error.status === 422 && error.message.includes("Umkreis"),
    );
    globalThis.fetch = async () =>
      new Response("{}", { status: 429, headers: { "Retry-After": "12" } });
    await assert.rejects(
      getJSON("/web/search"),
      (error) => error instanceof RequestError && error.retryAfter === "12",
    );
  } finally {
    globalThis.fetch = original;
  }
});

test("non-JSON errors identify the endpoint and status without disclosing query terms", async () => {
  const original = globalThis.fetch;
  globalThis.fetch = async () => new Response("Internal Server Error", { status: 500 });
  try {
    await assert.rejects(
      getJSON("/web/search?q=private"),
      (error) =>
        error.message.includes("/web/search") &&
        error.message.includes("500") &&
        !error.message.includes("private"),
    );
  } finally {
    globalThis.fetch = original;
  }
});

test("uses embedded configuration and falls back to the endpoint for a development page", async () => {
  const original = globalThis.fetch;
  let calls = 0;
  globalThis.fetch = async (url) => {
    calls++;
    assert.equal(url, "/web/config");
    return Response.json({ source: "endpoint" });
  };
  try {
    globalThis.document = {
      getElementById: (id) => (id === "web-config" ? { textContent: '{"source":"page"}' } : null),
    };
    assert.deepEqual(await getConfig(), { source: "page" });
    assert.equal(calls, 0);
    globalThis.document.getElementById = () => null;
    assert.deepEqual(await getConfig(), { source: "endpoint" });
    assert.equal(calls, 1);
  } finally {
    delete globalThis.document;
    globalThis.fetch = original;
  }
});
