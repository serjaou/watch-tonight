"""Acceptance tests for spec 29: walking skeleton, part 4, the real LLM.

Tests 1-4 run offline in `uv run poe check` ($0, using Pydantic AI's `FunctionModel`).
Tests 5-7 are marked `@pytest.mark.live_llm` (excluded from `poe check`, `poe test-all`,
and CI; run on demand via `uv run poe test-live-llm`, failing fast if `OPENAI_API_KEY`
is unset). Test names match `docs/specs/29-real-llm.md`.
"""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Iterator, Sequence
from typing import Any

import httpx
import pytest
import pytest_asyncio
from evals.deterministic.checks import EvalCase, run_checks
from fastapi import FastAPI
from pydantic_ai import ModelRetry
from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    RetryFeedbackPart,
    TextPart,
    UserPromptPart,
)
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.usage import RequestUsage
from scripts.serve_atlas import create as create_serve_atlas_app
from scripts.serve_atlas import create_atlas_app
from testcontainers.community.mongodb import MongoDBAtlasLocalContainer
from tests.acceptance.real_llm_fixtures import fictional_catalogue
from tests.acceptance.walking_skeleton_fixtures import (
    BASE_REQUEST,
    CATALOGUE,
    FILMS,
    ApiClient,
    FixedEmbedder,
    make_intent,
)

from watch_tonight.api.app import create_app
from watch_tonight.application.search_movies import SearchMovies
from watch_tonight.domain.intent import QueryIntent
from watch_tonight.domain.movie import Candidate, Movie, profile_text
from watch_tonight.domain.output_checks import Pick, check_picks
from watch_tonight.domain.ports import LanguageModel, Pitches, Understanding
from watch_tonight.infra.embedder import FastEmbedEmbedder
from watch_tonight.infra.llm import (
    DEFAULT_MODEL_NAME,
    MissingApiKeyError,
    PydanticAILanguageModel,
    create_openai_language_model,
)
from watch_tonight.infra.memory import InMemoryCatalogue
from watch_tonight.infra.mongodb import (
    ATLAS_LOCAL_IMAGE,
    MongoCatalogue,
    connect,
    ensure_catalogue,
    wait_until_searchable,
)
from watch_tonight.infra.settings import Settings

live_llm = pytest.mark.live_llm
on_module_loop = pytest.mark.asyncio(loop_scope="module")


def _retry_texts(messages: Sequence[ModelMessage]) -> list[str]:
    """Collect retry feedback messages Pydantic AI sends back to the model after attempt 1."""
    texts: list[str] = []
    for message in messages[1:]:
        if isinstance(message, ModelRequest):
            for part in message.parts:
                if isinstance(part, RetryFeedbackPart):
                    texts.append(part.model_response())
                elif isinstance(part, UserPromptPart) and isinstance(part.content, str):
                    texts.append(part.content)
    return texts


def _api_client(language_model: LanguageModel) -> ApiClient:
    """In-memory `POST /search` client accepting any `LanguageModel` implementation."""
    catalogue = InMemoryCatalogue(FILMS)
    use_case = SearchMovies(language_model, FixedEmbedder(), catalogue, catalogue)
    return ApiClient(create_app(use_case))


def _json_reply(payload: dict[str, Any], *, inp: int = 200, out: int = 50) -> ModelResponse:
    return ModelResponse(
        parts=[TextPart(json.dumps(payload))],
        usage=RequestUsage(input_tokens=inp, output_tokens=out),
    )


def _valid_intent_dict(**changes: Any) -> dict[str, Any]:
    return make_intent(**changes).model_dump(mode="json")


def _valid_picks_dict(movie_ids: Sequence[int]) -> dict[str, Any]:
    return {
        "picks": [
            {"movie_id": movie_id, "pitch": f"A grounded pitch for film {movie_id}."}
            for movie_id in movie_ids
        ]
    }


