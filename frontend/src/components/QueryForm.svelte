<script lang="ts">
  import { onMount } from "svelte";
  import Icon from "./Icon.svelte";
  let { query = $bindable(""), onSearch }: { query: string; onSearch: () => void } = $props();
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
    document.fonts?.ready.then(resize);
    resize();
    return () => observer.disconnect();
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
      <Icon name="search" /><textarea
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
        oninput={resize}
        onkeydown={(event) => {
          if (
            event.key === "Enter" &&
            !event.shiftKey &&
            !event.isComposing &&
            event.keyCode !== 229
          ) {
            event.preventDefault();
            input.form?.requestSubmit();
          }
        }}></textarea>
    </div>
    <button class="btn btn-primary" type="submit" aria-label="Suchen"><Icon name="search" /><span>Suchen</span></button>
  </div>
  <p id="beispiele" class="search-hint">
    Zum Beispiel „Computer reparieren ohne Studium“. Jede weitere Regel legst du in den Filtern
    fest.
  </p>
</form>
