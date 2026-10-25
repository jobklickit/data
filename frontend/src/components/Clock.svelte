<script lang="ts">
  import { onMount } from 'svelte';
  let time = $state('--:--:--');
  let date = $state('--.--.----');
  let datetime = $state<string | undefined>();
  let zone = $state('Lokale Zeit');
  onMount(() => {
    const timeFormat = new Intl.DateTimeFormat('de-DE', { hour: '2-digit', minute: '2-digit', second: '2-digit' });
    const dateFormat = new Intl.DateTimeFormat('de-DE', { day: '2-digit', month: '2-digit', year: 'numeric' });
    zone = `Lokale Zeit (${timeFormat.resolvedOptions().timeZone})`;
    const update = () => { const now = new Date(); time = timeFormat.format(now); date = dateFormat.format(now); datetime = now.toISOString(); };
    update();
    const interval = window.setInterval(update, 1000);
    return () => window.clearInterval(interval);
  });
</script>

<time class="system-tray" id="system-clock" datetime={datetime} title={zone} aria-label={`Lokale Zeit: ${time}, ${date}`} aria-live="off"><span class="system-time">{time}</span><span class="system-date">{date}</span></time>
