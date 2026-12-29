# Handoff: `feat-031` — Content limits in the search: genre, director, main cast, keyword flags

- **Type:** `feature` · spec [docs/specs/31-content-limits.md](../specs/31-content-limits.md) (approved 2026-12-27)
- **Date:** 2026-12-28
- **Machine · Tool:** Mac (Apple M1, Darwin arm64) · Antigravity
- **Stop-gate blocks:** `0`
- **Reviewer (rounds / findings):** `2 (4 + 0)`.
  - Round 1 found 4 issues: (1) Atlas Local integration fixture (`501–504`) lacked distractor films passing `runtime <= 110` and `audience="kids"` to isolate `genres_required` (`AND`), `content_flags` (`AND`), `directors_normalized` (`OR`), `cast_normalized` (`OR`), and `exclude_ids`; (2) `docs/architecture.md` §3 step 3 placed the new `feat-031` bullet above `feat-030`'s "all the filters above" bullet, misattributing `feat-031`'s pre-filters to `feat-030`; (3) missing unit tests for `scorer.py` content-field mismatch/soft-vs-hard separation, `check_golden_coverage` content violations, and multi-value `$eq` clauses in `build_prefilter`; (4) `docs/metrics.md` §1.3 dated the baseline `2026-12-27` while `evals/extraction/baseline.json` recorded `run_at_utc` on `2026-12-28`. All 4 fixed (and the updated distractor Atlas integration test re-run green).
  - Round 2 returned `No findings`.
- **Escaped / owner fixes:** `0`

## Summary & Outcome
- **Closed vocabulary & pure domain helpers (`domain/vocabulary.py`, `domain/content.py`):**
  - Added `TmdbGenre` (19 standard TMDB genres) and `ContentFlag` (all 6 spike-26 flags: `based_on_true_story`, `christmas`, `time_travel`, `heist`, `courtroom`, `sports`).
  - Added `normalize_person_name` (Unicode NFD accent stripping + casefold + whitespace collapse) and `derive_content_flags` (deterministic TMDB keyword rules matching spike 26 Q7).
- **Mirror fields, intent, filtering & ranking (`domain/movie.py`, `domain/intent.py`, `domain/output_checks.py`, `domain/limits.py`, `infra/tmdb_mapping.py`, `infra/mongodb.py`, `infra/llm.py`):**
  - Added `Movie.content_flags` (derived automatically in `movie_from_bundle`); kept `profile_text` strictly profile-only ([ADR 0007](../decisions/0007-embeddings-fastembed-profile-template.md) unchanged).
  - Added 5 fields to `QueryIntent`: `genres_required`, `genres_preferred`, `directors`, `cast`, `content_flags`. `normalize_intent` deduplicates all lists (people by normalized name) and strips any genre overlap from `genres_preferred`.
  - Updated `UNDERSTAND_INSTRUCTIONS` with spike-26 content-field rules, explicit non-empty `semantic_description` for people-only queries, and `feat-032`'s 3 prompt-clarity fixes (`under X` inclusive runtime, `null` open side on one-sided years, visual-format unmapped constraints); included `Directors` and `Cast` in step-5 `_candidate_block`.
  - Enforced multi-value rules in both step 3 (Atlas `$vectorSearch` pre-filters over 13 `FILTER_PATHS`, adding `genres`, `content_flags`, `directors_normalized`, `cast_normalized`) and step 4 (`domain/limits.py`): `genres_required` (`AND`), `content_flags` (`AND`), `directors` (`OR`, normalized), `cast` (`OR`, normalized + co-match count priority in step 4), plus `+0.05` per matched `genres_preferred` boost in step 4 without filtering.
- **Protected evals & design docs:**
  - Extended `evals/deterministic/checks.py` (`check_limits_as_applied`) independently for `genres_required`, `directors`, `cast`, and `content_flags`.
  - Extended `evals/extraction/` (`schema.py`, `scorer.py`, `runner.py`, `golden.json` → 60 cases with 15 new content-limit cases pre-approved by the owner for PR review, and `baseline.json`).
  - Updated [ADR 0005](../decisions/0005-closed-vocabulary-mirror-schema.md), [docs/architecture.md](../architecture.md) (§3 steps 2/3/4 and §5 data model), and [docs/metrics.md](../metrics.md) (§1.3).
