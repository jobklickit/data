<script lang="ts">
  // A modal sheet from the bottom; with class="side" it comes from the right on wide screens.
  // Look and motion are .sheet in app.css. Escape, a click beside it and dragging it down
  // call onClose.
  import type { Snippet } from "svelte";
  import { on } from "svelte/events";
  import type { HTMLDialogAttributes } from "svelte/elements";

  let {
    open,
    onClose,
    children,
    class: extra,
    ...attributes
  }: Omit<HTMLDialogAttributes, "open" | "children"> & {
    open: boolean;
    onClose: () => void;
    children: Snippet;
  } = $props();
  let dialog: HTMLDialogElement;
  let grip: HTMLElement;
  let pulled = $state(0); // px below its place
  let dragging = $state(false);
  let from: { x: number; y: number; time: number } | null = null;

  $effect(() => {
    if (open && !dialog.open) {
      dialog.showModal(); // moves the focus into the sheet
      dialog.scrollTop = 0;
    } else if (!open && dialog.open) {
      pulled = 0;
      dialog.close(); // gives the focus back
    }
  });

  type Point = { clientX: number; clientY: number };
  function begin({ clientX, clientY }: Point) {
    from = { x: clientX, y: clientY, time: performance.now() };
  }
  function move(event: Event, { clientX, clientY }: Point) {
    if (!from) return;
    const down = clientY - from.y;
    // The first move decides: up or sideways belongs to the content.
    if (!dragging && down < Math.abs(clientX - from.x)) return void (from = null);
    event.preventDefault();
    dragging = true;
    pulled = Math.max(0, down);
  }
  function drop() {
    if (dragging && from) {
      const flicked = pulled > 30 && pulled / (performance.now() - from.time) > 0.5;
      if (flicked || pulled > dialog.offsetHeight / 4) onClose(); // stays put until `open` changes
      else pulled = 0;
    }
    dragging = false;
    from = null;
  }
  function cancel() {
    pulled = 0;
    dragging = false;
    from = null;
  }
  // A finger drags from anywhere, as long as nothing under it is scrolled down.
  function touch(event: TouchEvent) {
    if (event.touches.length > 1 || getComputedStyle(grip).display === "none") return;
    for (let node = event.target as Element | null; node; node = node.parentElement) {
      if (node.scrollTop > 0) return;
      if (node === dialog) break;
    }
    begin(event.touches[0]);
  }
  // Svelte's ontouchmove is passive and could not keep the content from scrolling along.
  $effect(() =>
    on(dialog, "touchmove", (event) => move(event, event.touches[0]), { passive: false }),
  );
</script>

<!-- svelte-ignore a11y_click_events_have_key_events, a11y_no_noninteractive_element_interactions (Escape is the dialog's own.) -->
<dialog
  {...attributes}
  class={["sheet", extra, { dragging }]}
  style:translate={pulled ? `0 ${pulled}px` : null}
  bind:this={dialog}
  ontouchstart={touch}
  ontouchend={drop}
  ontouchcancel={cancel}
  oncancel={(event) => {
    event.preventDefault();
    onClose();
  }}
  onclick={(event) => {
    if (event.target === dialog) onClose();
  }}
>
  <span
    class="grip"
    aria-hidden="true"
    bind:this={grip}
    onpointerdown={(event) => {
      if (event.pointerType !== "mouse" || event.button) return;
      grip.setPointerCapture(event.pointerId);
      begin(event);
    }}
    onpointermove={(event) => {
      if (event.pointerType === "mouse") move(event, event);
    }}
    onpointerup={(event) => {
      if (event.pointerType === "mouse") drop();
    }}
  ></span>
  {@render children()}
</dialog>
<div class="scrim" aria-hidden="true"></div>
