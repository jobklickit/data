<script lang="ts">
  import Icon from "./Icon.svelte";
  let url = $state("");
  let note = $state("");
  let sending = $state(false);
  let status = $state("");
  async function submit(event: SubmitEvent) {
    event.preventDefault();
    sending = true;
    status = "";
    try {
      const response = await fetch("/web/employer-suggestions", {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify({ url: url.trim(), note }),
      });
      const data = await response.json().catch(() => null);
      if (response.ok) {
        status = `Danke! Wir prüfen ${data?.url ?? "die Seite"}.`;
        url = "";
        note = "";
      } else
        status =
          typeof data?.detail === "string"
            ? data.detail
            : response.status === 429
              ? "Zu viele Vorschläge. Bitte kurz warten."
              : "Der Vorschlag konnte nicht gespeichert werden.";
    } catch {
      status = "Die Verbindung ist gerade nicht verfügbar. Bitte erneut versuchen.";
    } finally {
      sending = false;
    }
  }
</script>

<h1>Arbeitgeber vorschlagen</h1>
<p>
  Fehlt ein Arbeitgeber? Schick uns die Adresse seiner Karriereseite. Wir prüfen, ob die Stellen
  öffentlich und erlaubt abrufbar sind (robots.txt, Jobfeed oder strukturierte Daten), und nehmen
  sie dann auf.
</p>
<form class="suggest-employer" onsubmit={submit}>
  <label for="employer-url">Karriereseite (https://…)</label>
  <input
    id="employer-url"
    type="url"
    required
    maxlength="500"
    placeholder="https://www.beispiel.de/karriere"
    bind:value={url}
  />
  <label for="employer-note">Hinweis (optional)</label>
  <textarea
    id="employer-note"
    maxlength="300"
    rows="3"
    placeholder="z. B. Name des Arbeitgebers"
    bind:value={note}></textarea>
  <p class="hint">
    Bitte keine persönlichen Daten eintragen. Gespeichert werden nur Adresse, Hinweis und Zeitpunkt.
    Kommerzielle Jobbörsen nehmen wir nicht auf.
  </p>
  <button class="btn btn-primary" type="submit" disabled={sending}
    ><Icon name="check" />{sending ? "Wird gesendet …" : "Vorschlagen"}</button
  >
  <p class="hint" role="status" aria-live="polite">{status}</p>
</form>

<style>
  .suggest-employer {
    display: grid;
    gap: 8px;
    max-width: 36rem;
  }
  .suggest-employer textarea {
    resize: vertical;
  }
</style>
