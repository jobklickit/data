# Standalone crawler

Use this one-shot Docker worker to collect and normalize postings against an
existing Jobklick Data database. The image includes the source registry, exclusions
and migration scripts. It runs without a web server, frontend or embedding model.

After crawling, the worker refreshes [related skills](../README.md#discover-related-skills).
This reads the titles, employer names, group keys and descriptions of all open jobs
in batches, so allow for the transfer if PostgreSQL runs on another host. The
previous suggestions remain available during the refresh and if it fails.

## Configure the worker

Copy [compose.crawler.yaml](../compose.crawler.yaml) to a working directory.
Create a private `.env.crawler` beside it and restrict access to the account that
runs Docker. Replace both example values.

```dotenv
DATABASE_URL=postgresql://USER:PASSWORD@db.example.org:5432/jobsearch
CRAWLER_CONTACT_URL=https://example.org/contact
CRAWL_GLOBAL_CONCURRENCY=96
CRAWL_PARSE_PROCESSES=2
CRAWL_PARSE_QUEUE_SIZE=8
CRAWL_DB_CONCURRENCY=1
CRAWL_VENDOR_CACHE_HOURS=168
CRAWL_STABLE_MAX_HOURS=72
CRAWL_EMPTY_MAX_DAYS=28
```

The standalone worker defaults to the maximum of 96 simultaneous requests
across hosts. Existing `.env.crawler` values override this limit. Set
`CRAWL_GLOBAL_CONCURRENCY=96` there to use it on the next pass. The worker
can process 384 independent boards plus shared platforms concurrently.
Per-host delays and robots policies still apply, so a queue dominated by
one host may see little improvement.

Watch `docker stats` and compare boards per minute and failure counts in
the logs. Reduce concurrency to 32 or 16 if memory is tight or timeouts rise.
Keep `CRAWL_DB_CONCURRENCY=1` to avoid conflicting writes when boards share a job.

Use a private connection to PostgreSQL with pgvector and imported location data.
The Compose file uses Linux host networking, so loopback addresses point to
the Docker host. The database account must be able to apply migrations.
The crawl updates the database, including closing expired listings. Check the
target database and [source policy](sources.md) before starting.

## HTML parsing

The standalone Compose file starts two HTML parser processes per crawler.
Update the Compose file along with the image so it forwards both variables.
The pool handles generic discovery, sitemap posting text, SuccessFactors and
detail HTML for JOIN, Ashby and Softgarden. HTTP requests, robots policies,
per-host limits and database writes stay in the main process.

`CRAWL_PARSE_QUEUE_SIZE=8` allows eight additional tasks beyond the two
worker slots. Boards wait before submitting more work and still hold their
downloaded pages while waiting. The limit counts tasks, not bytes.
Set the queue size to zero to allow only one submission per worker.
Set `CRAWL_PARSE_PROCESSES=0` to parse inline, the default outside Compose.

Compare boards/min and jobs seen on similar sources. The progress logs report
cumulative mean parser wait (including dispatch), execution time, and HTTP
wait (host lock, delay and global slot), DNS safety check and transfer times.
Transfer includes connection setup and HTTP client DNS. The main and parser
CPU figures use 100% per core. Parser CPU covers completed parsing calls.
Peak RSS is reported separately for the main process and the largest parser
worker. Watch container memory for total usage. The maximum event loop lag
is sampled every second.

The standalone image installs selectolax and runs the HTML extraction tests
during the build. Look for `HTML=Lexbor + BeautifulSoup` in the crawl limits log.
Lexbor reads JSON-LD and navigation links from the same tree on eligible UTF-8
pages up to 2 MiB. Microdata, legacy encodings, larger pages and SuccessFactors
use BeautifulSoup. The regular local environment uses BeautifulSoup alone.
To exercise both paths locally without modifying the project environment, run

```sh
uv run --with selectolax==0.4.11 python -m pytest -q tests/test_schemaorg.py tests/test_generic.py tests/test_join.py tests/test_successfactors.py
```

## How repeat passes save work

The first run applies a migration that backfills open job deadlines and builds
a partial index. Allow extra time for the migration and its table locks on a
large database. Use PostgreSQL 16 or newer. Update every worker that writes
source snapshots so it also updates the indexed deadline.

- **Registry.** A crawl skips the YAML import when the source file, exclusions,
  blocked domains and company count match the last import. It still enforces
  exclusions. Run the `seed` command for a full import after manual registry edits.
- **Vendor discovery.** PostgreSQL remembers successful DNS checks that found
  no supported vendor for 168 hours. New hosts, failed lookups and changed
  vendor rules trigger fresh checks. Set `CRAWL_VENDOR_CACHE_HOURS=0` to check
  every host each pass. HTTP requests still perform their own DNS safety checks.
- **Board scheduling.** Two consecutive complete, warning-free crawls with
  unchanged listings set a 20-hour minimum between visits, so a nightly crawl reads
  most stable boards every night. Five raise it to
  72 hours. Changes, warnings, partial results and failures reset the streak.
  `CRAWL_STABLE_MAX_HOURS` caps both intervals. Set it to zero to disable them.
  New postings and removals on stable boards may go undetected until the first
  pass after that interval.
- **Empty boards.** The normal recheck interval is seven days for boards
  without a potentially European opening. Generic sites with no recorded jobs
  move to 14 days after two consecutive clean, empty searches and 28 days after
  four. Starting with the third visit, alternate searches explore up to eight
  navigation pages. Listed jobs retain their separate budget. Errors, invalid
  markup, budget limits or a posting reset the streak. A new job can go
  undetected during the wait or a shorter search. Set `CRAWL_EMPTY_MAX_DAYS=7`
  to retain weekly checks and full exploration.
- **Priority.** Each queue starts with new boards, then boards that previously
  produced jobs and those waiting at least 35 days. Older visits come first
  within each group.
- **Deadlines and saves.** Each pass closes due sources and disabled boards
  before scheduling, even for skipped boards. The crawler inserts up to 500 new
  source records per statement and refreshes up to 5,000 unchanged records at once.

## Run one pass

The [crawler workflow](../.github/workflows/crawler.yml) builds Linux amd64 and
arm64 images on relevant changes to `main` and manual runs on that branch.
Each architecture builds on a native runner with Docker's bundled builder.
CI pulls Python from Amazon ECR Public and uv from GHCR. Once both builds
pass their smoke tests, the workflow combines their run-specific tags
into a multi-platform image. The default tag is `latest`. To match a specific API release, set
`CRAWLER_IMAGE=ghcr.io/jobklickit/data-crawler:sha-<full-commit-sha>` to an
available build in `.env.crawler`. Sign in to `ghcr.io` if package access requires it.

```sh
docker compose --env-file .env.crawler -f compose.crawler.yaml pull crawler
docker compose --env-file .env.crawler -f compose.crawler.yaml run --rm crawler stats
docker compose --env-file .env.crawler -f compose.crawler.yaml run --rm -T crawler
```

To build locally instead, run `docker build -f Dockerfile.crawler -t jobdata-crawler:local .`
from a checkout, set `CRAWLER_IMAGE=jobdata-crawler:local` and skip the pull.

The last command runs `crawl --fetch-only --log-only` and exits. A full pass can take days.
Schedule that command if you need repeated runs. A database lock prevents
overlapping crawls, preparation and postprocessing. Check board failures in the logs
even when the process exits successfully. Reduce concurrency to limit memory use.

Keyword search picks up new listings on index refresh. For embeddings, near-duplicate
merging and optional enrichment, follow the [postprocessing instructions](../README.md#optional-semantic-search)
with the same database after the crawl finishes.

## Follow progress

The statistics page refreshes after the first hour, hourly thereafter and
when the run ends. Progress logs show cumulative mean seconds per completed
board. HTTP includes robots checks, throttling and retries. Parsing includes
other adapter work outside HTTP. DB queue measures the wait for a database
slot and worker thread. DB setup includes starting the run and reading known
URLs. Persistence includes saving results or recording a failure. Boards run
concurrently, so these averages overlap in wall-clock time.

The default container command streams timestamped logs to stdout. It reports
startup, registry loading, vendor DNS checks and individual board outcomes.
A heartbeat shows the current phase and elapsed time every minute after the
database lock is acquired. Every 100 completed boards and at the end of the run,
the worker reports totals for boards, jobs seen, jobs accepted and outcomes.

To follow a detached run, use the container ID printed by the first command.

```sh
docker compose --env-file .env.crawler -f compose.crawler.yaml run -d crawler
docker logs --follow <container-id>
```

This keeps the stopped container available for log inspection. Remove it with
`docker rm <container-id>` when finished. To capture a JSON report instead,
pass `crawl --fetch-only` explicitly after the service name. Progress then goes
to stderr and the report goes to stdout.
