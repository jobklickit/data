<script lang="ts">
  import type { SearchView } from "../lib/types";
  import { searchURL } from "../lib/filters";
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
  let sentinel = $state<HTMLElement>();
  // Built here, not taken from the server: rows appended by scrolling must keep page 1's URL.
  const href = (id: string, detail: string) =>
    small ? detail : searchURL(view.filters, { selected: id });
  function navigate(event: MouseEvent, url: string) {
    if (event.button || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    onNavigate(url);
  }
  // Infinite list: the next page loads when the end of the list scrolls into view.
  $effect(() => {
    if (
      !sentinel ||
      !view.has_more ||
      loadingMore ||
      moreError ||
      !("IntersectionObserver" in window)
    )
      return;
    const observer = new window.IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting)) onMore();
      },
      { rootMargin: "400px" },
    );
    observer.observe(sentinel);
    return () => observer.disconnect();
  });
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
        <li>
          <a
            id={`job-${job.id}`}
            class="job-row"
            href={href(job.id, job.detail_url)}
            aria-current={!small && view.selected_job?.id === job.id ? "true" : undefined}
            onclick={(event) => navigate(event, href(job.id, job.detail_url))}
          >
            <span class="job-main"
              ><span class="job-title">{job.title}</span><span class="job-sub"
                >{job.company_name}, {job.location_label}</span
              >{#if tags(job).length}<span class="tags"
                  >{#each tags(job) as tag}<span class="tag">{tag}</span>{/each}</span
                >{/if}</span
            >
            <span class="job-side"
              >{#if side[0]}<span class="job-match" title="Ähnlichkeit zur Suche">{side[0]}</span
                >{/if}<span
                class="job-age"
                title={job.posted_at ? "Veröffentlicht" : "Zuerst gesehen"}>{side[1]}</span
              ></span
            >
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
    {#if view.results.length}<div class="list-foot" bind:this={sentinel}>
        <p class="small" role="status">
          {#if view.has_more}{number(view.results.length)} von {number(view.candidate_count)} angezeigt.
            {loadingMore ? "Weitere werden geladen …" : "Beim Scrollen lädt mehr."}{:else}Alle
            {number(view.results.length)} angezeigt.{/if}
        </p>
        {#if moreError}<p class="small search-error" role="alert">{moreError}</p>{/if}
        {#if view.has_more && !loadingMore}<button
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
