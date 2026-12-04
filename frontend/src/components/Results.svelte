<script lang="ts">
  import type { Config, SearchView } from "../lib/types";
  import { searchURL, serializeFilters } from "../lib/filters";
  import { jobklickOrigin } from "../lib/jobklick";
  import JobPreview from "./JobPreview.svelte";
  import MapPanel from "./MapPanel.svelte";
  import BookmarkButton from "./BookmarkButton.svelte";
  import Icon from "./Icon.svelte";
  let {
    view,
    mapPoints,
    config,
    onNavigate,
    small,
    tableViewport = $bindable<HTMLElement | undefined>(),
  }: {
    view: SearchView;
    mapPoints: string;
    config: Config;
    onNavigate: (url: string) => void;
    small: boolean;
    tableViewport?: HTMLElement;
  } = $props();
  let region = $state<HTMLElement>();
  const jobklickSearch = $derived.by(() => {
    const params = serializeFilters(view.filters);
    params.delete("page");
    return `${jobklickOrigin}/entdecken?suche=${encodeURIComponent(params.toString())}`;
  });
  let sortValue = $state("relevance");
  $effect(() => {
    sortValue = view.filters.sort;
  });
  const titleSort = $derived(
    view.table_sort.title.aria_sort !== "none"
      ? view.table_sort.title.aria_sort
      : view.table_sort.company.aria_sort,
  );
  // Without a query the server only sorts; rank "—" and a sort-only reason add nothing.
  const ranked = $derived(view.results.some((job) => job.rank_label !== "—"));
  const first = $derived((view.page - 1) * 100 + 1);
  const known = (label: string) => (label === "k. A." ? "–" : label);
  function navigate(event: MouseEvent, url: string) {
    if (event.button || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    onNavigate(url);
  }
  function rowClick(event: MouseEvent) {
    if (
      event.button ||
      event.ctrlKey ||
      event.metaKey ||
      event.shiftKey ||
      event.altKey ||
      !(event.target instanceof Element)
    )
      return;
    if (
      event.target.closest("a, button, input, select, textarea, label, summary") ||
      window.getSelection()?.toString()
    )
      return;
    const row = event.target.closest<HTMLTableRowElement>(".job-row");
    if (!row || !region?.contains(row)) return;
    const job = view.results.find((item) => "job-" + item.id === row.id);
    if (job) onNavigate(small ? job.detail_url : job.select_url);
  }
</script>

<svelte:window onclick={rowClick} />
{#snippet sortLink(key: string, text: string)}
  {@const column = view.table_sort[key]}
  <a
    class="column-sort"
    href={column.url}
    aria-label={column.label}
    onclick={(event) => navigate(event, column.url)}
    >{text}<span class="sort-indicator" data-sort-direction={column.aria_sort} aria-hidden="true"
    ></span></a
  >
{/snippet}
<section
  id="ergebnisse"
  class="results-workspace"
  aria-labelledby="result-title"
  aria-live="polite"
  bind:this={region}
>
  <h2 id="result-title" class="sr-only">
    {view.filters.q ? `Ergebnisse für „${view.filters.q}“` : "Entdecke offene Stellen"}
  </h2>
  <div class="results-list">
    <div class="results-toolbar">
      <p class="result-count">
        {#if view.result_count}<strong>{first}–{first + view.result_count - 1}</strong> von {view.candidate_count}
          Treffern{:else}<strong>0 Treffer</strong
          >{/if}{#if !view.filters.countries.includes("ANY")}<span class="hint">
            in Deutschland, Österreich und der Schweiz</span
          >{/if}
      </p>
      <label class="sort-control"
        >Sortieren <select
          id="sort"
          bind:value={sortValue}
          onchange={() => onNavigate(searchURL(view.filters, { sort: sortValue, page: 1 }))}
          >{#each config.sort_options as option}<option value={option.value}>{option.label}</option
            >{/each}</select
        ></label
      >
      {#if jobklickOrigin}<a class="btn btn-primary" href={jobklickSearch}
          >In jobklick.it auswählen</a
        >{/if}
    </div>
    {#if view.active_filters.length}<ul class="active-filters" aria-label="Aktive Regeln">
        {#each view.active_filters as active}<li>
            <a
              class="filter-chip"
              href={active.url}
              aria-label={`Filter ${active.label} entfernen`}
              onclick={(event) => navigate(event, active.url)}>{active.label}<Icon name="x" /></a
            >
          </li>{/each}
      </ul>{/if}
    {#if view.error}<p class="search-error" role="alert">{view.error}</p>{/if}
    <div class="table-scroll" bind:this={tableViewport}>
      <table class="jobs-table">
        <caption class="sr-only"
          >Stellen auswählen, um die Vorschau zu öffnen. Passung zeigt die Suchrangfolge, keine
          Wahrscheinlichkeit.</caption
        >
        <thead
          ><tr
            >{#if ranked}<th
                scope="col"
                class="rank-cell"
                aria-sort={view.table_sort.rank.aria_sort}>{@render sortLink("rank", "Passung")}</th
              >{/if}<th scope="col" aria-sort={titleSort}
              >{@render sortLink("title", "Stelle")} · {@render sortLink(
                "company",
                "Arbeitgeber",
              )}</th
            ><th scope="col" class="location-cell" aria-sort={view.table_sort.location.aria_sort}
              >{@render sortLink("location", "Ort")}</th
            ><th scope="col" class="remote-cell" aria-sort={view.table_sort.remote.aria_sort}
              >{@render sortLink("remote", "Modell")}</th
            ><th scope="col" class="salary-cell" aria-sort={view.table_sort.salary.aria_sort}
              >{@render sortLink("salary", "Gehalt")}</th
            ><th scope="col">Merken</th></tr
          ></thead
        >
        <tbody
          >{#each view.results as job (job.id)}
            <tr
              id={`job-${job.id}`}
              class={`job-row${view.selected_job?.id === job.id ? " selected" : ""}`}
            >
              {#if ranked}<td class="rank-cell">{job.rank_label}</td>{/if}
              <th scope="row"
                ><a
                  href={small ? job.detail_url : job.select_url}
                  aria-label={`Vorschau: ${job.title}`}
                  aria-current={view.selected_job?.id === job.id ? "true" : undefined}
                  onclick={(event) => navigate(event, small ? job.detail_url : job.select_url)}
                  >{job.title}</a
                ><span class="job-subtitle"
                  >{job.company_name} · {job.offer_type !== "job"
                    ? job.offer_label
                    : job.employment_label}</span
                >{#if job.ranking?.sources?.length && view.filters.s.length}<span
                    class="job-reasons"
                    >Über {job.ranking.sources
                      .map((index) => `@${view.filters.s[index]}`)
                      .join(", ")}</span
                  >{/if}{#if ranked && job.ranking_explanation.length}<span class="job-reasons"
                    >{job.ranking_explanation.slice(0, 2).join(" · ")}</span
                  >{/if}<span class="job-meta-inline"
                  >{job.location_label}{#if job.remote_label !== "k. A."}{` · ${job.remote_label}`}{/if}{#if job.salary_label !== "k. A."}{` · ${job.salary_label}`}{/if}</span
                ></th
              >
              <td class="location-cell"
                ><span class="location-summary" title={job.location_text}>{job.location_label}</span
                ></td
              ><td class="remote-cell">{known(job.remote_label)}</td><td class="salary-cell"
                >{known(job.salary_label)}</td
              ><td class="bookmark-cell"><BookmarkButton job={job.bookmark_data} /></td>
            </tr>
          {:else}<tr
              ><td colspan={ranked ? 6 : 5} class="empty"
                ><strong>Keine passenden Stellen.</strong>
                <p>Probiere andere Begriffe oder weniger Filter.</p>
                <a class="btn" href={view.reset_url}
                  ><Icon name="reset" />Alle Filter zurücksetzen</a
                ></td
              ></tr
            >{/each}</tbody
        >
      </table>
    </div>
    {#if view.page > 1 || view.has_more}<nav class="pagination" aria-label="Ergebnisseiten">
        {#if view.page > 1}<a
            class="btn"
            href={view.previous_url}
            onclick={(event) => navigate(event, view.previous_url)}
            ><Icon name="arrow-left" />Zurück</a
          >{/if}<span>Seite {view.page} von {Math.ceil(view.candidate_count / 100)}</span
        >{#if view.has_more}<a
            class="btn"
            href={view.next_url}
            onclick={(event) => navigate(event, view.next_url)}>Weiter<Icon name="arrow-right" /></a
          >{/if}
      </nav>{/if}
  </div>
  <section class="preview-pane" aria-labelledby="preview-title">
    <h2 id="preview-title" class="sr-only">Vorschau</h2>
    {#if view.selected_job}<JobPreview job={view.selected_job} />{:else}<p class="preview-empty">
        Wähle eine Stelle aus der Liste, um Details zu sehen.
      </p>{/if}<MapPanel
      query={mapPoints}
      areas={view.map_areas}
      regions={view.filters.regions}
      excludedRegions={view.filters.excluded_regions}
      regionLabels={config.region_labels}
      includeRemoteAnywhere={view.filters.include_remote_anywhere}
      selected={view.selected_job?.id}
      error={view.error}
    />
  </section>
</section>
