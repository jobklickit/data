<script lang="ts">
  import { suggest, type Suggestion } from "../lib/suggest";
  import Icon from "./Icon.svelte";
  let {
    query = $bindable(""),
    onSearch,
    onPick,
    start = false,
  }: {
    query: string;
    onSearch: () => void;
    onPick: (item: Suggestion) => void;
    start?: boolean; // on the start page
  } = $props();
  let input: HTMLTextAreaElement;
</script>

<form
  id="search-form"
  class="search-row"
  role="search"
  data-suggest-box
  onsubmit={(event) => {
    event.preventDefault();
    onSearch();
  }}
>
  <Icon name="search" />
  <label class="sr-only" for="q">{start ? "Was möchtest du machen?" : "Suche"}</label>
  <!-- Long text wraps; the copy in data-value gives the field its height (app.css). -->
  <div class="grow" data-value={query}>
    <textarea
      id="q"
      name="q"
      rows="1"
      maxlength="300"
      autocomplete="off"
      enterkeyhint="search"
      placeholder={start
        ? "Was möchtest du machen?"
        : "Zum Beispiel: Computer reparieren ohne Studium"}
      bind:this={input}
      bind:value={() => query, (value) => (query = value.replace(/\s*\n\s*/g, " "))}
      onbeforeinput={(event) => {
        if (event.inputType !== "insertLineBreak") return;
        event.preventDefault(); // Enter searches, as in a one-line field
        input.form?.requestSubmit();
      }}
      use:suggest={{ kind: "any", onChoose: (_, item) => onPick(item) }}></textarea>
  </div>
  {#if query && !start}<button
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
