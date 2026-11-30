"""Acceptance tests for spec 28: walking skeleton, part 3, the real embedder.

Tests that load the model (a 67 MB download on first use, into the folder set by
`WATCH_TONIGHT_EMBEDDING_CACHE_DIR`, `.cache/fastembed` by default) are marked
`integration`; the Atlas ones also need Docker. The films, moods and TMDB bundle are
made up for these tests.
"""

import math
from collections.abc import AsyncIterator, Iterator, Sequence
from datetime import UTC, datetime
from typing import Any, Final, Protocol

import httpx
import pytest
import pytest_asyncio
from fastapi import FastAPI
from scripts.seed_skeleton import build_movies
from scripts.serve_atlas import MixedEmbeddingModelsError, create_atlas_app
from testcontainers.community.mongodb import MongoDBAtlasLocalContainer
from tests.acceptance.walking_skeleton_fixtures import film

from watch_tonight.api.app import create_app
from watch_tonight.application.search_movies import SearchMovies
from watch_tonight.domain.movie import Movie, Profile, profile_text
from watch_tonight.domain.ports import CandidateSearch, MovieRepository
from watch_tonight.infra.embedder import MODEL_NAME, FastEmbedEmbedder
from watch_tonight.infra.fakes import EchoLanguageModel
from watch_tonight.infra.memory import InMemoryCatalogue, cosine_similarity
from watch_tonight.infra.mongodb import (
    ATLAS_LOCAL_IMAGE,
    MongoCatalogue,
    connect,
    ensure_catalogue,
    wait_until_searchable,
)
from watch_tonight.infra.settings import Settings

integration = pytest.mark.integration
on_module_loop = pytest.mark.asyncio(loop_scope="module")  # one loop for the Atlas client

BGE_INSTRUCTION: Final = "Represent this sentence for searching relevant passages: "


def profile(**fields: Any) -> Profile:
    return Profile.model_validate({"content_warnings": [], **fields})


# Six films with clearly different moods, and a mood written for each (keyed by film id).
MOOD_FILMS: Final[list[tuple[int, str, Profile]]] = [
    (9501, "Second Chances on Elm Street", profile(
        tone=["romantic", "funny", "light"], pacing="medium", intensity=1,
        viewing_effort="easy", ending_feel="warm_resolved", humor_style="warm_gentle",
        themes=["love", "second chances", "neighbours"],
        summary="Two bickering neighbours are forced to plan a mutual friend's wedding and "
        "slowly fall for each other in a breezy, charming romance full of banter.")),
    (9502, "The Last Trench", profile(
        tone=["dark", "gritty", "melancholic"], pacing="slow", intensity=5,
        viewing_effort="demanding", ending_feel="bleak_or_ambiguous", humor_style="none",
        content_warnings=["violence", "gore"], themes=["war", "loss", "survival"],
        summary="Exhausted soldiers hold a muddy front line through a brutal winter, watching "
        "their friends die one by one in a harrowing portrait of the cost of war.")),
    (9503, "Whispers Under the Floorboards", profile(
        tone=["scary", "tense", "dark"], pacing="slow", intensity=4,
        viewing_effort="engaging", ending_feel="tense_cathartic", humor_style="none",
        content_warnings=["horror_scares"], themes=["haunting", "family", "dread"],
        summary="A family moves into an old farmhouse where something unseen scratches beneath "
        "the floor at night, and the dread builds until the house reveals what it wants.")),
    (9504, "Pip and the Moonlit Meadow", profile(
        tone=["cozy", "whimsical", "heartwarming"], pacing="medium", intensity=1,
        viewing_effort="comfort_background", ending_feel="uplifting",
        humor_style="warm_gentle", themes=["friendship", "animals", "adventure"],
        summary="A little hedgehog and his woodland friends set off across a meadow to find "
        "the moon's lost lantern in a gentle animated adventure for the whole family.")),
    (9505, "Vault Seven", profile(
        tone=["tense", "exciting"], pacing="fast", intensity=3, viewing_effort="engaging",
        ending_feel="tense_cathartic", humor_style="witty_dry",
        content_warnings=["violence", "strong_language"], themes=["heist", "crime", "betrayal"],
        summary="A crew of expert thieves plans to rob an armoured casino vault in a single "
        "night, but a traitor in their ranks turns the perfect plan into a frantic race.")),
    (9506, "Tides of Solitude", profile(
        tone=["thoughtful", "melancholic"], pacing="slow", intensity=1,
        viewing_effort="demanding", ending_feel="bittersweet", humor_style="none",
        themes=["solitude", "aging", "nature"],
        summary="An elderly lighthouse keeper spends his last season alone on a windswept "
        "island, mending nets and remembering his late wife, as time quietly passes.")),
]  # fmt: skip

