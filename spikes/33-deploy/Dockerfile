# Throwaway Dockerfile for feat-033 (deployment hosting spike).
# Keeps the current API (`scripts.serve_atlas:create`) unchanged.
# Build from the repo root (BuildKit) with:
#   docker build --platform linux/amd64 -f spikes/33-deploy/Dockerfile --build-arg BAKE_MODEL=1 -t watch-tonight-spike33:baked .
#   docker build --platform linux/amd64 -f spikes/33-deploy/Dockerfile --build-arg BAKE_MODEL=0 -t watch-tonight-spike33:nobake .
FROM python:3.13-slim

# Copy uv binary from the official image (matches local uv 0.13.7).
COPY --from=ghcr.io/astral-sh/uv:0.13.7 /uv /uvx /bin/

WORKDIR /app

# Install locked production dependencies only (no dev group).
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONPATH=/app

COPY pyproject.toml uv.lock README.md ./
RUN uv sync --locked --no-dev --no-install-project --no-cache

# Copy application source and scripts needed to serve the current API.
COPY src ./src
COPY scripts/serve_atlas.py ./scripts/serve_atlas.py

# Install the local package (locked deps are already installed).
RUN uv sync --locked --no-dev --no-editable --no-cache

# Copy throwaway spike measurement helpers (never imported by the default API CMD).
COPY spikes/33-deploy/bench_threads.py ./spikes/33-deploy/bench_threads.py
COPY spikes/33-deploy/spike_server.py ./spikes/33-deploy/spike_server.py

# Optionally bake the BAAI/bge-small-en-v1.5 ONNX model (~67 MB) into the image
# so cold starts do not wait on a Hugging Face download. Declared here so toggling
# BAKE_MODEL does not invalidate the dependency layers above.
ARG BAKE_MODEL=1
RUN if [ "$BAKE_MODEL" = "1" ]; then \
      .venv/bin/python -c "from fastembed import TextEmbedding; TextEmbedding('BAAI/bge-small-en-v1.5', cache_dir='.cache/fastembed')"; \
    fi

# Remove uv from the final layer only if keeping image slim (here it is ~35 MB; note in spike).
EXPOSE 8080

# Default command runs the exact current API unchanged.
# Cloud Run sets PORT=8080; Cloudflare Containers forwards to defaultPort (8080).
CMD ["sh", "-c", "exec .venv/bin/uvicorn --factory scripts.serve_atlas:create --host 0.0.0.0 --port ${PORT:-8080}"]
