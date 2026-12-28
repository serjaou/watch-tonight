# Handoff: `feat-019` — Profile design and owner-rated sample

- **Type:** `feature` · spec [docs/specs/19-profile-design.md](../specs/19-profile-design.md) (approved 2026-12-27)
- **Date:** 2026-12-28
- **Machine · Tool:** Mac (Apple M1, Darwin arm64) · Antigravity
- **Stop-gate blocks:** `1` *(Stop hook ran while waiting on a background live eval with 6 unused imports in `infra/llm.py`; fixed immediately)*
- **Reviewer (rounds / findings):** `2 (6 + 0)`.
  - Round 1 found 6 issues (3 medium, 3 low): (1) no film in `sample.json` was actually uncertified on TMDB (`US=None, ES=None`), so the Q16 fallback path wasn't exercised; (2) 3 films (`161`, `120467`, `546554`) allowed `intensity <= 2` with `required=[]` while setting `kids_safe_if_uncertified: false`, plus `77338 The Intouchables` (`US=R`) was marked kids-safe; (3) `docs/metrics.md` cited the `spike16` A/B delta before the handoff existed and framed the sample as owner-rated instead of provisional pending PR review; (4) missing upper-bound `check_profile` assertions, non-profile `source_hash` invariance in acceptance test 2, numeric deltas in acceptance test 6, and failing `themes_ok` unit tests; (5) `--refresh-bundles` combined with `--limit` wiped unrequested movies from the local bundle cache; (6) `check_profile` didn't flag mixed blank theme entries. All 6 fixed (swapped `16859` → genuinely uncertified `676685 Panda Bear in Africa`, added `ExpectedProfile` kids-safety consistency validator, re-ran both `p1` baseline and `spike16` A/B on the updated 30-film sample).
  - Round 2 returned `No findings`.
- **Escaped / owner fixes:** `0`

## Summary & Outcome
- **Anchored closed vocabulary (`domain/vocabulary.py`):** kept all v1 enum values unchanged and added single-source anchored definition maps (`VIEWING_EFFORT_DEFINITIONS`, `INTENSITY_DEFINITIONS`, `PACING_DEFINITIONS`, `TONE_DEFINITIONS`, `ENDING_FEEL_DEFINITIONS`, `HUMOR_STYLE_DEFINITIONS`, `CONTENT_WARNING_DEFINITIONS`) plus `format_anchored_definitions` and `format_inline_definitions`.
- **No `evidence` field (`docs/architecture.md` §5):** recorded the owner decision keeping `Profile` at the exact 9 v1 fields.
- **Offline profiling port, checks & idempotency (`domain/profiling.py`, `domain/output_checks.py`, `domain/ports.py`, `infra/tmdb_mapping.py`, `infra/llm.py`):**
  - Added `PROFILE_PROMPT_VERSION = "p1"`, `ProfileInput` (with `ProfileInput.from_movie`), `canonical_profile_input`, and `compute_profile_source_hash` (deterministic 64-char SHA-256 ignoring `*stinger` keywords, `NR` ratings, whitespace, and non-profile fields).
  - Added `normalize_profile` and `check_profile` (`1..3` tones, `1..5` non-blank themes, `1..400`-char summary).
  - Added ISP-separated `MovieProfiler` protocol + `GeneratedProfile` in `domain/ports.py`, `profile_input_from_bundle` in `infra/tmdb_mapping.py`, and `PydanticAIMovieProfiler` + `create_openai_movie_profiler` in `infra/llm.py` (`gpt-6-luna`, `NativeOutput(Profile)`, `reasoning_effort="none"`, `retries=1` with `ModelRetry`, preserving spent `Usage` on `LanguageModelError`).
  - Wired the shared anchored definitions into both `PROFILE_INSTRUCTIONS` (`p1`) and Step 2's `UNDERSTAND_INSTRUCTIONS`.
- **Profile-quality eval & CLI (`evals/profile/`, `scripts/eval_profile.py`, `pyproject.toml`, `docs/conventions.md`, `docs/metrics.md`):**
  - Added `schema.py`, `scorer.py`, `runner.py`, `sample.json` (30 films, provisional agent-drafted labels pending owner review on PR; includes genuinely uncertified `676685 Panda Bear in Africa` with `US=None, ES=None`), `baseline.json` (strictly TMDB-terms-safe — zero TMDB text or LLM `summary` prose), and `uv run poe eval-profile` (`--prompt p1|spike16`, `--write-baseline`, local `.cache/evals/` bundle cache & full summaries for owner spot-check).
- **All 9 acceptance tests pass** (`tests/acceptance/test_profile_design.py`: 8 offline in `poe check`, 1 `@pytest.mark.live_llm` smoke test on 2 fictional `ProfileInput` fixtures) plus 8 unit tests in `tests/unit/test_profile_design_unit.py`.

## Live Eval Results (`gpt-6-luna`, 2026-12-28, Mac Apple M1)

### 1. Profile-quality baseline (`p1`) vs. Spike 16 unanchored (`spike16`) on `evals/profile/sample.json` (30 films, provisional pending owner PR review)
- **`p1` committed baseline:** `evals/profile/baseline.json` (`run_at_utc`: `2026-12-28T05:10:31.656738+00:00`, `prompt_sha256`: `2b942e32fc02...`, `0` errors, `0` retries).
- **`spike16` A/B run:** local `.cache/evals/profile_spike16_20261228T051111Z.json` (`prompt_sha256`: `ce5ef483a1dc...`, `0` errors, `0` retries).

