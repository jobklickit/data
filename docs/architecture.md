# Architecture and implementation boundaries

The application uses Python 3.12 with uv and FastAPI, plus a Svelte 5/TypeScript
frontend built with Vite. Frontend state lives in components and runes modules;
one shared stylesheet (`frontend/src/app.css`) styles the whole interface.
The current Compose database is **PostgreSQL 18 with pgvector 0.8.7**. PostgreSQL
holds canonical jobs, source observations, full-text/vector indexes, companies,
geographic lookup, API-key hashes, quotas and optional extraction ledgers. There is
no Redis, separate search database or message broker. Bun builds the frontend in Docker;
the production runtime serves compiled assets from Python behind Nginx without a Node server.

```mermaid
flowchart TD
  Registry[Versioned company registry] --> Crawl[Identified polite HTTP client]
  Crawl --> Adapters[Personio / Greenhouse / generic JobPosting / SuccessFactors / gated BA]
  Adapters --> Clean[Privacy cleaning and normalization]
  Places[Imported GeoNames postal data for DE / AT / CH] --> PG[(PostgreSQL + pgvector)]
  Clean --> PG
  PG --> Batch[Incremental CPU embeddings and cross-source deduplication]
  Batch --> PG
  PG --> Extract[Local rules / optional bounded model extraction]
  Extract --> PG
  UI[German Svelte interface] --> Web[Public browser JSON endpoints]
  Web --> Search[Filters + German FTS + local query encoder + RRF]
  API[Keyed JSON API] --> Search
  Search --> PG
```

## Search index in memory

The API process keeps one compact copy of what filters, sort orders and meaning searches
need ([`index.py`](../src/jobsearch/index.py), about 730 bytes a job): flags,
dates, codes for employer and place, workplace coordinates, attribute statuses, lowercased
titles, the boards that list a job, and its embedding as int8 values and sign bits. Any filter
combination, its count and its order are array operations on that copy, and so is the
comparison of embeddings. PostgreSQL remains the only datastore and still answers two things
per search:

- keyword matches and their rank, from `job_search` (one narrow row per open job, kept by
  a trigger on `jobs`), returned as small integers;
- the rows of the page shown, by primary key.

The copy is loaded in the background when the API starts (searches answer 503 until it is
there; the health check does not wait for it) and reloaded when the indexed tables
changed, checked every `INDEX_REFRESH_SECONDS` (default 600). A reload reads whole tables
(1.2 GB at 440k jobs), so when it is slow the next one waits longer: reloads take at most a
tenth of the time. A stored job is searchable at most that much later; a closed job
disappears at once, because the page is read from `jobs`. Vector bits are centred on the
corpus mean, taken once per process. Vectors are reused across reloads for unchanged jobs,
in place, so a reload needs no second copy of them. Tests and the command line keep no copy:
each search loads its own.

Each snapshot caches up to 64 sets of matches, with a combined 24 MiB budget for arrays
and binary keys. Keyword matches keep their preliminary order across filter changes,
with full ranks for at most two result windows per keyword. Semantic matches reuse
the shortlist only for the same query vectors, similarity threshold and exact set
of eligible jobs. Personal votes and publisher limits apply after retrieval.
The next snapshot starts with empty caches.

On the shared VPS, the production override uses the ONNX model bundled into the
image. Initialization runs migrations and checks the registry digest. An unchanged
registry still applies exclusions. Updates to the generated registry are parsed in
batches of 1,000 boards. The crawler and full embedding model run off the VPS.

### Few reads, and several at once

On a server with 1 GB for PostgreSQL most pages a search needs come from disk, at about 3 ms
each while a crawl writes. So a search reads little and does not wait for one page at a time:

- A phrase is looked up by its words, and only jobs that nothing else confirms have their
  full-text vector read to check the order. Title ranks come from an index of their own.
- `search.EAGER` makes PostgreSQL use several workers for these reads, up to the tables'
  `parallel_workers`; `io_workers` in `compose.yaml` does the same for the pages of a match.

Measured in December 2026 on 440k jobs with an empty cache and 3 ms a read: "Kubernetes" took
43 s before and 6 s after. The keyword results of 120 searches were the same.

## Schema and generated migrations

