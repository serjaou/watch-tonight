# Handoff: `feat-032` — Constraint-extraction eval and golden set

- **Type:** `feature` · spec [docs/specs/32-extraction-eval.md](../specs/32-extraction-eval.md) (approved 2026-12-27)
- **Date:** 2026-12-27
- **Machine · Tool:** Mac (Apple M1, Darwin arm64) · Antigravity
- **Stop-gate blocks:** `1` *(checkpoint pause before `baseline.json` existed while `test_committed_baseline_matches_golden_set` was already in `tests/acceptance/`; resolved by deferring test 5 until after owner approval of `golden.json` and baseline generation)*
- **Reviewer (rounds / findings):** `2 (4 + 0)`.
  - Round 1 found 4 issues: (1) empty language slice (`cases == 0`, e.g. `--limit 5`) returned `0.0` instead of `None` and emitted a spurious `-80.0pp` baseline delta; (2) `_f1` double-rounded from rounded precision/recall (`year_max` F1 `0.941177` vs exact `16/17 = 0.941176`); (3) missing unit tests for `hard_limits_exact_rate` vs `all_fields_exact_rate` divergence, `_score_unmapped` FP/partial-substring branches, `_score_intensity` null-FP/missed-FN branches, and CLI `--limit`/`--output`/`--compare` happy path; (4) `load_golden_dataset` ran outside the `try ... finally: await llm.aclose()` block in `scripts/eval_extraction.py`. All 4 fixed (and `evals/extraction/baseline.json` re-scored offline from recorded predictions so `year_max.f1` is exact `0.941176`).
  - Round 2 returned `No findings`.
- **Escaped / owner fixes:** `0`

## Summary & Outcome
- **Golden dataset (`evals/extraction/golden.json`):** 45 owner-reviewed and approved realistic cases (`schema_version: 1`, approved 2026-12-27 before running the baseline): 9 unconstrained moods (7 EN + 2 ES/FR), 14 single-limit EN cases, 9 multi-constraint EN cases, 10 non-English cases across 5 languages (`es`, `fr`, `de`, `pt`, `ja`), 5 `unmapped_constraints` cases (4 EN + 1 ES), and 1 tricky negation counter-example (`"The kids are finally asleep..."` → `audience: null`). Covers all 7 v1 Channel-1 hard limits, all 12 `ContentWarning` values, both `Audience` values (`kids`, `teens`), and P4 length bounds (`<= 500` chars). Extensible by `id` / `expected` keys for `feat-031` (content limits) and `feat-022` (relevance labels).
- **Eval package & CLI:**
  - `evals/extraction/schema.py`: strict Pydantic v2 schema + `check_golden_coverage` (30–50 cases, unique IDs, closed vocabulary, P4 bounds).
  - `evals/extraction/scorer.py`: pure deterministic `score_cases` and `compare_reports` (zero I/O, no shared logic with `src/`). Grades exact scalars, acceptable-value lists for `max_intensity`, set + micro P/R/F1 for `avoid` and `original_languages`, presence + case-insensitive substrings for `unmapped_constraints`, `en` vs `non_en` slices, and `unconstrained_zero_fp_rate`.
  - `evals/extraction/runner.py` & `scripts/eval_extraction.py` (`uv run poe eval-extraction`): DB-free async bounded-concurrency runner calling step 2 (`understand`) directly, preserving spent `Usage` on `LanguageModelError`, failing fast without `OPENAI_API_KEY`, refusing `--write-baseline` with `--limit` or errored cases, writing timestamped local reports to `.cache/evals/`, and printing baseline diffs (`--compare`).
- **All 7 acceptance tests pass** (`tests/acceptance/test_extraction_eval.py`): 6 offline in `uv run poe check`, 1 live 3-case smoke test (`@pytest.mark.live_llm`). Plus 10 focused unit tests in `tests/unit/test_extraction_eval_unit.py`.
- **Owner decisions (2026-12-27):** agent drafts ~40 cases for owner review/approval before baseline; acceptable-value list for `max_intensity` + presence/substring check for `unmapped_constraints`; report-only honest baseline with no prompt edits in `feat-032`; DB-free local JSON + committed `evals/extraction/baseline.json`.

