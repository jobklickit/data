FROM ghcr.io/astral-sh/uv:0.12.23 AS uv
FROM node:24-slim AS frontend
WORKDIR /build/frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run check && npm run build

FROM python:3.12-slim AS development
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy HF_HOME=/models PYTHONUNBUFFERED=1
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --extra embeddings --no-dev --no-install-project
COPY . .
RUN uv sync --frozen --extra embeddings --no-dev && useradd --uid 10001 --create-home app \
    && mkdir /models && chown app:app /models
USER app
ENV PATH="/app/.venv/bin:$PATH"
EXPOSE 8000
CMD ["uvicorn", "jobsearch.api.app:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--no-access-log"]

FROM development AS production
COPY --from=frontend /build/src/jobsearch/web/dist ./src/jobsearch/web/dist
