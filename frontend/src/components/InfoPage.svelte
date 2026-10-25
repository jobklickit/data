<script lang="ts">
  import Icon from './Icon.svelte';
  let { page, slug }: { page: { title: string; content: string }; slug?: string } = $props();
  const icons: Record<string, string> = { Datenschutz: 'lock', Datenquellen: 'database', Impressum: 'document' };
</script>

<h1><Icon name={icons[page.title] || 'information'} />{page.title}</h1>
<p class="info-content">{page.content}</p>
{#if slug === 'ueber'}<p class="icon-attribution"><Icon name="information" />Icons: <a href="https://p.yusukekamiyamane.com/" rel="noopener noreferrer">Fugue Icons 3.5.6 von Yusuke Kamiyamane</a>, lizenziert unter <a href="https://creativecommons.org/licenses/by/3.0/" rel="noopener noreferrer">Creative Commons Namensnennung 3.0</a>.</p>{/if}
<style>.info-content { white-space: pre-line; }</style>
