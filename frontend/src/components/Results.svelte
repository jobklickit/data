<script lang="ts">
  import { groupJobs, describeGroup, location } from "../lib/jobGroups";
  import type { JobView, SearchView } from "../lib/types";
  import { compactParams } from "../lib/filters";
  import JobPreview, { age, match, tags } from "./JobPreview.svelte";
  import Icon from "./Icon.svelte";
  let {
    view,
    expanded,
    selected,
    onNavigate,
    onMore,
    loadingMore,
    moreError,
    small,
  }: {
    view: SearchView;
    expanded: Set<string>;
    selected: string | null;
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
  let compact = $state(false);
  const byTitle = $derived(groupJobs(view.results));
  const groups = $derived(
    compact ? byTitle : view.results.map((job) => [job, ...(job.alternatives ?? [])]),
  );
  const active = $derived(
    groups.find((group) => group.some((job) => job.id === view.selected_job?.id)),
  );
  const position = $derived(
    active && active.length > 1
      ? `${active.findIndex((job) => job.id === view.selected_job?.id) + 1} von ${active.length} ähnlichen Stellen`
      : "",
  );

  // Reveal deep links and browser history selections, but allow a manual collapse.
  $effect(() => {
    if (selected && active && active.length > 1 && active.some((job) => job.id === selected))
      expanded.add(active[0].id);
  });
</script>

{#snippet heading(job: JobView, subtitle: string, labels: string[])}
  <span class="job-main">
    <span class="job-title">{job.title}</span>
    <span class="job-sub">{subtitle}</span>
    {#if labels.length}<span class="tags"
        >{#each labels as tag}<span class="tag">{tag}</span>{/each}</span
      >{/if}
  </span>
{/snippet}

{#snippet vacancy(job: JobView, common?: string[], multi = false)}
  {@const href = jobLink(small ? job.detail_url : job.select_url)}
  {@const score = match(job)}
  {@const date = age(job)}
  <a
    id={`job-${job.id}`}
    class={common ? "vacancy" : "job-row"}
    {href}
    aria-current={!small && view.selected_job?.id === job.id ? "true" : undefined}
    onclick={(event) => navigate(event, href)}
  >
    {#if common}
      {@const extras = tags(job).filter((tag) => !common.includes(tag))}
      <span class="job-main"
        ><span class="sr-only">{job.title}, </span>{multi ? job.company_name + ", " : ""}{location(
          job,
        )}{#if extras.length}<span class="vacancy-extra">, {extras.join(", ")}</span>{/if}</span
      >
    {:else}
      {@render heading(job, job.company_name + ", " + location(job), tags(job))}
    {/if}
    {#if score || date}
      <span class="job-side">
        {#if score}<span class="job-match" title="Ähnlichkeit zur Suche">{score}</span>{/if}
        {#if date}<span class="job-age" title={job.posted_at ? "Veröffentlicht" : "Zuerst gesehen"}
            >{date}</span
          >{/if}
      </span>
    {/if}
  </a>
{/snippet}

<section id="ergebnisse" class="results-workspace" aria-labelledby="result-title">
  <h2 id="result-title" class="sr-only">
    {view.filters.q ? `Ergebnisse für „${view.filters.q}“` : "Offene Stellen"}
  </h2>
  <div class="card results-list">
    {#if view.error}<p class="search-error" role="alert">{view.error}</p>{/if}
    {#if byTitle.length < view.results.length}
      <label class="compact-results small"
        ><input type="checkbox" bind:checked={compact} /> Gleiche Titel auch über Firmen hinweg bündeln</label
      >
    {/if}
    <ol class="job-list">
      {#each groups as group (group[0].id)}
        {@const first = group[0]}
        {#if group.length === 1}
          <li>{@render vacancy(first)}</li>
        {:else}
          {@const open = expanded.has(first.id)}
          {@const summary = describeGroup(group)}
          {@const common = tags(first).filter((tag) =>
            group.every((job) => tags(job).includes(tag)),
          )}
          <li class="job-group" class:current={!small && active === group}>
            <button
              type="button"
              class="job-row group-toggle"
              aria-expanded={open}
              aria-controls={`group-${first.id}`}
              onclick={() => (open ? expanded.delete(first.id) : expanded.add(first.id))}
            >
              {@render heading(first, summary.label, common)}
              <span class="job-side">
                {#if summary.score}<span class="job-match" title="Ähnlichkeit zur Suche"
                    >{summary.score}</span
                  >{/if}
                <span class="group-count">{group.length} Stellen <Icon name="down" /></span>
              </span>
            </button>
            <ol class="vacancies" id={`group-${first.id}`} hidden={!open}>
              {#if open}{#each group as job (job.id)}
                  <li>{@render vacancy(job, common, summary.multi)}</li>
                {/each}{/if}
            </ol>
          </li>
        {/if}
      {:else}<li class="empty">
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
    {#if view.selected_job}<JobPreview job={view.selected_job} group={position} />{:else}<p
        class="card preview-empty"
      >
        Wähle eine Stelle aus der Liste, um Details zu sehen.
      </p>{/if}
  </section>
</section>
