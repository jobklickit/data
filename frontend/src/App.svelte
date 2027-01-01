<script lang="ts">
  import { findVacancy } from "./lib/jobGroups";
  import { SvelteSet } from "svelte/reactivity";
  import { onMount, tick } from "svelte";
  import type {
    Config,
    Filters as SearchFilters,
    IndexSummary,
    JobDetailView,
    SearchView,
    StatsView,
  } from "./lib/types";
  import {
    getActiveFilters,
    getConfig,
    getJob,
    getSearch,
    getStats,
    getSummary,
    RequestError,
  } from "./lib/api";
  import {
    ALL_JOBS,
    cloneFilters,
    compactParams,
    defaultFilters,
    isStart,
    parseFilters,
    searchURL,
    serializeFilters,
  } from "./lib/filters";
  import { preferences, readPreferences, votes, type Votes } from "./lib/preferences.svelte";
  import { bookmarks, initializeBookmarks } from "./lib/bookmarks.svelte";
  import { jobklickApp } from "./lib/jobklick";
  import { radiusLabel, writePlaces } from "./lib/places";
  import type { Suggestion } from "./lib/suggest";
  import { registerWebMCP, type WebMCPState } from "./lib/webmcp";
  import FilterSheet from "./components/FilterSheet.svelte";
  import EmployerMailPage from "./components/EmployerMailPage.svelte";
  import QueryForm from "./components/QueryForm.svelte";
  import Results from "./components/Results.svelte";
  import JobPreview from "./components/JobPreview.svelte";
  import StartPage from "./components/StartPage.svelte";
  import StatsPage from "./components/StatsPage.svelte";
  import BookmarksPage from "./components/BookmarksPage.svelte";
  import InfoPage from "./components/InfoPage.svelte";
  import DocsPage from "./components/DocsPage.svelte";
  import Icon from "./components/Icon.svelte";

  let appliedVotes: Votes = {};
  $effect(() => {
    if (!preferences.notice) return;
    const timer = setTimeout(() => (preferences.notice = null), 6000);
    return () => clearTimeout(timer);
  });
  const expanded = new SvelteSet<string>();
  let config = $state<Config | null>(null);
  let view = $state<SearchView | null>(null);
  let activeFilters = $state<SearchView["active_filters"]>([]); // also while a search runs
  let jobDetail = $state<JobDetailView | null>(null);
  let stats = $state<StatsView | null>(null);
  let summary = $state<IndexSummary | null>(null);
  let draft = $state<SearchFilters>(cloneFilters(defaultFilters));
  let currentURL = $state(new URL(window.location.href));
  let loading = $state(true);
  let error = $state("");
  let sheetOpen = $state(false);
  let small = $state(false);
  let loadingMore = $state(false);
  let moreError = $state("");
  let controller: AbortController | undefined;
  let sequence = 0;
  let disposed = false;
  let browserTools = $state<WebMCPState>("unsupported");
  let cleanupBrowserTools = () => {};
  let theme = $state(
    document.documentElement.dataset.theme ||
      (window.matchMedia?.("(prefers-color-scheme: dark)").matches ? "dark" : "light"),
  );
  const path = $derived(currentURL.pathname);
  const start = $derived(path === "/" && isStart(currentURL.searchParams));
  const number = (value: number) => value.toLocaleString("de-DE");
  // Draft and applied search without text, page and sort: what the filter sheet changes.
  const sheetKey = (filters: SearchFilters) => {
    const params = serializeFilters({ ...filters, q: "", page: 1 });
    params.delete("sort");
    return params.toString();
  };
  const sheetApplied = $derived(view !== null && sheetKey(draft) === sheetKey(view.filters));
  // "Anmelden" carries the current search into the app.
  const ctaHref = $derived.by(() => {
    if (path !== "/" || !view || (!view.filters.q && !view.active_filters.length))
      return jobklickApp + "/";
    const params = serializeFilters(view.filters);
    params.delete("page");
    return `${jobklickApp}/entdecken?suche=${encodeURIComponent(params.toString())}`;
  });
  // The server's chip labels separate with middots; the design doesn't.
  const chipLabel = (label: string) =>
    label.replace(/ · (\d+) km$/, (_, km) => " " + radiusLabel(Number(km))).replaceAll(" · ", ", ");
  const anyCountry = $derived(view?.filters.countries.includes("ANY") ?? false);
  const countLine = $derived(
    [
      summary ? `von ${number(anyCountry ? summary.open_jobs : summary.default_country_jobs)}` : "",
      anyCountry ? "" : "in Deutschland, Österreich und der Schweiz",
    ]
      .filter(Boolean)
      .join(" "),
  );
  // From the address, not the view: the sort control keeps its focus while a search runs.
  const applied = $derived(parseFilters(currentURL.search, config?.defaults));
  // The API knows more orders; one that a link asks for is listed too.
  const sorts = $derived(
    config?.sort_options.filter(({ value }) =>
      ["relevance", "newest", applied.sort].includes(value),
    ) ?? [],
  );
  const title = $derived(
    path === "/statistik"
      ? "Statistik"
      : path === "/merkliste"
        ? "Merkliste"
        : path === "/api"
          ? "API"
          : path === "/vorschlagen"
            ? "Arbeitgeber vorschlagen"
            : path === "/entfernen"
              ? "Arbeitgeber entfernen"
              : path.startsWith("/jobs/")
                ? jobDetail?.job.title || "Stellenvorschau"
                : path === "/info"
                  ? "Über das Projekt"
                  : "",
  );
  const mainClass = $derived(
    start
      ? "start-page"
      : path === "/"
        ? "pw search-page"
        : path === "/statistik"
          ? "pw content-page stats-page"
          : path === "/merkliste"
            ? "pw content-page bookmarks-page"
            : path.startsWith("/jobs/")
              ? "pw content-page job-detail-page"
              : "pw content-page prose",
  );

  function knownPath(value: string) {
    return (
      value === "/" ||
      value === "/statistik" ||
      value === "/merkliste" ||
      value === "/api" ||
      value === "/vorschlagen" ||
      value === "/entfernen" ||
      value === "/info" ||
      /^\/jobs\/[0-9a-f-]+$/i.test(value)
    );
  }
  async function load(url: URL, push: boolean) {
    if (!config) return;
    const toStart = url.pathname === "/" && isStart(url.searchParams);
    if (url.pathname === "/" || url.pathname.startsWith("/jobs/")) {
      url.search =
        compactParams(url.searchParams, config.defaults).toString() ||
        (url.pathname === "/" && !toStart ? ALL_JOBS : "");
      if (!push && url.href !== window.location.href)
        window.history.replaceState(window.history.state, "", url.pathname + url.search + url.hash);
    }
    const parsed = parseFilters(url.search, config.defaults);
    const selected = url.searchParams.get("selected");
    const preserveSelection =
      url.pathname === "/" &&
      !toStart &&
      path === "/" &&
      view !== null &&
      // Neither choosing a job nor going back re-sorts the list under the reader.
      (((selected || !push) && preferences.enabled) ||
        JSON.stringify(appliedVotes) === JSON.stringify(votes())) &&
      (parsed.page === view.filters.page || (selected && findVacancy(view.results, selected))) &&
      serializeFilters({ ...view.filters, page: parsed.page }).toString() ===
        serializeFilters(parsed).toString();
    controller?.abort();
    if (preserveSelection && view) {
      // Same search, different row: every result is already here, so no request is needed.
      ++sequence;
      if (push && url.href !== window.location.href)
        window.history.pushState(null, "", url.pathname + url.search + url.hash);
      currentURL = url;
      loading = false;
      error = "";
      view = {
        ...view,
        selected_job: findVacancy(view.results, selected) || view.results[0] || null,
      };
      return;
    }
    controller = new AbortController();
    const request = ++sequence;
    loading = true;
    error = "";
    moreError = "";
    sheetOpen = false;
    if (push && url.href !== window.location.href)
      window.history.pushState(null, "", url.pathname + url.search + url.hash);
    currentURL = url;
    if (!preserveSelection) draft = cloneFilters(parsed);
    const draftAtRequest = serializeFilters($state.snapshot(draft)).toString();
    if (url.pathname !== "/") view = null;
    if (url.pathname !== "/" || toStart) activeFilters = [];
    if (!url.pathname.startsWith("/jobs/")) jobDetail = null;
    if (url.pathname !== "/statistik") stats = null;
    try {
      if (toStart) {
        view = null;
        // Only for the number in the footer, which reads fine without one.
        if (!summary)
          getSummary(controller.signal).then(
            (next) => (summary ??= next),
            () => {},
          );
      } else if (url.pathname === "/") {
        view = null;
        // The search brings them too, but takes longer or may fail.
        if (compactParams(new URLSearchParams(sheetKey(parsed))).toString())
          void getActiveFilters(parsed, controller.signal)
            .catch(() => [])
            .then((next) => {
              if (request === sequence && !view) activeFilters = next;
            });
        else activeFilters = [];
        appliedVotes = votes();
        const next = await getSearch(parsed, selected, controller.signal, appliedVotes);
        if (disposed || request !== sequence) return;
        view = next;
        activeFilters = next.active_filters;
        if (next.index_summary) summary = next.index_summary;
        if (
          !preserveSelection &&
          serializeFilters($state.snapshot(draft)).toString() === draftAtRequest
        )
          draft = cloneFilters(next.filters);
      } else if (url.pathname.startsWith("/jobs/")) {
        const next = await getJob(
          decodeURIComponent(url.pathname.slice(6)),
          parsed,
          controller.signal,
        );
        if (disposed || request !== sequence) return;
        jobDetail = next;
      } else if (url.pathname === "/statistik") {
        const next = await getStats(url.search, controller.signal);
        if (disposed || request !== sequence) return;
        stats = next;
        summary = next.summary;
      } else if (
        url.pathname !== "/merkliste" &&
        url.pathname !== "/api" &&
        url.pathname !== "/vorschlagen" &&
        url.pathname !== "/entfernen" &&
        url.pathname !== "/info"
      ) {
        error = "Diese Seite wurde nicht gefunden.";
      }
      if (disposed || request !== sequence) return;
      loading = false;
      await tick();
      if (request !== sequence) return;
      if (push && !preserveSelection && !url.hash) window.scrollTo?.(0, 0);
      if (url.hash)
        document
          .getElementById(url.hash.slice(1))
          ?.scrollIntoView(
            path === "/info" || (path === "/statistik" && !push)
              ? {}
              : { block: "nearest", inline: "nearest" },
          );
    } catch (failure) {
      if (disposed || request !== sequence || controller.signal.aborted) return;
      stats = null; // its table would answer an older filter, below an error out of view
      error = failure instanceof Error ? failure.message : "Die Seite konnte nicht geladen werden.";
      if (failure instanceof RequestError && failure.retryAfter)
        error += ` Bitte in ${failure.retryAfter} Sekunden erneut versuchen.`;
      loading = false;
    }
  }
  // The next page of the same search, appended to the list; a newer search drops it.
  async function loadMore() {
    if (!view?.has_more || loadingMore) return;
    const base = view;
    const generation = appliedVotes;
    const key = serializeFilters(base.filters).toString();
    const current = () =>
      appliedVotes === generation &&
      view !== null &&
      serializeFilters(view.filters).toString() === key &&
      view.page === base.page;
    loadingMore = true;
    moreError = "";
    try {
      const next = await getSearch(
        { ...base.filters, page: base.page + 1 },
        undefined,
        undefined,
        generation,
      );
      if (disposed || !current() || !view) return;
      const seen = new Set(view.results.map((job) => job.id));
      view = {
        ...view,
        results: [...view.results, ...next.results.filter((job) => !seen.has(job.id))],
        page: next.page,
        has_more: next.has_more,
      };
    } catch (failure) {
      if (!disposed && current())
        moreError =
          failure instanceof Error
            ? failure.message
            : "Weitere Stellen konnten nicht geladen werden.";
    } finally {
      loadingMore = false;
    }
  }
  async function closeSheet() {
    // Unapplied sheet changes are dropped; typed search text stays.
    if (view && !sheetApplied) {
      const query = draft.q;
      draft = cloneFilters(view.filters);
      draft.q = query;
    }
    sheetOpen = false;
    await tick();
    document.getElementById("filters-open")?.focus();
  }
  function toggleTheme() {
    theme = theme === "dark" ? "light" : "dark";
    document.documentElement.dataset.theme = theme;
    try {
      localStorage.setItem("jobsearch.theme", theme);
    } catch {
      /* preference lasts for this page only */
    }
  }
  function navigate(value: string, replace = false) {
    const url = new URL(value, window.location.href);
    if (url.origin !== window.location.origin || !knownPath(url.pathname)) {
      window.location.assign(url.href);
      return;
    }
    void load(url, !replace);
  }
  async function bootstrap() {
    loading = true;
    error = "";
    try {
      const next = await getConfig();
      if (disposed) return;
      config = next;
      cleanupBrowserTools();
      cleanupBrowserTools = registerWebMCP(next, {
        onState: (state) => {
          if (!disposed) browserTools = state;
        },
      });
      await load(new URL(window.location.href), false);
    } catch (failure) {
      if (disposed) return;
      error =
        failure instanceof Error ? failure.message : "Die Anwendung konnte nicht geladen werden.";
      loading = false;
    }
  }
  // A suggestion chosen in the search box: a title is the search text, an employer or a place
  // the filter of that kind, in place of an earlier one.
  function pick({ kind, value, q }: Suggestion) {
    draft.q = q ?? "";
    if (kind === "company") draft.companies = [value];
    if (kind === "place")
      writePlaces(draft, [{ name: value, km: draft.radius_km }], draft.radius_km);
    if (start && kind !== "title") return; // a chip there, like its other filters
    apply();
  }
  function apply() {
    const next = cloneFilters($state.snapshot(draft));
    next.page = 1;
    if (next.q.trim()) next.similar_to = null;
    sheetOpen = false; // an unchanged search keeps its results and wouldn't close the sheet
    navigate(searchURL(next));
  }
  function reset() {
    if (config) {
      const query = draft.q;
      draft = cloneFilters(config.defaults);
      draft.q = query;
    }
  }
  function rootClick(event: MouseEvent) {
    if (!(event.target instanceof Element)) return;
    if (
      event.defaultPrevented ||
      event.button ||
      event.ctrlKey ||
      event.metaKey ||
      event.shiftKey ||
      event.altKey
    )
      return;
    const anchor = event.target.closest<HTMLAnchorElement>("a[href]");
    if (
      !anchor ||
      anchor.hasAttribute("download") ||
      (anchor.target && anchor.target !== "_self") ||
      anchor.getAttribute("href")?.startsWith("#")
    )
      return;
    const url = new URL(anchor.href);
    if (url.origin !== window.location.origin || !knownPath(url.pathname)) return;
    event.preventDefault();
    navigate(url.href);
  }
  onMount(() => {
    disposed = false;
    readPreferences();
    const cleanupBookmarks = initializeBookmarks();
    function syncPreferences(event: StorageEvent) {
      if (event.key !== null && event.key !== "jobsearch.preferences.v1") return;
      readPreferences();
      if (!preferences.enabled && Object.keys(appliedVotes).length && path === "/")
        void load(new URL(window.location.href), false);
    }
    window.addEventListener("storage", syncPreferences);
    // Below 900px the selected job lies over the list, see Results.svelte.
    const smallMedia = window.matchMedia("(max-width: 900px)");
    const resize = () => {
      small = smallMedia.matches;
    };
    const pop = () => {
      void load(new URL(window.location.href), false);
    };
    resize();
    smallMedia.addEventListener("change", resize);
    window.addEventListener("click", rootClick);
    window.addEventListener("popstate", pop);
    void bootstrap();
    return () => {
      disposed = true;
      controller?.abort();
      cleanupBookmarks();
      window.removeEventListener("storage", syncPreferences);
      cleanupBrowserTools();
      smallMedia.removeEventListener("change", resize);
      window.removeEventListener("click", rootClick);
      window.removeEventListener("popstate", pop);
    };
  });
