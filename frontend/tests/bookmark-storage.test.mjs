import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { compileModule } from "svelte/compiler";
import ts from "typescript";

// Compile the real runes module for server execution: these tests exercise storage
// behavior without a DOM; component reactivity is checked by the Svelte compiler.
const source = ts.transpileModule(
  readFileSync(new URL("../src/lib/bookmarks.svelte.ts", import.meta.url), "utf8"),
  {
    compilerOptions: { target: ts.ScriptTarget.ESNext, module: ts.ModuleKind.ESNext },
  },
).outputText;
const compiled = compileModule(source, { filename: "bookmarks.svelte.js", generate: "server" })
  .js.code.replace(
    "'svelte/internal/server'",
    JSON.stringify(import.meta.resolve("svelte/internal/server")),
  )
  .replace(
    /["']\.\/bookmarks["']/, // ponytail: any quote style, source is oxfmt-formatted
    JSON.stringify(new URL("../src/lib/bookmarks.ts", import.meta.url).href),
  );
let sequence = 0;
const job = (index) => ({
  id: `00000000-0000-0000-0000-${String(index).padStart(12, "0")}`,
  title: `Stelle ${index}`,
  company_name: "Beispiel",
  location_text: "Berlin",
  canonical_url: `https://jobs.example.org/${index}`,
  last_seen_at: "2026-10-24T08:00:00Z",
});
async function setup(t, items = [], blocked = false) {
  const previous = globalThis.window;
  const listeners = new Set();
  let raw = JSON.stringify(items);
  let writes = 0;
  globalThis.window = {
    localStorage: {
      getItem() {
        if (blocked) throw Error("denied");
        return raw;
      },
      setItem(key, value) {
        if (blocked) throw Error("quota");
        writes++;
        raw = value;
      },
    },
    addEventListener(name, listener) {
      assert.equal(name, "storage");
      listeners.add(listener);
    },
    removeEventListener(name, listener) {
      assert.equal(name, "storage");
      listeners.delete(listener);
    },
  };
  t.after(() => {
    globalThis.window = previous;
  });
  const module = await import(
    `data:text/javascript,${encodeURIComponent(`${compiled}\n// test ${++sequence}`)}`
  );
  return {
    module,
    listeners,
    get writes() {
      return writes;
    },
    get raw() {
      return raw;
    },
    change(value, key = "jobsearch.bookmarks.v1") {
      raw = value;
      for (const listener of listeners) listener({ key });
    },
    external(value) {
      raw = value;
    },
  };
}

test("loading legacy storage is read-only and a user action retains another tab’s additions", async (t) => {
  const env = await setup(t, [job(1)]);
  const cleanup = env.module.initializeBookmarks();
  assert.equal(env.writes, 0);
  assert.equal(env.module.bookmarks.items.length, 1);
  env.external(JSON.stringify([job(2), job(1)]));
  env.module.toggleBookmark(job(3));
  assert.deepEqual(
    env.module.bookmarks.items.map((item) => item.id),
    [job(3).id, job(2).id, job(1).id],
  );
  assert.equal(env.writes, 1);
  assert.equal(Object.keys(JSON.parse(env.raw)[0]).length, 6);
  cleanup();
  assert.equal(env.listeners.size, 0);
});

test("the 200-item limit requires removal before another entry is persisted", async (t) => {
  const env = await setup(
    t,
    Array.from({ length: 200 }, (_, index) => job(index)),
  );
  const cleanup = env.module.initializeBookmarks();
  env.module.toggleBookmark(job(201));
  assert.equal(env.module.bookmarks.items.length, 200);
  assert.match(env.module.bookmarks.warning, /bereits 200/);
  assert.equal(env.writes, 0);
  env.module.removeBookmark(job(0).id);
  env.module.toggleBookmark(job(201));
  assert.equal(env.module.bookmarks.items.length, 200);
  assert.equal(env.module.isBookmarked(job(201).id), true);
  assert.equal(env.writes, 2);
  cleanup();
});

test("denied storage preserves temporary changes and announces their limits", async (t) => {
  const env = await setup(t, [], true);
  const cleanup = env.module.initializeBookmarks();
  assert.match(env.module.bookmarks.warning, /nicht gelesen/);
  env.module.toggleBookmark(job(1));
  assert.equal(env.module.isBookmarked(job(1).id), true);
  assert.match(env.module.bookmarks.warning, /Nicht dauerhaft gespeichert/);
  env.change(JSON.stringify([job(2)]));
  assert.equal(env.module.isBookmarked(job(1).id), true);
  assert.equal(env.module.isBookmarked(job(2).id), false);
  env.module.removeBookmark(job(1).id);
  assert.equal(env.module.bookmarks.items.length, 0);
  assert.equal(env.writes, 0);
  cleanup();
});

test("storage events update readable bookmarks without writing back", async (t) => {
  const env = await setup(t, [job(1)]);
  const cleanup = env.module.initializeBookmarks();
  env.change(JSON.stringify([job(2)]), "another-app");
  assert.equal(env.module.isBookmarked(job(1).id), true);
  env.change(JSON.stringify([job(2)]));
  assert.equal(env.module.isBookmarked(job(2).id), true);
  env.change(null, null);
  assert.deepEqual(env.module.bookmarks.items, []);
  assert.equal(env.writes, 0);
  cleanup();
});
