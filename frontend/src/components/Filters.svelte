<script lang="ts">
  import { onDestroy, tick, untrack } from "svelte";
  import type { Config, Filters as FilterValues, MapArea, Option } from "../lib/types";
  import { serializeFilters } from "../lib/filters";
  import { suggest, type Suggestion } from "../lib/suggest";
  import { removeSearch, saveSearch, saved } from "../lib/savedSearches.svelte";
  import Icon from "./Icon.svelte";
  import LocationPicker from "./LocationPicker.svelte";
  import InfoTip from "./InfoTip.svelte";

  let {
    filters = $bindable(),
    config,
    areas = [],
    expanded,
    compact,
    onApply,
    onOpen,
    onClose,
    onReset,
  }: {
    filters: FilterValues;
    config: Config;
    areas?: MapArea[];
    expanded: boolean;
    compact: boolean;
    onApply: () => void;
    onOpen: () => void;
    onClose: () => void;
    onReset: () => void;
  } = $props();
  // Points for typed places: from the applied search, overridden by suggestions picked since.
  let picked = $state<Record<string, { lat: number; lon: number }>>({});
  const placeKey = (value: string) => value.trim().toLocaleLowerCase("de");
  const known = $derived({
    ...Object.fromEntries(areas.map((area) => [placeKey(area.label), area])),
    ...picked,
  });
  const pickerAreas = $derived.by(() => {
    const result: MapArea[] = [];
    const add = (label: string, radius: number, excluded: boolean) => {
      const point = known[placeKey(label)];
      if (label.trim() && point)
        result.push({ lat: point.lat, lon: point.lon, radius_km: radius, label, excluded });
    };
    if (filters.latitude === null) add(filters.location, filters.radius_km, false);
    filters.locations.forEach((label, i) => add(label, filters.location_radii[i], false));
    filters.excluded_locations.forEach((label, i) =>
      add(label, filters.excluded_location_radii[i], true),
    );
    return result;
  });
  let searchName = $state("");
  function saveCurrent() {
    // Saves what the form shows, not page or selection; the query field included.
    const params = serializeFilters({ ...filters, page: 1 });
    params.delete("page");
    saveSearch(
      searchName || [filters.q, filters.location].filter(Boolean).join(" · ") || "Meine Suche",
      params.toString(),
    );
    searchName = "";
  }
  function remember(event: Event) {
    const { value, lat, lon } = (event as CustomEvent<Suggestion>).detail;
    if (typeof lat === "number" && typeof lon === "number") picked[placeKey(value)] = { lat, lon };
  }
  $effect(() => {
    form.addEventListener("suggestpick", remember);
    return () => form.removeEventListener("suggestpick", remember);
  });
  let advanced = $state(false);
  let previousAdvanced = false;
  let wasExpanded = false;
  let closeButton: HTMLButtonElement;
  let locationStatus = $state("");
  let locating = $state(false);
  let locationGeneration = 0;
  let form: HTMLFormElement;
  let filterQuery = $state("");
  let filterMatches = $state(true);
  const signature = (values: FilterValues) =>
    [...serializeFilters(values)]
      .map((pair) => pair.join("="))
      .sort()
      .join("&");
  const changed = $derived(
    signature({ ...config.defaults, q: filters.q, sort: filters.sort, page: filters.page }) !==
      signature(filters),
  );
  onDestroy(() => {
    locationGeneration += 1;
  });
  const modeConflict = $derived(
    filters.include_remote_anywhere &&
      (filters.remote_modes.length > 0 || Boolean(filters.remote)) &&
      ![...filters.remote_modes, filters.remote].includes("remote"),
  );
  const advancedActive = $derived(
    Boolean(
      filters.excluded_locations.length ||
      filters.excluded_regions.length ||
      filters.required_text.length ||
      filters.excluded_text.length ||
      filters.attributes.length ||
      filters.posted_days ||
      filters.located_only ||
      filters.attributes_absent.some((code) => code !== "education.university"),
    ),
  );
  const effectiveOffers = $derived([
    ...new Set([...filters.offer_types, ...(filters.offer_type ? [filters.offer_type] : [])]),
  ]);
  const effectiveHours = $derived([
    ...new Set([
      ...filters.employment_types,
      ...(filters.employment_type ? [filters.employment_type] : []),
    ]),
  ]);
  const effectiveModes = $derived([
    ...new Set([...filters.remote_modes, ...(filters.remote ? [filters.remote] : [])]),
  ]);
  // Saved searches combined in the search bar bring their own filters; the server applies
  // only the text, sort and page from here (see web_search), so the panels are greyed out.
  const combined = $derived(filters.s.length > 0);
  const visibleLocation = $derived(
    filters.location ||
      (typeof filters.latitude === "number" &&
      Number.isFinite(filters.latitude) &&
      typeof filters.longitude === "number" &&
      Number.isFinite(filters.longitude)
        ? `${filters.latitude.toFixed(6)}, ${filters.longitude.toFixed(6)}`
        : ""),
  );
  $effect(() => {
    if (expanded && !wasExpanded) {
      previousAdvanced = untrack(() => advanced);
      advanced = true;
      void tick().then(() => closeButton?.focus());
    } else if (!expanded && wasExpanded) advanced = previousAdvanced;
    wasExpanded = expanded;
  });

  function choices(
    name: "offer_types" | "employment_types" | "remote_modes",
    value: string,
    checked: boolean,
  ) {
    const singular = {
      offer_types: "offer_type",
      employment_types: "employment_type",
      remote_modes: "remote",
    } as const;
    const existing =
      name === "offer_types"
        ? effectiveOffers
        : name === "employment_types"
          ? effectiveHours
          : effectiveModes;
    filters[name] = checked
      ? [...new Set([...existing, value])]
      : existing.filter((item) => item !== value);
    filters[singular[name]] = null;
  }
  function toggle(
    name: "regions" | "excluded_regions" | "attributes" | "attributes_absent",
    value: string,
    checked: boolean,
  ) {
    filters[name] = checked
      ? [...new Set([...filters[name], value])]
      : filters[name].filter((item) => item !== value);
  }
  function editLocation(value: string) {
    locationGeneration += 1;
    locating = false;
    filters.location = value;
    filters.latitude = null;
    filters.longitude = null;
    locationStatus = "";
  }
  function clearLocation() {
    editLocation("");
    locationStatus = "Browserstandort entfernt.";
    if (!expanded) onApply();
  }
  function locate() {
    if (!window.isSecureContext || !navigator.geolocation) {
      locationStatus = "Standort braucht HTTPS oder localhost und einen unterstützten Browser.";
      return;
    }
    const generation = ++locationGeneration;
    locating = true;
    locationStatus = "Standort wird ermittelt …";
    navigator.geolocation.getCurrentPosition(
      (position) => {
        if (generation !== locationGeneration) return;
        locating = false;
        const { latitude, longitude, accuracy } = position.coords;
        if (
          !Number.isFinite(latitude) ||
          !Number.isFinite(longitude) ||
          Math.abs(latitude) > 90 ||
          Math.abs(longitude) > 180
        ) {
          locationStatus = "Kein gültiger Standort verfügbar.";
          return;
        }
        filters.location = "";
        filters.latitude = Number(latitude.toFixed(6));
        filters.longitude = Number(longitude.toFixed(6));
        locationStatus = `Standort übernommen · Genauigkeit etwa ${Math.round(accuracy)} m.`;
        if (!expanded) onApply();
      },
      (error) => {
        if (generation !== locationGeneration) return;
        locating = false;
        locationStatus =
          error.code === 1
            ? "Standortfreigabe abgelehnt. Du kannst Ort oder PLZ eingeben."
            : "Standort nicht verfügbar. Bitte Ort oder PLZ eingeben.";
      },
      { enableHighAccuracy: false, timeout: 12000, maximumAge: 60000 },
    );
  }
  function pick(latitude: number, longitude: number) {
    locationGeneration += 1;
    locating = false;
    filters.location = "";
    filters.latitude = Number(latitude.toFixed(6));
    filters.longitude = Number(longitude.toFixed(6));
    locationStatus = "Kartenpunkt gesetzt. Mit „Filter anwenden“ suchen.";
  }
  function searchFilters(value: string) {
    filterQuery = value;
    const query = value.trim().toLocaleLowerCase("de");
    const has = (node: Element | null) => {
      if (!node) return false;
      const copy = node.cloneNode(true) as Element;
      for (const tip of copy.querySelectorAll(".info-tip-text")) tip.remove();
      return Boolean(copy.textContent?.toLocaleLowerCase("de").includes(query));
    };
    let found = false;
    // ponytail: filters the rendered labels in place; options added later appear unfiltered until the next keystroke.
    for (const panel of form.querySelectorAll<HTMLElement>(".filter-panel")) {
      const whole = !query || has(panel.querySelector("legend"));
      let any = whole;
      for (const label of panel.querySelectorAll<HTMLElement>("label")) {
        const hit = whole || has(label);
        if (label.classList.contains("check")) label.hidden = !hit;
        any ||= hit;
      }
      panel.hidden = !any;
      found ||= any;
      if (!query || !any) continue;
      for (
        let details = panel.closest("details");
        details;
        details = details.parentElement?.closest("details") ?? null
      )
        details.open = true;
      for (const details of panel.querySelectorAll("details"))
        if (has(details)) details.open = true;
    }
    filterMatches = found;
  }
  function addPlace(excluded: boolean) {
    if (excluded) {
      filters.excluded_locations = [...filters.excluded_locations, ""];
      filters.excluded_location_radii = [
        ...filters.excluded_location_radii,
        filters.radius_km || 25,
      ];
    } else {
      filters.locations = [...filters.locations, ""];
      filters.location_radii = [...filters.location_radii, filters.radius_km || 25];
    }
  }
  function removePlace(excluded: boolean, index: number) {
    if (excluded) {
      filters.excluded_locations = filters.excluded_locations.filter((_, i) => i !== index);
      filters.excluded_location_radii = filters.excluded_location_radii.filter(
        (_, i) => i !== index,
      );
    } else {
      filters.locations = filters.locations.filter((_, i) => i !== index);
      filters.location_radii = filters.location_radii.filter((_, i) => i !== index);
    }
  }
