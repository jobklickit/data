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
CRAWL_DB_CONCURRENCY=1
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
