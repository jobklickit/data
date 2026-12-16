<script lang="ts">
  import Icon from "./Icon.svelte";
  let {
    query = $bindable(""),
    onSearch,
  }: {
    query: string;
    onSearch: () => void;
  } = $props();
  let input: HTMLInputElement;
</script>

<form
  id="search-form"
  class="search-row"
  role="search"
  onsubmit={(event) => {
    event.preventDefault();
    onSearch();
  }}
>
  <Icon name="search" />
  <label class="sr-only" for="q">Suche</label>
  <input
    id="q"
    name="q"
    maxlength="300"
    autocomplete="off"
    enterkeyhint="search"
    placeholder="Zum Beispiel: Computer reparieren ohne Studium"
    bind:this={input}
    bind:value={query}
  />
  {#if query}<button
      class="btn btn-quiet btn-icon search-clear"
      type="button"
      aria-label="Suche löschen"
      title="Suche löschen"
      onclick={() => {
        query = "";
        input.focus();
        onSearch(); // the cleared search applies at once: results and URL without the text
      }}><Icon name="x" /></button
    >{/if}
  <button class="btn" type="submit" aria-label="Suchen"
    ><Icon name="search" /><span>Suchen</span></button
  >
</form>
