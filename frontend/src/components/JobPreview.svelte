<script lang="ts" module>
  import type { Filters, JobView } from "../lib/types";
  const known = (label: string | null | undefined) => (label && label !== "k. A." ? label : "");
  // "heute", "gestern", "vor 3 Tagen": since the ad was posted, else since we first saw it.
  export const age = (job: JobView, now = new Date()) =>
    ago(job.posted_at || job.first_seen_at, now);
  export function ago(value: string, now = new Date()) {
    const since = new Date(value);
    if (!Number.isFinite(since.getTime())) return "";
    const day = (value: Date) => Date.UTC(value.getFullYear(), value.getMonth(), value.getDate());
    const days = (day(now) - day(since)) / 86_400_000;
    // Employers can reuse an old posting for a new intake. Only highlight recent dates.
    if (days < 0 || days > 30) return "";
    return days === 0 ? "heute" : days === 1 ? "gestern" : `vor ${days} Tagen`;
  }
  // Similarity of the semantic search, when the hit came from it; never a rank as a percent.
  export function match(job: JobView) {
    const value = job.ranking?.similarity;
    return typeof value === "number" ? `${Math.round(value * 100)} %` : "";
  }
  export function tags(job: JobView) {
    return [
      job.degree_label === "Nicht erforderlich" ? "Ohne Studium" : "",
      job.offer_type !== "job" ? job.offer_label : "",
      known(job.employment_label),
      known(job.remote_label),
      known(job.salary_label),
    ].filter(Boolean);
  }
</script>

<script lang="ts">
  import { searchURL } from "../lib/filters";
  import { location } from "../lib/jobGroups";
  import { removeBookmark } from "../lib/bookmarks.svelte";
  import { bookmarked, preferences } from "../lib/preferences.svelte";
  import BookmarkButton from "./BookmarkButton.svelte";
  import Icon from "./Icon.svelte";
  import Logo from "./Logo.svelte";
  import { jobklickApp } from "../lib/jobklick";
  import { CONTACT } from "./EmployerMailPage.svelte";
  let {
    job,
    filters,
    group = "",
    standalone = false,
    sheet = false,
    slide = "",
    onGroup,
  }: {
    job: JobView;
    filters: Filters;
    group?: string;
    standalone?: boolean; // the job's own page
    sheet?: boolean; // over the list: shorter, with the actions at the end
    slide?: string; // "2 / 11" in a sheet whose title the whole group shares
    onGroup?: () => void;
  } = $props();
  // The current search, narrowed to this employer.
  const companyHref = $derived(
    searchURL(filters, {
      companies: [...new Set([...filters.companies, job.company_name])],
      page: 1,
    }),
  );
  // What the sheet says in one line instead of a table.
  const summary = $derived(
    [
      slide && job.title_variant,
      job.degree_label === "Erforderlich" && "Studium erforderlich",
      ...tags(job).filter((tag) => tag !== "Ohne Studium"),
    ]
      .filter(Boolean)
      .join(", "),
  );
  function date(value: string) {
    const parsed = new Date(value);
    return Number.isFinite(parsed.getTime())
      ? new Intl.DateTimeFormat("de-DE", { day: "numeric", month: "long", year: "numeric" }).format(
          parsed,
        )
      : "unbekannt";
  }
  // "generic" is our word for an employer's own site; its address says where the ad is.
  const source = $derived(
    job.source === "generic" && URL.canParse(job.canonical_url)
      ? new URL(job.canonical_url).hostname.replace(/^www\./, "")
      : job.source,
  );
  const facts = $derived(
    [
      [job.posted_at ? "Veröffentlicht" : "Zuerst gesehen", age(job)],
      ["Zuletzt geprüft", ago(job.last_seen_at) || date(job.last_seen_at)],
      ["Studium", job.degree_label === "Erforderlich" ? job.degree_label : ""],
      // One place stands beside the employer already; the job's own page lists several below.
      ["Orte", !standalone && job.location_names.length > 1 ? job.location_names.join(", ") : ""],
      ["Gruppe", group],
      ["Arbeitsmodell", known(job.remote_label)],
      [
        "Anstellung",
        [job.offer_type !== "job" ? job.offer_label : "", known(job.employment_label)]
          .filter(Boolean)
          .join(", "),
      ],
      ["Gehalt", known(job.salary_label)],
    ].filter(([label, value]) => value && (!sheet || label === "Orte")),
  );
  const reportHref = $derived(
    `mailto:${CONTACT}?${new URLSearchParams({
      subject: `Stelle melden: ${job.title}`,
      body: `Stelle: ${job.title} (${job.company_name})\nID: ${job.id}\nAnzeige: ${job.canonical_url}\n\nWas stimmt nicht? (abgelaufen, falsche Angaben, unseriös …)\n`,
    })
      .toString()
      .replaceAll("+", "%20")}`,
  );
