<script lang="ts">
  import Icon from "./Icon.svelte";
  import type { Bookmark } from "../lib/types";
  import { isBookmarked, toggleBookmark } from "../lib/bookmarks.svelte";
  import { validateBookmark } from "../lib/bookmarks";
  let { job, onSave }: { job: Bookmark; onSave?: () => void } = $props();
  const valid = $derived(validateBookmark(job));
  const saved = $derived(isBookmarked(job.id));
</script>

<button
  type="button"
  class="btn bookmark-toggle"
  aria-pressed={saved}
  disabled={!valid}
  aria-label={`${saved ? "Aus Merkliste entfernen" : "Stelle merken"}: ${job.title}`}
  title={saved ? "Aus Merkliste entfernen" : "In diesem Browser merken"}
  onclick={(event) => {
    event.stopPropagation();
    const saving = !saved;
    toggleBookmark(job);
    if (saving && isBookmarked(job.id)) onSave?.();
  }}
>
  <Icon name="bookmark" />
  {saved ? "Gemerkt" : "Merken"}
</button>
