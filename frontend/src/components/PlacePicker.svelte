<script lang="ts">
  import { tick } from "svelte";
  import { getPlaces } from "../lib/api";
  import {
    drawMap,
    isPoint,
    locate,
    MAP,
    MAX_PLACES,
    placeName,
    RADII,
    radiusLabel,
    readPlaces,
    writePlaces,
    type PlaceChoice,
    type Point,
    type Town,
  } from "../lib/places";
  import { suggest } from "../lib/suggest";
  import type { Filters } from "../lib/types";
  import Icon from "./Icon.svelte";

  let {
    filters = $bindable(),
    open,
    defaultKm,
  }: { filters: Filters; open: boolean; defaultKm: number } = $props();

  const places = $derived(readPlaces(filters));
  let chosen = $state(0);
  const active = $derived(Math.min(chosen, places.length - 1));
  const current = $derived(places[active]);
  let text = $state("");
  let input = $state<HTMLInputElement>();
  let ownRadius = $state(false); // "Eigener" stays chosen while the slider passes 10, 25 or 50
  const custom = $derived(
    current !== undefined && (ownRadius || !RADII.some((radius) => radius.km === current.km)),
  );

  function change(next: PlaceChoice[]) {
    writePlaces(filters, next, defaultKm);
  }
  function choose(index: number) {
    chosen = index;
    ownRadius = false;
  }
  export function add(name = text) {
    name = name.trim();
    text = "";
    if (!name) return;
    const known = places.findIndex((place) => place.name.toLowerCase() === name.toLowerCase());
    if (known >= 0) return choose(known);
    if (places.length >= MAX_PLACES) return;
    change([...places, { name, km: current?.km ?? defaultKm }]);
    choose(places.length - 1);
  }
  let failed = $state(false);
  async function useLocation() {
    failed = false;
    try {
      add(await locate());
    } catch {
      failed = true;
    }
  }
  async function remove(index: number) {
    change(places.filter((_, i) => i !== index));
    choose(index < active ? active - 1 : Math.min(active, places.length - 1));
    await tick();
    input?.focus(); // the removed chip had the focus
  }
  function setRadius(km: number) {
    change(places.map((place, i) => (i === active ? { ...place, km } : place)));
  }

  // The points come from the server, which finds a place here exactly as the search will.
  let points = $state<Record<string, Point | string>>({});
  let towns = $state<Town[]>([]);
  const names = $derived(places.map((place) => place.name));
  const widest = $derived(Math.max(0, ...places.map((place) => place.km)));
  $effect(() => {
    if (!open || !names.length) return;
    const asked = names;
    const radius = widest;
    const controller = new AbortController();
    const timer = setTimeout(async () => {
      try {
        const found = await getPlaces(asked, radius, controller.signal);
        points = Object.fromEntries(
          asked.map((name, i) => {
            const { lat, lon, error } = found.places[i];
            return [name, lat === null || lon === null ? (error ?? "") : { lat, lon }];
          }),
        );
        towns = found.towns;
      } catch {
        /* the map is optional; the search itself reports a place it cannot find */
      }
    }, 150);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  });
  const problem = (name: string) => (typeof points[name] === "string" ? points[name] : "");
  const problems = $derived([...new Set(names.map(problem).filter(Boolean))]);
  const drawn = $derived.by(() => {
    const located = places.flatMap((place, i) => {
      const point = points[place.name];
      return point && typeof point !== "string" ? [{ ...place, ...point, i }] : [];
    });
    if (!located.length) return null;
    return drawMap(
      located,
      towns,
      located.findIndex((place) => place.i === active),
    );
  });
  const summary = $derived(
    places.map((place) => `${placeName(place.name)} ${radiusLabel(place.km)}`).join(", "),
  );
</script>

<div class="field">
  <label for="location">Orte</label>
  <div class="place-field" data-suggest-box>
    {#each places as place, i (place.name + i)}
      <span class="place-chip" class:active={i === active} class:unknown={problem(place.name)}>
        <button
          type="button"
          aria-pressed={i === active}
          aria-label={`Umkreis für ${placeName(place.name)} ändern, jetzt ${radiusLabel(place.km)}`}
          onclick={() => choose(i)}>{placeName(place.name)} {radiusLabel(place.km)}</button
        ><button
          type="button"
          class="place-remove"
          aria-label={`${placeName(place.name)} entfernen`}
          onclick={() => void remove(i)}><Icon name="x" /></button
        >
      </span>
    {/each}
    {#if places.length < MAX_PLACES}<input
        id="location"
        maxlength="100"
        autocomplete="off"
        enterkeyhint="done"
        placeholder={places.length ? "Ort hinzufügen" : "Ort oder PLZ"}
        bind:this={input}
        bind:value={text}
        use:suggest={{ kind: "place", onChoose: add }}
        onkeydown={(event) => {
          // Enter adds the place first; in the empty field it applies the filters.
          if (event.key !== "Enter" || event.defaultPrevented || !text.trim()) return;
          event.preventDefault();
          add();
        }}
        onblur={() => add()}
      />{#if !places.some((place) => isPoint(place.name))}<button
          type="button"
          class="chip"
          onclick={() => void useLocation()}><Icon name="locate" />Mein Standort</button
        >{/if}{/if}
  </div>
  {#if failed}<p class="place-problem" role="status">
      Dein Standort ließ sich nicht ermitteln. Gib den Ort ein.
    </p>{/if}
  {#each problems as message (message)}<p class="place-problem" role="status">{message}</p>{/each}
  {#if current}
    {#if places.length > 1}<p class="place-hint">
        Umkreis für <strong>{placeName(current.name)}</strong>. Tippe oben einen Ort an, um seinen
        Umkreis zu ändern.
      </p>{/if}
    <div class="seg seg-even" role="group" aria-label={`Umkreis für ${placeName(current.name)}`}>
      {#each RADII as radius (radius.km)}<button
          type="button"
          aria-pressed={!custom && current.km === radius.km}
          onclick={() => {
            ownRadius = false;
            setRadius(radius.km);
          }}>{radius.label}</button
        >{/each}<button type="button" aria-pressed={custom} onclick={() => (ownRadius = true)}
        >Eigener</button
      >
    </div>
    {#if custom}<label class="radius-range"
        ><span class="sr-only">Umkreis in km</span><input
          type="range"
          min="5"
          max={Math.max(150, current.km)}
          step="5"
          value={current.km}
          oninput={(event) => setRadius(Number(event.currentTarget.value))}
        /><span>+{current.km} km</span></label
      >{/if}
    {#if drawn}<svg
        class="place-map"
        viewBox={`0 0 ${MAP.width} ${MAP.height}`}
        role="img"
        aria-label={`Karte: ${summary}`}
      >
        {#each drawn.circles as circle}<circle
            class="map-area"
            cx={circle.x}
            cy={circle.y}
            r={circle.r}
          />{/each}
        {#each drawn.dots as dot}<circle class="map-town" cx={dot.x} cy={dot.y} r="3" />{/each}
        {#each drawn.circles as circle}<circle
            class="map-place"
            cx={circle.x}
            cy={circle.y}
            r="5"
          />{/each}
        {#each drawn.labels as label}<text
            class:active={label.active}
            x={label.x}
            y={label.y}
            text-anchor={label.anchor}>{label.text}</text
          >{/each}
      </svg>{/if}
  {/if}
</div>
