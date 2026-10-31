import test from "node:test";
import assert from "node:assert/strict";
import {
  cloneFilters,
  defaultFilters,
  parseFilters,
  searchURL,
  serializeFilters,
} from "../src/lib/filters.ts";

test("compound filters survive URL round trips without shifting paired radii", () => {
  const filters = {
    ...cloneFilters(defaultFilters),
    q: "Praktisch & ohne Studium <script>",
    locations: ["Stuttgart", "Berlin"],
    location_radii: [25, 50],
    excluded_locations: ["München"],
    excluded_location_radii: [10],
    regions: ["DE-BW"],
    include_remote_anywhere: true,
    offer_types: ["ausbildung", "praktikum"],
    employment_types: ["full_time", "part_time"],
    required_text: ["Python"],
    excluded_text: ["Rufbereitschaft"],
    text_scope: "description",
    attributes: ["benefit.training"],
    attributes_absent: ["education.university"],
    page: 3,
  };
  assert.deepEqual(parseFilters(serializeFilters(filters).toString()), filters);
  const selected = new URL(searchURL(filters, { selected: "job-id" }), "https://jobs.example");
  assert.equal(selected.searchParams.get("selected"), "job-id");
  assert.deepEqual(parseFilters(selected.search), filters);
  const next = parseFilters(
    new URL(searchURL(filters, { page: 1, sort: "salary_desc" }), "https://jobs.example").search,
  );
  assert.deepEqual(next.locations, filters.locations);
  assert.deepEqual(next.location_radii, [25, 50]);
  assert.equal(next.page, 1);
  assert.equal(next.sort, "salary_desc");
});

test("draft copies work with proxies and cannot mutate applied arrays or defaults", () => {
  const applied = cloneFilters(defaultFilters);
  applied.offer_types.push("ausbildung");
  const draft = cloneFilters(new Proxy(applied, {}));
  draft.offer_types.push("praktikum");
  assert.deepEqual(applied.offer_types, ["ausbildung"]);
  assert.deepEqual(defaultFilters.offer_types, []);
});

test("invalid URL values remain invalid for authoritative server validation", () => {
  const parsed = parseFilters(
    "?include_remote_anywhere=perhaps&radius_km=&location_radii=broken&locations=Berlin&page=invalid",
  );
  const serialized = serializeFilters(cloneFilters(parsed));
  assert.equal(serialized.get("include_remote_anywhere"), "perhaps");
  assert.equal(serialized.get("radius_km"), "");
  assert.equal(serialized.get("location_radii"), "broken");
  assert.equal(serialized.get("page"), "invalid");
});

test("old scalar filters coexist with repeated choices and unknown parameters are ignored", () => {
  const parsed = parseFilters(
    "?offer_type=ausbildung&offer_types=praktikum&employment_type=full_time&employment_types=part_time&description_text=secret&selected=42",
  );
  assert.equal(parsed.offer_type, "ausbildung");
  assert.deepEqual(parsed.offer_types, ["praktikum"]);
  assert.equal(parsed.employment_type, "full_time");
  assert.deepEqual(parsed.employment_types, ["part_time"]);
  assert.equal(serializeFilters(parsed).has("description_text"), false);
  assert.equal(serializeFilters(parsed).has("selected"), false);
});
