"""Pure deterministic scorer and baseline comparator for constraint extraction (feat-032).

Zero I/O, zero LLM calls, and no shared extraction logic with `src/` (imports only the
`QueryIntent` data model, matching `evals/deterministic/checks.py`).
"""

from __future__ import annotations

import math
import unicodedata
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict, Field

from evals.extraction.schema import ExpectedConstraints, ExpectedUnmapped, GoldenCase
from watch_tonight.domain.intent import QueryIntent

HARD_LIMIT_FIELDS: Final[tuple[str, ...]] = (
    "max_runtime_minutes",
    "max_intensity",
    "avoid",
    "year_min",
    "year_max",
    "audience",
    "original_languages",
    "genres_required",
    "directors",
    "cast",
    "content_flags",
)
ALL_SCORED_FIELDS: Final[tuple[str, ...]] = (
    *HARD_LIMIT_FIELDS,
    "genres_preferred",
    "unmapped_constraints",
)


class PredictedConstraints(BaseModel):
    """Serializable slice of `QueryIntent` scored by the extraction eval."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    max_runtime_minutes: int | None
    max_intensity: int | None
    avoid: list[str]
    year_min: int | None
    year_max: int | None
    audience: str | None
    original_languages: list[str]
    genres_required: list[str] = Field(default_factory=list)
    genres_preferred: list[str] = Field(default_factory=list)
    directors: list[str] = Field(default_factory=list)
    cast: list[str] = Field(default_factory=list)
    content_flags: list[str] = Field(default_factory=list)
    unmapped_constraints: list[str]

    @classmethod
    def from_intent(cls, intent: QueryIntent) -> PredictedConstraints:
        return cls(
            max_runtime_minutes=intent.max_runtime_minutes,
            max_intensity=intent.max_intensity,
            avoid=list(intent.avoid),
            year_min=intent.year_min,
            year_max=intent.year_max,
            audience=intent.audience,
            original_languages=list(intent.original_languages),
            genres_required=list(intent.genres_required),
            genres_preferred=list(intent.genres_preferred),
            directors=list(intent.directors),
            cast=list(intent.cast),
            content_flags=list(intent.content_flags),
            unmapped_constraints=list(intent.unmapped_constraints),
        )


@dataclass(frozen=True)
class CaseExecution:
    """Raw execution outcome for one golden case (input to `score_cases`)."""

    case_id: str
    intent: QueryIntent | None = None
    error: str | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    retries: int = 0
    latency_ms: float = 0.0


class CaseScore(BaseModel):
    """Scored outcome for one golden case."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    language: str
    tags: list[str]
    unconstrained_hard_limits: bool
    error: str | None
    predicted: PredictedConstraints | None
    field_matches: dict[str, bool]
    hard_limits_exact: bool
    all_fields_exact: bool
    false_positives: list[str]
    false_negatives: list[str]
    input_tokens: int
    output_tokens: int
    cost_usd: float
    retries: int
    latency_ms: float


class FieldMetrics(BaseModel):
    """Accuracy and extraction precision/recall/F1 for one field across all cases."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    accuracy: float
    precision: float | None
    recall: float | None
    f1: float | None
    tp: int
    fp: int
    fn: int


class LanguageSliceMetrics(BaseModel):
    """Headline metrics for a language slice (`en` vs `non_en`)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    cases: int
    error_cases: int
    hard_limits_exact_rate: float | None
    all_fields_exact_rate: float | None
    original_languages_fp_count: int


class OperationalMetrics(BaseModel):
    """Token, cost, retry, and latency totals across an eval run."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    total_input_tokens: int
    total_output_tokens: int
    total_tokens: int
    mean_tokens_per_case: float
    total_cost_usd: float
    mean_cost_usd_per_case: float
    total_retries: int
    latency_p50_ms: float
    latency_p95_ms: float


class ExtractionEvalReport(BaseModel):
    """Complete serializable report produced by an extraction eval run."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    schema_version: Literal[1] = 1
    model_name: str
    prompt_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    run_at_utc: str
    total_cases: int
    error_cases: int
    hard_limits_exact_rate: float
    all_fields_exact_rate: float
    unconstrained_cases: int
    unconstrained_zero_fp_rate: float | None
    language_slices: dict[str, LanguageSliceMetrics]
    fields: dict[str, FieldMetrics]
    operational: OperationalMetrics
    cases: list[CaseScore]


