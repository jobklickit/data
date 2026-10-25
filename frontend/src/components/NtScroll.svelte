<script lang="ts">
  import { onMount, type Snippet } from 'svelte';
  type Orientation = 'vertical' | 'horizontal';
  type Bar = { orientation: Orientation; maximum: number; position: number; visible: number; length: number; travel: number; track?: HTMLDivElement; thumb?: HTMLDivElement };
  let { children, label = 'Inhalt', class: className = '', viewport = $bindable<HTMLElement | undefined>() }:
    { children: Snippet; label?: string; class?: string; viewport?: HTMLElement } = $props();
  const uid = $props.id();
  let frame: HTMLDivElement;
  let enhanced = $state(false);
  let dragging = $state(false);
  let bars: Bar[] = $state(['vertical', 'horizontal'].map(orientation => ({ orientation: orientation as Orientation, maximum: 0, position: 0, visible: 0, length: 0, travel: 0 })));
  let pending: number | undefined;
  let disposed = false;
  let drag: { bar: Bar; pointer: number; start: number; position: number; maximum: number; travel: number } | undefined;
  const clamp = (value: number, maximum: number) => Math.max(0, Math.min(maximum, value));

  function sync() {
    if (!viewport || disposed) return;
    for (const bar of bars) {
      const vertical = bar.orientation === 'vertical';
      const visible = vertical ? viewport.clientHeight : viewport.clientWidth;
      const total = vertical ? viewport.scrollHeight : viewport.scrollWidth;
      const track = vertical ? bar.track?.clientHeight : bar.track?.clientWidth;
      if (!visible || !track) continue;
      bar.maximum = Math.max(0, total - visible);
      bar.position = clamp(vertical ? viewport.scrollTop : viewport.scrollLeft, bar.maximum);
      bar.visible = visible;
      bar.length = Math.min(track, Math.max(24, total ? track * visible / total : track));
      bar.travel = Math.max(0, track - bar.length);
    }
  }
  function schedule() {
    if (!disposed && pending === undefined) pending = requestAnimationFrame(() => { pending = undefined; sync(); });
  }
  function move(bar: Bar, position: number) {
    sync();
    if (!viewport) return;
    if (bar.orientation === 'vertical') viewport.scrollTop = clamp(position, bar.maximum);
    else viewport.scrollLeft = clamp(position, bar.maximum);
    sync();
  }
  function key(event: KeyboardEvent, bar: Bar) {
    sync();
    const previous = bar.orientation === 'vertical' ? 'ArrowUp' : 'ArrowLeft';
    const next = bar.orientation === 'vertical' ? 'ArrowDown' : 'ArrowRight';
    const deltas: Record<string, number> = { [previous]: -40, [next]: 40, PageUp: -bar.visible * .85, PageDown: bar.visible * .85 };
    if (!bar.maximum || event.altKey || event.metaKey) return;
    const position = event.key === 'Home' ? 0 : event.key === 'End' ? bar.maximum : deltas[event.key] === undefined ? undefined : bar.position + deltas[event.key];
    if (position === undefined) return;
    event.preventDefault();
    move(bar, position);
  }
  function startDrag(event: PointerEvent, bar: Bar) {
    sync();
    if (event.button !== 0 || !bar.maximum || !bar.travel) return;
    stopDrag();
    event.preventDefault();
    bar.thumb?.focus({ preventScroll: true });
    drag = { bar, pointer: event.pointerId, start: bar.orientation === 'vertical' ? event.clientY : event.clientX, position: bar.position, maximum: bar.maximum, travel: bar.travel };
    bar.thumb?.setPointerCapture(event.pointerId);
    dragging = true;
  }
  function stopDrag() {
    const previous = drag;
    drag = undefined;
    dragging = false;
    if (previous?.bar.thumb?.hasPointerCapture(previous.pointer)) previous.bar.thumb.releasePointerCapture(previous.pointer);
  }
  function dragMove(event: PointerEvent) {
    if (!drag || event.pointerId !== drag.pointer) return;
    event.preventDefault();
    const point = drag.bar.orientation === 'vertical' ? event.clientY : event.clientX;
    move(drag.bar, drag.position + (point - drag.start) / drag.travel * drag.maximum);
  }
  function page(event: PointerEvent, bar: Bar) {
    if (event.target !== bar.track || event.button !== 0) return;
    sync();
    if (!bar.maximum || !bar.track) return;
    event.preventDefault();
    bar.thumb?.focus({ preventScroll: true });
    const rect = bar.track.getBoundingClientRect();
    const offset = bar.orientation === 'vertical' ? event.clientY - rect.top : event.clientX - rect.left;
    move(bar, bar.position + (offset < bar.position / bar.maximum * bar.travel ? -1 : 1) * Math.max(40, bar.visible * .85));
  }
  onMount(() => {
    disposed = false;
    enhanced = getComputedStyle(frame).getPropertyValue('--nt-scroll-ready').trim() === '1';
    const observer = typeof ResizeObserver === 'function' ? new ResizeObserver(schedule) : undefined;
    if (viewport && observer) {
      observer.observe(viewport);
      for (const child of viewport.children) observer.observe(child);
    }
    document.fonts?.addEventListener('loadingdone', schedule);
    document.fonts?.ready.then(schedule);
    schedule();
    return () => {
      disposed = true;
      stopDrag();
      observer?.disconnect();
      document.fonts?.removeEventListener('loadingdone', schedule);
      if (pending !== undefined) cancelAnimationFrame(pending);
    };
  });
