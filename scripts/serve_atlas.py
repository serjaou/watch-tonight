"""Serve the walking skeleton on local Atlas: real embedder (part 3) + real LLM (part 4).

    uv run poe db-up && uv run poe seed && uv run poe serve-atlas

Then open http://127.0.0.1:8000/docs. The database is `WATCH_TONIGHT_MONGODB_URI`
(default: the local container from compose.yaml), and the LLM requires `OPENAI_API_KEY`
in `.env` or the environment. uvicorn calls `create` (`--factory`), so importing this
module loads nothing.

The API key is checked before loading the embedding model (fail fast), the model loads
before the server accepts requests, and the server refuses to start while the catalogue
holds films embedded by another model (spec 28): `uv run poe seed` re-embeds.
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
    return create_app(use_case, lifespan=lifespan)


def create(settings: Settings | None = None) -> FastAPI:
    """The app factory uvicorn calls (`--factory`)."""
    cfg = settings or Settings()
    # Check OPENAI_API_KEY first so a missing key fails immediately without loading fastembed.
    llm = create_openai_language_model(cfg)
    embedder = FastEmbedEmbedder(cfg.embedding_cache_dir)  # loads and warms the model
    return create_atlas_app(
        cfg.mongodb_uri.get_secret_value(),
        cfg.mongodb_database,
        embedder,
        language_model=llm,
    )
