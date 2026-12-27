"""Acceptance tests for spec 32: constraint-extraction eval and golden set.

Tests 1-6 run offline in `uv run poe check` ($0, no network, no Docker/Atlas).
Test 7 is marked `@pytest.mark.live_llm` (excluded from `poe check`, `poe test-all`,
and CI; runs on demand via `uv run poe test-live-llm`, spending < $0.005).
Test names match `docs/specs/32-extraction-eval.md`.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path

import pytest
from evals.extraction.runner import (
    compute_prompt_sha256,
    load_report,
    run_extraction_eval,
    save_report,
)
from evals.extraction.schema import (
    ExpectedConstraints,
    ExpectedUnmapped,
    GoldenCase,
    GoldenDataset,
    check_golden_coverage,
    load_golden_dataset,
)
from evals.extraction.scorer import (
    ALL_SCORED_FIELDS,
    CaseExecution,
    compare_reports,
    score_cases,
)
from scripts.eval_extraction import (
    DEFAULT_BASELINE_PATH,
    DEFAULT_GOLDEN_PATH,
)
from scripts.eval_extraction import (
    main as eval_cli_main,
)
from tests.acceptance.walking_skeleton_fixtures import make_intent

from watch_tonight.domain.errors import LanguageModelError
from watch_tonight.domain.intent import QueryIntent
from watch_tonight.domain.movie import Candidate
from watch_tonight.domain.ports import Pitches, Understanding, Usage
from watch_tonight.infra.llm import (
    DEFAULT_MODEL_NAME,
    UNDERSTAND_INSTRUCTIONS,
    create_openai_language_model,
)
from watch_tonight.infra.settings import Settings

live_llm = pytest.mark.live_llm
SAMPLE_SHA: str = compute_prompt_sha256("sample-instructions-v1")


def _golden_case(
    case_id: str,
    *,
    language: str,
    text: str,
    expected: ExpectedConstraints,
) -> GoldenCase:
    return GoldenCase(
        id=case_id,
        language=language,
        tags=["test"],
        text=text,
        expected=expected,
    )


class _ScriptedLanguageModel:
    """Fake `LanguageModel` returning scripted `Understanding` or raising `LanguageModelError`."""

    def __init__(
        self,
        outcomes: dict[str, Understanding | LanguageModelError],
    ) -> None:
        self._outcomes = outcomes

    async def understand(self, text: str) -> Understanding:
        outcome = self._outcomes[text]
        if isinstance(outcome, LanguageModelError):
            raise outcome
        return outcome

    async def pick_and_pitch(
        self,
        intent: QueryIntent,
        candidates: Sequence[Candidate],
    ) -> Pitches:
        return Pitches(picks=[], usage=Usage())


# --- Test 1 -------------------------------------------------------------------------


def test_golden_dataset_is_valid_and_covers_all_v1_constraints() -> None:
    dataset = load_golden_dataset(DEFAULT_GOLDEN_PATH)
    violations = check_golden_coverage(dataset)
    assert violations == []


# --- Test 2 -------------------------------------------------------------------------


def test_scorer_grades_hard_limits_intensity_ranges_unmapped_and_false_positives() -> None:
    cases = [
        # Case 1 (en): exact match with acceptable max_intensity list + set order variation
        # + case-insensitive unmapped substring match.
        _golden_case(
            "en-exact",
            language="en",
            text="Under 100 minutes, nothing too intense, no gore or violence, no spiders",
            expected=ExpectedConstraints(
                max_runtime_minutes=100,
                max_intensity=[2, 3],
                avoid=["violence", "gore"],
                unmapped_constraints=ExpectedUnmapped(expected=True, substrings=["spider"]),
            ),
        ),
        # Case 2 (en): unconstrained, but model hallucinates max_runtime_minutes -> FP!
        _golden_case(
            "en-unconstrained-fp",
            language="en",
            text="Anything light for tonight",
            expected=ExpectedConstraints(),
        ),
        # Case 3 (es): unconstrained and clean -> zero FP!
        _golden_case(
            "es-unconstrained-ok",
            language="es",
            text="Algo entretenido para desconectar",
            expected=ExpectedConstraints(),
        ),
        # Case 4 (es): out-of-range max_intensity, extra language hallucination, partial avoid,
        # and missing unmapped constraint.
        _golden_case(
            "es-mixed-errors",
            language="es",
            text="Con mis hijos, nada de terror ni violencia, sin arañas",
            expected=ExpectedConstraints(
                max_intensity=[1, 2],
                avoid=["horror_scares", "violence"],
                audience="kids",
                original_languages=[],
                unmapped_constraints=ExpectedUnmapped(expected=True, substrings=["spider"]),
            ),
        ),
    ]

    executions = [
        CaseExecution(
            case_id="en-exact",
            intent=make_intent(
                max_runtime_minutes=100,
                max_intensity=3,  # in [2, 3]
                avoid=["gore", "violence"],  # reversed order still exact set match
                unmapped_constraints=["Avoid SPIDERS"],
            ),
        ),
        CaseExecution(
            case_id="en-unconstrained-fp",
            intent=make_intent(max_runtime_minutes=120),  # hallucinated FP
        ),
        CaseExecution(
            case_id="es-unconstrained-ok",
            intent=make_intent(),
        ),
        CaseExecution(
            case_id="es-mixed-errors",
            intent=make_intent(
                max_intensity=4,  # out of [1, 2] -> wrong non-null (FP + FN)
                avoid=["horror_scares", "gore"],  # 1 TP, 1 FP (gore), 1 FN (violence)
                audience="kids",  # exact TP
                original_languages=["es"],  # hallucinated language FP on Spanish prompt!
                unmapped_constraints=[],  # missed unmapped -> FN
            ),
        ),
    ]

    report = score_cases(
        cases,
        executions,
        model_name=DEFAULT_MODEL_NAME,
        prompt_sha256=SAMPLE_SHA,
        run_at_utc="2026-12-27T12:00:00+00:00",
    )

    assert report.total_cases == 4
    assert report.error_cases == 0
    # Passing cases: en-exact, es-unconstrained-ok -> 2 / 4 = 0.5
    assert report.hard_limits_exact_rate == 0.5
    assert report.all_fields_exact_rate == 0.5
    # Unconstrained: en-unconstrained-fp (fail), es-unconstrained-ok (pass) -> 1 / 2 = 0.5
    assert report.unconstrained_cases == 2
    assert report.unconstrained_zero_fp_rate == 0.5

    # Language slices
    assert report.language_slices["en"].cases == 2
    assert report.language_slices["en"].hard_limits_exact_rate == 0.5
    assert report.language_slices["en"].original_languages_fp_count == 0
    assert report.language_slices["non_en"].cases == 2
    assert report.language_slices["non_en"].hard_limits_exact_rate == 0.5
    assert report.language_slices["non_en"].original_languages_fp_count == 1

    # Per-field hand-computed checks
    runtime = report.fields["max_runtime_minutes"]
    assert (runtime.tp, runtime.fp, runtime.fn) == (1, 1, 0)
    assert runtime.accuracy == 0.75
    assert runtime.precision == 0.5
    assert runtime.recall == 1.0

    intensity = report.fields["max_intensity"]
    assert (intensity.tp, intensity.fp, intensity.fn) == (1, 1, 1)
    assert intensity.accuracy == 0.75
    assert intensity.precision == 0.5
    assert intensity.recall == 0.5
    assert intensity.f1 == 0.5

    avoid = report.fields["avoid"]
    # Case 1: 2 TP; Case 4: 1 TP, 1 FP, 1 FN -> TP=3, FP=1, FN=1
    assert (avoid.tp, avoid.fp, avoid.fn) == (3, 1, 1)
    assert avoid.accuracy == 0.75
    assert avoid.precision == 0.75
    assert avoid.recall == 0.75

    unmapped = report.fields["unmapped_constraints"]
    assert (unmapped.tp, unmapped.fp, unmapped.fn) == (1, 0, 1)
    assert unmapped.accuracy == 0.75
    assert unmapped.precision == 1.0
    assert unmapped.recall == 0.5

    by_id = {c.id: c for c in report.cases}
    assert by_id["en-exact"].all_fields_exact is True
    assert by_id["en-unconstrained-fp"].false_positives == ["max_runtime_minutes"]
    assert by_id["es-mixed-errors"].false_positives == [
        "max_intensity",
        "avoid",
        "original_languages",
    ]
    assert by_id["es-mixed-errors"].false_negatives == [
        "max_intensity",
        "avoid",
        "unmapped_constraints",
    ]


# --- Test 3 -------------------------------------------------------------------------


async def test_runner_completes_report_only_and_counts_failed_call_usage(tmp_path: Path) -> None:
    dataset = GoldenDataset(
        cases=[
            _golden_case(
                "c-pass",
                language="en",
                text="Short comedy under 90 minutes",
                expected=ExpectedConstraints(max_runtime_minutes=90),
            ),
            _golden_case(
                "c-wrong",
                language="en",
                text="A thriller with no gore",
                expected=ExpectedConstraints(avoid=["gore"]),
            ),
            _golden_case(
                "c-error",
                language="es",
                text="Algo tranquilo sin violencia",
                expected=ExpectedConstraints(avoid=["violence"]),
            ),
        ]
    )

    llm = _ScriptedLanguageModel(
        {
            "Short comedy under 90 minutes": Understanding(
                intent=make_intent(max_runtime_minutes=90),
                usage=Usage(input_tokens=300, output_tokens=80, cost_usd=0.00007, retries=0),
            ),
            "A thriller with no gore": Understanding(
                intent=make_intent(avoid=[]),
                usage=Usage(input_tokens=310, output_tokens=90, cost_usd=0.00008, retries=1),
            ),
            "Algo tranquilo sin violencia": LanguageModelError(
                "Step 2 failed after retry",
                usage=Usage(input_tokens=620, output_tokens=150, cost_usd=0.00014, retries=1),
            ),
        }
    )

    report = await run_extraction_eval(
        dataset,
        llm,
        model_name="fake-model",
        prompt_sha256=SAMPLE_SHA,
        concurrency=2,
        run_at_utc="2026-12-27T12:00:00+00:00",
    )

    out_file = tmp_path / "run_report.json"
    save_report(report, out_file)
    loaded = load_report(out_file)

    assert loaded.total_cases == 3
    assert loaded.error_cases == 1
    assert loaded.hard_limits_exact_rate == pytest.approx(1 / 3, abs=1e-6)
    assert loaded.operational.total_input_tokens == 300 + 310 + 620
    assert loaded.operational.total_output_tokens == 80 + 90 + 150
    assert loaded.operational.total_cost_usd == pytest.approx(0.00029, abs=1e-8)
    assert loaded.operational.total_retries == 2
    assert loaded.operational.latency_p50_ms >= 0.0
    assert loaded.operational.latency_p95_ms >= loaded.operational.latency_p50_ms

    err_case = next(c for c in loaded.cases if c.id == "c-error")
    assert err_case.error == "Step 2 failed after retry"
    assert err_case.predicted is None
    assert err_case.hard_limits_exact is False
    assert err_case.all_fields_exact is False
    assert err_case.input_tokens == 620
    assert err_case.retries == 1


# --- Test 4 -------------------------------------------------------------------------


def test_compare_reports_computes_deltas_regressions_and_improvements() -> None:
    cases = [
        _golden_case(
            "case-regress",
            language="en",
            text="Under 100 minutes",
            expected=ExpectedConstraints(max_runtime_minutes=100),
        ),
        _golden_case(
            "case-improve",
            language="es",
            text="Sin gore por favor",
            expected=ExpectedConstraints(avoid=["gore"]),
        ),
        _golden_case(
            "case-stable",
            language="en",
            text="Anything cozy",
            expected=ExpectedConstraints(),
        ),
    ]

    baseline = score_cases(
        cases,
        [
            CaseExecution(case_id="case-regress", intent=make_intent(max_runtime_minutes=100)),
            CaseExecution(case_id="case-improve", intent=make_intent(avoid=[])),
            CaseExecution(case_id="case-stable", intent=make_intent()),
        ],
        model_name=DEFAULT_MODEL_NAME,
        prompt_sha256=SAMPLE_SHA,
        run_at_utc="2026-12-27T10:00:00+00:00",
    )
    candidate = score_cases(
        cases,
        [
            CaseExecution(case_id="case-regress", intent=make_intent(max_runtime_minutes=120)),
            CaseExecution(case_id="case-improve", intent=make_intent(avoid=["gore"])),
            CaseExecution(case_id="case-stable", intent=make_intent()),
        ],
        model_name=DEFAULT_MODEL_NAME,
        prompt_sha256=compute_prompt_sha256("sample-instructions-v2"),
        run_at_utc="2026-12-27T11:00:00+00:00",
    )

    diff = compare_reports(baseline, candidate)

    assert diff.prompt_changed is True
    assert diff.hard_limits_exact_rate_delta == 0.0
    assert diff.all_fields_exact_rate_delta == 0.0
    assert diff.unconstrained_zero_fp_rate_delta == 0.0
    assert diff.language_slice_deltas["en"] == -0.5
    assert diff.language_slice_deltas["non_en"] == 1.0
    assert diff.field_accuracy_deltas["max_runtime_minutes"] == pytest.approx(-1 / 3, abs=1e-6)
    assert diff.field_accuracy_deltas["avoid"] == pytest.approx(1 / 3, abs=1e-6)
    assert diff.regressed_case_ids == ["case-regress"]
    assert diff.improved_case_ids == ["case-improve"]
    assert diff.added_case_ids == []
    assert diff.removed_case_ids == []


# --- Test 5 -------------------------------------------------------------------------


def test_committed_baseline_matches_golden_set() -> None:
    dataset = load_golden_dataset(DEFAULT_GOLDEN_PATH)
    baseline = load_report(DEFAULT_BASELINE_PATH)

    assert baseline.model_name == DEFAULT_MODEL_NAME
    assert len(baseline.prompt_sha256) == 64
    assert baseline.total_cases == len(dataset.cases)
    assert [case.id for case in baseline.cases] == [case.id for case in dataset.cases]
    assert set(baseline.fields.keys()) == set(ALL_SCORED_FIELDS)
    assert set(baseline.language_slices.keys()) == {"en", "non_en"}
    assert baseline.operational.total_tokens > 0
    assert baseline.operational.total_cost_usd > 0.0
    assert baseline.operational.latency_p50_ms > 0.0


# --- Test 6 -------------------------------------------------------------------------


def test_cli_fails_fast_without_openai_api_key(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setattr(Settings, "model_config", {**Settings.model_config, "env_file": None})

    target_baseline = tmp_path / "baseline.json"
    exit_code = eval_cli_main(["--write-baseline", "--output", str(target_baseline)])
    captured = capsys.readouterr()

    assert exit_code != 0
    assert "OPENAI_API_KEY" in captured.err
    assert not target_baseline.exists()


# --- Test 7 (live_llm) --------------------------------------------------------------


@live_llm
async def test_live_extraction_eval_smoke_on_real_gpt_6_luna() -> None:
    settings = Settings()
    llm = create_openai_language_model(settings)
    dataset = load_golden_dataset(DEFAULT_GOLDEN_PATH)

    # Pick 3 representative cases: one English constrained, one non-English, one unconstrained.
    en_constrained = next(
        c
        for c in dataset.cases
        if c.language == "en" and not c.expected.is_unconstrained_hard_limits()
    )
    non_en = next(c for c in dataset.cases if c.language != "en")
    unconstrained = next(
        c for c in dataset.cases if c.language == "en" and c.expected.is_unconstrained_hard_limits()
    )
    smoke_dataset = GoldenDataset(cases=[en_constrained, non_en, unconstrained])

    try:
        report = await run_extraction_eval(
            smoke_dataset,
            llm,
            model_name=llm.model_name,
            prompt_sha256=compute_prompt_sha256(UNDERSTAND_INSTRUCTIONS),
            concurrency=3,
        )
    finally:
        await llm.aclose()

    assert report.total_cases == 3
    assert report.error_cases == 0
    assert report.operational.total_tokens > 0
    assert report.operational.total_cost_usd > 0.0
    assert all(case.predicted is not None for case in report.cases)
