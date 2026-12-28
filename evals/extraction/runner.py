"""Async runner and report formatting for the constraint-extraction eval (feat-032).

Accepts any `LanguageModel` implementation (real `PydanticAILanguageModel` in live runs,
or an in-memory fake in offline tests — like injecting `ILanguageModel` in C#).
"""

from __future__ import annotations

import asyncio
import hashlib
import time
from datetime import UTC, datetime
from pathlib import Path

from evals.extraction.schema import GoldenCase, GoldenDataset
from evals.extraction.scorer import (
    ALL_SCORED_FIELDS,
    BaselineComparison,
    CaseExecution,
    ExtractionEvalReport,
    score_cases,
)
from watch_tonight.domain.errors import LanguageModelError
from watch_tonight.domain.ports import LanguageModel


def compute_prompt_sha256(instructions: str) -> str:
    """Return the lowercase hex SHA-256 of the step-2 system instructions."""
    return hashlib.sha256(instructions.encode("utf-8")).hexdigest()


async def run_extraction_eval(
    dataset: GoldenDataset,
    language_model: LanguageModel,
    *,
    model_name: str,
    prompt_sha256: str,
    concurrency: int = 4,
    run_at_utc: str | None = None,
) -> ExtractionEvalReport:
    """Execute step 2 (`understand`) on every case in `dataset` and score the outputs.

    Catches `LanguageModelError` per case so a single double-failure records spent usage
    and counts as a failed case without aborting the rest of the run.
    """
    if concurrency < 1:
        raise ValueError(f"concurrency must be >= 1 (got {concurrency})")

    semaphore = asyncio.Semaphore(concurrency)

    async def _run_one(case: GoldenCase) -> CaseExecution:
        async with semaphore:
            started = time.perf_counter()
            try:
                understanding = await language_model.understand(case.text)
            except LanguageModelError as exc:
                elapsed_ms = (time.perf_counter() - started) * 1000.0
                return CaseExecution(
                    case_id=case.id,
                    intent=None,
                    error=str(exc),
                    input_tokens=exc.usage.input_tokens,
                    output_tokens=exc.usage.output_tokens,
                    cost_usd=exc.usage.cost_usd,
                    retries=exc.usage.retries,
                    latency_ms=elapsed_ms,
                )
            elapsed_ms = (time.perf_counter() - started) * 1000.0
            usage = understanding.usage
            return CaseExecution(
                case_id=case.id,
                intent=understanding.intent,
                error=None,
                input_tokens=usage.input_tokens,
                output_tokens=usage.output_tokens,
                cost_usd=usage.cost_usd,
                retries=usage.retries,
                latency_ms=elapsed_ms,
            )

    executions = await asyncio.gather(*(_run_one(case) for case in dataset.cases))
    timestamp = run_at_utc or datetime.now(UTC).isoformat()
    return score_cases(
        dataset.cases,
        executions,
        model_name=model_name,
        prompt_sha256=prompt_sha256,
        run_at_utc=timestamp,
    )


