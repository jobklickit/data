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
const ids = [1, 2, 3, 4].map((n) => `00000000-0000-0000-0000-${String(n).padStart(12, "0")}`);
let paged = false; // page 1 says there is more; page 2 brings ids 3 and 4
const summary = { open_jobs: 2, default_country_jobs: 2, employer_names: 1, enabled_boards: 1 };
const option = (value, label) => ({ value, label });
const config = {
  defaults: cloneFilters(defaultFilters),
  region_labels: { "DE-BW": "Baden-Württemberg" },
  sort_options: [
    option("relevance", "Beste Passung"),
    option("newest", "Neueste zuerst"),
    option("last_seen", "Zuletzt gesehen"),
  ],
  offer_types: [option("ausbildung", "Ausbildung"), option("praktikum", "Praktikum")],
  employment_types: [option("full_time", "Vollzeit"), option("part_time", "Teilzeit")],
  remote_modes: [option("remote", "Remote"), option("hybrid", "Hybrid")],
  attribute_groups: {},
  attribute_group_labels: {},
  info_pages: {
    ueber: { title: "Über das Projekt", content: "Freie Jobsuche." },
    impressum: { title: "Impressum", content: "Beispielweg 1 (https://example.org/a)." },
  },
};
function job(id, filters) {
  const title =
    id === ids[0]
      ? "Ausbildung Netzwerke"
      : id === ids[1]
        ? "Praktikum Computer"
        : `Stelle ${id.at(-1)}`;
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
    posted_at: id === ids[0] ? "2019-04-19T12:00:00Z" : new Date().toISOString(),
    first_seen_at: new Date().toISOString(),
    snippet: "Computer reparieren und Netzwerke betreuen.",
    source: id === ids[1] ? "generic" : "personio",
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
    similar_url: searchURL(filters, { similar_to: id, q: "", page: 1, sort: "relevance" }),
    bookmark_data: bookmark,
  };
}
function searchView(url) {
  const filters = parseFilters(url.search);
  let results = (filters.page === 2 ? ids.slice(2) : ids.slice(0, 2)).map((id) => job(id, filters));
  if (filters.q === "Training") {
    const member = (id, variant) => ({
      ...job(id, filters),
      title: "AI Trainers Network - " + variant,
      family_title: "AI Trainers Network",
      title_variant: variant,
    });
    results[0] = {
      ...member(ids[0], "Georgian"),
      alternatives: [member(ids[2], "Traditional Chinese (Taiwan)"), member(ids[3], "German")],
    };
  }
  if (filters.q === "Lang") {
    const languages =
      "Lao English Norwegian Tagalog Igbo Punjabi Bengali Bulgarian Hindi Malay Czech Danish".split(
        " ",
      );
    const member = (variant, n) => ({
      ...job(ids[0], filters),
      id: `00000000-0000-0000-0001-${String(n).padStart(12, "0")}`,
      select_url: searchURL(filters, {
        selected: `00000000-0000-0000-0001-${String(n).padStart(12, "0")}`,
      }),
      title: "AI Trainers Network - " + variant,
      family_title: "AI Trainers Network",
      title_variant: variant,
    });
    const [head, ...rest] = languages.map(member);
    results[0] = { ...head, alternatives: rest };
  }
  if (filters.q === "Viele")
    results = Array.from({ length: 25 }, (_, n) =>
      job(`00000000-0000-0000-0002-${String(n).padStart(12, "0")}`, filters),
    );
  if (filters.q === "Angaben") {
    results[0].degree_label = "Nicht erforderlich";
    results[0].snippet = "Computer reparieren und …";
    Object.assign(results[1], {
      degree_label: "Erforderlich",
      location_label: "2 Orte",
      location_names: ["Stuttgart", "Ulm"],
    });
  }
  if (filters.q === "Logo") {
    results[0].logo = "/logos/abc";
    results[1].alternatives = [{ ...job(ids[2], filters), company_name: "Andere AG" }];
  }
  if (filters.q === "Gruppe") {
    results[0].distance_km = 14;
    results[0].ranking = { similarity: 0.88 };
    results[0].alternatives = [
      {
        ...job(ids[2], filters),
        location_label: "Tübingen",
        location_names: ["Tübingen"],
        distance_km: 2,
        salary_label: "44–50 Tsd. €",
        ranking: { similarity: 0.91 },
      },
    ];
  }
  return {
    filters,
    results,
    selected_job:
      results.find((item) => item.id === url.searchParams.get("selected")) || results[0],
    index_summary: summary,
    active_filters: [],
    related_titles:
      filters.q === "Python" ? [{ term: "Data Engineer", jobs: 9, employers: 5 }] : [],
    related_skills:
      filters.q === "Python" ? [{ term: "Machine Learning", jobs: 12, employers: 5 }] : [],
    result_count: 2,
    page: filters.page,
    has_more: paged && filters.page === 1,
    candidate_count: paged ? 4 : 2,
    next_url: searchURL(filters, { page: filters.page + 1 }),
    previous_url: searchURL(filters, { page: Math.max(1, filters.page - 1) }),
    reset_url: "/?q=",
    table_sort: Object.fromEntries(
      ["rank", "title", "company", "location", "remote", "salary"].map((key) => [
        key,
        { url: "/", label: key, aria_sort: "none", direction: "asc" },
      ]),
    ),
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
    "MouseEvent",
    "KeyboardEvent",
    "MutationObserver",
    "DOMException",
  ])
    expose(key, key === "window" ? window : window[key]);
  for (const key of Object.getOwnPropertyNames(window))
    if (/^(?:HTML|SVG).*Element$/.test(key)) expose(key, window[key]);
  expose("getComputedStyle", window.getComputedStyle.bind(window));
  expose("localStorage", window.localStorage); // Node has one of its own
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
  const press = (selector, key) =>
    find(selector).dispatchEvent(
      new window.KeyboardEvent("keydown", { key, bubbles: true, cancelable: true }),
    );
  async function setup(url = "/?q=", { small = false, searchError = null, more = false } = {}) {
    await cleanup();
    smallScreen = small;
    paged = more;
    requests = [];
    window.history.replaceState(null, "", url);
    window.localStorage.clear();
    window.document.body.innerHTML = '<div id="app"></div>';
    responder = (parsed) => {
      if (parsed.pathname === "/web/config") return config;
      if (parsed.pathname === "/web/summary") return summary;
      if (parsed.pathname === "/web/suggest") return [{ value: "70173", label: "Stuttgart" }];
      if (parsed.pathname === "/web/places")
        return {
          places: parsed.searchParams
            .getAll("place")
            .map((name, i) =>
              name === "Neustadt"
                ? { lat: null, lon: null, error: "„Neustadt“ gibt es mehrmals." }
                : { lat: 48.5 + i / 5, lon: 9 + i / 5, error: null },
            ),
          towns: [{ name: "Reutlingen", lat: 48.49, lon: 9.21 }],
        };
      if (parsed.pathname === "/web/filters") return [];
      if (parsed.pathname === "/web/personalized") return searchView(parsed);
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
        : url === "/"
          ? window.document.querySelector(".start-page #q")
          : window.document.querySelectorAll(".job-row").length >= 2,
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
    assert.equal(find(".preview-pane .job-card-title").textContent.trim(), "Ausbildung Netzwerke");
    await cleanup();
  });

  await t.test("the bare address is a start page; every search leaves it", async () => {
    await setup("/");
    assert.deepEqual(
      requests.map((item) => item.url.pathname),
      ["/web/config", "/web/summary"],
    );
    assert.equal(find("h1").textContent, "jobklick.it");
    assert.equal(window.document.querySelector(".brand"), null, "the name is there once");
    await waitFor(() =>
      find("#seitenuebersicht").textContent.includes(
        `${summary.default_country_jobs.toLocaleString("de-DE")} offene Stellen`,
      ),
    );
    const rows = () => window.document.querySelectorAll(".job-row").length === 2;
    const back = async () => {
      find(".brand").click();
      await waitFor(() => window.document.querySelector(".start-page"));
      assert.equal(window.location.search, "");
      assert.equal(find("#q").value, "");
    };
    const on = (text) => button(text).getAttribute("aria-pressed") === "true";
    button("Suchen").click();
    await runtime.tick();
    assert.equal(window.location.search, "", "nothing to search for: stay and say so");
    assert.match(find('.start-notice[role="status"]').textContent, /Gib einen Beruf/);

    // The three buttons switch filters without searching; the card holds the others.
    input("#q", "Koch");
    button("Remote").click();
    button("Neu").click();
    await runtime.tick();
    assert.ok(on("Remote") && on("Neu"));
    find("#filters-open").click();
    await runtime.tick();
    assert.equal(find("#filters-open").getAttribute("aria-expanded"), "true");
    assert.equal(window.document.querySelector("dialog"), null, "in the page, not over it");
    button("Teilzeit").click();
    input("#location", "Ulm");
    find("#location").dispatchEvent(new window.Event("blur"));
    await runtime.tick();
    button("Fertig").click();
    await runtime.tick();
    assert.match(find("#filters-open").textContent, /4 aktiv/);
    button("Filter Teilzeit entfernen").click();
    await runtime.tick();
    assert.match(find("#filters-open").textContent, /3 aktiv/);
    button("Suchen").click();
    await waitFor(rows);
    assert.equal(window.location.search, "?q=Koch&location=Ulm&remote_modes=remote&posted_days=3");
    await back();
    let answer;
    Object.defineProperty(window.navigator, "geolocation", {
      configurable: true,
      value: { getCurrentPosition: (found, failed) => (answer = { found, failed }) },
    });
    try {
      button("In meiner Nähe").click();
      answer.failed();
      await runtime.tick();
      await waitFor(() => window.document.querySelector(".start-notice"));
      assert.match(find(".start-notice").textContent, /nicht ermitteln/);
      button("In meiner Nähe").click();
      answer.found({ coords: { latitude: 48.52163, longitude: 9.05764 } });
      await waitFor(() => on("In meiner Nähe"));
      button("Suchen").click();
      await waitFor(rows);
      assert.equal(new URLSearchParams(window.location.search).get("location"), "48.52, 9.06");
    } finally {
      delete window.navigator.geolocation;
    }
    await cleanup();
  });

  await t.test("old postings keep the last observation without a misleading age", async () => {
    await setup();
    assert.equal(window.document.querySelector(`#job-${ids[0]} .job-age`), null);
    assert.doesNotMatch(find(".preview-pane .facts").textContent, /Veröffentlicht|Zuerst gesehen/);
    assert.equal(find(".preview-pane .source time").getAttribute("datetime"), stamp);
    assert.match(find(".preview-pane .source").textContent, /Quelle: personio,/);
    assert.equal(find(`#job-${ids[1]} .job-age`).textContent, "heute");
    find(`#job-${ids[1]}`).click();
    await runtime.tick();
    // An employer's own site goes by its address, not by our name for the adapter.
    assert.match(find(".preview-pane .source").textContent, /Quelle: jobs\.example\.org,/);
    assert.match(find(".preview-pane .facts").textContent, /Veröffentlicht\s*heute/);
    await cleanup();
  });

  await t.test(
    "the details name one place once, several in full, and a needed degree",
    async () => {
      await setup("/?q=Angaben");
      const facts = () => find(".preview-pane .facts").textContent;
      assert.match(find(".preview-pane .company").textContent, /Beispiel GmbH\s*, Stuttgart/);
      assert.doesNotMatch(facts(), /Stuttgart|Studium/);
      const more = () => window.document.querySelector(".preview-pane .job-text a");
      assert.equal(more().href, "https://jobs.example.org/" + ids[0], "the text is cut off");
      find(`#job-${ids[1]}`).click();
      await runtime.tick();
      assert.ok(!more(), "all of it is there");
      assert.match(facts(), /Studium\s*Erforderlich\s*Orte\s*Stuttgart, Ulm/);
      await cleanup();
    },
  );

  await t.test("a verbose search link keeps only active filters in the address bar", async () => {
    await setup(
      "/?q=&location=&radius_km=25&include_remote_anywhere=false&exclude_location_mode=workplace&located_only=false&text_scope=both&countries=DE&countries=AT&countries=CH&min_similarity=0.82&entry_level=false&posted_days=1&salary_known=false&sort=relevance&exclude_staffing=true&page=1",
    );
    assert.equal(window.location.search, "?posted_days=1&exclude_staffing=true");
    assert.equal(requests.filter((item) => item.url.pathname === "/web/search").length, 1);
    await cleanup();
  });

  await t.test("the filter sheet applies its choices at once and only on submit", async () => {
    await setup();
    const searches = () => requests.filter((item) => item.url.pathname === "/web/search");
    const choice = (text) =>
      [...window.document.querySelectorAll("#filter-sheet button")].find(
        (node) => node.textContent.trim() === text,
      );
    find("#filters-open").click();
    await runtime.tick();
    assert.equal(find("#filter-sheet").open, true);
    assert.equal(find("#filter-sheet footer button").textContent, "2 Stellen anzeigen");
    for (const text of ["Ausbildung", "Praktikum", "Vollzeit", "Teilzeit", "Remote"])
      choice(text).click();
    choice("Ohne Studium möglich").click();
    choice("Nur mit Gehaltsangabe").click();
    input("#location", "Tübingen");
    press("#location", "Enter");
    await runtime.tick();
    choice("+10 km").click();
    await runtime.tick();
    assert.equal(choice("Praktikum").getAttribute("aria-pressed"), "true");
    assert.equal(find("#filter-sheet footer button").textContent, "Stellen anzeigen");
    assert.equal(searches().length, 1, "choosing sends no search");
    find("#filter-sheet footer button").click();
    await waitFor(() => searches().length === 2);
    const params = searches().at(-1).url.searchParams;
    assert.deepEqual(params.getAll("offer_types"), ["ausbildung", "praktikum"]);
    assert.deepEqual(params.getAll("employment_types"), ["full_time", "part_time"]);
    assert.deepEqual(params.getAll("remote_modes"), ["remote"]);
    assert.deepEqual(params.getAll("attributes_absent"), ["education.university"]);
    assert.equal(params.get("salary_known"), "true");
    assert.equal(params.get("location"), "Tübingen");
    assert.equal(params.get("radius_km"), "10");
    assert.equal(window.location.search, searchURL(parseFilters(params.toString())).slice(1));
    assert.equal(find("#filter-sheet").open, false);
    await cleanup();
  });

  await t.test("each place keeps its own radius, on its chip and on the map", async () => {
    await setup("/?location=Ulm&locations=Bonn&location_radii=10");
    const searches = () => requests.filter((item) => item.url.pathname === "/web/search");
    const chips = () =>
      [...window.document.querySelectorAll(".place-chip")].map((node) =>
        node.textContent.replace(/\s+/g, " ").trim(),
      );
    const segment = (text) =>
      [...window.document.querySelectorAll(".seg-even button")].find(
        (node) => node.textContent.trim() === text,
      );
    assert.equal(
      requests.some((item) => item.url.pathname === "/web/places"),
      false,
      "the map loads only with the sheet",
    );
    find("#filters-open").click();
    await runtime.tick();
    assert.deepEqual(chips(), ["Ulm +25 km", "Bonn +10 km"]);
    assert.equal(segment("+25 km").getAttribute("aria-pressed"), "true");
    button("Umkreis für Bonn ändern, jetzt +10 km").click();
    await runtime.tick();
    assert.equal(segment("+10 km").getAttribute("aria-pressed"), "true");
    segment("nur Ort").click();
    await runtime.tick();
    assert.deepEqual(chips(), ["Ulm +25 km", "Bonn nur Ort"]);

    input("#location", " Tübingen ");
    press("#location", "Enter");
    await runtime.tick();
    assert.deepEqual(chips(), ["Ulm +25 km", "Bonn nur Ort", "Tübingen nur Ort"]);
    assert.equal(find("#location").value, "");
    segment("Eigener").click();
    await runtime.tick();
    input(".radius-range input", "35");
    await waitFor(() => window.document.querySelectorAll(".place-map .map-place").length === 3);
    assert.equal(
      find(".place-map").getAttribute("aria-label"),
      "Karte: Ulm +25 km, Bonn nur Ort, Tübingen +35 km",
    );
    assert.match(find(".place-map").textContent, /Reutlingen/);

    // The same place again only chooses it; removing the first promotes the next.
    input("#location", "bonn");
    press("#location", "Enter");
    await runtime.tick();
    assert.equal(chips().length, 3);
    assert.equal(find(".place-chip.active").textContent.trim(), "Bonn nur Ort");
    button("Ulm entfernen").click();
    await runtime.tick();
    assert.equal(find(".place-chip.active").textContent.trim(), "Bonn nur Ort");
    input("#location", "Neustadt");
    find("#filter-sheet footer button").click(); // a typed place counts without Enter
    await waitFor(() => searches().length === 2);
    const params = searches().at(-1).url.searchParams;
    assert.equal(params.get("location"), "Bonn");
    assert.equal(params.get("radius_km"), "5");
    assert.deepEqual(params.getAll("locations"), ["Tübingen", "Neustadt"]);
    assert.deepEqual(params.getAll("location_radii"), ["35", "5"]);
    find("#filters-open").click();
    await waitFor(() => window.document.querySelector(".place-problem"));
    assert.match(find(".place-problem").textContent, /gibt es mehrmals/);
    assert.match(find(".place-chip.unknown").textContent, /Neustadt/);
    await cleanup();
  });

  await t.test("Alle Filter adds excluded places with radii, words and employers", async () => {
    await setup("/?excluded_locations=Ulm");
    const searches = () => requests.filter((item) => item.url.pathname === "/web/search");
    const add = (legend) =>
      [...window.document.querySelectorAll("#filter-sheet fieldset")]
        .find((node) => node.querySelector("legend")?.textContent.trim() === legend)
        .querySelector(".add-row")
        .click();
    find("#filters-open").click();
    await runtime.tick();
    assert.equal(find(".more-filters").open, true, "opens when the URL already has one");
    add("Orte ausschließen");
    add("Darf nicht enthalten");
    add("Unternehmen ausblenden");
    await runtime.tick();
    input("#excluded_locations-1", "Tübingen");
    const radius = find("#excluded_locations-radius-1");
    radius.value = "50";
    radius.dispatchEvent(new window.Event("change", { bubbles: true }));
    input("#excluded_text-0", "Vertrieb");
    input("#excluded_companies-0", "Acme GmbH");
    await runtime.tick();
    find("#filter-sheet footer button").click();
    await waitFor(() => searches().length === 2);
    const params = searches().at(-1).url.searchParams;
    assert.deepEqual(params.getAll("excluded_locations"), ["Ulm", "Tübingen"]);
    assert.deepEqual(params.getAll("excluded_location_radii"), ["25", "50"]);
    assert.deepEqual(params.getAll("excluded_text"), ["Vertrieb"]);
    assert.deepEqual(params.getAll("excluded_companies"), ["Acme GmbH"]);
    await cleanup();
  });

  await t.test("an unchanged apply closes the sheet without a new search", async () => {
    await setup();
    find("#filters-open").click();
    await runtime.tick();
    find("#filter-sheet footer button").click();
    await runtime.tick();
    assert.equal(find("#filter-sheet").open, false);
    assert.equal(requests.filter((item) => item.url.pathname === "/web/search").length, 1);
    await cleanup();
  });

  await t.test("closing the sheet drops its unapplied choices, Zurücksetzen clears", async () => {
    await setup("/?remote_modes=hybrid");
    const choice = (text) =>
      [...window.document.querySelectorAll("#filter-sheet button")].find(
        (node) => node.textContent.trim() === text,
      );
    find("#filters-open").click();
    await runtime.tick();
    assert.equal(choice("Hybrid").getAttribute("aria-pressed"), "true");
    choice("Remote").click();
    await runtime.tick();
    assert.equal(choice("Remote").getAttribute("aria-pressed"), "true");
    button("Filter schließen").click();
    await runtime.tick();
    assert.equal(find("#filter-sheet").open, false);
    assert.equal(choice("Remote").getAttribute("aria-pressed"), "false");
    find("#filters-open").click();
    await runtime.tick();
    button("Zurücksetzen").click();
    await runtime.tick();
    assert.equal(choice("Hybrid").getAttribute("aria-pressed"), "false");
    assert.equal(requests.filter((item) => item.url.pathname === "/web/search").length, 1);
    await cleanup();
  });

  await t.test(
    "the footer stays reachable until more is asked for; appended jobs open locally",
    async () => {
      const original = window.IntersectionObserver;
      window.IntersectionObserver = class extends Observer {
        observe(target) {
          this.callback([{ target, isIntersecting: true }]);
        }
        constructor(callback) {
          super();
          this.callback = callback;
        }
      };
      try {
        await setup("/?q=", { more: true });
        await runtime.tick();
      } finally {
        if (original) window.IntersectionObserver = original;
        else delete window.IntersectionObserver;
      }
      const searches = () => requests.filter((item) => item.url.pathname === "/web/search");
      assert.match(find(".list-foot").textContent.replace(/\s+/g, " "), /2 von 4 angezeigt/);
      assert.equal(searches().length, 1);
      find('a.skip[href="#seitenuebersicht"]');
      find('#seitenuebersicht a[href="/info#impressum"]');
      find('#seitenuebersicht a[href="/info#datenschutz"]');
      button("Weitere Stellen laden").click();
      await waitFor(() => window.document.querySelectorAll(".job-row").length === 4);
      assert.equal(searches().at(-1).url.searchParams.get("page"), "2");
      assert.match(find(".list-foot").textContent.replace(/\s+/g, " "), /Alle 4 angezeigt/);
      const before = searches().length;
      const appended = find(`#job-${ids[3]}`);
      assert.equal(new URL(appended.href).searchParams.get("page"), "2", "link to the job’s page");
      appended.click();
      await runtime.tick();
      assert.equal(find(".preview-pane .job-card-title").textContent.trim(), "Stelle 4");
      assert.equal(searches().length, before, "no request for an appended job");
      assert.equal(window.document.querySelectorAll(".job-row").length, 4);
      await cleanup();
    },
  );

  await t.test("the list shows ten jobs at a time and as many as a link needs", async () => {
    await setup("/?q=Viele");
    const rows = () => window.document.querySelectorAll(".job-row").length;
    const before = requests.length;
    assert.equal(rows(), 10);
    button("Weitere Stellen laden").click();
    await runtime.tick();
    assert.equal(rows(), 20);
    assert.match(find(".list-foot").textContent, /20 von/);
    button("Weitere Stellen laden").click();
    await runtime.tick();
    assert.equal(rows(), 25);
    assert.match(find(".list-foot").textContent, /Alle 25 angezeigt/);
    assert.equal(requests.length, before, "they were loaded already");
    await setup("/?q=Viele&selected=00000000-0000-0000-0002-000000000013");
    assert.equal(rows(), 20);
    await cleanup();
  });

  await t.test("place fields offer postcode suggestions from the server", async () => {
    await setup();
    find("#filters-open").click();
    await runtime.tick();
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
    assert.equal(find("#location").value, "");
    assert.equal(find(".place-chip").textContent.trim(), "70173 +25 km");
    assert.equal(find(".suggest-list").hidden, true);
    const request = requests.find((item) => item.url.pathname === "/web/suggest");
    assert.equal(request.url.searchParams.get("kind"), "place");
    assert.equal(request.url.searchParams.get("q"), "701");
    await cleanup();
  });

  await t.test("related skills expand on demand and preserve explicit filters", async () => {
    await setup("/?q=Python&location=Berlin&radius_km=50&exclude_staffing=true");
    const title = new URL(find('nav[aria-label="Verwandte Berufsbezeichnungen"] a').href);
    assert.equal(title.searchParams.get("q"), 'Python oder "Data Engineer"');
    assert.equal(title.searchParams.get("location"), "Berlin");
    const link = find(".skill-suggestions a");
    assert.match(link.title, /12 Stellen bei 5 Arbeitgebern/);
    assert.equal(find("#q").value, "Python");
    link.click();
    await waitFor(() =>
      requests.some(({ url }) => url.searchParams.get("q") === 'Python oder "Machine Learning"'),
    );
    const params = requests.at(-1).url.searchParams;
    assert.equal(params.get("location"), "Berlin");
    assert.equal(params.get("radius_km"), "50");
    assert.equal(params.get("exclude_staffing"), "true");
    assert.equal(params.get("page"), "1");
    await cleanup();
  });

  await t.test("similar jobs keep filters until a new text query", async () => {
    await setup("/?q=Netzwerke&radius_km=50&location=Berlin");
    find(".similar").click();
    await waitFor(() => requests.some(({ url }) => url.searchParams.get("similar_to") === ids[0]));
    await waitFor(() => find("#q").value === "");
    const params = requests.at(-1).url.searchParams;
    assert.equal(params.get("location"), "Berlin");
    assert.equal(params.get("radius_km"), "50");
    input("#q", "Cloud");
    find('#search-form button[type="submit"]').click();
    await waitFor(() => requests.some(({ url }) => url.searchParams.get("q") === "Cloud"));
    assert.equal(requests.at(-1).url.searchParams.has("similar_to"), false);
    await cleanup();
  });

  await t.test("free text stays text unless a suggestion is chosen", async () => {
    await setup();
    const query = "Computer reparieren ohne Studium";
    find("#q").focus();
    input("#q", query);
    await waitFor(() => window.document.querySelector('.suggest-list [role="option"]'));
    press("#q", "Enter"); // closes the list; the browser then submits the form
    assert.equal(find(".suggest-list").hidden, true);
    find('#search-form button[type="submit"]').click();
    await waitFor(() => requests.some(({ url }) => url.searchParams.get("q") === query));
    const search = requests.at(-1).url;
    assert.equal(search.pathname, "/web/search");
    assert.equal(search.searchParams.has("companies"), false);
    assert.equal(find("#q").value, query);
    // Enter before the suggestions arrived: none may open over the results.
    input("#q", "Koch");
    press("#q", "Enter");
    await delay(250);
    assert.equal(find(".suggest-list").hidden, true);
    // The field wraps long text, yet Enter searches and pasted lines become one.
    input("#q", "Koch\nin Teilzeit");
    await runtime.tick();
    assert.equal(find("#q").value, "Koch in Teilzeit");
    assert.equal(find(".grow").dataset.value, "Koch in Teilzeit");
    const enter = new window.InputEvent("beforeinput", {
      inputType: "insertLineBreak",
      bubbles: true,
      cancelable: true,
    });
    find("#q").dispatchEvent(enter);
    assert.equal(enter.defaultPrevented, true);
    await waitFor(() => requests.at(-1).url.searchParams.get("q") === "Koch in Teilzeit");
    await cleanup();
  });

  await t.test("the search box suggests titles, employers and places", async () => {
    await setup("/?companies=Siemens&location=Berlin&radius_km=50&exclude_staffing=true");
    const previous = responder;
    responder = (parsed) =>
      parsed.pathname === "/web/suggest"
        ? [
            { kind: "title", value: "Koch", label: null, q: "Koch" },
            { kind: "company", value: "Kochhaus GmbH", label: "Unternehmen, 3 offen", q: "" },
            { kind: "place", value: "Kochel", label: "82431, Bayern", q: "Service" },
          ]
        : previous(parsed);
    const choose = async (position) => {
      find("#q").focus();
      input("#q", "Koc");
      await waitFor(() => window.document.querySelectorAll('.suggest-list [role="option"]').length);
      for (let i = 0; i < position; i++) press("#q", "ArrowDown");
      const before = requests.length;
      press("#q", "Enter");
      await waitFor(() => requests.slice(before).some(({ url }) => url.pathname === "/web/search"));
      await waitFor(() => window.document.querySelectorAll(".job-row").length === 2);
      assert.equal(find(".suggest-list").hidden, true);
      return requests.at(-1).url.searchParams;
    };
    input("#q", "Koch");
    find("#q").focus();
    await waitFor(() => window.document.querySelectorAll('.suggest-list [role="option"]').length);
    assert.equal(
      find('.suggest-list [role="option"]').textContent,
      "Koch",
      "also once typed in full",
    );
    const marks = () =>
      [...window.document.querySelectorAll(".suggest-list mark")].map((mark) => mark.textContent);
    assert.deepEqual(marks(), ["Koch", "Koch", "Koch"], "the typed part is marked");
    press("#q", "Escape");
    input("#q", "Service in koche"); // only the last word is part of a value
    await waitFor(() => marks().length);
    assert.deepEqual(marks(), ["Koche"]);
    press("#q", "Escape");
    let params = await choose(1);
    assert.equal(
      requests.findLast(({ url }) => url.pathname === "/web/suggest").url.search,
      "?kind=any&q=Koc",
    );
    assert.equal(params.get("q"), "Koch");
    assert.equal(params.get("companies"), "Siemens", "a title keeps the filters");
    assert.equal(params.get("location"), "Berlin");
    params = await choose(2);
    assert.equal(params.get("q") ?? "", "");
    assert.deepEqual(params.getAll("companies"), ["Kochhaus GmbH"]);
    assert.equal(find("#q").value, "");
    params = await choose(3);
    assert.equal(params.get("q"), "Service");
    assert.equal(params.get("location"), "Kochel");
    assert.equal(params.get("radius_km"), "50", "the radius stays");
    assert.equal(params.get("exclude_staffing"), "true");
    await cleanup();
  });

  await t.test(
    "on the start page a chosen place or employer is a filter, not a search",
    async () => {
      await setup("/");
      const previous = responder;
      responder = (parsed) =>
        parsed.pathname === "/web/suggest"
          ? [
              { kind: "title", value: "Koch", label: null, q: "Koch" },
              { kind: "company", value: "Kochhaus GmbH", label: "Unternehmen, 3 offen", q: "" },
              { kind: "place", value: "Kochel", label: "82431, Bayern", q: "Service" },
            ]
          : previous(parsed);
      const choose = async (position) => {
        find("#q").focus();
        input("#q", "Koc");
        await waitFor(
          () => window.document.querySelectorAll('.suggest-list [role="option"]').length,
        );
        for (let i = 0; i < position; i++) press("#q", "ArrowDown");
        press("#q", "Enter");
        await runtime.tick();
      };
      const searched = () => requests.some(({ url }) => url.pathname === "/web/search");
      await choose(2);
      assert.equal(find("#q").value, "");
      await choose(3);
      assert.equal(find("#q").value, "Service", "the rest of the text stays");
      assert.ok(
        button("Filter Kochhaus GmbH entfernen") && button("Filter Kochel +25 km entfernen"),
      );
      assert.match(find("#filters-open").textContent, /2 aktiv/);
      assert.equal(searched(), false);
      find("#filters-open").click();
      await runtime.tick();
      button("Filter Kochhaus GmbH entfernen").click(); // also beside the open card
      await runtime.tick();
      assert.match(find("#filters-open").textContent, /1 aktiv/);
      await choose(1);
      await waitFor(searched);
      assert.equal(window.location.search, "?q=Koch&location=Kochel", "a title searches at once");
      await cleanup();
    },
  );

  await t.test("the active filters show while a search runs and after it failed", async () => {
    await setup("/");
    const previous = responder;
    let answer;
    responder = (parsed) =>
      parsed.pathname === "/web/filters"
        ? [{ label: "Remote", url: "/?q=Koch" }]
        : parsed.pathname === "/web/search"
          ? new Promise((resolve) => (answer = resolve))
          : previous(parsed);
    const chip = () => window.document.querySelector('[aria-label="Filter Remote entfernen"]');
    input("#q", "Koch");
    button("Remote").click();
    button("Suchen").click();
    await waitFor(chip);
    assert.match(find(".placeholder").textContent, /werden gesucht/);
    assert.equal(chip().getAttribute("href"), "/?q=Koch");
    answer({ status: 503, body: { detail: "Suche ausgelastet." } });
    await waitFor(() => window.document.querySelector(".route-error"));
    assert.ok(chip(), "it can be removed there");
    chip().click();
    await waitFor(() => !chip()); // no filter left: nothing to ask for
    assert.equal(requests.filter(({ url }) => url.pathname === "/web/filters").length, 1);
    await cleanup();
  });

  await t.test("the info texts are one page, and the footer leads to the section", async () => {
    await setup("/");
    const seen = [];
    const prototype = window.HTMLElement.prototype;
    const scroll = prototype.scrollIntoView;
    prototype.scrollIntoView = function () {
      seen.push(this.id);
    };
    try {
      find('#seitenuebersicht a[href="/info#impressum"]').click();
      await waitFor(() => seen.length);
    } finally {
      prototype.scrollIntoView = scroll;
    }
    assert.deepEqual(seen, ["impressum"]);
    assert.equal(window.location.pathname + window.location.hash, "/info#impressum");
    const [, imprint] = window.document.querySelectorAll(".info-content");
    assert.equal(imprint.textContent, "Beispielweg 1 (https://example.org/a).");
    assert.equal(imprint.querySelector("a").href, "https://example.org/a");
    assert.equal(find("h1").textContent, "Über das Projekt");
    assert.match(find("main").textContent, /Freie Jobsuche[^]*Beispielweg 1/);
    await cleanup();
  });

  await t.test("the employer field suggests companies", async () => {
    await setup("/?companies=Bosch");
    responder = (
      (previous) => (parsed) =>
        parsed.pathname === "/web/suggest"
          ? [{ value: "Robert Bosch GmbH", label: "12 offen" }]
          : previous(parsed)
    )(responder);
    find("#filters-open").click();
    await runtime.tick();
    const field = find("#companies-0");
    field.focus();
    input("#companies-0", "Robert Bos");
    await waitFor(() => window.document.querySelector('.suggest-list [role="option"]'));
    const suggestion = requests.find(({ url }) => url.pathname === "/web/suggest");
    assert.equal(suggestion.url.searchParams.get("kind"), "company");
    assert.equal(suggestion.url.searchParams.get("q"), "Robert Bos");
    for (const key of ["ArrowDown", "Enter"])
      field.dispatchEvent(new window.KeyboardEvent("keydown", { key, bubbles: true }));
    assert.equal(field.value, "Robert Bosch GmbH");
    find("#filter-sheet footer button").click();
    await waitFor(() => requests.at(-1).url.searchParams.get("companies") === "Robert Bosch GmbH");
    await cleanup();
  });

  await t.test("a search with text can be sorted by date; without, it always is", async () => {
    await setup("/?q=Pflege&remote_modes=remote");
    const sort = find("#sort");
    assert.deepEqual(
      [...sort.options].map((item) => item.textContent),
      ["Beste Passung", "Neueste zuerst"],
    );
    assert.equal(sort.value, "relevance");
    sort.value = "newest";
    sort.dispatchEvent(new window.Event("change", { bubbles: true }));
    await waitFor(() =>
      requests.some(
        ({ url }) => url.pathname === "/web/search" && url.searchParams.get("sort") === "newest",
      ),
    );
    assert.equal(window.location.search, "?q=Pflege&remote_modes=remote&sort=newest");
    await cleanup();
    await setup("/?q=");
    assert.equal(window.document.querySelector("#sort"), null);
    assert.equal(find(".sort").textContent.trim(), "Neueste zuerst");
    await cleanup();
  });

  await t.test(
    "the statistics' source table is filtered, sorted and paged by its address",
    async () => {
      await setup("/?q=");
      const search = responder;
      let failing = false;
      responder = (parsed) => {
        if (parsed.pathname !== "/web/stats") return search(parsed);
        if (failing) return { status: 429, body: { detail: "Bitte warten" } };
        const page = Number(parsed.searchParams.get("page") || 1);
        return {
          summary: {
            ...Object.fromEntries(
              [
                "total_jobs",
                "closed_jobs",
                "located_jobs",
                "other_country_jobs",
                "unknown_country_jobs",
                "valid_embeddings",
                "missing_embeddings",
                "stale_embeddings",
                "pending_embeddings",
              ].map((name) => [name, 1]),
            ),
            ...summary,
            captured_at: stamp,
            open_jobs: 608398,
          },
          boards_total: 200,
          boards_enabled: 150,
          boards_unlisted: 80,
          boards: [{ id: page, name: `Quelle ${page}`, source: "join", last_run_seen: null }].map(
            (board) => ({ ...board, active_source_entries: 1, open_jobs_from_board: 1200 }),
          ),
          boards_matching: 120,
          page,
          pages: 3,
          sources: ["join", "personio"],
        };
      };
      const asked = () => requests.at(-1).url.search;
      const link = (text) =>
        [...window.document.querySelectorAll(".stats-page a")].find((node) =>
          node.textContent.includes(text),
        );
      const row = (text) => waitFor(() => find("tbody").textContent.includes(text));
      const choose = (name, value) => {
        const field = find(`.stats-filter [name=${name}]`);
        field.value = value;
        field.dispatchEvent(new window.Event("change", { bubbles: true }));
      };
      find('.site-nav a[href="/info"]').click();
      await waitFor(() => window.document.querySelector('main a[href="/statistik"]'));
      find('main a[href="/statistik"]').click();
      await waitFor(() => window.document.querySelector(".stats-page table"));
      assert.equal(asked(), "?page=1");
      assert.match(find(".stats-grid").textContent, /608\.398/);
      assert.equal(find("th[aria-sort=descending]").textContent, "Offene Stellen");
      link("Weiter").click();
      await row("Quelle 2");
      assert.equal(window.location.search + window.location.hash, "?page=2#quellen");
      choose("status", "failed"); // a filter starts at the first page again
      await row("Quelle 1");
      assert.equal(asked(), "?status=failed");
      choose("q", " bau ");
      await waitFor(() => asked() === "?status=failed&q=bau");
      link("Quelleneinträge").click();
      await waitFor(() => asked() === "?status=failed&q=bau&sort=active_source_entries");
      await waitFor(() => find("main").getAttribute("aria-busy") === "false");
      link("Filter zurücksetzen").click();
      await waitFor(() => asked() === "?page=1");
      assert.equal(find(".stats-filter [name=status]").value, "");
      failing = true;
      choose("source", "join");
      await waitFor(() => window.document.querySelector(".route-error"));
      assert.equal(window.document.querySelector(".stats-page table"), null);
      await cleanup();
    },
  );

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

  await t.test("Merken updates storage and Gemerkt opens a client-only list", async () => {
    await setup();
    find(".preview-pane .bookmark-toggle").click();
    await runtime.tick();
    assert.equal(find(".preview-pane .bookmark-toggle").getAttribute("aria-pressed"), "true");
    assert.equal(find(".preview-pane .bookmark-toggle").textContent.trim(), "Gemerkt");
    assert.equal(find(".site-nav .count").textContent, "1");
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
    "grouped vacancies expand, select locally and keep their preview when collapsed",
    async () => {
      await setup("/?q=Gruppe");
      const toggle = find(".group-toggle");
      assert.equal(toggle.getAttribute("aria-expanded"), "false");
      assert.match(toggle.textContent, /2 Standorte, ab 2 km/);
      assert.match(toggle.textContent, /bis 91 %/);
      assert.doesNotMatch(toggle.textContent, /Tsd/);
      assert.equal(new URL(window.location.href).searchParams.get("selected"), null);
      toggle.click();
      await runtime.tick();
      assert.equal(new URL(window.location.href).searchParams.get("selected"), ids[0]);
      assert.equal(find("#job-" + ids[0]).getAttribute("aria-current"), "true");
      const row = find("#job-" + ids[2]);
      assert.match(row.textContent, /Tübingen, 2 km, 44–50 Tsd/);
      const count = requests.length;
      row.click();
      await runtime.tick();
      assert.equal(requests.length, count);
      assert.equal(row.getAttribute("aria-current"), "true");
      assert.match(find(".preview-pane").textContent, /2 von 2 ähnlichen Stellen/);
      toggle.click();
      await runtime.tick();
      assert.equal(toggle.getAttribute("aria-expanded"), "false");
      assert.ok(find(".job-group.current"));
      assert.match(find(".preview-pane").textContent, /Tübingen, 2 km/);
      button("2 von 2 ähnlichen Stellen").click();
      await runtime.tick();
      assert.equal(toggle.getAttribute("aria-expanded"), "true");
    },
  );

  await t.test(
    "saved jobs sort until switched off; ratings of the old version are deleted",
    async () => {
      await setup();
      button("Stelle merken: Ausbildung Netzwerke").click();
      await runtime.tick();
      assert.match(find(".toast").textContent, /Gemerkt\. Ähnliche Stellen rücken/);
      assert.equal(requests.length, 2);
      const ratings = { [ids[0]]: { reason: "distance", title: "Ausbildung Netzwerke" } };
      window.localStorage.setItem("jobsearch.preferences.v1", JSON.stringify({ ratings }));
      window.dispatchEvent(new window.StorageEvent("storage", { key: "jobsearch.preferences.v1" }));
      await runtime.tick();
      assert.equal(window.localStorage.getItem("jobsearch.preferences.v1"), null);
      assert.ok(window.document.querySelector("#job-" + ids[0]));
      find("#q").form.requestSubmit();
      await waitFor(() => requests.length === 3 && window.document.querySelector(".job-card"));
      const request = requests.at(-1);
      assert.equal(request.url.pathname, "/web/personalized");
      assert.equal(request.init.method, "POST");
      assert.deepEqual(JSON.parse(request.init.body), { [ids[0]]: 1 });

      // The switch is on the Merkliste.
      find('.site-nav a[href="/merkliste"]').click();
      await waitFor(() => window.document.querySelector(".bookmarks-view"));
      find(".sort-switch input").click();
      window.history.back();
      await waitFor(() => requests.length === 4 && window.document.querySelector(".job-card"));
      assert.equal(requests.at(-1).url.pathname, "/web/search");
    },
  );

  await t.test(
    "rows show the logo, else initials, and the number of several employers",
    async () => {
      await setup("/?q=Logo");
      const row = find("#job-" + ids[0]);
      const image = row.querySelector(".logo img");
      assert.equal(image.getAttribute("src"), "/logos/abc");
      assert.equal(image.getAttribute("alt"), ""); // the name stands beside it
      assert.ok(find(".preview-pane .job-head .logo img"));
      image.dispatchEvent(new window.Event("error"));
      await runtime.tick();
      assert.equal(row.querySelector(".logo").textContent.trim(), "B"); // Beispiel GmbH
      assert.equal(find(".group-toggle .logo").textContent.trim(), "2");
    },
  );
  await t.test("title variants stay visible and select their own vacancy", async () => {
    await setup("/?q=Training");
    const toggle = find(".group-toggle");
    assert.equal(toggle.querySelector(".job-title").textContent, "AI Trainers Network");
    assert.match(toggle.textContent, /Georgian, Traditional Chinese \(Taiwan\), German/);
    toggle.click();
    await runtime.tick();
    const row = find("#job-" + ids[2]);
    const main = row.querySelector(".job-main");
    assert.equal(
      main.querySelector(".sr-only").nextSibling.textContent,
      "Traditional Chinese (Taiwan)",
    );
    assert.ok(!main.querySelector("strong") && !main.textContent.includes("·"));
    row.click();
    await runtime.tick();
    assert.equal(
      find(".preview-pane .job-card-title a").textContent,
      "AI Trainers Network - Traditional Chinese (Taiwan)",
    );
    assert.equal(
      find(".preview-pane .job-card-title a").href,
      "https://jobs.example.org/" + ids[2],
    );
  });

  await t.test("long groups show five vacancies, then all or a search", async () => {
    await setup("/?q=Lang");
    find(".group-toggle").click();
    await runtime.tick();
    const rows = () => window.document.querySelectorAll(".vacancies li").length;
    assert.equal(rows(), 5);
    button("Alle 12 anzeigen").click();
    await runtime.tick();
    assert.equal(rows(), 12);
    const search = find(".group-search input");
    search.value = "dan";
    search.dispatchEvent(new window.Event("input", { bubbles: true }));
    await runtime.tick();
    assert.equal(rows(), 1);
    assert.match(find(".vacancies li").textContent, /Danish/);
  });

  await t.test("the company name narrows the current search to this employer", async () => {
    await setup("/?q=Computer&companies=Andere+AG&page=2");
    find(".preview-pane .company a").click();
    await waitFor(() => find("main").getAttribute("aria-busy") === "false");
    const params = new URLSearchParams(window.location.search);
    assert.deepEqual(params.getAll("companies"), ["Andere AG", "Beispiel GmbH"]);
    assert.equal(params.get("q"), "Computer");
    assert.equal(params.get("page"), null);
    const href = new URL(find(".preview-pane .company a").href);
    assert.deepEqual(href.searchParams.getAll("companies"), ["Andere AG", "Beispiel GmbH"]);
    await cleanup();
  });

  await t.test("on small screens a job opens in a sheet that going back closes", async () => {
    await setup("/?q=Gruppe", { small: true });
    const sheet = find(".job-sheet");
    assert.equal(sheet.open, false);
    find(".group-toggle").click();
    await runtime.tick();
    assert.equal(sheet.open, false, "a group only unfolds");
    const row = find("#job-" + ids[2]);
    assert.equal(row.pathname, "/jobs/" + ids[2], "a new tab gets the job's own page");
    const before = requests.length;
    row.click();
    await runtime.tick();
    assert.equal(sheet.open, true);
    const selected = () => new URLSearchParams(window.location.search).get("selected");
    assert.equal(selected(), ids[2]);
    // The jobs of the group lie side by side under one title.
    const cards = [...window.document.querySelectorAll(".slides .job-card")];
    assert.deepEqual(
      cards.map((card) => card.getAttribute("aria-label")),
      ["1 / 2, Beispiel GmbH", "2 / 2, Beispiel GmbH"],
    );
    assert.equal(window.document.querySelectorAll(".job-sheet h3").length, 1);
    const slides = find(".slides");
    assert.equal(slides.scrollLeft, 24, "at the job that was tapped"); // widths are 0 here
    const entries = window.history.length;
    slides.scrollLeft = 0;
    slides.dispatchEvent(new window.Event("scroll"));
    await runtime.tick();
    assert.equal(selected(), ids[0]);
    assert.equal(window.history.length, entries, "swiping adds no step to go back");
    assert.ok(find(".dots span").classList.contains("on"));
    let back = 0;
    const original = window.history.back;
    window.history.back = () => back++;
    button("Schließen").click();
    window.history.back = original;
    assert.equal(back, 1);
    window.history.replaceState(null, "", "/?q=Gruppe"); // what the browser does on the way back
    window.dispatchEvent(new window.PopStateEvent("popstate"));
    await runtime.tick();
    assert.equal(sheet.open, false);
    assert.equal(requests.length, before, "none of this searches again");
    await cleanup();
    // Dragging: a short pull springs back, up scrolls, a long pull closes.
    await setup(`/?q=&selected=${ids[1]}`, { small: true });
    const dialog = find(".job-sheet");
    Object.defineProperty(dialog, "offsetHeight", { value: 600 });
    const drag = async (...ys) => {
      const send = (type, y) => {
        const event = new window.Event(type, { bubbles: true, cancelable: true });
        event.touches = [{ clientX: 100, clientY: y }];
        find(".job-sheet .job-card").dispatchEvent(event);
        return event.defaultPrevented;
      };
      send("touchstart", ys[0]);
      const held = ys.slice(1).map((y) => send("touchmove", y));
      await runtime.tick();
      const at = dialog.style.translate;
      send("touchend", ys.at(-1));
      await runtime.tick();
      return { held, at };
    };
    assert.deepEqual(await drag(200, 210, 220), { held: [true, true], at: "0 20px" });
    assert.ok(dialog.open && !dialog.style.translate);
    assert.deepEqual((await drag(200, 180, 400)).held, [false, false]);
    dialog.scrollTop = 40;
    assert.deepEqual((await drag(200, 400)).held, [false]);
    dialog.scrollTop = 0;
    assert.ok(dialog.open);
    await drag(200, 260, 380);
    await waitFor(() => !dialog.open);
    assert.ok(!dialog.style.translate);
    await cleanup();
    // The way back from a job's own page only scrolls to the row; a shared link opens it.
    await setup(`/?q=&selected=${ids[1]}#job-${ids[1]}`, { small: true });
    assert.equal(find(".job-sheet").open, false);
    await setup(`/?q=&selected=${ids[1]}`, { small: true });
    assert.equal(find(".job-sheet").open, true);
    button("Schließen").click();
    await waitFor(() => !find(".job-sheet").open);
    assert.equal(window.location.search, "?q=");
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
      const anchors = window.document.querySelectorAll(".job-row");
      anchors[1].click();
      await runtime.tick();
      assert.equal(find('.job-row[aria-current="true"]').id, `job-${ids[1]}`);
      assert.equal(find(".preview-pane .job-card-title").textContent.trim(), "Praktikum Computer");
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
      assert.ok(find("#filter-sheet").isConnected);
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
      await setup(`/jobs/${ids[0]}`, { searchError: true });
      assert.equal(window.location.pathname, `/jobs/${ids[0]}`);
      assert.match(find(".route-error").textContent, /Stelle nicht gefunden/);
      assert.ok(!window.document.querySelector(".job-card"));
      assert.ok(button("Erneut versuchen"));
      await cleanup();
    },
  );
});