SQLAlchemy declarative models are the schema source of truth. The main definitions
are in [`db/models.py`](../src/jobsearch/db/models.py), with attribute and optional
enrichment tables in the adjacent model modules. Alembic discovers their shared
metadata, generates revisions with `make migration MESSAGE="..."`, and applies them
with `make migrate` / `jobdata migrate`. Applied revisions are retained; the project
has no custom SQL migration runner or handwritten schema SQL file.

Generated revisions still need review for renames, destructive operations and data
transformations. PostgreSQL's vector extension requires an explicit extension setup
step because SQLAlchemy has no corresponding model to autogenerate. Changing an
embedding dimension can require both a generated schema migration and an explicit
vector rebuild; generating DDL does not transform old embeddings into a new model space.

| Tables | Responsibility |
| --- | --- |
| `companies`, `crawl_runs`, `http_resources` | Configured boards, scoped crawl completion, validators and status. |
| `jobs`, `job_sources`, `job_locations` | One canonical result, all source identities/cleaned snapshots, multiple workplaces and coordinate precision. |
| `places` | Offline city/explicit-postcode lookup; bundled sample coverage is finite. |
| `embedding_models`, `job_embeddings` | Model/preprocessing identity, dimensions, content hash and local dense vectors. |
| `job_attributes` | Evidence-backed code/status observations, method and rule/model version. |
| `extraction_runs`, `extraction_usage`, `decision_audits` | Changed-job enrichment cache, retry state, conservative budget reservations and native decision scores. |
| `api_keys`, `rate_limit_buckets` | Random API-key hashes and atomic request quotas. |

## Crawl, freshness and deduplication

`make crawl` starts one one-shot process. A PostgreSQL advisory lock prevents parallel
crawl processes from racing source reconciliation. It applies current migrations,
loads the source registry, crawls enabled boards, embeds
changed jobs, merges conservative near-duplicates, refreshes affected embeddings,
and optionally enriches
attributes. The seed loads the registry (`data/sources.yaml`, see [sources](sources.md)): it only
adds boards and disables those in `data/exclusions.txt`. There is no automatic crawl scheduler in this milestone.

The adapter contract returns observations **and completeness**. A complete enumeration
may close source identities missing from the same board. A partial, capped or failed
run does not infer closure from absence. A whole-board feed's 304 refreshes membership from a
previously committed complete snapshot. Limited geocoding is not evidence that a
still-observed job disappeared.

Generic sources use bounded same-origin career-page/sitemap discovery and JobPosting
JSON-LD/microdata extraction. They always report partial coverage. SuccessFactors
supports explicitly registered public sitemap/job URLs and standard server-rendered
markup; the SAP pilot is one posting, and Vector remains disabled because its inspected
pages are JavaScript shells without a verified permitted description feed. These
multi-resource adapters request bodies unconditionally, bound compressed sitemap
expansion, and split page budgets between new discovery and oldest known memberships.
They do not execute JavaScript or fetch JSON-LD contexts.

Explicit expiry and confirmed 404/410 responses for known posting URLs can close
matching source memberships even during partial runs; unavailable robots, transient
errors and unknown HTML cannot. A live observation wins over closure evidence in
the same run. `validThrough` is retained in cleaned source snapshots; crawl maintenance
also reconciles elapsed stored deadlines without another source request. This requires
a crawl invocation, not an automatic timer or request-path database mutation.

A canonical job remains open while an eligible source remains open. When a source
closes, canonical fields and locations are recalculated from surviving cleaned source
snapshots, preferring employer/ATS sources over BA. Closed canonical jobs never match
public search or job-detail responses. Unknown posting dates remain unknown; an ATS
modification timestamp is not substituted for a publication date.

Exact deduplication uses a normalized title/company/location hash and compatible offer
type across boards. Different requisitions on the same board are preserved. Near-match
merging additionally requires the same employer, location and offer type, compatible
titles, no overlapping board identity, and embedding similarity at least the configured
threshold (default 0.985). The title comparison is also conservative. These thresholds
need corpus-specific evaluation; similarity alone is never proof of identity. All source
links are retained, and the older canonical ID survives a near-match merge.

## Embeddings and explainable ranking