MOODS: Final[dict[int, str]] = {
    9501: "Something light and funny, a sweet romantic comedy about two people falling in "
    "love, with a happy ending.",
    9502: "A bleak, harrowing war film about soldiers in combat and the horror and loss of battle.",
    9503: "A creepy, slow-burn haunted house horror film that builds dread and real scares.",
    9504: "A cozy, gentle animated film for the whole family, with cute animal friends on a "
    "sweet adventure.",
    9505: "A fast, tense heist thriller where a crew of thieves pulls off a daring robbery and "
    "everything goes wrong.",
    9506: "A quiet, slow, reflective drama about an old man living alone by the sea, "
    "thinking back on his life.",
}

REQUEST: Final[dict[str, Any]] = {"country": "ES", "providers": [8]}


class Catalogue(CandidateSearch, MovieRepository, Protocol):
    """Both ports on one store, as the in-memory and Atlas catalogues provide."""


@pytest.fixture(scope="module")
def embedder() -> FastEmbedEmbedder:
    return FastEmbedEmbedder(Settings().embedding_cache_dir)


@pytest.fixture(scope="module")
def mood_films(embedder: FastEmbedEmbedder) -> list[Movie]:
    """The six films, each with its real vector from `profile_text(profile)`."""
    vectors = embedder.embed_documents([profile_text(p) for _, _, p in MOOD_FILMS])
    return [
        film(movie_id, title, similarity=0.5, streamable=["ES:8"]).model_copy(
            update={"profile": p, "embedding": vector, "embedding_model": embedder.model_name}
        )
        for (movie_id, title, p), vector in zip(MOOD_FILMS, vectors, strict=True)
    ]


@pytest.fixture(scope="module")
def atlas_uri() -> Iterator[str]:
    with MongoDBAtlasLocalContainer(ATLAS_LOCAL_IMAGE) as container:
        yield container.get_connection_url()


@pytest_asyncio.fixture(loop_scope="module", params=["memory", "atlas"])
async def mood_catalogue(
    request: pytest.FixtureRequest, mood_films: list[Movie]
) -> AsyncIterator[Catalogue]:
    if request.param == "memory":
        yield InMemoryCatalogue(mood_films)
        return
    atlas_uri: str = request.getfixturevalue("atlas_uri")
    client = connect(atlas_uri, timeout_ms=10_000)
    database = client["moods"]
    await ensure_catalogue(database)
    await MongoCatalogue(database).upsert_many(mood_films)
    assert await wait_until_searchable(database) == len(mood_films)
    yield MongoCatalogue(database)
    await client.close()


async def post(app: FastAPI, body: dict[str, Any]) -> httpx.Response:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.post("/search", json=body)


def norm(vector: Sequence[float]) -> float:
    return math.sqrt(sum(x * x for x in vector))


@integration
@on_module_loop
async def test_mood_query_ranks_matching_film_first(
    mood_catalogue: Catalogue, embedder: FastEmbedEmbedder
) -> None:
    # The fake LLM passes the text through as `semantic_description`, so the mood is what
    # gets embedded, and the order is the vector search's.
    app = create_app(SearchMovies(EchoLanguageModel(), embedder, mood_catalogue, mood_catalogue))

    for film_id, mood in MOODS.items():
        response = await post(app, {**REQUEST, "text": mood})

        assert response.status_code == 200
        body = response.json()
        ranking = [(r["id"], r["title"]) for r in body["results"]]
        assert body["results"][0]["id"] == film_id, f"{mood!r} ranked {ranking}"
        assert "embed" in body["trace"]["timings_ms"]


