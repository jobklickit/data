<script lang="ts">
  import { onDestroy, tick, untrack } from 'svelte';
  import type { Config, Filters as FilterValues, Option } from '../lib/types';
  import NtScroll from './NtScroll.svelte';
  import NtSelect from './NtSelect.svelte';
  import Icon from './Icon.svelte';

  let { filters = $bindable(), config, expanded, compact, onApply, onOpen, onClose, onReset }:
    { filters: FilterValues; config: Config; expanded: boolean; compact: boolean; onApply: () => void; onOpen: () => void; onClose: () => void; onReset: () => void } = $props();
  let advanced = $state(false);
  let previousAdvanced = false;
  let wasExpanded = false;
  let closeButton: HTMLButtonElement;
  let locationStatus = $state('');
  let locating = $state(false);
  let locationGeneration = 0;
  onDestroy(() => { locationGeneration += 1; });
  const modeConflict = $derived(filters.include_remote_anywhere && (filters.remote_modes.length > 0 || Boolean(filters.remote)) && ![...filters.remote_modes, filters.remote].includes('remote'));
  const advancedActive = $derived(Boolean(filters.excluded_locations.length || filters.excluded_regions.length || filters.required_text.length || filters.excluded_text.length || filters.attributes.length || filters.posted_days || filters.located_only || filters.attributes_absent.some(code => code !== 'education.university')));
  const effectiveOffers = $derived([...new Set([...filters.offer_types, ...(filters.offer_type ? [filters.offer_type] : [])])]);
  const effectiveHours = $derived([...new Set([...filters.employment_types, ...(filters.employment_type ? [filters.employment_type] : [])])]);
  const effectiveModes = $derived([...new Set([...filters.remote_modes, ...(filters.remote ? [filters.remote] : [])])]);
  const visibleLocation = $derived(filters.location || (typeof filters.latitude === 'number' && Number.isFinite(filters.latitude) && typeof filters.longitude === 'number' && Number.isFinite(filters.longitude) ? `${filters.latitude.toFixed(6)}, ${filters.longitude.toFixed(6)}` : ''));
  $effect(() => {
    if (expanded && !wasExpanded) {
      previousAdvanced = untrack(() => advanced);
      advanced = true;
      void tick().then(() => closeButton?.focus());
    } else if (!expanded && wasExpanded) advanced = previousAdvanced;
    wasExpanded = expanded;
  });

  function choices(name: 'offer_types' | 'employment_types' | 'remote_modes', value: string, checked: boolean) {
    const singular = { offer_types: 'offer_type', employment_types: 'employment_type', remote_modes: 'remote' } as const;
    const existing = name === 'offer_types' ? effectiveOffers : name === 'employment_types' ? effectiveHours : effectiveModes;
    filters[name] = checked ? [...new Set([...existing, value])] : existing.filter(item => item !== value);
    filters[singular[name]] = null;
  }
  function toggle(name: 'regions' | 'excluded_regions' | 'attributes' | 'attributes_absent', value: string, checked: boolean) {
    filters[name] = checked ? [...new Set([...filters[name], value])] : filters[name].filter(item => item !== value);
  }
  function editLocation(value: string) {
    locationGeneration += 1; locating = false;
    filters.location = value; filters.latitude = null; filters.longitude = null; locationStatus = '';
  }
  function clearLocation() {
    editLocation('');
    locationStatus = 'Browserstandort entfernt.';
    if (!expanded) onApply();
  }
  function locate() {
    if (!window.isSecureContext || !navigator.geolocation) { locationStatus = 'Standort braucht HTTPS oder localhost und einen unterstützten Browser.'; return; }
    const generation = ++locationGeneration;
    locating = true; locationStatus = 'Standort wird ermittelt …';
    navigator.geolocation.getCurrentPosition(position => {
      if (generation !== locationGeneration) return;
      locating = false;
      const { latitude, longitude, accuracy } = position.coords;
      if (!Number.isFinite(latitude) || !Number.isFinite(longitude) || Math.abs(latitude) > 90 || Math.abs(longitude) > 180) { locationStatus = 'Kein gültiger Standort verfügbar.'; return; }
      filters.location = '';
      filters.latitude = Number(latitude.toFixed(6)); filters.longitude = Number(longitude.toFixed(6));
      locationStatus = `Standort übernommen · Genauigkeit etwa ${Math.round(accuracy)} m.`;
      if (!expanded) onApply();
    }, error => {
      if (generation !== locationGeneration) return;
      locating = false;
      locationStatus = error.code === 1 ? 'Standortfreigabe abgelehnt. Du kannst Ort oder PLZ eingeben.' : 'Standort nicht verfügbar. Bitte Ort oder PLZ eingeben.';
    }, { enableHighAccuracy: false, timeout: 12000, maximumAge: 60000 });
  }
  function addPlace(excluded: boolean) {
    if (excluded) { filters.excluded_locations = [...filters.excluded_locations, '']; filters.excluded_location_radii = [...filters.excluded_location_radii, filters.radius_km || 25]; }
    else { filters.locations = [...filters.locations, '']; filters.location_radii = [...filters.location_radii, filters.radius_km || 25]; }
  }
  function removePlace(excluded: boolean, index: number) {
    if (excluded) { filters.excluded_locations = filters.excluded_locations.filter((_, i) => i !== index); filters.excluded_location_radii = filters.excluded_location_radii.filter((_, i) => i !== index); }
    else { filters.locations = filters.locations.filter((_, i) => i !== index); filters.location_radii = filters.location_radii.filter((_, i) => i !== index); }
  }
