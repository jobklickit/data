# Offene Jobsuche Deutschland

Free, non-commercial German job search with original employer/ATS links and an
evidence-backed database for Ausbildung, dual study, internships, Werkstudent roles
and career starters. No project license has been selected yet.

Python 3.12 + uv; **PostgreSQL 18 + pgvector 0.8.7**; FastAPI and a locally served
Svelte 5/TypeScript interface built with Vite. Ordinary relational data, JSONB and
vectors share one PostgreSQL database. No accounts, tracking, external fonts or Redis.
Node 24 is used for frontend development and builds; production runs Python behind
an Nginx reverse proxy, without a Node process.

The interface is a plain, light/dark web UI using system fonts and inline SVG icons,
with no font CDN or icon library. Every search rule stays visible: a filter sidebar
(or full-screen filter view), removable chips for active rules, sortable results with
the ranking reasons shown per row, and an original-posting preview. Small screens open previews
at `/jobs/{id}`; URLs retain the search filters and selected row. Svelte components
own navigation and pending filter edits. Search explanations
show retrieval ranks rather than invented match percentages.

The HTML interface requires JavaScript. FastAPI serves an application shell;
initial HTML contains no search results. Agents can instead request
`Accept: text/markdown` for live search results, job metadata, statistics and
documentation without executing JavaScript. Both variants carry `Vary: Accept`.
This does not provide HTML SSR/SEO parity. `/docs` describes the keyed JSON API;
`/docs/api.md`, `/auth.md`, `/llms.txt` and `/openapi.json` are machine-readable.

Browser location and an optional radius map complement typed places. Named saved
searches live in localStorage (`jobsearch.searches.v1`, up to 50). The Merkliste
retains the existing `jobsearch.bookmarks.v1` localStorage format: up to 200 public
metadata snapshots, with no account/server sync or availability check. The bottom
status bar distinguishes displayed results from total open index jobs.

## Start locally

```sh
cp .env.example .env
# Set CRAWLER_CONTACT_URL to a real public project/contact page.
# Replace RATE_LIMIT_SECRET before public use.
docker compose up --build
```

