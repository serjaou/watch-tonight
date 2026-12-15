# Progress

## Now
- **Active feature:** none in progress. `feat-029` (walking skeleton, part 4: real LLM) is done on branch `feat-029-real-llm`; [PR #2](https://github.com/serjaou/watch-tonight/pull/2) waits for owner review, `tests-approved` label (`tests/acceptance/test_real_llm.py` and `evals/deterministic/checks.py` updated), and merge.
- **State:**
  - Walking skeleton (parts 1–4) is complete: `poe serve-atlas` runs `POST /search` with real `gpt-6-luna` via Pydantic AI (`pydantic-ai-slim[openai]` 2.81.0), real `fastembed`, and local Atlas; `poe serve` stays offline with fakes.
  - All 7 acceptance tests in `docs/specs/29-real-llm.md` pass (4 offline in `poe check`, 3 live in `poe test-live-llm`), including `ModelRetry` error feedback verified live on `gpt-6-luna` (steps 2 and 5) and 100% pass on all 6 deterministic evals.
  - `trace.retries` added per stage, and `LanguageModelError` preserves spent `Usage` across failed LLM calls.
  - First Q7 end-to-end latency on Mac (Apple M1, 26 fictional films, local Atlas, 10 queries): HTTP p50 `4.28 s` / p95 `6.58 s`, mean `$0.000474`/query, `0` retries, `10/10` evals. Full details in [feat-029.md](docs/handoffs/feat-029.md).
  - Local Atlas + real embedder integration (`poe test-all`) verified on the Mac (141 passed in 35.8 s; Colima needs `TESTCONTAINERS_DOCKER_SOCKET_OVERRIDE=/var/run/docker.sock`, noted in `docs/conventions.md`).
  - Active window in `feature_list.json`: `feat-027` (chore, ready), `feat-026` (spike), `feat-031`, `feat-019`.
- **Last check:** 2026-12-14, Mac (Apple M1).
  - `uv run poe check` green: ruff, format, pyright 0 errors, lint-imports 2/2, pytest 133 passed (15 deselected).
  - `uv run poe test-all`: 141 passed (3 deselected) with Docker; `uv run poe test-live-llm`: 3 passed.
- **Next step:**
  - After merging `feat-029`: start `feat-027` (chore, ready — reviewer spike checklist, cross-tool review rule, stale-number cleanup, section-link rule).
- **Waiting on owner:**
  - [PR #2](https://github.com/serjaou/watch-tonight/pull/2): review it (including `tests/acceptance/test_real_llm.py` and `evals/deterministic/checks.py`), add the `tests-approved` label, merge. (Owner confirmed on 2026-12-15: Atlas M0 password rotated, and `feat-028` mixed-vector guard ignoring vector-less films approved.)
- **CI on PR #2** (`3ee0df1`): `CI` (`check` and `integration`) passes (`1m14s`); `PR gates` waits for the `tests-approved` label.
- **Unverified:**
  - `poe measure-e2e` on Windows against the 300 seeded real films (optional; Mac measured 26 fictional films).
  - Container image size/memory/cold start on deployment host (`feat-025`) and Atlas M0 at K = 150 (`feat-021`).
  - Remaining items from `feat-012` / `feat-017`: Batch support, aliasing safety, multi-month churn rates.

## Log (newest first, 1 line each; full details in `docs/handoffs/`)
- 2026-12-14 · Mac · Antigravity · `feat-029`: walking skeleton part 4, real `gpt-6-luna` via Pydantic AI; 7/7 acceptance, 10/10 evals, `ModelRetry` live, Q7 p50 4.28s/p95 6.58s, `$0.00047/q`; reviewer 2 (4 + 0) → [feat-029.md](docs/handoffs/feat-029.md)
- 2026-11-30 · Windows · Claude Code · `feat-028`: walking skeleton part 3, real `fastembed` embedder; 6 cases green, `query_embed` adds no prefix, `embed` stage p50 83–92 ms on Windows; reviewer 2 (8 + 1) → [feat-028.md](docs/handoffs/feat-028.md)
- 2026-11-25 · Windows · Claude Code · `feat-030`: walking skeleton part 2, search on local Atlas; 7 integration cases green (Q4 on Windows), all pre-filters + audience verified, 300-film seed; reviewer 2 (13 + 3) → [feat-030.md](docs/handoffs/feat-030.md)
- 2026-11-25 · Windows · Claude Code · `feat-018` follow-up: unknown request fields → 422, top-level availability date (P6), `httpx` kept; 99 tests; reviewer 1 (2 + 4 low) → [feat-018.md](docs/handoffs/feat-018.md)
- 2026-11-25 · Windows · Claude Code · `feat-018`: walking skeleton part 1, `POST /search` end to end in memory; 10 acceptance tests, 6 evals at 100%, 95 tests; reviewer 2 (13 + 3) → [feat-018.md](docs/handoffs/feat-018.md)
- 2026-11-21 · Windows · Claude Code · `feat-017`: churn from two full crawls 5.3 days apart, verified against `/watch/providers` (G7: ≈ 6 leave/day, ≈ 24.5 admitted/day); daily schedule kept → [feat-017.md](docs/handoffs/feat-017.md)
- 2026-11-16 · Windows · Claude Code · `feat-012`: architecture v1 + ADRs 0005–0008, MVP sliced skeleton-first (active window + `docs/backlog.md`), sizing as guides → [feat-012.md](docs/handoffs/feat-012.md)
- 2026-11-16 · Windows · Claude Code · `feat-016`: answered recommendation spike Q1–Q4 (G7 gate 14,478 films, no IMDb/reviews, v1 mirror schema, K=150 hybrid; $0.13) → [feat-016.md](docs/handoffs/feat-016.md)
- 2026-11-16 · Windows · Claude Code · `feat-011`: answered runtime LLM spike Q1–Q6 (`gpt-6-luna` `$0.00067`/query, 0 schema errors; Gemini free tier not usable for EEA users) → [feat-011.md](docs/handoffs/feat-011.md)
- 2026-11-15 · Mac · Antigravity · `feat-010`: answered embedding runtime spike Q1–Q6 (`fastembed` `bge-small-en-v1.5` 384-d: `p50=5.04ms`, `279MB` RSS, `212MB` disk) → [feat-010.md](docs/handoffs/feat-010.md)
- 2026-11-15 · Mac · Antigravity · `feat-008`: answered TMDB terms, rate limits (25.2 req/s), ES/US/BO coverage, and 24.5h provider churn → [feat-008.md](docs/handoffs/feat-008.md)
- 2026-11-15 · Mac · Antigravity · `feat-009`: answered Atlas M0 + `atlas-local` vector search spike Q1–Q5 (`p50=60.5ms`/`p95=120.8ms`, 5-way pre-filter, 20k storage) → [feat-009.md](docs/handoffs/feat-009.md)
- 2026-11-14 · Mac · Antigravity · `feat-015`: split state/log docs into slim index files + per-entry files in `docs/{handoffs,learning,harness-log}/` → [feat-015.md](docs/handoffs/feat-015.md)
- 2026-11-13 · Mac · Antigravity · `feat-006`: added `docs/metrics.md` and `/handoff` process tracking → [feat-006.md](docs/handoffs/feat-006.md)
- 2026-11-13 · Mac · Antigravity · `feat-014`: validated harness with `validate-harness.mjs` (`60/100` → `92/100`) → [feat-014.md](docs/handoffs/feat-014.md)
- 2026-11-13 · Windows · Claude Code · `feat-013`: recorded owner decisions Q8–Q11, posters, zero-cost budget → [feat-013.md](docs/handoffs/feat-013.md)
- 2026-11-13 · Windows · Claude Code · `feat-005`: wrote `docs/architecture.md` v0 and spike question files `08`–`11` → [feat-005.md](docs/handoffs/feat-005.md)
- 2026-11-12 · Mac · Antigravity · `feat-007`: verified `feat-004` Stop hook and native reviewer on the Mac → [feat-007.md](docs/handoffs/feat-007.md)
- 2026-11-12 · Windows · Claude Code · `feat-004`: first Windows session, Claude Code support (ADR 0003), autonomous runs (ADR 0004) → [feat-004.md](docs/handoffs/feat-004.md)
- 2026-11-12 · Mac · Antigravity · `feat-000`: end-to-end harness dry run (mood prompt validator P4) → [feat-000.md](docs/handoffs/feat-000.md)
- 2026-11-11 · Mac · Antigravity · `feat-001`: repo skeleton, `pyproject.toml`, layers, CI, and core harness v0 → [feat-001.md](docs/handoffs/feat-001.md)
