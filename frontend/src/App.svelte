<script lang="ts">
  import { onMount, tick } from 'svelte';
  import type { Config, Filters as SearchFilters, IndexSummary, JobDetailView, SearchView, StatsView } from './lib/types';
  import { getConfig, getJob, getSearch, getStats, RequestError } from './lib/api';
  import { cloneFilters, defaultFilters, parseFilters, searchURL, serializeFilters } from './lib/filters';
  import { bookmarks, initializeBookmarks } from './lib/bookmarks.svelte';
  import { registerWebMCP, type WebMCPState } from './lib/webmcp';
  import Filters from './components/Filters.svelte';
  import QueryForm from './components/QueryForm.svelte';
  import Results from './components/Results.svelte';
  import JobPreview from './components/JobPreview.svelte';
  import StatsPage from './components/StatsPage.svelte';
  import BookmarksPage from './components/BookmarksPage.svelte';
  import InfoPage from './components/InfoPage.svelte';
  import DocsPage from './components/DocsPage.svelte';
  import Clock from './components/Clock.svelte';
  import Icon from './components/Icon.svelte';

  let config = $state<Config | null>(null);
  let view = $state<SearchView | null>(null);
  let jobDetail = $state<JobDetailView | null>(null);
  let stats = $state<StatsView | null>(null);
  let summary = $state<IndexSummary | null>(null);
  let draft = $state<SearchFilters>(cloneFilters(defaultFilters));
  let currentURL = $state(new URL(window.location.href));
  let loading = $state(true);
  let error = $state('');
  let expanded = $state(false);
  let compact = $state(false);
  let small = $state(false);
  let startOpen = $state(false);
  let startMenu = $state<HTMLDetailsElement>();
  let tableViewport = $state<HTMLElement>();
  let controller: AbortController | undefined;
  let sequence = 0;
  let disposed = false;
  let browserTools = $state<WebMCPState>('unsupported');
  let cleanupBrowserTools = () => {};
  const path = $derived(currentURL.pathname);
  const infoSlug = $derived(path.startsWith('/info/') ? path.slice(6) : '');
  const infoPage = $derived(config?.info_pages[infoSlug]);
  const title = $derived(path === '/statistik' ? 'Statistik' : path === '/merkliste' ? 'Merkliste' : path === '/docs' ? 'API' : path.startsWith('/jobs/') ? jobDetail?.job.title || 'Stellenvorschau' : infoPage?.title || 'Offene Jobsuche');
  const mainClass = $derived(path === '/' ? 'search-page' : path === '/statistik' ? 'content-page stats-page' : path === '/merkliste' ? 'content-page bookmarks-page' : path.startsWith('/jobs/') ? 'content-page job-detail-page' : 'content-page');

  function knownPath(value: string) {
    return value === '/' || value === '/statistik' || value === '/merkliste' || value === '/docs' || /^\/jobs\/[0-9a-f-]+$/i.test(value) || /^\/info\/[a-z]+$/.test(value);
  }
  async function load(url: URL, push: boolean) {
    if (!config) return;
    const parsed = parseFilters(url.search, config.defaults);
    const preserveSelection = url.pathname === '/' && path === '/' && view !== null && serializeFilters(view.filters).toString() === serializeFilters(parsed).toString();
    const savedScroll = preserveSelection && tableViewport ? { top: tableViewport.scrollTop, left: tableViewport.scrollLeft } : null;
    controller?.abort();
    controller = new AbortController();
    const request = ++sequence;
    loading = true; error = ''; expanded = false; startOpen = false;
    if (push && url.href !== window.location.href) window.history.pushState(null, '', url.pathname + url.search + url.hash);
    currentURL = url;
    if (!preserveSelection) draft = cloneFilters(parsed);
    const draftAtRequest = serializeFilters($state.snapshot(draft)).toString();
    if (url.pathname !== '/') view = null;
    if (!url.pathname.startsWith('/jobs/')) jobDetail = null;
    if (url.pathname !== '/statistik') stats = null;
    try {
      if (url.pathname === '/') {
        if (!preserveSelection) view = null;
        const next = await getSearch(parsed, url.searchParams.get('selected'), controller.signal);
        if (disposed || request !== sequence) return;
        view = next;
        if (next.error && compact) expanded = true;
        if (next.index_summary) summary = next.index_summary;
        if (!preserveSelection && serializeFilters($state.snapshot(draft)).toString() === draftAtRequest) draft = cloneFilters(next.filters);
      } else if (url.pathname.startsWith('/jobs/')) {
        const next = await getJob(decodeURIComponent(url.pathname.slice(6)), parsed, controller.signal);
        if (disposed || request !== sequence) return;
        jobDetail = next;
      } else if (url.pathname === '/statistik') {
        const next = await getStats(controller.signal);
        if (disposed || request !== sequence) return;
        stats = next; summary = next.summary;
      } else if (url.pathname !== '/merkliste' && url.pathname !== '/docs' && !config.info_pages[url.pathname.slice(6)]) {
        error = 'Diese Seite wurde nicht gefunden.';
      }
      if (disposed || request !== sequence) return;
      loading = false;
      await tick();
      if (request !== sequence) return;
      if (tableViewport && url.pathname === '/') {
        tableViewport.scrollTop = savedScroll?.top || 0;
        tableViewport.scrollLeft = savedScroll?.left || 0;
      }
      if (url.hash.startsWith('#job-')) document.getElementById(decodeURIComponent(url.hash.slice(1)))?.scrollIntoView({ block: 'nearest', inline: 'nearest' });
    } catch (failure) {
      if (disposed || request !== sequence || controller.signal.aborted) return;
      error = failure instanceof Error ? failure.message : 'Die Seite konnte nicht geladen werden.';
      if (failure instanceof RequestError && failure.retryAfter) error += ` Bitte in ${failure.retryAfter} Sekunden erneut versuchen.`;
      if (failure instanceof RequestError && failure.status === 422 && url.pathname === '/' && compact) expanded = true;
      loading = false;
    }
  }
  function navigate(value: string) {
    const url = new URL(value, window.location.href);
    if (url.origin !== window.location.origin || !knownPath(url.pathname)) { window.location.assign(url.href); return; }
    void load(url, true);
  }
  async function bootstrap() {
    loading = true; error = '';
    try {
      const next = await getConfig();
      if (disposed) return;
      config = next;
      cleanupBrowserTools();
      cleanupBrowserTools = registerWebMCP(next, { onState: state => { if (!disposed) browserTools = state; } });
      await load(new URL(window.location.href), false);
    } catch (failure) {
      if (disposed) return;
      error = failure instanceof Error ? failure.message : 'Die Anwendung konnte nicht geladen werden.';
      loading = false;
    }
  }
  function apply() {
    const next = cloneFilters($state.snapshot(draft));
    next.page = 1;
    navigate(searchURL(next));
  }
  function reset() { if (config) { const query = draft.q; draft = cloneFilters(config.defaults); draft.q = query; apply(); } }
  async function closeFilters() {
    expanded = false;
    await tick();
    const target = document.querySelector<HTMLElement>(compact ? '#filter-controls > summary' : '#filters-expand');
    target?.focus();
  }
  function dismissStart(event: PointerEvent) {
    if (startOpen && event.target instanceof Node && !startMenu?.contains(event.target)) startOpen = false;
  }
  function rootClick(event: MouseEvent) {
    if (!(event.target instanceof Element)) return;
    if (startOpen && !startMenu?.contains(event.target)) startOpen = false;
    if (event.defaultPrevented || event.button || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    const anchor = event.target.closest<HTMLAnchorElement>('a[href]');
    if (!anchor || anchor.hasAttribute('download') || (anchor.target && anchor.target !== '_self') || anchor.getAttribute('href')?.startsWith('#')) return;
    const url = new URL(anchor.href);
    if (url.origin !== window.location.origin || !knownPath(url.pathname)) return;
    event.preventDefault(); navigate(url.href);
  }
  function keyboard(event: KeyboardEvent) {
    if (event.key !== 'Escape' || event.defaultPrevented) return;
    if (startOpen) { startOpen = false; startMenu?.querySelector('summary')?.focus(); event.preventDefault(); }
    else if (expanded) { void closeFilters(); event.preventDefault(); }
  }
  onMount(() => {
    disposed = false;
    const cleanupBookmarks = initializeBookmarks();
    const compactMedia = window.matchMedia('(max-width: 1199px), (max-height: 480px)');
    const smallMedia = window.matchMedia('(max-width: 650px), (max-height: 480px)');
    const resize = () => { compact = compactMedia.matches; small = smallMedia.matches; };
    const pop = () => { void load(new URL(window.location.href), false); };
    resize();
    compactMedia.addEventListener('change', resize); smallMedia.addEventListener('change', resize);
    window.addEventListener('pointerdown', dismissStart, true);
    window.addEventListener('click', rootClick); window.addEventListener('popstate', pop); window.addEventListener('keydown', keyboard);
    void bootstrap();
    return () => {
      disposed = true; controller?.abort(); cleanupBookmarks(); cleanupBrowserTools();
      compactMedia.removeEventListener('change', resize); smallMedia.removeEventListener('change', resize);
      window.removeEventListener('pointerdown', dismissStart, true);
      window.removeEventListener('click', rootClick); window.removeEventListener('popstate', pop); window.removeEventListener('keydown', keyboard);
    };
  });
</script>

<svelte:head><title>{title === 'Offene Jobsuche' ? title : `${title} · Offene Jobsuche`}</title></svelte:head>
<a class="skip" href="#inhalt">Zum Inhalt</a>
<div class="desktop"><div class={`classic-window raised${expanded && path === '/' ? ' filters-expanded' : ''}`}>
  <header class="titlebar"><span class="brand"><Icon name="folder" />Offene Jobsuche</span><span class="window-decoration" aria-hidden="true"><span>_</span><span>□</span><span>×</span></span></header>
  <nav class="window-menu" aria-label="Hauptnavigation"><a href="/" aria-current={path === '/' ? 'page' : undefined}><Icon name="magnifier" />Suche</a><a href="/merkliste" aria-current={path === '/merkliste' ? 'page' : undefined}><Icon name="bookmark" />Gemerkt</a><a href="/statistik" aria-current={path === '/statistik' ? 'page' : undefined}><Icon name="chart" />Statistik</a><a href="/info/ueber" data-secondary-tab aria-current={path.startsWith('/info/') ? 'page' : undefined}><Icon name="information" />Projekt</a><a href="/docs" data-secondary-tab aria-current={path === '/docs' ? 'page' : undefined}><Icon name="document-code" />API</a></nav>
  <main id="inhalt" tabindex="-1" class={`window-content ${mainClass}`} aria-busy={loading}>
    {#if error}<div class="route-error" role="alert"><p>{error}</p><button class="btn" type="button" onclick={() => config ? load(new URL(window.location.href), false) : bootstrap()}>Erneut versuchen</button></div>{/if}
    {#if config}
      {#if path === '/'}
        <h1 class="sr-only">Offene Jobsuche</h1><QueryForm bind:query={draft.q} onSearch={apply} />
        <div class="workspace"><Filters bind:filters={draft} {config} {expanded} {compact} onApply={apply} onOpen={() => expanded = true} onClose={() => void closeFilters()} onReset={reset} />{#if view}<Results {view} {config} onNavigate={navigate} {small} bind:tableViewport />{:else}<section id="ergebnisse" class="results-workspace"><p role="status">{loading ? 'Stellen werden gesucht …' : 'Passe deine Suche an und versuche es erneut.'}</p></section>{/if}</div>
      {:else if path === '/statistik' && stats}<StatsPage view={stats} />
      {:else if path === '/merkliste'}<BookmarksPage />
      {:else if path === '/docs'}<DocsPage webMCPState={browserTools} />
      {:else if path.startsWith('/jobs/') && jobDetail}<p class="job-detail-back"><a class="btn" id="back-to-search" href={jobDetail.back_url}><Icon name="arrow-180" />Zurück zur Suche</a></p><JobPreview job={jobDetail.job} standalone />
      {:else if infoPage}<InfoPage page={infoPage} slug={infoSlug} />
      {:else if loading}<p role="status">Seite wird geladen …</p>{/if}
    {:else if loading}<p role="status">Anwendung wird geladen …</p>{/if}
  </main>
  <footer class="live-statusbar index-stats" aria-label="Aktueller Datenbestand">{#if path === '/' && summary}<span class="sunken index-stat"><Icon name="briefcase" /><span id="shown-count">{view?.result_count || 0}</span><span class="stats-long-label">angezeigt ·</span><span class="stats-short-label">von</span><strong>{summary.open_jobs}</strong> offene Stellen</span><span class="sunken index-stat"><Icon name="building" /><strong>{summary.employer_names}</strong> Arbeitgebernamen</span><span class="sunken index-stat"><Icon name="database" /><strong>{summary.enabled_boards}</strong> Quellen</span><a class="sunken index-stats-link" href="/statistik" aria-label="Statistik öffnen" title="Statistik öffnen"><Icon name="chart" /><span class="stats-link-label">Statistik öffnen</span></a>{:else if jobDetail && path.startsWith('/jobs/')}<span class="sunken">Stellenvorschau · {jobDetail.job.source}</span><a class="sunken" href={jobDetail.back_url}>Zurück zur Suche</a>{:else if path === '/merkliste'}<span class="sunken">Merkliste · nur in diesem Browser</span><a class="sunken" href="/">Zur Suche</a>{:else}<span class="sunken">Originalanzeigen von Arbeitgebern</span><a class="sunken" href="/statistik"><Icon name="chart" />Statistik öffnen</a>{/if}</footer>
</div></div>
<nav class="taskbar raised" aria-label="Schnellzugriff"><details id="start-menu" class="start-menu" bind:this={startMenu} bind:open={startOpen}><summary class="start-button btn"><Icon name="application" />Start</summary><nav class="start-panel" aria-label="Seitenübersicht"><a href="/" aria-current={path === '/' ? 'page' : undefined}><Icon name="magnifier" />Suche</a><a href="/statistik" aria-current={path === '/statistik' ? 'page' : undefined}><Icon name="chart" />Statistik</a><a href="/merkliste" aria-current={path === '/merkliste' ? 'page' : undefined}><Icon name="bookmark" />Merkliste <span aria-label="Gemerkte Stellen">{bookmarks.items.length}</span></a><a href="/info/ueber" aria-current={path === '/info/ueber' ? 'page' : undefined}><Icon name="information" />Über das Projekt</a><a href="/info/datenquellen" aria-current={path === '/info/datenquellen' ? 'page' : undefined}><Icon name="database" />Datenquellen</a><a href="/docs" aria-current={path === '/docs' ? 'page' : undefined}><Icon name="document-code" />API-Dokumentation</a><a href="/info/impressum" aria-current={path === '/info/impressum' ? 'page' : undefined}><Icon name="document" />Impressum</a><a href="/info/datenschutz" aria-current={path === '/info/datenschutz' ? 'page' : undefined}><Icon name="lock" />Datenschutz</a></nav></details><a class="taskbar-item btn" href="/"><Icon name="folder" />Offene Jobsuche</a><Clock /></nav>

{#if bookmarks.warning && path !== "/merkliste"}<p class="bookmark-message" role="status">{bookmarks.warning}</p>{/if}
