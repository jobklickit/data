<script lang="ts">
  import { onMount, tick } from 'svelte';
  import type { Option } from '../lib/types';
  let { value = $bindable(''), id, label = 'Auswahl', options, onchange }:
    { value?: string; id?: string; label?: string; options: Option[]; onchange?: (value: string) => void } = $props();
  const uid = $props.id();
  const triggerId = $derived(id || `${uid}-trigger`);
  const listId = `${uid}-list`;
  const selected = $derived(options.find(option => option.value === value));
  let expanded = $state(false);
  let active = $state(-1);
  let wrapper: HTMLDivElement;
  let trigger: HTMLButtonElement;
  let list = $state<HTMLDivElement | undefined>();
  let buffer = '';
  let typedAt = 0;
  const available = (index: number) => Boolean(options[index] && !options[index].disabled);
  function close() { expanded = false; buffer = ''; }
  function portal(node: HTMLDivElement) {
    document.body.append(node);
    return { destroy: () => node.remove() };
  }
  function position() {
    if (!expanded || !list) return;
    const rect = trigger.getBoundingClientRect();
    const viewport = window.visualViewport;
    const left = (viewport?.offsetLeft || 0) + 6;
    const top = (viewport?.offsetTop || 0) + 6;
    const right = left + (viewport?.width || document.documentElement.clientWidth) - 12;
    const bottom = top + (viewport?.height || window.innerHeight) - 12;
    const below = Math.max(0, bottom - rect.bottom - 2);
    const above = Math.max(0, rect.top - top - 2);
    const upward = below < 180 && above > below;
    const width = Math.max(1, Math.min(rect.width, right - left));
    list.style.width = `${width}px`;
    list.style.maxHeight = `${Math.max(1, Math.min(220, upward ? above : below))}px`;
    list.style.left = `${Math.max(left, Math.min(rect.left, right - width))}px`;
    list.style.top = `${Math.max(top, Math.min(upward ? rect.top - list.offsetHeight - 2 : rect.bottom + 2, bottom - list.offsetHeight))}px`;
  }
  async function mark(index: number) {
    if (!available(index)) return;
    active = index;
    await tick();
    list?.querySelector<HTMLElement>(`[data-index="${index}"]`)?.scrollIntoView({ block: 'nearest', inline: 'nearest' });
  }
  async function open() {
    if (!options.length) return;
    active = options.findIndex(option => option.value === value && !option.disabled);
    if (active < 0) active = options.findIndex(option => !option.disabled);
    expanded = true;
    await tick();
    position();
    if (active >= 0) void mark(active);
  }
  function choose(index: number) {
    if (!available(index)) return;
    const next = options[index].value;
    close();
    if (value !== next) { value = next; onchange?.(next); }
  }
  function keyboard(event: KeyboardEvent) {
    const key = event.key;
    if (Date.now() - typedAt > 700) buffer = '';
    if (key === 'Tab') { if (expanded) choose(active); return; }
    if (key === 'Escape') {
      if (expanded) { event.preventDefault(); event.stopPropagation(); close(); }
      return;
    }
    if (key === 'Enter' || (key === ' ' && !buffer)) {
      event.preventDefault();
      if (expanded) choose(active); else void open();
      return;
    }
    if (['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(key)) {
      event.preventDefault();
      if (!expanded) void open();
      if (key === 'Home') void mark(options.findIndex(option => !option.disabled));
      else if (key === 'End') {
        for (let index = options.length - 1; index >= 0; index--) if (available(index)) { void mark(index); break; }
      } else {
        const direction = key === 'ArrowDown' ? 1 : -1;
        let index = active + direction;
        while (index >= 0 && index < options.length && !available(index)) index += direction;
        void mark(index);
      }
      return;
    }
    if (key.length !== 1 || event.ctrlKey || event.altKey || event.metaKey) return;
    event.preventDefault();
    if (!expanded) void open();
    const now = Date.now();
    buffer = (now - typedAt > 700 ? '' : buffer) + key.toLocaleLowerCase('de');
    typedAt = now;
    const query = [...buffer].every(character => character === buffer[0]) ? buffer[0] : buffer;
    const start = query.length === 1 ? active + 1 : Math.max(0, active);
    for (let offset = 0; offset < options.length; offset++) {
      const index = (start + offset) % options.length;
      if (available(index) && options[index].label.trim().toLocaleLowerCase('de').startsWith(query)) { void mark(index); break; }
    }
  }
  onMount(() => {
    const outside = (event: PointerEvent) => {
      if (event.target instanceof Node && !wrapper.contains(event.target) && !list?.contains(event.target)) close();
    };
    const scrolled = (event: Event) => {
      if (event.target instanceof Node && !list?.contains(event.target)) close();
    };
    document.addEventListener('pointerdown', outside);
    document.addEventListener('scroll', scrolled, true);
    window.visualViewport?.addEventListener('resize', position);
    return () => {
      document.removeEventListener('pointerdown', outside);
      document.removeEventListener('scroll', scrolled, true);
      window.visualViewport?.removeEventListener('resize', position);
    };
  });
</script>

<svelte:window onresize={close} />
<div class="nt-select" class:nt-select-open={expanded} bind:this={wrapper}
  onfocusout={(event) => { if (!(event.relatedTarget instanceof Node) || (!wrapper.contains(event.relatedTarget) && !list?.contains(event.relatedTarget))) close(); }}>
  <button type="button" id={triggerId} bind:this={trigger} class="nt-select-trigger" role="combobox" aria-haspopup="listbox"
    aria-label={label} aria-controls={listId} aria-expanded={expanded} aria-activedescendant={expanded && active >= 0 ? `${listId}-${active}` : undefined}
    onclick={() => { if (expanded) close(); else void open(); }} onkeydown={keyboard}>
    <span class="nt-select-value">{selected?.label || 'Auswählen'}</span><span class="nt-select-arrow" aria-hidden="true"></span>
  </button>
  {#if expanded}
    <div class="nt-select-listbox" id={listId} role="listbox" aria-label={label} bind:this={list} use:portal>
      {#each options as option, index (option.value)}
        <div class="nt-select-option" id={`${listId}-${index}`} data-index={index} data-active={active === index}
          role="option" aria-selected={value === option.value} aria-disabled={!!option.disabled} tabindex="-1"
          onpointerdown={(event) => event.preventDefault()} onclick={() => { trigger.focus({ preventScroll: true }); choose(index); }}
          onkeydown={(event) => { if (event.key === 'Enter') choose(index); }}>{option.label}</div>
      {/each}
    </div>
  {/if}
</div>
