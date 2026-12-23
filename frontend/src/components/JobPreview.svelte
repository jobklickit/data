<script lang="ts" module>
  import type { Filters, JobView } from "../lib/types";
  import { bookmarks } from "../lib/bookmarks.svelte";
  const known = (label: string | null | undefined) => (label && label !== "k. A." ? label : "");
  // "heute", "gestern", "vor 3 Tagen": since the ad was posted, else since we first saw it.
  export const age = (job: JobView, now = new Date()) => ago(job.posted_at || job.first_seen_at, now);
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
  // The search moved this job up because it resembles jobs saved in this browser.
  export function boosted(job: JobView) {
    if (!(job.ranking?.preference_move && job.ranking.preference_move > 0)) return "";
    const saved = Math.min(bookmarks.items.length, 30);
    return saved === 1 ? "Ähnlich wie 1 gemerkte Stelle" : `Ähnlich wie ${saved} gemerkte Stellen`;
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
  import { bookmarked, preferences, reasons, reject, type Reason } from "../lib/preferences.svelte";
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
    onGroup,
  }: {
    job: JobView;
    filters: Filters;
    group?: string;
    standalone?: boolean;
    onGroup?: () => void;
  } = $props();
  // The current search, narrowed to this employer.
  const companyHref = $derived(
    searchURL(filters, { companies: [...new Set([...filters.companies, job.company_name])], page: 1 }),
  );
  let asking = $state(false);
  const rejection = $derived(preferences.ratings[job.id]);
  const why = $derived(boosted(job));
  function date(value: string) {
    const parsed = new Date(value);
    return Number.isFinite(parsed.getTime())
      ? new Intl.DateTimeFormat("de-DE", { day: "numeric", month: "long", year: "numeric" }).format(
          parsed,
        )
      : "unbekannt";
  }
  const facts = $derived(
    [
      ["Ähnlichkeit zur Suche", match(job)],
      [job.posted_at ? "Veröffentlicht" : "Zuerst gesehen", age(job)],
      ["Zuletzt geprüft", ago(job.last_seen_at) || date(job.last_seen_at)],
      ["Studium", known(job.degree_label) === "Keine Angabe" ? "" : job.degree_label],
      ["Ort", job.location_names.length > 1 ? job.location_names.join(", ") : location(job)],
      ["Gruppe", group],
      ["Arbeitsmodell", known(job.remote_label)],
      [
        "Anstellung",
        [job.offer_type !== "job" ? job.offer_label : "", known(job.employment_label)]
          .filter(Boolean)
          .join(", "),
      ],
      ["Gehalt", known(job.salary_label)],
    ].filter(([, value]) => value),
  );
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

<article class="card job-card" aria-labelledby={`title-${job.id}`}>
  <div>
    {#if standalone}<h1 id={`title-${job.id}`}>{job.title}</h1>{:else}<h3
        class="job-card-title"
        id={`title-${job.id}`}
      >
        <a href={job.canonical_url} target="_blank" rel="noopener noreferrer">{job.title}</a>
      </h3>{/if}
    <p class="company">
      {#if job.logo}<Logo src={job.logo} name={job.company_name} />{/if}<span
        ><a href={companyHref} title="Nur Stellen dieses Arbeitgebers zeigen"
          ><strong>{job.company_name}</strong></a
        >, {location(job)}</span
      >
    </p>
    {#if why}<p class="why"><Icon name="up" strokeWidth={3} />{why}</p>{/if}
  </div>
  {#snippet original()}<a
      class="btn btn-soft"
      href={job.canonical_url}
      target="_blank"
      rel="noopener noreferrer"
      >Originalanzeige<span class="sr-only">: {job.title} (öffnet neuen Tab)</span><Icon
        name="external"
      /></a
    >{/snippet}
  {#if rejection}
    <div class="rejected">
      <p><strong>Als unpassend markiert:</strong> {reasons[rejection.reason]}</p>
      <button type="button" class="btn btn-soft btn-sm" onclick={() => reject(job.id, job.title)}
        >Rückgängig</button
      >{@render original()}
    </div>
  {:else}
    <div class="job-actions">
      <BookmarkButton
        job={job.bookmark_data}
        onSave={() => bookmarked(() => removeBookmark(job.id))}
      /><button
        type="button"
        class="btn btn-soft"
        aria-expanded={asking}
        aria-controls={`reasons-${job.id}`}
        onclick={() => (asking = !asking)}>Passt nicht</button
      >{@render original()}
      {#if job.similar_url}
        <a class="btn btn-soft" href={job.similar_url}>Mehr wie diese Stelle</a>
      {/if}
    </div>
    {#if asking}
      <div class="reasons" id={`reasons-${job.id}`}>
        <p class="reasons-title">Was passt nicht?</p>
        <div class="reason-chips">
          {#each Object.entries(reasons) as [key, label] (key)}<button
              type="button"
              class="chip"
              onclick={() => {
                asking = false;
                reject(job.id, job.title, key as Reason);
              }}>{label}</button
            >{/each}
        </div>
        <p class="small">
          Nur „Aufgaben“ ändert die Sortierung. Die anderen Gründe filtern lokal in diesem
          Browser.
        </p>
      </div>
    {/if}
  {/if}
  {#if preferences.warning}<p role="alert">{preferences.warning}</p>{/if}
  <dl class="facts">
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
  </dl>
  {#if job.snippet}<section class="job-text">
      <h2>Aus der Anzeige</h2>
      <p>{job.snippet}</p>
    </section>{/if}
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
      >Übernehmen<span class="sr-only">: {job.title} in jobklick.it</span></a
    >
  </div>
  <p class="small source">
    Quelle: {job.source}, zuletzt dort gesehen am
    <time datetime={job.last_seen_at}>{date(job.last_seen_at)}</time>.
    <a href={reportHref}>Stelle melden<span class="sr-only">: {job.title}</span></a>
  </p>
</article>
