<script lang="ts">
  import { tick } from "svelte";
  import type { StatsView, BoardStats } from "../lib/types";
  let { view }: { view: StatsView } = $props();
  const headers = [
    "Quelle",
    "Aktiv",
    "Quelleneinträge",
    "Offene Stellen",
    "Status",
    "Letzter Abruf",
    "Zuletzt gesehen",
  ];
  const collator = new Intl.Collator("de", { numeric: true, sensitivity: "base" });
  let column = $state<number | null>(null);
  let descending = $state(false);
  let viewport = $state<HTMLElement>();
  function value(board: BoardStats, index: number): string | number | null {
    const values = [
      board.name,
      Number(board.enabled),
      board.active_source_entries,
      board.open_jobs_from_board,
      board.status_label,
      board.last_crawled_at ? Date.parse(board.last_crawled_at) : null,
      board.last_run_seen,
    ];
    const result = values[index];
    return result === null ||
      result === undefined ||
      (typeof result === "number" && !Number.isFinite(result))
      ? null
      : result;
  }
  const rows = $derived.by(() => {
    const indexed = view.boards.map((board, index) => ({ board, index }));
    if (column === null) return indexed;
    const key = column;
    return indexed.sort((a, b) => {
      const left = value(a.board, key),
        right = value(b.board, key);
      if (left === null || right === null) {
        if (left !== right) return left === null ? 1 : -1;
      } else {
        const compared =
          typeof left === "number" && typeof right === "number"
            ? left - right
            : collator.compare(String(left), String(right));
        if (compared) return descending ? -compared : compared;
      }
      return a.index - b.index;
    });
  });
  async function sort(index: number) {
    const top = viewport?.scrollTop || 0,
      left = viewport?.scrollLeft || 0;
    descending = column === index ? !descending : false;
    column = index;
    await tick();
    if (viewport) {
      viewport.scrollTop = top;
      viewport.scrollLeft = left;
    }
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
      <dd>{view.summary.open_jobs}</dd>
    </div>
    <div class="stat-card">
      <dt>In DE/AT/CH (Standardsuche)</dt>
      <dd>{view.summary.default_country_jobs}</dd>
    </div>
    <div class="stat-card">
      <dt>Nur in anderen Ländern</dt>
      <dd>{view.summary.other_country_jobs}</dd>
    </div>
    <div class="stat-card">
      <dt>Land nicht erkennbar</dt>
      <dd>{view.summary.unknown_country_jobs}</dd>
    </div>
    <div class="stat-card">
      <dt>Arbeitgeber</dt>
      <dd>{view.summary.employer_names}</dd>
    </div>
    <div class="stat-card">
      <dt>Quellen aktiv</dt>
      <dd>{view.boards_enabled} von {view.boards_total}</dd>
    </div>
    <div class="stat-card">
      <dt>Archivierte Stellen</dt>
      <dd>{view.summary.closed_jobs}</dd>
    </div>
    <div class="stat-card">
      <dt>Mit Kartenpunkt</dt>
      <dd>{view.summary.located_jobs} von {view.summary.open_jobs}</dd>
    </div>
    <div class="stat-card">
      <dt>Mit aktuellem Suchvektor</dt>
      <dd>{view.summary.valid_embeddings} von {view.summary.open_jobs}</dd>
    </div>
  </dl>
  <p>
    Letzter Crawlversuch: <time datetime={view.summary.last_crawl_attempt || undefined}
      >{date(view.summary.last_crawl_attempt)}</time
    >
    UTC. {view.summary.pending_embeddings} Suchvektoren ausstehend.
  </p>
</section>
<h2>Quellen</h2>
<!-- svelte-ignore a11y_no_noninteractive_tabindex (Wide table scrolls horizontally on keyboard.) -->
<div
  class="table-scroll"
  tabindex="0"
  role="region"
  aria-label="Quellenstatus"
  bind:this={viewport}
>
  <table>
    <caption>Bestand und letzter Abruf (UTC)</caption><thead
      ><tr
        >{#each headers as label, index}<th
            scope="col"
            aria-sort={column === index ? (descending ? "descending" : "ascending") : "none"}
            ><button
              type="button"
              class="stats-column-sort"
              onclick={() => sort(index)}
              aria-label={`${label} ${column === index && !descending ? "absteigend" : "aufsteigend"} sortieren`}
              >{label}<span
                class="sort-indicator"
                data-sort-direction={column === index
                  ? descending
                    ? "descending"
                    : "ascending"
                  : "none"}
                aria-hidden="true"
              ></span></button
            ></th
          >{/each}</tr
      ></thead
    >
    <tbody
      >{#each rows as { board } (board.id)}<tr
          ><th scope="row">{board.name} <span class="hint">({board.source})</span></th><td
            >{board.enabled ? "Ja" : "Nein"}</td
          ><td>{board.active_source_entries}</td><td>{board.open_jobs_from_board}</td><td
            ><span class="status">{board.status_label}</span>{#if board.error_code}<br /><code
                >{board.error_code}</code
              >{/if}</td
          ><td
            ><time datetime={board.last_crawled_at || undefined}>{date(board.last_crawled_at)}</time
            >{#if board.last_run_finished_at}<br /><span class="hint">
                beendet {date(board.last_run_finished_at)}</span
              >{/if}</td
          ><td
            >{board.last_run_seen ??
              "—"}{#if board.last_run_seen !== null && board.last_run_status}<br /><span
                class="hint"
              >
                {board.last_run_complete ? "vollständig" : "nicht vollständig"}</span
              >{/if}</td
          ></tr
        >{:else}<tr><td colspan="7">Noch keine Quellen.</td></tr>{/each}</tbody
    >
  </table>
</div>
{#if view.boards_unlisted}<p class="hint">
    Nicht aufgeführt: {view.boards_unlisted} von {view.boards_total} Quellen ohne offene Stellen und ohne
    Fehler – noch nicht abgerufen, leer oder als entfernt erkannt.
  </p>{/if}
<details>
  <summary>Wie wird gezählt?</summary>
  <p>
    Die Zahlen zeigen den gesamten Bestand, nicht nur Änderungen des letzten Crawls. {view.summary
      .total_jobs} Stellen sind gespeichert, davon {view.summary.closed_jobs} archiviert.
  </p>
  <p>
    Die Suche zeigt standardmäßig Stellen in Deutschland, Österreich und der Schweiz sowie Stellen
    ganz ohne Ortsangabe ({view.summary.default_country_jobs}). Stellen nur in anderen Ländern ({view
      .summary.other_country_jobs}) und solche, deren Ortsangabe kein Land erkennen lässt, etwa
    „Remote“ oder eine reine Straßenadresse ({view.summary.unknown_country_jobs}), erscheinen erst
    mit dem Suchparameter <code>countries=ANY</code>.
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
    Suchvektoren: {view.summary.missing_embeddings} fehlen, {view.summary.stale_embeddings} veraltet.
    Stichwortsuche bleibt möglich. Modell: <code>{view.summary.model_key}</code>.
  </p>
</details>
