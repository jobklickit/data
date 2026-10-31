import { getJSON } from "./api.ts";

export type Suggestion = { value: string; label: string | null; lat?: number; lon?: number };
let counter = 0;

// Svelte action: a small combobox list under the input, filled while the user types.
// Native <datalist> popups cannot be styled, so this renders its own listbox.
export function suggest(node: HTMLInputElement, kind: "place" | "text" | "company") {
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
        option.textContent = item.value;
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
    list.style.minWidth = `${node.offsetWidth}px`; // grows past the input so labels like the PLZ stay readable
  }
  function close() {
    items = [];
    active = -1;
    render();
  }
  function choose(index: number) {
    const item = items[index];
    node.value = item.value;
    close();
    // Lets the filter form remember where the chosen place is, for the picker map.
    node.dispatchEvent(new CustomEvent<Suggestion>("suggestpick", { detail: item, bubbles: true }));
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
