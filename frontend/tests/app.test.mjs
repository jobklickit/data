import assert from "node:assert/strict";
import { mkdtemp, rm, writeFile } from "node:fs/promises";
import os from "node:os";
import path from "node:path";
import { pathToFileURL, fileURLToPath } from "node:url";
import test from "node:test";
import { Window } from "happy-dom";
import { build } from "vite";
import { svelte } from "@sveltejs/vite-plugin-svelte";
import { cloneFilters, defaultFilters, parseFilters, searchURL } from "../src/lib/filters.ts";

// Compile and mount the real application. Happy DOM exercises events/state/history,
// not browser layout, native permission dialogs, CSS geometry or accessibility trees.
const root = fileURLToPath(new URL("..", import.meta.url));
const stamp = "2026-10-24T08:00:00Z";
const ids = [1, 2].map((n) => `00000000-0000-0000-0000-${String(n).padStart(12, "0")}`);
const summary = { open_jobs: 2, employer_names: 1, enabled_boards: 1 };
const option = (value, label) => ({ value, label });
const config = {
  defaults: cloneFilters(defaultFilters),
  region_labels: { "DE-BW": "Baden-Württemberg" },
  sort_options: [option("relevance", "Beste Passung")],
  offer_types: [option("ausbildung", "Ausbildung"), option("praktikum", "Praktikum")],
  employment_types: [option("full_time", "Vollzeit"), option("part_time", "Teilzeit")],
  remote_modes: [option("remote", "Remote"), option("hybrid", "Hybrid")],
  attribute_groups: {},
  attribute_group_labels: {},
  info_pages: {},
};
function job(id, filters) {
  const title = id === ids[0] ? "Ausbildung Netzwerke" : "Praktikum Computer";
  const bookmark = {
    id,
    title,
    company_name: "Beispiel GmbH",
    location_text: "Stuttgart",
    canonical_url: `https://jobs.example.org/${id}`,
    last_seen_at: stamp,
  };
  return {
    ...bookmark,
    snippet: "Computer reparieren und Netzwerke betreuen.",
    source: "personio",
    offer_type: "ausbildung",
    offer_label: "Ausbildung",
    employment_label: "Vollzeit",
    remote_label: "Vor Ort",
    salary_label: "k. A.",
    degree_label: "Keine Angabe",
    location_label: "Stuttgart",
    location_names: ["Stuttgart"],
    rank_label: "—",
    ranking_explanation: [],
    detail_url: `/jobs/${id}${searchURL(filters).slice(1)}`,
    select_url: searchURL(filters, { selected: id }),
    similar_url: "",
    bookmark_data: bookmark,
  };
}
function searchView(url) {
  const filters = parseFilters(url.search),
    results = ids.map((id) => job(id, filters));
  return {
    filters,
    results,
    selected_job:
      results.find((item) => item.id === url.searchParams.get("selected")) || results[0],
    index_summary: summary,
    active_filters: [],
    result_count: 2,
    page: filters.page,
    has_more: false,
    candidate_count: 2,
    next_url: searchURL(filters, { page: filters.page + 1 }),
    previous_url: searchURL(filters, { page: Math.max(1, filters.page - 1) }),
    reset_url: "/",
    table_sort: Object.fromEntries(
      ["rank", "title", "company", "location", "remote", "salary"].map((key) => [
        key,
        { url: "/", label: key, aria_sort: "none", direction: "asc" },
      ]),
    ),
    map_points: [],
    map_areas: [],
    map_origin: null,
    error: null,
  };
}
const delay = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

