"""Unit tests for the constraint-extraction eval schema, scorer, runner, and CLI (feat-032)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from evals.extraction.runner import (
    compute_prompt_sha256,
    format_comparison,
    format_report_summary,
    load_report,
    save_report,
)
from evals.extraction.schema import (
    ExpectedConstraints,
    ExpectedUnmapped,
    GoldenCase,
    GoldenDataset,
    check_golden_coverage,
)
from evals.extraction.scorer import CaseExecution, compare_reports, score_cases
from pydantic import ValidationError
from scripts.eval_extraction import main as eval_cli_main
from tests.acceptance.walking_skeleton_fixtures import make_intent

DUMMY_SHA: str = "a" * 64


def _case(
    case_id: str,
    *,
    language: str = "en",
    text: str = "Something light tonight",
    expected: ExpectedConstraints | None = None,
) -> GoldenCase:
    return GoldenCase(
        id=case_id,
        language=language,
        tags=["unit"],
        text=text,
        expected=expected or ExpectedConstraints(),
    )


def test_schema_rejects_invalid_constraints_and_duplicates() -> None:
    with pytest.raises(ValidationError, match="substrings must be empty"):
        ExpectedUnmapped(expected=False, substrings=["spider"])

    with pytest.raises(ValidationError, match="non-empty"):
        ExpectedConstraints(max_intensity=[])

    with pytest.raises(ValidationError, match="duplicate"):
        ExpectedConstraints(max_intensity=[2, 2])

    with pytest.raises(ValidationError, match="year_min"):
        ExpectedConstraints(year_min=2020, year_max=2010)

    with pytest.raises(ValidationError, match="500"):
        _case("overlong", text="x" * 501)

    with pytest.raises(ValidationError, match="duplicate golden case IDs"):
        GoldenDataset(cases=[_case("dup-1"), _case("dup-1")])


def test_coverage_check_reports_missing_categories() -> None:
    small = GoldenDataset(cases=[_case("only-one")])
    violations = check_golden_coverage(small)
    assert any("expected 30..70" in v for v in violations)
    assert any("max_runtime_minutes" in v for v in violations)
    assert any("non-English" in v for v in violations)
    assert any("unmapped_constraints" in v for v in violations)


def test_scorer_handles_zero_denominator_precision_recall_and_unconstrained_none() -> None:
    case = _case(
        "only-runtime",
        expected=ExpectedConstraints(max_runtime_minutes=90),
    )
    report = score_cases(
        [case],
        [
            CaseExecution(
                case_id="only-runtime",
                intent=make_intent(max_runtime_minutes=90),
                input_tokens=100,
                output_tokens=40,
                cost_usd=0.00003,
                latency_ms=500.0,
            )
        ],
        model_name="gpt-6-luna",
        prompt_sha256=DUMMY_SHA,
        run_at_utc="2026-12-27T00:00:00+00:00",
    )
    assert report.unconstrained_cases == 0
    assert report.unconstrained_zero_fp_rate is None
    assert report.fields["max_runtime_minutes"].precision == 1.0
    assert report.fields["max_runtime_minutes"].recall == 1.0
    assert report.fields["max_runtime_minutes"].f1 == 1.0
    assert report.fields["audience"].precision is None
    assert report.fields["audience"].recall is None
    assert report.fields["audience"].f1 is None


def test_scorer_rejects_mismatched_execution_ids() -> None:
    cases = [_case("c1")]
    with pytest.raises(ValueError, match="mismatch"):
        score_cases(
            cases,
            [CaseExecution(case_id="c2", intent=make_intent())],
            model_name="gpt-6-luna",
            prompt_sha256=DUMMY_SHA,
            run_at_utc="2026-12-27T00:00:00+00:00",
        )


def test_compare_reports_tracks_added_removed_and_formatting_works(tmp_path: Path) -> None:
    c1 = _case("c1", expected=ExpectedConstraints(max_runtime_minutes=90))
    c2 = _case("c2")
    c3 = _case("c3", language="es")

    base = score_cases(
        [c1, c2],
        [
            CaseExecution(case_id="c1", intent=make_intent(max_runtime_minutes=90)),
            CaseExecution(case_id="c2", intent=make_intent()),
        ],
        model_name="gpt-6-luna",
        prompt_sha256=DUMMY_SHA,
        run_at_utc="2026-12-27T00:00:00+00:00",
    )
    cand = score_cases(
        [c1, c3],
        [
            CaseExecution(case_id="c1", intent=make_intent(max_runtime_minutes=120)),
            CaseExecution(case_id="c3", intent=make_intent()),
        ],
        model_name="gpt-6-luna",
        prompt_sha256="b" * 64,
        run_at_utc="2026-12-28T00:00:00+00:00",
    )

    out_path = tmp_path / "report.json"
    save_report(cand, out_path)
    reloaded = load_report(out_path)
    assert reloaded == cand

    diff = compare_reports(base, reloaded)
    assert diff.prompt_changed is True
    assert diff.language_slice_deltas["non_en"] is None
    assert diff.regressed_case_ids == ["c1"]
    assert diff.improved_case_ids == []
    assert diff.added_case_ids == ["c3"]
    assert diff.removed_case_ids == ["c2"]

    summary_text = format_report_summary(reloaded)
    diff_text = format_comparison(diff)
    assert "Constraint-Extraction Eval" in summary_text
    assert "Regressions (1): ['c1']" in diff_text
    assert "non_en=n/a" in diff_text


def test_scorer_handles_hard_vs_all_divergence_unmapped_and_intensity_branches() -> None:
    cases = [
        # Unconstrained hard limits pass, but model emits bogus unmapped constraint (FP).
        _case("c-unmapped-fp"),
        # Expected unmapped with 2 required substrings, only 1 appears -> FP + FN;
        # hard limits still exact, so hard_limits_exact=True while all_fields_exact=False.
        _case(
            "c-unmapped-partial-sub",
            expected=ExpectedConstraints(
                unmapped_constraints=ExpectedUnmapped(
                    expected=True, substrings=["tokyo", "black and white"]
                )
            ),
        ),
        # Expected max_intensity=None, actual=3 -> FP.
        _case("c-intensity-fp"),
        # Expected max_intensity=[1, 2], actual=None -> FN.
        _case(
            "c-intensity-fn",
            expected=ExpectedConstraints(max_intensity=[1, 2]),
        ),
    ]
    report = score_cases(
        cases,
        [
            CaseExecution(
                case_id="c-unmapped-fp",
                intent=make_intent(unmapped_constraints=["foo"]),
            ),
            CaseExecution(
                case_id="c-unmapped-partial-sub",
                intent=make_intent(unmapped_constraints=["set in Tokyo"]),
            ),
            CaseExecution(case_id="c-intensity-fp", intent=make_intent(max_intensity=3)),
            CaseExecution(case_id="c-intensity-fn", intent=make_intent(max_intensity=None)),
        ],
        model_name="gpt-6-luna",
        prompt_sha256=DUMMY_SHA,
        run_at_utc="2026-12-27T00:00:00+00:00",
    )

    # First two cases match all 7 hard limits even though unmapped failed -> 2/4 vs 0/4.
    assert report.hard_limits_exact_rate == 0.5
    assert report.all_fields_exact_rate == 0.0
    # Unconstrained cases: c-unmapped-fp, c-unmapped-partial-sub, c-intensity-fp (3 total).
    # Two of those three emitted zero hard limits -> 2/3.
    assert report.unconstrained_cases == 3
    assert report.unconstrained_zero_fp_rate == pytest.approx(2 / 3, abs=1e-6)
    # Empty non_en slice reports None rather than 0.0.
    assert report.language_slices["non_en"].cases == 0
    assert report.language_slices["non_en"].hard_limits_exact_rate is None
    assert report.language_slices["non_en"].all_fields_exact_rate is None

    unmapped = report.fields["unmapped_constraints"]
    assert (unmapped.tp, unmapped.fp, unmapped.fn) == (0, 2, 1)
    assert unmapped.f1 == 0.0

    intensity = report.fields["max_intensity"]
    assert (intensity.tp, intensity.fp, intensity.fn) == (0, 1, 1)
    assert intensity.f1 == 0.0


def test_scorer_f1_avoids_double_rounding_drift() -> None:
    # 8 TP, 1 FP, 0 FN -> exact F1 = 16/17 = 0.94117647... -> 0.941176 (not 0.941177).
    cases = [_case(f"tp-{i}", expected=ExpectedConstraints(year_max=1999)) for i in range(8)] + [
        _case("fp-0")
    ]
    executions = [
        CaseExecution(case_id=f"tp-{i}", intent=make_intent(year_max=1999)) for i in range(8)
    ] + [CaseExecution(case_id="fp-0", intent=make_intent(year_max=2000))]
    report = score_cases(
        cases,
        executions,
        model_name="gpt-6-luna",
        prompt_sha256=DUMMY_SHA,
        run_at_utc="2026-12-27T00:00:00+00:00",
    )
    year_max = report.fields["year_max"]
    assert (year_max.tp, year_max.fp, year_max.fn) == (8, 1, 0)
    assert year_max.f1 == 0.941176


def test_cli_happy_path_with_limit_output_and_compare(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: Any,
) -> None:
    from watch_tonight.domain.ports import Pitches, Understanding, Usage

    class _FakeLLM:
        model_name = "fake-model"
        closed = False

        async def understand(self, text: str) -> Understanding:
            return Understanding(
                intent=make_intent(),
                usage=Usage(input_tokens=100, output_tokens=20, cost_usd=0.00002),
            )

        async def pick_and_pitch(self, intent: Any, candidates: Any) -> Pitches:
            return Pitches(picks=[], usage=Usage())

        async def aclose(self) -> None:
            self.closed = True

    dataset = GoldenDataset(
        cases=[
            _case("c-en-1", language="en", text="Something light"),
            _case("c-es-2", language="es", text="Algo divertido"),
        ]
    )
    golden_path = tmp_path / "golden.json"
    golden_path.write_text(dataset.model_dump_json(), encoding="utf-8")

    baseline_report = score_cases(
        dataset.cases,
        [
            CaseExecution(case_id="c-en-1", intent=make_intent()),
            CaseExecution(case_id="c-es-2", intent=make_intent()),
        ],
        model_name="fake-model",
        prompt_sha256=DUMMY_SHA,
        run_at_utc="2026-12-27T00:00:00+00:00",
    )
    baseline_path = tmp_path / "baseline.json"
    save_report(baseline_report, baseline_path)
    out_path = tmp_path / "run.json"

    fake_llm = _FakeLLM()

    def _make_fake_llm(_settings: Any) -> _FakeLLM:
        return fake_llm

    monkeypatch.setattr("scripts.eval_extraction.create_openai_language_model", _make_fake_llm)
    code = eval_cli_main(
        [
            "--golden",
            str(golden_path),
            "--limit",
            "1",
            "--output",
            str(out_path),
            "--compare",
            str(baseline_path),
        ]
    )
    captured = capsys.readouterr()

    assert code == 0
    assert fake_llm.closed is True
    assert out_path.exists()
    loaded = load_report(out_path)
    assert loaded.total_cases == 1
    assert loaded.language_slices["non_en"].hard_limits_exact_rate is None
    assert "Non-English (0): hard=n/a, all=n/a" in captured.out
    assert "Comparison vs baseline" in captured.out
    assert "non_en=n/a" in captured.out


def test_cli_rejects_write_baseline_with_limit(capsys: Any) -> None:
    code = eval_cli_main(["--write-baseline", "--limit", "3"])
    captured = capsys.readouterr()
    assert code == 2
    assert "--write-baseline" in captured.err


def test_cli_refuses_write_baseline_when_cases_error(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    capsys: Any,
) -> None:
    from watch_tonight.domain.errors import LanguageModelError
    from watch_tonight.domain.ports import Pitches, Understanding, Usage

    class _FailingLLM:
        model_name = "fake-model"

        async def understand(self, text: str) -> Understanding:
            raise LanguageModelError("network down", usage=Usage())

        async def pick_and_pitch(self, intent: Any, candidates: Any) -> Pitches:
            return Pitches(picks=[], usage=Usage())

        async def aclose(self) -> None:
            return None

    golden_path = tmp_path / "golden.json"
    dataset = GoldenDataset(cases=[_case("c1")])
    golden_path.write_text(dataset.model_dump_json(), encoding="utf-8")
    target = tmp_path / "baseline.json"

    def _make_failing_llm(_settings: Any) -> _FailingLLM:
        return _FailingLLM()

    monkeypatch.setattr(
        "scripts.eval_extraction.create_openai_language_model",
        _make_failing_llm,
    )
    code = eval_cli_main(
        ["--golden", str(golden_path), "--write-baseline", "--output", str(target)]
    )
    captured = capsys.readouterr()
    assert code == 1
    assert "refusing to write baseline" in captured.err
    assert not target.exists()


def test_compute_prompt_sha256_is_stable_64_hex() -> None:
    digest = compute_prompt_sha256("hello")
    assert len(digest) == 64
    assert digest == compute_prompt_sha256("hello")
