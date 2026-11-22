<script module lang="ts">
  type Point = [number, number] | { lat: number; lng: number };
  interface Bounds {
    pad(ratio: number): Bounds;
    contains(point: Point): boolean;
  }
  interface MapObject {
    attributionControl: { setPrefix(value: boolean): void };
    on(name: string, handler: () => void): MapObject;
    getZoom(): number;
    getMaxZoom(): number;
    getBounds(): Bounds;
    project(point: Point, zoom: number): { x: number; y: number };
    fitBounds(bounds: Point[], options?: Record<string, unknown>): void;
    invalidateSize(options?: Record<string, unknown>): void;
    remove(): void;
  }
  interface LayerGroup {
    addTo(map: MapObject): LayerGroup;
    clearLayers(): void;
  }
  interface Layer {
    addTo(target: MapObject | LayerGroup): Layer;
    bindPopup(content: HTMLElement): Layer;
    bindTooltip(content: HTMLElement): Layer;
    on(name: string, handler: () => void): Layer;
    getBounds(): { getSouthWest(): Point; getNorthEast(): Point };
  }
  interface Leaflet {
    map(node: HTMLElement, options: Record<string, unknown>): MapObject;
    layerGroup(): LayerGroup;
    tileLayer(url: string, options: Record<string, unknown>): Layer;
    marker(point: Point, options: Record<string, unknown>): Layer;
    circle(point: Point, options: Record<string, unknown>): Layer;
    circleMarker(point: Point, options: Record<string, unknown>): Layer;
    divIcon(options: Record<string, unknown>): unknown;
    Icon: { Default: { imagePath: string } };
  }
  let consentGranted = false;
  let leafletReady: Promise<Leaflet> | undefined;
  let stylesheetLoaded = false;
  let styleRequest: Promise<void> | undefined;
  let scriptRequest: Promise<void> | undefined;
  function leaflet(): Leaflet | undefined {
    return (window as Window & { L?: Leaflet }).L;
  }
  export function loadLeaflet(): Promise<Leaflet> {
    if (leafletReady) return leafletReady;
    leafletReady = Promise.all([
      stylesheetLoaded
        ? Promise.resolve()
        : (styleRequest ??= new Promise<void>((resolve, reject) => {
            const link = document.createElement("link");
            link.rel = "stylesheet";
            link.href = "/static/vendor/leaflet/leaflet.css";
            link.onload = () => {
              stylesheetLoaded = true;
              resolve();
            };
            link.onerror = () => {
              link.remove();
              styleRequest = undefined;
              reject(new Error("Map styles unavailable"));
            };
            document.head.append(link);
          })),
      leaflet()
        ? Promise.resolve()
        : (scriptRequest ??= new Promise<void>((resolve, reject) => {
            const script = document.createElement("script");
            script.src = "/static/vendor/leaflet/leaflet.js";
            script.onload = () => resolve();
            script.onerror = () => {
              script.remove();
              scriptRequest = undefined;
              reject(new Error("Map library unavailable"));
            };
            document.head.append(script);
          })),
    ])
      .then(() => {
        const result = leaflet();
        if (!result) throw new Error("Map library unavailable");
        return result;
      })
      .catch((error) => {
        leafletReady = undefined;
        throw error;
      });
    return leafletReady;
  }
</script>

