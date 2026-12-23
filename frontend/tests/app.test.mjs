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
  sort_options: [option("relevance", "Beste Passung")],
  offer_types: [option("ausbildung", "Ausbildung"), option("praktikum", "Praktikum")],
  employment_types: [option("full_time", "Vollzeit"), option("part_time", "Teilzeit")],
  remote_modes: [option("remote", "Remote"), option("hybrid", "Hybrid")],
  attribute_groups: {},
  attribute_group_labels: {},
  info_pages: {},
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
    similar_url: searchURL(filters, { similar_to: id, q: "", page: 1, sort: "relevance" }),
    bookmark_data: bookmark,
  };
}
function searchView(url) {
  const filters = parseFilters(url.search),
    results = (filters.page === 2 ? ids.slice(2) : ids.slice(0, 2)).map((id) => job(id, filters));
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
    const languages = "Lao English Norwegian Tagalog Igbo Punjabi Bengali Bulgarian Hindi Malay Czech Danish".split(" ");
    const member = (variant, n) => ({
      ...job(ids[0], filters),
      id: `00000000-0000-0000-0001-${String(n).padStart(12, "0")}`,
      title: "AI Trainers Network - " + variant,
      family_title: "AI Trainers Network",
      title_variant: variant,
    });
    const [head, ...rest] = languages.map(member);
    results[0] = { ...head, alternatives: rest };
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
    reset_url: "/",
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
  async function setup(url = "/", { small = false, searchError = null, more = false } = {}) {
    await cleanup();
    smallScreen = small;
    paged = more;
    requests = [];
    window.history.replaceState(null, "", url);
    window.localStorage.clear();
    window.document.body.innerHTML = '<div id="app"></div>';
    responder = (parsed) => {
      if (parsed.pathname === "/web/config") return config;
      if (parsed.pathname === "/web/suggest") return [{ value: "70173", label: "Stuttgart" }];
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
    assert.equal(find(".preview-pane .job-card-title").textContent.trim(), "Ausbildung Netzwerke");
    assert.equal(window.document.querySelectorAll('img[src*="tile.openstreetmap.org"]').length, 0);
    await cleanup();
  });

  await t.test("old postings keep the last observation without a misleading age", async () => {
    await setup();
    assert.equal(window.document.querySelector(`#job-${ids[0]} .job-age`), null);
    assert.doesNotMatch(find(".preview-pane .facts").textContent, /Veröffentlicht|Zuerst gesehen/);
    assert.equal(find(".preview-pane .source time").getAttribute("datetime"), stamp);
    assert.equal(find(`#job-${ids[1]} .job-age`).textContent, "heute");
    find(`#job-${ids[1]}`).click();
    await runtime.tick();
    assert.match(find(".preview-pane .facts").textContent, /Veröffentlicht\s*heute/);
    await cleanup();
  });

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
    for (const text of ["Ausbildung", "Praktikum", "Vollzeit", "Teilzeit", "Remote", "+10 km"])
      choice(text).click();
    choice("Ohne Studium möglich").click();
    choice("Nur mit Gehaltsangabe").click();
    input("#location", "Tübingen");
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

  await t.test("Alle Filter adds places with radii, words and employers", async () => {
    await setup("/?locations=Ulm");
    const searches = () => requests.filter((item) => item.url.pathname === "/web/search");
    const add = (legend) =>
      [...window.document.querySelectorAll("#filter-sheet fieldset")]
        .find((node) => node.querySelector("legend")?.textContent.trim() === legend)
        .querySelector(".add-row")
        .click();
    find("#filters-open").click();
    await runtime.tick();
    assert.equal(find(".more-filters").open, true, "opens when the URL already has one");
    add("Weitere Orte");
    add("Darf nicht enthalten");
    add("Unternehmen ausblenden");
    await runtime.tick();
    input("#locations-1", "Tübingen");
    const radius = find("#locations-radius-1");
    radius.value = "50";
    radius.dispatchEvent(new window.Event("change", { bubbles: true }));
    input("#excluded_text-0", "Vertrieb");
    input("#excluded_companies-0", "Acme GmbH");
    await runtime.tick();
    find("#filter-sheet footer button").click();
    await waitFor(() => searches().length === 2);
    const params = searches().at(-1).url.searchParams;
    assert.deepEqual(params.getAll("locations"), ["Ulm", "Tübingen"]);
    assert.deepEqual(params.getAll("location_radii"), ["25", "50"]);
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
    "the footer stays reachable until Mehr laden is clicked; appended jobs open locally",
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
        await setup("/", { more: true });
        await runtime.tick();
      } finally {
        if (original) window.IntersectionObserver = original;
        else delete window.IntersectionObserver;
      }
      const searches = () => requests.filter((item) => item.url.pathname === "/web/search");
      assert.match(find(".list-foot").textContent.replace(/\s+/g, " "), /2 von 4 angezeigt/);
      assert.equal(searches().length, 1);
      find('a.skip[href="#seitenuebersicht"]');
      find('#seitenuebersicht a[href="/info/impressum"]');
      find('#seitenuebersicht a[href="/info/datenschutz"]');
      button("Mehr laden").click();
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
    assert.equal(find("#location").value, "70173");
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
    find(".job-actions a[href*='similar_to']").click();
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

  await t.test("free text never requests suggestions or becomes an employer filter", async () => {
    await setup();
    const query = "Computer reparieren ohne Studium";
    find("#q").focus();
    input("#q", query);
    await delay(250);
    assert.equal(
      requests.some(({ url }) => url.pathname === "/web/suggest"),
      false,
    );
    assert.equal(window.document.querySelector("#search-form .suggest-list"), null);
    find('#search-form button[type="submit"]').click();
    await waitFor(() => requests.some(({ url }) => url.searchParams.get("q") === query));
    const search = requests.at(-1).url;
    assert.equal(search.pathname, "/web/search");
    assert.equal(search.searchParams.has("companies"), false);
    assert.equal(find("#q").value, query);
    await cleanup();
  });

  await t.test("only explicit employer fields suggest companies", async () => {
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

  await t.test("saved jobs and task rejections sort, other rejections hide locally", async () => {
    await setup();
    assert.equal(window.document.querySelector(".sort-menu"), null);
    button("Stelle merken: Ausbildung Netzwerke").click();
    await runtime.tick();
    assert.match(find(".toast").textContent, /Gemerkt\. Ähnliche Stellen rücken/);
    assert.match(find(".sort-menu summary").textContent, /Für dich sortiert, 1/);
    assert.equal(requests.length, 2);
    find("#q").form.requestSubmit();
    await waitFor(() => requests.length === 3 && window.document.querySelector(".job-card"));
    let request = requests.at(-1);
    assert.equal(request.url.pathname, "/web/personalized");
    assert.equal(request.init.method, "POST");
    assert.deepEqual(JSON.parse(request.init.body), { [ids[0]]: 1 });

    button("Passt nicht").click();
    await runtime.tick();
    button("Entfernung").click();
    await runtime.tick();
    assert.equal(window.document.querySelector("#job-" + ids[0]), null);
    assert.match(find(".toast").textContent, /Ausgeblendet wegen Entfernung/);
    find(".toast button").click();
    await runtime.tick();
    assert.ok(find("#job-" + ids[0]));

    button("Passt nicht").click();
    await runtime.tick();
    button("Aufgaben").click();
    await runtime.tick();
    assert.match(find(".rejected").textContent, /Als unpassend markiert: Aufgaben/);
    assert.ok(find("#job-" + ids[0]));
    find("#q").form.requestSubmit();
    await waitFor(() => requests.length === 4 && window.document.querySelector(".job-card"));
    request = requests.at(-1);
    assert.deepEqual(JSON.parse(request.init.body), { [ids[0]]: -1 });

    find(".sort-menu summary").click();
    await runtime.tick();
    find(".sort-popover .switch").click();
    await waitFor(() => requests.length === 5 && window.document.querySelector(".job-card"));
    assert.equal(requests.at(-1).url.pathname, "/web/search");
    assert.match(find(".sort-menu summary").textContent, /Neutral sortiert/);
    button("Alle „Passt nicht“ löschen").click();
    await runtime.tick();
    assert.equal(window.document.querySelector(".rejected"), null);
  });

  await t.test("rows show the logo, else the initial, and none for several employers", async () => {
    await setup("/?q=Logo");
    const row = find("#job-" + ids[0]);
    const image = row.querySelector(".logo img");
    assert.equal(image.getAttribute("src"), "/logos/abc");
    assert.equal(image.getAttribute("alt"), ""); // the name stands beside it
    assert.ok(find(".preview-pane .company .logo img"));
    image.dispatchEvent(new window.Event("error"));
    await runtime.tick();
    assert.equal(row.querySelector(".logo").textContent.trim(), "B");
    const group = find(".group-toggle .logo");
    assert.equal(group.textContent.trim(), "");
    assert.ok(group.querySelector(".icon"));
  });
  await t.test("title variants stay visible and select their own vacancy", async () => {
    await setup("/?q=Training");
    const toggle = find(".group-toggle");
    assert.equal(toggle.querySelector(".job-title").textContent, "AI Trainers Network");
    assert.match(toggle.textContent, /Georgian, Traditional Chinese \(Taiwan\), German/);
    toggle.click();
    await runtime.tick();
    const row = find("#job-" + ids[2]);
    const main = row.querySelector(".job-main");
    assert.equal(main.querySelector(".sr-only").nextSibling.textContent, "Traditional Chinese (Taiwan)");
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
    const search = find('.group-search input');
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

  await t.test("mobile group members open their own detail page", async () => {
    await setup("/?q=Gruppe", { small: true });
    find(".group-toggle").click();
    await runtime.tick();
    assert.equal(find("#job-" + ids[2]).pathname, "/jobs/" + ids[2]);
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
      await setup("/", { small: true });
      const detail = find(".job-row");
      assert.equal(new URL(detail.href).pathname, `/jobs/${ids[0]}`);
      detail.click();
      await waitFor(() => window.document.querySelector(".route-error"));
      assert.equal(window.location.pathname, `/jobs/${ids[0]}`);
      assert.match(find(".route-error").textContent, /Stelle nicht gefunden/);
      assert.equal(window.document.querySelector(".job-card"), null);
      assert.ok(button("Erneut versuchen"));
      await cleanup();
    },
  );
});
