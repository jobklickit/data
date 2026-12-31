<script lang="ts">
  import { tick } from "svelte";
  import { bookmarks, removeBookmark } from "../lib/bookmarks.svelte";
  import { preferences, setPersonalization } from "../lib/preferences.svelte";
  import Icon from "./Icon.svelte";
  let root = $state<HTMLElement>();
  async function remove(id: string, index: number) {
    removeBookmark(id);
    await tick();
    const remaining = root?.querySelectorAll<HTMLButtonElement>(".bookmark-remove");
    if (remaining?.length) remaining[Math.min(index, remaining.length - 1)].focus();
    else root?.querySelector<HTMLAnchorElement>(".bookmarks-empty a")?.focus();
  }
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
</script>

<section class="bookmarks-view" aria-labelledby="bookmarks-heading" bind:this={root}>
  <h1 id="bookmarks-heading">Merkliste</h1>
  <p>
    Deine gemerkten Stellen bleiben in diesem Browser. Für die Sortierung schickt die Suche nur die
    Kennungen der letzten 30 mit, wenn du das möchtest.
  </p>
  <p class="hint">
    Die Angaben sind Momentaufnahmen beim Merken. Eine Anzeige kann inzwischen geändert oder
    geschlossen sein. Prüfe die Verfügbarkeit auf der Originalseite.
  </p>
  <label class="sort-switch"
    >Ähnliche Stellen in der Suche weiter oben zeigen<input
      type="checkbox"
      role="switch"
      class="switch"
      checked={preferences.enabled}
      onchange={(event) => setPersonalization(event.currentTarget.checked)}
    /></label
  >
  <p class="bookmarks-summary" aria-live="polite">
    {bookmarks.items.length} gemerkte Stellen, maximal 200
  </p>
  {#if bookmarks.warning}<p class="bookmark-status" role="status">{bookmarks.warning}</p>{/if}
  {#if bookmarks.items.length}
    <ol class="bookmarks-list">
      {#each bookmarks.items as job, index (job.id)}<li>
          <article class="bookmark-card">
            <h2>{job.title}</h2>
            <p class="company">
              <strong>{job.company_name}</strong>, {job.location_text || "Ort nicht angegeben"}
            </p>
            <p class="hint">
              Zuletzt im Index gesehen (Stand beim Merken): <time datetime={job.last_seen_at}
                >{date(job.last_seen_at)}</time
              >
            </p>
            <div class="bookmark-actions">
              <a
                class="btn btn-sm"
                href={job.canonical_url}
                target="_blank"
                rel="noopener noreferrer"
                >Originalanzeige öffnen<span class="sr-only"> (öffnet neuen Tab)</span><Icon
                  name="external"
                /></a
              ><button
                type="button"
                class="btn btn-sm btn-soft bookmark-remove"
                aria-label={`Aus Merkliste entfernen: ${job.title}`}
                onclick={() => remove(job.id, index)}><Icon name="trash" />Entfernen</button
              >
            </div>
          </article>
        </li>{/each}
    </ol>
  {:else}<div class="bookmarks-empty">
      <h2>Noch keine Stellen gemerkt</h2>
      <p>Mit „Merken“ kannst du Stellen aus der Suche hier ablegen.</p>
      <a class="btn btn-soft" href="/">Zur Suche</a>
    </div>{/if}
</section>