The default encoder is pinned `intfloat/multilingual-e5-small`: 384-dimensional,
L2-normalized vectors, local CPU execution and a 512-token input cap. Queries use
`query: `; job inputs use `passage: ` and concatenate title, company, location, offer
type and cleaned description. See the [model card](https://huggingface.co/intfloat/multilingual-e5-small).
The model is downloaded during setup; request-time loading uses local files only.

The embedding record's hash must match the canonical content hash. New or changed
jobs are encoded in batches (default 16); stale vectors do not participate in search.
Model identity includes the pinned revision and preprocessing/prefix fingerprint.
Other models require measured compatibility, suitable prefixes and a complete re-embedding;
E5-small is a baseline, not an established winner for German job retrieval.

Search applies eligibility and user filters before both retrieval branches:

1. Vector retrieval shortlists 32,000 of the filtered jobs by the sign bits of their embeddings
   and ranks them by the cosine of their int8 embeddings, all in memory (see above). The
   cosines are within 0.001 of the stored vectors'. On 133k jobs this found 98 of the
   true top 100 on average. Meaning-only matches must reach `min_similarity` (default 0.82,
   user-adjustable); keyword matches always count.
2. German `tsvector`/`websearch_to_tsquery` retrieval ranks with `ts_rank_cd`, weighting
   title above company/location and description.
3. Reciprocal Rank Fusion adds `weight / (k + rank)` from each branch. Defaults are
   equal weights and `k=60` over all matching jobs; pages hold 100 results. Missing-branch ranks
   contribute nothing. Ties use a stable job-ID order.

For explicit alternatives separated by `oder` or `OR`, relevance sorting puts full-text
matches ahead of semantic-only matches before publisher diversification. Full text
accepts any alternative. Semantic retrieval gives each alternative its own vector and
shortlist. A job counts when it
reaches `min_similarity` for any of them, shows its best similarity and is ordered by
its best rank among them, because scores of different terms are not comparable. Beyond
five alternatives, neighbors share a vector to bound inference work. Averaging the
vectors instead (until December 2026) lost nearly every match of unrelated terms: of
the jobs labeled in `embedding-pairs.psv`, hidden among 1,000 real ads and 50,000 variations
of them, the top 100 held 2% for two alternatives and none for five, against 16% and 24%
now (36% for a single term).

When the search, or one alternative, is an employer's name, that employer's jobs come
first and the publisher cap spreads only the rest. Words count as a name when at least three
times as many open jobs have them in the employer's name as in a title elsewhere. So "Hela"
and "DRK" are employers, while "Koch", "SAP" and "Bau" stay job words.

Responses retain branch ranks and fusion scores. The candidate count is the total
number of matching jobs. Empty-query browsing uses observation recency. There
is no paid boost, generative reranker or LLM call in a search request.

Sortable headers and the `sort` parameter support observation time, title, employer,
location, work model and stated salary. A nonempty query first retrieves the bounded
hybrid candidate set, then reorders that set; sorting does not expand coverage. Salary
ordering groups by currency and period before amount rather than inventing currency
conversion or annualized pay. Stable job IDs break ties; unknown values stay distinct.

One application worker holds one encoder. CPU threads default to two, query embeddings
use a bounded 512-entry LRU, and inference contention returns retry guidance rather
than allowing an unlimited encoding queue. API/IP budgets are checked before inference.
Actual latency, RAM and relevance still need measurement on the target server and corpus.

## Compound geographic and text eligibility

Only European jobs are stored. While a feed is ingested, each workplace is resolved:
DACH places via the postcode table, other cities via GeoNames cities15000 (country and
city point), and country names in the text ("Remote - United States"). A job whose known
workplaces all lie outside Europe is skipped before normalization and embedding; jobs
with an unknown or missing workplace are kept as possibly European. `countries` (default
`DE`, `AT`, `CH`) then selects jobs with a workplace in those countries or with no
workplace at all. Europe-wide regions also match individual European countries when
the job explicitly allows remote work. Country-only restrictions apply even without
a city. `ANY` shows all stored jobs.
To save crawl effort, a board whose open jobs are all outside Europe (known non-European
countries only) is rechecked weekly instead of every crawl; unknown or missing workplaces
count as possibly European.

The primary city/browser origin and radius remain compatible with older URLs. The filter
sheet shows it and the added cities as one list; `/web/places` resolves them for its map.
`locations` and `location_radii` add up to five paired areas; the corresponding
`excluded_*` lists add up to five exclusions. Validators trim empty form rows while
preserving each radius's index, fill omitted radii and validate the 1–500 km range.
Region codes use canonical German state identifiers (`DE-BW`, `DE-BY`, and so on).

Positive areas and regions form an OR union. `include_remote_anywhere` adds jobs
classified as fully remote to that union, bypassing geographic inclusion and default
workplace exclusions; it does not bypass other eligibility filters. Without any
positive city/radius or region, this flag selects only fully remote jobs. With the
flag off and no positive area, geography starts from all Germany. By default, a
job qualifies when the **same** known office meets an inclusion and avoids exclusions.
The strict `exclude_location_mode=job` applies a separate veto for any excluded known
office, including remote jobs. Thus a matching BW office plus an excluded Berlin
office survives workplace mode and fails job mode. Exclusions and other filters
still apply when there are no positive areas. `located_only` additionally requires usable stored
coordinates; its requirement also applies to remote jobs.

For example, `/?regions=DE-BW&include_remote_anywhere=true` expresses BW OR fully
remote. This is different from an additional remote-work-model checkbox constraint,
which still intersects the eligible set. Missing coordinates cannot satisfy radius
filters, missing region data cannot satisfy region filters, and unknown workplaces
cannot be certified outside an exclusion. Source metadata and finite postal coverage
therefore affect recall. An unresolved or ambiguous input area produces an explicit
error rather than weakening inclusion/exclusion rules. City points remain approximate,
and no route is calculated.

Offer categories (`offer_types`, up to six), working hours (`employment_types`, up
to two) and work models (`remote_modes`) each use OR within their selected choices;
the three groups intersect with AND. An empty group imposes no constraint. `onsite` also
matches ads that name no work model, unless their text offers home office or remote work:
ads hardly ever state the office. Legacy
singular `offer_type`, `employment_type` and `remote` values join the corresponding
plural group's effective union. A chip removes its choice from that effective union,
clears the legacy scalar and preserves other choices as repeated plural parameters.
Other groups, geographic/text constraints and pagination-reset rules remain intact.

`required_text`/`excluded_text` lists allow up to ten 300-character phrases
per polarity, scoped to title, description or both. "oder"/"or" inside a phrase accepts
either side ("Demenz oder Parkinson*"), up to 20 alternatives per list. Matching ignores case; all required
phrases and none of the excluded phrases must match within the chosen scope. A title
matches literally, inside a longer word too, and "PhD" and "Postdoc" in any spelling
("Ph.D.", "Post-Doc"); a description matches whole words in their
stemmed form and the phrase's order, from the full-text index (a literal scan read every
description from disk). These constraints are independent of semantic `q` retrieval and
apply before both retrieval branches. Public API results still omit the internal description searched by this
filter.

