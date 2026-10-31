<script lang="ts">
  import Icon from "./Icon.svelte";
  import type { Bookmark } from "../lib/types";
  import { isBookmarked, toggleBookmark } from "../lib/bookmarks.svelte";
  import { validateBookmark } from "../lib/bookmarks";
  let { job }: { job: Bookmark } = $props();
  const valid = $derived(validateBookmark(job));
  const saved = $derived(isBookmarked(job.id));
</script>

<button
  type="button"
  class="bookmark-toggle"
  aria-pressed={saved}
  disabled={!valid}
  aria-label={`${saved ? "Aus Merkliste entfernen" : "Stelle merken"}: ${job.title}`}
  title={saved ? "Aus Merkliste entfernen" : "In diesem Browser merken"}
  onclick={(event) => {
    event.stopPropagation();
    toggleBookmark(job);
  }}
>
  <Icon name="bookmark" />
  <span class="bookmark-label">{saved ? "Gemerkt" : "Merken"}</span>
</button>