</script>

<svelte:head
  ><title>{title ? `${title} – Offene Jobsuche` : "Offene Jobsuche – jobklick.it"}</title
  ></svelte:head
>
<a class="skip" href="#inhalt">Zum Inhalt</a>
<a class="skip" href="#seitenuebersicht">Zur Seitenübersicht</a>
<div class="app-shell" class:start>
  <header class="site-header" class:pw={!start}>
    {#if !start}<a class="brand" href="/">jobklick.it</a>{/if}
    <nav class="site-nav" aria-label="Hauptnavigation">
      <a class="nav-secondary" href="/info" aria-current={path === "/info" ? "page" : undefined}
        >Über das Projekt</a
      ><a class="nav-secondary" href="/api" aria-current={path === "/api" ? "page" : undefined}
        >API</a
      ><a
        class="nav-bookmarks"
        href="/merkliste"
        aria-current={path === "/merkliste" ? "page" : undefined}
        ><Icon name="bookmark" /><span class="label">Merkliste</span
        >{#if bookmarks.items.length}<span class="count" aria-label="Gemerkte Stellen"
            >{bookmarks.items.length}</span
          >{/if}</a
      ><a class="btn" href={ctaHref}>Anmelden</a>
    </nav>
  </header>
  <main id="inhalt" tabindex="-1" class={mainClass} aria-busy={loading}>
    {#if error}<div class="route-error" role="alert">
        <p>{error}</p>
        <button
          class="btn btn-sm"
          type="button"
          onclick={() => (config ? load(new URL(window.location.href), false) : bootstrap())}
          >Erneut versuchen</button
        >
      </div>{/if}
    {#if config}
      {#if start}<StartPage
          bind:filters={draft}
          {config}
          {small}
          onSearch={apply}
          onPick={pick}
          onReset={reset}
        />
      {:else if path === "/"}
        <div class="search-intro">
          <h1>Was möchtest du machen?</h1>
        </div>
        <QueryForm bind:query={draft.q} onSearch={apply} onPick={pick} />
        <ul class="filter-bar" aria-label="Aktive Filter">
          {#each activeFilters as active (active.label + active.url)}<li>
              <a
                class="chip"
                href={active.url}
                aria-label={`Filter ${chipLabel(active.label)} entfernen`}
                >{chipLabel(active.label)}<Icon name="x" /></a
              >
            </li>{/each}
          <li>
            <button
              id="filters-open"
              class="chip chip-ink"
              type="button"
              aria-haspopup="dialog"
              aria-expanded={sheetOpen}
              onclick={() => (sheetOpen = true)}><Icon name="sliders" />Filter</button
            >
          </li>
          <li class="spacer" aria-hidden="true"></li>
          {#if view}<li class="small result-count" role="status">
              <strong>{number(view.candidate_count)} Stellen</strong>
              <span class="wide">{countLine}</span>
            </li>{/if}
          <li class="small sort">
            {#if applied.q.trim() || applied.similar_to}
              <label for="sort">Sortieren</label>
              <span
                ><select
                  id="sort"
                  class="chip"
                  value={draft.sort}
                  onchange={(event) => {
                    draft.sort = event.currentTarget.value;
                    apply();
                  }}
                  >{#each sorts as option (option.value)}<option value={option.value}
                      >{option.label}</option
                    >{/each}</select
                ><Icon name="down" /></span
              >
            {:else if ["relevance", "newest"].includes(applied.sort)}Neueste zuerst{/if}
          </li>
        </ul>
        {#if view && draft.q === view.filters.q}
          {#each [{ label: "Suche erweitern", terms: view.related_skills }, { label: "Verwandte Berufsbezeichnungen", terms: view.related_titles }] as section}
            {#if section.terms?.length}
              <nav class="skill-suggestions" aria-label={section.label}>
                <span>{section.label}</span>
                {#each section.terms as skill (skill.term)}
                  {@const term = skill.term.includes(" ") ? `"${skill.term}"` : skill.term}
                  {@const evidence = `Gemeinsam genannt in ${number(skill.jobs)} Stellen bei ${number(skill.employers)} Arbeitgebern im gesamten Index`}
                  <a
                    class="chip"
                    title={evidence}
                    aria-label={`Suche um „${skill.term}“ erweitern. ${evidence}`}
                    href={searchURL(view.filters, {
                      q: `${view.filters.q.trim()} oder ${term}`,
                      page: 1,
                      similar_to: null,
                    })}
                  >
                    <Icon name="plus" />{skill.term}
                  </a>
                {/each}
              </nav>
            {/if}
          {/each}
        {/if}
        <!-- With a hash ("Zurück zur Suche" on a job's own page) the list only scrolls to the job. -->
        {#if view}<Results
            {view}
            {expanded}
            selected={currentURL.searchParams.get("selected")}
            onNavigate={navigate}
            onMore={loadMore}
            {loadingMore}
            {moreError}
            {small}
            sheet={small &&
              view.selected_job?.id === currentURL.searchParams.get("selected") &&
              !currentURL.hash}
          />{:else}<p class="placeholder" role="status">
            {loading ? "Stellen werden gesucht …" : "Passe deine Suche an und versuche es erneut."}
          </p>{/if}
        <FilterSheet
          bind:filters={draft}
          {config}
          open={sheetOpen}
          applyLabel={sheetApplied && view
            ? `${number(view.candidate_count)} Stellen anzeigen`
            : "Stellen anzeigen"}
          onApply={apply}
          onClose={() => void closeSheet()}
          onReset={reset}
        />
      {:else if path === "/statistik" && stats}<div class="card">
          <StatsPage view={stats} params={currentURL.searchParams} onNavigate={navigate} />
        </div>
      {:else if path === "/merkliste"}<div class="card"><BookmarksPage /></div>
      {:else if path === "/api"}<div class="card"><DocsPage webMCPState={browserTools} /></div>
      {:else if path === "/vorschlagen"}<div class="card"><EmployerMailPage /></div>
      {:else if path === "/entfernen"}<div class="card"><EmployerMailPage remove /></div>
      {:else if path.startsWith("/jobs/") && jobDetail}<p class="job-detail-back">
          <a class="btn btn-quiet" id="back-to-search" href={jobDetail.back_url}
            ><Icon name="arrow-left" />Zurück zur Suche</a
          >
        </p>
        <JobPreview
          job={jobDetail.job}
          filters={parseFilters(currentURL.search, config.defaults)}
          standalone
        />
      {:else if path === "/info"}<div class="card"><InfoPage pages={config.info_pages} /></div>
      {:else if loading}<p class="placeholder" role="status">Seite wird geladen …</p>{/if}
    {:else if loading}<p class="placeholder" role="status">Anwendung wird geladen …</p>{/if}
  </main>
  {#if preferences.notice}<div class="toast" role="status">
      <span>{preferences.notice.text}</span>
      {#if preferences.notice.undo}<button
          type="button"
          class="link-button"
          onclick={() => {
            preferences.notice?.undo?.();
            preferences.notice = null;
          }}>Rückgängig</button
        >{/if}
    </div>{/if}
  <footer class="site-footer" class:pw={!start} id="seitenuebersicht" tabindex="-1">
    {#if start}<p>
        {summary ? `${number(summary.default_country_jobs)} offene` : "Offene"} Stellen in Deutschland,
        Österreich und der Schweiz
      </p>
      <nav aria-label="Seitenübersicht">
        <a href={`${jobklickApp}/funktionen`}>Mit Konto</a><a href="/info#datenschutz"
          >Datenschutz</a
        ><a href="/info#impressum">Impressum</a><a href="/vorschlagen">Für Arbeitgeber</a>
      </nav>
    {:else}<nav aria-label="Seitenübersicht">
        <a href={`${jobklickApp}/funktionen`}>Mit Konto</a><a href="/info">Über das Projekt</a><a
          href="/statistik">Statistik</a
        ><a href="/api">API</a><a href="/docs/">Hilfe</a><a href="/vorschlagen"
          >Arbeitgeber vorschlagen</a
        ><a href="/entfernen">Arbeitgeber entfernen</a><a href="/info#impressum">Impressum</a><a
          href="/info#datenschutz">Datenschutz</a
        >
      </nav>
      <p>
        Orte und PLZ: <a href="https://www.geonames.org/" rel="noopener noreferrer">GeoNames</a> (CC BY
        4.0)
      </p>{/if}
    <button
      class="btn btn-sm btn-quiet btn-icon theme-toggle"
      type="button"
      onclick={toggleTheme}
      aria-label="Dunkles Design an/aus"
      aria-pressed={theme === "dark"}
      title="Hell/Dunkel"
      ><!-- The current design, as on jobklick.it: sun in light, moon in dark. --><Icon
        name={theme === "dark" ? "moon" : "sun"}
        strokeWidth={2.25}
      /></button
    >
  </footer>
</div>

{#if bookmarks.warning && path !== "/merkliste"}<p class="bookmark-message" role="status">
    {bookmarks.warning}
  </p>{/if}
