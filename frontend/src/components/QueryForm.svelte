<script lang="ts">
  import { onMount } from "svelte";
  import Icon from "./Icon.svelte";
  import { suggest, type Suggestion } from "../lib/suggest";
  let {
    query = $bindable(""),
    refs = $bindable([]),
    notice = "",
    onSearch,
    onCompany,
  }: {
    query: string;
    refs: string[]; // saved searches combined with OR (@Name chips)
    notice?: string;
    onSearch: () => void;
    onCompany: (name: string) => void;
  } = $props();
  const MAX_REFS = 5; // as the server's MAX_COMBINED
  // A picked employer becomes a filter, a picked saved search a chip; the typed part that
  // found it ("Bos", "@Pfl") leaves the text. Both search at once.
  function pick(event: Event) {
    const { value, kind } = (event as CustomEvent<Suggestion>).detail;
    if (kind === "company") {
      event.preventDefault();
      query = query.replace(/\S+$/, "").trimEnd();
      onCompany(value);
    } else if (kind === "saved") {
      event.preventDefault();
      query = query.replace(/@[^@]*$/, "").trimEnd();
      if (!refs.includes(value) && refs.length < MAX_REFS) refs = [...refs, value];
      onSearch();
    }
  }
  let input: HTMLTextAreaElement;
  function resize() {
    if (!input?.isConnected) return;
    const minimum = Number.parseFloat(getComputedStyle(input).minHeight) || 36;
    const maximum = Math.max(
      minimum,
      Math.min(160, (window.visualViewport?.height || innerHeight) * 0.2),
    );
    input.style.height = "auto";
    input.style.maxHeight = `${maximum}px`;
    input.style.height = `${Math.min(maximum, Math.max(minimum, input.scrollHeight))}px`;
    input.style.overflowY = input.scrollHeight > maximum ? "auto" : "hidden";
  }
  $effect(() => {
    query;
    queueMicrotask(resize);
  });
  onMount(() => {
    let previousWidth = -1;
    const observer = new ResizeObserver((entries) => {
      const width = entries[0]?.contentRect.width;
      if (width !== previousWidth) {
        previousWidth = width;
        resize();
      }
    });
    if (input.parentElement) observer.observe(input.parentElement);
    input.addEventListener("suggestpick", pick);
    document.fonts?.ready.then(resize);
    resize();
    return () => {
      observer.disconnect();
      input.removeEventListener("suggestpick", pick);
    };
  });
</script>

<svelte:window onresize={resize} />
<form
  id="search-form"
  class="search-band"
  role="search"
  onsubmit={(event) => {
    event.preventDefault();
    onSearch();
  }}
>
  <label for="q">Was möchtest du machen? Beschreib es in deinen eigenen Worten.</label>
  <div class="search-row">
    <div class="search-input">
      <Icon name="search" />{#each refs as name (name)}<span class="search-ref"
          ><Icon name="bookmark" />{name}<button
            type="button"
            aria-label={`Gespeicherte Suche entfernen: ${name}`}
            title="Entfernen"
            onclick={() => {
              refs = refs.filter((item) => item !== name);
              onSearch();
            }}><Icon name="x" /></button
          ></span
        >{/each}<textarea
        id="q"
        name="q"
        rows="1"
        role="searchbox"
        aria-multiline="true"
        maxlength="300"
        placeholder="Etwas mit Computern, aber praktisch und ohne Studium"
        aria-describedby="beispiele"
        bind:this={input}
        bind:value={query}
        use:suggest={"query"}
        data-refs={refs.join("\n")}
        oninput={resize}
        onkeydown={(event) => {
          if (
            event.key === "Enter" &&
            !event.defaultPrevented && // Enter picked a suggestion
            !event.shiftKey &&
            !event.isComposing &&
            event.keyCode !== 229
          ) {
            event.preventDefault();
            input.form?.requestSubmit();
          }
        }}></textarea>
      {#if query || refs.length}<button
          class="btn btn-icon search-clear"
          type="button"
          aria-label="Suche löschen"
          title="Suche löschen"
          onclick={() => {
            query = "";
            refs = [];
            input.focus();
            onSearch(); // the cleared search applies at once: results and URL without the text
          }}><Icon name="x" /></button
        >{/if}
    </div>
    <button class="btn btn-primary" type="submit" aria-label="Suchen"
      ><Icon name="search" /><span>Suchen</span></button
    >
  </div>
  {#if notice}<p class="search-hint search-notice" role="status">{notice}</p>{/if}
  <p id="beispiele" class="search-hint">
    {#if refs.length}Jobs aus jeder dieser gespeicherten Suchen; ihre eigenen Filter gelten. Weitere
      Wörter gelten für alle.{:else}Zum Beispiel „Computer reparieren ohne Studium“. Mit @
      kombinierst du gespeicherte Suchen. Jede weitere Regel legst du in den Filtern fest.{/if}
  </p>
</form>
