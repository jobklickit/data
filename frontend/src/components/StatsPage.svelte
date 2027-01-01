<script lang="ts">
  import type { StatsView } from "../lib/types";
  let {
    view,
    params,
    onNavigate,
  }: { view: StatsView; params: URLSearchParams; onNavigate: (url: string) => void } = $props();
  const headers = [
    ["name", "Quelle"],
    ["enabled", "Aktiv"],
    ["active_source_entries", "Quelleneinträge"],
    ["open_jobs_from_board", "Offene Stellen"],
    ["status_label", "Status"],
    ["last_crawled_at", "Letzter Abruf"],
    ["last_run_seen", "Zuletzt gesehen"],
  ];
  const selects = $derived([
    {
      name: "status",
      label: "Status",
      options: [
        ["success", "Erfolgreich"],
        ["partial", "Teilweise eingelesen"],
        ["failed", "Abruf fehlgeschlagen"],
        ["running", "Abruf läuft"],
      ],
    },
    { name: "source", label: "System", options: view.sources.map((source) => [source, source]) },
    {
      name: "enabled",
      label: "Aktiv",
      options: [
        ["true", "Ja"],
        ["false", "Nein"],
      ],
    },
  ]);
  const number = (value: number) => value.toLocaleString("de-DE");
  const sort = $derived(params.get("sort") || "-open_jobs_from_board");
  const filtered = $derived(["q", "status", "source", "enabled"].some((name) => params.get(name)));
  // The same table with one thing changed; anything but a page starts at the first page again.
  function href(name: string, value: string) {
    const next = new URLSearchParams(params);
    next.delete("page");
    if (value) next.set(name, value);
    else next.delete(name);
    return `/statistik?${next}#quellen`;
  }
  function date(value: string | null) {
    if (!value || !Number.isFinite(Date.parse(value))) return "—";
    return new Intl.DateTimeFormat("de-DE", {
      day: "2-digit",
      month: "2-digit",
      year: "numeric",
      hour: "2-digit",
      minute: "2-digit",
      timeZone: "UTC",
    }).format(new Date(value));
  }
</script>

<!-- svelte-ignore a11y_no_noninteractive_tabindex (The independently scrolling overview needs a keyboard focus target.) -->
<section class="stats-overview" aria-labelledby="stats-title" tabindex="0">
  <h1 id="stats-title">Datenbestand &amp; Quellenstatus</h1>
  <p class="hint">
    Gesamter Bestand, Stand <time datetime={view.summary.captured_at}
      >{date(view.summary.captured_at)}</time
    > UTC.
  </p>
  <dl class="stats-grid">
    <div class="stat-card">
      <dt>Offene Stellen</dt>
      <dd>{number(view.summary.open_jobs)}</dd>
    </div>
    <div class="stat-card">
      <dt>In DE/AT/CH (Standardsuche)</dt>
      <dd>{number(view.summary.default_country_jobs)}</dd>
    </div>
    <div class="stat-card">
      <dt>Nur in anderen Ländern</dt>
      <dd>{number(view.summary.other_country_jobs)}</dd>
    </div>
    <div class="stat-card">
      <dt>Land nicht erkennbar</dt>
      <dd>{number(view.summary.unknown_country_jobs)}</dd>
    </div>
    <div class="stat-card">
      <dt>Arbeitgeber</dt>
      <dd>{number(view.summary.employer_names)}</dd>
    </div>
    <div class="stat-card">
      <dt>Quellen aktiv</dt>
      <dd>{number(view.boards_enabled)} von {number(view.boards_total)}</dd>
    </div>
    <div class="stat-card">
      <dt>Archivierte Stellen</dt>
      <dd>{number(view.summary.closed_jobs)}</dd>
    </div>
    <div class="stat-card">
      <dt>Mit Kartenpunkt</dt>
      <dd>{number(view.summary.located_jobs)} von {number(view.summary.open_jobs)}</dd>
    </div>
    <div class="stat-card">
      <dt>Mit aktuellem Suchvektor</dt>
      <dd>{number(view.summary.valid_embeddings)} von {number(view.summary.open_jobs)}</dd>
    </div>
  </dl>
  <p>
    Letzter Crawlversuch: <time datetime={view.summary.last_crawl_attempt || undefined}
      >{date(view.summary.last_crawl_attempt)}</time
    >
    UTC. {number(view.summary.pending_embeddings)} Suchvektoren ausstehend.
  </p>
</section>
<h2 id="quellen">Quellen</h2>
<!-- "change" comes with Enter or on leaving the field: a request per letter would use up the limit. -->
<form
  class="stats-filter"
  role="search"
  aria-label="Quellen filtern"
  onsubmit={(event) => event.preventDefault()}
  onchange={(event) => {
    const field = event.target as HTMLInputElement | HTMLSelectElement;
    onNavigate(href(field.name, field.value.trim()));
  }}
