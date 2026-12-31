<script lang="ts">
  import { ICON_PATHS as paths } from "../lib/icons";
  let {
    name,
    class: className = "",
    strokeWidth = 2,
  }: { name: string; class?: string; strokeWidth?: number } = $props();
</script>

{#if paths[name]}<svg
    class={`icon ${className}`}
    viewBox="0 0 24 24"
    width="16"
    height="16"
    fill="none"
    stroke="currentColor"
    stroke-width={strokeWidth}
    stroke-linecap="round"
    stroke-linejoin="round"
    aria-hidden="true"
    focusable="false"><path d={paths[name]} /></svg
  >{/if}
