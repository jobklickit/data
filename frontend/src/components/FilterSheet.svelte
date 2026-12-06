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
  // "Alle Filter": rows the backend already takes; empty rows are dropped server-side.
  type ListKey = "required_text" | "excluded_text" | "companies" | "excluded_companies";
  type PlaceKey = "locations" | "excluded_locations";
  const radiiKey = {
    locations: "location_radii",
    excluded_locations: "excluded_location_radii",
  } as const;
  // The two lists must stay the same length (the API refuses a mismatch); a place from a
  // URL without its own radius uses radius_km, as the backend does.
  const radiiOf = (key: PlaceKey) =>
    filters[key].map((_, i) => filters[radiiKey[key]][i] ?? filters.radius_km);
  const advancedCount = $derived(
    filters.locations.length +
      filters.excluded_locations.length +
      filters.required_text.length +
      filters.excluded_text.length +
      filters.companies.length +
      filters.excluded_companies.length +
      (filters.posted_days ? 1 : 0),
  );
  let moreOpen = $state(false);
  $effect(() => {
    if (open && advancedCount) moreOpen = true;
  });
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

{#snippet removeButton(label: string, remove: () => void)}<button
    class="btn btn-sm btn-quiet btn-icon"
    type="button"
    aria-label={label}
    title={label}
    onclick={remove}><Icon name="x" /></button
  >{/snippet}

{#snippet addButton(label: string, disabled: boolean, add: () => void)}<button
    class="btn btn-sm btn-quiet add-row"
    type="button"
    {disabled}
    onclick={add}><Icon name="plus" />{label}</button
  >{/snippet}

{#snippet list(
  key: ListKey,
  legend: string,
  kind: "text" | "company",
  max: number,
  placeholder: string,
)}
  <fieldset class="field">
    <legend>{legend}</legend>
    {#each filters[key] as value, i (i)}
      <div class="filter-row">
        <label class="sr-only" for={`${key}-${i}`}>{legend} {i + 1}</label>
        <input
          id={`${key}-${i}`}
          maxlength="100"
          autocomplete="off"
          {placeholder}
          {value}
          use:suggest={kind}
          oninput={(event) => (filters[key][i] = event.currentTarget.value)}
        />
        {@render removeButton(`${legend} ${i + 1} entfernen`, () => {
          filters[key] = filters[key].filter((_, j) => j !== i);
        })}
      </div>
    {/each}
    {@render addButton("Hinzufügen", filters[key].length >= max, () => {
      filters[key] = [...filters[key], ""];
    })}
  </fieldset>
{/snippet}

{#snippet places(key: PlaceKey, legend: string)}
  <fieldset class="field">
    <legend>{legend}</legend>
    {#each filters[key] as value, i (i)}
      {@const radius = radiiOf(key)[i]}
      <div class="filter-row">
        <label class="sr-only" for={`${key}-${i}`}>{legend} {i + 1}</label>
        <input
          id={`${key}-${i}`}
          maxlength="100"
          autocomplete="off"
          placeholder="Ort oder PLZ"
          {value}
          use:suggest={"place"}
          oninput={(event) => (filters[key][i] = event.currentTarget.value)}
        />
        <label class="sr-only" for={`${key}-radius-${i}`}>Umkreis {i + 1}</label>
        <select
          id={`${key}-radius-${i}`}
          value={radius}
          onchange={(event) => {
            const next = radiiOf(key);
            next[i] = Number(event.currentTarget.value);
            filters[radiiKey[key]] = next;
          }}
        >
          {#each radii as option (option.km)}<option value={option.km}>{option.label}</option
            >{/each}
          {#if !radii.some((option) => option.km === radius)}<option value={radius}
              >+{radius} km</option
            >{/if}
        </select>
        {@render removeButton(`${legend} ${i + 1} entfernen`, () => {
          const keep = (_: unknown, j: number) => j !== i;
          filters[radiiKey[key]] = radiiOf(key).filter(keep);
          filters[key] = filters[key].filter(keep);
        })}
      </div>
    {/each}
    {@render addButton("Ort hinzufügen", filters[key].length >= 5, () => {
      filters[radiiKey[key]] = [...radiiOf(key), filters.radius_km];
      filters[key] = [...filters[key], ""];
    })}
  </fieldset>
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
      <details class="more-filters" bind:open={moreOpen}>
        <summary>Alle Filter{advancedCount ? ` (${advancedCount})` : ""}</summary>
        {@render places("locations", "Weitere Orte")}
        {@render places("excluded_locations", "Orte ausschließen")}
        {@render list("required_text", "Muss enthalten", "text", 10, "z. B. Python oder neuro*")}
        {@render list("excluded_text", "Darf nicht enthalten", "text", 10, "z. B. Vertrieb")}
        <div class="field">
          <span id="text-scope-label">Wörter suchen in</span>
          <div class="seg" role="group" aria-labelledby="text-scope-label">
            {#each [{ value: "both", label: "Überall" }, { value: "title", label: "Nur Titel" }] as const as scope (scope.value)}<button
                type="button"
                aria-pressed={filters.text_scope === scope.value}
                onclick={() => (filters.text_scope = scope.value)}>{scope.label}</button
              >{/each}
          </div>
        </div>
        {@render list("companies", "Nur diese Unternehmen", "company", 20, "Name des Arbeitgebers")}
        {@render list(
          "excluded_companies",
          "Unternehmen ausblenden",
          "company",
          20,
          "Name des Arbeitgebers",
        )}
        <div class="field">
          <span id="posted-label">Veröffentlicht</span>
          <div class="seg" role="group" aria-labelledby="posted-label">
            {#each [{ days: null, label: "Beliebig" }, { days: 1, label: "24 Std." }, { days: 7, label: "7 Tage" }, { days: 30, label: "30 Tage" }] as option (option.label)}<button
                type="button"
                aria-pressed={filters.posted_days === option.days}
                onclick={() => (filters.posted_days = option.days)}>{option.label}</button
              >{/each}
          </div>
        </div>
      </details>
    </div>
    <footer><button class="btn" type="submit">{applyLabel}</button></footer>
  </form>
</dialog>
