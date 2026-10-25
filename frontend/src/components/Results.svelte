<script lang="ts">
  import type { Config, SearchView } from '../lib/types';
  import { searchURL } from '../lib/filters';
  import NtScroll from './NtScroll.svelte';
  import NtSelect from './NtSelect.svelte';
  import JobPreview from './JobPreview.svelte';
  import MapPanel from './MapPanel.svelte';
  import BookmarkButton from './BookmarkButton.svelte';
  import Icon from './Icon.svelte';
  let { view, config, onNavigate, small, tableViewport = $bindable<HTMLElement | undefined>() }:
    { view: SearchView; config: Config; onNavigate: (url: string) => void; small: boolean; tableViewport?: HTMLElement } = $props();
  let region = $state<HTMLElement>();
  let sortValue = $state('relevance');
  $effect(() => { sortValue = view.filters.sort; });
  const titleSort = $derived(view.table_sort.title.aria_sort !== 'none' ? view.table_sort.title.aria_sort : view.table_sort.company.aria_sort);
  function navigate(event: MouseEvent, url: string) {
    if (event.button || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    event.preventDefault(); onNavigate(url);
  }
  function rowClick(event: MouseEvent) {
    if (event.button || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey || !(event.target instanceof Element)) return;
    if (event.target.closest('a, button, input, select, textarea, label, summary') || window.getSelection()?.toString()) return;
    const row = event.target.closest<HTMLTableRowElement>('.job-row');
    if (!row || !region?.contains(row)) return;
    const job = view.results.find(item => 'job-' + item.id === row.id);
    if (job) onNavigate(small ? job.detail_url : job.select_url);
  }
</script>

<svelte:window onclick={rowClick} />
{#snippet sortLink(key: string, text: string)}
  {@const column = view.table_sort[key]}
  <a class="column-sort" href={column.url} aria-label={column.label} onclick={event => navigate(event, column.url)}>{text}<span class="sort-indicator" data-sort-direction={column.aria_sort} aria-hidden="true"></span></a>
{/snippet}
<section id="ergebnisse" class="results-workspace" aria-labelledby="result-title" aria-live="polite" bind:this={region}>
  <h2 id="result-title" class="sr-only">{view.filters.q ? `Ergebnisse für „${view.filters.q}“` : 'Entdecke offene Stellen'}</h2>
  <div class="results-list">
    <div class="results-toolbar">
      <strong>{view.result_count} Treffer auf dieser Seite</strong>
      {#each view.active_filters as active}<a class="btn filter-chip" href={active.url} aria-label={`Filter ${active.label} entfernen`} onclick={event => navigate(event, active.url)}>{active.label}<Icon name="cross" /></a>{/each}
      <label for="sort">Sortieren:</label>
      <NtSelect id="sort" label="Sortieren" options={config.sort_options} bind:value={sortValue} onchange={() => onNavigate(searchURL(view.filters, { sort: sortValue, page: 1 }))} />
    </div>
    {#if view.error}<p class="search-error" role="alert">{view.error}</p>{/if}
    <NtScroll class="table-scroll sunken" label="Suchergebnisse, vertikal und horizontal scrollbar" bind:viewport={tableViewport}>
      <table class="jobs-table">
        <caption class="sr-only">Stellen auswählen, um die Vorschau zu öffnen. Passung zeigt die Suchrangfolge, keine Wahrscheinlichkeit.</caption>
        <thead><tr><th scope="col" aria-sort={view.table_sort.rank.aria_sort}>{@render sortLink('rank', 'Passung')}</th><th scope="col" aria-sort={titleSort}>{@render sortLink('title', 'Stelle')} · {@render sortLink('company', 'Arbeitgeber')}</th><th scope="col" aria-sort={view.table_sort.location.aria_sort}>{@render sortLink('location', 'Ort')}</th><th scope="col" aria-sort={view.table_sort.remote.aria_sort}>{@render sortLink('remote', 'Modell')}</th><th scope="col" aria-sort={view.table_sort.salary.aria_sort}>{@render sortLink('salary', 'Gehalt')}</th><th scope="col">Merken</th></tr></thead>
        <tbody>{#each view.results as job (job.id)}
          <tr id={`job-${job.id}`} class={`job-row${view.selected_job?.id === job.id ? ' selected' : ''}`}>
            <td class="rank-cell">{job.rank_label}</td>
            <th scope="row"><a href={small ? job.detail_url : job.select_url} aria-label={`Vorschau: ${job.title}`} aria-current={view.selected_job?.id === job.id ? 'true' : undefined} onclick={event => navigate(event, small ? job.detail_url : job.select_url)}>{job.title}</a><span class="job-subtitle">{job.company_name} · {job.offer_type !== 'job' ? job.offer_label : job.employment_label}</span></th>
            <td class="location-cell"><span class="location-summary" title={job.location_text}>{job.location_label}</span></td><td>{job.remote_label}</td><td>{job.salary_label}</td><td class="bookmark-cell"><BookmarkButton job={job.bookmark_data} /></td>
          </tr>
        {:else}<tr><td colspan="6" class="empty"><strong>Keine passenden Stellen.</strong><p>Probiere andere Begriffe oder weniger Filter.</p><a class="btn" href={view.reset_url}><Icon name="arrow-return-180-left" />Alle Filter zurücksetzen</a></td></tr>{/each}</tbody>
      </table>
    </NtScroll>
    <nav class="pagination" aria-label="Ergebnisseiten">{#if view.page > 1}<a class="btn" href={view.previous_url} onclick={event => navigate(event, view.previous_url)}><Icon name="arrow-180" />Vorherige Seite</a>{/if}<span>Seite {view.page}</span>{#if view.has_more}<a class="btn" href={view.next_url} onclick={event => navigate(event, view.next_url)}>Nächste Seite<Icon name="arrow" /></a>{/if}</nav>
  </div>
  <section class="preview-pane raised" aria-labelledby="preview-title"><h2 id="preview-title" class="preview-title"><Icon name="document" />Vorschau</h2>{#if view.selected_job}<JobPreview job={view.selected_job} />{:else}<p class="preview-empty">Wähle eine Stelle aus der Liste, um Details zu sehen.</p>{/if}<MapPanel points={view.map_points} areas={view.map_areas} regions={view.filters.regions} excludedRegions={view.filters.excluded_regions} regionLabels={config.region_labels} includeRemoteAnywhere={view.filters.include_remote_anywhere} selected={view.selected_job?.id} error={view.error} /></section>
</section>
