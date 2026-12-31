.DEFAULT_GOAL := help
DEV = docker compose -f compose.yaml -f compose.dev.yaml

.PHONY: help up preview dev dev-prod embed-prod discover-skills-prod frontend-install frontend-dev frontend-build \
	crawl sources add exclude discover-join prepare model-server query-model enrich stats dashboard key evaluate benchmark-embeddings benchmark-sections train-sections discover-headings \
	test check check-proxy check-db migration migrate
help:
	@echo "Run:      up | preview | dev | dev-prod | frontend-install | frontend-dev | frontend-build"
	@echo "Pipeline: crawl | embed-prod | discover-skills-prod | sources | add [URL=…] | exclude [URL=… WHY=…] | discover-join | model-server | query-model | prepare | enrich | stats | dashboard | key | evaluate | benchmark-embeddings | benchmark-sections | train-sections | discover-headings"
	@echo "Checks:   test | check | check-proxy | check-db"
	@echo "DB:       migration MESSAGE=\"...\" | migrate"

# --- run
up:
	docker compose up --build
preview:
	$(DEV) up -d --no-build --wait db
	$(DEV) up -d --no-deps --wait frontend
	@if ! $(DEV) up -d --build --no-deps --wait app; then \
		$(DEV) logs --tail 100 app; \
		exit 1; \
	fi
	$(DEV) up --no-deps proxy
embed-prod:
	uv run --extra embeddings python scripts/dev_prod.py --embed
discover-skills-prod:
	uv run python scripts/dev_prod.py --discover-skills
dev-prod:
	uv run --extra embeddings python scripts/dev_prod.py
dev:
	docker compose up -d --wait db
	uv run alembic upgrade head
	@# Vite in the background, uvicorn in the foreground; Ctrl+C stops both (the db keeps running).
	(cd frontend && FRONTEND_DEV_URL=http://127.0.0.1:5174 exec node_modules/.bin/vite --host 127.0.0.1) & VITE=$$!; \
	trap 'kill $$VITE 2>/dev/null' EXIT INT TERM; \
	FRONTEND_DEV_URL=http://127.0.0.1:5174 uv run --extra embeddings uvicorn jobsearch.api.app:app --host 127.0.0.1 --port 8001 --no-access-log
frontend-install:
	cd frontend && bun install --frozen-lockfile
frontend-dev:
	cd frontend && bun run dev
frontend-build:
	cd frontend && bun run check
	cd frontend && bun run build

# --- pipeline
# The registry a crawl loads: data/sources.yaml, written from the raw inputs in sources/
# (links.txt, Common Crawl and JOIN CDX files, WDC releases, PDF directories, a database
# export). Runs before every crawl; needs poppler's pdftotext for PDFs. See docs/sources.md.
crawl: sources
sources: discover-join
	uv run jobdata extract
# A career page found by hand: `make add`, paste the link, Enter (or make add URL='https://…').
# It reads the site for up to 45 seconds first: without jobs there, the link only joins
# sources/links.txt and the registry with ANYWAY=1.
add:
	@url='$(URL)'; test -n "$$url" || { printf 'Career page link: '; read -r url; }; \
	test -n "$$url" || { echo 'No link given'; exit 1; }; \
	uv run jobdata add "$$url" $(if $(ANYWAY),--anyway)
# The other way round: `make exclude` asks for the link and why (or URL='…' WHY='…'). It joins
# data/exclusions.txt and leaves the registry; `jobdata seed` disables it in the database.
exclude:
	@url='$(URL)'; test -n "$$url" || { printf 'Board or site link: '; read -r url; }; \
	test -n "$$url" || { echo 'No link given'; exit 1; }; \
	why='$(WHY)'; test -n "$$why" || { printf 'Why: '; read -r why; }; \
	test -n "$$why" || { echo 'No reason given'; exit 1; }; \
	uv run jobdata exclude "$$url" "$$why"
# JOIN's own sitemap of company pages (its robots.txt names it): today's list, where a
# Common Crawl release is weeks old. A failed download only skips the refresh.
discover-join:
	@mkdir -p sources/join; \
	curl -sSf --compressed --max-time 60 https://join.com/companies/sitemap.xml \
		| grep -o '<loc>https://join\.com/companies/[a-z0-9-]*' \
		| sed 's|.*/companies/|com,join)/companies/|' > sources/join/.download; \
	if test -s sources/join/.download; then \
		cp sources/join/.download sources/join/$$(date +%F).cdx; \
		echo "JOIN sitemap: $$(wc -l < sources/join/.download) companies"; \
	else echo "JOIN sitemap not refreshed"; fi
crawl:
	uv run --extra embeddings jobdata crawl
# Re-derive stored jobs (geocoding) without crawling, e.g. after a geocoder change.
prepare:
	docker compose run --build --rm --no-deps app jobdata prepare
# Optional on-device model for sitemap pages without JobPosting (jobsearch.local_model).
# Run in a second terminal, then:
#   LOCAL_MODEL_URL=http://127.0.0.1:8088/v1 LOCAL_MODEL_NAME=$(LOCAL_MODEL) make crawl
LOCAL_MODEL ?= mlx-community/Qwen2.5-3B-Instruct-4bit
model-server:
	uvx --from mlx-lm mlx_lm.server --model $(LOCAL_MODEL) --host 127.0.0.1 --port 8088
# The API's int8 query model for SEMANTIC_SEARCH=1 outside Docker (the image builds its own); about 3.5 GB RAM.
query-model:
	uv run --extra embeddings python scripts/quantize_query_model.py $$(uv run python -c \
		'from jobsearch.config import settings; c = settings(); print(c.embedding_model, c.embedding_revision)') query-model
enrich:
	docker compose run --build --rm --no-deps app jobdata enrich
stats:
	docker compose run --build --rm --no-deps app jobdata stats
DASHBOARD_COMMAND ?= uv run jobdata dashboard
dashboard:
	$(DASHBOARD_COMMAND)
key:
	docker compose run --rm --no-deps app jobdata create-key
train-sections:
	uv run --extra section-training python -m jobsearch.section_training $(ARGS)
discover-headings:
	@uv run python -m jobsearch.heading_discovery $(ARGS)
benchmark-sections:
	@uv run python -m jobsearch.section_benchmark $(ARGS)
benchmark-embeddings:
	uv run --extra embeddings python -m jobsearch.embedding_benchmark $(ARGS)
evaluate:
	uv run --extra embeddings jobdata evaluate

# --- checks
test:
	uv run pytest
check:
	uv run ruff check .
	uv run ruff format --check .
	uv run ty check
	cd frontend && bun run check
	cd frontend && bun run test
check-proxy:
	docker compose exec proxy nginx -t
check-db:
	uv run alembic check

# --- db
migration:
	uv run alembic revision --autogenerate -m "$(MESSAGE)"
migrate:
	uv run alembic upgrade head

-include Makefile.local