>
  <label class="field"
    >Name oder Fehlercode<input
      type="search"
      name="q"
      maxlength="100"
      value={params.get("q") ?? ""}
    /></label
  >
  {#each selects as { name, label, options } (name)}<label class="field"
      >{label}<select {name} value={params.get(name) ?? ""}
        ><option value="">Alle</option>{#each options as [value, text] (value)}<option {value}
            >{text}</option
          >{/each}</select
      ></label
    >{/each}
</form>
<p class="hint">
  <span role="status"
    >{number(view.boards_matching)}
    {view.boards_matching === 1 ? "Quelle" : "Quellen"}{filtered ? " gefunden" : ""}</span
  >{#if filtered}, <a href="/statistik#quellen">Filter zurücksetzen</a>{/if}
</p>
<!-- svelte-ignore a11y_no_noninteractive_tabindex (Wide table scrolls horizontally on keyboard.) -->
<div class="table-scroll" tabindex="0" role="region" aria-label="Quellenstatus">
  <table>
    <caption>Bestand und letzter Abruf (UTC)</caption><thead
      ><tr
        >{#each headers as [column, label] (column)}<th
            scope="col"
            aria-sort={sort === column
              ? "ascending"
              : sort === "-" + column
                ? "descending"
                : "none"}
            ><a
              class="stats-column-sort"
              href={href("sort", sort === column ? "-" + column : column)}
              aria-label={`${label} ${sort === column ? "absteigend" : "aufsteigend"} sortieren`}
              >{label}<span class="sort-indicator" aria-hidden="true"></span></a
            ></th
          >{/each}</tr
      ></thead
    >
    <tbody
      >{#each view.boards as board (board.id)}<tr
          ><th scope="row">{board.name} <span class="hint">({board.source})</span></th><td
            >{board.enabled ? "Ja" : "Nein"}</td
          ><td>{number(board.active_source_entries)}</td><td
            >{number(board.open_jobs_from_board)}</td
          ><td
            ><span class="status">{board.status_label}</span>{#if board.error_code}<br /><code
                >{board.error_code}</code
              >{/if}</td
          ><td
            ><time datetime={board.last_crawled_at || undefined}>{date(board.last_crawled_at)}</time
            >{#if board.last_run_finished_at}<br /><span class="hint">
                beendet {date(board.last_run_finished_at)}</span
              >{/if}</td
          ><td
            >{board.last_run_seen === null
              ? "—"
              : number(
                  board.last_run_seen,
                )}{#if board.last_run_seen !== null && board.last_run_status}<br /><span
                class="hint"
              >
                {board.last_run_complete ? "vollständig" : "nicht vollständig"}</span
              >{/if}</td
          ></tr
        >{:else}<tr
          ><td colspan="7"
            >{filtered ? "Keine Quelle passt zu diesen Filtern." : "Noch keine Quellen."}</td
          ></tr
        >{/each}</tbody
    >
  </table>
</div>
{#if view.pages > 1}<nav class="stats-pages" aria-label="Seiten der Quellen">
    {#if view.page > 1}<a
        class="btn btn-sm btn-soft"
        rel="prev"
        href={href("page", String(view.page - 1))}>Zurück</a
      >{/if}
    <span>Seite {number(view.page)} von {number(view.pages)}</span>
    {#if view.page < view.pages}<a
        class="btn btn-sm btn-soft"
        rel="next"
        href={href("page", String(view.page + 1))}>Weiter</a
      >{/if}
  </nav>{/if}
{#if view.boards_unlisted}<p class="hint">
    Nicht aufgeführt: {number(view.boards_unlisted)} von {number(view.boards_total)} Quellen ohne offene
    Stellen und ohne Fehler – noch nicht abgerufen, leer oder als entfernt erkannt.
  </p>{/if}
<details>
  <summary>Wie wird gezählt?</summary>
  <p>
    Die Zahlen zeigen den gesamten Bestand, nicht nur Änderungen des letzten Crawls. {number(
      view.summary.total_jobs,
    )} Stellen sind gespeichert, davon {number(view.summary.closed_jobs)} archiviert.
  </p>
  <p>
    Die Suche zeigt standardmäßig Stellen in Deutschland, Österreich und der Schweiz sowie Stellen
    ganz ohne Ortsangabe ({number(view.summary.default_country_jobs)}). Stellen nur in anderen
    Ländern ({number(view.summary.other_country_jobs)}) und solche, deren Ortsangabe kein Land
    erkennen lässt, etwa „Remote“ oder eine reine Straßenadresse ({number(
      view.summary.unknown_country_jobs,
    )}), erscheinen erst mit dem Suchparameter <code>countries=ANY</code>.
  </p>
  <p>
    Arbeitgeber zählen nach Namen offener Anzeigen. Eine Quelle kann mehrere Arbeitgeber enthalten;
    eine Stelle kann mehrere Quellen haben. Quellenzahlen deshalb nicht addieren.
  </p>
  <p>
    Kartenpunkte sind teils ungefähre Orts- oder PLZ-Punkte, keine Fahrtzeiten. Der Index deckt
    Deutschland noch nicht vollständig ab.
  </p>
  <p>
    Ein Abrufversuch garantiert keine Aktualisierung. „Zuletzt gesehen“ ist kein Zuwachs; HTTP 304
    verwendet frühere Bestandszahlen. Fehler und Teilabrufe schließen bestehende Stellen nicht
    pauschal.
  </p>
  <p>
    Suchvektoren: {number(view.summary.missing_embeddings)} fehlen, {number(
      view.summary.stale_embeddings,
    )} veraltet. Stichwortsuche bleibt möglich. Modell: <code>{view.summary.model_key}</code>.
  </p>
</details>
