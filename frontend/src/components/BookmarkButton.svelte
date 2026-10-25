<script lang="ts">
  import type { Bookmark } from '../lib/types';
  import { isBookmarked, toggleBookmark } from '../lib/bookmarks.svelte';
  import { validateBookmark } from '../lib/bookmarks';
  let { job }: { job: Bookmark } = $props();
  const valid = $derived(validateBookmark(job));
  const saved = $derived(isBookmarked(job.id));
</script>

<button type="button" class="bookmark-toggle" aria-pressed={saved} disabled={!valid}
  aria-label={`${saved ? 'Aus Merkliste entfernen' : 'Stelle merken'}: ${job.title}`}
  title={saved ? 'Aus Merkliste entfernen' : 'In diesem Browser merken'}
  onclick={(event) => { event.stopPropagation(); toggleBookmark(job); }}>
  <img class="app-icon bookmark-icon" src={`/static/vendor/fugue/${saved ? 'bookmark' : 'bookmark--plus'}.png`} width="16" height="16" alt="" aria-hidden="true" draggable="false" />
  <span class="bookmark-label">{saved ? 'Gemerkt' : 'Merken'}</span>
</button>
