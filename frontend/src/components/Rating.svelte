<script lang="ts">
  import { preferences, rate, reasons } from "../lib/preferences.svelte";
  let { id }: { id: string } = $props();
  const rating = $derived(preferences.ratings[id]);
  const negative = $derived(Boolean(rating && rating !== "like"));
</script>

<div>
  <div class="job-actions">
    <button
      class="btn btn-soft btn-sm"
      aria-pressed={rating === "like"}
      onclick={() => rate(id, rating === "like" ? undefined : "like")}>Interessant</button
    >
    <button
      class="btn btn-soft btn-sm"
      aria-pressed={negative}
      onclick={() => rate(id, negative ? undefined : "dislike")}>Uninteressant</button
    >
    {#if negative}
      <select
        aria-label="Grund für Ablehnung"
        value={rating}
        onchange={(e) => rate(id, e.currentTarget.value as keyof typeof reasons | "dislike")}
      >
        <option value="dislike">Grund angeben (optional)</option>
        {#each Object.entries(reasons) as [key, label]}<option value={key}>{label}</option>{/each}
      </select>
    {/if}
  </div>
  {#if rating}
    <p class="small" role="status">
      {negative && rating !== "role" && rating !== "dislike"
        ? "Dieser Grund beeinflusst die Sortierung nicht."
        : preferences.enabled
          ? "Gilt ab der nächsten Suche nach Relevanz."
          : "Personalisierung ist ausgeschaltet."}
    </p>
  {/if}
  {#if preferences.warning}<p role="alert">{preferences.warning}</p>{/if}
</div>

<style>
  button[aria-pressed="true"] {
    outline: 2px solid currentColor;
    outline-offset: -2px;
  }
  select {
    max-width: 100%;
    font: inherit;
  }
</style>