- **All 8 acceptance tests pass** (`tests/acceptance/test_content_limits.py`): 6 offline in `poe check`, 1 Atlas Local `integration` test in `poe test-all` (re-verified after adding round-1 distractors), and 1 `live_llm` test on real `gpt-6-luna`. Plus 10 unit tests in `tests/unit/test_content_limits_unit.py`.

## Extraction Eval Results (`gpt-6-luna`, 2026-12-28, Mac Apple M1)

### Step 1: Zero-regression check on `feat-032`'s untouched 45-case golden set
- Ran `uv run --offline poe eval-extraction` *before* adding content cases (`prompt_sha256`: `6197af79da89...`, `$0.004937`, `0` errors, `0` retries):
  - **Hard limits exact (7 v1 fields):** `91.1%` → **`97.8%`** (**`+6.7pp`**)
  - **All fields exact (+ `unmapped_constraints`):** `88.9%` → **`95.6%`** (**`+6.7pp`**)
  - **Unconstrained zero-FP (`12` cases):** **`100.0%`** (`0.0pp`)
  - **English (`35`):** `94.3%` → **`97.1%`** (`+2.9pp`) · **Non-English (`10`):** `80.0%` → **`100.0%`** (**`+20.0pp`**)
  - **Improvements (`5`):** all 5 `feat-032` misses fixed (`en-multi-03`, `en-multi-07`, `es-constrained-02`, `pt-constrained-01`, `en-unmapped-03`); `max_runtime_minutes`, `year_min`, `year_max`, `avoid`, `audience`, and `original_languages` all reached `100.0%`.
  - **Regressions (`2`):** `en-multi-08` (`max_intensity` `None` vs `[1, 2, 3]`), `en-tricky-negation-01` (emitted `unmapped_constraints: ["adult-oriented"]`).

### Step 2: Updated 60-case baseline (`evals/extraction/baseline.json`)
- **Artifact:** `evals/extraction/baseline.json` (`run_at_utc`: `2026-12-28T02:10:40.103607+00:00`, `prompt_sha256`: `6197af79da89ed83ba2dafd656f5616724481f8409e6770129bf577098183b70`, `60` cases, `0` errors, `0` retries).
- **Headline & slices:**
  - **Hard limits exact (11 fields):** **`98.3%`** (`59/60`)
  - **All fields exact (+ `genres_preferred` & `unmapped_constraints`):** **`85.0%`** (`51/60`)
  - **Unconstrained zero-FP (`14` cases):** **`100.0%`** (`14/14`)
  - **English (`49`):** hard **`98.0%`** (`48/49`), all **`87.8%`**, `original_languages` FPs `0`
  - **Non-English (`11`):** hard **`100.0%`** (`11/11`), all **`72.7%`**, `original_languages` FPs `0`
- **Operational:** `126,537` tokens (`117,051` in, `9,486` out; `2,108.95` mean/case), **`$0.005957`** total (`$0.000099`/case), `0` retries, latency **p50 `1,805.83 ms`**, **p95 `3,007.60 ms`** (total session OpenAI spend across both runs + live test: `~$0.012`).

