# Progress

## Now
- **Active feature:** none in progress. `feat-027` (chore: reviewer spike checklist, cross-tool review rule, stale-number cleanup, step headings) is done on branch `feat-027-reviewer-checklist-cleanup`; [PR #3](https://github.com/serjaou/watch-tonight/pull/3) is open. `feat-029` ([PR #2](https://github.com/serjaou/watch-tonight/pull/2)) was merged on 2026-12-15 at 15:02 UTC; CI on `main` (`8e9aae8`) passed.
- **State:**
  - `feat-027` is documentation and harness rules only, no code. Details, owner decisions to confirm and the mistakes the reviewer caught are in [feat-027.md](docs/handoffs/feat-027.md).
  - The reviewer has a "Spikes and design documents" checklist. Spikes and design documents now need a second review on the other machine's tool before merge (AGENTS.md, Workflow; [ADR 0004](docs/decisions/0004-autonomous-task-runs-owner-gates.md), decision 6). The process has not been run yet.
  - `docs/metrics.md` §1.4 is links only; each query step in `docs/architecture.md` §3 has its own heading; `/spec` links references to sections.
  - Walking skeleton (`feat-018`, `feat-030`, `feat-028`, `feat-029`) is complete: `poe serve-atlas` runs `POST /search` with real `gpt-6-luna`, real `fastembed` and local Atlas.
  - Active window in `feature_list.json`: `feat-026` (spike, questions ready), `feat-031`, `feat-019`.
- **Last check:** 2026-12-15, Windows. `uv run poe check` green: ruff, format, pyright 0 errors, lint-imports 2/2, pytest 133 passed (15 deselected). All 59 links added in `feat-027` resolve.
- **Next step:**
  - After merging `feat-027`: start `feat-026` (spike on quality and notability signals; its questions are in `docs/spikes/26-quality-and-notability-signals.md`). It is a spike, so it will be the first task to need the cross-tool review.
- **Waiting on owner:**
  - Review and merge [PR #3](https://github.com/serjaou/watch-tonight/pull/3). Confirm or change the cross-tool close-out I chose (the other tool fixes, pushes, records and clears the waiting line; [feat-027.md](docs/handoffs/feat-027.md), "Decisions I made"). Optionally run `/review` on this branch in Antigravity.
  - Refine `feat-019` once `feat-026` is answered (`feat-031` and `feat-019` both depend on its answers, so a spec now would be rewritten).
- **CI on [PR #3](https://github.com/serjaou/watch-tonight/pull/3)** (`3b278f4`): `CI` (`check`, `integration`) and `PR gates` all passed.
- **Unverified:**
  - Review round 2's fixes were not re-reviewed (2-round limit); links and `poe check` were re-run.
  - `poe measure-e2e` on Windows against the 300 seeded real films (optional; Mac measured 26 fictional films).
  - Container image size/memory/cold start on deployment host (`feat-025`) and Atlas M0 at K = 150 (`feat-021`).
  - Remaining items from `feat-012` / `feat-017`: Batch support, aliasing safety, multi-month churn rates.

## Log (newest first, 1 line each; full details in `docs/handoffs/`)
- 2026-12-15 · Windows · Claude Code · `feat-027`: reviewer spike checklist, cross-tool review rule (ADR 0004), stale-number cleanup, step headings, `/spec` link rule; reviewer 2 (7 + 8); caught 3 unsupported claims of my own → [feat-027.md](docs/handoffs/feat-027.md)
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