Open <http://localhost:8001>; API documentation is at <http://localhost:8001/docs>.
The first startup applies generated Alembic revisions, seeds the registry
([`data/sources.yaml`](data/sources.yaml), see [sources](docs/sources.md)) and downloads the pinned
E5 model. Import GeoNames postal data as described under [Offline locations](#offline-locations)
before crawling. Search loads cached model files only. An empty index is expected before the first crawl:

```sh
make crawl
make key
```

Current database counts are public at <http://localhost:8001/statistik>, with a compact
summary on the homepage. The source table scrolls within the application window;
its column headers sort the displayed snapshot locally in either direction.
`make stats` prints the same read-only snapshot as JSON
(`uv run jobdata stats` for host development): open/closed jobs, distinct employer
names, enabled boards, location/embedding coverage and each board's crawl state.
These describe the current index, not only jobs added in the last crawl. A source board
is not necessarily one employer, and one canonical job can have several source entries.

The website needs no key. `make key` prints a public-API key once; use it in
`X-API-Key` for `/api/v1/*`. This is different from your model-provider key.
Keys are stored hashed, individually rate-limited, and revocable with
`jobdata revoke-key UUID`. `GET /health` is public.

The browser uses public `/web/config`, `/web/search`, `/web/map`, `/web/jobs/{id}` and
`/web/stats` JSON endpoints. These share the website IP budget (20 requests/minute by default)
and expose allowlisted snippets/metadata, never internal descriptions, vectors or
raw source snapshots. They do not replace the keyed `/api/v1/*` API.

### Agent access and MCP

`PUBLIC_BASE_URL` defaults to **https://data.jobklick.it**. The read-only `/mcp`
endpoint uses the official MCP Python SDK with stateless HTTP and the same
operator-issued `X-API-Key` as REST. Tools: `search_jobs`, `get_job`,
`get_attributes`, `get_database_stats`. Configure keys in client secret header
settings; there is no public key registration or OAuth flow. Clients must support
custom authentication headers. Website WebMCP tools are optional, feature-detected
and use the existing public browser endpoints without embedding a key.

Robots/sitemap, Link headers, API catalog, MCP card, Markdown docs, skill index and
AI/ARD catalog describe the implemented interfaces. Emerging formats are labelled
as proposals. No fake OAuth, A2A or payment services are published. See
[agent setup, protocol details and DNS/HTTPS publication](docs/agents.md).

### Preview without rebuilding

For the first database/model setup, run `docker compose up --build` once.
Then `make preview` starts the database, waits for the Vite frontend container to
become healthy, and runs the Python app with source mounts and auto-reload. Open
<http://localhost:8001>; the terminal stays attached to the proxy. Use
`docker compose logs -f app` for Python logs.

Preview builds the Python `development` target with Docker's layer cache before
starting the app, so changed Python dependencies cannot leave it running against
an older environment. It skips the production Svelte build because Vite serves
the frontend. If the app fails its health check, preview prints its recent logs.

Svelte/TypeScript and component CSS changes use Vite hot updates on local port 5174.
Refresh for retained `/static` CSS, fonts or vendor-asset edits; Python changes
restart the app. Rerun `make preview` after dependency or Dockerfile changes. Preview
publishes Vite only on localhost; it is absent from production. Return to
the production configuration with `docker compose up --build -d`.

### Reverse proxy and caching

Compose puts Nginx on localhost:8001; FastAPI's port is internal only. Nginx
compresses text/JSON, reuses upstream connections, buffers responses to slow clients,
and caches successful `/assets/` and `/static/` responses. Hashed Vite assets receive
a one-year immutable browser lifetime; stable CSS/font/vendor URLs revalidate after
five minutes. The proxy respects upstream cache headers and skips caching requests
with `Authorization` or `X-API-Key`. `X-Cache` reports `MISS`, `HIT`, `REVALIDATED`,
`BYPASS` or `OFF`. Its bounded 128 MiB file cache is ephemeral in a 160 MiB tmpfs,
not another database; recreating the proxy clears it. Preview disables both browser
and proxy asset caching, so refreshing still shows static CSS edits.

Anonymous `/web/search`, `/web/map` and `/web/suggest` responses are `public, max-age=60`: Nginx
keeps them in a separate 24 MiB tmpfs zone, collapses identical concurrent requests into
one upstream call and serves the stale copy while refreshing. A job closed by a crawl
can therefore appear for up to a minute; cached hits skip the IP quota. The search
header's index counts are likewise recomputed at most once a minute per process. HTML,
job JSON, statistics, health checks and API responses remain `no-store`; IP/key quotas
apply to everything that reaches FastAPI. The query-embedding LRU still saves CPU. Nginx limits outstanding dynamic requests to
8 per client and 32 overall, returning 429 with `Retry-After: 1` when full. This
protects a single worker from excessive concurrent requests; it does not increase
CPU inference capacity. Load/latency on the target host still needs measurement.

The proxy overwrites forwarded IP/protocol headers and the unpublished app trusts
the container network, preserving distinct client IP quotas. Do not publish the
app port while using this trust configuration. Both Nginx and Uvicorn have access
logs disabled; Nginx warning/error logs may still include request details. This
local Compose setup serves HTTP.

Configuration is in [deploy/nginx](deploy/nginx/nginx.conf). See Nginx's
[cache behavior](https://nginx.org/en/docs/http/ngx_http_proxy_module.html#proxy_cache)
and [connection limits](https://nginx.org/en/docs/http/ngx_http_limit_conn_module.html).

```sh
curl -H "X-API-Key: $JOBSEARCH_API_KEY" \
  'http://localhost:8001/api/v1/search?q=etwas%20mit%20Computern&offer_type=ausbildung'
```

### Earlier PostgreSQL 16 setup

PG18 uses a new `postgres18` volume at `/var/lib/postgresql`. The earlier `postgres`
volume is preserved, not reused. Changing the image does not upgrade old database
files. If PG16 holds data you need, perform a PostgreSQL dump/restore upgrade before
continuing with PG18. Do not use `docker compose down -v` as an upgrade procedure.

### Host development

```sh
uv sync
make frontend-install       # Bun + Node 24+, bun install from frontend/bun.lock
docker compose up -d db
make migrate
uv run jobdata seed
make dev                    # db, migrations, Vite on 5174 and Python on localhost:8001
```

Search is German full text only by default. `SEMANTIC_SEARCH=1` in `.env` makes the API
load the local embedding model and fuse both rankings; it needs the model first:
`uv sync --extra embeddings && uv run jobdata prepare-model`.

Visit port 8001. Ctrl+C stops Python and Vite; the database container keeps
running (`docker compose stop db`). `make frontend-build` checks and builds production
assets into `src/jobsearch/web/dist`. Docker performs the Bun build in a separate
stage and copies those assets into the Python runtime; no JS server runs there.
Python dependencies remain managed by uv; frontend versions are locked by bun.

Embedding dependencies are optional for unit tests. Linux installs CPU-only PyTorch.
The website has one worker. Crawling temporarily loads another model copy; measure
RAM on the target host. Compose memory limits apply per container.

## Offline locations

Locations use GeoNames postal data for Germany, Austria and Switzerland, imported
into PostgreSQL. Setup and crawling preserve the imported geodata; no fallback city
dataset is bundled. Unknown places remain unknown. All search-time geocoding uses
PostgreSQL; no online geocoder calls occur.

```sh
# Postcodes for Germany, Austria and Switzerland, downloaded manually from
# https://download.geonames.org/export/zip/ (its robots.txt forbids automated fetching):
uv run jobdata import-places data/geonames/DE.zip   # likewise AT.zip, CH.zip
# City → country (and point) worldwide, e.g. "Munich", "Amsterdam" (export/dump/).
# cities1000.zip also tells a bare "Lindau" or "Landsberg" from same-named villages
# (towns under 15,000 are kept for DE/AT/CH only); cities15000.zip asks for a postcode there.
uv run jobdata import-cities data/geonames/cities1000.zip
```

Each import replaces that country's postcodes. German company postcodes ("70131 LBS Süd")
and Swiss PO-box rows are skipped. Jobs are stored when a workplace is in Europe (or
unknown); search shows DE/AT/CH by default, `countries=ANY` or ISO codes widen it to the
rest of Europe, and the sidebar has a matching checkbox.
Lookup coordinates are approximate: matching postal rows yield `postal_centroid`
values, while city lookups average distinct imported points as `city_centroid` values.
Valid coordinates supplied by a job feed retain their source precision.
Place suggestions show the postcode; ambiguous names resolve as "PLZ Ort" (`78224 Singen`,
`CH-8000` for the Swiss 8000). GeoNames is CC BY 4.0 and is credited on the maps and the
data-sources page.

See [postal-data options and their limits](docs/postcodes.md) for broader coverage;
GeoNames files are not bundled or automatically downloaded.

„Standort nutzen“ requests browser permission only after a click, on HTTPS or
localhost. The coordinates are shown in the location field and sent to this app as
search URL parameters; they can remain in browser history and server/proxy access
logs. Typing a location clears them. There is no online reverse geocoding.
In the expanded filter view, a GPS selection is pending until Apply, like the other
filter edits; outside that view, selecting or clearing it applies the search.

The optional Leaflet map shows known coordinates of the displayed results, blue
inclusion circles and dashed red exclusion circles. Selected state/remote conditions
are explained in text; state borders are not drawn. Leaflet and its assets are local.
Only clicking „Karte öffnen“
starts OpenStreetMap tile requests, which disclose the browser's IP address and map
area to the tile provider. The map is not a full-index geographic result set.

Road distance, driving time and timetable-based ÖPNV filtering remain future work.
Workplace coordinates, precision and available street addresses are retained; street
addresses remain in cleaned source JSON snapshots. A city point cannot support
precise door-to-door routing. See [architecture and routing scope](docs/architecture.md).

## Geographic and literal text filters

Positive areas are combined with **OR**: the primary city/browser radius, up to five
additional `locations`/`location_radii` pairs, and chosen `regions` (such as `DE-BW`).
`include_remote_anywhere=true` adds fully remote jobs to that union. Without any
positive city/radius or region, it selects **only fully remote jobs**; leaving it off
and choosing no positive area allows all Germany. Other filters, including work
model and text requirements, still apply. For Baden-Württemberg **or** fully remote:

```text
http://localhost:8001/?regions=DE-BW&include_remote_anywhere=true
```

Additional areas use repeated parameters in matching order, for example
`locations=Stuttgart&location_radii=25&locations=Karlsruhe&location_radii=50`.
Each radius is 1–500 km. Up to five `excluded_locations`/`excluded_location_radii`
pairs and `excluded_regions` remove areas. Removing an area chip also removes its
paired radius, preserving the other areas and filters.

The default `exclude_location_mode=workplace` tests exclusions against the same
workplace that satisfies inclusion: a Stuttgart/Berlin job can still match Stuttgart
when Berlin is excluded. A remote-anywhere match bypasses these workplace exclusions.
`exclude_location_mode=job` instead rejects the entire job if **any** known workplace
is excluded, including fully remote jobs. `located_only=true` separately requires a
usable stored map point; fully remote jobs without one then do not qualify.

`required_text` and `excluded_text` each accept up to ten repeated phrases.
Every required phrase must occur and no excluded phrase may occur, ignoring case.
`text_scope=both` searches title and internal cleaned description; `title` and
`description` restrict that scope. Titles match literally, inside longer words too
("Berater" finds "Steuerberater"); descriptions match whole words in their stemmed form
("Berater" finds "Beraterin", not "Steuerberater"). These filters do not interpret wildcards, job
categories or semantic intent; the main `q` field remains the semantic search.

Unstated coordinates and regions cannot satisfy their respective positive filters.
Unresolved or ambiguous input places produce an error instead of silently dropping
that area. Exclusions cannot rule out an office the source never supplied. Remote inclusion
uses the stored fully remote classification, not hybrid or unknown work models.
Radius values remain geographic distance; driving and ÖPNV time are not calculated.

## Rich attributes

There are **58 stable attribute codes** for career levels, hours, flexibility,
languages, contract types, career changers, travel, visa sponsorship, education
and benefits. Each observation records its method, version and source-text evidence.

- Explicit support is `present`; explicit exclusion is `absent`.
- Contradictions are `conflicting` and match neither filter polarity.
- Missing observations are unknown, never silently false.
- Posting language alone does not establish a language requirement.
- Sustainability marketing alone does not establish a green job.

The website exposes these filters with AND semantics. API clients can repeat
`attributes=benefit.public_transport` and `attributes_absent=extra.travel`.
`GET /api/v1/attributes` returns the catalog. Detail responses expose statuses and
method/version, while evidence excerpts and full descriptions remain internal.
See [attribute semantics](docs/attributes.md).

## Optional model enrichment

Rules work without an external service. Optional model extraction runs only during
crawling/administration on cleaned, new or changed postings. Search never calls a
chat or decision model. Model selection is independent of the local search encoder.

```dotenv
EXTRACTION_ENABLED=false
EXTRACTION_BACKEND=chat
EXTRACTION_BASE_URL=https://openrouter.ai/api/v1
EXTRACTION_API_KEY=your-server-side-key
EXTRACTION_MODEL=qwen/qwen3.5-9b
EXTRACTION_MAX_JOBS=10
EXTRACTION_BUDGET_USD=0.25
```

The actual defaults leave extraction disabled and its endpoint, model and key
unconfigured. These values are opt-in examples, not an automatic model selection.

After choosing a model and enabling extraction, run `make enrich` or `make crawl`.
The chat backend also supports a local OpenAI-compatible server. No extra local model
runtime is installed by this optional client. Keep keys in `.env`, never in Git.

### Native OpenRouter Decisions

The native Decisions backend uses the **same OpenRouter API key** and the separate
`/api/alpha/decisions` endpoint. Configure these values in `.env`, then enable
`EXTRACTION_ENABLED` when you want to run enrichment:

```dotenv
EXTRACTION_BACKEND=decisions
EXTRACTION_BASE_URL=https://openrouter.ai/api/v1
EXTRACTION_MODEL=typesafe/jev-1.14
EXTRACTION_DECISION_THRESHOLD=0.9
```

It first chooses `present`, `absent`, `not_stated` or `conflicting` for each attribute.
For qualifying claims, a second Choice stage selects existing source-text spans;
the model does not generate quotes. Both status and evidence selection must pass the
configured threshold. Conflicting claims need supporting spans for both polarities.
Unstated, unsupported and low-scored claims are omitted from filter observations.

`decision_audits` retains the selected choices, raw returned probabilities/confidence,
resolved model, phase/chunk and threshold outcome. These remain internal. A score of
0.9 is a selection threshold, **not proof of 90% correctness**: calibration and
precision/coverage need independent evaluation. This is structured attribute extraction,
not a replacement for the local search embedding model.

Requests enforce endpoint validation, timeouts, response limits, known codes and exact
source spans. Typed output and matching quotes do not guarantee correct interpretation.
Uncertainty and conflicting observations are retained. OpenRouter requests use provider
privacy constraints and price ceilings. A PostgreSQL-locked reservation is committed
before each request; failures and unreported costs retain that reservation. The total
is a project-local cap, not an account-wide billing limit. Actual cost is stored when
reported. Empty successful extractions are cached and failures wait at least a day.
An expired provider key does not affect search.

```sh
uv run python -m jobsearch.extraction_evaluation
```

[Recorded chat-model diagnostics](evaluation/extraction-benchmark.json) include costs
and failures. The [native Decisions comparison](evaluation/decisions-benchmark.json)
records a separate live run, summarized in the [evaluation notes](evaluation/README.md).
These ten synthetic cases were used to debug rules, not held out; they cannot
establish production accuracy or a best model. Both native models returned claims
that the current strict labels leave unknown. Inverse/overlapping categories and
labels are under review; these deviations do not by themselves prove hallucination.

## Crawling, privacy and freshness

Adapters share a contact-bearing User-Agent, robots policy, per-origin serialization,
global request cap, conditional requests, response byte limits, backoff and Retry-After.
Redirects are checked; commercial job boards and private addresses are rejected. Only
registered feeds, career pages and sitemap/job-page pilots are crawled. A PostgreSQL
lock prevents overlapping crawl pipelines. Each crawl refreshes the YAML registry,
adding new boards while preserving an existing board's enabled state.
There are no protection, login or captcha workarounds.

Contact sections, recognized contact names, personal email and phone numbers are
removed before storage, snippets, hashing and embeddings. Generic mailboxes may remain.
Redaction is conservative and pattern-based; arbitrary unstructured names need auditing.
Raw bodies and search queries are not intentionally logged; SQL parameter logging is
hidden. The API uses explicit response allowlists and never serves full descriptions.

Personio and Greenhouse use their board feeds. Generic sources extract JobPosting
JSON-LD or microdata from bounded, same-origin career/sitemap discovery. SuccessFactors
supports explicit public sitemaps and server-rendered job pages; the SAP seed is one
verified posting, not a complete SAP board. Vector stays disabled because its inspected
pages are JavaScript shells and no permitted description feed was verified.

Every observed source advances `last_seen_at`. Complete board enumeration can close
missing records. Generic crawls are always partial: caps, missing links and JavaScript
shells never certify absence. Confirmed 404/410 responses for previously known posting
URLs and explicit `validThrough` expiry can close the matching source memberships.
Stored expiry is also reconciled during crawl maintenance without another network
request. There is no background expiry scheduler. Transient errors and unresolved
locations do not establish disappearance. A canonical job remains open while an
eligible source is open, preferring ATS over BA data.

Exact dedup uses normalized title/company/city with requisition safeguards. Near dedup
also requires high vector similarity, closely matching titles, employer, location and
offer type, and different boards. Thresholds need calibration. All source links remain.

**BA stays disabled pending permitted access.** V6 search was probed, but published
terms and robots prevent treating the unofficial endpoint as unrestricted. The bounded
BW strategy/details remain provisional and never infer disappearance. This is an
outstanding part of M1. See [sources, terms and verification](docs/sources.md).

## Explainable ranking

1. Apply open-job eligibility and filters in both retrieval branches.
2. Retrieve by meaning (only with `SEMANTIC_SEARCH=1`): shortlist 2,000 jobs by the sign bits of their
   embeddings in memory, then rank those by exact cosine similarity in PostgreSQL.
3. Retrieve German full text using `websearch_to_tsquery` and `ts_rank_cd`.
4. Fuse ranks with `wv/(k+vector_rank) + wt/(k+text_rank)`, zero for missing branches.
5. Break ties by stable job ID; return branch ranks and score.
6. Spread publishers (relevance order only): within every 10 ranks at most `PUBLISHER_CAP`
   (default 2) jobs per publisher; the others move down in their order, never out. Boards
   that list the same job count as one publisher. Moved jobs carry `moved_for_variety`.

Defaults: equal weights, `k=60`, 200 candidates per branch. FTS weights title above
company/location above description. Empty queries browse by last seen. Pagination is
capped at ten pages; `candidate_count` is not a total hit count. No paid placement.
The table and `sort` parameter can order by observation time, title, employer,
location, work model or stated salary, with stable ID ties. With a query, these sorts
reorder the retrieved candidate set without expanding it. Salary sorting groups by
currency and period before amount; it does not convert currencies or annualize pay.
`seen_days` filters observation time, while `posted_days` filters the source's publication date. `salary_known=true` requires
a stated minimum or maximum salary; missing salary data stays unknown.
Repeated `remote_modes=hybrid&remote_modes=remote` choices use OR within the work-model
group. An empty group allows all modes. The older single `remote` parameter still
works; if both forms are supplied, their choices are combined.

Anstellungsarten and Arbeitszeiten also allow multiple choices: repeat `offer_types`
(up to six) and `employment_types` (`full_time`, `part_time`). Choices within each
group use OR; the groups combine with AND. For example, Ausbildung or Praktikum
combined with Vollzeit or Teilzeit:

```text
/?offer_types=ausbildung&offer_types=praktikum&employment_types=full_time&employment_types=part_time
```

The older `offer_type` and `employment_type` parameters remain accepted and are
combined with their plural group. Removing a chip clears its legacy value and retains
all other effective choices. No selection in a group leaves that group unrestricted.

Query embeddings use a bounded in-process LRU. The default pinned multilingual E5-small
encoder uses `query: ` / `passage: ` prefixes and a 512-token limit. It is a baseline,
not a proven optimum. Model/revision/preprocessing changes require re-embedding; changed
dimensions require a generated schema migration and a planned vector rebuild. Different
model spaces are never mixed.

## Tests and evaluation

```sh
make check                 # Ruff/ty, Svelte/TypeScript checks and frontend tests
make test                  # offline tests; DB tests skip without TEST_DATABASE_URL
(cd frontend && bun run check)
(cd frontend && bun run test)
make frontend-build        # frontend checks and production build
TEST_DATABASE_URL=postgresql://... uv run pytest -m integration
make evaluate
```

DB tests apply generated migrations in their own random schema of a disposable
PostgreSQL database with pgvector. The 20-query search evaluation freezes the corpus
and compares hybrid, keyword and vector retrieval. Real nDCG/MRR/recall require manually
judged job IDs for pooled results; expected offer types alone are only diagnostics.
Corpus/embedding drift is rejected. See [evaluation instructions](evaluation/README.md).

Frontend tests cover URL/filter state, bookmark storage, lazy map assets and Svelte
interactions in happy-dom. These are DOM tests, not browser layout or pixel checks;
real responsive rendering still needs browser verification.

## Generated migrations

SQLAlchemy models define the schema; Alembic generates revisions:

```sh
# Edit models, then:
make migration MESSAGE="describe the change"
# Review generated operations, then:
make migrate
make check-db              # Alembic detects model/schema drift
```

There is no custom migration runner or handwritten schema SQL. Initial revisions were
produced from model metadata and rendered using the PostgreSQL dialect; live PostgreSQL
execution is a separate integration check. The vector extension needs an explicit setup
command because extensions have no SQLAlchemy model equivalent. Review autogeneration,
especially for renames, data transformations and vector rebuilds.

## Scope and limits

The current slice provides Personio/Greenhouse ingestion, bounded generic JobPosting
crawling, public-page SuccessFactors support, a gated BA adapter, normalized storage,
freshness/deduplication, local embeddings, hybrid search, a German web UI with optional
map and local bookmarks, a keyed API and evaluation tools. Live BA access, national
location completeness and full Docker execution verification remain outstanding.
Read-only MCP, Markdown views and public discovery target `data.jobklick.it`;
actual domain/DNS/HTTPS publication is separate. The optional
[postcode-area converter](docs/postcodes.md) prepares ODbL-labelled review data
without adding it to the job database or changing the project license.
Remaining ATS adapters, Common Crawl discovery, scheduled crawling, driving/ÖPNV
routing, deployment and monitoring are later work. Heavy routing/model dependencies and a project license require explicit choices.
