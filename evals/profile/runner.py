"""Async runner and report formatting for the profile-quality eval (feat-019).

Accepts any `MovieProfiler` implementation (real `PydanticAIMovieProfiler` in live runs,
or an in-memory fake in offline tests — like injecting `IMovieProfiler` in C#).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import time
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

from pydantic import BaseModel, ConfigDict

from evals.profile.schema import ProfileSample, SampleMovie, find_forbidden_keys
from evals.profile.scorer import (
    STRUCTURED_PROFILE_FIELDS,
    MovieProfileScore,
    ProfileBaselineComparison,
    ProfileEvalReport,
    ProfileExecution,
    compare_profile_reports,
    score_profiles,
)
from watch_tonight.domain.errors import LanguageModelError
from watch_tonight.domain.movie import Profile
from watch_tonight.domain.ports import MovieProfiler
from watch_tonight.domain.profiling import ProfileInput

# Unanchored prompt from spike 16 (`spikes/16-recommendation/enrich.py`), kept here solely
# for A/B evidence comparing `p1` anchored definitions against spike 16's baseline.
SPIKE16_PROFILE_INSTRUCTIONS: Final[str] = """\
You write the emotional profile of a movie for a mood-based recommender.
Use the movie data given. You may use well-established knowledge about well-known films, but
never invent specifics you are unsure about, and never spoil the plot.

Fields:
- tone: 1 to 3 values from the allowed list.
- pacing: slow, medium or fast.
- intensity: 1 (very gentle) to 5 (very intense), emotional and visceral.
- viewing_effort: comfort_background (easy to half-watch), easy, engaging (needs attention),
  demanding (slow, complex or challenging).
