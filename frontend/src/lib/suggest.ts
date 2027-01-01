import { getJSON } from "./api.ts";
import { ICON_PATHS } from "./icons.ts";

export type Suggestion = {
  value: string;
  label: string | null;
  // Only from the search box ("any"): what it is, and the search text left once it is chosen.
  kind?: "title" | "company" | "place";
  q?: string;
};
let counter = 0;

// Svelte action: a small combobox list under the input, filled while the user types.
// Native <datalist> popups cannot be styled, so this renders its own listbox.
const KIND_ICONS = {
  place: "pin",
  company: "building",
  text: "tag",
  title: "search",
  any: "search",
};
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

// The value with the typed part marked: "Fach<mark>arzt</mark>". In "Koch in Stutt" only the last
// word finds the place, so that is tried when the whole text is not in the value.
function highlighted(value: string, typed: string): HTMLElement {
  const text = document.createElement("div");
  const lower = value.toLowerCase();
  const part = [typed, typed.split(/\s+/).pop() ?? ""].find((p) => p && lower.includes(p));
  const at = part ? lower.indexOf(part) : 0;
  const end = at + (part?.length ?? 0);
  const mark = document.createElement("mark");
  mark.textContent = value.slice(at, end);
  text.append(value.slice(0, at), ...(part ? [mark] : []), value.slice(end));
  return text;
}

type Kind = "place" | "text" | "company" | "any";
// onChoose takes the chosen value instead of the input, for a field that collects several.
export function suggest(
  node: HTMLElement & { value: string }, // <input> or <textarea>
  options: Kind | { kind: Kind; onChoose: (value: string, item: Suggestion) => void },
) {
  const { kind, onChoose } =
    typeof options === "string" ? { kind: options, onChoose: undefined } : options;
  // The list opens under the input, or under the larger field that the input is a part of.
  const box = node.closest<HTMLElement>("[data-suggest-box]") ?? node;
  const list = document.createElement("ul");
  list.id = `suggest-${++counter}`;
  list.className = "suggest-list";
  list.setAttribute("role", "listbox");
  list.hidden = true;
  box.after(list);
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
          icon(KIND_ICONS[item.kind ?? kind]),
          highlighted(item.value, node.value.trim().toLowerCase()),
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
    // Same containing block as the input, so offsets line the list up under it. The search box
    // continues into its list, whose upper edge hides behind it (app.css). Measured with rects:
    // offsetLeft and offsetWidth are rounded, and the centered box often starts at half a pixel.
    const container = (box.offsetParent ?? document.body) as HTMLElement;
    const field = box.getBoundingClientRect();
    const origin = container.getBoundingClientRect();
    const left = field.left - origin.left - container.clientLeft + container.scrollLeft;
    const bottom = field.bottom - origin.top - container.clientTop + container.scrollTop;
    list.style.top = `${bottom + (kind === "any" ? -2 : 4)}px`;
    list.style.left = `${left}px`;
    // At least the field's width (up to 20rem), growing past
    // it so labels like the PLZ stay readable...
    // The search box is wide enough: its list is exactly as wide.
    const width = kind === "any" ? field.width : Math.min(field.width, 320);
    list.style.minWidth = `${width}px`;
    // ...but only up to its container's edge: the filter sidebar scrolls, so anything wider
    // would be cut off and scroll sideways. Longer labels end in "…" (CSS) instead.
    if (kind === "any") list.style.maxWidth = `${width}px`;
    else list.style.maxWidth = `${Math.max(width, container.clientWidth - left - 8)}px`;
  }
  function close() {
    items = [];
    active = -1;
    render();
  }
  function choose(index: number) {
    const item = items[index];
    close();
    if (onChoose) return onChoose(item.value, item);
    node.value = item.value;
    choosing = true; // the synthetic input event updates Svelte state without refetching
    node.dispatchEvent(new Event("input", { bubbles: true }));
    choosing = false;
  }
  function update() {
    if (choosing) return;
    clearTimeout(timer);
    controller?.abort();
    const value = node.value.trim();
    // Coordinates from GPS or the map need no suggestions.
    if (value.length < 2 || /^-?\d+(\.\d+)?\s*,/.test(value)) {
      close();
      return;
    }
    timer = setTimeout(async () => {
      controller = new AbortController();
      try {
        const rows = await getJSON<Suggestion[]>(
          "/web/suggest?" + new URLSearchParams({ kind, q: value }),
          controller.signal,
        );
        // An exact match still helps when its label adds something, e.g. the PLZ of "Singen", and
        // in the search box (kind), where a missing "Arzt" looks like there were none.
        items = rows.filter(
          (row) =>
            row.kind ||
            row.label ||
            row.value.toLocaleLowerCase("de") !== value.toLocaleLowerCase("de"),
        );
        active = -1;
        if (document.activeElement === node) render();
      } catch {
        /* suggestions are optional; the field keeps working without them */
      }
    }, 200);
  }
  function keydown(event: KeyboardEvent) {
    if (event.key === "Enter" && active < 0) {
      // The typed text is final: no list may open over its results.
      clearTimeout(timer);
      controller?.abort();
      close();
      return;
    }
    if (!items.length) return;
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      active = (active + (event.key === "ArrowDown" ? 1 : -1) + items.length) % items.length;
      render();
    } else if (event.key === "Enter") {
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