Presentation URLs encode repeated lists with standard query parameters. Chip removal
slices a location and its radius at the same index, retains duplicate city entries
with different radii, preserves unrelated filters and resets pagination to page one.
Sorting and selection URLs retain the complete compound filter state.

## Rich attributes and optional extraction

The controlled vocabulary currently has 58 facets: career level, hours, flexibility,
languages, contract, entry requirements, travel/visa and benefit groups. A row records
`present`, `absent` or `conflicting`, with exact sanitized evidence and provenance.
No observation means unknown. Positive/explicit-negative filters require the chosen
status and exclude conflicting/opposing evidence; an unstated education requirement
counts as not required. Multiple chosen filters are combined
with AND. See [the detailed semantics](attributes.md).

Local rules run after cleaning. They intentionally leave unsupported facts unknown:
English prose is not proof of English-only work, a company's sustainability marketing
does not make every role a green job, and a qualification offered as an alternative
is not a universal degree requirement. Rules cannot understand arbitrary prose;
negation, distant conditions and benefits remain measured extraction problems.

The optional chat and native Decisions extractors run in the crawl/enrichment process,
never the public request path. Extraction is off by default and retains separate
method/version observations. `EXTRACTION_BACKEND=chat` uses a compatible chat endpoint;
`EXTRACTION_BACKEND=decisions` uses OpenRouter's native `/api/alpha/decisions` endpoint
with the same server-side `EXTRACTION_API_KEY`. The example native model is
`typesafe/jev-1.14`, with `EXTRACTION_DECISION_THRESHOLD=0.9`.

