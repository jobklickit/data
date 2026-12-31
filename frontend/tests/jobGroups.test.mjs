import assert from "node:assert/strict";
import test from "node:test";
import { describeGroup, groupJobs, groupLocation, titleKey } from "../src/lib/jobGroups.ts";

const first = {
  title: "Servicetechniker Medizintechnik",
  offer_type: "job",
  company_name: "MedTec Süd",
  location_names: ["Stuttgart"],
  location_label: "Stuttgart",
  distance_km: 24,
  ranking: { similarity: 0.86 },
};
const second = {
  ...first,
  company_name: "Klinikservice Neckar",
  location_names: ["Tübingen"],
  location_label: "Tübingen",
  distance_km: 4,
  ranking: { similarity: 0.83 },
};

test("a cross-employer group keeps rank order and summarizes the nearest and best separately", () => {
  const groups = groupJobs([first, second]);
  assert.deepEqual(groups, [[first, second]]);
  assert.deepEqual(describeGroup(groups[0]), {
    multi: true,
    employers: "2",
    count: "2 Stellen",
    label: "2 Firmen, ab 4 km",
    score: "bis 86 %",
  });
});

test("ambiguous roles and different offers remain separate", () => {
  for (const other of [
    { ...second, offer_type: "praktikum" },
    { ...second, is_staffing_agency: true },
    { ...second, title: first.title + " Senior" },
    { ...first },
  ])
    assert.equal(groupJobs([first, other]).length, 2);
  assert.equal(
    groupJobs([first, second].map((job) => ({ ...job, title: "Techniker (m/w/d)" }))).length,
    2,
  );
});

test("titles group across firms despite gender markers, dates and filler words", () => {
  const same = [
    "Ausbildung zum Fachinformatiker für Systemintegration (m/w/d) 2027",
    "Ausbildung - Fachinformatiker/in - Fachrichtung Systemintegration [m/w/d] 2027",
    "Ausbildung zum Fachinformatiker Systemintegration (m/w/d) ab August 2027",
    "Ausbildung zum/-r Fachinformatiker/-in | Fachrichtung Systemintegration",
  ];
  assert.equal(new Set(same.map(titleKey)).size, 1);
  assert.notEqual(titleKey("SAP Berater (m/w/d)"), titleKey("Berater (m/w/d)"));
  assert.notEqual(titleKey("Senior Software Engineer"), titleKey("Software Engineer"));
  assert.notEqual(titleKey(same[0]), titleKey("Fachinformatiker Systemintegration (m/w/d)"));
});

test("the German and the English ad of a vacancy count as two languages, not two jobs", () => {
  const [german, english] = ["Deutsch", "Englisch"].map((title_variant) => ({
    ...first,
    distance_km: null,
    family_title: first.title,
    title_variant,
  }));
  const { count, label } = describeGroup([german, english]);
  assert.equal(count, "2 Sprachen");
  assert.equal(label, `${first.company_name}, Deutsch, Englisch`);
});

test("rows of a group name their places instead of counting them", () => {
  const at = (...location_names) =>
    groupLocation({ ...first, distance_km: null, location_names, location_label: "x Orte" });
  assert.equal(at("Malta", "Bulgarien", "Zypern"), "Malta, Bulgarien +1");
  assert.equal(at("Malta", "Zypern"), "Malta, Zypern");
  assert.equal(groupLocation(first), "Stuttgart, 24 km");
});
