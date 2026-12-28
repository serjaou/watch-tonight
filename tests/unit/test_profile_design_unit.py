"""Unit tests for feat-019 domain profiling, `PydanticAIMovieProfiler`, and `evals/profile`."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from evals.profile.runner import compute_prompt_sha256, run_profile_eval
from evals.profile.schema import (
    ExpectedProfile,
    ExpectedTone,
    ExpectedWarnings,
    ProfileSample,
    SampleMovie,
    check_sample_coverage,
    find_forbidden_keys,
    load_profile_sample,
)
from evals.profile.scorer import ProfileExecution, compare_profile_reports, score_profiles
from pydantic import SecretStr
from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.usage import RequestUsage
from tests.unit.builders import movie as make_movie

from watch_tonight.domain.errors import LanguageModelError
from watch_tonight.domain.movie import Profile
from watch_tonight.domain.output_checks import (
    MAX_PROFILE_SUMMARY_LENGTH,
    check_profile,
    normalize_profile,
)
from watch_tonight.domain.ports import GeneratedProfile, Usage
from watch_tonight.domain.profiling import (
    PROFILE_PROMPT_VERSION,
    ProfileInput,
    canonical_profile_input,
    compute_profile_source_hash,
)
from watch_tonight.infra.llm import (
    DEFAULT_MODEL_NAME,
    PROFILE_INSTRUCTIONS,
    MissingApiKeyError,
    PydanticAIMovieProfiler,
    create_openai_movie_profiler,
    format_profile_prompt,
)
from watch_tonight.infra.settings import Settings
from watch_tonight.infra.tmdb_mapping import profile_input_from_bundle


def _sample_input(**overrides: Any) -> ProfileInput:
    base: dict[str, Any] = {
        "tmdb_id": 603,
        "title": "The Matrix",
        "year": 1999,
        "runtime": 136,
        "original_language": "en",
        "genres": ["Action", "Science Fiction"],
        "tagline": "Free your mind.",
        "overview": "A hacker learns reality is simulated.",
        "keywords": ["simulated reality", "aftercreditsstinger", "martial arts"],
        "directors": ["Lana Wachowski", "Lilly Wachowski"],
        "cast": ["Keanu Reeves", "Laurence Fishburne"],
        "certification_us": "R",
        "certification_es": "18",
    }
    return ProfileInput.model_validate({**base, **overrides})


def _valid_profile(**overrides: Any) -> Profile:
    base: dict[str, Any] = {
        "tone": ["dark", "tense"],
        "pacing": "fast",
        "intensity": 4,
        "viewing_effort": "engaging",
        "ending_feel": "tense_cathartic",
        "humor_style": "none",
        "content_warnings": ["violence"],
        "themes": ["simulated reality", "rebellion"],
        "summary": "Sleek, adrenaline-charged sci-fi action with moody cyberpunk atmosphere.",
    }
    return Profile.model_validate({**base, **overrides})


def test_canonical_profile_input_and_source_hash_stability() -> None:
    inp1 = _sample_input(
        title="  The   Matrix  ",
        keywords=[
            "simulated reality",
            "aftercreditsstinger",
            "duringcreditsstinger",
            "martial arts",
        ],
        certification_es="NR",
    )
    inp2 = _sample_input(
        title="The Matrix",
        keywords=["simulated reality", "martial arts"],
        certification_es=None,
    )
    assert canonical_profile_input(inp1) == canonical_profile_input(inp2)
    h1 = compute_profile_source_hash(inp1)
    h2 = compute_profile_source_hash(inp2)
    assert h1 == h2
    assert len(h1) == 64

    # Changing a meaningful enrichment field changes the hash.
    inp3 = _sample_input(overview="Different overview text.")
    assert compute_profile_source_hash(inp3) != h1

    # Non-profile fields on Movie (streamable, popularity) do not affect ProfileInput.from_movie.
    m1 = make_movie(1, streamable=["ES:8"]).model_copy(update={"tmdb_popularity": 10.0})
    m2 = make_movie(1, streamable=["US:337"]).model_copy(update={"tmdb_popularity": 999.0})
    assert compute_profile_source_hash(ProfileInput.from_movie(m1)) == compute_profile_source_hash(
        ProfileInput.from_movie(m2)
    )


def test_profile_input_from_bundle_extracts_certifications_and_drops_stingers() -> None:
    bundle = {
        "id": 42,
        "title": "Midnight Tea",
        "release_date": "2020-05-01",
        "runtime": 95,
        "original_language": "en",
        "genres": [{"name": "Comedy"}],
        "tagline": "Warm cups.",
        "overview": "A cozy café story.",
        "keywords": {
            "keywords": [
                {"name": "cafe"},
                {"name": "aftercreditsstinger"},
                {"name": "friendship"},
            ]
        },
        "credits": {
            "crew": [{"job": "Director", "name": "Jane Doe"}],
            "cast": [{"order": 1, "name": "Actor B"}, {"order": 0, "name": "Actor A"}],
        },
        "release_dates": {
            "results": [
                {"iso_3166_1": "US", "release_dates": [{"certification": "PG"}]},
                {"iso_3166_1": "ES", "release_dates": [{"certification": "A"}]},
            ]
        },
    }
    inp = profile_input_from_bundle(bundle)
    assert inp.tmdb_id == 42
    assert inp.year == 2020
    assert inp.keywords == ["cafe", "friendship"]
    assert inp.cast == ["Actor A", "Actor B"]
    assert inp.certification_us == "PG"
    assert inp.certification_es == "A"
    prompt = format_profile_prompt(inp)
    assert "stinger" not in prompt
    assert "US=PG, ES=A" in prompt


def test_normalize_and_check_profile() -> None:
    raw = _valid_profile(
        tone=["dark", "dark", "tense", "gritty", "exciting"],
        content_warnings=["violence", "violence"],
        themes=[" Identity ", "identity", " ", "control", "fate", "rebellion", "truth", "extra"],
        summary="  Sleek   action.\nFull of tension.  ",
    )
    cleaned = normalize_profile(raw)
    assert cleaned.tone == ["dark", "tense", "gritty"]
    assert cleaned.content_warnings == ["violence"]
    assert cleaned.themes == ["Identity", "control", "fate", "rebellion", "truth"]
    assert cleaned.summary == "Sleek action. Full of tension."
    assert check_profile(cleaned) == []

    bad = _valid_profile(tone=[], themes=["   "], summary="x" * (MAX_PROFILE_SUMMARY_LENGTH + 1))
    errors = check_profile(bad)
    assert len(errors) == 3
    assert any("tone" in e for e in errors)
    assert any("themes" in e for e in errors)
    assert any("400" in e for e in errors)


def test_create_openai_movie_profiler_requires_api_key_and_wires_settings() -> None:
    for raw_key in (None, SecretStr("   ")):
        settings = Settings(_env_file=None, openai_api_key=raw_key)  # type: ignore[call-arg]
        with pytest.raises(MissingApiKeyError, match="OPENAI_API_KEY"):
            create_openai_movie_profiler(settings)


async def test_create_openai_movie_profiler_closes_cleanly() -> None:
    settings = Settings(_env_file=None, openai_api_key=SecretStr("sk-test-only"))  # type: ignore[call-arg]
    profiler = create_openai_movie_profiler(settings)
    try:
        assert profiler.model_name == DEFAULT_MODEL_NAME
        assert profiler.prompt_version == PROFILE_PROMPT_VERSION
        assert isinstance(profiler._model, OpenAIChatModel)  # pyright: ignore[reportPrivateUsage]
    finally:
        await profiler.aclose()


async def test_movie_profiler_retries_on_validation_error_and_preserves_usage_on_failure() -> None:
    calls = 0

    def bad_then_good(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        nonlocal calls
        calls += 1
        payload = _valid_profile().model_dump(mode="json")
        if calls == 1:
            payload["summary"] = "x" * 450
        return ModelResponse(
            parts=[TextPart(json.dumps(payload))],
            usage=RequestUsage(input_tokens=200, output_tokens=60),
        )

    profiler = PydanticAIMovieProfiler(FunctionModel(bad_then_good))
    inp = _sample_input()
    result = await profiler.profile(inp)
    assert calls == 2
    assert result.usage.retries == 1
    assert result.usage.input_tokens == 400
    assert result.prompt_version == PROFILE_PROMPT_VERSION
    assert result.source_hash == compute_profile_source_hash(inp)

    def always_bad(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        payload = _valid_profile(tone=[]).model_dump(mode="json")
        return ModelResponse(
            parts=[TextPart(json.dumps(payload))],
            usage=RequestUsage(input_tokens=150, output_tokens=30),
        )

    bad_profiler = PydanticAIMovieProfiler(FunctionModel(always_bad))
    with pytest.raises(LanguageModelError) as exc_info:
        await bad_profiler.profile(inp)
    assert exc_info.value.usage.retries == 1
    assert exc_info.value.usage.input_tokens == 300


def test_find_forbidden_keys_and_sample_validation(tmp_path: Path) -> None:
    assert find_forbidden_keys({"movies": [{"id": 1, "overview": "spoiler"}]}) == [
        "$.movies[0].overview"
    ]
    sample_path = Path("evals/profile/sample.json")
    sample = load_profile_sample(sample_path)
    assert check_sample_coverage(sample) == []

    bad_file = tmp_path / "bad.json"
    bad_file.write_text('{"schema_version": 1, "movies": [{"overview": "nope"}]}', encoding="utf-8")
    with pytest.raises(ValueError, match="forbidden"):
        load_profile_sample(bad_file)


async def test_scorer_runner_and_comparison_unit() -> None:
    movies = [
        SampleMovie(
            id=1,
            title="Cozy Bear",
            year=2018,
            original_language="en",
            tags=["kids_fallback"],
            expected=ExpectedProfile(
                intensity=[1],
                viewing_effort=["comfort_background", "easy"],
                pacing=["slow", "medium"],
                ending_feel=["warm_resolved"],
                humor_style=["warm_gentle"],
                tone=ExpectedTone(any_of=["cozy", "heartwarming"], forbidden=["scary"]),
                content_warnings=ExpectedWarnings(required=[], optional=[]),
                kids_safe_if_uncertified=True,
            ),
        ),
        SampleMovie(
            id=2,
            title="Dark House",
            year=2020,
            original_language="en",
            tags=["horror"],
            expected=ExpectedProfile(
                intensity=[5],
                viewing_effort=["demanding"],
                pacing=["slow"],
                ending_feel=["bleak_or_ambiguous"],
                humor_style=["none"],
                tone=ExpectedTone(any_of=["scary", "dark"], forbidden=["cozy"]),
                content_warnings=ExpectedWarnings(required=["horror_scares"], optional=["gore"]),
                kids_safe_if_uncertified=False,
            ),
        ),
    ]
    sample = ProfileSample(movies=movies)
    inputs = {1: _sample_input(tmdb_id=1), 2: _sample_input(tmdb_id=2)}

    class _FakeProfiler:
        async def profile(self, movie_input: ProfileInput) -> GeneratedProfile:
            if movie_input.tmdb_id == 1:
                return GeneratedProfile(
                    profile=_valid_profile(
                        tone=["cozy"],
                        pacing="slow",
                        intensity=1,
                        viewing_effort="comfort_background",
                        ending_feel="warm_resolved",
                        humor_style="warm_gentle",
                        content_warnings=[],
                        themes=["kindness"],
                        summary="Gentle, warm atmosphere with quiet charm.",
                    ),
                    usage=Usage(input_tokens=100, output_tokens=40, cost_usd=0.00003, retries=0),
                    prompt_version="p1",
                    model="fake",
                    source_hash="a" * 64,
                )
            # Mis-profiles horror movie as gentle -> triggers kids_safety_fn!
            return GeneratedProfile(
                profile=_valid_profile(
                    tone=["cozy"],
                    pacing="medium",
                    intensity=2,
                    viewing_effort="easy",
                    ending_feel="warm_resolved",
                    humor_style="none",
                    content_warnings=[],
                    themes=["mystery"],
                    summary="A quiet film you will enjoy tonight.",
                ),
                usage=Usage(input_tokens=100, output_tokens=40, cost_usd=0.00003, retries=0),
                prompt_version="p1",
                model="fake",
                source_hash="b" * 64,
            )

    sha = compute_prompt_sha256(PROFILE_INSTRUCTIONS)
    report, details = await run_profile_eval(
        sample,
        inputs,
        _FakeProfiler(),
        model_name="fake",
        prompt_version="p1",
        prompt_sha256=sha,
    )
    assert len(details) == 2
    assert report.total_movies == 2
    assert report.kids_safety_fn_count == 1
    assert report.summary_check_pass_rate == 0.5  # movie 2 says "you" and "tonight"
    assert report.all_structured_match_rate == 0.5

    better = score_profiles(
        movies,
        [
            ProfileExecution(movie_id=1, profile=details[0].predicted),
            ProfileExecution(
                movie_id=2,
                profile=_valid_profile(
                    tone=["scary", "dark"],
                    pacing="slow",
                    intensity=5,
                    viewing_effort="demanding",
                    ending_feel="bleak_or_ambiguous",
                    humor_style="none",
                    content_warnings=["horror_scares", "gore"],
                    themes=["grief"],
                    summary="Relentless dread with oppressive atmosphere.",
                ),
            ),
        ],
        model_name="fake",
        prompt_version="p1",
        prompt_sha256=sha,
        run_at_utc="2026-12-28T00:00:00Z",
    )
    diff = compare_profile_reports(report, better)
    assert diff.improved_movie_ids == [2]
    assert diff.regressed_movie_ids == []
    assert diff.kids_safety_fn_count_delta == -1

    # Verify themes_ok rejects empty, blank-entry, and >5 theme lists.
    bad_themes_report = score_profiles(
        [movies[0]],
        [ProfileExecution(movie_id=1, profile=_valid_profile(themes=[]))],
        model_name="fake",
        prompt_version="p1",
        prompt_sha256=sha,
        run_at_utc="2026-12-28T00:00:00Z",
    )
    assert bad_themes_report.themes_check_pass_rate == 0.0
    blank_themes_report = score_profiles(
        [movies[0]],
        [ProfileExecution(movie_id=1, profile=_valid_profile(themes=["warmth", "   "]))],
        model_name="fake",
        prompt_version="p1",
        prompt_sha256=sha,
        run_at_utc="2026-12-28T00:00:00Z",
    )
    assert blank_themes_report.themes_check_pass_rate == 0.0
    too_many_themes_report = score_profiles(
        [movies[0]],
        [
            ProfileExecution(
                movie_id=1,
                profile=_valid_profile(themes=["a", "b", "c", "d", "e", "f"]),
            )
        ],
        model_name="fake",
        prompt_version="p1",
        prompt_sha256=sha,
        run_at_utc="2026-12-28T00:00:00Z",
    )
    assert too_many_themes_report.themes_check_pass_rate == 0.0

    # Verify ExpectedProfile rejects contradictory kids_safe_if_uncertified=False.
    with pytest.raises(ValueError, match="kids_safe_if_uncertified=False contradicts"):
        ExpectedProfile(
            intensity=[2, 3],
            viewing_effort=["easy"],
            pacing=["medium"],
            ending_feel=["warm_resolved"],
            humor_style=["witty_dry"],
            tone=ExpectedTone(any_of=["light"]),
            content_warnings=ExpectedWarnings(required=[]),
            kids_safe_if_uncertified=False,
        )