test("mounted Svelte application preserves search, drafts, navigation and bookmarks", async (t) => {
  const temporary = await mkdtemp(path.join(os.tmpdir(), "jobsearch-app-test-"));
  const entry = path.join(temporary, "entry.js");
  await writeFile(
    entry,
    `import App from ${JSON.stringify(path.join(root, "src/App.svelte"))};\nexport { mount, unmount, tick } from ${JSON.stringify(path.join(root, "node_modules/svelte/src/index-client.js"))};\nexport { App };`,
  );
  await build({
    configFile: false,
    root,
    logLevel: "silent",
    plugins: [svelte()],
    resolve: { conditions: ["browser"] },
    build: {
      outDir: path.join(temporary, "bundle"),
      emptyOutDir: true,
      minify: false,
      lib: { entry, formats: ["es"], fileName: () => "app.mjs" },
    },
  });
  const window = new Window({ url: "http://localhost/" });
  const prior = new Map();
  const expose = (key, value) => {
    if (!prior.has(key)) prior.set(key, Object.getOwnPropertyDescriptor(globalThis, key));
    Object.defineProperty(globalThis, key, { value, configurable: true, writable: true });
  };
  for (const key of [
    "window",
    "document",
    "navigator",
    "Element",
    "Node",
    "Text",
    "Comment",
    "Document",
    "DocumentFragment",
    "HTMLElement",
    "HTMLInputElement",
    "HTMLButtonElement",
    "HTMLAnchorElement",
    "Event",
    "CustomEvent", // "suggestpick"; Node's own CustomEvent never reaches happy-dom listeners
    "MouseEvent",
    "KeyboardEvent",
    "MutationObserver",
    "DOMException",
  ])
    expose(key, key === "window" ? window : window[key]);
  for (const key of Object.getOwnPropertyNames(window))
    if (/^(?:HTML|SVG).*Element$/.test(key)) expose(key, window[key]);
  expose("getComputedStyle", window.getComputedStyle.bind(window));
  expose("innerHeight", 900);
  expose("requestAnimationFrame", (callback) => setTimeout(() => callback(performance.now()), 0));
  expose("cancelAnimationFrame", clearTimeout);
  const Observer = class {
    observe() {}
    unobserve() {}
    disconnect() {}
  };
  expose("ResizeObserver", Observer);
  window.ResizeObserver = Observer;
  let smallScreen = false;
  window.matchMedia = (query) => ({
    media: query,
    matches: smallScreen,
    addEventListener() {},
    removeEventListener() {},
  });
  Object.defineProperty(window, "isSecureContext", { value: true, configurable: true });
  window.HTMLElement.prototype.scrollIntoView = () => {};
  const runtime = await import(pathToFileURL(path.join(temporary, "bundle/app.mjs")).href);
  let mounted;
  let requests = [];
  let responder;
  let locationSuccess;
  Object.defineProperty(window.navigator, "geolocation", {
    value: {
      getCurrentPosition(success) {
        locationSuccess = success;
      },
    },
    configurable: true,
  });
  async function waitFor(condition, message) {
    for (let attempt = 0; attempt < 120; attempt++) {
      await runtime.tick();
      if (condition()) return;
      await delay(5);
    }
    assert.fail(message || "Application did not reach the expected state");
  }
  const find = (selector) => {
    const node = window.document.querySelector(selector);
    assert.ok(node, `Missing ${selector}`);
    return node;
  };
  const button = (text) => {
    const node = [...window.document.querySelectorAll("button")].find(
      (node) =>
        // Icon-only buttons are found by their aria-label.
        node.textContent.includes(text) || node.getAttribute("aria-label") === text,
    );
    assert.ok(node, `Missing button ${text}`);
    return node;
  };
  const input = (selector, value) => {
    const node = find(selector);
    node.value = value;
    node.dispatchEvent(new window.Event("input", { bubbles: true }));
  };
  const check = (selector) => {
    const node = find(selector);
    node.checked = true;
    node.dispatchEvent(new window.Event("change", { bubbles: true }));
  };
  async function setup(url = "/", { small = false, searchError = null, savedSearches = [] } = {}) {
    await cleanup();
    smallScreen = small;
    requests = [];
    locationSuccess = undefined;
    window.history.replaceState(null, "", url);
    window.localStorage.clear();
    if (savedSearches.length)
      window.localStorage.setItem("jobsearch.searches.v1", JSON.stringify(savedSearches));
    window.document.body.innerHTML = '<div id="app"></div>';
    responder = (parsed) => {
      if (parsed.pathname === "/web/config") return config;
      if (parsed.pathname === "/web/suggest") return [{ value: "70173", label: "Stuttgart" }];
      if (parsed.pathname === "/web/search") return searchError || searchView(parsed);
      if (parsed.pathname.startsWith("/web/jobs/"))
        return { status: 404, body: { detail: "Stelle nicht gefunden" } };
      throw Error(`Unexpected request ${parsed}`);
    };
    expose("fetch", async (url, init = {}) => {
      const parsed = new URL(url, window.location.href);
      requests.push({ url: parsed, init });
      const value = await responder(parsed, init);
      return new Response(JSON.stringify(value?.status ? value.body : value), {
        status: value?.status || 200,
        headers: { "Content-Type": "application/json" },
      });
    });
    mounted = runtime.mount(runtime.App, { target: find("#app") });
    await waitFor(() =>
      searchError
        ? window.document.querySelector(".route-error")
        : window.document.querySelectorAll(".job-row").length === 2,
    );
  }
  async function cleanup() {
    if (mounted) {
      await runtime.unmount(mounted);
      mounted = undefined;
    }
  }
  t.after(async () => {
    await cleanup();
    await window.happyDOM.close();
    for (const [key, descriptor] of prior) {
      if (descriptor) Object.defineProperty(globalThis, key, descriptor);
      else delete globalThis[key];
    }
    await rm(temporary, { recursive: true, force: true });
  });

  await t.test("loads only public JSON without an API key or tracking requests", async () => {
    await setup();
    assert.deepEqual(
      requests.map((item) => item.url.pathname),
      ["/web/config", "/web/search"],
    );
    for (const request of requests)
      assert.deepEqual(request.init.headers, { Accept: "application/json" });
    assert.equal(find(".preview-heading h3").textContent, "Ausbildung Netzwerke");
    assert.equal(window.document.querySelectorAll('img[src*="tile.openstreetmap.org"]').length, 0);
    await cleanup();
  });

  await t.test(
    "applies multiple offers/hours and BW OR remote with literal text rules",
    async () => {
      await setup();
      for (const value of ["ausbildung", "praktikum"])
        check(`input[name="offer_types"][value="${value}"]`);
      for (const value of ["full_time", "part_time"])
        check(`input[name="employment_types"][value="${value}"]`);
      const region = [...window.document.querySelectorAll(".region-options label")].find((node) =>
        node.textContent.includes("Baden-Württemberg"),
      );
      region.querySelector("input").checked = true;
      region.querySelector("input").dispatchEvent(new window.Event("change", { bubbles: true }));
      const remote = [...window.document.querySelectorAll("label")].find((node) =>
        node.textContent.includes("Auch Remote-Jobs"),
      );
      remote.querySelector("input").checked = true;
      remote.querySelector("input").dispatchEvent(new window.Event("change", { bubbles: true }));
      const groups = window.document.querySelectorAll(".text-rule-group");
      groups[0].querySelector("button.repeat-add").click();
      groups[1].querySelector("button.repeat-add").click();
      await runtime.tick();
      input("#required_text-0", "C++ & Netzwerke");
      input("#excluded_text-0", "keine Rufbereitschaft");
      button("Filter anwenden").click();
      await waitFor(
        () => requests.filter((item) => item.url.pathname === "/web/search").length === 2,
      );
      const params = requests.at(-1).url.searchParams;
      assert.deepEqual(params.getAll("offer_types"), ["ausbildung", "praktikum"]);
      assert.deepEqual(params.getAll("employment_types"), ["full_time", "part_time"]);
      assert.deepEqual(params.getAll("regions"), ["DE-BW"]);
      assert.equal(params.get("include_remote_anywhere"), "true");
      assert.deepEqual(params.getAll("required_text"), ["C++ & Netzwerke"]);
      assert.deepEqual(params.getAll("excluded_text"), ["keine Rufbereitschaft"]);
      assert.equal(window.location.search, "?" + params);
      await cleanup();
    },
  );

  await t.test(
    "filter search hides other options and Leeren appears only for changed filters",
    async () => {
      await setup();
      const reset = () => window.document.querySelector(".filter-reset");
      assert.equal(reset(), null);
      input('input[aria-label="Filter durchsuchen"]', "teilzeit");
      await runtime.tick();
      const label = (text) =>
        [...window.document.querySelectorAll("label.check")].find((node) =>
          node.textContent.includes(text),
        );
      assert.equal(label("Teilzeit").hidden, false);
      assert.equal(label("Praktikum").hidden, true);
      assert.equal(label("Praktikum").closest(".filter-panel").hidden, true);
      input('input[aria-label="Filter durchsuchen"]', "zzz");
      await runtime.tick();
      assert.ok(window.document.querySelector(".filter-search-empty"));
      input('input[aria-label="Filter durchsuchen"]', "");
      await runtime.tick();
      assert.equal(label("Praktikum").hidden, false);
      check('input[name="offer_types"][value="praktikum"]');
      await runtime.tick();
      assert.ok(reset());
      await cleanup();
    },
  );

  await t.test("place fields offer postcode suggestions from the server", async () => {
    await setup();
    input("#location", "701");
    find("#location").focus();
    await waitFor(
      () => window.document.querySelectorAll('.suggest-list [role="option"]').length === 1,
    );
    assert.equal(find('.suggest-list [role="option"]').textContent, "70173Stuttgart");
    assert.ok(
      find('.suggest-list [role="option"] svg path').getAttribute("d").startsWith("M12 21"),
      "pin",
    );
    find("#location").dispatchEvent(
      new window.KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true }),
    );
    find("#location").dispatchEvent(
      new window.KeyboardEvent("keydown", { key: "Enter", bubbles: true }),
    );
    await runtime.tick();
    assert.equal(find("#location").value, "70173");
    assert.equal(find(".suggest-list").hidden, true);
    const request = requests.find((item) => item.url.pathname === "/web/suggest");
    assert.equal(request.url.searchParams.get("kind"), "place");
    assert.equal(request.url.searchParams.get("q"), "701");
    await cleanup();
  });

  await t.test("the search box suggests employers and adds a picked one as a filter", async () => {
    await setup();
    responder = (
      (previous) => (parsed) =>
        parsed.pathname === "/web/suggest"
          ? [{ value: "Robert Bosch GmbH", label: "12 offen" }]
          : previous(parsed)
    )(responder);
    input("#q", "Werkstudent Bos");
    find("#q").focus();
    await waitFor(
      () => window.document.querySelectorAll('.suggest-list [role="option"]').length === 1,
    );
    assert.equal(
      find('.suggest-list [role="option"]').textContent,
      "Robert Bosch GmbHUnternehmen · 12 offen",
    );
    const iconOf = (node) => node.querySelector("svg path").getAttribute("d");
    assert.ok(iconOf(find('.suggest-list [role="option"]')).startsWith("M6 2h12"), "building");
    const suggestion = requests.find((item) => item.url.pathname === "/web/suggest");
    assert.equal(suggestion.url.searchParams.get("kind"), "company");
    assert.equal(suggestion.url.searchParams.get("q"), "Bos", "only the word being typed");
    const searches = requests.filter((item) => item.url.pathname === "/web/search").length;
    find("#q").dispatchEvent(
      new window.KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true }),
    );
    find("#q").dispatchEvent(new window.KeyboardEvent("keydown", { key: "Enter", bubbles: true }));
    await waitFor(
      () => requests.filter((item) => item.url.pathname === "/web/search").length > searches,
    );
    const search = requests.filter((item) => item.url.pathname === "/web/search").at(-1);
    assert.deepEqual(search.url.searchParams.getAll("companies"), ["Robert Bosch GmbH"]);
    assert.equal(search.url.searchParams.get("q"), "Werkstudent");
    await runtime.tick();
    assert.equal(find("#q").value, "Werkstudent", "the half-typed word leaves the text");
    await cleanup();
  });

  await t.test("the search box's x clears the search: results, URL and box", async () => {
    await setup("/?q=Pflege+Praktikum");
    assert.equal(find("#q").value, "Pflege Praktikum");
    const searches = () => requests.filter((item) => item.url.pathname === "/web/search");
    const before = searches().length;
    button("Suche löschen").click();
    await waitFor(() => searches().length > before);
    assert.equal(searches().at(-1).url.searchParams.get("q"), "");
    assert.equal(new URL(window.location.href).searchParams.get("q") ?? "", "");
    assert.equal(find("#q").value, "");
    assert.equal(window.document.activeElement, find("#q"));
    assert.equal(window.document.querySelector(".search-clear"), null, "no x while empty");
    await cleanup();
  });

  await t.test("another place can be added only after the first one", async () => {
    await setup();
    const add = () => button("Weiterer Ort");
    assert.equal(add().disabled, true, "no first place yet");
    input("#location", "Stuttgart");
    await runtime.tick();
    assert.equal(add().disabled, false);
    assert.equal(button("Ort ausschließen").disabled, false, "exclusions don't need a place");
    await cleanup();
  });

  await t.test("the theme toggle shows the current design like jobklick.it", async () => {
    await setup();
    window.document.documentElement.dataset.theme = "light";
    const toggle = find(".theme-toggle");
    const icon = () => toggle.querySelector("path").getAttribute("d");
    toggle.click(); // light -> dark
    await runtime.tick();
    assert.equal(window.document.documentElement.dataset.theme, "dark");
    assert.equal(toggle.getAttribute("aria-pressed"), "true");
    assert.ok(icon().startsWith("M20.985"), "moon in dark mode");
    toggle.click();
    await runtime.tick();
    assert.equal(toggle.getAttribute("aria-pressed"), "false");
    assert.ok(icon().startsWith("M8 12a4 4"), "sun in light mode");
    await cleanup();
  });

  await t.test(
    "@ combines saved searches as chips; each request carries their queries",
    async () => {
      const pflege = { name: "Pflege Tübingen", query: "q=Pflege&locations=T%C3%BCbingen" };
      const python = { name: "Werkstudent Python", query: "q=Werkstudent+Python" };
      const combo = { name: "Beides", query: "s=Pflege+T%C3%BCbingen" };
      await setup("/", { savedSearches: [pflege, python, combo] });
      const searches = () => requests.filter((item) => item.url.pathname === "/web/search");
      const options = () => [...window.document.querySelectorAll('.suggest-list [role="option"]')];
      async function pickRef(text) {
        find("#q").focus(); // typing happens in a focused field
        input("#q", text);
        await waitFor(() => options().length > 0);
        const before = searches().length;
        find("#q").dispatchEvent(
          new window.KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true }),
        );
        find("#q").dispatchEvent(
          new window.KeyboardEvent("keydown", { key: "Enter", bubbles: true }),
        );
        await waitFor(() => searches().length > before);
        return searches().at(-1).url.searchParams;
      }
      find("#q").focus();
      input("#q", "@");
      await waitFor(() => options().length > 0);
      assert.deepEqual(
        options().map((node) => node.dataset.value),
        ["Pflege Tübingen", "Werkstudent Python"],
        "a combination isn't offered for combining again",
      );
      let params = await pickRef("Teilzeit @Pfl");
      assert.deepEqual(params.getAll("combine"), [pflege.query]);
      assert.deepEqual(params.getAll("s"), ["Pflege Tübingen"]);
      assert.equal(params.get("q"), "Teilzeit", "the @ text leaves the box, other words stay");
      assert.deepEqual(new URL(window.location.href).searchParams.getAll("s"), ["Pflege Tübingen"]);
      assert.equal(find("#location").closest("fieldset").disabled, true, "panel greyed out");
      input("#q", "Teilzeit @");
      await waitFor(() => options().length > 0);
      assert.deepEqual(
        options().map((node) => node.dataset.value),
        ["Werkstudent Python"],
        "a search that's already a chip isn't offered again",
      );
      params = await pickRef("Teilzeit @werk");
      assert.deepEqual(params.getAll("combine"), [pflege.query, python.query]);
      assert.equal(window.document.querySelectorAll(".search-ref").length, 2);
      const before = searches().length;
      button("Gespeicherte Suche entfernen: Pflege Tübingen").click();
      await waitFor(() => searches().length > before);
      assert.deepEqual(searches().at(-1).url.searchParams.getAll("combine"), [python.query]);
      await cleanup();
    },
  );

  await t.test("a referenced saved search that's gone is dropped with a notice", async () => {
    await setup("/?s=Gibt+es+nicht");
    const request = requests.filter((item) => item.url.pathname === "/web/search").at(-1);
    assert.deepEqual(request.url.searchParams.getAll("combine"), []);
    assert.deepEqual(request.url.searchParams.getAll("s"), []);
    assert.match(find(".search-notice").textContent, /nicht gefunden: Gibt es nicht/);
    await cleanup();
  });

  await t.test("fullscreen GPS changes the draft while retaining results until Apply", async () => {
    await setup();
    button("Filter vergrößern").click();
    await runtime.tick();
    input("#q", "Computer praktisch");
    button("Standort nutzen").click();
    assert.equal(typeof locationSuccess, "function");
    locationSuccess({ coords: { latitude: 48.4761234, longitude: 8.9345678, accuracy: 17 } });
    await runtime.tick();
    assert.equal(requests.filter((item) => item.url.pathname === "/web/search").length, 1);
    assert.equal(find("#q").value, "Computer praktisch");
    assert.equal(find("#location").value, "48.476123, 8.934568");
    assert.equal(window.document.querySelectorAll(".job-row").length, 2);
    assert.equal(find("#filter-controls").open, true);
    button("Filter anwenden").click();
    await waitFor(
      () => requests.filter((item) => item.url.pathname === "/web/search").length === 2,
    );
    assert.equal(requests.at(-1).url.searchParams.get("q"), "Computer praktisch");
    assert.equal(requests.at(-1).url.searchParams.get("latitude"), "48.476123");
    assert.equal(requests.at(-1).url.searchParams.get("longitude"), "8.934568");
    await cleanup();
  });

  await t.test("Merken updates storage and Gemerkt opens a client-only list", async () => {
    await setup();
    find(".bookmark-cell .bookmark-toggle").click();
    await runtime.tick();
    assert.equal(find(".bookmark-cell .bookmark-toggle").getAttribute("aria-pressed"), "true");
    const saved = JSON.parse(window.localStorage.getItem("jobsearch.bookmarks.v1"));
    assert.equal(saved.length, 1);
    assert.equal(saved[0].id, ids[0]);
    assert.equal(Object.keys(saved[0]).length, 6);
    find('.site-nav a[href="/merkliste"]').click();
    await waitFor(() => window.document.querySelector(".bookmark-card"));
    assert.equal(window.location.pathname, "/merkliste");
    assert.equal(find(".bookmark-card h2").textContent, "Ausbildung Netzwerke");
    assert.equal(requests.length, 2, "local bookmark navigation sends no metadata to the server");
    find(".bookmark-remove").click();
    await runtime.tick();
    assert.equal(JSON.parse(window.localStorage.getItem("jobsearch.bookmarks.v1")).length, 0);
    assert.ok(window.document.querySelector(".bookmarks-empty"));
    await cleanup();
  });

  await t.test(
    "row selection is local, keeps drafts, and stale responses cannot replace newer results",
    async () => {
      await setup();
      const pending = [];
      responder = (parsed) =>
        parsed.pathname === "/web/suggest"
          ? []
          : new Promise((resolve) => pending.push({ parsed, resolve }));
      input("#q", "Noch nicht angewendeter Entwurf");
      const anchors = window.document.querySelectorAll(".job-row th a");
      anchors[1].click();
      await runtime.tick();
      assert.equal(find(".job-row.selected").id, `job-${ids[1]}`);
      assert.equal(find(".preview-heading h3").textContent, "Praktikum Computer");
      assert.equal(window.location.search.includes(ids[1]), true);
      assert.equal(pending.length, 0, "switching the preview sends no request");
      assert.equal(find("#q").value, "Noch nicht angewendeter Entwurf");
      window.history.replaceState(null, "", "/?q=Erste");
      window.dispatchEvent(new window.PopStateEvent("popstate"));
      await waitFor(() => pending.length === 1);
      window.history.replaceState(null, "", "/?q=Aus+dem+Verlauf");
      window.dispatchEvent(new window.PopStateEvent("popstate"));
      await waitFor(() => pending.length === 2);
      pending[1].resolve(searchView(pending[1].parsed));
      await waitFor(
        () =>
          find("#q").value === "Aus dem Verlauf" &&
          find("main").getAttribute("aria-busy") === "false",
      );
      pending[0].resolve(searchView(pending[0].parsed));
      await delay(15);
      await runtime.tick();
      assert.equal(find("#q").value, "Aus dem Verlauf");
      await cleanup();
    },
  );

  await t.test(
    "malformed URL coordinates stay editable and reach authoritative German validation",
    async () => {
      await setup("/?latitude=nope&longitude=9", {
        searchError: {
          status: 422,
          body: { detail: ["Breitengrad: Bitte eine gültige Zahl eingeben."] },
        },
      });
      assert.ok(find("#app .app-shell").isConnected);
      assert.ok(find("#filter-controls").isConnected);
      assert.match(
        find(".route-error").textContent,
        /Breitengrad: Bitte eine gültige Zahl eingeben/,
      );
      const request = requests.find((item) => item.url.pathname === "/web/search");
      assert.equal(request.url.searchParams.get("latitude"), "nope");
      assert.equal(request.url.searchParams.get("longitude"), "9");
      assert.equal(window.location.search, "?latitude=nope&longitude=9");
      assert.equal(find("#location").value, "");
      await cleanup();
    },
  );

  await t.test(
    "closed detail jobs display a recoverable public error instead of stale preview",
    async () => {
      await setup("/", { small: true });
      const detail = find(".job-row th a");
      assert.equal(new URL(detail.href).pathname, `/jobs/${ids[0]}`);
      detail.click();
      await waitFor(() => window.document.querySelector(".route-error"));
      assert.equal(window.location.pathname, `/jobs/${ids[0]}`);
      assert.match(find(".route-error").textContent, /Stelle nicht gefunden/);
      assert.equal(window.document.querySelector(".preview-body"), null);
      assert.equal(window.document.querySelector(".job-detail"), null);
      assert.ok(button("Erneut versuchen"));
      await cleanup();
    },
  );
});
