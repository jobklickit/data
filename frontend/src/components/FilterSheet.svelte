<script lang="ts">
  import type { Config, Filters } from "../lib/types";
  import { choiceGroups, POSTED, type Choice } from "../lib/choices";
  import { suggest } from "../lib/suggest";
  import { RADII as radii } from "../lib/places";
  import Icon from "./Icon.svelte";
  import PlacePicker from "./PlacePicker.svelte";
  import Sheet from "./Sheet.svelte";

  let {
    filters = $bindable(),
    config,
    open,
    start = false,
    inline = false,
    applyLabel,
    onApply,
    onClose,
    onReset,
  }: {
    filters: Filters;
    config: Config;
    open: boolean;
    start?: boolean; // the start page: only the common filters, kept when closed
    inline?: boolean; // a card in the page instead of a sheet over it
    applyLabel: string;
    onApply: () => void;
    onClose: () => void;
    onReset: () => void;
  } = $props();

  const groups = $derived(choiceGroups(filters, config));
  // "Alle Filter": rows the backend already takes; empty rows are dropped server-side.
  type ListKey = "required_text" | "excluded_text" | "companies" | "excluded_companies";
  // The two lists must stay the same length (the API refuses a mismatch); a place from a
  // URL without its own radius uses radius_km, as the backend does.
  const excludedRadii = () =>
    filters.excluded_locations.map(
      (_, i) => filters.excluded_location_radii[i] ?? filters.radius_km,
    );
  const advancedCount = $derived(
    filters.excluded_locations.length +
      filters.required_text.length +
      filters.excluded_text.length +
      filters.companies.length +
      filters.excluded_companies.length,
  );
  let moreOpen = $state(false);
  $effect(() => {
    if (open && advancedCount) moreOpen = true;
  });
  let picker: PlacePicker;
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

{#snippet excludedPlaces()}
  <fieldset class="field">
    <legend>Orte ausschließen</legend>
    {#each filters.excluded_locations as value, i (i)}
      {@const radius = excludedRadii()[i]}
      <div class="filter-row">
        <label class="sr-only" for={`excluded_locations-${i}`}>Orte ausschließen {i + 1}</label>
        <input
          id={`excluded_locations-${i}`}
          maxlength="100"
          autocomplete="off"
          placeholder="Ort oder PLZ"
          {value}
          use:suggest={"place"}
          oninput={(event) => (filters.excluded_locations[i] = event.currentTarget.value)}
        />
        <label class="sr-only" for={`excluded_locations-radius-${i}`}>Umkreis {i + 1}</label>
        <select
          id={`excluded_locations-radius-${i}`}
          value={radius}
          onchange={(event) => {
            const next = excludedRadii();
            next[i] = Number(event.currentTarget.value);
            filters.excluded_location_radii = next;
          }}
        >
          {#each radii as option (option.km)}<option value={option.km}>{option.label}</option
            >{/each}
          {#if !radii.some((option) => option.km === radius)}<option value={radius}
              >+{radius} km</option
            >{/if}
        </select>
        {@render removeButton(`Orte ausschließen ${i + 1} entfernen`, () => {
          const keep = (_: unknown, j: number) => j !== i;
          filters.excluded_location_radii = excludedRadii().filter(keep);
          filters.excluded_locations = filters.excluded_locations.filter(keep);
        })}
      </div>
    {/each}
    {@render addButton("Ort hinzufügen", filters.excluded_locations.length >= 5, () => {
      filters.excluded_location_radii = [...excludedRadii(), config.defaults.radius_km];
      filters.excluded_locations = [...filters.excluded_locations, ""];
    })}
  </fieldset>
{/snippet}

{#snippet body()}
  <form
    class="sheet-body"
    onsubmit={(event) => {
      event.preventDefault();
      picker.add(); // a place typed but not added yet
      onApply();
    }}
  >
    <header>
      <h2 id="filter-title">Filter</h2>
      <button class="btn btn-sm btn-quiet" type="button" onclick={onReset}>Zurücksetzen</button>
      {#if !start}<button
          class="btn btn-sm btn-quiet btn-icon"
          type="button"
          aria-label="Filter schließen"
          title="Schließen"
          onclick={onClose}><Icon name="x" /></button
        >{/if}
    </header>
    <div class="sheet-scroll">
      <PlacePicker bind:this={picker} bind:filters {open} defaultKm={config.defaults.radius_km} />
      <div class="field">
        <span id="posted-label">Veröffentlicht</span>
        <div class="seg seg-even" role="group" aria-labelledby="posted-label">
          {#each POSTED as option (option.label)}<button
              type="button"
              aria-pressed={filters.posted_days === option.days}
              onclick={() => (filters.posted_days = option.days)}>{option.label}</button
            >{/each}
        </div>
      </div>
      {#each groups as group (group.label)}<fieldset class="field">
          <legend>{group.label}</legend>
          {@render choices(group.choices)}
        </fieldset>{/each}
      {#if !start}<details class="more-filters" bind:open={moreOpen}>
          <summary>Alle Filter{advancedCount ? ` (${advancedCount})` : ""}</summary>
          {@render excludedPlaces()}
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
          {@render list(
            "companies",
            "Nur diese Unternehmen",
            "company",
            20,
            "Name des Arbeitgebers",
          )}
          {@render list(
            "excluded_companies",
            "Unternehmen ausblenden",
            "company",
            20,
            "Name des Arbeitgebers",
          )}
        </details>{/if}
    </div>
    <footer>
      {#if start}<button class="btn btn-soft" type="button" onclick={onClose}>Fertig</button>{/if}
      <button class="btn" type="submit">{applyLabel}</button>
    </footer>
  </form>
{/snippet}

{#if inline}{#if open}<section
      id="filter-sheet"
      class="card start-filter"
      aria-labelledby="filter-title"
    >
      {@render body()}
    </section>{/if}{:else}<Sheet
    id="filter-sheet"
    class="side"
    aria-labelledby="filter-title"
    {open}
    {onClose}>{@render body()}</Sheet
  >{/if}
