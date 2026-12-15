"""Unit tests for the Pydantic AI `LanguageModel` adapter (`infra/llm.py`)."""

from __future__ import annotations

import json
import logging
from collections.abc import Sequence
from typing import Any

import pytest
from pydantic import SecretStr
from pydantic_ai import RunUsage
from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.models.test import TestModel
from pydantic_ai.profiles import ModelProfile
from pydantic_ai.usage import RequestUsage
from tests.unit.builders import intent as make_intent
from tests.unit.builders import movie as make_movie

from watch_tonight.application.search_movies import SearchMovies
from watch_tonight.domain.errors import LanguageModelError, ServiceUnavailableError
from watch_tonight.domain.intent import QueryIntent
from watch_tonight.domain.movie import Candidate
from watch_tonight.domain.ports import Pitches, Understanding, Usage
from watch_tonight.domain.search import SearchRequest
from watch_tonight.infra.fakes import HashEmbedder
from watch_tonight.infra.llm import (
    DEFAULT_MODEL_NAME,
    MissingApiKeyError,
    PydanticAILanguageModel,
    create_openai_language_model,
    estimate_cost_usd,
    format_pick_and_pitch_prompt,
)
from watch_tonight.infra.memory import InMemoryCatalogue
from watch_tonight.infra.settings import Settings


def _candidate(movie_id: int, **movie_changes: Any) -> Candidate:
    movie = make_movie(movie_id).model_copy(update=movie_changes)
    return Candidate(movie=movie, score=0.9)


def test_estimate_cost_usd_accounts_for_cached_input_and_unknown_model() -> None:
    usage = RunUsage(input_tokens=1_000, cache_read_tokens=400, output_tokens=200)
    # 600 uncached @ $0.10/1M + 400 cached @ $0.01/1M + 200 output @ $0.50/1M
    expected = round((600 * 0.10 + 400 * 0.01 + 200 * 0.50) / 1_000_000, 8)
    assert estimate_cost_usd(usage, DEFAULT_MODEL_NAME) == pytest.approx(expected)
    assert estimate_cost_usd(usage, "unknown-model-id") == 0.0


def test_format_pick_and_pitch_prompt_drops_stingers_and_truncates_overview() -> None:
    long_overview = "A" * 600
    candidate = _candidate(
        42,
        title="Midnight Express",
        genres=["Drama", "Thriller"],
        keywords=["escape", "duringcreditsstinger", "aftercreditsstinger", "prison"],
        overview=long_overview,
    )
    prompt = format_pick_and_pitch_prompt(
        make_intent(semantic_description="Tense escape."), [candidate]
    )

    assert "movie_id=42" in prompt
    assert "stinger" not in prompt
    assert "escape, prison" in prompt
    assert "A" * 448 not in prompt
    assert "..." in prompt


def test_create_openai_language_model_requires_api_key() -> None:
    for raw_key in (None, SecretStr("   ")):
        settings = Settings(_env_file=None, openai_api_key=raw_key)  # type: ignore[call-arg]
        with pytest.raises(MissingApiKeyError, match="OPENAI_API_KEY"):
            create_openai_language_model(settings)


async def test_create_openai_language_model_wires_chat_model_and_closes_cleanly() -> None:
    settings = Settings(_env_file=None, openai_api_key=SecretStr("sk-test-only"))  # type: ignore[call-arg]
    adapter = create_openai_language_model(settings)
    try:
        assert adapter.model_name == DEFAULT_MODEL_NAME
        assert isinstance(adapter._model, OpenAIChatModel)  # pyright: ignore[reportPrivateUsage]
        assert adapter._model_settings is not None  # pyright: ignore[reportPrivateUsage]
        assert adapter._model_settings.get("openai_reasoning_effort") == "none"  # pyright: ignore[reportPrivateUsage]
    finally:
        await adapter.aclose()


