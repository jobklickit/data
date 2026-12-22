<script lang="ts">
  import Icon from "./Icon.svelte";
  // No name: a group of several employers.
  let { src, name = "" }: { src?: string | null; name?: string } = $props();
  let broken = $state<string | null>(null);
  const shown = $derived(src && src !== broken ? src : null);
  const initial = $derived(name.match(/\p{L}/u)?.[0].toUpperCase());
</script>

<!-- Decorative: the employer's name always stands beside it. -->
<span class="logo" class:picture={shown} aria-hidden="true"
  >{#if shown}<img
      src={shown}
      alt=""
      loading="lazy"
      decoding="async"
      onerror={() => (broken = shown)}
    />{:else if initial}{initial}{:else}<Icon name="building" />{/if}</span
>