</script>

{#snippet checkGroup(
  name: "offer_types" | "employment_types" | "remote_modes",
  options: Option[],
  selected: string[],
)}
  {#each options as option}<label class="check"
      ><input
        type="checkbox"
        {name}
        value={option.value}
        checked={selected.includes(option.value)}
        onchange={(event) => choices(name, option.value, event.currentTarget.checked)}
      />{option.label}</label
    >{/each}
{/snippet}
{#snippet companyList(name: "companies" | "excluded_companies")}
  <div class="company-rule-group">
    <strong
      >{name === "companies" ? "Nur diese Unternehmen" : "Diese Unternehmen ausblenden"}</strong
    >
    <div class="repeat-list">
      {#each filters[name] as company, i}<div class="repeat-row text-rule">
          <label class="sr-only" for={`${name}-${i}`}
            >{name === "companies" ? "Unternehmen" : "Ausgeblendetes Unternehmen"} {i + 1}</label
          ><input
            id={`${name}-${i}`}
            maxlength="100"
            autocomplete="off"
            use:suggest={"company"}
            value={company}
            placeholder="Name des Unternehmens"
            oninput={(event) => (filters[name][i] = event.currentTarget.value)}
          /><button
            class="btn repeat-remove"
            type="button"
            aria-label={`Unternehmen ${i + 1} entfernen`}
            onclick={() => (filters[name] = filters[name].filter((_, index) => index !== i))}
            ><Icon name="trash" /></button
          >
        </div>{/each}
      <button
        class="btn repeat-add"
        type="button"
        disabled={filters[name].length >= 20}
        onclick={() => (filters[name] = [...filters[name], ""])}
        ><Icon name="plus" />Unternehmen</button
      >
    </div>
  </div>
{/snippet}
{#snippet regions(excluded: boolean)}
  <details class="region-options">
    <summary>{excluded ? "Bundesländer ausschließen" : "Bundesländer"}</summary>
    {#each Object.entries(config.region_labels) as [code, label]}<label class="check"
        ><input
          type="checkbox"
          checked={(excluded ? filters.excluded_regions : filters.regions).includes(code)}
          onchange={(event) =>
            toggle(excluded ? "excluded_regions" : "regions", code, event.currentTarget.checked)}
        />{label}</label
      >{/each}
  </details>
{/snippet}
{#snippet places(excluded: boolean)}
  {@const locations = excluded ? filters.excluded_locations : filters.locations}
  <div class="repeat-list location-list">
    {#each locations as location, i}
      <div class="repeat-row location-rule">
        <div>
          <label for={`${excluded ? "excluded" : "extra"}-location-${i}`}
            >{excluded ? "Nicht in" : "Weiterer Ort"} {i + 1}</label
          ><input
            id={`${excluded ? "excluded" : "extra"}-location-${i}`}
            maxlength="100"
            autocomplete="off"
            use:suggest={"place"}
            value={location}
            placeholder="Ort oder PLZ"
            oninput={(event) => {
              if (excluded) filters.excluded_locations[i] = event.currentTarget.value;
              else filters.locations[i] = event.currentTarget.value;
            }}
          />
        </div>
        <div class="location-radius">
          <label for={`${excluded ? "excluded" : "extra"}-radius-${i}`}>km</label><input
            id={`${excluded ? "excluded" : "extra"}-radius-${i}`}
            type="number"
            min="1"
            max="500"
            value={excluded ? filters.excluded_location_radii[i] : filters.location_radii[i]}
            oninput={(event) => {
              if (excluded) filters.excluded_location_radii[i] = event.currentTarget.valueAsNumber;
              else filters.location_radii[i] = event.currentTarget.valueAsNumber;
            }}
          />
        </div>
        <button
          class="btn repeat-remove"
          type="button"
          aria-label={`Ort ${i + 1} entfernen`}
          onclick={() => removePlace(excluded, i)}><Icon name="trash" /></button
        >
      </div>
    {/each}
    <button
      class="btn repeat-add"
      type="button"
      disabled={locations.length >= 5 || (!excluded && !visibleLocation.trim())}
      title={!excluded && !visibleLocation.trim() ? "Zuerst einen Ort eingeben" : undefined}
      onclick={() => addPlace(excluded)}
      ><Icon name="plus" />{excluded ? "Ort ausschließen" : "Weiterer Ort"}</button
    >
  </div>
{/snippet}

<details id="filter-controls" class="filters-disclosure" open={expanded || !compact}>
  <summary
    onclick={(event) => {
      if (compact) {
        event.preventDefault();
        onOpen();
      }
    }}><Icon name="filter" />Filter anzeigen</summary
  >
  <div class="filter-scroll">
    <form
      class="filter-sidebar"
      bind:this={form}
      onsubmit={(event) => {
        event.preventDefault();
        onApply();
      }}
      oninvalidcapture={(event) => {
        let details = (event.target as HTMLElement).closest("details");
        while (details) {
          details.open = true;
          details = details.parentElement?.closest("details") || null;
        }
        if (compact) onOpen();
      }}
    >
      <div class="filter-heading">
        <strong><Icon name="filter" />Filter</strong>{#if changed}<button
            class="btn filter-reset"
            type="button"
            aria-label="Filter zurücksetzen"
            title="Filter zurücksetzen"
            onclick={onReset}
            ><Icon name="x" /><span class="filter-reset-label">Leeren</span></button
          >{/if}<button
          id="filters-expand"
          class="btn filter-expand"
          type="button"
          bind:this={closeButton}
          aria-label={expanded ? "Filter schließen" : "Filter vergrößern"}
          title={expanded ? "Filter schließen" : "Filter vergrößern"}
          aria-expanded={expanded}
          aria-controls="filter-controls"
          onclick={expanded ? onClose : onOpen}
          ><Icon name={expanded ? "x" : "expand"} /><span class="filter-expand-label"
            >{expanded ? "Schließen" : "Filter vergrößern"}</span
          ></button
        >
      </div>
      <div class="filter-search">
        <Icon name="search" /><input
          type="search"
          placeholder="Filter durchsuchen …"
          aria-label="Filter durchsuchen"
          value={filterQuery}
          oninput={(event) => searchFilters(event.currentTarget.value)}
          onkeydown={(event) => {
            if (event.key === "Enter") event.preventDefault();
          }}
        />
      </div>
      {#if !filterMatches}<p class="hint filter-search-empty" role="status">
          Kein Filter passt zu „{filterQuery}“.
        </p>{/if}
      <details class="filter-panel saved-searches" open={saved.items.length > 0}>
        <summary
          ><Icon name="bookmark" />Gespeicherte Suchen{saved.items.length
            ? ` · ${saved.items.length}`
            : ""}<InfoTip
            label="Hinweis: Gespeicherte Suchen"
            text="Nur in diesem Browser gespeichert, nicht auf unserem Server. Gleicher Name ersetzt die ältere Suche."
          /></summary
        >
        {#if saved.items.length}<ul class="saved-search-list">
            {#each saved.items as item (item.name)}<li>
                <a href={`/?${item.query}`}>{item.name}</a><button
                  class="btn repeat-remove"
                  type="button"
                  aria-label={`Gespeicherte Suche löschen: ${item.name}`}
                  title="Löschen"
                  onclick={() => removeSearch(item.name)}><Icon name="trash" /></button
                >
              </li>{/each}
          </ul>{/if}
        <div class="saved-search-new">
          <label class="sr-only" for="saved-search-name">Name der Suche</label><input
            id="saved-search-name"
            maxlength="80"
            autocomplete="off"
            placeholder="Name, z. B. Werkstudent Stuttgart"
            bind:value={searchName}
            onkeydown={(event) => {
              if (event.key === "Enter") {
                event.preventDefault();
                saveCurrent();
              }
            }}
          /><button class="btn" type="button" onclick={saveCurrent}
            ><Icon name="plus" />Speichern</button
          >
        </div>
        {#if saved.warning}<p class="hint" role="status">{saved.warning}</p>{/if}
      </details>
      {#if combined}<p class="filter-note filter-note-info" role="note">
          Kombinierte Suche: Es gelten die Filter der gespeicherten Suchen. Entferne die @-Suchen in
          der Suchleiste, um wieder eigene Filter zu setzen.
        </p>{/if}
      <fieldset disabled={combined} class="filter-panel">
        <legend
          >Suchgenauigkeit<InfoTip
            label="Hinweis: Suchgenauigkeit"
            text="Gilt für Treffer, die nur über die Bedeutung gefunden werden. Stellen, die deine Suchwörter enthalten, bleiben immer drin. Die Ähnlichkeit jedes Treffers steht bei den Gründen in der Liste."
          /></legend
        >
        <label for="min_similarity"
          >Mindestähnlichkeit: <strong>{filters.min_similarity.toFixed(2).replace(".", ",")}</strong
          ></label
        >
        <!-- Whole-number steps avoid float step-mismatch validation; the filter keeps the 0–1 value. -->
        <input
          id="min_similarity"
          type="range"
          min="75"
          max="90"
          step="1"
          value={Math.round(filters.min_similarity * 100)}
          oninput={(event) => (filters.min_similarity = event.currentTarget.valueAsNumber / 100)}
        />
        <div class="range-ends" aria-hidden="true">
          <span>mehr Treffer</span><span>genauer</span>
        </div>
      </fieldset>
      <fieldset disabled={combined} class="filter-panel location-panel">
        <legend
          >Wo möchtest du arbeiten?<InfoTip
            label="Hinweis: Wo möchtest du arbeiten?"
            text="Mehrere Orte: einer genügt. Ohne Ortsauswahl: Deutschland, Österreich und die Schweiz. Mehrdeutige Orte mit PLZ eingeben, z. B. „78224 Singen“. Das Remote-Häkchen ergänzt vollständig ortsunabhängige Stellen; ohne Ortsauswahl zeigt es nur solche Stellen. Hybrid zählt nicht als vollständig remote. Umkreise sind Luftlinie ab ungefähren Orts- oder PLZ-Punkten. Koordinaten können ebenfalls eingegeben werden."
          /></legend
        >
        <div class="primary-location-rule">
          <div>
            <label for="location">Ort oder PLZ</label><input
              id="location"
              maxlength="100"
              value={visibleLocation}
              autocomplete="off"
              use:suggest={"place"}
              oninput={(event) => editLocation(event.currentTarget.value)}
            />
          </div>
          <button
            class="btn btn-icon"
            type="button"
            aria-label="Standort nutzen"
            title="Standort nutzen"
            disabled={locating}
            onclick={locate}><Icon name="pin" /></button
          >
          <div>
            <label for="radius_km">Umkreis (km)</label><input
              id="radius_km"
              type="number"
              min="1"
              max="500"
              placeholder="25"
              bind:value={filters.radius_km}
            />
          </div>
        </div>
        <!-- GPS feedback ("Standort übernommen · Genauigkeit …") belongs to the Ort field. -->
        <p class="hint browser-location-status" role="status" aria-live="polite">
          {locationStatus}
        </p>
        {@render places(false)}
        <div class="browser-location-controls">
          {#if filters.latitude !== null}<button
              class="btn btn-danger btn-icon"
              type="button"
              aria-label="Standort löschen"
              title="Standort löschen"
              onclick={clearLocation}><Icon name="trash" /></button
            >{/if}<LocationPicker
            lat={filters.latitude}
            lon={filters.longitude}
            radius={filters.radius_km}
            areas={pickerAreas}
            onPick={pick}
          />
        </div>
        {@render regions(false)}
        <label class="check"
          ><input type="checkbox" bind:checked={filters.include_remote_anywhere} />Auch Remote-Jobs
          außerhalb dieser Orte</label
        >
        <label class="check"
          ><input
            type="checkbox"
            checked={filters.countries.includes("ANY")}
            onchange={(event) =>
              (filters.countries = event.currentTarget.checked ? ["ANY"] : ["DE", "AT", "CH"])}
          />Auch Stellen in anderen Ländern oder ohne erkennbares Land</label
        >
      </fieldset>
      <fieldset disabled={combined} class="filter-panel">
        <legend
          >Arbeitsmodell<InfoTip
            label="Hinweis: Arbeitsmodell"
            text="Keine Auswahl: alle Arbeitsmodelle."
          /></legend
        >{@render checkGroup(
          "remote_modes",
          config.remote_modes,
          effectiveModes,
        )}{#if modeConflict}<p class="filter-note" role="status">
            Die Arbeitsmodelle schließen Remote aus. Wähle auch „Remote“, um ortsunabhängige Stellen
            zu sehen.
          </p>{/if}
      </fieldset>
      <fieldset disabled={combined} class="filter-panel">
        <legend
          >Anstellungsart<InfoTip
            label="Hinweis: Anstellungsart"
            text="Mehrere auswählbar. Ohne Auswahl: alle."
          /></legend
        >{@render checkGroup("offer_types", config.offer_types, effectiveOffers)}
      </fieldset>
      <fieldset disabled={combined} class="filter-panel">
        <legend
          >Unternehmen<InfoTip
            label="Hinweis: Unternehmen"
            text="Genauer Name, Groß-/Kleinschreibung egal. Vorschläge zeigen Unternehmen mit offenen Stellen. Mehrere ausgewählte Unternehmen: eines genügt."
          /></legend
        >{@render companyList("companies")}{@render companyList("excluded_companies")}
      </fieldset>
      <fieldset disabled={combined} class="filter-panel">
        <legend
          >Arbeitszeit<InfoTip
            label="Hinweis: Arbeitszeit"
            text="Ohne Auswahl: alle Arbeitszeiten."
          /></legend
        >{@render checkGroup("employment_types", config.employment_types, effectiveHours)}
      </fieldset>
      <fieldset disabled={combined} class="filter-panel">
        <legend
          >Erfahrung &amp; Merkmale<InfoTip
            label="Hinweis: Erfahrung & Merkmale"
            text="„Ohne Studium“ verlangt einen belegten Hinweis. Unbekannt bedeutet nicht Nein."
          /></legend
        ><label class="check"
          ><input type="checkbox" bind:checked={filters.entry_level} />Nur Berufseinstieg</label
        ><label class="check"
          ><input
            type="checkbox"
            checked={filters.attributes_absent.includes("education.university")}
            onchange={(event) =>
              toggle("attributes_absent", "education.university", event.currentTarget.checked)}
          />Ohne Studium möglich</label
        ><label class="check"
          ><input type="checkbox" bind:checked={filters.salary_known} />Gehalt angegeben</label
        ><label class="check"
          ><input type="checkbox" bind:checked={filters.exclude_staffing} />Ohne bekannte
          Personaldienstleister</label
        >
      </fieldset>
      <fieldset disabled={combined} class="filter-panel">
        <legend>Zuletzt gesehen</legend
        >{#each [{ value: null, label: "Beliebig" }, { value: 7, label: "Letzte 7 Tage" }, { value: 1, label: "Letzte 24 Stunden" }] as option}<label
            class="check"
            ><input
              type="radio"
              name="seen_days"
              value={option.value}
              bind:group={filters.seen_days}
            />{option.label}</label
          >{/each}
      </fieldset>
      <details class="advanced-filters" bind:open={advanced}>
        <summary
          >Erweiterte Filter{advancedActive ? " · aktiv" : ""}<InfoTip
            label="Hinweis: Erweiterte Filter"
            text="Merkmale & Benefits: Alle ausgewählten Merkmale müssen belegt sein. Bis zu 20 pro Zustand."
          /></summary
        >
        <div class="advanced-grid">
          <fieldset disabled={combined} class="filter-panel location-panel">
            <legend
              >Orte ausschließen<InfoTip
                label="Hinweis: Orte ausschließen"
                text="Normalerweise genügt ein passender, nicht ausgeschlossener Arbeitsort. „Ganze Stelle ausschließen“ entfernt Anzeigen mit irgendeinem ausgeschlossenen Arbeitsort, auch Remote-Stellen. Unbekannte Orte sind kein Beleg für einen Ausschluss."
              /></legend
            >{@render places(true)}{@render regions(true)}<label for="exclude_location_mode"
              >Bei mehreren Arbeitsorten</label
            ><select id="exclude_location_mode" bind:value={filters.exclude_location_mode}
              ><option value="workplace">Andere passende Standorte zulassen</option><option
                value="job">Ganze Stelle ausschließen</option
              ></select
            ><label class="check"
              ><input type="checkbox" bind:checked={filters.located_only} />Nur Stellen mit
              Kartenpunkt</label
            >
          </fieldset>
          <fieldset disabled={combined} class="filter-panel">
            <legend
              >Textregeln<InfoTip
                label="Hinweis: Textregeln"
                text="Alle Pflichttexte müssen vorkommen. Kein Ausschlusstext darf vorkommen. Groß-/Kleinschreibung ist egal. Im Titel zählt auch ein Wortteil („Berater“ findet „Steuerberater“), in der Beschreibung nur ganze Wörter in jeder Beugung („Berater“ findet „Beraterin“). „Rufbereitschaft“ schließt auch „keine Rufbereitschaft“ aus. Für belegte Zusagen nutze Merkmale und Benefits."
              /></legend
            ><label for="text_scope">Suchen in</label><select
              id="text_scope"
              bind:value={filters.text_scope}
              ><option value="both">Titel und Beschreibung</option><option value="title"
                >Nur Titel</option
              ><option value="description">Nur Beschreibung</option></select
            >
            {#each ["required_text", "excluded_text"] as key}{@const name = key as
                "required_text" | "excluded_text"}
              <div class="text-rule-group">
                <strong
                  >{name === "required_text" ? "Muss enthalten" : "Darf nicht enthalten"}</strong
                >
                <div class="repeat-list">
                  {#each filters[name] as term, i}<div class="repeat-row text-rule">
                      <label class="sr-only" for={`${name}-${i}`}>Textregel {i + 1}</label><input
                        id={`${name}-${i}`}
                        maxlength="100"
                        autocomplete="off"
                        use:suggest={"text"}
                        bind:value={filters[name][i]}
                        placeholder={name === "required_text"
                          ? "z. B. Python"
                          : "z. B. Rufbereitschaft"}
                      /><button
                        class="btn repeat-remove"
                        type="button"
                        aria-label={`Textregel ${i + 1} entfernen`}
                        onclick={() =>
                          (filters[name] = filters[name].filter((_, index) => index !== i))}
                        ><Icon name="trash" /></button
                      >
                    </div>{/each}<button
                    class="btn repeat-add"
                    type="button"
                    disabled={filters[name].length >= 10}
                    onclick={() => (filters[name] = [...filters[name], ""])}
                    ><Icon name="plus" />Textregel</button
                  >
                </div>
              </div>{/each}
          </fieldset>
          {#each Object.entries(config.attribute_groups) as [group, definitions]}<fieldset
              disabled={combined}
              class="filter-panel"
            >
              <legend>{config.attribute_group_labels[group] || group}</legend
              >{#each definitions as definition}<label class="check"
                  ><input
                    type="checkbox"
                    value={definition.code}
                    checked={filters.attributes.includes(definition.code)}
                    onchange={(event) =>
                      toggle("attributes", definition.code, event.currentTarget.checked)}
                  />{definition.label}</label
                >{/each}
            </fieldset>{/each}
          <fieldset disabled={combined} class="filter-panel">
            <legend>Veröffentlichung</legend><label for="posted_days"
              >Veröffentlicht in den letzten Tagen</label
            ><input
              id="posted_days"
              type="number"
              min="1"
              max="365"
              value={filters.posted_days ?? ""}
              oninput={(event) =>
                (filters.posted_days =
                  event.currentTarget.value === "" ? null : event.currentTarget.valueAsNumber)}
            />
          </fieldset>
        </div>
      </details>
      <button class="btn btn-primary filter-submit" type="submit"
        ><Icon name="check" />Filter anwenden</button
      >
    </form>
  </div>
</details>
