<script lang="ts">
  import type { SearchView } from "../lib/types";
  import { compactParams } from "../lib/filters";
  import JobPreview, { age, match, tags } from "./JobPreview.svelte";
  import Icon from "./Icon.svelte";
  let {
    view,
    onNavigate,
    onMore,
    loadingMore,
    moreError,
    small,
  }: {
    view: SearchView;
    onNavigate: (url: string) => void;
    onMore: () => void;
    loadingMore: boolean;
    moreError: string;
    small: boolean;
  } = $props();
  // The server knows which page contains each job, including appended results.
  function jobLink(link: string) {
    const [path, query] = link.split("?");
    const compact = compactParams(new URLSearchParams(query)).toString();
    return compact ? path + "?" + compact : path;
  }
  function navigate(event: MouseEvent, url: string) {
    if (event.button || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    onNavigate(url);
  }
  const number = (value: number) => value.toLocaleString("de-DE");
</script>

<section id="ergebnisse" class="results-workspace" aria-labelledby="result-title">
  <h2 id="result-title" class="sr-only">
    {view.filters.q ? `Ergebnisse für „${view.filters.q}“` : "Offene Stellen"}
  </h2>
  <div class="card results-list">
    {#if view.error}<p class="search-error" role="alert">{view.error}</p>{/if}
    <ol class="job-list">
      {#each view.results as job (job.id)}{@const side = [match(job), age(job)]}
        {@const href = jobLink(small ? job.detail_url : job.select_url)}
        <li>
          <a
            id={`job-${job.id}`}
            class="job-row"
            {href}
            aria-current={!small && view.selected_job?.id === job.id ? "true" : undefined}
            onclick={(event) => navigate(event, href)}
          >
            <span class="job-main"
              ><span class="job-title">{job.title}</span><span class="job-sub"
                >{job.company_name}, {job.location_label}</span
              >{#if tags(job).length}<span class="tags"
                  >{#each tags(job) as tag}<span class="tag">{tag}</span>{/each}</span
                >{/if}</span
            >
            {#if side[0] || side[1]}
              <span class="job-side">
                {#if side[0]}<span class="job-match" title="Ähnlichkeit zur Suche">{side[0]}</span
                  >{/if}
                {#if side[1]}<span
                    class="job-age"
                    title={job.posted_at ? "Veröffentlicht" : "Zuerst gesehen"}>{side[1]}</span
                  >{/if}
              </span>
            {/if}
          </a>
          {#if job.alternatives?.length}
            <details class="other-locations">
              <summary
                >+ {job.alternatives.length}
                {job.alternatives.length === 1 ? "weiterer Standort" : "weitere Standorte"}</summary
              >
              {#each job.alternatives as other (other.id)}
                <a href={`/jobs/${other.id}`}>{other.location_text}</a>
              {/each}
            </details>
          {/if}
        </li>{:else}<li class="empty">
          <strong>Keine passenden Stellen.</strong>
          <p>Probiere andere Begriffe oder weniger Filter.</p>
          <a class="btn btn-soft" href={view.reset_url}
            ><Icon name="reset" />Alle Filter zurücksetzen</a
          >
        </li>{/each}
    </ol>
    {#if view.results.length}<div class="list-foot">
        <p class="small" role="status">
          {#if view.has_more}{number(view.results.length)} von {number(view.candidate_count)} angezeigt.
            {#if loadingMore}Weitere werden geladen …{/if}{:else}Alle
            {number(view.results.length)} angezeigt.{/if}
        </p>
        {#if moreError}<p class="small search-error" role="alert">{moreError}</p>{/if}
        {#if view.has_more}<button
            disabled={loadingMore}
            class="btn btn-sm btn-soft"
            type="button"
            onclick={onMore}>Mehr laden</button
          >{/if}
      </div>{/if}
  </div>
  <section class="preview-pane" aria-label="Vorschau">
    {#if view.selected_job}<JobPreview job={view.selected_job} />{:else}<p
        class="card preview-empty"
      >
        Wähle eine Stelle aus der Liste, um Details zu sehen.
      </p>{/if}
  </section>
</section>
