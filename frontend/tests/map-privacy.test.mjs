import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";
import { compile } from "svelte/compiler";
import { render } from "svelte/server";
import ts from "typescript";

const source = readFileSync(new URL("../src/components/MapPanel.svelte", import.meta.url), "utf8");
let sequence = 0;
function moduleURL(code) {
  return `data:text/javascript,${encodeURIComponent(`${code}\n// test ${++sequence}`)}`;
}
async function loader(t) {
  const previous = { document: globalThis.document, window: globalThis.window };
  const assets = [];
  globalThis.window = {};
  globalThis.document = {
    createElement: (tag) => ({
      tag,
      remove() {
        this.removed = true;
      },
    }),
    head: { append: (node) => assets.push(node) },
  };
  t.after(() => {
    globalThis.document = previous.document;
    globalThis.window = previous.window;
  });
  const script = source.match(/<script module lang="ts">([\s\S]*?)<\/script>/)[1];
  const js = ts.transpileModule(script, {
    compilerOptions: { target: ts.ScriptTarget.ESNext, module: ts.ModuleKind.ESNext },
  }).outputText;
  return { module: await import(moduleURL(js)), assets };
}

test("map import and initial render load neither local Leaflet assets nor external tiles", async (t) => {
  const env = await loader(t);
  assert.equal(env.assets.length, 0);
  const compiled = compile(source, { filename: "MapPanel.svelte", generate: "server" })
    .js.code.replace(
      "'svelte/internal/server'",
      JSON.stringify(import.meta.resolve("svelte/internal/server")),
    )
    .replace(/from ["']svelte["']/, `from ${JSON.stringify(import.meta.resolve("svelte"))}`)
    .replace(
      /["']\.\.\/lib\/bookmarks["']/,
      JSON.stringify(new URL("../src/lib/bookmarks.ts", import.meta.url).href),
    )
    .replace(
      /["']\.\/InfoTip\.svelte["']/,
      JSON.stringify(moduleURL("export default function InfoTip() {}")),
    );
  const component = await import(moduleURL(compiled));
  const html = render(component.default, { props: { points: [], areas: [] } }).body;
  assert.match(html, /Karte öffnen/);
  assert.match(html, /OpenStreetMap/);
  assert.ok(!html.includes("tile.openstreetmap.org"));
  assert.ok(!html.includes("vendor/leaflet"));
  assert.equal(env.assets.length, 0);
});

test("explicit map load shares requests and a fast CSS retry reuses pending JavaScript", async (t) => {
  const { module, assets } = await loader(t);
  const first = module.loadLeaflet();
  assert.equal(module.loadLeaflet(), first);
  assert.equal(assets.length, 2);
  assert.equal(assets[0].href, "/static/vendor/leaflet/leaflet.css");
  assert.equal(assets[1].src, "/static/vendor/leaflet/leaflet.js");
  const rejected = assert.rejects(first, /styles unavailable/);
  assets[0].onerror();
  await rejected;
  const retry = module.loadLeaflet();
  assert.equal(assets.length, 3, "the still-pending local script is reused");
  assert.equal(assets[2].tag, "link");
  const leaflet = {};
  globalThis.window.L = leaflet;
  assets[1].onload();
  assets[2].onload();
  assert.equal(await retry, leaflet);
  assert.equal(await module.loadLeaflet(), leaflet);
  assert.equal(assets.length, 3);
});

test("failed JavaScript retries without downloading successful CSS again", async (t) => {
  const { module, assets } = await loader(t);
  const first = module.loadLeaflet();
  assets[0].onload();
  const rejected = assert.rejects(first, /library unavailable/);
  assets[1].onerror();
  await rejected;
  const retry = module.loadLeaflet();
  assert.equal(assets.length, 3);
  assert.equal(assets[2].tag, "script");
  globalThis.window.L = {};
  assets[2].onload();
  await retry;
});