Native extraction has two Choice stages. Each attribute first receives a mutually
exclusive status choice: present, absent, not stated or conflicting. Qualifying claims
then select bounded source-text candidates as evidence, including a separate positive
and negative selection for conflicts. Source offsets are reconstructed locally;
no quote is generated by the model. Status and evidence selections both need scores
at or above the threshold. Unknown, low-scored and unsupported claims do not create
attribute observations.

On successful processing, `decision_audits` stores each returned selected choice, raw probability
distribution/confidence when supplied, resolved model, phase/chunk and threshold
outcome. Audit data is internal and does not become a public API response. The
extractor identity includes backend and threshold, preventing reuse of cached results
under a different acceptance policy. A threshold score is not an accuracy guarantee;
probability calibration and the precision/coverage tradeoff require labelled examples.

The chat path bounds input chunks to 10,000 characters and response bodies to 128 KiB.
Native Decisions bounds requests to 32,000 UTF-8 bytes and responses to 256 KiB,
adaptively splits text, and batches evidence questions. Both paths validate known
codes and exact source evidence and process at most ten pending jobs by default.
Provider keys use masked settings values and are not logged.
PostgreSQL serializes cost reservations before requests; the default cumulative reservation
budget is USD 0.25. Reservations remain consumed after requests, including failures.
Configured price assumptions and provider limits matter; this is not an unconditional
billing guarantee for arbitrary endpoints. Successful results cache by job content and
extractor identity; failures get retry state. Evidence validation proves that an excerpt
exists, not that an interpretation is correct.

## Frontend build and development

`frontend/src` contains the Svelte application, components and typed API/filter
helpers. The map and bookmark controls own their lifecycle and cleanup. The shared
stylesheet remains under `src/jobsearch/web/static`; compiled output is `src/jobsearch/web/dist`.
`api/frontend.py` serves the application shell and chooses production assets or
the local Vite entry. Python dependencies use uv; frontend dependencies use the
versioned `bun.lock` and `bun install --frozen-lockfile`.

The Dockerfile builds the frontend in a Bun stage, then copies the output
into the Python image. Production needs no Node process, SSR service or external
asset CDN. Rebuild once with `docker compose up --build` when adopting this migration.

For host development, run `make frontend-install`, then `make frontend-dev` and
`make dev` in separate terminals. The latter sets
`FRONTEND_DEV_URL=http://localhost:5174`; the application stays at localhost:8001.
`make preview` instead starts the Compose database, waits for the development Vite
container and Python with source mounts and auto-reload, then attaches to Nginx. The published
Vite port is loopback-only. Svelte/TypeScript and component CSS use hot updates;
retained static CSS/assets need a browser refresh. Preview builds the Python
development target using cached layers before startup, keeping installed dependencies
aligned with the lockfile while skipping the production Node build. Rerun preview
after dependency/image changes; source edits reload directly. Startup failures print
app logs. `make frontend-build` checks and writes the production asset bundle.

Production CSP restricts scripts and styles to self, with the documented OSM image
exception. Only local `FRONTEND_DEV_URL` origins are accepted. Development additionally
permits that Vite script origin, its HMR WebSocket and inline development styles;
these permissions are absent when the setting is empty in production.

Compose publishes only Nginx at localhost:8001; the app port stays internal.
Nginx caches successful static-resource responses according to FastAPI's headers:
one year immutable for content-hashed `/assets/`, five minutes with revalidation
for stable `/static/` paths. Credential-bearing requests bypass the proxy cache.
Cache locks coalesce concurrent misses; conditional revalidation uses upstream
ETag/Last-Modified. The asset cache holds up to 48 MiB. The 24 MiB search cache shares
the same 96 MiB tmpfs. Anonymous search results, suggestions and place lookups can
be reused for one minute. Stats and the shared summary use their own freshness headers.
HTML includes the static public configuration so the browser can start searching
without another round trip. HTML and personalized searches remain uncached.
Preview substitutes a no-cache location configuration and sends `no-store` for assets.

Nginx gzip compression, keepalive and response buffering reduce Python connection
work and bandwidth. Dynamic concurrency is bounded at eight requests per client
and 32 total, with a retryable 429 response; application IP/key quotas and CPU
encoder contention limits remain authoritative. No extra model workers are added.
Docker DNS is refreshed so an app restart does not pin an obsolete container address.
Only this internal trusted network reaches Uvicorn; Nginx replaces client-supplied
forwarded headers before Uvicorn accepts them as the ASGI client/protocol. Never
publish that app port with `FORWARDED_ALLOW_IPS=*`. HTTP-only local development
and actual host throughput/HTTPS termination remain distinct deployment work.

