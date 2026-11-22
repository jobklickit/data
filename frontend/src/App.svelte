<script lang="ts">
  import { onMount, tick } from "svelte";
  import type {
    Config,
    Filters as SearchFilters,
    IndexSummary,
    JobDetailView,
    SearchView,
    StatsView,
  } from "./lib/types";
  import { getConfig, getJob, getSearch, getStats, mapQuery, RequestError } from "./lib/api";
  import {
    cloneFilters,
    defaultFilters,
    parseFilters,
    searchURL,
    serializeFilters,
  } from "./lib/filters";
  import { bookmarks, initializeBookmarks } from "./lib/bookmarks.svelte";
  import { loadSaved, saved } from "./lib/savedSearches.svelte";
  import { registerWebMCP, type WebMCPState } from "./lib/webmcp";
  import Filters from "./components/Filters.svelte";
  import EmployerMailPage from "./components/EmployerMailPage.svelte";
  import QueryForm from "./components/QueryForm.svelte";
  import Results from "./components/Results.svelte";
  import JobPreview from "./components/JobPreview.svelte";
  import StatsPage from "./components/StatsPage.svelte";
  import BookmarksPage from "./components/BookmarksPage.svelte";
  import InfoPage from "./components/InfoPage.svelte";
  import DocsPage from "./components/DocsPage.svelte";
  import Icon from "./components/Icon.svelte";

  let config = $state<Config | null>(null);
  let view = $state<SearchView | null>(null);
  let mapPoints = $state(""); // query of /web/map for the search in `view`
  let jobDetail = $state<JobDetailView | null>(null);
  let stats = $state<StatsView | null>(null);
  let summary = $state<IndexSummary | null>(null);
  let combineNotice = $state("");
  let draft = $state<SearchFilters>(cloneFilters(defaultFilters));
  let currentURL = $state(new URL(window.location.href));
  let loading = $state(true);
  let error = $state("");
  let expanded = $state(false);
  let compact = $state(false);
  let small = $state(false);
  let tableViewport = $state<HTMLElement>();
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
  const infoSlug = $derived(path.startsWith("/info/") ? path.slice(6) : "");
  const infoPage = $derived(config?.info_pages[infoSlug]);
  const title = $derived(
    path === "/statistik"
      ? "Statistik"
      : path === "/merkliste"
        ? "Merkliste"
        : path === "/docs"
          ? "API"
          : path === "/vorschlagen"
            ? "Arbeitgeber vorschlagen"
            : path === "/entfernen"
              ? "Arbeitgeber entfernen"
              : path.startsWith("/jobs/")
                ? jobDetail?.job.title || "Stellenvorschau"
                : infoPage?.title || "jobklick.it DB",
  );
  const mainClass = $derived(
    path === "/"
      ? "search-page"
      : path === "/statistik"
        ? "content-page stats-page"
        : path === "/merkliste"
          ? "content-page bookmarks-page"
          : path.startsWith("/jobs/")
            ? "content-page job-detail-page"
            : "content-page prose",
  );

  function knownPath(value: string) {
    return (
      value === "/" ||
      value === "/statistik" ||
      value === "/merkliste" ||
      value === "/docs" ||
      value === "/vorschlagen" ||
      value === "/entfernen" ||
      /^\/jobs\/[0-9a-f-]+$/i.test(value) ||
      /^\/info\/[a-z]+$/.test(value)
    );
  }
  async function load(url: URL, push: boolean) {
    if (!config) return;
    const parsed = parseFilters(url.search, config.defaults);
    const preserveSelection =
      url.pathname === "/" &&
      path === "/" &&
      view !== null &&
      serializeFilters(view.filters).toString() === serializeFilters(parsed).toString();
    const savedScroll =
      preserveSelection && tableViewport
        ? { top: tableViewport.scrollTop, left: tableViewport.scrollLeft }
        : null;
    controller?.abort();
    if (preserveSelection && view) {
      // Same search, different row: every result is already here, so no request is needed.
      ++sequence;
      if (push && url.href !== window.location.href)
        window.history.pushState(null, "", url.pathname + url.search + url.hash);
      currentURL = url;
      loading = false;
      error = "";
      const id = url.searchParams.get("selected");
      view = {
        ...view,
        selected_job: view.results.find((job) => job.id === id) || view.results[0] || null,
      };
      return;
    }
    controller = new AbortController();
    const request = ++sequence;
    loading = true;
    error = "";
    expanded = false;
    if (push && url.href !== window.location.href)
      window.history.pushState(null, "", url.pathname + url.search + url.hash);
    currentURL = url;
    if (!preserveSelection) draft = cloneFilters(parsed);
    const draftAtRequest = serializeFilters($state.snapshot(draft)).toString();
    if (url.pathname !== "/") view = null;
    if (!url.pathname.startsWith("/jobs/")) jobDetail = null;
    if (url.pathname !== "/statistik") stats = null;
    try {
      if (url.pathname === "/") {
        if (!preserveSelection) view = null;
        // @-references name saved searches of this browser; one that's gone is dropped visibly.
        const known = parsed.s.filter((name) => saved.items.some((item) => item.name === name));
        const missing = parsed.s.filter((name) => !known.includes(name));
        combineNotice = missing.length
          ? `Gespeicherte Suche nicht gefunden: ${missing.join(", ")}`
          : "";
        parsed.s = known;
        const combine = known.map((name) => saved.items.find((item) => item.name === name)!.query);
        const next = await getSearch(
          parsed,
          url.searchParams.get("selected"),
          controller.signal,
          combine,
        );
        if (disposed || request !== sequence) return;
        view = next;
        mapPoints = mapQuery(parsed, combine);
        if (next.error && compact) expanded = true;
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
        const next = await getStats(controller.signal);
        if (disposed || request !== sequence) return;
        stats = next;
        summary = next.summary;
      } else if (
        url.pathname !== "/merkliste" &&
        url.pathname !== "/docs" &&
        url.pathname !== "/vorschlagen" &&
        url.pathname !== "/entfernen" &&
        !config.info_pages[url.pathname.slice(6)]
      ) {
        error = "Diese Seite wurde nicht gefunden.";
      }
      if (disposed || request !== sequence) return;
      loading = false;
      await tick();
      if (request !== sequence) return;
      if (tableViewport && url.pathname === "/") {
        tableViewport.scrollTop = savedScroll?.top || 0;
        tableViewport.scrollLeft = savedScroll?.left || 0;
      }
      if (push && !preserveSelection && !url.hash) window.scrollTo?.(0, 0);
      if (url.hash.startsWith("#job-"))
        document
          .getElementById(decodeURIComponent(url.hash.slice(1)))
          ?.scrollIntoView({ block: "nearest", inline: "nearest" });
    } catch (failure) {
      if (disposed || request !== sequence || controller.signal.aborted) return;
      error = failure instanceof Error ? failure.message : "Die Seite konnte nicht geladen werden.";
      if (failure instanceof RequestError && failure.retryAfter)
        error += ` Bitte in ${failure.retryAfter} Sekunden erneut versuchen.`;
      if (
        failure instanceof RequestError &&
        failure.status === 422 &&
        url.pathname === "/" &&
        compact
      )
        expanded = true;
      loading = false;
    }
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
  function navigate(value: string) {
    const url = new URL(value, window.location.href);
    if (url.origin !== window.location.origin || !knownPath(url.pathname)) {
      window.location.assign(url.href);
      return;
    }
    void load(url, true);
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
  // An employer picked in the search box: the same filter as "Nur diese Unternehmen".
  function addCompany(name: string) {
    const known = draft.companies.some(
      (c) => c.toLocaleLowerCase("de") === name.toLocaleLowerCase("de"),
    );
    if (!known) draft.companies = [...draft.companies, name];
    apply();
  }
  function apply() {
    const next = cloneFilters($state.snapshot(draft));
    next.page = 1;
    navigate(searchURL(next));
  }
  function reset() {
    if (config) {
      const query = draft.q;
      draft = cloneFilters(config.defaults);
      draft.q = query;
      apply();
    }
  }
  async function closeFilters() {
    expanded = false;
    await tick();
    const target = document.querySelector<HTMLElement>(
      compact ? "#filter-controls > summary" : "#filters-expand",
    );
    target?.focus();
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
  function keyboard(event: KeyboardEvent) {
    if (event.key !== "Escape" || event.defaultPrevented) return;
    if (expanded) {
      void closeFilters();
      event.preventDefault();
    }
  }
  onMount(() => {
    disposed = false;
    const cleanupBookmarks = initializeBookmarks();
    loadSaved();
    const compactMedia = window.matchMedia("(max-width: 1199px), (max-height: 480px)");
    const smallMedia = window.matchMedia("(max-width: 650px), (max-height: 480px)");
    const resize = () => {
      compact = compactMedia.matches;
      small = smallMedia.matches;
    };
    const pop = () => {
      void load(new URL(window.location.href), false);
    };
    resize();
    compactMedia.addEventListener("change", resize);
    smallMedia.addEventListener("change", resize);
    window.addEventListener("click", rootClick);
    window.addEventListener("popstate", pop);
    window.addEventListener("keydown", keyboard);
    void bootstrap();
    return () => {
      disposed = true;
      controller?.abort();
      cleanupBookmarks();
      cleanupBrowserTools();
      compactMedia.removeEventListener("change", resize);
      smallMedia.removeEventListener("change", resize);
      window.removeEventListener("click", rootClick);
      window.removeEventListener("popstate", pop);
      window.removeEventListener("keydown", keyboard);
    };
  });
</script>

<svelte:head
  ><title>{title === "jobklick.it DB" ? title : `${title} · jobklick.it DB`}</title></svelte:head
>
<a class="skip" href="#inhalt">Zum Inhalt</a>
<div class={`app-shell${expanded && path === "/" ? " filters-expanded" : ""}`}>
  <header class="site-header">
    <a class="brand" href="/">jobklick.it <span class="brand-db">DB</span></a>
    <nav class="site-nav" aria-label="Hauptnavigation">
      <a href="/" aria-current={path === "/" ? "page" : undefined}>Suche</a><a
        href="/merkliste"
        aria-current={path === "/merkliste" ? "page" : undefined}
        >Merkliste{#if bookmarks.items.length}<span class="count" aria-label="Gemerkte Stellen"
            >{bookmarks.items.length}</span
          >{/if}</a
      ><a href="/statistik" aria-current={path === "/statistik" ? "page" : undefined}>Statistik</a
      ><a
        href="/info/ueber"
        data-secondary-tab
        aria-current={path.startsWith("/info/") ? "page" : undefined}>Projekt</a
      ><a href="/docs" data-secondary-tab aria-current={path === "/docs" ? "page" : undefined}
        >API</a
      >
    </nav>
    <button
      class="btn btn-quiet theme-toggle"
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
  </header>
  <main id="inhalt" tabindex="-1" class={mainClass} aria-busy={loading}>
    {#if error}<div class="route-error" role="alert">
        <p>{error}</p>
        <button
          class="btn"
          type="button"
          onclick={() => (config ? load(new URL(window.location.href), false) : bootstrap())}
          >Erneut versuchen</button
        >
      </div>{/if}
    {#if config}
      {#if path === "/"}
        <h1 class="sr-only">jobklick.it DB</h1>
        <div class="workspace">
          <Filters
            bind:filters={draft}
            {config}
            areas={view?.map_areas ?? []}
            {expanded}
            {compact}
            onApply={apply}
            onOpen={() => (expanded = true)}
            onClose={() => void closeFilters()}
            onReset={reset}
          />
          <div class="workspace-main">
            <QueryForm
              bind:query={draft.q}
              bind:refs={draft.s}
              notice={combineNotice}
              onSearch={apply}
              onCompany={addCompany}
            />{#if view}<Results
                {view}
                {mapPoints}
                {config}
                onNavigate={navigate}
                {small}
                bind:tableViewport
              />{:else}<section id="ergebnisse" class="results-workspace">
                <p class="placeholder" role="status">
                  {loading
                    ? "Stellen werden gesucht …"
                    : "Passe deine Suche an und versuche es erneut."}
                </p>
              </section>{/if}
          </div>
        </div>
      {:else if path === "/statistik" && stats}<StatsPage view={stats} />
      {:else if path === "/merkliste"}<BookmarksPage />
      {:else if path === "/docs"}<DocsPage webMCPState={browserTools} />
      {:else if path === "/vorschlagen"}<EmployerMailPage />
      {:else if path === "/entfernen"}<EmployerMailPage remove />
      {:else if path.startsWith("/jobs/") && jobDetail}<p class="job-detail-back">
          <a class="btn btn-quiet" id="back-to-search" href={jobDetail.back_url}
            ><Icon name="arrow-left" />Zurück zur Suche</a
          >
        </p>
        <JobPreview job={jobDetail.job} standalone />
      {:else if infoPage}<InfoPage page={infoPage} />
      {:else if loading}<p class="placeholder" role="status">Seite wird geladen …</p>{/if}
    {:else if loading}<p class="placeholder" role="status">Anwendung wird geladen …</p>{/if}
  </main>
  <footer class="site-footer">
    <p class="index-stats" aria-label="Aktueller Datenbestand">
      {#if summary}{#if path === "/"}<span id="shown-count">{view?.result_count || 0}</span> angezeigt
          ·
        {/if}<strong>{summary.open_jobs}</strong> offene Stellen, davon
        <strong>{summary.default_country_jobs}</strong>
        in DE/AT/CH · <strong>{summary.employer_names}</strong> Arbeitgebernamen ·
        <strong>{summary.enabled_boards}</strong>
        Quellen · <a href="/statistik">Statistik</a>{:else}Originalanzeigen direkt von Arbeitgebern{/if}
    </p>
    <nav aria-label="Seitenübersicht">
      <a href="/vorschlagen">Arbeitgeber vorschlagen</a><a href="/entfernen"
        >Arbeitgeber entfernen</a
      ><a href="/info/ueber">Über das Projekt</a><a href="/info/datenquellen">Datenquellen</a><a
        href="/docs">API</a
      ><a href="/info/impressum">Impressum</a><a href="/info/datenschutz">Datenschutz</a>
    </nav>
  </footer>
</div>

{#if bookmarks.warning && path !== "/merkliste"}<p class="bookmark-message" role="status">
    {bookmarks.warning}
  </p>{/if}
