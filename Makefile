.PHONY: up preview crawl key stats test check check-proxy evaluate migration migrate
up:
	docker compose up --build
preview:
	docker compose -f compose.yaml -f compose.dev.yaml up -d --no-build --wait db
	docker compose -f compose.yaml -f compose.dev.yaml up -d --no-deps --wait frontend
	@if ! docker compose -f compose.yaml -f compose.dev.yaml up -d --build --no-deps --wait app; then \
		docker compose -f compose.yaml -f compose.dev.yaml logs --tail 100 app; \
		exit 1; \
	fi
	docker compose -f compose.yaml -f compose.dev.yaml up --no-deps proxy
crawl:
	docker compose run --build --rm --no-deps app jobsearch crawl
key:
	docker compose run --rm --no-deps app jobsearch create-key
stats:
	docker compose run --build --rm --no-deps app jobsearch stats
test:
	uv run pytest
check:
	uv run ruff check .
	uv run ruff format --check .
	uv run ty check
	npm --prefix frontend run check
	npm --prefix frontend test
check-proxy:
	docker compose exec proxy nginx -t
evaluate:
	docker compose run --rm --no-deps app jobsearch evaluate
migration:
	uv run alembic revision --autogenerate -m "$(MESSAGE)"
migrate:
	uv run alembic upgrade head

.PHONY: dev bootstrap-places enrich check-db frontend-install frontend-build frontend-dev
dev:
	FRONTEND_DEV_URL=http://localhost:5173 uv run --extra embeddings uvicorn jobsearch.api.app:app --host 127.0.0.1 --port 8000 --no-access-log
frontend-install:
	npm --prefix frontend ci --no-audit --no-fund
frontend-build:
	npm --prefix frontend run check
	npm --prefix frontend run build
frontend-dev:
	npm --prefix frontend run dev
bootstrap-places:
	docker compose run --build --rm --no-deps app jobsearch bootstrap-places
enrich:
	docker compose run --build --rm --no-deps app jobsearch enrich
check-db:
	uv run alembic check