## Agent interfaces

`PUBLIC_BASE_URL` is the configured canonical origin (default
`https://jobklick.it`), not a value inferred from request Host headers.
An official-SDK MCP transport shares FastAPI's lifespan, encoder and service
callbacks. Each startup creates a fresh stateless JSON transport; authentication
and quotas run before protocol dispatch. `/mcp` accepts POST only, with a 16 KiB
body limit and explicit Host/Origin allowlists. Four read-only tools validate
nested output allowlists before returning public metadata. No additional model
or session datastore is introduced. MCP uses operator-provisioned `X-API-Key`
headers; OAuth-only clients are not supported by this custom authentication scheme.

Public robots/sitemap, API Linkset, experimental MCP server card, skills digest
index and AI/ARD catalogs link to real routes. No dummy OAuth/A2A/payment endpoints
are advertised. Optional current-draft WebMCP browser tools are registered only if
the browser exposes `document.modelContext`; they call existing public website
JSON endpoints, without keys or UI/storage/geolocation mutations.

Explicit `Accept: text/markdown` requests render live public search/job/statistics
views or documentation directly from validated Python models. HTML remains the
Svelte shell. Both representations vary on Accept and remain uncached; job text is
escaped as untrusted source data. Discovery is not a license, access-control
mechanism or promise of complete index coverage. See [agent setup](agents.md) for
the exact inventory, protocol caveats, source specifications and external DNS/TLS steps.

## Website, API and privacy

FastAPI serves an HTML shell; Svelte fetches configuration and search data and owns
navigation/history, pending filters, sorting, selection and page state. Filter edits
remain pending until Apply; URL-based sorting, pagination and chips preserve the
applied search. Small screens open `/jobs/{id}` previews, while wider screens use
the inline preview. Search URLs preserve paired location/radius lists, text scope
and the selected row. Scrolling, selects and checkboxes are native browser controls.

The HTML interface requires JavaScript. Initial HTML has no search results or
server-rendered job content. The shell's noscript fallback points to `/openapi.json`;
agents can request the separately rendered Markdown representation without JS.
This does not provide HTML SSR or equivalent search-engine visibility.
HTML SSR/prerendering would be separate future work.

The filter view expands within the application window, without the browser Fullscreen
API. Its sticky heading provides Apply/Close, Advanced rules stay separate from
basic location/work-model/offer/hour choices, and Escape respects an open dropdown.
The query grows as a wrapping textarea: Enter submits, Shift+Enter inserts a newline,
and IME composition is preserved. Browser validation and German server-error feedback
retain pending choices. Navigation includes the Start disclosure and local clock.

`/merkliste` retains the `jobsearch.bookmarks.v1` localStorage format: at most 200
snapshots containing only ID, title, employer, location, original URL and last-seen
timestamp. There is no server bookmark table, account or sync. Reads validate and
allowlist old data; writes require a user action. Storage failures are announced and
allow temporary in-memory changes. Saved entries do not establish current availability.

Public `/web/config`, `/web/filters`, `/web/search`, `/web/jobs/{id}`, `/web/stats` and `/web/summary` supply
the browser without an API key. All but the constant `/web/config` and `/web/filters` share the
website's pseudonymized per-IP request budget (20/minute by default), checked before
inference; the static HTML pages cost none. All use explicit response models. They expose configuration and public snippets/metadata, never internal
job descriptions, embeddings, cleaned source snapshots or raw extraction evidence.
The browser search uses the same eligibility/ranking functions as the keyed API.
`/web/stats` filters, sorts and pages its source table on the server (`stats.BoardFilters`, 50
per page), because the whole list is 33 MB. `/statistik` takes the same parameters.

`/api/v1/search`, `/api/v1/jobs/{id}` and the attribute catalogue still require hashed
keys and per-key quotas. Their authentication and JSON response contract are unchanged.
OpenAPI describes the key header; `/health` and `/openapi.json` are public. Browser
job details expose source links and location/attribute metadata without full descriptions.

