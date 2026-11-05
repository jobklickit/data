import { getJSON } from "./api.ts";
import { ICON_PATHS } from "./icons.ts";
import { saved } from "./savedSearches.svelte.ts";

export type Suggestion = {
  value: string;
  label: string | null;
  lat?: number;
  lon?: number;
  // From the main search box: an employer filter or a saved search (@Name), not text.
  kind?: "company" | "saved";
};
let counter = 0;

// Svelte action: a small combobox list under the input, filled while the user types.
// Native <datalist> popups cannot be styled, so this renders its own listbox.
// "query" (the main search box): employers matching the word being typed. Picking one sends a
// cancelable "suggestpick"; the box handles it as a filter and keeps its text.
// One icon per kind of suggestion, as elsewhere on the site (pin for places, bookmark for
// saved searches); the search box's employers and @-searches carry their own kind.
const KIND_ICONS = { place: "pin", company: "building", text: "tag", saved: "bookmark" };
function icon(name: string): SVGSVGElement {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  for (const [key, value] of Object.entries({
    class: "icon",
    viewBox: "0 0 24 24",
    width: "16",
    height: "16",
    fill: "none",
    stroke: "currentColor",
    "stroke-width": "2",
    "stroke-linecap": "round",
    "stroke-linejoin": "round",
    "aria-hidden": "true",
  }))
    svg.setAttribute(key, value);
  const path = document.createElementNS("http://www.w3.org/2000/svg", "path");
  path.setAttribute("d", ICON_PATHS[name] ?? "");
  svg.append(path);
  return svg;
}

export function suggest(
  node: HTMLElement & { value: string }, // <input>, or the main search box's <textarea>
  kind: "place" | "text" | "company" | "query",
) {
  const list = document.createElement("ul");
  list.id = `suggest-${++counter}`;
  list.className = "suggest-list";
  list.setAttribute("role", "listbox");
  list.hidden = true;
  node.after(list);
  node.setAttribute("role", "combobox");
  node.setAttribute("aria-autocomplete", "list");
  node.setAttribute("aria-controls", list.id);
  node.setAttribute("aria-expanded", "false");
  let items: Suggestion[] = [];
  let active = -1;
  let timer: ReturnType<typeof setTimeout> | undefined;
  let controller: AbortController | undefined;
  let choosing = false;

  function render() {
    list.replaceChildren(
      ...items.map((item, index) => {
        const option = document.createElement("li");
        option.id = `${list.id}-${index}`;
        option.setAttribute("role", "option");
        option.setAttribute("aria-selected", String(index === active));
        option.dataset.value = item.value;
        option.append(
          icon(KIND_ICONS[item.kind ?? (kind === "query" ? "company" : kind)]),
          item.value,
        );
        if (item.label)
          option.append(Object.assign(document.createElement("span"), { textContent: item.label }));
        option.addEventListener("pointerdown", (event) => {
          event.preventDefault();
          choose(index);
        });
        return option;
      }),
    );
    list.hidden = !items.length;
    node.setAttribute("aria-expanded", String(items.length > 0));
    if (active >= 0) node.setAttribute("aria-activedescendant", `${list.id}-${active}`);
    else node.removeAttribute("aria-activedescendant");
    // Same containing block as the input, so offsets line the list up under it.
    list.style.top = `${node.offsetTop + node.offsetHeight + 4}px`;
    list.style.left = `${node.offsetLeft}px`;
    // At least the field's width (up to 20rem: the main search box is far wider), growing past
    // it so labels like the PLZ stay readable...
    list.style.minWidth = `${Math.min(node.offsetWidth, 320)}px`;
    // ...but only up to its container's edge: the filter sidebar scrolls, so anything wider
    // would be cut off and scroll sideways. Longer labels end in "…" (CSS) instead.
    const container = node.offsetParent as HTMLElement | null;
    if (container)
      list.style.maxWidth = `${Math.max(Math.min(node.offsetWidth, 320), container.clientWidth - node.offsetLeft - 8)}px`;
  }
  function close() {
    items = [];
    active = -1;
    render();
  }
  function choose(index: number) {
    const item = items[index];
    const typed = node.value;
    node.value = item.value;
    close();
    // Lets the filter form remember where the chosen place is, for the picker map.
    const pick = new CustomEvent<Suggestion>("suggestpick", {
      detail: item,
      bubbles: true,
      cancelable: true,
    });
    node.dispatchEvent(pick);
    if (pick.defaultPrevented) {
      node.value = typed; // handled by the listener (an employer filter); the text stays
      return;
    }
    choosing = true; // the synthetic input event updates Svelte state without refetching
    node.dispatchEvent(new Event("input", { bubbles: true }));
    choosing = false;
  }
  function update() {
    if (choosing) return;
    clearTimeout(timer);
    controller?.abort();
    // "@Pfl" in the main search box: this browser's saved searches, no request. Names have
    // spaces, so everything after the last @ is the prefix. Combinations aren't offered.
    const at = kind === "query" ? node.value.match(/@([^@]*)$/) : null;
    if (at) {
      const prefix = at[1].trim().toLocaleLowerCase("de");
      items = saved.items
        .filter(
          (item) =>
            item.name.toLocaleLowerCase("de").includes(prefix) &&
            !new URLSearchParams(item.query).has("s") &&
            !(node.dataset.refs ?? "").split("\n").includes(item.name), // already a chip
        )
        .slice(0, 8)
        .map((item) => ({ value: item.name, label: "Gespeicherte Suche", kind: "saved" as const }));
      active = -1;
      if (document.activeElement === node) render();
      return;
    }
    // The main search box suggests employers for the word being typed, not for its whole text.
    const value = kind === "query" ? (node.value.match(/\S+$/)?.[0] ?? "") : node.value.trim();
    // Coordinates from GPS or the map need no suggestions.
    if (value.length < (kind === "query" ? 3 : 2) || /^-?\d+(\.\d+)?\s*,/.test(value)) {
      close();
      return;
    }
    timer = setTimeout(async () => {
      controller = new AbortController();
      try {
        const rows = await getJSON<Suggestion[]>(
          "/web/suggest?" +
            new URLSearchParams({ kind: kind === "query" ? "company" : kind, q: value }),
          controller.signal,
        );
        if (kind === "query")
          for (const row of rows)
            Object.assign(row, { kind: "company", label: `Unternehmen · ${row.label}` });
        // An exact match still helps when its label adds something, e.g. "Singen · 78224".
        items = rows.filter(
          (row) => row.label || row.value.toLocaleLowerCase("de") !== value.toLocaleLowerCase("de"),
        );
        active = -1;
        if (document.activeElement === node) render();
      } catch {
        /* suggestions are optional; the field keeps working without them */
      }
    }, 200);
  }
  function keydown(event: KeyboardEvent) {
    if (!items.length) return;
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      active = (active + (event.key === "ArrowDown" ? 1 : -1) + items.length) % items.length;
      render();
    } else if (event.key === "Enter" && active >= 0) {
      event.preventDefault();
      choose(active);
    } else if (event.key === "Escape") {
      event.preventDefault();
      close();
    }
  }
  node.addEventListener("input", update);
  node.addEventListener("keydown", keydown);
  node.addEventListener("blur", close);
  return {
    destroy() {
      clearTimeout(timer);
      controller?.abort();
      node.removeEventListener("input", update);
      node.removeEventListener("keydown", keydown);
      node.removeEventListener("blur", close);
      list.remove();
    },
  };
}
