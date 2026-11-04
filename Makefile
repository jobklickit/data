.DEFAULT_GOAL := help
DEV = docker compose -f compose.yaml -f compose.dev.yaml

.PHONY: help up preview dev frontend-install frontend-dev frontend-build \
	crawl enrich stats key evaluate \
	test check check-proxy check-db migration migrate
help:
	@echo "Run:      up | preview | dev | frontend-install | frontend-dev | frontend-build"
	@echo "Pipeline: crawl | enrich | stats | key | evaluate"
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
crawl:
	docker compose run --build --rm --no-deps -v ./data:/app/data app jobdata crawl
enrich:
	docker compose run --build --rm --no-deps app jobdata enrich
stats:
	docker compose run --build --rm --no-deps app jobdata stats
key:
	docker compose run --rm --no-deps app jobdata create-key
evaluate:
	docker compose run --rm --no-deps app jobdata evaluate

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