Scripts, fonts and assets are local; no tracking cookies or accounts are created.
The browser loads nothing from third parties. Request-driven cleanup
removes old IP-rate buckets rather than building a durable profile. Nginx/Uvicorn
access logging is disabled; proxy warnings/errors may still include request details.
Additional upstream proxies need explicit trust configuration. Legal pages still need final
operator review; contact cleaning is heuristic and source-specific. See
[source/privacy policy](sources.md).

## Maps and commute search

Browser location is opt-in after a button click and browser permission, requiring
HTTPS or localhost. Coordinates are visible in the location field, sent to the app
as GET search parameters and can remain in URL history or deployment access logs.
The app does not reverse-geocode them; editing the text location clears the coordinate
origin. Browser permission failure leaves ordinary city/postcode search available.
In the expanded filter view, GPS selection/clearing changes the pending filter draft
and waits for Apply. Outside that view it applies the search immediately. Stale GPS
callbacks are ignored after typing another place or leaving the component.

The place filter draws the chosen places, their circles and the larger towns nearby as
an SVG in the browser. It loads no map tiles, so no third party learns what is searched.

The data model preserves multiple worksites and source coordinates. Identified workplace
street addresses can remain in cleaned source snapshots even before a dedicated address
query model is introduced. A job's actual worksite must be distinguished from a head
office, recruiter address or city approximation. Imported postal and city lookup points support
approximate map/radius use, not precise door-to-door routing.

The inspected jobklick.it implementation already uses ORS for one-way driving estimates
in its worker, with 30-day caching, invalidation on address/coordinate changes and a
one-day failed-route retry. It does not currently calculate ÖPNV journeys. This project
has not copied a profile-based commute worker into anonymous public search.

A later commute feature can reuse the validated ORS request/response approach, then
batch or cache reachability for public search origins. Road distance, road duration and
scheduled transit time are separate quantities; no constant multiplier on straight-line
distance makes them equivalent. Transit also needs dates, arrival/departure constraints,
walking and transfers. ORS documents [matrix/isochrone services](https://giscience.github.io/openrouteservice/api-reference/endpoints/)
and an experimental [public-transport profile](https://giscience.github.io/openrouteservice/run-instance/configuration/engine/profiles/).
GTFS data and routing coverage would need their own validation. For Baden-Württemberg,
[MobiData BW publishes timetable data](https://mobidata-bw.de/dataset/soll-fahrplandaten-baden-wurttemberg).

No road/transit routing engine, national GTFS graph, live traffic service or self-hosted
tile stack is installed. Driving and ÖPNV search remain future work; current radius
filtering and the map circle use geographic distance. Routing would need separate
memory, hosting and data-policy assessment for the single-server budget.

## Verification and known gaps

Unit and recorded-fixture tests make no live source calls. The opt-in PostgreSQL tests
apply generated Alembic revisions inside a fresh random schema, exercise FTS/vector
retrieval and reconciliation, then drop only that schema. Ruff and ty are the code checks.
Frontend verification uses `bun run check`,
`bun run test` (in `frontend/`) and `make frontend-build`. Tests cover filter/URL
serialization, compatible bookmark storage, lazy map assets and component interactions
in happy-dom. DOM interaction tests do not measure browser layout, pixel rendering
or mobile viewport behavior; those still require real-browser verification.

The [20-query retrieval set](../evaluation/README.md) requires frozen, manually judged
canonical job IDs before reporting quality scores. The [synthetic extraction fixture](../evaluation/extraction.yaml)
and its local scorer diagnose negation, benefits and unknown/conflict handling. Cases
used while developing extraction rules are debugging/regression data, not a held-out
model comparison. No model should be called best on the strength of those examples.
The [recorded native Decisions run](../evaluation/decisions-benchmark.json) contains
deviations against the current strict synthetic labels after thresholding. Some
inverse/overlapping categories need tighter definitions and independent label review;
the metric does not establish that each deviation is a hallucination. Extraction
remains disabled and provider settings unconfigured by default. Neither probability
scores nor exact source offsets establish semantic correctness.

Important remaining limits are unresolved BA access/completeness, finite geographic
coverage, uneven source metadata, imperfect attribute extraction, and absent commute
routing. Remaining ATS adapters, Common Crawl company discovery, scheduling, server
deployment and monitoring are outside the current implementation.
