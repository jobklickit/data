<script lang="ts">
  let { name, class: className = '' }: { name: string; class?: string } = $props();
  const safeName = $derived(/^[a-z0-9-]+$/.test(name) ? name : 'information');
</script>

<img class={`app-icon ${className}`} src={`/static/vendor/fugue/${safeName}.png`} width="16" height="16" alt="" aria-hidden="true" draggable="false" />