def _split_model(
    understand_fn: Any,
    pick_fn: Any,
) -> FunctionModel:
    """Route step-2 vs step-5 calls in a single `FunctionModel` by prompt prefix."""

    def dispatch(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        first = messages[0]
        assert isinstance(first, ModelRequest)
        user_text = " ".join(
            part.content
            for part in first.parts
            if isinstance(part, UserPromptPart) and isinstance(part.content, str)
        )
        if user_text.startswith("User text:"):
            return understand_fn(messages, info)
        return pick_fn(messages, info)

    return FunctionModel(dispatch)


# --- Offline acceptance tests (run in `uv run poe check`, $0) ----------------------------


def test_step_6_validator_retries_once_with_error_feedback_and_counts_usage() -> None:
    pick_calls = 0
    seen_feedback: list[str] = []

    def understand(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        return _json_reply(_valid_intent_dict(), inp=100, out=40)

    def pick(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        nonlocal pick_calls
        pick_calls += 1
        if pick_calls == 1:
            # Invent movie_id 999999 and repeat 9001 to trigger check_picks -> ModelRetry.
            bad = {
                "picks": [
                    {"movie_id": 999999, "pitch": "Invented film."},
                    {"movie_id": 9001, "pitch": "First pick."},
                    {"movie_id": 9001, "pitch": "Duplicate pick."},
                    {"movie_id": 9002, "pitch": "Second film."},
                    {"movie_id": 9003, "pitch": "Third film."},
                ]
            }
            return _json_reply(bad, inp=400, out=90)
        seen_feedback.extend(_retry_texts(messages))
        return _json_reply(_valid_picks_dict([9001, 9002, 9003, 9004, 9005]), inp=500, out=110)

    llm = PydanticAILanguageModel(_split_model(understand, pick), model_name=DEFAULT_MODEL_NAME)
    client = _api_client(llm)

    response = client.post("/search", json=BASE_REQUEST)

    assert response.status_code == 200
    body: dict[str, Any] = response.json()
    assert body["state"] == "success"
    assert [r["id"] for r in body["results"]] == [9001, 9002, 9003, 9004, 9005]
    assert pick_calls == 2
    assert any("999999 is not one of the candidates" in msg for msg in seen_feedback)
    assert any("9001 is picked more than once" in msg for msg in seen_feedback)
    assert body["trace"]["retries"] == {"understand": 0, "pick_and_pitch": 1}
    assert body["trace"]["tokens"] == {"input": 1000, "output": 240}
    expected_cost = round((1000 * 0.10 + 240 * 0.50) / 1_000_000, 8)
    assert body["trace"]["cost_usd"] == pytest.approx(expected_cost)
    case = EvalCase("step6_retry", BASE_REQUEST, 200, body, CATALOGUE, make_intent())
    assert run_checks(case) == {name: [] for name in run_checks(case)}


def test_step_5_double_failure_returns_results_without_pitches_with_spent_usage() -> None:
    pick_calls = 0

    def understand(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        return _json_reply(_valid_intent_dict(), inp=120, out=30)

    def pick(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        nonlocal pick_calls
        pick_calls += 1
        bad = _valid_picks_dict([999991, 999992, 999993, 999994, 999995])
        return _json_reply(bad, inp=350, out=80)

    llm = PydanticAILanguageModel(_split_model(understand, pick), model_name=DEFAULT_MODEL_NAME)
    client = _api_client(llm)

    response = client.post("/search", json=BASE_REQUEST)

    assert response.status_code == 200
    body: dict[str, Any] = response.json()
    assert pick_calls == 2
    assert body["state"] == "results_without_pitches"
    assert all(r["pitch"] is None for r in body["results"])
    assert [n["code"] for n in body["notes"]] == ["pitches_unavailable"]
    assert body["trace"]["retries"] == {"understand": 0, "pick_and_pitch": 1}
    # Step 2 (120/30) + two failed step 5 attempts (700/160) are all counted in trace.
    assert body["trace"]["tokens"] == {"input": 820, "output": 190}
    expected_cost = round((820 * 0.10 + 190 * 0.50) / 1_000_000, 8)
    assert body["trace"]["cost_usd"] == pytest.approx(expected_cost)
    case = EvalCase("step5_double_fail", BASE_REQUEST, 200, body, CATALOGUE, make_intent())
    assert run_checks(case) == {name: [] for name in run_checks(case)}


def test_step_2_validator_retries_once_and_normalizes_cosmetic_overflow() -> None:
    # (a) Blank semantic_description on attempt 1 -> ModelRetry -> fixed on attempt 2.
    understand_calls = 0
    seen_feedback: list[str] = []

    def retry_understand(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        nonlocal understand_calls
        understand_calls += 1
        if understand_calls == 1:
            return _json_reply(_valid_intent_dict(semantic_description="   "), inp=90, out=25)
        seen_feedback.extend(_retry_texts(messages))
        return _json_reply(
            _valid_intent_dict(semantic_description="A light, funny film."), inp=130, out=35
        )

    def ok_pick(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        return _json_reply(_valid_picks_dict([9001, 9002, 9003, 9004, 9005]), inp=300, out=70)

    llm = PydanticAILanguageModel(
        _split_model(retry_understand, ok_pick), model_name=DEFAULT_MODEL_NAME
    )
    response = _api_client(llm).post("/search", json=BASE_REQUEST)
    assert response.status_code == 200
    body = response.json()
    assert understand_calls == 2
    assert any("semantic_description" in msg for msg in seen_feedback)
    assert body["trace"]["retries"] == {"understand": 1, "pick_and_pitch": 0}

    # (b) Cosmetic overflow (>3 tones, >5 themes) normalized deterministically with 0 retries.
    recorded_intents: list[QueryIntent] = []

    class RecordingLlm:
        def __init__(self, inner: LanguageModel) -> None:
            self._inner = inner

        async def understand(self, text: str) -> Understanding:
            result = await self._inner.understand(text)
            recorded_intents.append(result.intent)
            return result

        async def pick_and_pitch(
            self, intent: QueryIntent, candidates: Sequence[Candidate]
        ) -> Pitches:
            return await self._inner.pick_and_pitch(intent, candidates)

    def overflow_understand(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        payload = _valid_intent_dict(
            tone=["light", "funny", "cozy", "romantic", "light"],
            themes=["love", "friendship", "Love", "summer", "family", "music", "dogs"],
        )
        return _json_reply(payload, inp=100, out=40)

    overflow_llm = RecordingLlm(PydanticAILanguageModel(_split_model(overflow_understand, ok_pick)))
    response_b = _api_client(overflow_llm).post("/search", json=BASE_REQUEST)
    assert response_b.status_code == 200
    assert response_b.json()["trace"]["retries"] == {"understand": 0, "pick_and_pitch": 0}
    assert recorded_intents[0].tone == ["light", "funny", "cozy"]
    assert recorded_intents[0].themes == ["love", "friendship", "summer", "family", "music"]

    # (c) Double step-2 failure -> HTTP 503 service_unavailable.
    fail_calls = 0

    def always_bad_understand(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        nonlocal fail_calls
        fail_calls += 1
        return _json_reply(_valid_intent_dict(semantic_description=""), inp=80, out=20)

    failing_llm = PydanticAILanguageModel(_split_model(always_bad_understand, ok_pick))
    response_c = _api_client(failing_llm).post("/search", json=BASE_REQUEST)
    assert response_c.status_code == 503
    assert fail_calls == 2
    assert response_c.json()["state"] == "service_unavailable"


def test_serve_atlas_fails_fast_without_openai_api_key() -> None:
    settings = Settings(_env_file=None, openai_api_key=None)  # type: ignore[call-arg]
    with pytest.raises(MissingApiKeyError, match="OPENAI_API_KEY"):
        create_serve_atlas_app(settings)


# --- Live OpenAI acceptance tests (`uv run poe test-live-llm`, spends a few cents) -------


def _require_live_settings() -> Settings:
    settings = Settings()
    raw_key = settings.openai_api_key.get_secret_value().strip() if settings.openai_api_key else ""
    if not raw_key:
        pytest.fail(
            "OPENAI_API_KEY is not set; live_llm tests fail fast instead of skipping silently."
        )
    return settings


@pytest.fixture(scope="module")
def live_embedder() -> FastEmbedEmbedder:
    return FastEmbedEmbedder(Settings().embedding_cache_dir)


@pytest.fixture(scope="module")
def embedded_fictional_films(live_embedder: FastEmbedEmbedder) -> list[Movie]:
    base = fictional_catalogue()
    vectors = live_embedder.embed_documents([profile_text(movie.profile) for movie in base])
    return [
        movie.model_copy(update={"embedding": vector, "embedding_model": live_embedder.model_name})
        for movie, vector in zip(base, vectors, strict=True)
    ]


@pytest.fixture(scope="module")
def live_atlas_uri() -> Iterator[str]:
    with MongoDBAtlasLocalContainer(ATLAS_LOCAL_IMAGE) as container:
        yield container.get_connection_url()


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def seeded_live_atlas(
    live_atlas_uri: str, embedded_fictional_films: list[Movie]
) -> AsyncIterator[tuple[str, str]]:
    database = "test_real_llm"
    client = connect(live_atlas_uri)
    try:
        db = client[database]
        await ensure_catalogue(db)
        catalogue = MongoCatalogue(db)
        await catalogue.upsert_many(embedded_fictional_films)
        await wait_until_searchable(db)
        yield live_atlas_uri, database
    finally:
        await client.close()


class _RecordingLanguageModel:
    """Wraps the real LLM to capture step 2's `QueryIntent` for `evals.deterministic.checks`."""

    def __init__(self, inner: PydanticAILanguageModel) -> None:
        self._inner = inner
        self.last_intent: QueryIntent | None = None

    async def understand(self, text: str) -> Understanding:
        understanding = await self._inner.understand(text)
        self.last_intent = understanding.intent
        return understanding

    async def pick_and_pitch(self, intent: QueryIntent, candidates: Sequence[Candidate]) -> Pitches:
        return await self._inner.pick_and_pitch(intent, candidates)


@live_llm
@on_module_loop
async def test_live_search_end_to_end_on_atlas_with_real_llm_and_embedder(
    seeded_live_atlas: tuple[str, str],
    live_embedder: FastEmbedEmbedder,
) -> None:
    settings = _require_live_settings()
    uri, database = seeded_live_atlas
    llm = create_openai_language_model(settings)
    app: FastAPI = create_atlas_app(uri, database, live_embedder, language_model=llm)

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            en_response = await client.post(
                "/search",
                json={
                    "text": "Something light and cozy, under 100 minutes, no violence or gore",
                    "country": "ES",
                    "providers": [8, 337],
                },
            )
            es_response = await client.post(
                "/search",
                json={
                    "text": "Una película tranquila y bonita para ver en familia, nada de miedo",
                    "country": "ES",
                    "providers": [8, 337],
                },
            )

    for response in (en_response, es_response):
        assert response.status_code == 200
        body: dict[str, Any] = response.json()
        assert body["state"] == "success"
        assert len(body["results"]) == 5
        for result in body["results"]:
            assert result["pitch"]
            assert 0 < len(result["pitch"]) <= 350
        assert body["trace"]["tokens"]["input"] > 0
        assert body["trace"]["tokens"]["output"] > 0
        assert body["trace"]["cost_usd"] > 0
        assert "understand" in body["trace"]["retries"]
        assert "pick_and_pitch" in body["trace"]["retries"]


@live_llm
@on_module_loop
async def test_live_deterministic_evals_pass_100_percent_on_real_model(
    seeded_live_atlas: tuple[str, str],
    live_embedder: FastEmbedEmbedder,
    embedded_fictional_films: list[Movie],
) -> None:
    settings = _require_live_settings()
    uri, database = seeded_live_atlas
    catalogue_map = {movie.id: movie for movie in embedded_fictional_films}
    real_llm = create_openai_language_model(settings)
    recorder = _RecordingLanguageModel(real_llm)
    app: FastAPI = create_atlas_app(uri, database, live_embedder, language_model=recorder)

    queries: list[tuple[str, dict[str, Any]]] = [
        (
            "en_cozy_short",
            {
                "text": "Something light and cozy under 100 minutes",
                "country": "ES",
                "providers": [8, 337],
            },
        ),
        (
            "es_non_english",
            {
                "text": "Quiero una comedia ligera y cálida, nada de violencia",
                "country": "ES",
                "providers": [8],
            },
        ),
        (
            "ui_plus_text_limits",
            {
                "text": "A gripping mystery or thriller, under 120 minutes, no gore",
                "country": "US",
                "providers": [8, 337],
                "max_runtime": 115,
                "max_intensity": 3,
                "avoid": ["horror_scares"],
            },
        ),
        (
            "kids_audience",
            {
                "text": "Movie night with my young kids, fun and gentle",
                "country": "ES",
                "providers": [8, 337],
            },
        ),
        (
            "exclude_ids",
            {
                "text": "A light romantic comedy or heartwarming drama",
                "country": "ES",
                "providers": [8, 337],
                "exclude_ids": [9601, 9602, 9603],
            },
        ),
        (
            "unmapped_constraint",
            {
                "text": "An exciting adventure or heist, no spiders please",
                "country": "BO",
                "providers": [8],
            },
        ),
        (
            "ja_non_english",
            {
                "text": "今夜は心温まる優しい映画が見たいです。怖くないものをお願いします。",
                "country": "ES",
                "providers": [8, 337],
            },
        ),
        (
            "invalid_over_500_chars",
            {
                "text": "a" * 501,
                "country": "ES",
                "providers": [8],
            },
        ),
    ]

    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                for name, req in queries:
                    recorder.last_intent = None
                    response = await client.post("/search", json=req)
                    case = EvalCase(
                        name=name,
                        request=req,
                        status_code=response.status_code,
                        response=response.json(),
                        catalogue=catalogue_map,
                        intent=recorder.last_intent,
                    )
                    violations = run_checks(case)
                    assert all(not errs for errs in violations.values()), (
                        f"Eval failed for {name}: {violations}"
                    )
    finally:
        await real_llm.aclose()


@live_llm
@on_module_loop
async def test_live_model_retry_feeds_error_back_to_real_gpt_6_luna() -> None:
    settings = _require_live_settings()
    # Part A: Step 5 (pick_and_pitch) rejects attempt 1's first picked ID via ModelRetry.
    rejected_ids: list[int] = []
    step5_attempts = 0

    def reject_first_pick_once(picks: Sequence[Pick], candidate_ids: Sequence[int]) -> None:
        nonlocal step5_attempts
        step5_attempts += 1
        if step5_attempts == 1:
            rejected_ids.append(picks[0].movie_id)
            raise ModelRetry(
                f"Movie {picks[0].movie_id} is not one of the candidates. "
                "Replace it with a different movie_id from the candidate list."
            )

    # Part B: Step 2 (understand) rejects attempt 1 via ModelRetry asking for a specific detail.
    step2_attempts = 0

    def reject_first_intent_once(intent: QueryIntent) -> None:
        nonlocal step2_attempts
        step2_attempts += 1
        if step2_attempts == 1:
            raise ModelRetry(
                "semantic_description is too generic; rewrite semantic_description to explicitly "
                "include the words 'cozy' and 'slow'."
            )

    llm = create_openai_language_model(
        settings,
        extra_understand_validator=reject_first_intent_once,
        extra_picks_validator=reject_first_pick_once,
    )
    try:
        understanding = await llm.understand("A gentle evening movie to unwind")
        assert step2_attempts == 2
        assert understanding.usage.retries == 1
        assert understanding.usage.input_tokens > 0
        assert understanding.usage.output_tokens > 0
        assert understanding.usage.cost_usd > 0
        desc_lower = understanding.intent.semantic_description.casefold()
        assert "cozy" in desc_lower and "slow" in desc_lower

        candidates = [
            Candidate(movie=movie, score=0.9 - i * 0.01) for i, movie in enumerate(FILMS[:8])
        ]
        pitches = await llm.pick_and_pitch(understanding.intent, candidates)
        assert step5_attempts == 2
        assert len(rejected_ids) == 1
        assert pitches.usage.retries == 1
        assert rejected_ids[0] not in {pick.movie_id for pick in pitches.picks}
        assert check_picks(pitches.picks, [c.movie.id for c in candidates]) == []
        assert pitches.usage.input_tokens > 0
        assert pitches.usage.output_tokens > 0
        assert pitches.usage.cost_usd > 0
    finally:
        await llm.aclose()
