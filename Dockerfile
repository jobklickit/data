ARG PYTHON_IMAGE=python:3.12-slim
FROM ghcr.io/astral-sh/uv:0.12.23 AS uv
# Native platform: the output is static files, and bun under amd64 emulation can crash (MemoryExhaustion).
FROM --platform=$BUILDPLATFORM oven/bun:1.4.2 AS frontend
WORKDIR /build/frontend
COPY frontend/package.json frontend/bun.lock ./
RUN bun install --frozen-lockfile
COPY frontend/ ./
RUN bun run --bun build  # type-check runs locally (make check)

# The API's int8 query model. Quantizing takes about 3.5 GB, so it runs here on the build machine's own platform
# (the output is the same file everywhere). Same model as EMBEDDING_MODEL/_REVISION;
# the API refuses to start on a mismatch.
FROM --platform=$BUILDPLATFORM ${PYTHON_IMAGE} AS query-model
COPY --from=uv /uv /usr/local/bin/uv
WORKDIR /build
COPY pyproject.toml uv.lock ./
RUN uv export --frozen --no-dev --extra embeddings --no-emit-project --no-hashes -o constraints.txt \
    && uv pip install --system -c constraints.txt onnxruntime onnx huggingface-hub
COPY scripts/quantize_query_model.py ./
ARG EMBEDDING_MODEL=intfloat/multilingual-e5-small
ARG EMBEDDING_REVISION=97e13e802c05f5dbe5a86832df6d6f68b252e885
RUN python quantize_query_model.py "$EMBEDDING_MODEL" "$EMBEDDING_REVISION" /query-model

FROM ${PYTHON_IMAGE} AS development
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy HF_HOME=/models PYTHONUNBUFFERED=1
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --extra query --no-dev --no-install-project
COPY . .
RUN uv sync --frozen --extra query --no-dev && useradd --uid 10001 --create-home app \
    && mkdir /models && chown app:app /models
COPY --from=query-model /query-model ./query-model
USER app
ENV PATH="/app/.venv/bin:$PATH"
EXPOSE 8000
CMD ["uvicorn", "jobsearch.api.app:app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--no-access-log"]

FROM development AS production
COPY --from=frontend /build/src/jobsearch/web/dist ./src/jobsearch/web/dist