</script>

{#snippet checkGroup(name: 'offer_types' | 'employment_types' | 'remote_modes', options: Option[], selected: string[])}
  {#each options as option}<label class="check"><input type="checkbox" name={name} value={option.value} checked={selected.includes(option.value)} onchange={event => choices(name, option.value, event.currentTarget.checked)} />{option.label}</label>{/each}
{/snippet}
{#snippet regions(excluded: boolean)}
  <details class="region-options"><summary>{excluded ? 'Bundesländer ausschließen' : 'Bundesländer'}</summary>
    {#each Object.entries(config.region_labels) as [code, label]}<label class="check"><input type="checkbox" checked={(excluded ? filters.excluded_regions : filters.regions).includes(code)} onchange={event => toggle(excluded ? 'excluded_regions' : 'regions', code, event.currentTarget.checked)} />{label}</label>{/each}
  </details>
{/snippet}
{#snippet places(excluded: boolean)}
  {@const locations = excluded ? filters.excluded_locations : filters.locations}
  <div class="repeat-list location-list">
    {#each locations as location, i}
      <div class="repeat-row location-rule">
        <div><label for={`${excluded ? 'excluded' : 'extra'}-location-${i}`}>{excluded ? 'Nicht in' : 'Weiterer Ort'} {i + 1}</label><input id={`${excluded ? 'excluded' : 'extra'}-location-${i}`} maxlength="100" value={location} placeholder="Ort oder PLZ" oninput={event => { if (excluded) filters.excluded_locations[i] = event.currentTarget.value; else filters.locations[i] = event.currentTarget.value; }} /></div>
        <div class="location-radius"><label for={`${excluded ? 'excluded' : 'extra'}-radius-${i}`}>km</label><input id={`${excluded ? 'excluded' : 'extra'}-radius-${i}`} type="number" min="1" max="500" value={excluded ? filters.excluded_location_radii[i] : filters.location_radii[i]} oninput={event => { if (excluded) filters.excluded_location_radii[i] = event.currentTarget.valueAsNumber; else filters.location_radii[i] = event.currentTarget.valueAsNumber; }} /></div>
        <button class="btn repeat-remove" type="button" aria-label={`Ort ${i + 1} entfernen`} onclick={() => removePlace(excluded, i)}><Icon name="cross" /></button>
      </div>
    {/each}
    <button class="btn repeat-add" type="button" disabled={locations.length >= 5} onclick={() => addPlace(excluded)}><Icon name="plus" />{excluded ? 'Ort ausschließen' : 'Weiterer Ort'}</button>
  </div>
{/snippet}

<details id="filter-controls" class="filters-disclosure" open={expanded || !compact}>
  <summary onclick={event => { if (compact) { event.preventDefault(); onOpen(); } }}><Icon name="funnel" />Suche eingrenzen</summary>
  <NtScroll class="filter-scroll" label="Suchfilter">
    <form class="filter-sidebar" onsubmit={event => { event.preventDefault(); onApply(); }} oninvalidcapture={event => { let details = (event.target as HTMLElement).closest('details'); while (details) { details.open = true; details = details.parentElement?.closest('details') || null; } if (compact) onOpen(); }}>
      <div class="filter-heading"><strong><Icon name="funnel" />Filter</strong><button class="btn filter-reset" type="button" aria-label="Filter zurücksetzen" title="Filter zurücksetzen" onclick={onReset}><Icon name="cross" /><span class="filter-reset-label">Leeren</span></button>{#if expanded}<button class="btn btn-default filter-apply-top" type="submit"><Icon name="tick" />Anwenden</button>{/if}<button id="filters-expand" class="btn filter-expand" type="button" bind:this={closeButton} aria-label={expanded ? 'Filter schließen' : 'Filter vergrößern'} title={expanded ? 'Filter schließen' : 'Filter vergrößern'} aria-expanded={expanded} aria-controls="filter-controls" onclick={expanded ? onClose : onOpen}><Icon name={expanded ? 'cross' : 'arrow-resize'} /><span class="filter-expand-label">{expanded ? 'Schließen' : 'Filter vergrößern'}</span></button></div>
      <fieldset class="filter-panel etched location-panel"><legend><Icon name="marker" />Wo möchtest du arbeiten?</legend>
        <div class="primary-location-rule"><div><label for="location">Ort oder PLZ</label><input id="location" maxlength="100" value={visibleLocation} autocomplete="address-level2" oninput={event => editLocation(event.currentTarget.value)} /></div><div><label for="radius_km">Umkreis (km)</label><input id="radius_km" type="number" min="1" max="500" required bind:value={filters.radius_km} /></div></div>
        <div class="browser-location-controls"><button class="btn" type="button" disabled={locating} onclick={locate}><Icon name="marker" />Standort nutzen</button>{#if filters.latitude !== null}<button class="btn" type="button" onclick={clearLocation}><Icon name="cross" />Standort löschen</button>{/if}<p class="hint browser-location-status" role="status" aria-live="polite">{locationStatus}</p></div>
        {@render places(false)}{@render regions(false)}
        <label class="check"><input type="checkbox" bind:checked={filters.include_remote_anywhere} />Auch Remote-Jobs außerhalb dieser Orte</label><p class="hint">Mehrere Orte: einer genügt.</p>
        <details class="filter-help"><summary><Icon name="question" />So funktioniert die Ortsauswahl</summary><p class="hint">Ohne Ortsauswahl: ganz Deutschland. Das Remote-Häkchen ergänzt vollständig ortsunabhängige Stellen; ohne Ortsauswahl zeigt es nur solche Stellen. Hybrid zählt nicht als vollständig remote.</p><p class="hint">Umkreise sind Luftlinie ab ungefähren Orts- oder PLZ-Punkten. Koordinaten können ebenfalls eingegeben werden.</p></details>
      </fieldset>
      <fieldset class="filter-panel etched"><legend><Icon name="computer" />Arbeitsmodell</legend>{@render checkGroup('remote_modes', config.remote_modes, effectiveModes)}<p class="hint">Keine Auswahl: alle Arbeitsmodelle.</p>{#if modeConflict}<p class="filter-note" role="status">Die Arbeitsmodelle schließen Remote aus. Wähle auch „Remote“, um ortsunabhängige Stellen zu sehen.</p>{/if}</fieldset>
      <fieldset class="filter-panel etched"><legend><Icon name="briefcase" />Anstellungsart</legend>{@render checkGroup('offer_types', config.offer_types, effectiveOffers)}<p class="hint">Mehrere auswählbar. Ohne Auswahl: alle.</p></fieldset>
      <fieldset class="filter-panel etched"><legend><Icon name="calendar" />Arbeitszeit</legend>{@render checkGroup('employment_types', config.employment_types, effectiveHours)}<p class="hint">Ohne Auswahl: alle Arbeitszeiten.</p></fieldset>
      <fieldset class="filter-panel etched"><legend><Icon name="graduation-hat" />Erfahrung &amp; Merkmale</legend><label class="check"><input type="checkbox" bind:checked={filters.entry_level} />Nur Berufseinstieg</label><label class="check"><input type="checkbox" checked={filters.attributes_absent.includes('education.university')} onchange={event => toggle('attributes_absent', 'education.university', event.currentTarget.checked)} />Ohne Studium möglich</label><label class="check"><input type="checkbox" bind:checked={filters.salary_known} />Gehalt angegeben</label><label class="check"><input type="checkbox" bind:checked={filters.exclude_staffing} />Ohne bekannte Personaldienstleister</label><p class="hint">„Ohne Studium“ verlangt einen belegten Hinweis. Unbekannt bedeutet nicht Nein.</p></fieldset>
      <fieldset class="filter-panel etched"><legend><Icon name="calendar" />Zuletzt gesehen</legend>{#each [{value:null,label:'Beliebig'},{value:7,label:'Letzte 7 Tage'},{value:1,label:'Letzte 24 Stunden'}] as option}<label class="check"><input type="radio" name="seen_days" value={option.value} bind:group={filters.seen_days} />{option.label}</label>{/each}</fieldset>
      <details class="advanced-filters" bind:open={advanced}><summary><Icon name="funnel" />Erweiterte Filter{advancedActive ? ' · aktiv' : ''}</summary><div class="advanced-grid">
        <fieldset class="filter-panel etched location-panel"><legend><Icon name="map" />Orte ausschließen</legend>{@render places(true)}{@render regions(true)}<label for="exclude_location_mode">Bei mehreren Arbeitsorten</label><NtSelect id="exclude_location_mode" label="Ausschlussregel" value={filters.exclude_location_mode} options={[{value:'workplace',label:'Andere passende Standorte zulassen'},{value:'job',label:'Ganze Stelle ausschließen'}]} onchange={value => filters.exclude_location_mode = value as 'workplace' | 'job'} /><label class="check"><input type="checkbox" bind:checked={filters.located_only} />Nur Stellen mit Kartenpunkt</label><details class="filter-help"><summary><Icon name="question" />Wie gelten Ortsregeln?</summary><p class="hint">Normalerweise genügt ein passender, nicht ausgeschlossener Arbeitsort. „Ganze Stelle ausschließen“ entfernt Anzeigen mit irgendeinem ausgeschlossenen Arbeitsort, auch Remote-Stellen. Unbekannte Orte sind kein Beleg für einen Ausschluss.</p></details></fieldset>
        <fieldset class="filter-panel etched"><legend><Icon name="document" />Textregeln</legend><label for="text_scope">Suchen in</label><NtSelect id="text_scope" label="Textbereich" value={filters.text_scope} options={[{value:'both',label:'Titel und Beschreibung'},{value:'title',label:'Nur Titel'},{value:'description',label:'Nur Beschreibung'}]} onchange={value => filters.text_scope = value as 'both' | 'title' | 'description'} />
          {#each ['required_text','excluded_text'] as key}{@const name = key as 'required_text' | 'excluded_text'}<div class="text-rule-group"><strong>{name === 'required_text' ? 'Muss enthalten' : 'Darf nicht enthalten'}</strong><div class="repeat-list">{#each filters[name] as term, i}<div class="repeat-row text-rule"><label class="sr-only" for={`${name}-${i}`}>Textregel {i+1}</label><input id={`${name}-${i}`} maxlength="100" bind:value={filters[name][i]} placeholder={name === 'required_text' ? 'z. B. Python' : 'z. B. Rufbereitschaft'} /><button class="btn repeat-remove" type="button" aria-label={`Textregel ${i+1} entfernen`} onclick={() => filters[name] = filters[name].filter((_, index) => index !== i)}><Icon name="cross" /></button></div>{/each}<button class="btn repeat-add" type="button" disabled={filters[name].length >= 10} onclick={() => filters[name] = [...filters[name], '']}><Icon name="plus" />Textregel</button></div></div>{/each}
          <p class="hint">Alle Pflichttexte müssen vorkommen. Kein Ausschlusstext darf vorkommen. Groß-/Kleinschreibung ist egal.</p><details class="filter-help"><summary><Icon name="question" />Wörtliche Ausschlüsse</summary><p class="hint">„Rufbereitschaft“ schließt auch „keine Rufbereitschaft“ aus. Für belegte Zusagen nutze Merkmale und Benefits.</p></details>
        </fieldset>
        <p class="hint advanced-hint">Merkmale &amp; Benefits: Alle ausgewählten Merkmale müssen belegt sein. Bis zu 20 pro Zustand.</p>
        {#each Object.entries(config.attribute_groups) as [group, definitions]}<fieldset class="filter-panel etched"><legend>{config.attribute_group_labels[group] || group}</legend>{#each definitions as definition}<label class="check"><input type="checkbox" value={definition.code} checked={filters.attributes.includes(definition.code)} onchange={event => toggle('attributes', definition.code, event.currentTarget.checked)} />{definition.label}</label>{/each}</fieldset>{/each}
        <fieldset class="filter-panel etched"><legend><Icon name="calendar" />Veröffentlichung</legend><label for="posted_days">Veröffentlicht in den letzten Tagen</label><input id="posted_days" type="number" min="1" max="365" value={filters.posted_days ?? ''} oninput={event => filters.posted_days = event.currentTarget.value === '' ? null : event.currentTarget.valueAsNumber} /></fieldset>
      </div></details>
      <button class="btn" type="submit"><Icon name="tick" />Filter anwenden</button>
    </form>
  </NtScroll>
</details>
