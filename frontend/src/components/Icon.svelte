<script lang="ts">
  // ponytail: a handful of stroke icons as path data; unknown names render nothing.
  const paths: Record<string, string> = {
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
    sun: "M8 12a4 4 0 1 0 8 0a4 4 0 1 0-8 0M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4",
    moon: "M20 14.5A8 8 0 1 1 9.5 4a6.5 6.5 0 0 0 10.5 10.5z",
    reset: "M4 4v6h6M4.5 15a8 8 0 1 0 1.9-8.3L4 10",
  };
  let { name, class: className = "" }: { name: string; class?: string } = $props();
</script>

{#if paths[name]}<svg
    class={`icon ${className}`}
    viewBox="0 0 24 24"
    width="16"
    height="16"
    fill="none"
    stroke="currentColor"
    stroke-width="2"
    stroke-linecap="round"
    stroke-linejoin="round"
    aria-hidden="true"
    focusable="false"><path d={paths[name]} /></svg
  >{/if}
