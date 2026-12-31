import type { Config, Filters } from "./types.ts";

export type Choice = { value: string; label: string; on: boolean; toggle: () => void };
export type ChoiceGroup = { label: string; choices: Choice[] };

// The filters one switches on and off, for the filter sheet and the start page. They read and
// change `filters` in place.
export function choiceGroups(filters: Filters, config: Config): ChoiceGroup[] {
  const listToggle = (
    key: "offer_types" | "employment_types" | "remote_modes" | "attributes" | "attributes_absent",
    value: string,
    label: string,
  ): Choice => {
    // The singular legacy fields (offer_type, employment_type, remote) fold into the lists.
    const singular = {
      offer_types: "offer_type",
      employment_types: "employment_type",
      remote_modes: "remote",
    } as const;
    const legacyKey = key in singular ? singular[key as keyof typeof singular] : null;
    const current = () => [
      ...new Set([
        ...filters[key],
        ...(legacyKey && filters[legacyKey] ? [filters[legacyKey]!] : []),
      ]),
    ];
    return {
      value,
      label,
      on: current().includes(value),
      toggle: () => {
        const now = current();
        filters[key] = now.includes(value) ? now.filter((item) => item !== value) : [...now, value];
        if (legacyKey) filters[legacyKey] = null;
      },
    };
  };
  const flag = (
    key: "entry_level" | "salary_known" | "exclude_staffing",
    label: string,
  ): Choice => ({
    value: key,
    label,
    on: filters[key],
    toggle: () => (filters[key] = !filters[key]),
  });
  return [
    {
      label: "Arbeitsmodell",
      choices: config.remote_modes
        .filter((option) => option.value !== "unknown")
        .map((option) => listToggle("remote_modes", option.value, option.label)),
    },
    {
      label: "Anstellung",
      choices: [
        ...config.employment_types.map((option) =>
          listToggle("employment_types", option.value, option.label),
        ),
        listToggle("attributes", "hours.minijob", "Minijob"),
        ...config.offer_types
          .filter((option) => option.value !== "job")
          .map((option) => listToggle("offer_types", option.value, option.label)),
      ],
    },
    {
      label: "Voraussetzungen und Gehalt",
      choices: [
        listToggle("attributes_absent", "education.university", "Ohne Studium möglich"),
        listToggle("attributes", "extra.career_changer", "Quereinstieg möglich"),
        flag("entry_level", "Berufseinstieg"),
        flag("salary_known", "Nur mit Gehaltsangabe"),
        flag("exclude_staffing", "Ohne Personaldienstleister"),
      ],
    },
  ];
}

export const POSTED = [
  { days: null, label: "Jederzeit" },
  { days: 1, label: "Heute" },
  { days: 3, label: "3 Tage" },
  { days: 7, label: "7 Tage" },
];
