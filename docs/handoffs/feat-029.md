# Handoff: `feat-029` — Walking skeleton, part 4: real LLM

- **Type:** `feature` · spec [docs/specs/29-real-llm.md](../specs/29-real-llm.md) (approved 2026-12-14)
- **Date:** 2026-12-14
- **Machine · Tool:** Mac (Apple M1, macOS 26.6.2) · Antigravity
- **Stop-gate blocks:** `0`
- **Reviewer (rounds / findings):** `2 (4 + 0)`. Round 1 found 2 medium and 2 low issues:
  - medium: `scripts/measure_e2e.py` needed UTF-8 stdout reconfiguration for Windows (`cp1252`), an empty-catalogue guard before making paid OpenAI calls, and `try ... finally: await llm.aclose()` covering setup;
  - low: early empty-candidates return in `PydanticAILanguageModel.pick_and_pitch`, plus offline unit tests for whitespace API keys, `create_openai_language_model` factory wiring, `year_min > year_max` Pydantic retry, `SearchMovies` step-2 final guard / usage logging, and skipped step-5 `trace.retries`.

  Round 2 returned **No findings**.
- **Escaped / owner fixes:** `0`

## Summary & Outcome
- **What works:**
  - The walking skeleton is complete end to end: `POST /search` runs with the real OpenAI `gpt-6-luna` LLM (`PydanticAILanguageModel`), the real `fastembed` embedder (`FastEmbedEmbedder`), and real local Atlas (`MongoCatalogue`).
  - `uv run poe serve-atlas` wires `PydanticAILanguageModel` by default and fails fast at startup when `OPENAI_API_KEY` is missing; `uv run poe serve` stays offline in memory with fakes, and `create_atlas_app` stays injectable for existing tests.
  - Step-2 and step-6 checks run as Pydantic AI `@agent.output_validator`s raising `ModelRetry` (1 retry with the error fed back), verified both offline (`FunctionModel`) and live against real `gpt-6-luna`.
  - Cosmetic step-2 overflow (>3 tones, >5 themes, duplicates, surrounding whitespace) is normalized deterministically in `domain/output_checks.py` (`normalize_intent`) without wasting a retry.
  - Spent tokens, cost, and validation retries survive failures: `LanguageModelError` carries `Usage` (with `retries`), captured from Pydantic AI's mutated `RunUsage` even when `agent.run` raises `UnexpectedModelBehavior` or an API error. Step 5 failure preserves spent usage and retries in `trace` on *Results without pitches*; step 2 failure logs them before raising `ServiceUnavailableError`.
  - `Trace` now reports per-stage `retries` (`{"understand": int}` when step 5 is skipped, `{"understand": int, "pick_and_pitch": int}` when step 5 runs), enforced by `evals/deterministic/checks.py` (owner-approved edit; PR needs the `tests-approved` label).
- **All 7 acceptance tests of the spec pass** (`tests/acceptance/test_real_llm.py`):
  - Offline (`poe check`, $0): step-6 retry with error feedback + combined usage; step-5 double failure → `results_without_pitches` keeping spent usage; step-2 retry + cosmetic normalization + double failure → 503; `serve-atlas` fail-fast without `OPENAI_API_KEY`.
  - Live (`poe test-live-llm`, real `gpt-6-luna` + `FastEmbedEmbedder` + local Atlas): end-to-end English + Spanish searches; all 6 deterministic evals at 100% across 8 diverse queries; `ModelRetry` error feedback verified live in both step 2 and step 5 (`retries == 1`).