@integration
@on_module_loop
async def test_query_vector_has_no_instruction_prefix(embedder: FastEmbedEmbedder) -> None:
    text = MOODS[9506]

    query = await embedder.embed_query(text)
    [document] = embedder.embed_documents([text])

    assert embedder.model_name == "BAAI/bge-small-en-v1.5"
    assert len(query) == 384
    assert math.isclose(norm(query), 1.0, abs_tol=1e-3), "unit length"
    assert cosine_similarity(query, document) >= 0.9999, "a query embeds like a document"
    # The check can see a prefix: BGE's instruction moves the vector well past the margin.
    [prefixed] = embedder.embed_documents([BGE_INSTRUCTION + text])
    assert cosine_similarity(query, prefixed) < 0.99
    # Spikes 11 and 16 embedded queries with fastembed's query_embed(), which adds nothing
    # for this model in 0.9.1. If an upgrade makes it add a prefix, the spikes' numbers no
    # longer describe what fastembed's query path does: decide again (spec 28).
    from fastembed import TextEmbedding  # here, so `poe check` never imports fastembed

    model = TextEmbedding(MODEL_NAME, cache_dir=str(Settings().embedding_cache_dir))
    spike_path = [float(x) for x in next(iter(model.query_embed(text)))]
    assert cosine_similarity(query, spike_path) >= 0.9999, "fastembed's query_embed changed"


def test_profile_text_matches_spike_16_template() -> None:
    full = profile(
        tone=["thoughtful", "melancholic"], pacing="slow", intensity=2,
        viewing_effort="comfort_background", ending_feel="warm_resolved",
        humor_style="witty_dry", content_warnings=["violence"], themes=["grief", "family"],
        summary="A widower learns to cook his late wife's recipes.",
    )  # fmt: skip

    assert profile_text(full) == (
        "Tone: thoughtful, melancholic | Pacing: slow | Effort: comfort background | "
        "Ending: warm resolved | Humor: witty dry | Themes: grief, family | "
        "Summary: A widower learns to cook his late wife's recipes."
    )
    # Humor `none` is left out, and so are empty parts.
    bare = full.model_copy(update={"humor_style": "none", "tone": [], "themes": []})
    assert profile_text(bare) == (
        "Pacing: slow | Effort: comfort background | Ending: warm resolved | "
        "Summary: A widower learns to cook his late wife's recipes."
    )


BUNDLE: Final[dict[str, Any]] = {  # hand-written, not real TMDB data
    "id": 77002,
    "title": "Fixture Seed Film",
    "original_title": "Fixture Seed Film",
    "original_language": "en",
    "release_date": "2020-03-01",
    "runtime": 97,
    "overview": "A made-up film for the seed-embedding test.",
    "poster_path": "/seed.jpg",
    "genres": [{"id": 18, "name": "Drama"}],
    "vote_average": 6.8,
    "vote_count": 420,
    "popularity": 3.5,
    "watch/providers": {"results": {"ES": {"flatrate": [{"provider_id": 8}]}}},
}


@integration
def test_seed_stores_real_vector_and_model_name(embedder: FastEmbedEmbedder) -> None:
    seed_profile = MOOD_FILMS[5][2]
    refreshed_at = datetime(2026, 11, 30, 4, 0, tzinfo=UTC)

    [movie] = build_movies({77002: BUNDLE}, {77002: seed_profile}, embedder, refreshed_at)

    [expected] = embedder.embed_documents([profile_text(seed_profile)])
    assert movie.embedding == pytest.approx(expected, abs=1e-5)
    assert movie.embedding_model == "BAAI/bge-small-en-v1.5"
    assert movie.profile == seed_profile


@integration
@on_module_loop
async def test_atlas_app_refuses_to_start_with_another_embedding_model(
    atlas_uri: str, embedder: FastEmbedEmbedder, mood_films: list[Movie]
) -> None:
    client = connect(atlas_uri, timeout_ms=10_000)

    async def start(database: str) -> None:
        """Run the app's startup and shutdown, as uvicorn does around serving."""
        app = create_atlas_app(atlas_uri, database, embedder)
        async with app.router.lifespan_context(app):
            pass

    other_model = mood_films[0].model_copy(
        update={"id": 9601, "embedding_model": "hash-embedder-384 (fake, until feat-028)"}
    )
    no_model = mood_films[0].model_copy(update={"id": 9602, "embedding_model": None})
    for database, odd_one in (("mixed_other", other_model), ("mixed_missing", no_model)):
        await MongoCatalogue(client[database]).upsert_many([*mood_films, odd_one])
        with pytest.raises(MixedEmbeddingModelsError, match="uv run poe seed"):
            await start(database)

    # One model starts. A film without a vector can't be mixed in, so it doesn't count.
    no_vector = mood_films[0].model_copy(
        update={"id": 9603, "embedding": [], "embedding_model": None}
    )
    await MongoCatalogue(client["one_model"]).upsert_many([*mood_films, no_vector])
    await start("one_model")
    await start("empty")  # no films at all
    await client.close()
