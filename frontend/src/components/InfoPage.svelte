<script lang="ts">
  let { page }: { page: { title: string; content: string } } = $props();
</script>

<h1>{page.title}</h1>
<p class="info-content">{page.content}</p>

<style>
  .info-content {
    white-space: pre-line;
  }
</style>
