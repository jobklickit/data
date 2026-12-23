<script lang="ts">
  import { groupJobs, describeGroup, groupLocation, location } from "../lib/jobGroups";
  import type { JobView, SearchView } from "../lib/types";
  import { compactParams } from "../lib/filters";
  import JobPreview, { age, boosted, match, tags } from "./JobPreview.svelte";
  import { hidden } from "../lib/preferences.svelte";
  import Icon from "./Icon.svelte";
  import Logo from "./Logo.svelte";
  import { SvelteMap, SvelteSet } from "svelte/reactivity";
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
  let compact = $state(true);
  // Jobs rejected for distance, experience, employer or contract stay out of this browser's list.
  const results = $derived(
    view.results.flatMap((job) => {
      const [head, ...rest] = [job, ...(job.alternatives ?? [])].filter((j) => !hidden(j.id));
      return head ? [{ ...head, alternatives: rest }] : [];
    }),
  );
  const byTitle = $derived(groupJobs(results));
  const groups = $derived(
    compact ? byTitle : results.map((job) => [job, ...(job.alternatives ?? [])]),
  );
  const active = $derived(
    groups.find((group) => group.some((job) => job.id === view.selected_job?.id)),
  );
  const position = $derived(
    active && active.length > 1
      ? `${active.findIndex((job) => job.id === view.selected_job?.id) + 1} von ${active.length} ähnlichen Stellen`
      : "",
  );

  // Long groups show five vacancies, the selected one and a search field.
  const everything = new SvelteSet<string>();
  const queries = new SvelteMap<string, string>();
  function visible(group: JobView[], key: string) {
    const query = queries.get(key)?.trim().toLowerCase();
    if (query)
      return group.filter((job) =>
        [job.title_variant, job.title, job.company_name, ...job.location_names]
          .join(" ")
          .toLowerCase()
          .includes(query),
      );
    if (group.length <= 5 || everything.has(key)) return group;
    return group.filter((job, i) => i < 5 || job.id === view.selected_job?.id);
  }
  function openGroup() {
    if (!active) return;
    expanded.add(active[0].id);
    everything.add(active[0].id);
  }

  // Opening a group on a wide screen also previews its first vacancy.
  function toggle(first: JobView, open: boolean) {
    if (open) return expanded.delete(first.id);
    expanded.add(first.id);
    if (!small) onNavigate(jobLink(first.select_url));
  }

  // Reveal deep links and browser history selections, but allow a manual collapse.
  $effect(() => {
    if (selected && active && active.length > 1 && active.some((job) => job.id === selected))
      expanded.add(active[0].id);
  });
</script>

{#snippet heading(title: string, subtitle: string, labels: string[], why = "")}
  <span class="job-main">
    <span class="job-title">{title}</span>
    <span class="job-sub">{subtitle}</span>
    {#if why}<span class="why"><Icon name="up" strokeWidth={3} />{why}</span>{/if}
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
      {@const place = (multi ? job.company_name + ", " : "") + groupLocation(job)}
      {@const extras = [
        job.title_variant ? place : "",
        ...tags(job).filter((tag) => !common.includes(tag)),
      ].filter(Boolean)}
      <span class="job-main"
        ><span class="sr-only">{job.title}, </span>{job.title_variant || place}{#if extras.length}<span
            class="vacancy-extra">, {extras.join(", ")}</span
          >{/if}</span
      >
    {:else}
      <Logo src={job.logo} name={job.company_name} />
      {@render heading(job.title, job.company_name + ", " + location(job), tags(job), boosted(job))}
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
    {#if byTitle.length < results.length}
      <label class="compact-results"
        >Gleiche Stellen auch über Firmen hinweg bündeln<input
          type="checkbox"
          role="switch"
          class="switch"
          bind:checked={compact}
        /></label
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
              onclick={() => toggle(first, open)}
            >
              {#if summary.multi}<Logo />{:else}<Logo
                  src={first.logo}
                  name={first.company_name}
                />{/if}
              {@render heading(
                first.family_title || first.title,
                summary.label,
                common,
                group.map(boosted).find(Boolean),
              )}
              <span class="job-side">
                {#if summary.score}<span class="job-match" title="Ähnlichkeit zur Suche"
                    >{summary.score}</span
                  >{/if}
                <span class="group-count">{group.length} Stellen <Icon name="down" /></span>
              </span>
            </button>
            <div class="vacancies" id={`group-${first.id}`} hidden={!open}>
              {#if open}
                {@const shown = visible(group, first.id)}
                {#if group.length > 10}<label class="group-search"
                    ><Icon name="search" /><span class="sr-only">In {group.length} Stellen suchen</span
                    ><input
                      type="search"
                      placeholder={`In ${group.length} Stellen suchen`}
                      value={queries.get(first.id) ?? ""}
                      oninput={(event) => queries.set(first.id, event.currentTarget.value)}
                    /></label
                  >{/if}
                <ol>
                  {#each shown as job (job.id)}
                    <li>{@render vacancy(job, common, summary.multi)}</li>
                  {/each}
                </ol>
                {#if !shown.length}<p class="small group-empty">
                    Keine Stelle in dieser Gruppe passt zur Suche.
                  </p>{/if}
                {#if shown.length < group.length && !queries.get(first.id)}<button
                    type="button"
                    class="link-button"
                    onclick={() => everything.add(first.id)}>Alle {group.length} anzeigen</button
                  >{/if}
              {/if}
            </div>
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
    {#if view.selected_job}<JobPreview
        job={view.selected_job}
        filters={view.filters}
        group={position}
        onGroup={openGroup}
      />{:else}<p
        class="card preview-empty"
      >
        Wähle eine Stelle aus der Liste, um Details zu sehen.
      </p>{/if}
  </section>
</section>
