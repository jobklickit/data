import assert from "node:assert/strict";
import test from "node:test";
import { defaultFilters, cloneFilters } from "../src/lib/filters.ts";
import { drawMap, MAP, readPlaces, writePlaces } from "../src/lib/places.ts";

test("the main place and the further ones read and write as one list", () => {
  const filters = cloneFilters(defaultFilters);
  assert.deepEqual(readPlaces(filters), []);
  Object.assign(filters, {
    latitude: 48.5,
    longitude: 9.05,
    radius_km: 50,
    locations: ["Ulm", ""],
    location_radii: [],
  });
  const places = readPlaces(filters);
  assert.deepEqual(places, [
    { name: "48.500000, 9.050000", km: 50 },
    { name: "Ulm", km: 50 },
  ]);
  writePlaces(filters, places.slice(1), 25);
  assert.equal(filters.location, "Ulm");
  assert.equal(filters.latitude, null);
  assert.deepEqual([filters.locations, filters.location_radii], [[], []]);
  writePlaces(filters, [], 25);
  assert.deepEqual([filters.location, filters.radius_km], ["", 25]);
});

test("the map keeps places in view and in proportion, and its labels apart", () => {
  const places = [
    { name: "Tübingen", km: 25, lat: 48.52, lon: 9.05 },
    { name: "72108 Rottenburg", km: 50, lat: 48.48, lon: 8.93 },
    { name: "Stuttgart", km: 5, lat: 48.78, lon: 9.18 },
  ];
  const towns = [
    { name: "Stuttgart", lat: 48.78, lon: 9.18 },
    { name: "Reutlingen", lat: 48.49, lon: 9.21 },
    { name: "Pfullingen", lat: 48.465, lon: 9.225 }, // would cover Reutlingen's name
    { name: "München", lat: 48.14, lon: 11.58 }, // outside
  ];
  const { circles, dots, labels } = drawMap(places, towns, 1);
  for (const { x, y } of circles) {
    assert.ok(x > 0 && x < MAP.width && y > 0 && y < MAP.height);
  }
  assert.ok(Math.abs(circles[1].r / circles[0].r - 2) < 1e-9);
  // Tübingen and Stuttgart are about 30 km apart.
  const km =
    Math.hypot(circles[0].x - circles[2].x, circles[0].y - circles[2].y) / (circles[0].r / 25);
  assert.ok(km > 29 && km < 32, String(km));
  const names = labels.map((label) => label.text);
  for (const name of ["Rottenburg", "Stuttgart", "Tübingen", "Reutlingen"])
    assert.equal(names.filter((text) => text === name).length, 1, name);
  assert.ok(!names.includes("München"));
  const boxes = labels.map(({ text, x, y, anchor }) => {
    const left = x - { start: 0, middle: 0.5, end: 1 }[anchor] * text.length * 6.3;
    return { left, right: left + text.length * 6.3, y };
  });
  for (const [i, a] of boxes.entries())
    for (const b of boxes.slice(i + 1))
      assert.ok(a.right <= b.left || b.right <= a.left || Math.abs(a.y - b.y) >= 14);
  assert.equal(dots.length, names.length - places.length);
  assert.deepEqual(
    labels.filter((label) => label.active).map((label) => label.text),
    ["Rottenburg"],
  );
  assert.ok(drawMap([places[0]], [], 0).circles[0].r > 60, "one place fills the map");
});
