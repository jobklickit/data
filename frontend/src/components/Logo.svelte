<script lang="ts">
  let {
    src,
    name = "",
    label, // instead of the initials: how many employers a group has
  }: { src?: string | null; name?: string; label?: string } = $props();
  let broken = $state<string | null>(null);
  const shown = $derived(src && src !== broken ? src : null);
  // "Stadtwerke Tübingen GmbH" is ST.
  const initials = $derived(
    (name.match(/[\p{L}\p{N}]+/gu) ?? [])
      .filter((word) => !/^(gmbh|mbh|ag|se|kg|co|gebr)$/i.test(word))
      .slice(0, 2)
      .map((word) => word[0].toUpperCase())
      .join(""),
  );
</script>

<!-- Decorative: the employer's name always stands beside it. -->
<span class="logo" class:picture={shown} aria-hidden="true"
  >{#if shown}<img
      src={shown}
      alt=""
      loading="lazy"
      decoding="async"
      onerror={() => (broken = shown)}
    />{:else}{label ?? initials}{/if}</span
>
