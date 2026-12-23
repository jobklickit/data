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
  import { getConfig, getJob, getSearch, getStats, RequestError } from "./lib/api";
  import {
    cloneFilters,
    compactParams,
    defaultFilters,
    parseFilters,
    searchURL,
    serializeFilters,
  } from "./lib/filters";
  import {
    preferences,
    readPreferences,
    reasons,
    reject,
    setPersonalization,
    votes,
    type Votes,
  } from "./lib/preferences.svelte";
  import { bookmarks, initializeBookmarks, removeBookmark } from "./lib/bookmarks.svelte";
  import { jobklickApp } from "./lib/jobklick";
  import { registerWebMCP, type WebMCPState } from "./lib/webmcp";
  import FilterSheet from "./components/FilterSheet.svelte";
  import EmployerMailPage from "./components/EmployerMailPage.svelte";
  import QueryForm from "./components/QueryForm.svelte";
  import Results from "./components/Results.svelte";
  import JobPreview from "./components/JobPreview.svelte";
  import StatsPage from "./components/StatsPage.svelte";
  import BookmarksPage from "./components/BookmarksPage.svelte";
  import InfoPage from "./components/InfoPage.svelte";
  import DocsPage from "./components/DocsPage.svelte";
  import Icon from "./components/Icon.svelte";

  let appliedVotes: Votes = {};
  let sortMenu = $state<HTMLDetailsElement>();
  const rated = $derived([
    ...bookmarks.items.slice(0, 30).map((item) => ({
      id: item.id,
      title: item.title,
      why: "Gemerkt",
      positive: true,
      remove: () => removeBookmark(item.id),
    })),
    ...Object.entries(preferences.ratings).map(([id, rating]) => ({
      id,
      title: rating.title || "Stelle",
      why: "Passt nicht: " + reasons[rating.reason],
      positive: false,
      remove: () => reject(id, rating.title),
    })),
  ]);
  $effect(() => {
    if (!preferences.notice) return;
    const timer = setTimeout(() => (preferences.notice = null), 6000);
    return () => clearTimeout(timer);
  });
  function personalize(enabled: boolean, clear = false) {
    setPersonalization(enabled, clear);
    if (view) navigate(searchURL(view.filters, { page: 1 }));
  }
  const expanded = new SvelteSet<string>();
  let config = $state<Config | null>(null);
  let view = $state<SearchView | null>(null);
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
  const infoSlug = $derived(path.startsWith("/info/") ? path.slice(6) : "");
  const infoPage = $derived(config?.info_pages[infoSlug]);
  const number = (value: number) => value.toLocaleString("de-DE");
  // Draft and applied search without text, page and sort: what the filter sheet changes.
  const sheetKey = (filters: SearchFilters) => {
    const params = serializeFilters({ ...filters, q: "", page: 1 });
    params.delete("sort");
    return params.toString();
  };
  const sheetApplied = $derived(view !== null && sheetKey(draft) === sheetKey(view.filters));
  // "Bewerbungen verwalten" carries the current search into jobklick.it's Entdecken.
  const ctaHref = $derived.by(() => {
    if (path !== "/" || !view || (!view.filters.q && !view.active_filters.length))
      return jobklickApp + "/";
    const params = serializeFilters(view.filters);
    params.delete("page");
    return `${jobklickApp}/entdecken?suche=${encodeURIComponent(params.toString())}`;
  });
  // The server's chip labels separate with middots; the design doesn't.
  const chipLabel = (label: string) =>
    label.replace(/ · (\d+) km$/, " +$1 km").replaceAll(" · ", ", ");
  const anyCountry = $derived(view?.filters.countries.includes("ANY") ?? false);
  const countLine = $derived(
    [
      summary ? `von ${number(anyCountry ? summary.open_jobs : summary.default_country_jobs)}` : "",
      anyCountry ? "" : "in Deutschland, Österreich und der Schweiz",
    ]
      .filter(Boolean)
      .join(" "),
  );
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
                : infoPage?.title || "",
  );
  const mainClass = $derived(
    path === "/"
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
      value === "/docs" ||
      value === "/vorschlagen" ||
      value === "/entfernen" ||
      /^\/jobs\/[0-9a-f-]+$/i.test(value) ||
      /^\/info\/[a-z]+$/.test(value)
    );
  }
  async function load(url: URL, push: boolean) {
    if (!config) return;
    if (url.pathname === "/" || url.pathname.startsWith("/jobs/")) {
      url.search = compactParams(url.searchParams, config.defaults).toString();
      if (!push && url.href !== window.location.href)
        window.history.replaceState(window.history.state, "", url.pathname + url.search + url.hash);
    }
    const parsed = parseFilters(url.search, config.defaults);
    const selected = url.searchParams.get("selected");
    const preserveSelection =
      url.pathname === "/" &&
      path === "/" &&
      view !== null &&
      ((selected && preferences.enabled) ||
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
    if (!url.pathname.startsWith("/jobs/")) jobDetail = null;
    if (url.pathname !== "/statistik") stats = null;
    try {
      if (url.pathname === "/") {
        view = null;
        appliedVotes = votes();
        const next = await getSearch(parsed, selected, controller.signal, appliedVotes);
        if (disposed || request !== sequence) return;
        view = next;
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
    // Below 900px the list has no detail pane: a row opens the job's own page.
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

<!-- The sort menu closes with Escape or a click elsewhere, like the other popovers. -->
<svelte:window
  onkeydown={(event) => {
    if (event.key === "Escape" && sortMenu?.open) {
      sortMenu.open = false;
      sortMenu.querySelector("summary")?.focus();
    }
  }}
  onclick={(event) => {
    if (sortMenu?.open && !sortMenu.contains(event.target as Node)) sortMenu.open = false;
  }}
/>

<svelte:head
  ><title>{title ? `${title} – Offene Jobsuche` : "Offene Jobsuche – jobklick.it"}</title
  ></svelte:head
>
<a class="skip" href="#inhalt">Zum Inhalt</a>
<a class="skip" href="#seitenuebersicht">Zur Seitenübersicht</a>
<div class="app-shell">
  <header class="pw site-header">
    <a class="brand" href="/">jobklick.it</a>
    <nav class="site-nav" aria-label="Hauptnavigation">
      <a
        class="nav-secondary"
        href="/info/ueber"
        aria-current={path.startsWith("/info/") ? "page" : undefined}>Über das Projekt</a
      ><a class="nav-secondary" href="/docs" aria-current={path === "/docs" ? "page" : undefined}
        >API</a
      ><a
        class="nav-bookmarks"
        href="/merkliste"
        aria-current={path === "/merkliste" ? "page" : undefined}
        ><Icon name="bookmark" /><span class="label">Merkliste</span
        >{#if bookmarks.items.length}<span class="count" aria-label="Gemerkte Stellen"
            >{bookmarks.items.length}</span
          >{/if}</a
      ><a class="btn" href={ctaHref}>Bewerbungen verwalten</a>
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
      {#if path === "/"}
        <div class="search-intro">
          <span class="eyebrow">Offene Jobsuche, ohne Konto</span>
          <h1>Was möchtest du machen?</h1>
        </div>
        <QueryForm bind:query={draft.q} onSearch={apply} />
        <ul class="filter-bar" aria-label="Aktive Filter">
          {#each view?.active_filters ?? [] as active (active.label + active.url)}<li>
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
              onclick={() => (sheetOpen = true)}><Icon name="plus" />Filter</button
            >
          </li>
          {#if rated.length}<li>
              <details
                class="sort-menu"
                bind:this={sortMenu}
              >
                <summary class="chip"
                  ><span class="sort-dot" class:on={preferences.enabled} aria-hidden="true"
                  ></span>{preferences.enabled
                    ? `Für dich sortiert, ${rated.length}`
                    : "Neutral sortiert"}<Icon name="down" /></summary
                >
                <div class="sort-popover" role="group" aria-label="Sortierung für dich">
                  <label class="sort-switch"
                    >Bewertungen für die Sortierung nutzen<input
                      type="checkbox"
                      role="switch"
                      class="switch"
                      checked={preferences.enabled}
                      onchange={(e) => personalize(e.currentTarget.checked)}
                    /></label
                  >
                  <ul class="sort-rules">
                    <li>Gemerkte Stellen ziehen Ähnliches nach oben.</li>
                    <li>„Passt nicht“ wegen der Aufgaben schiebt Ähnliches nach unten.</li>
                    <li>Gespeichert nur in diesem Browser.</li>
                  </ul>
                  <p class="sort-heading">Deine Bewertungen</p>
                  <ul class="sort-ratings">
                    {#each rated as rating (rating.id + rating.why)}<li>
                        <span class="sort-sign" class:positive={rating.positive} aria-hidden="true"
                          ><Icon name={rating.positive ? "plus" : "minus"} strokeWidth={3} /></span
                        ><span class="sort-text"
                          ><span class="sort-title">{rating.title}</span><span class="small"
                            >{rating.why}</span
                          ></span
                        ><button
                          type="button"
                          class="sort-remove"
                          aria-label={`Bewertung entfernen: ${rating.title}`}
                          onclick={rating.remove}><Icon name="x" /></button
                        >
                      </li>{/each}
                  </ul>
                  {#if Object.keys(preferences.ratings).length}<button
                      type="button"
                      class="link-button danger"
                      onclick={() => personalize(preferences.enabled, true)}
                      >Alle „Passt nicht“ löschen</button
                    >{/if}
                </div>
              </details>
            </li>{/if}
          <li class="spacer" aria-hidden="true"></li>
          {#if view}<li class="small result-count" role="status">
              <strong>{number(view.candidate_count)} Stellen</strong>
              {countLine}
            </li>{/if}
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
        {#if view}<Results
            {view}
            {expanded}
            selected={currentURL.searchParams.get("selected")}
            onNavigate={navigate}
            onMore={loadMore}
            {loadingMore}
            {moreError}
            {small}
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
      {:else if path === "/statistik" && stats}<div class="card"><StatsPage view={stats} /></div>
      {:else if path === "/merkliste"}<div class="card"><BookmarksPage /></div>
      {:else if path === "/docs"}<div class="card"><DocsPage webMCPState={browserTools} /></div>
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
      {:else if infoPage}<div class="card"><InfoPage page={infoPage} /></div>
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
  <footer class="pw site-footer" id="seitenuebersicht" tabindex="-1">
    <nav aria-label="Seitenübersicht">
      <a href="/info/ueber">Über das Projekt</a><a href="/info/datenquellen">Datenquellen</a><a
        href="/statistik">Statistik</a
      ><a href="/docs">API</a><a href="/vorschlagen">Arbeitgeber vorschlagen</a><a href="/entfernen"
        >Arbeitgeber entfernen</a
      ><a href="/info/impressum">Impressum</a><a href="/info/datenschutz">Datenschutz</a>
    </nav>
    <p>
      Orte und PLZ: <a href="https://www.geonames.org/" rel="noopener noreferrer">GeoNames</a> (CC BY
      4.0)
    </p>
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