## Baseline Results (`gpt-6-luna`, 2026-12-27, Mac Apple M1)
- **Raw artifact:** `evals/extraction/baseline.json` (`run_at_utc`: `2026-12-27T23:43:23.639025+00:00`, `prompt_sha256`: `61c1db6688115c858ede71c0e02a4dfaeab54ad89134d0da0ba556fb686d634a`, `45` cases, `0` errors, `0` retries).
- **Headline & slice metrics:**
  - **Hard limits exact (7 fields):** **`91.1%`** (`41/45`)
  - **All fields exact (+ `unmapped_constraints`):** **`88.9%`** (`40/45`)
  - **Unconstrained zero-FP (`12` cases with all 7 hard limits unset):** **`100.0%`** (`12/12`)
  - **English (`35` cases):** hard **`94.3%`** (`33/35`), all **`91.4%`** (`32/35`), `original_languages` FPs `0`
  - **Non-English (`10` cases):** hard **`80.0%`** (`8/10`), all **`80.0%`** (`8/10`), `original_languages` FPs `0`
- **Operational:** `61,784` total tokens (`55,576` in, `6,208` out; `1,372.98` mean/case), **`$0.003882`** total (`$0.000086`/case), `0` retries, latency **p50 `1,775.81 ms`**, **p95 `3,253.84 ms`** (total session spend including 3-case live smoke test: `< $0.005`).

| Field | Accuracy | Precision | Recall | F1 | TP / FP / FN |
|---|---:|---:|---:|---:|---|
| `max_runtime_minutes` | 95.6% | 87.5% | 87.5% | 87.5% (`0.875`) | 14 / 2 / 2 |
| `max_intensity` | 100.0% | 100.0% | 100.0% | 100.0% (`1.0`) | 8 / 0 / 0 |
| `avoid` | 100.0% | 100.0% | 100.0% | 100.0% (`1.0`) | 21 / 0 / 0 |
| `year_min` | 97.8% | 90.9% | 100.0% | 95.2% (`0.952381`) | 10 / 1 / 0 |
| `year_max` | 97.8% | 88.9% | 100.0% | 94.1% (`0.941176`) | 8 / 1 / 0 |
| `audience` | 100.0% | 100.0% | 100.0% | 100.0% (`1.0`) | 7 / 0 / 0 |
| `original_languages` | 100.0% | 100.0% | 100.0% | 100.0% (`1.0`) | 7 / 0 / 0 |
| `unmapped_constraints` | 97.8% | 100.0% | 80.0% | 88.9% (`0.888889`) | 4 / 0 / 1 |

- **Honest failure breakdown (5 failed cases, 3 clear prompt-clarity patterns — no prompt edits made in `feat-032`):**
  1. **Strict-vs-inclusive runtime off-by-1 (`2` cases):** `en-multi-03` (`"under 90 minutes"` → predicted `89`, expected `90`) and `es-constrained-02` (`"de menos de dos horas"` → predicted `119`, expected `120`). `UNDERSTAND_INSTRUCTIONS` does not specify inclusive vs strict mapping for `"under X"`.
  2. **Schema-bound sentinel year on one-sided bounds (`2` cases):** `en-multi-07` (`"from 1965 or earlier"` → predicted `year_min=1880, year_max=1965`, expected `year_min=null`) and `pt-constrained-01` (`"de 2015 em diante"` → predicted `year_min=2015, year_max=2100`, expected `year_max=null`). Functionally harmless for retrieval, caused by `1880-2100` in the prompt without clarifying that the open side must stay `null`.
  3. **Missed visual-format unmapped constraint (`1` case):** `en-unmapped-03` (`"shot in black and white"` → predicted `unmapped_constraints=[]`, folding it into semantic description rather than listing it as an unmapped hard constraint).