async def test_pick_and_pitch_returns_empty_without_calling_model_when_no_candidates() -> None:
    called = False

    def fail_if_called(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        nonlocal called
        called = True
        raise AssertionError("model must not be called for empty candidates")

    adapter = PydanticAILanguageModel(FunctionModel(fail_if_called))
    result = await adapter.pick_and_pitch(make_intent(), [])

    assert not called
    assert result.picks == []
    assert result.usage == Usage()


async def test_step_2_pydantic_schema_error_retries_once_and_accumulates_usage() -> None:
    calls = 0

    def bad_years_then_valid(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        nonlocal calls
        calls += 1
        payload = make_intent(semantic_description="A classic heist.").model_dump(mode="json")
        if calls == 1:
            payload["year_min"] = 2020
            payload["year_max"] = 2010
        else:
            payload["year_min"] = 2010
            payload["year_max"] = 2020
        return ModelResponse(
            parts=[TextPart(json.dumps(payload))],
            usage=RequestUsage(input_tokens=150, output_tokens=40),
        )

    adapter = PydanticAILanguageModel(FunctionModel(bad_years_then_valid))
    understanding = await adapter.understand("a heist from the 2010s")

    assert calls == 2
    assert understanding.intent.year_min == 2010
    assert understanding.intent.year_max == 2020
    assert understanding.usage.retries == 1
    assert understanding.usage.input_tokens == 300
    assert understanding.usage.output_tokens == 80


async def test_search_movies_step2_final_guard_failure_logging_and_skipped_step5_retries(
    caplog: pytest.LogCaptureFixture,
) -> None:
    class _StubLlm:
        def __init__(self, *, blank_intent: bool = False, fail_with_usage: bool = False) -> None:
            self._blank_intent = blank_intent
            self._fail_with_usage = fail_with_usage

        async def understand(self, text: str) -> Understanding:
            if self._fail_with_usage:
                raise LanguageModelError(
                    "invalid twice",
                    usage=Usage(input_tokens=210, output_tokens=55, cost_usd=0.000049, retries=1),
                )
            desc = "   " if self._blank_intent else "A quiet drama."
            return Understanding(intent=make_intent(semantic_description=desc), usage=Usage())

        async def pick_and_pitch(
            self, intent: QueryIntent, candidates: Sequence[Candidate]
        ) -> Pitches:
            raise AssertionError("step 5 must be skipped when 0 candidates match")

    empty_catalogue = InMemoryCatalogue([])
    request = SearchRequest(text="something gentle", country="ES", providers=[8])

    # (a) Final guard rejects blank semantic_description returned without raising.
    use_case_blank = SearchMovies(
        _StubLlm(blank_intent=True), HashEmbedder(), empty_catalogue, empty_catalogue
    )
    with pytest.raises(ServiceUnavailableError) as blank_exc:
        await use_case_blank.execute(request)
    assert blank_exc.value.stage == "understand"

    # (b) Step-2 LanguageModelError logs spent usage before raising ServiceUnavailableError.
    use_case_fail = SearchMovies(
        _StubLlm(fail_with_usage=True), HashEmbedder(), empty_catalogue, empty_catalogue
    )
    with caplog.at_level(logging.ERROR), pytest.raises(ServiceUnavailableError) as fail_exc:
        await use_case_fail.execute(request)
    assert fail_exc.value.stage == "understand"
    assert any(
        "tokens=210/55" in rec.message and "retries=1" in rec.message for rec in caplog.records
    )

    # (c) When 0 candidates match, step 5 is skipped and trace.retries omits pick_and_pitch.
    use_case_empty = SearchMovies(_StubLlm(), HashEmbedder(), empty_catalogue, empty_catalogue)
    response = await use_case_empty.execute(request)
    assert response.state == "partial"
    assert response.results == []
    assert response.trace.retries == {"understand": 0}


async def test_test_model_with_custom_output_satisfies_understand_port() -> None:
    payload = make_intent(semantic_description="Warm comedy.").model_dump(mode="json")
    model = TestModel(
        custom_output_text=json.dumps(payload),
        profile=ModelProfile(supports_json_schema_output=True),
    )
    adapter = PydanticAILanguageModel(model)

    understanding = await adapter.understand("something light")

    assert understanding.intent.semantic_description == "Warm comedy."
    assert understanding.usage.retries == 0


async def test_adapter_wraps_api_error_in_language_model_error_with_usage() -> None:
    def boom(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        raise RuntimeError("upstream 503")

    adapter = PydanticAILanguageModel(FunctionModel(boom))

    with pytest.raises(LanguageModelError) as exc_info:
        await adapter.understand("anything")

    assert exc_info.value.usage.input_tokens == 0
    assert exc_info.value.usage.retries == 0


async def test_double_validation_failure_preserves_usage_from_both_attempts() -> None:
    def always_bad(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        payload = {"picks": [{"movie_id": 999, "pitch": "Invented film."}]}
        return ModelResponse(
            parts=[TextPart(json.dumps(payload))],
            usage=RequestUsage(input_tokens=300, output_tokens=50),
        )

    adapter = PydanticAILanguageModel(FunctionModel(always_bad))

    with pytest.raises(LanguageModelError) as exc_info:
        await adapter.pick_and_pitch(make_intent(), [_candidate(1)])

    usage = exc_info.value.usage
    assert usage.input_tokens == 600
    assert usage.output_tokens == 100
    assert usage.retries == 1
    assert usage.cost_usd == pytest.approx(round((600 * 0.10 + 100 * 0.50) / 1_000_000, 8))