</script>

<svelte:window onresize={schedule} onpointermove={dragMove} onpointerup={(event) => { if (drag?.pointer === event.pointerId) stopDrag(); }} onpointercancel={stopDrag} />
<div class="nt-scroll-frame" class:nt-scroll-dragging={dragging} bind:this={frame}>
  <!-- svelte-ignore a11y_no_noninteractive_tabindex (The native scroll region must support keyboard scrolling.) -->
  <div id={uid} bind:this={viewport} class={`${className}${enhanced ? ' nt-scroll-viewport' : ''}`} tabindex="0" role="region" aria-label={label} onscroll={schedule}>
    {@render children()}
  </div>
  {#each bars as bar (bar.orientation)}
    <div class={`nt-scrollbar nt-scrollbar-${bar.orientation}`} data-disabled={!bar.maximum} hidden={!enhanced}>
      <button type="button" class="nt-scroll-arrow nt-scroll-decrement" tabindex="-1" aria-label={bar.orientation === 'vertical' ? 'Nach oben' : 'Nach links'} disabled={!bar.maximum || bar.position <= 0} onclick={() => move(bar, bar.position - 40)}></button>
      <div class="nt-scroll-track" role="presentation" bind:this={bar.track} onpointerdown={(event) => page(event, bar)}>
        <div class="nt-scroll-thumb" bind:this={bar.thumb} role="scrollbar" aria-controls={uid} aria-orientation={bar.orientation}
          aria-label={`${label}: ${bar.orientation === 'vertical' ? 'vertikal' : 'horizontal'} verschieben`}
          aria-valuemin="0" aria-valuemax={Math.round(bar.maximum)} aria-valuenow={Math.round(bar.position)} aria-disabled={!bar.maximum}
          aria-valuetext={bar.maximum ? `${Math.round(bar.position / bar.maximum * 100)} %` : 'Kein weiterer Inhalt'} tabindex={bar.maximum ? 0 : -1}
          style:height={bar.orientation === 'vertical' && bar.length ? `${bar.length}px` : undefined}
          style:width={bar.orientation === 'horizontal' && bar.length ? `${bar.length}px` : undefined}
          style:top={bar.orientation === 'vertical' ? `${bar.maximum ? bar.position / bar.maximum * bar.travel : 0}px` : '0'}
          style:left={bar.orientation === 'horizontal' ? `${bar.maximum ? bar.position / bar.maximum * bar.travel : 0}px` : '0'}
          onkeydown={(event) => key(event, bar)} onpointerdown={(event) => startDrag(event, bar)} onlostpointercapture={() => { if (drag?.bar === bar) stopDrag(); }}></div>
      </div>
      <button type="button" class="nt-scroll-arrow nt-scroll-increment" tabindex="-1" aria-label={bar.orientation === 'vertical' ? 'Nach unten' : 'Nach rechts'} disabled={!bar.maximum || bar.position >= bar.maximum} onclick={() => move(bar, bar.position + 40)}></button>
    </div>
  {/each}
  <div class="nt-scroll-corner" aria-hidden="true" hidden={!enhanced}></div>
</div>
