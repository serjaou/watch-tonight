# Multi-stage production image for the watch-tonight search API (feat-034).
# Always build for linux/amd64 (Cloud Run):
#   docker build --platform linux/amd64 -t watch-tonight-api .

FROM python:3.13-slim AS builder

# Pin uv to match local tooling; kept in builder only (saves ~42.7 MB unpacked in runtime).
COPY --from=ghcr.io/astral-sh/uv:0.13.7 /uv /uvx /bin/

WORKDIR /app

# Pin system Python so /app/.venv/bin/python always points to /usr/local/bin/python3 in runtime.
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PYTHON_PREFERENCE=only-system

# Install locked production dependencies first so code edits reuse this layer.
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --locked --no-dev --no-install-project --no-cache

# Bake BAAI/bge-small-en-v1.5 (~67.4 MB unpacked) after dependency sync and BEFORE copying
# src/, so code-only edits reuse both the dependency layer and the Hugging Face model layer.
ARG BAKE_MODEL=1
RUN mkdir -p /app/.cache/fastembed && \
    if [ "$BAKE_MODEL" = "1" ]; then \
      /app/.venv/bin/python -c "from fastembed import TextEmbedding; TextEmbedding('BAAI/bge-small-en-v1.5', cache_dir='/app/.cache/fastembed')"; \
    fi

# Install the watch_tonight package non-editably into /app/.venv.
COPY src ./src
RUN uv sync --locked --no-dev --no-editable --no-cache


FROM python:3.13-slim AS runtime

RUN addgroup --system app && adduser --system --ingroup app --home /tmp app

WORKDIR /app

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    HOME=/tmp \
    PATH="/app/.venv/bin:$PATH" \
    WATCH_TONIGHT_EMBEDDING_CACHE_DIR=/app/.cache/fastembed \
    PYDANTIC_AI_NO_BANNER=1

# Copy the static model cache below .venv so code-only deploys reuse the model layer.
COPY --from=builder --chown=app:app /app/.cache/fastembed /app/.cache/fastembed
COPY --from=builder --chown=app:app /app/.venv /app/.venv

USER app

EXPOSE 8080

CMD ["sh", "-c", "exec /app/.venv/bin/uvicorn --factory watch_tonight.api.factory:create --host 0.0.0.0 --port ${PORT:-8080}"]