- **Mac Docker verification (`PROGRESS.md` pending item):** `uv run poe test-all` passed all **141 tests** (unit + offline acceptance + Atlas local + real embedder integration) on this Mac in 35.80 s using `TESTCONTAINERS_DOCKER_SOCKET_OVERRIDE=/var/run/docker.sock` for Colima.
- **New dependency:** `pydantic-ai-slim[openai]` (`2.81.0`, bringing `openai` `3.69.0`), required by [ADR 0006](../decisions/0006-runtime-llm-openai-pydantic-ai.md), pinned in `uv.lock`.
- **Owner decisions (2026-12-14):**
  - `trace.retries` added as per-stage counts and `evals/deterministic/checks.py` updated accordingly;
  - `LanguageModelError` carries `Usage` + `retries` across failure paths;
  - live OpenAI tests use a separate `@pytest.mark.live_llm` marker (`poe test-live-llm`, excluded from `poe check`, `poe test-all`, and CI, failing fast without `OPENAI_API_KEY`);
  - `poe serve-atlas` switches to the real OpenAI adapter by default.

## Measurements (Mac Apple M1, 2026-12-14)
- **Machine:** Apple M1, macOS 26.6.2 (arm64), Python 3.13.11, `pydantic-ai-slim` 2.81.0, `openai` 3.69.0.
- **Catalogue:** `fictional_26` (26 committed fictional films in `tests/acceptance/real_llm_fixtures.py` on `mongodb-atlas-local` 8.0.38, because `spikes/16-recommendation/pool_b_profiles.jsonl` is gitignored/Windows-only). `scripts/measure_e2e.py` also runs directly against the 300 seeded real films when invoked without `--fictional`.
- **Command:** `TESTCONTAINERS_DOCKER_SOCKET_OVERRIDE=/var/run/docker.sock uv run poe measure-e2e --fictional` (10 diverse queries: English, Spanish, French, Japanese, explicit UI + text constraints, kids audience, vague prompt, unmapped `"no spiders"`).

| Metric (n = 10 queries, `gpt-6-luna`) | p50 | p95 | min | max |
|---|---:|---:|---:|---:|
| **End-to-end HTTP total** (Q7) | **4,282.76 ms** | **6,584.41 ms** | 3,844.43 ms | 6,584.41 ms |
| `understand` (step 2, LLM) | 1,588.23 ms | 3,471.85 ms | 1,441.52 ms | 3,471.85 ms |
| `embed` (step 3a, `fastembed` M1) | 16.67 ms | 20.10 ms | 13.20 ms | 20.10 ms |
| `retrieve` (step 3b, local Atlas) | 19.77 ms | 104.93 ms | 15.26 ms | 104.93 ms |
| `freshness` (step 3c) | 2.27 ms | 3.54 ms | 1.58 ms | 3.54 ms |
| `check` (step 4) | 0.06 ms | 0.09 ms | 0.03 ms | 0.09 ms |
| `pick_and_pitch` (step 5, LLM) | 2,596.64 ms | 3,059.82 ms | 2,200.89 ms | 3,059.82 ms |