- ending_feel: how the ending leaves viewers feeling, without revealing it.
- humor_style: none if humor is not a real part of the film.
- content_warnings: only values the data or the age certification clearly support.
- themes: 1 to 5 short English phrases.
- summary: at most 400 characters in English on what watching it feels like (atmosphere,
  emotional arc, pace). Not a plot summary, no spoilers."""


class DetailedMovieProfile(BaseModel):
    """Local-only record for `.cache/evals/` inspection and owner summary spot-check."""

    model_config = ConfigDict(frozen=True)

    score: MovieProfileScore
    predicted: Profile | None


class DetailedProfileRun(BaseModel):
    """Local-only `.cache/evals/` artifact containing both metrics and generated summaries."""

    model_config = ConfigDict(frozen=True)

    report: ProfileEvalReport
    details: list[DetailedMovieProfile]


def compute_prompt_sha256(instructions: str) -> str:
    """Return the lowercase hex SHA-256 of the profile system instructions."""
    return hashlib.sha256(instructions.encode("utf-8")).hexdigest()


async def run_profile_eval(
    sample: ProfileSample,
    inputs_by_id: Mapping[int, ProfileInput],
    profiler: MovieProfiler,
    *,
    model_name: str,
    prompt_version: str,
    prompt_sha256: str,
    concurrency: int = 4,
    run_at_utc: str | None = None,
) -> tuple[ProfileEvalReport, list[DetailedMovieProfile]]:
    """Run `profiler.profile(...)` over `sample.movies` and score every structured field."""
    if concurrency < 1:
        raise ValueError(f"concurrency must be >= 1 (got {concurrency})")

    missing_inputs = [m.id for m in sample.movies if m.id not in inputs_by_id]
    if missing_inputs:
        raise ValueError(f"missing ProfileInput for sample TMDB IDs: {missing_inputs}")

    semaphore = asyncio.Semaphore(concurrency)

    async def _run_one(movie: SampleMovie) -> ProfileExecution:
        movie_input = inputs_by_id[movie.id]
        async with semaphore:
            started = time.perf_counter()
            try:
                generated = await profiler.profile(movie_input)
            except LanguageModelError as exc:
                elapsed_ms = (time.perf_counter() - started) * 1000.0
                return ProfileExecution(
                    movie_id=movie.id,
                    profile=None,
                    error=str(exc),
                    input_tokens=exc.usage.input_tokens,
                    output_tokens=exc.usage.output_tokens,
                    cost_usd=exc.usage.cost_usd,
                    retries=exc.usage.retries,
                    latency_ms=elapsed_ms,
                )
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            usage = generated.usage
            return ProfileExecution(
                movie_id=movie.id,
                profile=generated.profile,
                error=None,
                input_tokens=usage.input_tokens,
                output_tokens=usage.output_tokens,
                cost_usd=usage.cost_usd,
                retries=usage.retries,
                latency_ms=elapsed_ms,
            )

    executions = await asyncio.gather(*(_run_one(movie) for movie in sample.movies))
    timestamp = run_at_utc or datetime.now(UTC).isoformat()
    report = score_profiles(
        sample.movies,
        executions,
        model_name=model_name,
        prompt_version=prompt_version,
        prompt_sha256=prompt_sha256,
        run_at_utc=timestamp,
    )
    exec_by_id = {ex.movie_id: ex for ex in executions}
    details = [
        DetailedMovieProfile(score=movie_score, predicted=exec_by_id[movie_score.id].profile)
        for movie_score in report.movies
    ]
    return report, details


def save_profile_report(report: ProfileEvalReport, path: Path) -> None:
    """Write a TMDB-terms-safe report as formatted UTF-8 JSON after verifying forbidden keys."""
    payload: object = json.loads(report.model_dump_json())
    forbidden = find_forbidden_keys(payload)
    if forbidden:
        raise ValueError(f"refusing to save report with forbidden keys: {forbidden}")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(report.model_dump_json(indent=2) + "\n", encoding="utf-8")


def load_profile_report(path: Path) -> ProfileEvalReport:
    """Load and validate a committed TMDB-terms-safe profile eval report JSON file."""
    raw_text = path.read_text(encoding="utf-8")
    parsed: object = json.loads(raw_text)
    forbidden = find_forbidden_keys(parsed)
    if forbidden:
        raise ValueError(f"{path} contains forbidden TMDB/prose keys: {', '.join(forbidden[:5])}")
    return ProfileEvalReport.model_validate(parsed)


def save_detailed_run(
    report: ProfileEvalReport,
    details: Sequence[DetailedMovieProfile],
    path: Path,
) -> None:
    """Write a local-only detailed run (including generated summaries) under `.cache/evals/`."""
    artifact = DetailedProfileRun(report=report, details=list(details))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(artifact.model_dump_json(indent=2) + "\n", encoding="utf-8")


def _pct(value: float | None) -> str:
    return "n/a" if value is None else f"{value * 100:.1f}%"


def _signed_pct(delta: float | None) -> str:
    if delta is None:
        return "n/a"
    sign = "+" if delta > 0 else ""
    return f"{sign}{delta * 100:.1f}pp"


def format_profile_summary(report: ProfileEvalReport) -> str:
    """Format a compact, human-readable summary table for terminal output."""
    op = report.operational
    wm = report.content_warnings_metrics
    mae = "n/a" if report.intensity_mae is None else f"{report.intensity_mae:.2f}"
    effort_dist = ", ".join(f"{k}={v}" for k, v in report.distributions.viewing_effort.items())
    intensity_dist = ", ".join(f"{k}={v}" for k, v in report.distributions.intensity.items())
    used_tones = {k: v for k, v in report.distributions.tone.items() if v > 0}
    top_tones = ", ".join(
        f"{k}={v}" for k, v in sorted(used_tones.items(), key=lambda item: (-item[1], item[0]))
    )
    lines = [
        (
            f"Profile-Quality Eval ({report.model_name}, prompt_version={report.prompt_version}, "
            f"prompt={report.prompt_sha256[:12]})"
        ),
        f"  Movies: {report.total_movies} (errors: {report.error_movies})",
        f"  All 7 structured fields match: {_pct(report.all_structured_match_rate)}",
        (
            f"  Intensity: exact={_pct(report.intensity_exact_rate)}, "
            f"within-1={_pct(report.intensity_within_one_rate)}, MAE={mae}"
        ),
        (
            f"  Content warnings: acceptable={_pct(wm.exact_acceptable_rate)}, "
            f"P={_pct(wm.precision)}, req_R={_pct(wm.required_recall)}, F1={_pct(wm.f1)} "
            f"(tp_ok={wm.tp_allowed} tp_req={wm.tp_required} fp={wm.fp} fn={wm.fn})"
        ),
        f"  Q16 kids-safety false negatives: {report.kids_safety_fn_count}",
        (
            f"  Deterministic checks: summary={_pct(report.summary_check_pass_rate)}, "
            f"themes={_pct(report.themes_check_pass_rate)}"
        ),
        f"  viewing_effort distribution: {effort_dist}",
        f"  intensity distribution:      {intensity_dist}",
        f"  tone distribution ({len(used_tones)}/17 used): {top_tones}",
        (
            f"  Operational: tokens={op.total_tokens} (in={op.total_input_tokens}, "
            f"out={op.total_output_tokens}), cost=${op.total_cost_usd:.6f}, "
            f"retries={op.total_retries}, p50={op.latency_p50_ms:.0f}ms, "
            f"p95={op.latency_p95_ms:.0f}ms"
        ),
        "  Per-field agreement:",
    ]
    for field_name in STRUCTURED_PROFILE_FIELDS:
        lines.append(f"    {field_name:<18} {_pct(report.field_agreement_rates[field_name]):>6}")
    misses = [m for m in report.movies if not m.all_structured_match or m.kids_safety_fn]
    if misses:
        lines.append(f"  Movies with misses ({len(misses)}):")
        for movie in misses:
            wrong = [f for f, ok in movie.field_matches.items() if not ok]
            extra_flag = " [KIDS_SAFETY_FN]" if movie.kids_safety_fn else ""
            detail = f"error={movie.error}" if movie.error else f"wrong={wrong}"
            lines.append(f"    - {movie.id} ({movie.title}, {movie.year}): {detail}{extra_flag}")
    return "\n".join(lines)


def format_profile_comparison(comparison: ProfileBaselineComparison) -> str:
    """Format a compact baseline diff summary for terminal output."""
    lines = [
        (
            f"Comparison vs baseline ({comparison.baseline_prompt_version} @ "
            f"{comparison.baseline_run_at_utc}):"
        ),
        f"  Prompt changed: {comparison.prompt_changed}",
        (
            "  All 7 structured match delta: "
            f"{_signed_pct(comparison.all_structured_match_rate_delta)}"
        ),
        (
            "  Intensity within-1 delta:     "
            f"{_signed_pct(comparison.intensity_within_one_rate_delta)}"
        ),
        (
            "  Warnings P / req_R / F1:      "
            f"{_signed_pct(comparison.warnings_precision_delta)} / "
            f"{_signed_pct(comparison.warnings_required_recall_delta)} / "
            f"{_signed_pct(comparison.warnings_f1_delta)}"
        ),
        f"  Kids-safety FN count delta:   {comparison.kids_safety_fn_count_delta:+d}",
        (
            "  Summary check delta:          "
            f"{_signed_pct(comparison.summary_check_pass_rate_delta)}"
        ),
        (
            f"  Improved ({len(comparison.improved_movie_ids)}): "
            f"{comparison.improved_movie_ids or 'none'}"
        ),
        (
            f"  Regressed ({len(comparison.regressed_movie_ids)}): "
            f"{comparison.regressed_movie_ids or 'none'}"
        ),
    ]
    for field_name, delta in comparison.field_agreement_deltas.items():
        if delta != 0.0:
            lines.append(f"    {field_name:<18} {_signed_pct(delta)}")
    return "\n".join(lines)


__all__ = [
    "SPIKE16_PROFILE_INSTRUCTIONS",
    "DetailedMovieProfile",
    "DetailedProfileRun",
    "compare_profile_reports",
    "compute_prompt_sha256",
    "format_profile_comparison",
    "format_profile_summary",
    "load_profile_report",
    "run_profile_eval",
    "save_detailed_run",
    "save_profile_report",
]