def save_report(report: ExtractionEvalReport, path: Path) -> None:
    """Write an eval report as formatted UTF-8 JSON, creating parent directories."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(report.model_dump_json(indent=2) + "\n", encoding="utf-8")


def load_report(path: Path) -> ExtractionEvalReport:
    """Load and validate an eval report JSON file as UTF-8."""
    return ExtractionEvalReport.model_validate_json(path.read_text(encoding="utf-8"))


def _pct(value: float | None) -> str:
    return "n/a" if value is None else f"{value * 100:.1f}%"


def _signed_pct(delta: float | None) -> str:
    if delta is None:
        return "n/a"
    sign = "+" if delta > 0 else ""
    return f"{sign}{delta * 100:.1f}pp"


def format_report_summary(report: ExtractionEvalReport) -> str:
    """Format a compact, human-readable summary table for terminal output."""
    op = report.operational
    en = report.language_slices["en"]
    non_en = report.language_slices["non_en"]
    lines = [
        f"Constraint-Extraction Eval ({report.model_name}, prompt={report.prompt_sha256[:12]})",
        f"  Cases: {report.total_cases} (errors: {report.error_cases})",
        f"  Hard limits exact (11 fields): {_pct(report.hard_limits_exact_rate)}",
        f"  All fields exact (+pref/unmapped): {_pct(report.all_fields_exact_rate)}",
        (
            f"  Unconstrained zero-FP ({report.unconstrained_cases} cases): "
            f"{_pct(report.unconstrained_zero_fp_rate)}"
        ),
        (
            f"  English ({en.cases}): hard={_pct(en.hard_limits_exact_rate)}, "
            f"all={_pct(en.all_fields_exact_rate)}, lang_fp={en.original_languages_fp_count}"
        ),
        (
            f"  Non-English ({non_en.cases}): hard={_pct(non_en.hard_limits_exact_rate)}, "
            f"all={_pct(non_en.all_fields_exact_rate)}, "
            f"lang_fp={non_en.original_languages_fp_count}"
        ),
        (
            f"  Operational: tokens={op.total_tokens} (in={op.total_input_tokens}, "
            f"out={op.total_output_tokens}), cost=${op.total_cost_usd:.6f}, "
            f"retries={op.total_retries}, p50={op.latency_p50_ms:.0f}ms, "
            f"p95={op.latency_p95_ms:.0f}ms"
        ),
        "  Per-field metrics:",
    ]
    for field_name in ALL_SCORED_FIELDS:
        m = report.fields[field_name]
        lines.append(
            f"    {field_name:<22} acc={_pct(m.accuracy):>6}  "
            f"P={_pct(m.precision):>6}  R={_pct(m.recall):>6}  F1={_pct(m.f1):>6}  "
            f"(tp={m.tp} fp={m.fp} fn={m.fn})"
        )
    failed = [case for case in report.cases if not case.all_fields_exact]
    if failed:
        lines.append(f"  Failed cases ({len(failed)}):")
        for case in failed:
            wrong = [f for f, ok in case.field_matches.items() if not ok]
            detail = f"error={case.error}" if case.error else f"wrong={wrong}"
            lines.append(f"    - {case.id} ({case.language}): {detail}")
    return "\n".join(lines)


def format_comparison(comparison: BaselineComparison) -> str:
    """Format a compact baseline diff summary for terminal output."""
    lines = [
        f"Comparison vs baseline ({comparison.baseline_run_at_utc}):",
        f"  Prompt changed: {comparison.prompt_changed}",
        f"  Hard limits exact delta:      {_signed_pct(comparison.hard_limits_exact_rate_delta)}",
        f"  All fields exact delta:       {_signed_pct(comparison.all_fields_exact_rate_delta)}",
        (
            "  Unconstrained zero-FP delta:  "
            f"{_signed_pct(comparison.unconstrained_zero_fp_rate_delta)}"
        ),
        (
            "  Language slices (hard exact): "
            f"en={_signed_pct(comparison.language_slice_deltas.get('en'))}, "
            f"non_en={_signed_pct(comparison.language_slice_deltas.get('non_en'))}"
        ),
        (
            f"  Regressions ({len(comparison.regressed_case_ids)}): "
            f"{comparison.regressed_case_ids or 'none'}"
        ),
        (
            f"  Improvements ({len(comparison.improved_case_ids)}): "
            f"{comparison.improved_case_ids or 'none'}"
        ),
    ]
    if comparison.added_case_ids:
        lines.append(
            f"  Added cases ({len(comparison.added_case_ids)}): {comparison.added_case_ids}"
        )
    if comparison.removed_case_ids:
        lines.append(
            f"  Removed cases ({len(comparison.removed_case_ids)}): {comparison.removed_case_ids}"
        )
    return "\n".join(lines)
