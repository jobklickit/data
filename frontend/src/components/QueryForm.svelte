<script lang="ts">
  import Icon from "./Icon.svelte";
  import { suggest, type Suggestion } from "../lib/suggest";
  let {
    query = $bindable(""),
    onSearch,
    onCompany,
  }: {
    query: string;
    onSearch: () => void;
    onCompany: (name: string) => void;
  } = $props();
  let input: HTMLInputElement;
  // A picked employer becomes a filter; the typed part that found it ("Bos") leaves the text.
  function pick(event: Event) {
    const { value } = (event as CustomEvent<Suggestion>).detail;
    event.preventDefault();
    query = query.replace(/\S+$/, "").trimEnd();
    onCompany(value);
  }
  $effect(() => {
    input.addEventListener("suggestpick", pick);
    return () => input.removeEventListener("suggestpick", pick);
  });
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
    use:suggest={"query"}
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
