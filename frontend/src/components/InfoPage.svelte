<script lang="ts">
  import type { Config } from "../lib/types";
  let { pages }: { pages: Config["info_pages"] } = $props();
</script>

{#each Object.entries(pages) as [id, page], i (id)}
  <svelte:element this={i ? "h2" : "h1"} {id}>{page.title}</svelte:element>
  <p class="info-content">
    {#each page.content.split(/(https:\/\/[^\s)]+)/) as part, j}{#if j % 2}<a href={part}>{part}</a
        >{:else}{part}{/if}{/each}
  </p>
  {#if !i}<p>
      <a href="/statistik">Statistik</a>, <a href="/api">API</a>, <a href="/docs/">Hilfe</a>
    </p>{/if}
{/each}

<style>
  .info-content {
    white-space: pre-line;
  }
</style>
