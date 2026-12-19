"""Production composition root for the HTTP API (architecture §2, feat-034).

Uvicorn runs `uvicorn --factory watch_tonight.api.factory:create`, so importing this
module loads nothing. `scripts/serve_atlas.py` re-exports these symbols for local runs
(`uv run poe serve-atlas`).

In C# terms, this is `Program.cs` wiring the real infrastructure adapters (MongoDB Atlas,
in-process `fastembed`, OpenAI `gpt-6-luna`) into the `SearchMovies` use case and registering
the lifespan startup check + database health check.
"""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI

from watch_tonight.api.app import create_app
from watch_tonight.application.search_movies import SearchMovies
from watch_tonight.domain.ports import LanguageModel
from watch_tonight.infra.embedder import FastEmbedEmbedder
from watch_tonight.infra.fakes import EchoLanguageModel
from watch_tonight.infra.llm import PydanticAILanguageModel, create_openai_language_model
from watch_tonight.infra.mongodb import MongoCatalogue, connect
from watch_tonight.infra.settings import Settings


class MixedEmbeddingModelsError(RuntimeError):
    """The catalogue holds film vectors from a model other than the query embedder's."""


async def check_embedding_model(catalogue: MongoCatalogue, model: str) -> None:
    """Raise unless every film with a vector was embedded by `model`. An empty catalogue
    passes: there is nothing to mix."""
    others = await catalogue.embedding_models() - {model}
    if others:
        found = ", ".join(sorted(repr(m) if m else "none recorded" for m in others))
        raise MixedEmbeddingModelsError(
            f"The catalogue holds films embedded by another model ({found}), but queries are "
            f"embedded with {model!r}, so similarities would mean nothing. "
            "Re-embed the films: run `uv run poe seed`. If that still leaves an old film (the "
            "seed skips films TMDB doesn't return), start clean: `uv run poe db-down`, "
            "`uv run poe db-up`, `uv run poe seed`."
        )


def create_atlas_app(
    mongodb_uri: str,
    database: str,
    embedder: FastEmbedEmbedder,
    language_model: LanguageModel | None = None,
) -> FastAPI:
    """Wire the API to MongoDB Atlas (local or M0), an embedder, and an LLM adapter."""
    client = connect(mongodb_uri)
    catalogue = MongoCatalogue(client[database])
    llm: LanguageModel = language_model if language_model is not None else EchoLanguageModel()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncGenerator[None]:
        try:
            await check_embedding_model(catalogue, embedder.model_name)
            yield
        finally:
            await client.close()
            if isinstance(llm, PydanticAILanguageModel):
                await llm.aclose()

    use_case = SearchMovies(llm, embedder, catalogue, catalogue)
    app = create_app(use_case, lifespan=lifespan, health_check=catalogue.ping)
    app.state.mongo_client = client
    return app


def create(settings: Settings | None = None) -> FastAPI:
    """The app factory uvicorn calls (`--factory watch_tonight.api.factory:create`).

    Checks `OPENAI_API_KEY` before loading `fastembed` so misconfigured deployments fail
    immediately rather than spending seconds loading the ONNX model first.
    """
    cfg = settings or Settings()
    llm = create_openai_language_model(cfg)
    embedder = FastEmbedEmbedder(cfg.embedding_cache_dir, threads=cfg.embedding_threads)
    return create_atlas_app(
        cfg.mongodb_uri.get_secret_value(),
        cfg.mongodb_database,
        embedder,
        language_model=llm,
    )
