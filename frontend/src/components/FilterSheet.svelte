<script lang="ts">
  import type { Config, Filters } from "../lib/types";
  import { suggest } from "../lib/suggest";
  import Icon from "./Icon.svelte";

  let {
    filters = $bindable(),
    config,
    open,
    applyLabel,
    onApply,
    onClose,
    onReset,
  }: {
    filters: Filters;
    config: Config;
    open: boolean;
    applyLabel: string;
    onApply: () => void;
    onClose: () => void;
    onReset: () => void;
  } = $props();
  let dialog: HTMLDialogElement;
  $effect(() => {
    if (open && !dialog.open) {
      if (dialog.showModal) dialog.showModal();
      else dialog.setAttribute("open", ""); // showModal moves focus into the sheet
    } else if (!open && dialog.open) {
      if (dialog.close) dialog.close();
      else dialog.removeAttribute("open");
    }
  });

  // "nur Ort" is a small radius around the place's point: the backend has no "inside the town".
  const radii = [
    { km: 5, label: "nur Ort" },
    { km: 10, label: "+10 km" },
    { km: 25, label: "+25 km" },
    { km: 50, label: "+50 km" },
  ];
  type Choice = { label: string; on: boolean; toggle: () => void };
  const listToggle = (
    key: "offer_types" | "employment_types" | "remote_modes" | "attributes" | "attributes_absent",
    value: string,
    label: string,
  ): Choice => {
    // The singular legacy fields (offer_type, employment_type, remote) fold into the lists.
    const singular = {
      offer_types: "offer_type",
      employment_types: "employment_type",
      remote_modes: "remote",
    } as const;
    const legacyKey = key in singular ? singular[key as keyof typeof singular] : null;
    const current = () => [
      ...new Set([
        ...filters[key],
        ...(legacyKey && filters[legacyKey] ? [filters[legacyKey]!] : []),
      ]),
    ];
    const on = current().includes(value);
    return {
      label,
      on,
      toggle: () => {
        const now = current();
        filters[key] = now.includes(value) ? now.filter((item) => item !== value) : [...now, value];
        if (legacyKey) filters[legacyKey] = null;
      },
    };
  };
  const flag = (
    key: "entry_level" | "salary_known" | "exclude_staffing",
    label: string,
  ): Choice => ({
    label,
    on: filters[key],
    toggle: () => (filters[key] = !filters[key]),
  });
  const models = $derived(
    config.remote_modes
      .filter((option) => option.value !== "unknown")
      .map((option) => listToggle("remote_modes", option.value, option.label)),
  );
  const types = $derived([
    ...config.employment_types.map((option) =>
      listToggle("employment_types", option.value, option.label),
    ),
    listToggle("attributes", "hours.minijob", "Minijob"),
    ...config.offer_types
      .filter((option) => option.value !== "job")
      .map((option) => listToggle("offer_types", option.value, option.label)),
  ]);
  const requirements = $derived([
    listToggle("attributes_absent", "education.university", "Ohne Studium möglich"),
    listToggle("attributes", "extra.career_changer", "Quereinstieg möglich"),
    flag("entry_level", "Berufseinstieg"),
    flag("salary_known", "Nur mit Gehaltsangabe"),
    flag("exclude_staffing", "Ohne Personaldienstleister"),
  ]);
  const place = $derived(
    filters.location ||
      (typeof filters.latitude === "number" && typeof filters.longitude === "number"
        ? `${filters.latitude.toFixed(6)}, ${filters.longitude.toFixed(6)}`
        : ""),
  );
</script>

{#snippet choices(items: Choice[])}
  <div class="choice-row">
    {#each items as item (item.label)}<button
        type="button"
        class="choice"
        aria-pressed={item.on}
        onclick={item.toggle}
        >{#if item.on}<Icon name="check" />{/if}{item.label}</button
      >{/each}
  </div>
{/snippet}

<!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_noninteractive_element_interactions (A click on the backdrop closes; Escape is the dialog's own.) -->
<dialog
  id="filter-sheet"
  class="filter-sheet"
  aria-labelledby="filter-title"
  bind:this={dialog}
  oncancel={(event) => {
    event.preventDefault();
    onClose();
  }}
  onclick={(event) => {
    if (event.target === dialog) onClose();
  }}
>
  <form
    class="sheet-body"
    onsubmit={(event) => {
      event.preventDefault();
      onApply();
    }}
  >
    <span class="grip" aria-hidden="true"></span>
    <header>
      <h2 id="filter-title">Filter</h2>
      <button class="btn btn-sm btn-quiet" type="button" onclick={onReset}>Zurücksetzen</button>
      <button
        class="btn btn-sm btn-quiet btn-icon"
        type="button"
        aria-label="Filter schließen"
        title="Schließen"
        onclick={onClose}><Icon name="x" /></button
      >
    </header>
    <div class="sheet-scroll">
      <div class="field">
        <label for="location">Ort</label>
        <input
          id="location"
          maxlength="100"
          autocomplete="off"
          placeholder="Ort oder PLZ"
          value={place}
          use:suggest={"place"}
          oninput={(event) => {
            filters.location = event.currentTarget.value;
            filters.latitude = null;
            filters.longitude = null;
          }}
        />
        <div class="seg" role="group" aria-label="Umkreis">
          {#each radii as radius (radius.km)}<button
              type="button"
              aria-pressed={filters.radius_km === radius.km}
              onclick={() => (filters.radius_km = radius.km)}>{radius.label}</button
            >{/each}
        </div>
      </div>
      <fieldset class="field">
        <legend>Arbeitsmodell</legend>
        {@render choices(models)}
      </fieldset>
      <fieldset class="field">
        <legend>Anstellung</legend>
        {@render choices(types)}
      </fieldset>
      <fieldset class="field">
        <legend>Voraussetzungen und Gehalt</legend>
        {@render choices(requirements)}
      </fieldset>
    </div>
    <footer><button class="btn" type="submit">{applyLabel}</button></footer>
  </form>
</dialog>