| Metric | `p1` (anchored) | `spike16` (unanchored) | Delta (`p1` vs `spike16`) |
|---|---:|---:|---:|
| All 7 structured fields match | **83.3%** (`25/30`) | 76.7% (`23/30`) | **+6.7pp** |
| `intensity` exact / within-1 / MAE | **96.7%** / 100.0% / **0.03** | 86.7% / 100.0% / 0.13 | **+10.0pp** exact |
| `viewing_effort` agreement | **100.0%** | 93.3% | **+6.7pp** |
| `viewing_effort` spread (`cb/easy/eng/dem`) | **1 / 11 / 12 / 6** *(all 4 used)* | 0 / 13 / 14 / 3 *(0 `cb`)* | fixed collapse |
| `pacing` / `humor_style` / `tone` | **100.0%** / **100.0%** / **100.0%** | 100.0% / 100.0% / 100.0% | 0.0pp |
| `tone` coverage (`cozy` count) | **17/17** (`cozy=3`, `epic=2`) | 16/17 (`cozy=2`, `epic=0`) | +1 tone |
| `ending_feel` agreement | 93.3% | 96.7% | -3.3pp |
| `content_warnings` acc / P / req R / F1 | 93.3% / 95.7% / **95.0%** / **95.4%** | 93.3% / 100.0% / 90.0% / 94.7% | **+5.0pp** req R / **+0.7pp** F1 |
| Q16 kids-safety FNs | 1 (`The Intouchables`, `US=R`) | 0 | +1 *(guarded by `US=R` cert in search)* |
| Deterministic summary / themes checks | **100.0%** / 100.0% | 96.7% / 100.0% | **+3.3pp** summary |
| Cost (30 films) | **`$0.003336`** | `$0.004184` | **-20%** *(OpenAI prompt cache > 1,024 tok)* |
| Latency p50 / p95 | `1,894 ms` / `3,003 ms` | `1,910 ms` / `3,574 ms` | faster tail |

- **`p1` misses (`5/30`):** `8392 My Neighbor Totoro` (`intensity` 2 vs `[1]`), `12 Finding Nemo` (`content_warnings`), `77338 The Intouchables` (`content_warnings` omitted `strong_language` on this run → `kids_safety_fn`, though TMDB `US=R` blocks it in Q16 tier 1), `161 Ocean's Eleven` (`ending_feel`), `129 Spirited Away` (`ending_feel`). Genuinely uncertified `676685 Panda Bear in Africa` (`US=None, ES=None`) passed 7/7 fields cleanly.
- **Note on OpenAI prompt caching:** `p1` uses more input tokens (`59,384` vs `21,974`) but is **20% cheaper** (`$0.003336` vs `$0.004184`) because its anchored system instructions cross OpenAI's 1,024-token automatic prefix-cache threshold (`$0.01/1M` cached input vs `$0.10/1M` uncached).

### 2. Step-2 zero-regression check (`eval_extraction.py`, 60 golden cases)
- Initial trailing-block version of `UNDERSTAND_INSTRUCTIONS` regressed hard limits `-6.7pp` (`98.3%` → `91.7%`), caught immediately by `eval-extraction`.
- Tightened the shared definitions in `domain/vocabulary.py` and inlined them cleanly in `UNDERSTAND_INSTRUCTIONS` (`prompt_sha256`: `da52072771c1...`):
  - **Hard limits exact (11 fields):** **`100.0%`** (`60/60`, **`+1.7pp`** vs `feat-031`'s `98.3%` baseline; every hard-limit field `100.0%` P/R/F1)
  - **All fields exact (+preferred/unmapped):** **`85.0%`** (`0.0pp` delta)
  - **Unconstrained zero-FP (`14` cases):** **`100.0%`** (`14/14`)
  - **English (`49`):** `100.0%` hard / `89.8%` all (`0` lang FPs) · **Non-English (`11`):** `100.0%` hard / `63.6%` all (`0` lang FPs)
  - **Operational:** `174,607` tokens, `$0.006965`, `0` retries, p50 `1,853 ms`, p95 `2,373 ms`.
- **Total session OpenAI spend:** `~$0.036` across all profiling/A-B runs, 3 extraction-eval runs, and the live acceptance smoke test.

## Verification Evidence
```text
$ .venv/bin/ruff check src tests scripts evals && .venv/bin/ruff format --check src tests scripts evals && .venv/bin/pyright --pythonpath .venv/bin/python && .venv/bin/lint-imports && .venv/bin/pytest -m 'not integration and not live_llm and not live_deploy'
All checks passed!
74 files already formatted
0 errors, 0 warnings, 0 informations
Domain layer is independent KEPT
Application layer depends only on domain KEPT
Contracts: 2 kept, 0 broken.
191 passed, 24 deselected in 2.94s

$ .venv/bin/pytest -m live_llm tests/acceptance/test_profile_design.py
1 passed, 8 deselected in 5.61s
```
*(Offline `poe` commands were invoked directly via `.venv/bin/` because the local sandbox blocks network access when `uv run` attempts to rebuild `hatchling`; the exact same 5 `poe check` commands ran in order.)*
