<script module lang="ts">
  // ponytail: no form backend; the email itself is the record (and proves the sender's domain).
  export const CONTACT = "jobklickit@jpkmiller.de"; // also CONTACT_EMAIL in api/app.py
</script>

<script lang="ts">
  import Icon from "./Icon.svelte";
  let { remove = false }: { remove?: boolean } = $props();
  let company = $state("");
  let url = $state("");
  let note = $state("");
  function submit(event: SubmitEvent) {
    event.preventDefault();
    const subject = `${remove ? "Arbeitgeber entfernen" : "Arbeitgeber vorschlagen"}: ${company.trim()}`;
    const body = [`Unternehmen: ${company.trim()}`, `Karriereseite: ${url.trim()}`, "", note.trim()]
      .join("\n")
      .trim();
    window.location.href = `mailto:${CONTACT}?${new URLSearchParams({ subject, body })
      .toString()
      .replaceAll("+", "%20")}`;
  }
</script>

{#if remove}
  <h1>Arbeitgeber entfernen</h1>
  <p>
    Ihr seid Arbeitgeber und möchtet eure Stellen hier nicht sehen? Wir zeigen nur Titel, Auszug,
    das Logo aus eurer Anzeige und den Link zu eurer Originalanzeige. Schreibt uns, dann nehmen wir
    eure Stellen heraus und rufen eure Karriereseite nicht mehr ab. Soll nur das Logo weg, schreibt
    das in den Hinweis.
  </p>
{:else}
  <h1>Arbeitgeber vorschlagen</h1>
  <p>
    Fehlt ein Arbeitgeber? Schick uns die Adresse seiner Karriereseite. Wir prüfen, ob die Stellen
    öffentlich und erlaubt abrufbar sind (robots.txt, Jobfeed oder strukturierte Daten), und nehmen
    sie dann auf.
  </p>
  <p>Ihr möchtet eure Stellen hier nicht sehen? <a href="/entfernen">Arbeitgeber entfernen</a></p>
{/if}
<form class="employer-mail" onsubmit={submit}>
  <label for="employer-company">Unternehmen</label>
  <input
    id="employer-company"
    required
    maxlength="200"
    placeholder="Beispiel GmbH"
    bind:value={company}
  />
  <label for="employer-url">Karriereseite{remove ? " (optional)" : ""}</label>
  <input
    id="employer-url"
    type="url"
    required={!remove}
    maxlength="500"
    placeholder="https://www.beispiel.de/karriere"
    bind:value={url}
  />
  <label for="employer-note">Hinweis (optional)</label>
  <textarea id="employer-note" maxlength="500" rows="3" bind:value={note}></textarea>
  <p class="hint">
    {#if remove}
      Bitte schreibt von einer Adresse eurer Unternehmensdomain (z. B. name@beispiel.de). So stellen
      wir sicher, dass niemand fremde Stellen entfernen lässt.
    {:else}
      Kommerzielle Jobbörsen nehmen wir nicht auf.
    {/if}
    Der Knopf öffnet dein Mailprogramm mit einer fertigen Nachricht an
    <a href="mailto:{CONTACT}">{CONTACT}</a>.
  </p>
  <button class="btn" type="submit"><Icon name="external" />In Mailprogramm öffnen</button>
</form>

<style>
  .employer-mail {
    display: grid;
    gap: 8px;
    max-width: 36rem;
  }
  /* The app's fields: white with an outline, on the page background. */
  .employer-mail :is(input, textarea) {
    background: var(--surface);
    box-shadow: inset 0 0 0 1px light-dark(#cdd0c6, #4b4e46);
  }
  .employer-mail textarea {
    resize: vertical;
  }
</style>
