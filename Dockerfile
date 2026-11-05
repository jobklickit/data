FROM ghcr.io/astral-sh/uv:0.12.23 AS uv
FROM oven/bun:1.4.2 AS frontend
WORKDIR /build/frontend
COPY frontend/package.json frontend/bun.lock ./
RUN bun install --frozen-lockfile
COPY frontend/ ./
RUN bun run --bun build  # type-check runs locally (make check)

FROM python:3.12-slim AS development
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy HF_HOME=/models PYTHONUNBUFFERED=1 EMBEDDING_RUNTIME=onnx
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --extra serve --no-dev --no-install-project
COPY . .
RUN uv sync --frozen --extra serve --no-dev && useradd --uid 10001 --create-home app \
    && mkdir /models && chown app:app /models
USER app
ENV PATH="/app/.venv/bin:$PATH"
EXPOSE 8000
CMD ["uvicorn", "jobsearch.api.app:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--no-access-log"]

FROM development AS production
COPY --from=frontend /build/src/jobsearch/web/dist ./src/jobsearch/web/dist
