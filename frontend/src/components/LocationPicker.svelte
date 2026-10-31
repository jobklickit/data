<script lang="ts">
  import { onMount, tick } from "svelte";
  import { loadLeaflet } from "./MapPanel.svelte";
  import Icon from "./Icon.svelte";
  import InfoTip from "./InfoTip.svelte";
  import type { MapArea } from "../lib/types";
  type LatLng = { lat: number; lng: number; wrap(): LatLng };
  type Bounds = { extend(other: Bounds): Bounds };
  type Shape = {
    addTo(map: PickerMap): Shape;
    remove(): void;
    getBounds(): Bounds;
    bindTooltip(text: string): Shape;
  };
  interface PickerMap {
    attributionControl: { setPrefix(value: boolean): void };
    on(name: "click", handler: (event: { latlng: LatLng }) => void): void;
    fitBounds(bounds: Bounds | [number, number][], options?: Record<string, unknown>): void;
    remove(): void;
  }
  interface PickerLeaflet {
    map(node: HTMLElement, options: Record<string, unknown>): PickerMap;
    tileLayer(url: string, options: Record<string, unknown>): Shape;
    marker(point: [number, number], options?: Record<string, unknown>): Shape;
    circle(point: [number, number], options: Record<string, unknown>): Shape;
    Icon: { Default: { imagePath: string } };
  }
  let {
    lat,
    lon,
    radius,
    areas = [],
    onPick,
  }: {
    lat: number | null;
    lon: number | null;
    radius: number;
    areas?: MapArea[];
    onPick: (lat: number, lon: number) => void;
  } = $props();
  let open = $state(false);
  let loading = $state(false);
  let status = $state("");
  let canvas = $state<HTMLDivElement>();
  let L: PickerLeaflet | undefined;
  let map: PickerMap | undefined;
  let shapes: Shape[] = [];
  let fitted: string | null = null;

  const finite = (value: number | null): value is number =>
    typeof value === "number" && Number.isFinite(value);
  function draw(point: {
    lat: number | null;
    lon: number | null;
    radius: number;
    areas: MapArea[];
  }) {
    if (!L || !map) return;
    for (const shape of shapes) shape.remove();
    shapes = [];
    const circles: Shape[] = [];
    if (finite(point.lat) && finite(point.lon)) {
      const centre: [number, number] = [point.lat, point.lon];
      circles.push(
        L.circle(centre, {
          radius: Math.min(500, Math.max(1, point.radius || 25)) * 1000,
          color: "#5c7a00",
          weight: 2,
          fillOpacity: 0.08,
        }).addTo(map),
      );
      shapes.push(L.marker(centre, { keyboard: false }).addTo(map));
    }
    for (const area of point.areas) {
      const color = area.excluded ? "#a00000" : "#000080";
      circles.push(
        L.circle([area.lat, area.lon], {
          radius: Math.min(500, Math.max(1, area.radius_km || 25)) * 1000,
          color,
          weight: 2,
          dashArray: area.excluded ? "6 4" : null,
          fillColor: color,
          fillOpacity: 0.08,
        })
          .bindTooltip(`${area.excluded ? "Ausgeschlossen" : "Suchgebiet"}: ${area.label}`)
          .addTo(map),
      );
    }
    shapes.push(...circles);
    // ponytail: refit only when the set of places changes; a map click keeps the user's view.
    const key =
      point.areas.map((area) => `${area.label}|${area.radius_km}|${area.excluded}`).join(";") +
      (circles.length && !point.areas.length ? "gps" : "");
    if (key === fitted) return;
    fitted = key;
    if (!circles.length)
      map.fitBounds(
        [
          [45.8, 5.8],
          [55.1, 17.2],
        ],
        { animate: false },
      );
    else
      map.fitBounds(
        circles
          .slice(1)
          .reduce((bounds, circle) => bounds.extend(circle.getBounds()), circles[0].getBounds()),
        { maxZoom: 11, animate: false },
      );
  }
  async function show() {
    if (open || loading) return;
    loading = true;
    status = "Karte wird geladen …";
    try {
      L = (await loadLeaflet()) as unknown as PickerLeaflet;
      open = true;
      await tick();
      if (!canvas) return;
      L.Icon.Default.imagePath = "/static/vendor/leaflet/images/";
      // A starting view is required before layers can report bounds (the circle in draw()).
      map = L.map(canvas, {
        center: [51.1, 10.4],
        zoom: 5,
        scrollWheelZoom: false,
        zoomAnimation: false,
        minZoom: 3,
        maxZoom: 17,
      });
      map.attributionControl.setPrefix(false);
      L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
        attribution:
          '&copy; <a href="https://www.openstreetmap.org/copyright" rel="noopener noreferrer">OpenStreetMap</a> · Orte: <a href="https://www.geonames.org/" rel="noopener noreferrer">GeoNames</a>',
        referrerPolicy: "origin",
        maxZoom: 17,
      }).addTo(map);
      map.on("click", (event) => {
        const point = event.latlng.wrap();
        onPick(point.lat, point.lng);
      });
      draw({ lat, lon, radius, areas });
      status = "Tippe auf die Karte, um den Mittelpunkt deiner Suche zu setzen.";
    } catch (error) {
      console.error("Kartenauswahl:", error);
      map?.remove();
      map = undefined;
      open = false;
      status = "Karte konnte nicht geladen werden. Bitte erneut versuchen.";
    } finally {
      loading = false;
    }
  }
  $effect(() => {
    draw({ lat, lon, radius, areas });
  });
  onMount(() => () => {
    map?.remove();
    map = undefined;
  });
</script>

{#if !open}<span class="picker-open"
    ><button class="btn" type="button" disabled={loading} onclick={() => void show()}
      ><Icon name="map" />Auf Karte wählen</button
    ><InfoTip
      label="Datenschutzhinweis zur Karte"
      text="Beim Öffnen lädt dein Browser Kartenkacheln von OpenStreetMap. Dabei werden IP-Adresse und Kartenausschnitt übertragen."
    /></span
  >{/if}
<div class="location-picker">
  <!-- svelte-ignore a11y_no_noninteractive_tabindex (Leaflet provides keyboard navigation inside this labelled map region.) -->
  <div
    class="location-picker-map"
    bind:this={canvas}
    hidden={!open}
    tabindex="0"
    role="region"
    aria-label="Karte zum Setzen des Suchorts"
  ></div>
  <p class="hint location-picker-status" role="status">{status}</p>
</div>