<script lang="ts">
  import { onMount, tick } from "svelte";
  import type { MapArea, MapPoint } from "../lib/types";
  import InfoTip from "./InfoTip.svelte";
  let {
    query,
    areas,
    regions = [],
    excludedRegions = [],
    regionLabels = {},
    includeRemoteAnywhere = false,
    selected = "",
    error = null,
  }: {
    query: string; // of /web/map: the search whose jobs the map shows
    areas: MapArea[];
    regions?: string[];
    excludedRegions?: string[];
    regionLabels?: Record<string, string>;
    includeRemoteAnywhere?: boolean;
    selected?: string;
    error?: string | null;
  } = $props();
  let expanded = $state(consentGranted);
  let points = $state.raw<MapPoint[]>([]);
  let ready = $state(false);
  let loading = $state(false);
  let status = $state("");
  let canvas: HTMLDivElement;
  let map: MapObject | undefined;
  let layers: LayerGroup | undefined;
  let markers: LayerGroup | undefined;
  let data: MapPoint[] = [];
  let selectedId = "";
  let fitted: unknown[] = [];
  // Grid cell edge in screen pixels: points closer than this at the current zoom merge.
  // 80 like Leaflet.markercluster: wider than the largest icon, so clusters rarely overlap.
  const CELL = 80;
  let observer: ResizeObserver | undefined;
  let disposed = true;
  let frame: number | undefined;
  const valid = (point: { lat: number; lon: number }) =>
    Number.isFinite(point.lat) &&
    Number.isFinite(point.lon) &&
    Math.abs(point.lat) <= 90 &&
    Math.abs(point.lon) <= 180;

  // Keep the current search in the URL so "Zurück" on the job page returns to these results.
  const jobPage = (point: MapPoint) =>
    "/jobs/" + encodeURIComponent(point.id) + window.location.search;
  function popup(point: MapPoint): HTMLElement {
    const node = document.createElement("div");
    for (const [className, value] of [
      ["job-map-popup-title", point.title],
      ["job-map-popup-company", point.company_name],
      ["job-map-popup-place", point.location_text],
      [
        "job-map-popup-note",
        point.precision === "unknown" ? "Ungefähre Lage" : "Kartenpunkt; Adresse nicht verifiziert",
      ],
    ]) {
      const paragraph = document.createElement("p");
      paragraph.className = className;
      paragraph.textContent = value;
      node.append(paragraph);
    }
    // Map points carry no source URL; the job page shows it (one keyless request per job).
    const link = document.createElement("a");
    link.href = jobPage(point);
    link.textContent = "Details ansehen";
    node.append(link);
    return node;
  }
  function clusterPopup(members: MapPoint[]): HTMLElement {
    const node = document.createElement("div");
    const heading = document.createElement("p");
    heading.className = "job-map-popup-title";
    heading.textContent = `${members.length} Stellen · ${members[0].location_text}`;
    const list = document.createElement("ul");
    list.className = "job-map-cluster-list";
    for (const point of members.slice(0, 20)) {
      const label = document.createElement("a");
      label.href = jobPage(point);
      label.textContent = `${point.title} · ${point.company_name}`;
      const item = document.createElement("li");
      item.append(label);
      list.append(item);
    }
    node.append(heading, list);
    if (members.length > 20) {
      const more = document.createElement("p");
      more.className = "job-map-popup-note";
      more.textContent = `+ ${members.length - 20} weitere`;
      node.append(more);
    }
    return node;
  }
  // ponytail: grid clustering in screen pixels, recomputed on every move; fine for the
  // 10k point cap, switch to a spatial index (supercluster) if that cap is raised a lot.
  function render() {
    const L = leaflet();
    if (!map || !markers || !L || disposed) return;
    markers.clearLayers();
    const zoom = map.getZoom();
    const view = map.getBounds().pad(0.5);
    const cells = new Map<string, MapPoint[]>();
    for (const point of data) {
      if (!view.contains([point.lat, point.lon])) continue;
      const { x, y } = map.project([point.lat, point.lon], zoom);
      const key = `${Math.floor(x / CELL)}:${Math.floor(y / CELL)}`;
      const cell = cells.get(key);
      if (cell) cell.push(point);
      else cells.set(key, [point]);
    }
    for (const members of cells.values()) {
      const first = members[0];
      const zIndexOffset = members.some((point) => point.id === selectedId) ? 1000 : 0;
      if (members.length === 1) {
        L.marker([first.lat, first.lon], {
          title: first.title,
          alt: "Stellenstandort",
          keyboard: true,
          zIndexOffset,
        })
          .bindPopup(popup(first))
          .addTo(markers);
        continue;
      }
      const centre: Point = [
        members.reduce((sum, point) => sum + point.lat, 0) / members.length,
        members.reduce((sum, point) => sum + point.lon, 0) / members.length,
      ];
      const size = members.length < 10 ? 30 : members.length < 100 ? 36 : 44;
      const cluster = L.marker(centre, {
        icon: L.divIcon({
          html: `<span>${members.length}</span>`,
          className: "job-map-cluster",
          iconSize: [size, size],
        }),
        title: `${members.length} Stellen`,
        alt: `${members.length} Stellen`,
        keyboard: true,
        zIndexOffset,
      }).addTo(markers);
      // Many jobs share one city or postcode point; zooming never splits those, so list them.
      const samePlace = members.every(
        (point) => point.lat === first.lat && point.lon === first.lon,
      );
      if (samePlace || zoom >= map.getMaxZoom()) cluster.bindPopup(clusterPopup(members));
      else
        cluster.on("click", () =>
          map?.fitBounds(
            members.map((point) => [point.lat, point.lon]),
            { padding: [24, 24] },
          ),
        );
    }
  }
  function update(snapshot: { points: MapPoint[]; areas: MapArea[]; selected: string }) {
    const L = leaflet();
    if (!map || !layers || !L || disposed) return;
    layers.clearLayers();
    const visiblePoints = snapshot.points.filter(valid);
    const visibleAreas = snapshot.areas
      .slice(0, 60)
      .filter((area) => valid(area) && area.radius_km >= 1 && area.radius_km <= 500);
    data = visiblePoints;
    selectedId = snapshot.selected;
    const pointBounds: Point[] = visiblePoints.map((point) => [point.lat, point.lon]);
    const areaBounds: Point[] = [];
    for (const area of visibleAreas) {
      const centre: Point = [area.lat, area.lon];
      const color = area.excluded ? "#a00000" : "#000080";
      const label = document.createElement("span");
      label.textContent = `${area.excluded ? "Ausgeschlossen" : "Suchgebiet"}: ${area.label} · ${area.radius_km} km`;
      const circle = L.circle(centre, {
        radius: area.radius_km * 1000,
        color,
        weight: 2,
        dashArray: area.excluded ? "6 4" : null,
        fillColor: color,
        fillOpacity: 0.08,
      })
        .bindTooltip(label)
        .addTo(layers);
      const clone = document.createElement("span");
      clone.textContent = label.textContent;
      L.circleMarker(centre, { radius: 5, weight: 2, color, fillColor: "#fff", fillOpacity: 1 })
        .bindTooltip(clone)
        .addTo(layers);
      areaBounds.push(circle.getBounds().getSouthWest(), circle.getBounds().getNorthEast());
    }
    map.invalidateSize({ pan: false });
    // Selecting a job must not snap the view back; only a new result set refits it.
    const refit = snapshot.points !== fitted[0] || snapshot.areas !== fitted[1];
    fitted = [snapshot.points, snapshot.areas];
    if (!refit) render();
    else if (areaBounds.length)
      map.fitBounds(areaBounds, { padding: [14, 14], maxZoom: 13, animate: false });
    else if (pointBounds.length)
      map.fitBounds(pointBounds, { padding: [18, 18], maxZoom: 12, animate: false });
    else
      map.fitBounds(
        [
          [45.8, 5.8],
          [55.1, 17.2],
        ],
        { animate: false },
      );
    if (refit) render();
    const included = visibleAreas.filter((area) => !area.excluded).length;
    status = `${included} Suchgebiete · ${visibleAreas.length - included} ausgeschlossene Gebiete · ${visiblePoints.length} Kartenpunkte aller passenden Stellen.`;
  }
  async function openMap() {
    if (loading || ready || error) return;
    consentGranted = true;
    expanded = true;
    loading = true;
    status = "Karte wird geladen …";
    try {
      const L = await loadLeaflet();
      if (disposed || error) return;
      ready = true;
      await tick();
      if (disposed || error || !canvas.isConnected) return;
      L.Icon.Default.imagePath = "/static/vendor/leaflet/images/";
      map = L.map(canvas, {
        scrollWheelZoom: false,
        keyboard: true,
        zoomAnimation: false,
        fadeAnimation: false,
        markerZoomAnimation: false,
        minZoom: 3,
        maxZoom: 17,
      });
      map.attributionControl.setPrefix(false);
      // A view before any layer: a search area's circle has no bounds on a map without
      // one, and opening the map on a search with a place failed.
      map.fitBounds(
        [
          [45.8, 5.8],
          [55.1, 17.2],
        ],
        { animate: false },
      );
      let reported = false;
      L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
        attribution:
          '&copy; <a href="https://www.openstreetmap.org/copyright" rel="noopener noreferrer">OpenStreetMap</a> contributors · Orte: <a href="https://www.geonames.org/" rel="noopener noreferrer">GeoNames</a> (CC BY 4.0)',
        referrerPolicy: "origin",
        updateWhenIdle: true,
        updateWhenZooming: false,
        keepBuffer: 1,
        maxZoom: 17,
      })
        .on("tileerror", () => {
          if (!disposed && !reported)
            status = "Einige Kartenkacheln fehlen. Stellenliste und Suchgebiete bleiben verfügbar.";
          reported = true;
        })
        .addTo(map);
      layers = L.layerGroup().addTo(map);
      markers = L.layerGroup().addTo(map);
      map.on("moveend", render);
      observer =
        typeof ResizeObserver === "function"
          ? new ResizeObserver(() => {
              if (canvas.offsetWidth && canvas.offsetHeight) map?.invalidateSize({ pan: false });
            })
          : undefined;
      observer?.observe(canvas);
      update({ points, areas, selected });
    } catch {
      ready = false;
      map?.remove();
      map = undefined;
      observer?.disconnect();
      if (!disposed) status = "Karte konnte nicht geladen werden. Bitte erneut versuchen.";
    } finally {
      if (!disposed) loading = false;
    }
  }
  // Points are fetched only while the map is open: most searches never show it, and they
  // were up to 2.5 MB of every search response. Derived, so that selecting another result
  // (a new view object with the same query) does not fetch them again.
  const wanted = $derived(ready && !error ? query : null);
  $effect(() => {
    if (wanted === null) return;
    const controller = new AbortController();
    fetch("/web/map?" + wanted, {
      signal: controller.signal,
      headers: { Accept: "application/json" },
    })
      .then((response) => (response.ok ? response.json() : { points: [] }))
      .then((body: { points: MapPoint[] }) => (points = body.points))
      .catch(() => {});
    return () => controller.abort();
  });
  $effect(() => {
    const snapshot = { points, areas, selected };
    if (!ready || !map) return;
    if (error) {
      layers?.clearLayers();
      markers?.clearLayers();
      data = [];
    } else update(snapshot);
  });
  $effect(() => {
    if (expanded && ready) {
      frame = requestAnimationFrame(() => {
        if (!disposed) map?.invalidateSize({ pan: false });
      });
      return () => {
        if (frame !== undefined) cancelAnimationFrame(frame);
      };
    }
  });
  onMount(() => {
    disposed = false;
    if (consentGranted && !error) void openMap();
    return () => {
      disposed = true;
      observer?.disconnect();
      map?.remove();
      map = undefined;
    };
  });