class BaselineComparison(BaseModel):
    """Informational diff between a committed baseline and a candidate eval run."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    baseline_run_at_utc: str
    candidate_run_at_utc: str
    baseline_prompt_sha256: str
    candidate_prompt_sha256: str
    prompt_changed: bool
    hard_limits_exact_rate_delta: float
    all_fields_exact_rate_delta: float
    unconstrained_zero_fp_rate_delta: float | None
    language_slice_deltas: dict[str, float | None]
    field_accuracy_deltas: dict[str, float]
    field_f1_deltas: dict[str, float | None]
    regressed_case_ids: list[str]
    improved_case_ids: list[str]
    added_case_ids: list[str]
    removed_case_ids: list[str]


@dataclass
class _FieldTallies:
    matches: int = 0
    tp: int = 0
    fp: int = 0
    fn: int = 0


def _ratio(numerator: int, denominator: int) -> float | None:
    if denominator == 0:
        return None
    return round(numerator / denominator, 6)


def _f1_from_counts(tp: int, fp: int, fn: int) -> float | None:
    """Compute exact harmonic mean F1 directly from integer counts (avoids double-rounding)."""
    if tp + fp == 0 or tp + fn == 0:
        return None
    if tp == 0:
        return 0.0
    return round(2 * tp / (2 * tp + fp + fn), 6)


def _percentile(values: Sequence[float], p: float) -> float:
    """Nearest-rank percentile matching `scripts/measure_e2e.py`."""
    if not values:
        return 0.0
    ordered = sorted(values)
    index = max(0, math.ceil(p / 100 * len(ordered)) - 1)
    return round(ordered[index], 2)


def _score_scalar(
    expected: int | str | None,
    actual: int | str | None,
    *,
    is_error: bool,
) -> tuple[bool, int, int, int, bool, bool]:
    """Return (matched, tp, fp, fn, had_fp, had_fn) for an exact scalar field."""
    if is_error:
        fn = 1 if expected is not None else 0
        return False, 0, 0, fn, False, fn > 0
    if expected is None:
        if actual is None:
            return True, 0, 0, 0, False, False
        return False, 0, 1, 0, True, False
    if actual is None:
        return False, 0, 0, 1, False, True
    if actual == expected:
        return True, 1, 0, 0, False, False
    return False, 0, 1, 1, True, True


def _score_intensity(
    expected: Sequence[int] | None,
    actual: int | None,
    *,
    is_error: bool,
) -> tuple[bool, int, int, int, bool, bool]:
    """Score `max_intensity` against null or a non-empty list of acceptable integers."""
    if is_error:
        fn = 1 if expected is not None else 0
        return False, 0, 0, fn, False, fn > 0
    if expected is None:
        if actual is None:
            return True, 0, 0, 0, False, False
        return False, 0, 1, 0, True, False
    if actual is None:
        return False, 0, 0, 1, False, True
    if actual in expected:
        return True, 1, 0, 0, False, False
    return False, 0, 1, 1, True, True


def _score_set(
    expected: Sequence[str],
    actual: Sequence[str],
    *,
    is_error: bool,
) -> tuple[bool, int, int, int, bool, bool]:
    """Order-insensitive exact set match plus micro item TP/FP/FN."""
    expected_set = set(expected)
    if is_error:
        fn = len(expected_set)
        return False, 0, 0, fn, False, fn > 0
    actual_set = set(actual)
    tp = len(actual_set & expected_set)
    fp = len(actual_set - expected_set)
    fn = len(expected_set - actual_set)
    return actual_set == expected_set, tp, fp, fn, fp > 0, fn > 0


def _norm_name(name: str) -> str:
    """Case- and accent-insensitive name normalization (independent of `src/`)."""
    decomposed = unicodedata.normalize("NFD", name)
    without_marks = "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")
    return " ".join(without_marks.casefold().split())


def _score_person_set(
    expected: Sequence[str],
    actual: Sequence[str],
    *,
    is_error: bool,
) -> tuple[bool, int, int, int, bool, bool]:
    """Order-, case-, and accent-insensitive set match for directors and cast."""
    expected_norm = [n for raw in expected if (n := _norm_name(raw))]
    actual_norm = [n for raw in actual if (n := _norm_name(raw))]
    return _score_set(expected_norm, actual_norm, is_error=is_error)


def _score_unmapped(
    expected: ExpectedUnmapped,
    actual: Sequence[str],
    *,
    is_error: bool,
) -> tuple[bool, int, int, int, bool, bool]:
    """Score `unmapped_constraints` via presence and case-insensitive substring checks."""
    if is_error:
        fn = 1 if expected.expected else 0
        return False, 0, 0, fn, False, fn > 0
    non_empty = [item for item in actual if item.strip()]
    has_unmapped = bool(non_empty)
    if not expected.expected:
        if not has_unmapped:
            return True, 0, 0, 0, False, False
        return False, 0, 1, 0, True, False
    if not has_unmapped:
        return False, 0, 0, 1, False, True
    substrings_ok = all(
        any(sub.casefold() in item.casefold() for item in non_empty) for sub in expected.substrings
    )
    if substrings_ok:
        return True, 1, 0, 0, False, False
    return False, 0, 1, 1, True, True


def _score_one_case(
    case: GoldenCase,
    execution: CaseExecution,
    tallies: Mapping[str, _FieldTallies],
) -> tuple[CaseScore, int]:
    """Score one golden case and accumulate per-field tallies. Returns (score, lang_fp)."""
    is_error = execution.error is not None or execution.intent is None
    error_message = execution.error
    if error_message is None and execution.intent is None:
        error_message = "missing QueryIntent"

    predicted = (
        None
        if is_error or execution.intent is None
        else PredictedConstraints.from_intent(execution.intent)
    )
    exp: ExpectedConstraints = case.expected

    field_outcomes: dict[str, tuple[bool, int, int, int, bool, bool]] = {
        "max_runtime_minutes": _score_scalar(
            exp.max_runtime_minutes,
            None if predicted is None else predicted.max_runtime_minutes,
            is_error=is_error,
        ),
        "max_intensity": _score_intensity(
            exp.max_intensity,
            None if predicted is None else predicted.max_intensity,
            is_error=is_error,
        ),
        "avoid": _score_set(
            exp.avoid,
            [] if predicted is None else predicted.avoid,
            is_error=is_error,
        ),
        "year_min": _score_scalar(
            exp.year_min,
            None if predicted is None else predicted.year_min,
            is_error=is_error,
        ),
        "year_max": _score_scalar(
            exp.year_max,
            None if predicted is None else predicted.year_max,
            is_error=is_error,
        ),
        "audience": _score_scalar(
            exp.audience,
            None if predicted is None else predicted.audience,
            is_error=is_error,
        ),
        "original_languages": _score_set(
            exp.original_languages,
            [] if predicted is None else predicted.original_languages,
            is_error=is_error,
        ),
        "genres_required": _score_set(
            exp.genres_required,
            [] if predicted is None else predicted.genres_required,
            is_error=is_error,
        ),
        "directors": _score_person_set(
            exp.directors,
            [] if predicted is None else predicted.directors,
            is_error=is_error,
        ),
        "cast": _score_person_set(
            exp.cast,
            [] if predicted is None else predicted.cast,
            is_error=is_error,
        ),
        "content_flags": _score_set(
            exp.content_flags,
            [] if predicted is None else predicted.content_flags,
            is_error=is_error,
        ),
        "genres_preferred": _score_set(
            exp.genres_preferred,
            [] if predicted is None else predicted.genres_preferred,
            is_error=is_error,
        ),
        "unmapped_constraints": _score_unmapped(
            exp.unmapped_constraints,
            [] if predicted is None else predicted.unmapped_constraints,
            is_error=is_error,
        ),
    }

    field_matches: dict[str, bool] = {}
    false_positives: list[str] = []
    false_negatives: list[str] = []
    for field_name in ALL_SCORED_FIELDS:
        matched, tp, fp, fn, had_fp, had_fn = field_outcomes[field_name]
        field_matches[field_name] = matched
        tally = tallies[field_name]
        if matched:
            tally.matches += 1
        tally.tp += tp
        tally.fp += fp
        tally.fn += fn
        if had_fp:
            false_positives.append(field_name)
        if had_fn:
            false_negatives.append(field_name)

    hard_limits_exact = not is_error and all(field_matches[f] for f in HARD_LIMIT_FIELDS)
    all_fields_exact = hard_limits_exact and all(
        field_matches[f] for f in ("genres_preferred", "unmapped_constraints")
    )
    lang_fp = field_outcomes["original_languages"][2]

    score = CaseScore(
        id=case.id,
        language=case.language,
        tags=list(case.tags),
        unconstrained_hard_limits=exp.is_unconstrained_hard_limits(),
        error=error_message,
        predicted=predicted,
        field_matches=field_matches,
        hard_limits_exact=hard_limits_exact,
        all_fields_exact=all_fields_exact,
        false_positives=false_positives,
        false_negatives=false_negatives,
        input_tokens=execution.input_tokens,
        output_tokens=execution.output_tokens,
        cost_usd=round(execution.cost_usd, 8),
        retries=execution.retries,
        latency_ms=round(execution.latency_ms, 2),
    )
    return score, lang_fp


def _slice_metrics(scores: Sequence[tuple[CaseScore, int]]) -> LanguageSliceMetrics:
    total = len(scores)
    if total == 0:
        return LanguageSliceMetrics(
            cases=0,
            error_cases=0,
            hard_limits_exact_rate=None,
            all_fields_exact_rate=None,
            original_languages_fp_count=0,
        )
    errors = sum(1 for item, _ in scores if item.error is not None)
    hard_exact = sum(1 for item, _ in scores if item.hard_limits_exact)
    all_exact = sum(1 for item, _ in scores if item.all_fields_exact)
    lang_fp = sum(fp for _, fp in scores)
    return LanguageSliceMetrics(
        cases=total,
        error_cases=errors,
        hard_limits_exact_rate=round(hard_exact / total, 6),
        all_fields_exact_rate=round(all_exact / total, 6),
        original_languages_fp_count=lang_fp,
    )


def score_cases(
    cases: Sequence[GoldenCase],
    executions: Sequence[CaseExecution],
    *,
    model_name: str,
    prompt_sha256: str,
    run_at_utc: str,
) -> ExtractionEvalReport:
    """Compute per-case and aggregate metrics for a golden extraction run."""
    if not cases:
        raise ValueError("cases must be non-empty")

    by_id: dict[str, CaseExecution] = {}
    for execution in executions:
        if execution.case_id in by_id:
            raise ValueError(f"duplicate execution for case_id {execution.case_id!r}")
        by_id[execution.case_id] = execution

    expected_ids = {case.id for case in cases}
    missing = sorted(expected_ids - by_id.keys())
    extra = sorted(by_id.keys() - expected_ids)
    if missing or extra:
        raise ValueError(f"execution IDs mismatch: missing={missing}, extra={extra}")

    tallies = {field_name: _FieldTallies() for field_name in ALL_SCORED_FIELDS}
    scored_with_lang_fp: list[tuple[CaseScore, int]] = [
        _score_one_case(case, by_id[case.id], tallies) for case in cases
    ]
    scored = [item for item, _ in scored_with_lang_fp]
    total = len(scored)

    error_cases = sum(1 for item in scored if item.error is not None)
    hard_exact = sum(1 for item in scored if item.hard_limits_exact)
    all_exact = sum(1 for item in scored if item.all_fields_exact)

    unconstrained = [item for item in scored if item.unconstrained_hard_limits]
    unconstrained_zero_fp: float | None = None
    if unconstrained:
        clean = sum(1 for item in unconstrained if item.hard_limits_exact)
        unconstrained_zero_fp = round(clean / len(unconstrained), 6)

    en_slice = [(item, fp) for item, fp in scored_with_lang_fp if item.language == "en"]
    non_en_slice = [(item, fp) for item, fp in scored_with_lang_fp if item.language != "en"]
    language_slices = {
        "en": _slice_metrics(en_slice),
        "non_en": _slice_metrics(non_en_slice),
    }

    fields: dict[str, FieldMetrics] = {}
    for field_name in ALL_SCORED_FIELDS:
        tally = tallies[field_name]
        precision = _ratio(tally.tp, tally.tp + tally.fp)
        recall = _ratio(tally.tp, tally.tp + tally.fn)
        fields[field_name] = FieldMetrics(
            accuracy=round(tally.matches / total, 6),
            precision=precision,
            recall=recall,
            f1=_f1_from_counts(tally.tp, tally.fp, tally.fn),
            tp=tally.tp,
            fp=tally.fp,
            fn=tally.fn,
        )

    total_input = sum(item.input_tokens for item in scored)
    total_output = sum(item.output_tokens for item in scored)
    total_tokens = total_input + total_output
    total_cost = round(sum(item.cost_usd for item in scored), 8)
    total_retries = sum(item.retries for item in scored)
    latencies = [item.latency_ms for item in scored]

    operational = OperationalMetrics(
        total_input_tokens=total_input,
        total_output_tokens=total_output,
        total_tokens=total_tokens,
        mean_tokens_per_case=round(total_tokens / total, 2),
        total_cost_usd=total_cost,
        mean_cost_usd_per_case=round(total_cost / total, 8),
        total_retries=total_retries,
        latency_p50_ms=_percentile(latencies, 50),
        latency_p95_ms=_percentile(latencies, 95),
    )

    return ExtractionEvalReport(
        model_name=model_name,
        prompt_sha256=prompt_sha256,
        run_at_utc=run_at_utc,
        total_cases=total,
        error_cases=error_cases,
        hard_limits_exact_rate=round(hard_exact / total, 6),
        all_fields_exact_rate=round(all_exact / total, 6),
        unconstrained_cases=len(unconstrained),
        unconstrained_zero_fp_rate=unconstrained_zero_fp,
        language_slices=language_slices,
        fields=fields,
        operational=operational,
        cases=scored,
    )


def _opt_delta(candidate: float | None, baseline: float | None) -> float | None:
    if candidate is None or baseline is None:
        return None
    return round(candidate - baseline, 6)


def compare_reports(
    baseline: ExtractionEvalReport,
    candidate: ExtractionEvalReport,
) -> BaselineComparison:
    """Compute informational metric deltas, regressions, and improvements vs baseline."""
    language_slice_deltas: dict[str, float | None] = {}
    for slice_name in ("en", "non_en"):
        if slice_name in baseline.language_slices and slice_name in candidate.language_slices:
            language_slice_deltas[slice_name] = _opt_delta(
                candidate.language_slices[slice_name].hard_limits_exact_rate,
                baseline.language_slices[slice_name].hard_limits_exact_rate,
            )

    field_accuracy_deltas: dict[str, float] = {}
    field_f1_deltas: dict[str, float | None] = {}
    for field_name in ALL_SCORED_FIELDS:
        if field_name in baseline.fields and field_name in candidate.fields:
            field_accuracy_deltas[field_name] = round(
                candidate.fields[field_name].accuracy - baseline.fields[field_name].accuracy,
                6,
            )
            field_f1_deltas[field_name] = _opt_delta(
                candidate.fields[field_name].f1,
                baseline.fields[field_name].f1,
            )

    base_by_id = {case.id: case for case in baseline.cases}
    cand_by_id = {case.id: case for case in candidate.cases}
    shared_ids = [case.id for case in candidate.cases if case.id in base_by_id]

    regressed = [
        case_id
        for case_id in shared_ids
        if base_by_id[case_id].all_fields_exact and not cand_by_id[case_id].all_fields_exact
    ]
    improved = [
        case_id
        for case_id in shared_ids
        if not base_by_id[case_id].all_fields_exact and cand_by_id[case_id].all_fields_exact
    ]
    added = [case.id for case in candidate.cases if case.id not in base_by_id]
    removed = [case.id for case in baseline.cases if case.id not in cand_by_id]

    return BaselineComparison(
        baseline_run_at_utc=baseline.run_at_utc,
        candidate_run_at_utc=candidate.run_at_utc,
        baseline_prompt_sha256=baseline.prompt_sha256,
        candidate_prompt_sha256=candidate.prompt_sha256,
        prompt_changed=baseline.prompt_sha256 != candidate.prompt_sha256,
        hard_limits_exact_rate_delta=round(
            candidate.hard_limits_exact_rate - baseline.hard_limits_exact_rate,
            6,
        ),
        all_fields_exact_rate_delta=round(
            candidate.all_fields_exact_rate - baseline.all_fields_exact_rate,
            6,
        ),
        unconstrained_zero_fp_rate_delta=_opt_delta(
            candidate.unconstrained_zero_fp_rate,
            baseline.unconstrained_zero_fp_rate,
        ),
        language_slice_deltas=language_slice_deltas,
        field_accuracy_deltas=field_accuracy_deltas,
        field_f1_deltas=field_f1_deltas,
        regressed_case_ids=regressed,
        improved_case_ids=improved,
        added_case_ids=added,
        removed_case_ids=removed,
    )
