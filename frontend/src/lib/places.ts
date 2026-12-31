import type { Filters } from "./types.ts";

export interface PlaceChoice {
  name: string;
  km: number;
}
export interface Point {
  lat: number;
  lon: number;
}
export type Town = Point & { name: string };

// "nur Ort" is a small radius around the place's point: the backend has no "inside the town".
export const RADII = [
  { km: 5, label: "nur Ort" },
  { km: 10, label: "+10 km" },
  { km: 25, label: "+25 km" },
  { km: 50, label: "+50 km" },
];
export const MAX_PLACES = 6; // location and five locations
export const radiusLabel = (km: number) => (km === 5 ? "nur Ort" : `+${km} km`);

// A search takes one main place (location and radius_km, or coordinates) and more places with
// a radius each. They mean the same, so the sheet shows and edits them as one list.
export function readPlaces(filters: Filters): PlaceChoice[] {
  const { latitude, longitude } = filters;
  const main =
    filters.location ||
    (typeof latitude === "number" && typeof longitude === "number"
      ? `${latitude.toFixed(6)}, ${longitude.toFixed(6)}`
      : "");
  return [
    ...(main ? [{ name: main, km: filters.radius_km }] : []),
    // A place from a URL without its own radius uses radius_km, as the backend does.
    ...filters.locations.map((name, i) => ({
      name,
      km: filters.location_radii[i] ?? filters.radius_km,
    })),
  ].filter((place) => place.name.trim());
}

export function writePlaces(filters: Filters, places: PlaceChoice[], defaultKm: number) {
  const [main, ...more] = places;
  filters.location = main?.name ?? ""; // coordinates too: the backend reads "48.5, 9.05"
  filters.latitude = filters.longitude = null;
  filters.radius_km = main?.km ?? defaultKm;
  filters.locations = more.map((place) => place.name);
  filters.location_radii = more.map((place) => place.km);
}

export const isPoint = (name: string) => /^\s*[+-]?\d+(\.\d+)?\s*,\s*[+-]?\d/.test(name);
export const placeName = (name: string) => (isPoint(name) ? "Browserstandort" : name);

// The browser's location as a place name. About 1 km: enough for a radius of 25 km, and the
// coordinates end up in the URL.
export function locate(): Promise<string> {
  return new Promise((resolve, reject) => {
    if (!navigator.geolocation) return reject(new Error("no geolocation"));
    navigator.geolocation.getCurrentPosition(
      ({ coords }) => resolve(`${coords.latitude.toFixed(2)}, ${coords.longitude.toFixed(2)}`),
      reject,
      { timeout: 10_000, maximumAge: 600_000 },
    );
  });
}

export const MAP = { width: 392, height: 200 };
type Label = {
  text: string;
  x: number;
  y: number;
  anchor: "start" | "middle" | "end";
  active: boolean;
};

// The map shows every place and the full width of each circle; a large circle runs out at the
// top and bottom, as the map is twice as wide as high.
export function drawMap(places: (PlaceChoice & Point)[], towns: Town[], active: number) {
  const { width, height } = MAP;
  const parallel = Math.cos(
    ((Math.min(...places.map((p) => p.lat)) + Math.max(...places.map((p) => p.lat))) / 2) *
      (Math.PI / 180),
  );
  const flat = places.map((p) => ({ x: p.lon * 111.3 * parallel, y: -p.lat * 111.3, km: p.km }));
  const left = Math.min(...flat.map((p) => p.x - p.km));
  const right = Math.max(...flat.map((p) => p.x + p.km));
  const top = Math.min(...flat.map((p) => p.y));
  const bottom = Math.max(...flat.map((p) => p.y));
  const scale = Math.min((width * 0.8) / (right - left), (height * 0.7) / (bottom - top || 1e-9));
  const at = (x: number, y: number) => ({
    x: width / 2 + (x - (left + right) / 2) * scale,
    y: height / 2 + (y - (top + bottom) / 2) * scale,
  });
  const circles = flat.map((p) => ({ ...at(p.x, p.y), r: Math.max(p.km * scale, 8) }));

  const taken = circles.map(({ x, y }) => ({
    left: x - 8,
    right: x + 8,
    top: y - 8,
    bottom: y + 8,
  }));
  // A name goes right of its dot, else left, above or below it, else nowhere: the towns come
  // largest first, so a small one gives way.
  function label(text: string, x: number, y: number, active = false): Label | null {
    const length = text.length * 6.3;
    for (const [anchor, dx, dy] of [
      ["start", 9, 0],
      ["end", -9, 0],
      ["middle", 0, -15],
      ["middle", 0, 15],
    ] as const) {
      const from = x + dx - { start: 0, middle: length / 2, end: length }[anchor];
      const box = { left: from, right: from + length, top: y + dy - 7, bottom: y + dy + 7 };
      if (box.left < 4 || box.right > width - 4 || box.top < 2 || box.bottom > height - 2) continue;
      const covered = taken.some(
        (other) =>
          box.left < other.right &&
          box.right > other.left &&
          box.top < other.bottom &&
          box.bottom > other.top,
      );
      if (covered) continue;
      taken.push(box);
      return { text, x: x + dx, y: y + dy + 4, anchor, active };
    }
    return null;
  }
  const order = places.map((_, i) => i).sort((a, b) => Number(b === active) - Number(a === active));
  const labels = order.map((i) =>
    label(
      placeName(places[i].name).replace(/^(?:[A-Z]{2}-)?\d{4,5} /, ""),
      circles[i].x,
      circles[i].y,
      i === active,
    ),
  );
  const dots: { x: number; y: number }[] = [];
  for (const town of towns) {
    if (dots.length === 12) break;
    const dot = at(town.lon * 111.3 * parallel, -town.lat * 111.3);
    // The town is one of the places itself.
    if (circles.some((c) => Math.hypot(c.x - dot.x, c.y - dot.y) < 8)) continue;
    // A larger town's name is there already.
    if (taken.some((t) => dot.x > t.left && dot.x < t.right && dot.y > t.top && dot.y < t.bottom))
      continue;
    const name = label(town.name, dot.x, dot.y);
    if (!name) continue;
    taken.push({ left: dot.x - 4, right: dot.x + 4, top: dot.y - 4, bottom: dot.y + 4 });
    dots.push(dot);
    labels.push(name);
  }
  return { circles, dots, labels: labels.filter((item) => item !== null) };
}
