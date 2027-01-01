# Jobklick Data

Search jobs in Germany, Austria and Switzerland, compare locations and follow a listing
to the employer’s application page. The German-language website is free to use
without an account.

**[Search jobs](https://jobklick.it/) · [Browse database statistics](https://jobklick.it/statistik) · [API documentation](https://jobklick.it/api)**

## Find a job

- Typing in the search box suggests common job titles, employers and towns. A title
  becomes the search text; an employer or a town becomes a filter. `Koch in Stutt` offers
  Stuttgart and keeps `Koch`. Enter searches for exactly what you typed.
- Try `DevOps` or `Neurobiologie oder Neurowissenschaften`. In the description
  text filters, `neuro*` matches words beginning with *neuro*.
  Both `oder` and `OR` prioritize listings matching either alternative. Related jobs
  can still appear based on semantic similarity.
- When **Suche erweitern** appears, select a related term to broaden your search.
  For example, selecting SQL after searching for Python gives `Python oder SQL`.
  Your filters stay active. Hover over a suggestion to see how often the terms
  occur together across the entire index.
- Add up to six towns or postcodes under **Filter**, each with its own radius; a small
  map shows them. Exclude areas and use required and excluded words to narrow the results.
- Expand **weitere Standorte** to compare matching vacancies at other locations.
  Each location links to its own job. The German and the English ad of one vacancy
  count as one result, too. Filters apply before grouping.
- Select **Mehr wie diese Stelle** to find alternatives to a listing. Your
  filters stay active. Remove the similarity chip or enter a new query to exit.
- Save interesting jobs in **Merkliste**. Bookmarks stay in the current browser.
  Open the original posting to check availability and apply.

The default search covers Germany, Austria and Switzerland, plus jobs with unknown
workplaces. The index also includes other European locations. Coverage depends on
the [sources](docs/sources.md) and their latest successful crawls.

## Run locally

You need Git and Docker with the Compose plugin. The first build downloads dependencies
and prepares an ONNX model, even when semantic search is off. The model build needs
about 3.5 GB of memory.

```sh
git clone https://github.com/jobklickit/data.git
cd data
cp .env.example .env
docker compose up --build --wait
curl -fsS http://localhost:8001/health
```

Open [localhost:8001](http://localhost:8001). Compose starts PostgreSQL with
pgvector, applies migrations, registers employer boards and serves the Svelte
website and FastAPI through Nginx. **The initial database contains no job listings.**
Starting the website does not start a crawl. Search may briefly return HTTP 503
while the in-memory index loads.

Use `docker compose logs init app` to investigate startup failures.
`docker compose down` stops the stack and keeps the database volume.

### Prebuilt Linux image

The **Build production web image** workflow publishes
`ghcr.io/jobklickit/data-app:sha-<full-commit-sha>` for Linux amd64 on pushes
to main. It includes the API, frontend, CLI and quantized query model.
With the matching checkout and a configured database password in `.env`,
you can skip the local build.

```sh
image="ghcr.io/jobklickit/data-app:sha-$(git rev-parse HEAD)"
docker pull "$image" && docker tag "$image" jobdata-app:latest
docker compose up --no-build --wait
```

Both the initialization service and the API use the same local image tag.

The shared VPS adds `compose.prod.yaml`. The deployment playbook creates its
internal `jobklick-finder` network so the tracker can reach Nginx directly.
For a manual deployment with that override, create the network once with
`docker network create --internal jobklick-finder`. The base Compose stack
runs independently.

### Populate the index

For a local crawl, install [uv](https://docs.astral.sh/uv/) and use Python 3.12.
The CLI reads `DATABASE_URL` from `.env`. The example points to the local Compose
database on port 5432. If you change the database password, update both settings.

1. Set `CRAWLER_CONTACT_URL` to your own public HTTPS contact page. Review the
   [crawling policy](docs/sources.md) and enabled boards before making requests.
2. Import the included GeoNames postal archives for radius searches. Optionally
   download [cities1000.zip](https://download.geonames.org/export/dump/cities1000.zip)
   and run `uv run jobdata import-cities /path/to/cities1000.zip` for city lookup.

   ```sh
   for country in DE AT CH; do
     uv run jobdata import-places "data/geonames/$country.zip"
   done
   ```

3. Run one crawl. **This contacts all enabled boards and can take days.**
   To try the interface without crawling, use the [hosted search](https://jobklick.it/).

   ```sh
   uv run jobdata crawl --fetch-only
   uv run jobdata stats
   ```

New postings become searchable after the next index refresh. The default check
interval is ten minutes. For a separate Docker worker, see the
[standalone crawler guide](docs/crawler.md).

### Discover related skills

The crawler refreshes suggestions after a successful run, including `--fetch-only`.
The `postprocess` command also refreshes them after merging duplicates. To populate
an existing index immediately, run these commands against the target database
before starting the updated web app. Compose already applies migrations on startup.

```sh
uv run jobdata migrate
uv run jobdata discover-skills
```

For production, run `make discover-skills-prod`. It uses the same SSH settings as
`make embed-prod` below and replaces the suggestions in one transaction.

To preview associations locally without reading or writing the database, use an
[embedding benchmark](evaluation/README.md) snapshot.

```sh
uv run jobdata discover-skills --snapshot evaluation/runs/pilot/snapshot.json
```

The worker reads open listings in batches. It recognizes common skills and aliases
such as K8s and Kubernetes, listed in [`data/skills.yaml`](data/skills.yaml), and picks up
new terms from phrases like “Erfahrung mit”.
It prioritizes titles, requirements and tasks, keeping up to 16 terms per listing.
Each vacancy group counts once. The worker ranks pairs of all terms named by at least
five vacancies using normalized pointwise mutual information (NPMI), giving less
weight to pairs with little evidence. A link needs a positive score
and at least five distinct opportunities across three employer names.

The first results page shows up to five suggestions for recognized terms. These
are associations across open listings and may include complementary skills.
Suggestions only change the query when selected. Search reads precomputed links
from PostgreSQL. Discovery needs no embedding model or external service.

### Optional semantic search

Keyword search uses PostgreSQL full-text search. To add semantic matches, download
the configured model and process the collected listings on a machine with the
embedding dependencies.

```sh
SEMANTIC_SEARCH=1 uv run --extra embeddings jobdata prepare-model
uv run --extra embeddings jobdata postprocess
```

To compute only missing and stale vectors on a Mac after a NAS crawl, run
`make embed-prod` from this directory. This writes to production through
a private SSH tunnel using `PROD_SSH` from the shell or `.env` and
`POSTGRES_PASSWORD` from `.env.production`. The model and text format come
from `.env.production` with project defaults. The model must be cached locally.
The command uses Apple MPS with batches of 32 when available and otherwise
uses CPU with batches of 16. To reduce GPU memory use, run
`EMBEDDING_BATCH_SIZE=16 make embed-prod`.

On macOS, `caffeinate -i` prevents idle sleep during the run, including retries.
The launcher warns at startup if the Mac is on battery. Keep the lid open
and connect power to avoid low-battery sleep. The display can sleep. If SSH disconnects or PostgreSQL
reports a temporary failure, the launcher reopens the tunnel and starts a fresh
pass over pending jobs. It retries six times after 5, 10, 20, 40, 80 and 160
seconds. Ctrl+C stops the launcher and its children.

Progress reports the overall rate and a recent rate over the last 20 pages.
The ETA uses the recent rate and the initial backlog. It shows `n/a` when the
pass reaches that estimate, since concurrent updates can add more work.
One additional database connection prefetches up to one page during encoding
and writing. DB read includes preparing the job text. Read wait is the time
still spent waiting for that page after the previous commit. These timings overlap.
Encode includes tokenization, all inference batches and conversion to CPU lists.
DB validation includes waiting for locks and checking for concurrent changes.
Write includes binary vector serialization and the PostgreSQL upsert. Commit includes transaction and
session cleanup. Database timings include network latency through the tunnel.
The migration to `ce5b084bcf92` removes the unused HNSW index, keeping the
embedding rows and primary key. On a busy database that still has the index,
run `DROP INDEX CONCURRENTLY IF EXISTS public.ix_job_embeddings_hnsw;` in a
standalone statement before deploying to avoid the migration's exclusive table lock.

Each page of up to 256 jobs commits independently. Run the same command
again after an interruption or to pick up concurrent edits. It skips
current vectors and leaves deduplication, enrichment and statistics
snapshots to the regular pipeline. `make dev-prod` remains read-only.

For future full crawls, `make crawl` refreshes the registry and runs both stages.

Set `SEMANTIC_SEARCH=1` in `.env` and run `docker compose up -d` to enable the query
encoder. Search combines the keyword and vector rankings. The website groups
matching vacancies by employer, normalized title, working conditions and description,
and pairs German with English ads by their layout and the names in them
(`src/jobsearch/translations.py`).
The map and public API keep individual job IDs. When upgrading an existing database,
run `uv run jobdata prepare` after migration to backfill grouping fields.

For similar jobs, pass an open job UUID as `similar_to` and leave `q` empty.
The search excludes the source vacancy group. It uses the stored embedding
when semantic search is enabled and the vector is current. Otherwise it
searches for the normalized title. A new text query takes precedence.

To compare embedding inputs on 100 examples or a read-only sample of your jobs,
see the [embedding benchmark](evaluation/README.md#embedding-benchmark).

## Use the API

Create a key for your local instance. Copy it when printed. Only the hash is stored.

```sh
uv run jobdata create-key --label local
```

With the key in `JOBDATA_API_KEY`, try a search.

```sh
curl -fsSG http://localhost:8001/api/v1/search \
  -H "X-API-Key: $JOBDATA_API_KEY" \
  --data-urlencode 'q=DevOps' --data-urlencode 'countries=DE'
```

See the [local API guide](http://localhost:8001/api) or
[OpenAPI schema](http://localhost:8001/openapi.json). The read-only
[MCP endpoint](docs/agents.md) uses the same key. The website needs no key.

## Develop and test

For live editing, install Make, uv, Bun and Node.js 24. Stop the Compose web stack
first to free port 8001. The development command starts the database and runs
the API and Vite locally.

```sh
docker compose down
make frontend-install
make dev
```

To search the live production database from the local UI, run `make dev-prod`
in this directory and open [127.0.0.1:8002](http://127.0.0.1:8002). It runs
alongside `make dev`. The [Vite link](http://127.0.0.1:5175/) forwards
API requests to the same backend. Set `PROD_SSH` in `.env`
and keep `POSTGRES_PASSWORD` in `.env.production`. The latter file also
selects semantic search. Use `SEMANTIC_SEARCH=0 make dev-prod` without the
local query model.

This command opens a private SSH socket to the VPS's loopback PostgreSQL port.
It checks that transactions default to read-only, keeps rate limits in the
local process and never starts Compose or runs migrations. Queries and the
initial index load use the live database. Ctrl+C closes both servers and the
tunnel. A failed tunnel stops startup without falling back to local data.

| Task | Command |
| --- | --- |
| Run Python tests | `make test` |
| Run frontend checks and tests | `cd frontend && bun run check && bun run test` |
| Run linting, formatting and type checks | `make check` |
| Check migrations against the configured database | `make check-db` |
| Inspect crawl outcomes | `uv run jobdata dashboard` |
| See all administration commands | `uv run jobdata --help` |

Database integration tests require `TEST_DATABASE_URL` pointing to a disposable
PostgreSQL 16+ database with pgvector. See [search evaluation](evaluation/README.md)
for comparing retrieval methods on a fixed dataset.

## Further reading

- [Architecture and data model](docs/architecture.md)
- [Job sources, freshness and exclusions](docs/sources.md)
- [Location data](docs/postcodes.md) and [job attributes](docs/attributes.md)
- [Agent access and discovery](docs/agents.md)

Before exposing an instance publicly, set your own `PUBLIC_BASE_URL`, database
credentials and `RATE_LIMIT_SECRET`. Review the site contact and legal pages.
Keep the application port private and configure the trusted proxy for your network.

The code is under [PolyForm Noncommercial 1.0.0](LICENSE.md): use, change and share
it for any noncommercial purpose. Commercial use needs permission.

That does not cover the data and fonts of others. Location data comes from [GeoNames](https://www.geonames.org/) under
[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Employer postings,
model weights and third-party datasets retain their respective terms.

### Optional personal ranking

Saved jobs move similar ones up. This is on by default; the Merkliste has the switch.
Relevance searches send up to 30 saved jobs as votes (`1`) in a JSON POST to
`/web/personalized` with the usual query parameters. This endpoint uses the
same search budget and returns `no-store`. Keep request bodies out of logs.
It also takes negative votes (`-1`); the website sends none.

The server builds a direction from mean unit vectors for positive votes minus
0.6 times the negative mean. Only open jobs with current vectors contribute.
Among the first 200 filtered results, each percentage point of similarity above
or below the median contributes one rank point, capped at 20 in either direction.
The publisher diversity pass and location grouping still apply. Explicit
sorts, map eligibility, shared URLs and API clients are unchanged.

The next `discover-skills` refresh also learns associations between skills
and multiword job titles. It uses the same
distinct opportunity, employer and NPMI thresholds. Up to three titles are
shown separately. Selecting a title adds a quoted alternative to the query
and keeps the active filters. Existing skill graphs remain readable.