| Field | Accuracy | Precision | Recall | F1 | TP / FP / FN |
|---|---:|---:|---:|---:|---|
| `max_runtime_minutes` | 100.0% | 100.0% | 100.0% | 100.0% (`1.0`) | 18 / 0 / 0 |
| `max_intensity` | 98.3% | 100.0% | 87.5% | 93.3% (`0.933333`) | 7 / 0 / 1 |
| `avoid` | 100.0% | 100.0% | 100.0% | 100.0% (`1.0`) | 22 / 0 / 0 |
| `year_min` | 100.0% | 100.0% | 100.0% | 100.0% (`1.0`) | 12 / 0 / 0 |
| `year_max` | 100.0% | 100.0% | 100.0% | 100.0% (`1.0`) | 9 / 0 / 0 |
| `audience` | 100.0% | 100.0% | 100.0% | 100.0% (`1.0`) | 8 / 0 / 0 |
| `original_languages` | 100.0% | 100.0% | 100.0% | 100.0% (`1.0`) | 7 / 0 / 0 |
| `genres_required` | 100.0% | 100.0% | 100.0% | 100.0% (`1.0`) | 4 / 0 / 0 |
| `directors` | 100.0% | 100.0% | 100.0% | 100.0% (`1.0`) | 4 / 0 / 0 |
| `cast` | 100.0% | 100.0% | 100.0% | 100.0% (`1.0`) | 3 / 0 / 0 |
| `content_flags` | 100.0% | 100.0% | 100.0% | 100.0% (`1.0`) | 7 / 0 / 0 |
| `genres_preferred` *(boost)* | 88.3% | 83.3% | 100.0% | 90.9% (`0.909091`) | 40 / 8 / 0 |
| `unmapped_constraints` | 98.3% | 83.3% | 100.0% | 90.9% (`0.909091`) | 5 / 1 / 0 |

- **Failure notes (9 cases):** only **1** hard-limit miss (`en-multi-08`: `max_intensity=None` instead of `[1, 2, 3]` on *"nothing scary"*); 1 soft `unmapped_constraints` FP (`en-tricky-negation-01`: `"adult-oriented"`); 7 `genres_preferred` extra-genre FPs (`R=100%`, `40/40`, extra implied genres like `"funny"` → `Comedy`, `"Krimi"` / `"crime heist with a twist"` → `+Thriller`, `"deportes basada en historia real"` → `Drama`, `"neo-noir"` → `Crime, Thriller`).

## Verification Evidence
```text
$ uv run --offline poe check
Poe => ruff check src tests scripts evals
All checks passed!
Poe => ruff format --check src tests scripts evals
66 files already formatted
Poe => pyright
0 errors, 0 warnings, 0 informations
Poe => lint-imports
Domain layer is independent KEPT
Application layer depends only on domain KEPT
Contracts: 2 kept, 0 broken.
Poe => pytest -m 'not integration and not live_llm and not live_deploy'
175 passed, 23 deselected in 2.25s

$ TESTCONTAINERS_DOCKER_SOCKET_OVERRIDE=/var/run/docker.sock uv run --offline poe test-all
187 passed, 9 deselected in 64.34s (0:01:04)

$ TESTCONTAINERS_DOCKER_SOCKET_OVERRIDE=/var/run/docker.sock uv run --offline pytest -m integration tests/acceptance/test_content_limits.py
1 passed, 7 deselected in 14.53s

$ uv run --offline pytest -m live_llm tests/acceptance/test_content_limits.py
1 passed, 7 deselected in 7.74s
```

## Notes for next session / owner
- **PR gate:** This PR edits `evals/deterministic/checks.py`, `evals/extraction/*`, `tests/acceptance/walking_skeleton_fixtures.py`, and adds `tests/acceptance/test_content_limits.py`, so `pr-gates.yml` requires the owner to add the **`tests-approved`** label before merging. Please also review the 15 new content-limit cases in `evals/extraction/golden.json` (pre-approved for PR review).
- **Cloud Run / Atlas M0 note:** The deployed 300-film cloud Atlas M0 cluster (`feat-034`) has not been re-seeded yet; when `feat-031` merges to `main`, `Deploy API` will deploy the new API code (`FILTER_PATHS` now includes 4 new paths), so re-running `scripts/seed_skeleton.py --allow-remote` against Atlas M0 will add `content_flags`/`directors_normalized`/`cast_normalized` and rebuild `movies_vector` with all 13 filter paths before searching with content limits on the public URL!
- **Unverified:** CI run of `feat-031-content-limits`, full `poe test-live-llm` across `test_real_llm.py`, and re-seeding the live Atlas M0 300-film cluster with the 4 new filter paths.

## Escaped after merge (2026-12-29)
The cloud M0 database wasn't re-seeded after this merge (the note above lists it under *Unverified*). From the deploy on 2026-12-28 to 2026-12-29 01:19 UTC, live searches with a content limit failed with *Service unavailable*. Fixed by a re-seed; detail and lesson in the [harness log](../harness-log/2026-12-29-feat-031-cloud-database-not-migrated.md).
