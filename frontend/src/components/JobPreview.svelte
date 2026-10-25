<script lang="ts">
  import type { JobView } from '../lib/types';
  import BookmarkButton from './BookmarkButton.svelte';
  import Icon from './Icon.svelte';
  let { job, standalone = false }: { job: JobView; standalone?: boolean } = $props();
  function date(value: string) {
    const parsed = new Date(value);
    return Number.isFinite(parsed.getTime()) ? new Intl.DateTimeFormat('de-DE', { day: '2-digit', month: '2-digit', year: 'numeric' }).format(parsed) : '—';
  }
</script>

<article class={standalone ? 'job-detail' : 'preview-body card'} aria-labelledby={standalone ? 'job-title' : undefined}>
  <div class="preview-heading">
    {#if standalone}<h1 id="job-title">{job.title}</h1>{:else}<h3><a href={job.canonical_url} rel="noopener noreferrer">{job.title}</a></h3>{/if}
    <p class="company">{job.company_name} · {job.location_label}</p>
  </div>
  {#if job.location_names.length > 1 || standalone}
    <details class="job-locations" open={standalone}><summary>Alle {job.location_names.length} Standorte</summary><ul>{#each job.location_names as city}<li>{city}</li>{:else}<li>Nicht angegeben</li>{/each}</ul></details>
  {/if}
  <dl class="preview-facts sunken">
    {#if !standalone}<dt><Icon name="star" />Passung</dt><dd>{job.rank_label}</dd>{/if}
    <dt><Icon name="computer" />Arbeitsmodell</dt><dd>{job.remote_label}</dd>
    <dt><Icon name="briefcase" />Anstellung</dt><dd>{job.offer_label}{#if job.employment_label} · {job.employment_label}{/if}</dd>
    <dt><Icon name="currency-euro" />Gehalt</dt><dd>{job.salary_label}</dd>
    <dt><Icon name="graduation-hat" />Studium</dt><dd>{job.degree_label}</dd>
    <dt><Icon name="database" />Quelle</dt><dd>{job.source} · Zuletzt gesehen am <time datetime={job.last_seen_at}>{date(job.last_seen_at)}</time></dd>
  </dl>
  {#if !standalone && job.ranking_explanation.length}<fieldset class="ranking-reasons etched"><legend><Icon name="question" />Warum dieser Treffer?</legend><ul>{#each job.ranking_explanation as reason}<li>{reason}</li>{/each}</ul></fieldset>{/if}
  <p class="preview-snippet">{job.snippet}</p>
  <div class="preview-actions"><a class="btn btn-default" href={job.canonical_url} rel="noopener noreferrer"><Icon name="application-export" />Originalanzeige öffnen<span class="sr-only">: {job.title}</span></a><BookmarkButton job={job.bookmark_data} />{#if job.similar_url}<a class="btn" href={job.similar_url}><Icon name="briefcase" />Ähnliche Stellen</a>{/if}</div>
  {#if standalone}<p class="hint">Die vollständige Anzeige findest du beim Arbeitgeber.</p>{/if}
</article>
