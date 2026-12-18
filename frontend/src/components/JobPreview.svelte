<script lang="ts" module>
  import type { JobView } from "../lib/types";
  const known = (label: string | null | undefined) => (label && label !== "k. A." ? label : "");
  // "heute", "gestern", "vor 3 Tagen": since the ad was posted, else since we first saw it.
  export function age(job: JobView, now = new Date()) {
    const since = new Date(job.posted_at || job.first_seen_at);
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
  import { location } from "../lib/jobGroups";
  import Rating from "./Rating.svelte";
  import BookmarkButton from "./BookmarkButton.svelte";
  import Icon from "./Icon.svelte";
  import { jobklickApp } from "../lib/jobklick";
  import { CONTACT } from "./EmployerMailPage.svelte";
  let {
    job,
    group = "",
    standalone = false,
    onGroup,
  }: { job: JobView; group?: string; standalone?: boolean; onGroup?: () => void } = $props();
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
      ["Studium", known(job.degree_label) === "Keine Angabe" ? "" : job.degree_label],
      ["Ort", location(job)],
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
    <p class="company"><strong>{job.company_name}</strong>, {location(job)}</p>
  </div>
  <div class="job-actions">
    <BookmarkButton job={job.bookmark_data} /><a
      class="btn btn-soft"
      href={job.canonical_url}
      target="_blank"
      rel="noopener noreferrer"
      >Originalanzeige<span class="sr-only">: {job.title} (öffnet neuen Tab)</span><Icon
        name="external"
      /></a
    >
    {#if job.similar_url}
      <a class="btn btn-soft" href={job.similar_url}>Mehr wie diese Stelle</a>
    {/if}
  </div>
  <Rating id={job.id} />
  {#if job.ranking?.preference_move}
    <p class="small">
      Deine Bewertungen haben diese Stelle in der Vorauswahl {job.ranking.preference_move > 0
        ? "höher"
        : "niedriger"} eingestuft.
    </p>
  {/if}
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
    Quelle: {job.source}, zuletzt gesehen
    <time datetime={job.last_seen_at}>{date(job.last_seen_at)}</time>.
    <a href={reportHref}>Stelle melden<span class="sr-only">: {job.title}</span></a>
  </p>
</article>