</script>

<details class="job-map-panel" bind:open={expanded}>
  <summary
    >Karte · Suchgebiete<InfoTip
      label="Hinweis zur Karte"
      text="Blau: Suchgebiete. Rot gestrichelt: ausgeschlossene Gebiete. Kreise zeigen Luftlinie, keine Fahrzeit. Kartenpunkte sind teilweise ungefähre Orts- oder PLZ-Punkte und zeigen die bekannten Arbeitsorte aller passenden Stellen. Zahlen fassen nahe Stellen zusammen; hineinzoomen oder anklicken teilt sie auf."
    /></summary
  >
  {#if regions.length || excludedRegions.length || includeRemoteAnywhere}
    <p class="hint map-filter-summary">
      {#if regions.length}Bundesländer: {regions
          .map((code) => regionLabels[code] || code)
          .join(", ")}.{/if}
      {#if excludedRegions.length}Ausgeschlossen: {excludedRegions
          .map((code) => regionLabels[code] || code)
          .join(", ")}.{/if}
      {#if includeRemoteAnywhere}Zusätzlich vollständig remote, unabhängig vom Arbeitsort.{/if}
      {#if regions.length || excludedRegions.length}Landesgrenzen werden nicht eingezeichnet.{/if}
    </p>
  {/if}
  {#if error}<p class="hint">Karte nicht verfügbar, bis die Ortsangaben korrigiert sind.</p>{/if}
  <p class="map-attribution" hidden={!ready || !!error}>
    &copy; <a href="https://www.openstreetmap.org/copyright" rel="noopener noreferrer"
      >OpenStreetMap-Mitwirkende</a
    >
    · Orte und PLZ: <a href="https://www.geonames.org/" rel="noopener noreferrer">GeoNames</a> (CC BY
    4.0)
  </p>
  <div class="map-introduction" hidden={ready || !!error}>
    <button class="btn" type="button" disabled={loading} onclick={() => void openMap()}
      >{loading ? "Karte wird geladen …" : "Karte öffnen"}</button
    ><InfoTip
      label="Datenschutzhinweis zur Karte"
      text="Beim Öffnen lädt dein Browser Kartenkacheln von OpenStreetMap. Dabei werden IP-Adresse und Kartenausschnitt übertragen."
    />
  </div>
  <!-- svelte-ignore a11y_no_noninteractive_tabindex (Leaflet provides keyboard navigation inside this labelled map region.) -->
  <div
    class="job-map-canvas"
    bind:this={canvas}
    tabindex="0"
    role="region"
    aria-label="Karte mit Stellen und Suchgebieten"
    aria-live="off"
    hidden={!ready || !!error}
  ></div>
  <p class="hint map-status" role="status" aria-live="polite">{status}</p>
</details>
