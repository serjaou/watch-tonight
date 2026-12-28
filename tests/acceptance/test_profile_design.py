"""Acceptance tests for `feat-019`: profile design and owner-rated sample.

Matches the 9 tests listed in `docs/specs/19-profile-design.md`.
Tests 1-8 run offline in `uv run poe check` ($0, no network, no Docker/Atlas); test 9 is
marked `@pytest.mark.live_llm` and runs on demand via `uv run poe test-live-llm`.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any, get_args

import pytest
from evals.profile.runner import (
    compute_prompt_sha256,
    load_profile_report,
    run_profile_eval,
    save_profile_report,
)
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
from evals.profile.scorer import (
    STRUCTURED_PROFILE_FIELDS,
    ProfileExecution,
    compare_profile_reports,
    score_profiles,
)
from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.usage import RequestUsage

from watch_tonight.domain.errors import LanguageModelError
from watch_tonight.domain.movie import Movie, Profile
from watch_tonight.domain.output_checks import (
    MAX_PROFILE_SUMMARY_LENGTH,
    check_profile,
    normalize_profile,
)
from watch_tonight.domain.ports import GeneratedProfile, Usage
from watch_tonight.domain.profiling import (
    PROFILE_PROMPT_VERSION,
    ProfileInput,
    compute_profile_source_hash,
)
from watch_tonight.domain.vocabulary import (
    CONTENT_WARNING_DEFINITIONS,
    ENDING_FEEL_DEFINITIONS,
    HUMOR_STYLE_DEFINITIONS,
    INTENSITY_DEFINITIONS,
    PACING_DEFINITIONS,
    TONE_DEFINITIONS,
    VIEWING_EFFORT_DEFINITIONS,
    ContentWarning,
    EndingFeel,
    HumorStyle,
    Intensity,
    Pacing,
    Tone,
    ViewingEffort,
)
from watch_tonight.infra.llm import (
    DEFAULT_MODEL_NAME,
    PROFILE_INSTRUCTIONS,
    UNDERSTAND_INSTRUCTIONS,
    PydanticAIMovieProfiler,
    create_openai_movie_profiler,
)
from watch_tonight.infra.settings import Settings

REPO_ROOT = Path(__file__).resolve().parents[2]
SAMPLE_PATH = REPO_ROOT / "evals" / "profile" / "sample.json"
BASELINE_PATH = REPO_ROOT / "evals" / "profile" / "baseline.json"
CLI_SCRIPT = REPO_ROOT / "scripts" / "eval_profile.py"


def _profile_input(**overrides: Any) -> ProfileInput:
    base: dict[str, Any] = {
        "tmdb_id": 9001,
        "title": "Sunlit Bakery",
        "year": 2021,
        "runtime": 94,
        "original_language": "en",
        "genres": ["Family", "Comedy"],
        "tagline": "Warm bread, warm hearts.",
        "overview": "A quiet village baker teaches her niece family recipes over a gentle summer.",
        "keywords": ["bakery", "friendship", "aftercreditsstinger"],
        "directors": ["Clara Lane"],
        "cast": ["Sam Rivers", "Maya Chen"],
        "certification_us": "G",
        "certification_es": "A",
    }
    return ProfileInput.model_validate({**base, **overrides})


def _profile(**overrides: Any) -> Profile:
    base: dict[str, Any] = {
        "tone": ["cozy", "heartwarming"],
        "pacing": "slow",
        "intensity": 1,
        "viewing_effort": "comfort_background",
        "ending_feel": "warm_resolved",
        "humor_style": "warm_gentle",
        "content_warnings": [],
        "themes": ["small-town warmth", "family mentorship"],
        "summary": (
            "A serene, unhurried slice-of-life comedy steeped in quiet charm and tenderness."
        ),
    }
    return Profile.model_validate({**base, **overrides})


def test_anchored_vocabulary_is_complete_and_shared_by_both_prompts() -> None:
    """Acceptance test 1: anchored definitions cover every enum and feed both prompts."""
    tables: list[tuple[Any, dict[Any, str]]] = [
        (ViewingEffort, dict(VIEWING_EFFORT_DEFINITIONS)),
        (Tone, dict(TONE_DEFINITIONS)),
        (Pacing, dict(PACING_DEFINITIONS)),
        (EndingFeel, dict(ENDING_FEEL_DEFINITIONS)),
        (HumorStyle, dict(HUMOR_STYLE_DEFINITIONS)),
        (ContentWarning, dict(CONTENT_WARNING_DEFINITIONS)),
        (Intensity, dict(INTENSITY_DEFINITIONS)),
    ]
    for literal_type, definition_map in tables:
        expected_keys = set(get_args(literal_type))
        assert set(definition_map.keys()) == expected_keys
        for key, desc in definition_map.items():
            assert desc.strip(), f"empty definition for {key!r}"
            # Strip trailing period so inline formatting (`desc.rstrip('.')`) matches both prompts.
            core = desc.rstrip(".")
            assert core in PROFILE_INSTRUCTIONS, f"{key!r} missing from PROFILE_INSTRUCTIONS"
            assert core in UNDERSTAND_INSTRUCTIONS, f"{key!r} missing from UNDERSTAND_INSTRUCTIONS"

    # Profile keeps the exact 9 v1 fields (no 10th `evidence` field).
    assert set(Profile.model_fields.keys()) == {
        "tone",
        "pacing",
        "intensity",
        "viewing_effort",
        "ending_feel",
        "humor_style",
        "content_warnings",
        "themes",
        "summary",
    }
    assert "evidence" not in Profile.model_fields
    assert PROFILE_PROMPT_VERSION == "p1"


def test_profile_checks_normalize_validate_and_hash_inputs_deterministically() -> None:
    """Acceptance test 2: cosmetic normalization, hard checks, and deterministic source_hash."""
    raw = _profile(
        tone=["cozy", "cozy", "heartwarming", "whimsical", "light"],
        content_warnings=["violence", "violence"],
        themes=[" Warmth ", "warmth", "", "family", "baking", "summer", "music", "extra"],
        summary="  Gentle   and\nwarm.  ",
    )
    normalized = normalize_profile(raw)
    assert normalized.tone == ["cozy", "heartwarming", "whimsical"]
    assert normalized.content_warnings == ["violence"]
    assert normalized.themes == ["Warmth", "family", "baking", "summer", "music"]
    assert normalized.summary == "Gentle and warm."
    assert check_profile(normalized) == []

    # Hard violations produce actionable error messages for ModelRetry.
    errors_empty = check_profile(_profile(tone=[], themes=[], summary="   "))
    assert len(errors_empty) == 3
    assert any("tone" in msg for msg in errors_empty)
    assert any("themes" in msg for msg in errors_empty)
    assert any("summary" in msg for msg in errors_empty)

    errors_overlong = check_profile(_profile(summary="a" * (MAX_PROFILE_SUMMARY_LENGTH + 1)))
    assert len(errors_overlong) == 1
    assert "400" in errors_overlong[0]

    errors_upper_bounds = check_profile(
        _profile(
            tone=["cozy", "heartwarming", "whimsical", "light"],
            themes=["a", "b", "c", "d", "e", "f"],
        )
    )
    assert len(errors_upper_bounds) == 2
    assert any("tone" in msg for msg in errors_upper_bounds)
    assert any("themes" in msg for msg in errors_upper_bounds)

    errors_mixed_blank = check_profile(_profile(themes=["warmth", "   "]))
    assert len(errors_mixed_blank) == 1
    assert "blank" in errors_mixed_blank[0]

    # source_hash is 64-char hex SHA-256, ignores *stinger and whitespace, changes on real edits.
    inp_a = _profile_input(
        title="  Sunlit   Bakery ",
        keywords=["bakery", "aftercreditsstinger", "friendship", "duringcreditsstinger"],
        certification_es="NR",
    )
    inp_b = _profile_input(
        title="Sunlit Bakery",
        keywords=["bakery", "friendship"],
        certification_es=None,
    )
    hash_a = compute_profile_source_hash(inp_a)
    hash_b = compute_profile_source_hash(inp_b)
    assert len(hash_a) == 64
    assert all(ch in "0123456789abcdef" for ch in hash_a)
    assert hash_a == hash_b

    inp_changed = _profile_input(overview="A storm arrives in the village bakery.")
    assert compute_profile_source_hash(inp_changed) != hash_a

    # Non-profile fields on Movie (streamable, popularity) do not affect source_hash.
    from datetime import UTC, datetime

    base_movie = Movie(
        id=1,
        title="Sunlit Bakery",
        year=2021,
        runtime=94,
        original_language="en",
        collection_id=None,
        certification_us="G",
        certification_es="A",
        poster_path="/p.jpg",
        streamable=["ES:8"],
        availability_updated_at=datetime(2026, 12, 28, tzinfo=UTC),
        profile=_profile(),
        tmdb_popularity=12.5,
    )
    changed_non_profile = base_movie.model_copy(
        update={"streamable": ["US:337", "BO:8"], "tmdb_popularity": 999.0}
    )
    assert compute_profile_source_hash(
        ProfileInput.from_movie(base_movie)
    ) == compute_profile_source_hash(ProfileInput.from_movie(changed_non_profile))


async def test_movie_profiler_retries_with_feedback_and_preserves_usage_on_failure() -> None:
    """Acceptance test 3: ModelRetry feeds back errors; double failure preserves spent Usage."""
    seen_retry_feedback = False
    attempts = 0

    def invalid_then_valid(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        nonlocal attempts, seen_retry_feedback
        attempts += 1
        if attempts == 2:
            raw_history = " ".join(str(msg) for msg in messages)
            seen_retry_feedback = "400" in raw_history
        payload = _profile(summary="x" * 450 if attempts == 1 else "Warm and gentle.").model_dump(
            mode="json"
        )
        return ModelResponse(
            parts=[TextPart(json.dumps(payload))],
            usage=RequestUsage(input_tokens=250, output_tokens=70),
        )

    inp = _profile_input()
    profiler = PydanticAIMovieProfiler(FunctionModel(invalid_then_valid))
    generated = await profiler.profile(inp)

    assert attempts == 2
    assert seen_retry_feedback
    assert generated.usage.retries == 1
    assert generated.usage.input_tokens == 500
    assert generated.usage.output_tokens == 140
    assert generated.prompt_version == "p1"
    assert generated.source_hash == compute_profile_source_hash(inp)

    def always_invalid(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        payload = _profile(tone=[]).model_dump(mode="json")
        return ModelResponse(
            parts=[TextPart(json.dumps(payload))],
            usage=RequestUsage(input_tokens=180, output_tokens=40),
        )

    failing_profiler = PydanticAIMovieProfiler(FunctionModel(always_invalid))
    with pytest.raises(LanguageModelError) as exc_info:
        await failing_profiler.profile(inp)

    assert exc_info.value.usage.retries >= 1
    assert exc_info.value.usage.input_tokens == 360
    assert exc_info.value.usage.output_tokens == 80
    assert exc_info.value.usage.cost_usd > 0.0


def test_owner_sample_is_valid_tmdb_safe_and_covers_all_buckets() -> None:
    """Acceptance test 4: evals/profile/sample.json is valid, TMDB-safe, and covers all buckets."""
    raw: object = json.loads(SAMPLE_PATH.read_text(encoding="utf-8"))
    assert find_forbidden_keys(raw) == []

    sample = load_profile_sample(SAMPLE_PATH)
    assert check_sample_coverage(sample) == []


def test_profile_scorer_grades_all_fields_tolerances_and_kids_safety() -> None:
    """Acceptance test 5: scorer hand-verified across tolerances, warnings, kids FN, summary."""
    movies = [
        SampleMovie(
            id=10,
            title="Gentle Meadow",
            year=2020,
            original_language="ja",
            tags=["kids_fallback"],
            expected=ExpectedProfile(
                intensity=[1, 2],
                viewing_effort=["comfort_background", "easy"],
                pacing=["slow", "medium"],
                ending_feel=["warm_resolved", "uplifting"],
                humor_style=["warm_gentle"],
                tone=ExpectedTone(any_of=["cozy", "whimsical"], forbidden=["scary"]),
                content_warnings=ExpectedWarnings(required=[], optional=[]),
                kids_safe_if_uncertified=True,
            ),
        ),
        SampleMovie(
            id=20,
            title="Midnight Dread",
            year=2021,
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
        SampleMovie(
            id=30,
            title="City Chase",
            year=2022,
            original_language="en",
            tags=["action"],
            expected=ExpectedProfile(
                intensity=[4],
                viewing_effort=["engaging"],
                pacing=["fast"],
                ending_feel=["tense_cathartic"],
                humor_style=["witty_dry", "none"],
                tone=ExpectedTone(any_of=["exciting", "tense"], forbidden=["cozy"]),
                content_warnings=ExpectedWarnings(required=["violence"], optional=[]),
                kids_safe_if_uncertified=False,
            ),
        ),
    ]
    executions = [
        # Movie 10: borderline acceptable match on all 7 fields, valid summary/themes.
        ProfileExecution(
            movie_id=10,
            profile=_profile(
                intensity=2,
                viewing_effort="easy",
                pacing="medium",
                ending_feel="uplifting",
                humor_style="warm_gentle",
                tone=["cozy", "heartwarming"],
                content_warnings=[],
                themes=["kindness", "nature"],
                summary="Serene, unhurried pastoral animation filled with gentle warmth.",
            ),
            input_tokens=100,
            output_tokens=40,
            cost_usd=0.0001,
            latency_ms=100.0,
        ),
        # Movie 20: misses intensity (2 vs 5 -> err 3), misses horror_scares (FN=1),
        # uses forbidden tone 'cozy', triggers Q16 kids_safety_fn, user-addressing summary.
        ProfileExecution(
            movie_id=20,
            profile=_profile(
                intensity=2,
                viewing_effort="easy",
                pacing="medium",
                ending_feel="warm_resolved",
                humor_style="none",
                tone=["cozy", "scary"],
                content_warnings=[],
                themes=["grief"],
                summary="A creepy house film you will love watching tonight.",
            ),
            input_tokens=100,
            output_tokens=40,
            cost_usd=0.0001,
            latency_ms=200.0,
        ),
        # Movie 30: within-1 intensity (3 vs 4 -> err 1), extra FP warning 'drug_use',
        # overlong summary (> 400 chars).
        ProfileExecution(
            movie_id=30,
            profile=_profile(
                intensity=3,
                viewing_effort="engaging",
                pacing="fast",
                ending_feel="tense_cathartic",
                humor_style="none",
                tone=["exciting"],
                content_warnings=["violence", "drug_use"],
                themes=["pursuit"],
                summary="A" * 401,
            ),
            input_tokens=100,
            output_tokens=40,
            cost_usd=0.0001,
            latency_ms=300.0,
        ),
    ]

    report = score_profiles(
        movies,
        executions,
        model_name="fake",
        prompt_version="p1",
        prompt_sha256="a" * 64,
        run_at_utc="2026-12-28T00:00:00Z",
    )

    assert report.total_movies == 3
    assert report.error_movies == 0
    assert report.all_structured_match_rate == pytest.approx(1 / 3, abs=1e-5)
    assert report.intensity_exact_rate == pytest.approx(1 / 3, abs=1e-5)
    assert report.intensity_within_one_rate == pytest.approx(2 / 3, abs=1e-5)
    assert report.intensity_mae == pytest.approx((0 + 3 + 1) / 3, abs=1e-5)
    assert report.field_agreement_rates["viewing_effort"] == pytest.approx(2 / 3, abs=1e-5)
    assert report.field_agreement_rates["tone"] == pytest.approx(2 / 3, abs=1e-5)
    assert report.field_agreement_rates["content_warnings"] == pytest.approx(1 / 3, abs=1e-5)
    # Warnings: tp_allowed=1 (violence), tp_required=1 (violence), fp=1 (drug_use), fn=1 (horror)
    assert report.content_warnings_metrics.precision == pytest.approx(0.5)
    assert report.content_warnings_metrics.required_recall == pytest.approx(0.5)
    assert report.content_warnings_metrics.f1 == pytest.approx(0.5)
    assert report.kids_safety_fn_count == 1
    assert report.summary_check_pass_rate == pytest.approx(1 / 3, abs=1e-5)
    assert report.themes_check_pass_rate == pytest.approx(1.0)
    assert report.distributions.viewing_effort["easy"] == 2
    assert report.distributions.viewing_effort["engaging"] == 1
    assert report.distributions.tone["cozy"] == 2


async def test_profile_eval_runner_and_baseline_comparison(tmp_path: Path) -> None:
    """Acceptance test 6: runner handles LanguageModelError, preserves usage, diffs report-only."""
    movies = [
        SampleMovie(
            id=1,
            title="Cozy Tale",
            year=2020,
            original_language="en",
            tags=["kids_fallback"],
            expected=ExpectedProfile(
                intensity=[1],
                viewing_effort=["comfort_background"],
                pacing=["slow"],
                ending_feel=["warm_resolved"],
                humor_style=["warm_gentle"],
                tone=ExpectedTone(any_of=["cozy"]),
                content_warnings=ExpectedWarnings(),
                kids_safe_if_uncertified=True,
            ),
        ),
        SampleMovie(
            id=2,
            title="Failed Film",
            year=2021,
            original_language="en",
            tags=["drama"],
            expected=ExpectedProfile(
                intensity=[4],
                viewing_effort=["demanding"],
                pacing=["slow"],
                ending_feel=["bleak_or_ambiguous"],
                humor_style=["none"],
                tone=ExpectedTone(any_of=["dark"]),
                content_warnings=ExpectedWarnings(required=["violence"]),
                kids_safe_if_uncertified=False,
            ),
        ),
    ]
    sample = ProfileSample(movies=movies)
    inputs = {1: _profile_input(tmdb_id=1), 2: _profile_input(tmdb_id=2)}

    class _MixedProfiler:
        async def profile(self, movie_input: ProfileInput) -> GeneratedProfile:
            if movie_input.tmdb_id == 2:
                raise LanguageModelError(
                    "invalid twice",
                    usage=Usage(input_tokens=300, output_tokens=50, cost_usd=0.000055, retries=1),
                )
            return GeneratedProfile(
                profile=_profile(),
                usage=Usage(input_tokens=200, output_tokens=60, cost_usd=0.00005, retries=0),
                prompt_version="p1",
                model="fake",
                source_hash="b" * 64,
            )

    sha = compute_prompt_sha256(PROFILE_INSTRUCTIONS)
    candidate, details = await run_profile_eval(
        sample,
        inputs,
        _MixedProfiler(),
        model_name="fake",
        prompt_version="p1",
        prompt_sha256=sha,
        run_at_utc="2026-12-28T01:00:00Z",
    )

    assert len(details) == 2
    assert candidate.error_movies == 1
    assert candidate.operational.total_input_tokens == 500
    assert candidate.operational.total_output_tokens == 110
    assert candidate.operational.total_retries == 1
    assert candidate.operational.total_cost_usd == pytest.approx(0.000105)

    out_path = tmp_path / "report.json"
    save_profile_report(candidate, out_path)
    raw_saved: object = json.loads(out_path.read_text(encoding="utf-8"))
    assert find_forbidden_keys(raw_saved) == []

    # Build a baseline where movie 1 missed and movie 2 passed -> 1 improved, 1 regressed.
    baseline = score_profiles(
        movies,
        [
            ProfileExecution(movie_id=1, profile=_profile(intensity=4, viewing_effort="demanding")),
            ProfileExecution(
                movie_id=2,
                profile=_profile(
                    intensity=4,
                    viewing_effort="demanding",
                    pacing="slow",
                    ending_feel="bleak_or_ambiguous",
                    humor_style="none",
                    tone=["dark"],
                    content_warnings=["violence"],
                ),
            ),
        ],
        model_name="fake",
        prompt_version="p1",
        prompt_sha256="c" * 64,
        run_at_utc="2026-12-28T00:00:00Z",
    )
    diff = compare_profile_reports(baseline, candidate)
    assert diff.prompt_changed is True
    assert diff.improved_movie_ids == [1]
    assert diff.regressed_movie_ids == [2]
    assert diff.all_structured_match_rate_delta == pytest.approx(0.0)
    assert diff.field_agreement_deltas["intensity"] == pytest.approx(0.0)
    assert diff.field_agreement_deltas["viewing_effort"] == pytest.approx(0.0)
    assert diff.field_agreement_deltas["tone"] == pytest.approx(-0.5)
    assert diff.intensity_within_one_rate_delta == pytest.approx(0.0)
    assert diff.warnings_precision_delta is None
    assert diff.warnings_required_recall_delta == pytest.approx(-1.0)
    assert diff.warnings_f1_delta is None
    assert diff.kids_safety_fn_count_delta == 0
    assert diff.summary_check_pass_rate_delta == pytest.approx(-0.5)


def test_committed_profile_baseline_matches_sample_and_tmdb_rules() -> None:
    """Acceptance test 7: committed baseline matches sample.json and contains no TMDB/prose."""
    sample = load_profile_sample(SAMPLE_PATH)
    raw_baseline: object = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
    assert find_forbidden_keys(raw_baseline) == []

    baseline = load_profile_report(BASELINE_PATH)
    assert baseline.model_name == DEFAULT_MODEL_NAME
    assert baseline.prompt_version == PROFILE_PROMPT_VERSION
    assert len(baseline.prompt_sha256) == 64
    assert baseline.total_movies == len(sample.movies)
    assert baseline.error_movies == 0
    assert set(baseline.field_agreement_rates.keys()) == set(STRUCTURED_PROFILE_FIELDS)
    assert [m.id for m in baseline.movies] == [m.id for m in sample.movies]
    assert baseline.operational.total_tokens > 0
    assert baseline.operational.total_cost_usd > 0.0


def test_profile_eval_cli_fails_fast_without_openai_api_key(tmp_path: Path) -> None:
    """Acceptance test 8: scripts/eval_profile.py exits non-zero naming OPENAI_API_KEY."""
    env = {k: v for k, v in os.environ.items() if k != "OPENAI_API_KEY"}
    env["OPENAI_API_KEY"] = ""
    out_file = tmp_path / "should_not_exist.json"

    proc = subprocess.run(
        [sys.executable, str(CLI_SCRIPT), "--limit", "1", "--output", str(out_file)],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )

    assert proc.returncode != 0
    assert "OPENAI_API_KEY" in (proc.stderr + proc.stdout)
    assert not out_file.exists()


@pytest.mark.live_llm
async def test_live_profile_generation_smoke_on_real_gpt_6_luna() -> None:
    """Acceptance test 9: real gpt-6-luna differentiates gentle cozy film vs gritty thriller."""
    settings = Settings()
    profiler = create_openai_movie_profiler(settings)
    gentle_input = _profile_input(
        tmdb_id=99001,
        title="The Harbor Bookshop",
        year=2022,
        runtime=88,
        genres=["Family", "Comedy"],
        tagline="A quiet corner where neighbors become family.",
        overview=(
            "In a sleepy coastal town, a retired librarian and her granddaughter restore a tiny "
            "seaside bookshop, sharing tea, gentle humor, and kindness with eccentric locals."
        ),
        keywords=["bookshop", "small town", "kindness", "grandmother granddaughter relationship"],
        certification_us="G",
        certification_es="A",
    )
    thriller_input = _profile_input(
        tmdb_id=99002,
        title="Iron Corridor",
        year=2023,
        runtime=124,
        genres=["Thriller", "Crime", "Horror"],
        tagline="No one walks out clean.",
        overview=(
            "Trapped inside a flooded maximum-security prison during a brutal riot, an undercover "
            "detective fights ruthless cartel enforcers through bloody hallways as terror mounts."
        ),
        keywords=["prison riot", "gore", "brutality", "cartel", "survival horror"],
        certification_us="R",
        certification_es="18",
    )
    try:
        gentle_res = await profiler.profile(gentle_input)
        thriller_res = await profiler.profile(thriller_input)
    finally:
        await profiler.aclose()

    for res in (gentle_res, thriller_res):
        assert check_profile(res.profile) == []
        assert res.usage.input_tokens > 0
        assert res.usage.output_tokens > 0
        assert res.usage.cost_usd > 0.0
        assert res.prompt_version == "p1"
        assert res.model == DEFAULT_MODEL_NAME
    assert gentle_res.profile.intensity < thriller_res.profile.intensity