## Verification Evidence
```text
$ uv run --offline poe eval-extraction --write-baseline
Poe => python scripts/eval_extraction.py --write-baseline
Wrote baseline report to /Users/sergio/Sergio/Workspaces/watch-tonight/evals/extraction/baseline.json

Constraint-Extraction Eval (gpt-6-luna, prompt=61c1db668811)
  Cases: 45 (errors: 0)
  Hard limits exact (7 fields): 91.1%
  All fields exact (+unmapped): 88.9%
  Unconstrained zero-FP (12 cases): 100.0%
  English (35): hard=94.3%, all=91.4%, lang_fp=0
  Non-English (10): hard=80.0%, all=80.0%, lang_fp=0
  Operational: tokens=61784 (in=55576, out=6208), cost=$0.003882, retries=0, p50=1776ms, p95=3254ms
  Per-field metrics:
    max_runtime_minutes    acc= 95.6%  P= 87.5%  R= 87.5%  F1= 87.5%  (tp=14 fp=2 fn=2)
    max_intensity          acc=100.0%  P=100.0%  R=100.0%  F1=100.0%  (tp=8 fp=0 fn=0)
    avoid                  acc=100.0%  P=100.0%  R=100.0%  F1=100.0%  (tp=21 fp=0 fn=0)
    year_min               acc= 97.8%  P= 90.9%  R=100.0%  F1= 95.2%  (tp=10 fp=1 fn=0)
    year_max               acc= 97.8%  P= 88.9%  R=100.0%  F1= 94.1%  (tp=8 fp=1 fn=0)
    audience               acc=100.0%  P=100.0%  R=100.0%  F1=100.0%  (tp=7 fp=0 fn=0)
    original_languages     acc=100.0%  P=100.0%  R=100.0%  F1=100.0%  (tp=7 fp=0 fn=0)
    unmapped_constraints   acc= 97.8%  P=100.0%  R= 80.0%  F1= 88.9%  (tp=4 fp=0 fn=1)
  Failed cases (5):
    - en-multi-03 (en): wrong=['max_runtime_minutes']
    - en-multi-07 (en): wrong=['year_min']
    - es-constrained-02 (es): wrong=['max_runtime_minutes']
    - pt-constrained-01 (pt): wrong=['year_max']
    - en-unmapped-03 (en): wrong=['unmapped_constraints']

$ uv run --offline pytest -m live_llm tests/acceptance/test_extraction_eval.py
.                                                                        [100%]
1 passed, 6 deselected in 3.36s

$ uv run --offline poe check
Poe => ruff check src tests scripts evals
All checks passed!
Poe => ruff format --check src tests scripts evals
63 files already formatted
Poe => pyright
0 errors, 0 warnings, 0 informations
Poe => lint-imports
Domain layer is independent KEPT
Application layer depends only on domain KEPT
Contracts: 2 kept, 0 broken.
Poe => pytest -m 'not integration and not live_llm and not live_deploy'
159 passed, 21 deselected in 2.38s
```

## Notes for next session / owner
- **PR gate:** This PR adds `evals/extraction/` and `tests/acceptance/test_extraction_eval.py`, so `pr-gates.yml` requires the owner to add the **`tests-approved`** label before merging.
- **Unverified:** CI run of the pushed `feat-032-extraction-eval` branch; full `uv run poe test-live-llm` across `tests/acceptance/test_real_llm.py` (which needs Docker/Atlas and was unchanged because `feat-032` did not touch `src/`).
- **For `feat-031`:** `uv run poe eval-extraction` now diffs any step-2 prompt changes automatically against `evals/extraction/baseline.json`; the 3 prompt-clarity patterns above (`under X` inclusive rule, open-ended year `null` rule, visual-format unmapped constraints) are easy wins when updating `UNDERSTAND_INSTRUCTIONS` for content limits.