</script>

{#snippet original()}<a
    class="btn btn-soft"
    href={job.canonical_url}
    target="_blank"
    rel="noopener noreferrer"
    ><span class="wide">Originalanzeige</span><span class="narrow">Anzeige</span><span
      class="sr-only">: {job.title} (öffnet neuen Tab)</span
    ><Icon name="external" /></a
  >{/snippet}

{#snippet actions()}
  <div class="job-actions">
    <BookmarkButton
      job={job.bookmark_data}
      onSave={() => bookmarked(() => removeBookmark(job.id))}
    />{@render original()}
  </div>
  {#if preferences.warning}<p role="alert">{preferences.warning}</p>{/if}
{/snippet}

{#snippet text()}{#if job.snippet}<section class="job-text">
      <h2>Aus der Anzeige</h2>
      <p>
        {job.snippet}{#if job.snippet.endsWith("…")}{" "}<a
            href={job.canonical_url}
            target="_blank"
            rel="noopener noreferrer"
            >Mehr<span class="sr-only">
              in der Originalanzeige: {job.title} (öffnet neuen Tab)</span
            ></a
          >{/if}
      </p>
    </section>{/if}{/snippet}

<article
  class="card job-card"
  aria-labelledby={slide ? undefined : `title-${job.id}`}
  aria-label={slide ? `${slide}, ${job.company_name}` : undefined}
>
  <header>
    {#if standalone}<h1 id={`title-${job.id}`}>{job.title}</h1>{:else if !slide}<h3
        class="job-card-title"
        id={`title-${job.id}`}
      >
        {#if sheet}{job.title}{:else}<a
            href={job.canonical_url}
            target="_blank"
            rel="noopener noreferrer">{job.title}</a
          >{/if}
      </h3>{/if}
    <div class="job-head">
      <Logo src={job.logo} name={job.company_name} />
      <div>
        <p class="company">
          <a href={companyHref} title="Nur Stellen dieses Arbeitgebers zeigen"
            ><strong>{job.company_name}</strong></a
          >, {location(job)}{#if sheet && age(job)}, {age(job)}{/if}
        </p>
        {#if sheet && summary}<p class="small">{summary}</p>{/if}
      </div>
      {#if slide}<span class="slide-count">{slide}</span>{/if}
    </div>
  </header>
  {#if !sheet}{@render actions()}{/if}
  {#if facts.length}<dl class="facts">
      {#each facts as [label, value] (label)}<div>
          <dt>{label}</dt>
          <dd>
            {#if label === "Gruppe" && onGroup}<button
                type="button"
                class="link-button"
                onclick={onGroup}>{value}</button
              >{:else}{value}{/if}
          </dd>
        </div>{/each}
    </dl>{/if}
  {#if sheet}{@render text()}{/if}
  <a class="btn btn-soft btn-sm similar" href={job.similar_url}
    ><Icon name="search" />Ähnliche Stellen suchen</a
  >
  {#if !sheet}{@render text()}{/if}
  {#if standalone && job.location_names.length > 1}<details class="job-locations" open>
      <summary>Alle {job.location_names.length} Standorte</summary>
      <ul>
        {#each job.location_names as city}<li>{city}</li>{/each}
      </ul>
    </details>{/if}
  <div class="teaser">
    <div>
      <strong>Passt die Stelle zu dir?</strong>
      <span>Mit einem Konto bei jobklick.it siehst du deine Passung.</span>
    </div>
    <a
      class="btn btn-sm btn-marker"
      href={`${jobklickApp}/jobs/new?url=${encodeURIComponent(job.canonical_url)}`}
      >Passung anzeigen<span class="sr-only">: {job.title} in jobklick.it</span></a
    >
  </div>
  <p class="small source">
    Quelle: {source}, zuletzt dort gesehen am
    <time datetime={job.last_seen_at}>{date(job.last_seen_at)}</time>.
    <a href={reportHref}>Stelle melden<span class="sr-only">: {job.title}</span></a>
  </p>
  {#if sheet}{@render actions()}{/if}
</article>
