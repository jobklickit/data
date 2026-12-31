<script lang="ts">
  import { flushSync, onDestroy } from "svelte";
  import { choiceGroups, POSTED } from "../lib/choices";
  import { isPoint, locate, placeName, radiusLabel, readPlaces, writePlaces } from "../lib/places";
  import type { Suggestion } from "../lib/suggest";
  import type { Config, Filters } from "../lib/types";
  import FilterSheet from "./FilterSheet.svelte";
  import Icon from "./Icon.svelte";
  import QueryForm from "./QueryForm.svelte";
  let {
    filters = $bindable(),
    config,
    small,
    onSearch,
    onPick,
    onReset,
  }: {
    filters: Filters;
    config: Config;
    small: boolean; // the filters come as a sheet instead of a card below the search
    onSearch: () => void;
    onPick: (item: Suggestion) => void;
    onReset: () => void;
  } = $props();
  const NEW = 3; // days
  let open = $state(false);
  let locating = $state(false);
  let notice = $state("");
  let left = false;
  onDestroy(() => (left = true));

  const places = $derived(readPlaces(filters));
  const here = $derived(places.some((place) => isPoint(place.name)));
  const choices = $derived(choiceGroups(filters, config).flatMap((group) => group.choices));
  const remote = $derived(choices.find((choice) => choice.value === "remote"));
  const setPlaces = (next: typeof places) => writePlaces(filters, next, config.defaults.radius_km);
  // From the search box; the card has no field for them.
  const companies = $derived(
    filters.companies.map((name) => ({
      label: name,
      remove: () => void (filters.companies = filters.companies.filter((other) => other !== name)),
    })),
  );
  // What the three buttons don't show; each chip drops its filter.
  const chips = $derived([
    ...companies,
    ...places
      .filter((place) => !isPoint(place.name))
      .map((place) => ({
        label: `${placeName(place.name)} ${radiusLabel(place.km)}`,
        remove: () => setPlaces(places.filter((other) => other !== place)),
      })),
    ...POSTED.filter(({ days }) => days && days !== NEW && days === filters.posted_days).map(
      ({ label }) => ({ label, remove: () => void (filters.posted_days = null) }),
    ),
    ...choices
      .filter((choice) => choice.on && choice !== remote)
      .map((choice) => ({ label: choice.label, remove: choice.toggle })),
  ]);
  const count = $derived(
    chips.length + [here, remote?.on, filters.posted_days === NEW].filter(Boolean).length,
  );
  // The page makes room for the card in one movement (app.css); the sheet slides by itself.
  function show(next: boolean) {
    const change = () => flushSync(() => (open = next));
    if (small || !document.startViewTransition) return change();
    // Rejects when a second click or a hidden tab cuts it short; the change itself is made anyway.
    document.startViewTransition(change).ready.catch(() => {});
  }
  function search() {
    if (filters.q.trim() || count) return onSearch();
    show(false);
    notice = "Gib einen Beruf oder ein Stichwort ein, oder wähl einen Filter.";
    document.getElementById("q")?.focus();
  }
  async function nearby() {
    notice = "";
    if (here) return setPlaces(places.filter((place) => !isPoint(place.name)));
    locating = true;
    try {
      const name = await locate();
      if (!left && !here) setPlaces([...places, { name, km: config.defaults.radius_km }]);
    } catch {
      notice = "Dein Standort ließ sich nicht ermitteln. Gib den Ort in den Filtern ein.";
    } finally {
      locating = false;
    }
  }
</script>

{#snippet toggle(icon: string, label: string, on: boolean, change: () => void, busy = false)}<button
    type="button"
    class="chip"
    class:chip-ink={on}
    aria-pressed={on}
    aria-busy={busy}
    onclick={change}><Icon name={on ? "check" : icon} />{label}</button
  >{/snippet}

<div class="start-intro">
  <h1>jobklick.it</h1>
  <p>Offene Jobsuche, ohne Konto</p>
</div>
<QueryForm bind:query={filters.q} onSearch={search} {onPick} start />
{#if notice}<p class="start-notice" role="status">{notice}</p>{/if}
<div class="start-chips">
  <button
    id="filters-open"
    class="chip start-filters"
    type="button"
    aria-haspopup={small ? "dialog" : undefined}
    aria-expanded={open}
    onclick={() => show(!open)}
    ><Icon name="sliders" />Filter{#if count}<span class="count"
        >{count}<span class="sr-only">{" aktiv"}</span></span
      >{/if}</button
  >
  {#if small || !open}
    <!-- Not disabled while locating: a browser may never answer a dismissed question. -->
    {@render toggle(
      "locate",
      locating ? "Standort wird ermittelt …" : "In meiner Nähe",
      here,
      nearby,
      locating,
    )}
    {#if remote}{@render toggle("laptop", remote.label, remote.on, remote.toggle)}{/if}
    {@render toggle(
      "clock",
      "Neu",
      filters.posted_days === NEW,
      () => (filters.posted_days = filters.posted_days === NEW ? null : NEW),
    )}
  {/if}
  {#each small || !open ? chips : companies as chip}<button
      type="button"
      class="chip chip-ink"
      aria-label={`Filter ${chip.label} entfernen`}
      onclick={chip.remove}>{chip.label}<Icon name="x" /></button
    >{/each}
</div>
<FilterSheet
  bind:filters
  {config}
  {open}
  start
  inline={!small}
  applyLabel="Stellen anzeigen"
  onApply={search}
  onClose={() => show(false)}
  {onReset}
/>
