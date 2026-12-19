"""Serve the search API on Atlas: real embedder + real LLM.

    uv run poe db-up && uv run poe seed && uv run poe serve-atlas

Then open http://127.0.0.1:8000/docs. Re-exports the production composition root from
`watch_tonight.api.factory` so local tasks and existing tests keep the same entry point.
"""

from watch_tonight.api.factory import (
    MixedEmbeddingModelsError,
    check_embedding_model,
    create,
    create_atlas_app,
)

__all__ = [
    "MixedEmbeddingModelsError",
    "check_embedding_model",
    "create",
    "create_atlas_app",
]
