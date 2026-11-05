// A handful of stroke icons as path data, for Icon.svelte and hand-built DOM (suggest.ts).
// ponytail: unknown names render nothing.
export const ICON_PATHS: Record<string, string> = {
  search: "M4 11a7 7 0 1 0 14 0a7 7 0 1 0-14 0M20 20l-3.5-3.5",
  bookmark: "M6 3h12v18l-6-4-6 4z",
  flag: "M5 21V4h13l-3 4.5 3 4.5H5",
  layers: "M12 3 2 8l10 5 10-5zM2 12l10 5 10-5M2 16l10 5 10-5",
  x: "M18 6 6 18M6 6l12 12",
  plus: "M12 5v14M5 12h14",
  pin: "M12 21s-7-6-7-12a7 7 0 0 1 14 0c0 6-7 12-7 12zM9.5 9a2.5 2.5 0 1 0 5 0a2.5 2.5 0 1 0-5 0",
  filter: "M3 5h18l-7 8v6l-4 2v-8z",
  external: "M14 4h6v6M20 4l-9 9M18 14v6H4V6h6",
  "arrow-left": "M19 12H5m6-6-6 6 6 6",
  "arrow-right": "M5 12h14m-6-6 6 6-6 6",
  check: "m5 12 5 5 9-10",
  expand: "M4 9V4h5M20 15v5h-5M4 4l6 6M20 20l-6-6",
  map: "M9 4 3 6v14l6-2 6 2 6-2V4l-6 2zM9 4v14M15 6v14",
  trash: "M4 7h16M10 11v6M14 11v6M5 7l1 13h12l1-13M9 7V4h6v3",
  info: "M2 12a10 10 0 1 0 20 0a10 10 0 1 0-20 0M12 16v-5M12 8h.01",
  // sun and moon: Lucide's, as in jobklick.it's theme toggle (same shapes on every site).
  sun: "M8 12a4 4 0 1 0 8 0a4 4 0 1 0-8 0M12 2v2M12 20v2m-7.07-17.07 1.41 1.41m11.32 11.32 1.41 1.41M2 12h2m16 0h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41",
  moon: "M20.985 12.486a9 9 0 1 1-9.473-9.472c.405-.022.617.46.402.803a6 6 0 0 0 8.268 8.268c.344-.215.825-.004.803.401",
  reset: "M4 4v6h6M4.5 15a8 8 0 1 0 1.9-8.3L4 10",
  // Lucide's building and tag: employers and keywords in suggestions.
  building:
    "M6 2h12a2 2 0 0 1 2 2v16a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2zM8 6h.01M12 6h.01M16 6h.01M8 10h.01M12 10h.01M16 10h.01M8 14h.01M12 14h.01M16 14h.01M9 22v-3a1 1 0 0 1 1-1h4a1 1 0 0 1 1 1v3",
  tag: "M12.586 2.586A2 2 0 0 0 11.172 2H4a2 2 0 0 0-2 2v7.172a2 2 0 0 0 .586 1.414l8.704 8.704a2.426 2.426 0 0 0 3.42 0l6.58-6.58a2.426 2.426 0 0 0 0-3.42zM7.5 7.5h.01",
};
