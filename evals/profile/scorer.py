"""Pure deterministic scorer and baseline comparator for emotional profiles (feat-019).

Zero I/O, zero LLM calls, and independent of `src/` logic (imports only `Profile` as a data
model, matching `evals/deterministic/checks.py` and `evals/extraction/scorer.py`).
"""

from __future__ import annotations

import math
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final, Literal, get_args

from pydantic import BaseModel, ConfigDict, Field

from evals.profile.schema import (
    Q16_KIDS_EXCLUDED_WARNINGS,
    ExpectedProfile,
    SampleMovie,
)
from watch_tonight.domain.movie import Profile
from watch_tonight.domain.vocabulary import Intensity, Tone, ViewingEffort

STRUCTURED_PROFILE_FIELDS: Final[tuple[str, ...]] = (
    "intensity",
    "viewing_effort",
    "pacing",
    "ending_feel",
    "humor_style",
    "tone",
    "content_warnings",
)

MAX_SUMMARY_CHARS: Final[int] = 400
MAX_THEMES_COUNT: Final[int] = 5

_USER_ADDRESSING_RE: Final[re.Pattern[str]] = re.compile(
    r"\b(you|your|you're|you'll|yours|yourself|tonight)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class ProfileExecution:
    """Raw execution outcome for one sample movie (input to `score_profiles`)."""

    movie_id: int
    profile: Profile | None = None
    error: str | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    retries: int = 0
    latency_ms: float = 0.0


class MovieProfileScore(BaseModel):
    """TMDB-terms-safe per-movie outcome committed in `baseline.json` (no raw text or summary)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: int
    title: str
    year: int
    original_language: str
    tags: list[str]
    error: str | None
    field_matches: dict[str, bool]
    all_structured_match: bool
    intensity_error: int | None
    intensity_within_one: bool
    kids_safety_fn: bool
    summary_ok: bool
    themes_ok: bool
    input_tokens: int
    output_tokens: int
    cost_usd: float
    retries: int
    latency_ms: float


class WarningMetrics(BaseModel):
    """Aggregate precision, recall, F1, and acceptable-exact rate for `content_warnings`."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    exact_acceptable_rate: float
    required_recall: float | None
    precision: float | None
    f1: float | None
    tp_allowed: int
    tp_required: int
    fp: int
    fn: int


class ProfileDistributions(BaseModel):
    """Observed label counts across non-errored predicted profiles (checks collapse)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    viewing_effort: dict[str, int]
    tone: dict[str, int]
    intensity: dict[str, int]


class ProfileOperationalMetrics(BaseModel):
    """Token, cost, retry, and latency totals across a profile eval run."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    total_input_tokens: int
    total_output_tokens: int
    total_tokens: int
    mean_tokens_per_movie: float
    total_cost_usd: float
    mean_cost_usd_per_movie: float
    total_retries: int
    latency_p50_ms: float
    latency_p95_ms: float


class ProfileEvalReport(BaseModel):
    """TMDB-terms-safe serializable report produced by a profile eval run."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    schema_version: Literal[1] = 1
    model_name: str
    prompt_version: str
    prompt_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    run_at_utc: str
    total_movies: int
    error_movies: int
    all_structured_match_rate: float
    field_agreement_rates: dict[str, float]
    intensity_exact_rate: float
    intensity_within_one_rate: float
    intensity_mae: float | None
    content_warnings_metrics: WarningMetrics
    kids_safety_fn_count: int
    summary_check_pass_rate: float
    themes_check_pass_rate: float
    distributions: ProfileDistributions
    operational: ProfileOperationalMetrics
    movies: list[MovieProfileScore]


class ProfileBaselineComparison(BaseModel):
    """Informational diff between a committed baseline and a candidate profile eval run."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    baseline_run_at_utc: str
    candidate_run_at_utc: str
    baseline_prompt_version: str
    candidate_prompt_version: str
    baseline_prompt_sha256: str
    candidate_prompt_sha256: str
    prompt_changed: bool
    all_structured_match_rate_delta: float
    field_agreement_deltas: dict[str, float]
    intensity_within_one_rate_delta: float
    warnings_precision_delta: float | None
    warnings_required_recall_delta: float | None
    warnings_f1_delta: float | None
    kids_safety_fn_count_delta: int
    summary_check_pass_rate_delta: float
    improved_movie_ids: list[int]
    regressed_movie_ids: list[int]
    added_movie_ids: list[int]
    removed_movie_ids: list[int]


def _ratio(numerator: int, denominator: int) -> float | None:
    if denominator == 0:
        return None
    return round(numerator / denominator, 6)


def _harmonic_f1(precision: float | None, recall: float | None) -> float | None:
    if precision is None or recall is None:
        return None
    if precision + recall == 0.0:
        return 0.0
    return round(2 * precision * recall / (precision + recall), 6)


def _percentile(values: Sequence[float], p: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = max(0, math.ceil(p / 100 * len(ordered)) - 1)
    return round(ordered[index], 2)


def _check_summary(summary: str) -> bool:
    cleaned = summary.strip()
    if not cleaned or len(cleaned) > MAX_SUMMARY_CHARS:
        return False
    return _USER_ADDRESSING_RE.search(cleaned) is None


def _check_themes(themes: Sequence[str]) -> bool:
    non_blank = [t.strip() for t in themes if t.strip()]
    return 1 <= len(non_blank) <= MAX_THEMES_COUNT and len(non_blank) == len(themes)


def _passes_q16_kids_fallback(profile: Profile) -> bool:
    return profile.intensity <= 2 and not (
        set(profile.content_warnings) & Q16_KIDS_EXCLUDED_WARNINGS
    )


def _score_one_movie(
    movie: SampleMovie,
    execution: ProfileExecution,
) -> tuple[MovieProfileScore, int, int, int, int]:
    """Score one sample movie. Returns (score, tp_allowed, tp_required, fp, fn)."""
    is_error = execution.error is not None or execution.profile is None
    error_message = execution.error
    if error_message is None and execution.profile is None:
        error_message = "missing Profile"

    exp: ExpectedProfile = movie.expected
    required_warnings = set(exp.content_warnings.required)
    optional_warnings = set(exp.content_warnings.optional)
    allowed_warnings = required_warnings | optional_warnings

    if is_error or execution.profile is None:
        field_matches = {field: False for field in STRUCTURED_PROFILE_FIELDS}
        score = MovieProfileScore(
            id=movie.id,
            title=movie.title,
            year=movie.year,
            original_language=movie.original_language,
            tags=list(movie.tags),
            error=error_message,
            field_matches=field_matches,
            all_structured_match=False,
            intensity_error=None,
            intensity_within_one=False,
            kids_safety_fn=False,
            summary_ok=False,
            themes_ok=False,
            input_tokens=execution.input_tokens,
            output_tokens=execution.output_tokens,
            cost_usd=round(execution.cost_usd, 8),
            retries=execution.retries,
            latency_ms=round(execution.latency_ms, 2),
        )
        return score, 0, 0, 0, len(required_warnings)

    pred = execution.profile
    intensity_error = min(abs(pred.intensity - target) for target in exp.intensity)
    intensity_match = intensity_error == 0
    intensity_within_one = intensity_error <= 1

    effort_match = pred.viewing_effort in exp.viewing_effort
    pacing_match = pred.pacing in exp.pacing
    ending_match = pred.ending_feel in exp.ending_feel
    humor_match = pred.humor_style in exp.humor_style

    pred_tones = set(pred.tone)
    tone_overlap = len(pred_tones & set(exp.tone.any_of))
    has_forbidden_tone = bool(pred_tones & set(exp.tone.forbidden))
    tone_match = tone_overlap >= exp.tone.min_overlap and not has_forbidden_tone

    pred_warnings = set(pred.content_warnings)
    tp_allowed = len(pred_warnings & allowed_warnings)
    tp_required = len(pred_warnings & required_warnings)
    fp = len(pred_warnings - allowed_warnings)
    fn = len(required_warnings - pred_warnings)
    warnings_match = fn == 0 and fp == 0

    kids_safety_fn = (not exp.kids_safe_if_uncertified) and _passes_q16_kids_fallback(pred)

    field_matches = {
        "intensity": intensity_match,
        "viewing_effort": effort_match,
        "pacing": pacing_match,
        "ending_feel": ending_match,
        "humor_style": humor_match,
        "tone": tone_match,
        "content_warnings": warnings_match,
    }
    all_structured_match = all(field_matches.values())

    score = MovieProfileScore(
        id=movie.id,
        title=movie.title,
        year=movie.year,
        original_language=movie.original_language,
        tags=list(movie.tags),
        error=None,
        field_matches=field_matches,
        all_structured_match=all_structured_match,
        intensity_error=intensity_error,
        intensity_within_one=intensity_within_one,
        kids_safety_fn=kids_safety_fn,
        summary_ok=_check_summary(pred.summary),
        themes_ok=_check_themes(pred.themes),
        input_tokens=execution.input_tokens,
        output_tokens=execution.output_tokens,
        cost_usd=round(execution.cost_usd, 8),
        retries=execution.retries,
        latency_ms=round(execution.latency_ms, 2),
    )
    return score, tp_allowed, tp_required, fp, fn


def score_profiles(
    movies: Sequence[SampleMovie],
    executions: Sequence[ProfileExecution],
    *,
    model_name: str,
    prompt_version: str,
    prompt_sha256: str,
    run_at_utc: str,
) -> ProfileEvalReport:
    """Compute per-movie and aggregate profile-quality metrics for an eval run."""
    if not movies:
        raise ValueError("movies must be non-empty")

    by_id: dict[int, ProfileExecution] = {}
    for execution in executions:
        if execution.movie_id in by_id:
            raise ValueError(f"duplicate execution for movie_id {execution.movie_id}")
        by_id[execution.movie_id] = execution

    expected_ids = {m.id for m in movies}
    missing = sorted(expected_ids - by_id.keys())
    extra = sorted(by_id.keys() - expected_ids)
    if missing or extra:
        raise ValueError(f"execution IDs mismatch: missing={missing}, extra={extra}")

    scored: list[MovieProfileScore] = []
    tp_allowed_total = 0
    tp_required_total = 0
    fp_total = 0
    fn_total = 0

    effort_counts: dict[str, int] = {str(v): 0 for v in get_args(ViewingEffort)}
    tone_counts: dict[str, int] = {str(v): 0 for v in get_args(Tone)}
    intensity_counts: dict[str, int] = {str(v): 0 for v in get_args(Intensity)}

    for movie in movies:
        execution = by_id[movie.id]
        movie_score, tp_allowed, tp_required, fp, fn = _score_one_movie(movie, execution)
        scored.append(movie_score)
        tp_allowed_total += tp_allowed
        tp_required_total += tp_required
        fp_total += fp
        fn_total += fn

        if execution.error is None and execution.profile is not None:
            pred = execution.profile
            effort_counts[pred.viewing_effort] += 1
            intensity_counts[str(pred.intensity)] += 1
            for tone in pred.tone:
                tone_counts[tone] += 1

    total = len(scored)
    error_movies = sum(1 for s in scored if s.error is not None)
    all_structured = sum(1 for s in scored if s.all_structured_match)

    field_agreement_rates = {
        field: round(sum(1 for s in scored if s.field_matches[field]) / total, 6)
        for field in STRUCTURED_PROFILE_FIELDS
    }

    intensity_exact_rate = field_agreement_rates["intensity"]
    intensity_within_one_rate = round(
        sum(1 for s in scored if s.intensity_within_one) / total,
        6,
    )
    intensity_errors = [s.intensity_error for s in scored if s.intensity_error is not None]
    intensity_mae = (
        round(sum(intensity_errors) / len(intensity_errors), 6) if intensity_errors else None
    )

    warnings_precision = _ratio(tp_allowed_total, tp_allowed_total + fp_total)
    warnings_required_recall = _ratio(tp_required_total, tp_required_total + fn_total)
    warnings_metrics = WarningMetrics(
        exact_acceptable_rate=field_agreement_rates["content_warnings"],
        required_recall=warnings_required_recall,
        precision=warnings_precision,
        f1=_harmonic_f1(warnings_precision, warnings_required_recall),
        tp_allowed=tp_allowed_total,
        tp_required=tp_required_total,
        fp=fp_total,
        fn=fn_total,
    )

    kids_safety_fn_count = sum(1 for s in scored if s.kids_safety_fn)
    summary_pass_rate = round(sum(1 for s in scored if s.summary_ok) / total, 6)
    themes_pass_rate = round(sum(1 for s in scored if s.themes_ok) / total, 6)

    total_input = sum(s.input_tokens for s in scored)
    total_output = sum(s.output_tokens for s in scored)
    total_tokens = total_input + total_output
    total_cost = round(sum(s.cost_usd for s in scored), 8)
    total_retries = sum(s.retries for s in scored)
    latencies = [s.latency_ms for s in scored]

    operational = ProfileOperationalMetrics(
        total_input_tokens=total_input,
        total_output_tokens=total_output,
        total_tokens=total_tokens,
        mean_tokens_per_movie=round(total_tokens / total, 2),
        total_cost_usd=total_cost,
        mean_cost_usd_per_movie=round(total_cost / total, 8),
        total_retries=total_retries,
        latency_p50_ms=_percentile(latencies, 50),
        latency_p95_ms=_percentile(latencies, 95),
    )

    return ProfileEvalReport(
        model_name=model_name,
        prompt_version=prompt_version,
        prompt_sha256=prompt_sha256,
        run_at_utc=run_at_utc,
        total_movies=total,
        error_movies=error_movies,
        all_structured_match_rate=round(all_structured / total, 6),
        field_agreement_rates=field_agreement_rates,
        intensity_exact_rate=intensity_exact_rate,
        intensity_within_one_rate=intensity_within_one_rate,
        intensity_mae=intensity_mae,
        content_warnings_metrics=warnings_metrics,
        kids_safety_fn_count=kids_safety_fn_count,
        summary_check_pass_rate=summary_pass_rate,
        themes_check_pass_rate=themes_pass_rate,
        distributions=ProfileDistributions(
            viewing_effort=effort_counts,
            tone=tone_counts,
            intensity=intensity_counts,
        ),
        operational=operational,
        movies=scored,
    )


def _opt_delta(candidate: float | None, baseline: float | None) -> float | None:
    if candidate is None or baseline is None:
        return None
    return round(candidate - baseline, 6)


def _movie_quality_rank(score: MovieProfileScore) -> tuple[int, int, int]:
    """Comparable tuple: higher means better (no error, no kids safety FN, more fields matched)."""
    return (
        0 if score.error is not None else 1,
        0 if score.kids_safety_fn else 1,
        sum(1 for ok in score.field_matches.values() if ok),
    )


def compare_profile_reports(
    baseline: ProfileEvalReport,
    candidate: ProfileEvalReport,
) -> ProfileBaselineComparison:
    """Compute informational metric deltas, improvements, and regressions vs baseline."""
    field_deltas = {
        field: round(
            candidate.field_agreement_rates[field] - baseline.field_agreement_rates[field],
            6,
        )
        for field in STRUCTURED_PROFILE_FIELDS
        if field in baseline.field_agreement_rates and field in candidate.field_agreement_rates
    }

    base_by_id = {m.id: m for m in baseline.movies}
    cand_by_id = {m.id: m for m in candidate.movies}
    shared_ids = [m.id for m in candidate.movies if m.id in base_by_id]

    improved = [
        movie_id
        for movie_id in shared_ids
        if _movie_quality_rank(cand_by_id[movie_id]) > _movie_quality_rank(base_by_id[movie_id])
    ]
    regressed = [
        movie_id
        for movie_id in shared_ids
        if _movie_quality_rank(cand_by_id[movie_id]) < _movie_quality_rank(base_by_id[movie_id])
    ]
    added = [m.id for m in candidate.movies if m.id not in base_by_id]
    removed = [m.id for m in baseline.movies if m.id not in cand_by_id]

    return ProfileBaselineComparison(
        baseline_run_at_utc=baseline.run_at_utc,
        candidate_run_at_utc=candidate.run_at_utc,
        baseline_prompt_version=baseline.prompt_version,
        candidate_prompt_version=candidate.prompt_version,
        baseline_prompt_sha256=baseline.prompt_sha256,
        candidate_prompt_sha256=candidate.prompt_sha256,
        prompt_changed=baseline.prompt_sha256 != candidate.prompt_sha256,
        all_structured_match_rate_delta=round(
            candidate.all_structured_match_rate - baseline.all_structured_match_rate,
            6,
        ),
        field_agreement_deltas=field_deltas,
        intensity_within_one_rate_delta=round(
            candidate.intensity_within_one_rate - baseline.intensity_within_one_rate,
            6,
        ),
        warnings_precision_delta=_opt_delta(
            candidate.content_warnings_metrics.precision,
            baseline.content_warnings_metrics.precision,
        ),
        warnings_required_recall_delta=_opt_delta(
            candidate.content_warnings_metrics.required_recall,
            baseline.content_warnings_metrics.required_recall,
        ),
        warnings_f1_delta=_opt_delta(
            candidate.content_warnings_metrics.f1,
            baseline.content_warnings_metrics.f1,
        ),
        kids_safety_fn_count_delta=candidate.kids_safety_fn_count - baseline.kids_safety_fn_count,
        summary_check_pass_rate_delta=round(
            candidate.summary_check_pass_rate - baseline.summary_check_pass_rate,
            6,
        ),
        improved_movie_ids=improved,
        regressed_movie_ids=regressed,
        added_movie_ids=added,
        removed_movie_ids=removed,
    )
