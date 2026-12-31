<script lang="ts">
  import { groupJobs, describeGroup, groupLocation, location } from "../lib/jobGroups";
  import type { JobView, SearchView } from "../lib/types";
  import { compactParams, searchURL } from "../lib/filters";
  import JobPreview, { age, match, tags } from "./JobPreview.svelte";
  import Icon from "./Icon.svelte";
  import Logo from "./Logo.svelte";
  import Sheet from "./Sheet.svelte";
  import { SvelteMap, SvelteSet } from "svelte/reactivity";

  const STEP = 10; // entries shown at a time
  const GAP = 24; // px between the jobs of a group in the sheet, as in app.css
  let {
    view,
    expanded,
    selected,
    onNavigate,
    onMore,
    loadingMore,
    moreError,
    small,
    sheet,
  }: {
    view: SearchView;
    expanded: Set<string>;
    selected: string | null;
    onNavigate: (url: string, replace?: boolean) => void;
    onMore: () => void;
    loadingMore: boolean;
    moreError: string;
    small: boolean;
    sheet: boolean; // small screens: the selected job lies over the list
  } = $props();
  let opened = false; // by a tap here, so one step back in the history closes it again
  function closeSheet() {
    if (opened) window.history.back();
    else onNavigate(searchURL(view.filters));
    opened = false;
  }
  // The server knows which page contains each job, including appended results.
  function jobLink(link: string) {
    const [path, query] = link.split("?");
    const compact = compactParams(new URLSearchParams(query)).toString();
    return compact ? path + "?" + compact : path;
  }
  function navigate(event: MouseEvent, url: string) {
    if (event.button || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    opened = small;
    onNavigate(url);
  }
  const number = (value: number) => value.toLocaleString("de-DE");
  let compact = $state(true);
  const results = $derived(view.results);
  const byTitle = $derived(groupJobs(results));
  const groups = $derived(
    compact ? byTitle : results.map((job) => [job, ...(job.alternatives ?? [])]),
  );
  const active = $derived(
    groups.find((group) => group.some((job) => job.id === view.selected_job?.id)),
  );
  // Ten at a time, or as many as it takes to reach the selected job.
  let limit = $state(STEP);
  const reach = $derived(
    selected && active ? Math.ceil((groups.indexOf(active) + 1) / STEP) * STEP : 0,
  );
  const listed = $derived(groups.slice(0, Math.max(limit, reach)));
  const more = $derived(listed.length < groups.length || view.has_more);
  // The server counts a job in several towns once, so the text below the list does too.
  const listedJobs = $derived.by(() => {
    const ids = new Set(listed.flat().map((job) => job.id));
    return results.filter((job) => ids.has(job.id)).length;
  });
  function showMore() {
    limit = listed.length + STEP;
    // Loaded in larger parts: bundling needs more jobs than are shown.
    if (limit > groups.length && view.has_more) onMore();
  }
  const position = $derived(
    active && active.length > 1
      ? `${active.findIndex((job) => job.id === view.selected_job?.id) + 1} von ${active.length} ähnlichen Stellen`
      : "",
  );
  // Closing selects no job any more; the sheet keeps the last one while it slides away.
  let shown = $state.raw<{ job: JobView; group: JobView[] }>();
  $effect.pre(() => {
    if (sheet && view.selected_job)
      shown = { job: view.selected_job, group: active ?? [view.selected_job] };
  });
  // The jobs of a group lie side by side in the sheet: swiping selects, selecting scrolls.
  let slides = $state<HTMLElement>();
  const width = () => ((slides?.firstElementChild as HTMLElement)?.offsetWidth ?? 0) + GAP;
  const current = () => Math.round((slides?.scrollLeft ?? 0) / width());
  function swiped() {
    const job = shown?.group[current()];
    if (sheet && job && job.id !== shown?.job.id) onNavigate(jobLink(job.select_url), true);
  }
  $effect(() => {
    if (!shown || !slides) return;
    const index = shown.group.findIndex((job) => job.id === shown?.job.id);
    if (index !== current()) slides.scrollLeft = index * width();
  });
  // Another job starts at its top.
  const previewed = $derived(view.selected_job?.id);
  const fromTop = (id?: string) => (pane: HTMLElement) => {
    if (id) pane.scrollTop = 0;
  };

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

{#snippet heading(title: string, subtitle: string, labels: string[], note: string, count = "")}
  <span class="job-main">
    <span class="job-title">{title}</span>
    <span class="job-sub"
      >{subtitle}{#if note}<span class="narrow">, {note}</span>{/if}</span
    >
    {#if count}<span class="narrow"
        ><span class="group-count">{count} <Icon name="down" /></span></span
      >{/if}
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
    onclick={(event) => navigate(event, jobLink(job.select_url))}
  >
    {#if common}
      {@const place = (multi ? job.company_name + ", " : "") + groupLocation(job)}
      {@const extras = [
        job.title_variant ? place : "",
        ...tags(job).filter((tag) => !common.includes(tag)),
      ].filter(Boolean)}
      <span class="job-main"
        ><span class="sr-only">{job.title}, </span>{job.title_variant ||
          place}{#if extras.length}<span class="vacancy-extra">, {extras.join(", ")}</span
          >{/if}</span
      >
    {:else}
      <Logo src={job.logo} name={job.company_name} />
      {@render heading(job.title, job.company_name + ", " + location(job), tags(job), date)}
    {/if}
    {#if score || date}
      <span class="job-side">
        {#if score}<span class="job-match" title="Ähnlichkeit zur Suche">{score}</span>{/if}
        {#if date}<span class="job-age" title={job.posted_at ? "Veröffentlicht" : "Zuerst gesehen"}
            >{date}</span
          >{/if}
      </span>
    {/if}
    {#if !common}<span class="narrow"><Icon name="right" /></span>{/if}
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
      {#each listed as group (group[0].id)}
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
              {#if summary.multi}<Logo label={summary.employers} />{:else}<Logo
                  src={first.logo}
                  name={first.company_name}
                />{/if}
              {@render heading(
                first.family_title || first.title,
                summary.label,
                common,
                "",
                summary.count,
              )}
              <span class="job-side">
                {#if summary.score}<span class="job-match" title="Ähnlichkeit zur Suche"
                    >{summary.score}</span
                  >{/if}
                <span class="group-count">{summary.count} <Icon name="down" /></span>
              </span>
            </button>
            <div class="vacancies" id={`group-${first.id}`} hidden={!open}>
              {#if open}
                {@const shown = visible(group, first.id)}
                {#if group.length > 10}<label class="group-search"
                    ><Icon name="search" /><span class="sr-only"
                      >In {group.length} Stellen suchen</span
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
        {#if moreError}<p class="small search-error" role="alert">{moreError}</p>{/if}
        {#if more}<button
            aria-busy={loadingMore}
            class="btn btn-soft"
            type="button"
            onclick={showMore}>{loadingMore ? "Lädt …" : "Weitere Stellen laden"}</button
          >{/if}
        <p class="small" role="status">
          <strong
            >{more
              ? `${number(listedJobs)} von ${number(view.candidate_count)} angezeigt`
              : `Alle ${number(listedJobs)} angezeigt`}</strong
          >. Ähnliche Anzeigen sind gebündelt.
        </p>
      </div>{/if}
  </div>
  {#if small}
    <Sheet class="job-sheet" aria-label="Stelle" open={sheet} onClose={closeSheet}>
      {#if shown}
        <button
          type="button"
          class="btn btn-soft btn-icon sheet-close"
          aria-label="Schließen"
          onclick={closeSheet}><Icon name="x" /></button
        >
        {#if shown.group.length > 1}
          {@const { job, group } = shown}
          <div>
            <h3 class="job-card-title">{group[0].family_title || group[0].title}</h3>
            <div
              class="slides"
              role="group"
              aria-label={`${group.length} Stellen`}
              bind:this={slides}
              onscroll={swiped}
            >
              {#each group as member, i (member.id)}<JobPreview
                  job={member}
                  filters={view.filters}
                  sheet
                  slide={`${i + 1} / ${group.length}`}
                />{/each}
            </div>
            <div class="dots" aria-hidden="true">
              {#each group as member (member.id)}<span class:on={member.id === job.id}
                ></span>{/each}
            </div>
          </div>
        {:else}<JobPreview job={shown.job} filters={view.filters} sheet />{/if}
      {/if}
    </Sheet>
  {:else}<section class="preview-pane" aria-label="Vorschau" {@attach fromTop(previewed)}>
      {#if view.selected_job}<JobPreview
          job={view.selected_job}
          filters={view.filters}
          group={position}
          onGroup={openGroup}
        />{:else}<p class="card preview-empty">
          Wähle eine Stelle aus der Liste, um Details zu sehen.
        </p>{/if}
    </section>{/if}
</section>