- **Tokens, cost & retries (10-query benchmark):**
  - Total tokens: `37,064` input / `4,015` output (mean `3,706.4` input / `401.5` output per query).
  - Total benchmark cost: **`$0.004736`** (**`$0.000474`/query**, ≈ `$0.47` per 1,000 queries; slightly cheaper than spike 11's `$0.00067` because step 5 now receives up to 25 candidates instead of 40 and benefits from OpenAI prompt caching on repeated instructions).
  - Validation retries: `0` in `understand`, `0` in `pick_and_pitch` across all 10 queries.
  - Deterministic evals: **10/10 passed** (0 violations across all 6 checks). `q05_en_unmapped` produced `We couldn't apply: no spiders` (Q18).
  - Estimated total OpenAI spend for the entire `feat-029` session (3 live acceptance tests + 10-query benchmark, ~22 queries total): **≈ `$0.01`** (well under the `$0.02–$0.05` estimate).
- **By eye (3 sample queries from `samples_by_eye`):**
  - `q01_en_light_romcom`: *Rainy Day Bookshop*, *Sunday on the Rooftop*, *Tea for Two Strangers*, *Neon Ramen Midnight*, *The Paper Boat Club*. All 5 pitches describe only the film (setting, tone, banter, pace); 0 user references (P2).
  - `q02_en_tense_no_gore`: *Vault Seven*, *Signal at Platform Four*, *The Glass Alibi*, *Whispers Under the Floorboards*, *Echoes of Tomorrow*. All under 120 min, no `gore` films (*The Red Butcher of Hollow Creek* and *The Last Trench* excluded), all 5 pitches strictly about the film (P2).
  - `q06_es_light_short` (Spanish input): *Campfire Chorus*, *Lanterns Over Maple Street*, *The Paper Boat Club*, *Sunday on the Rooftop*, *Pip and the Moonlit Meadow*. All under 100 min, no `violence`, English pitches grounded in the film data (P2, Q9).

## Notes for later features
- **Mac + Colima + `testcontainers`:** Colima exposes its host socket at `~/.colima/default/docker.sock`, which `testcontainers`'s Ryuk container cannot bind-mount inside the VM. Set `TESTCONTAINERS_DOCKER_SOCKET_OVERRIDE=/var/run/docker.sock` when running `poe test-all`, `poe test-live-llm`, or `poe measure-e2e --fictional` on macOS with Colima (recorded in `docs/conventions.md`).
- **Windows Q7 re-run (optional):** running `uv run poe measure-e2e` on Windows against the 300 seeded real films will measure full 25-candidate real-profile prompt latency too; `fictional_26` already has 25 streamable candidates on `ES:8`/`ES:337` so prompt size is representative, while Atlas M0 K = 150 latency on 14.5k films is measured in `feat-021`.
- **Pydantic AI v2.81 notes:** `NativeOutput` sends `ModelRetry` feedback as a `UserPromptPart` in subsequent `ModelRequest`s (and `RetryPromptPart` is deprecated in favor of `RetryFeedbackPart`). `PYDANTIC_AI_NO_BANNER=1` and `PYDANTIC_AI_NO_VERSION_CHECK=1` are set before import in `src/watch_tonight/infra/llm.py`.

## Verification Evidence
```text
$ uv run poe check   (2026-12-14, Mac Apple M1, post-review round 2)
Poe => ruff check src tests scripts evals
All checks passed!
Poe => ruff format --check src tests scripts evals
52 files already formatted
Poe => pyright
0 errors, 0 warnings, 0 informations
Poe => lint-imports
Analyzed 26 files, 49 dependencies.
Domain layer is independent KEPT
Application layer depends only on domain KEPT
Contracts: 2 kept, 0 broken.
Poe => pytest -m 'not integration and not live_llm'
133 passed, 15 deselected in 2.28s

$ TESTCONTAINERS_DOCKER_SOCKET_OVERRIDE=/var/run/docker.sock uv run poe test-all   (2026-12-14, Mac)
Poe => pytest -m 'not live_llm'
141 passed, 3 deselected in 35.80s

$ TESTCONTAINERS_DOCKER_SOCKET_OVERRIDE=/var/run/docker.sock uv run poe test-live-llm   (2026-12-14, Mac)
Poe => pytest -m live_llm
...                                                                      [100%]
3 passed, 141 deselected in 141.94s (0:02:21)

$ TESTCONTAINERS_DOCKER_SOCKET_OVERRIDE=/var/run/docker.sock uv run poe measure-e2e --fictional   (2026-12-14, Mac)
queries_run: 10 | deterministic_evals: 10/10 passed (0 failures) | retries_total: {understand: 0, pick_and_pitch: 0}
http_ms: p50=4282.76, p95=6584.41, min=3844.43, max=6584.41
stages_ms p50/p95: understand 1588.23/3471.85, embed 16.67/20.1, retrieve 19.77/104.93,
                   freshness 2.27/3.54, check 0.06/0.09, pick_and_pitch 2596.64/3059.82
tokens: total 37064 in / 4015 out (mean 3706.4 / 401.5) | cost_usd: total 0.004736 (mean 0.000474)
```
