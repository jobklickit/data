<script lang="ts">
  import type { JobView } from "../lib/types";
  import BookmarkButton from "./BookmarkButton.svelte";
  import Icon from "./Icon.svelte";
  import { jobklickOrigin } from "../lib/jobklick";
  import { CONTACT } from "./EmployerMailPage.svelte";
  let { job, standalone = false }: { job: JobView; standalone?: boolean } = $props();
  function date(value: string) {
    const parsed = new Date(value);
    return Number.isFinite(parsed.getTime())
      ? new Intl.DateTimeFormat("de-DE", {
          day: "2-digit",
          month: "2-digit",
          year: "numeric",
        }).format(parsed)
      : "—";
  }
  // ponytail: a mailto like the employer pages; add a reports table only if mail volume hurts.
  const reportHref = $derived(
    `mailto:${CONTACT}?${new URLSearchParams({
      subject: `Stelle melden: ${job.title}`,
      body: `Stelle: ${job.title} (${job.company_name})\nID: ${job.id}\nAnzeige: ${job.canonical_url}\n\nWas stimmt nicht? (abgelaufen, falsche Angaben, unseriös …)\n`,
    })
      .toString()
      .replaceAll("+", "%20")}`,
  );
</script>

<article
  class={standalone ? "job-detail" : "preview-body card"}
  aria-labelledby={standalone ? "job-title" : undefined}
>
  <div class="preview-heading">
    {#if standalone}<h1 id="job-title">{job.title}</h1>{:else}<h3>
        <a href={job.canonical_url} target="_blank" rel="noopener noreferrer">{job.title}</a>
      </h3>{/if}
    <p class="company">{job.company_name} · {job.location_label}</p>
  </div>
  {#if job.location_names.length > 1 || standalone}
    <details class="job-locations" open={standalone}>
      <summary>Alle {job.location_names.length} Standorte</summary>
      <ul>
        {#each job.location_names as city}<li>{city}</li>{:else}<li>Nicht angegeben</li>{/each}
      </ul>
    </details>
  {/if}
  {#if !standalone && job.rank_label !== "—" && job.ranking_explanation.length}<section
      class="ranking-reasons"
      aria-labelledby={`why-${job.id}`}
    >
      <h4 id={`why-${job.id}`}>
        Warum dieser Treffer?<span class="rank-badge">Passung {job.rank_label}</span>
      </h4>
      <ul>
        {#each job.ranking_explanation as reason}<li>{reason}</li>{/each}
      </ul>
    </section>{/if}
  <dl class="preview-facts">
    <dt>Arbeitsmodell</dt>
    <dd>{job.remote_label}</dd>
    <dt>Anstellung</dt>
    <dd>
      {job.offer_label}{#if job.employment_label}{` · ${job.employment_label}`}{/if}
    </dd>
    <dt>Gehalt</dt>
    <dd>{job.salary_label}</dd>
    <dt>Studium</dt>
    <dd>{job.degree_label}</dd>
    <dt>Quelle</dt>
    <dd>
      {job.source} · Zuletzt gesehen am
      <time datetime={job.last_seen_at}>{date(job.last_seen_at)}</time>
    </dd>
  </dl>
  <p class="preview-snippet">{job.snippet}</p>
  <div class="preview-actions">
    <a class="btn btn-primary" href={job.canonical_url} target="_blank" rel="noopener noreferrer"
      >Originalanzeige öffnen<span class="sr-only">: {job.title} (öffnet neuen Tab)</span><Icon
        name="external"
      /></a
    ><BookmarkButton job={job.bookmark_data} />{#if job.similar_url}<a
        class="btn"
        href={job.similar_url}><Icon name="layers" />Ähnliche Stellen</a
      >{/if}
    {#if jobklickOrigin}<a
        class="btn"
        href={`${jobklickOrigin}/jobs/new?url=${encodeURIComponent(job.canonical_url)}`}
        ><Icon name="plus" />In jobklick.it speichern<span class="sr-only">: {job.title}</span></a
      >{/if}
    <a class="btn" href={reportHref}
      ><Icon name="flag" />Stelle melden<span class="sr-only">: {job.title}</span></a
    >
  </div>
  {#if standalone}<p class="hint">Die vollständige Anzeige findest du beim Arbeitgeber.</p>{/if}
</article>
