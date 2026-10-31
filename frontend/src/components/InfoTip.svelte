<script lang="ts">
  import Icon from "./Icon.svelte";
  let { text, label = "Hinweis" }: { text: string; label?: string } = $props();
  const id = $props.id();
</script>

<!-- Shown on hover, keyboard focus and tap (tap focuses the button). preventDefault keeps a click inside <summary> from toggling it. -->
<span class="info-tip"
  ><button
    type="button"
    class="info-button"
    aria-label={label}
    aria-describedby={id}
    onclick={(event) => event.preventDefault()}><Icon name="info" /></button
  ><span class="info-tip-text" role="tooltip" {id}>{text}</span></span
>
