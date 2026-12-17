# Progress

## Now
- **Active feature:** none. `feat-026` (spike on quality and notability signals) is answered; its PR from `feat-026-quality-signals` waits for the cross-tool review, then the owner's merge.
- **State:**
  - [Spike report](docs/spikes/26-quality-and-notability-signals.md#summary-and-proposed-changes-owner-review): all 7 questions answered. Proposed gate "E + unknown runtime + average check", 16,373 films (1,895 more than G7). Paid spend $0.052. Details in [feat-026.md](docs/handoffs/feat-026.md).
  - Raw data is local to this laptop (gitignored `spikes/26-quality-signals/data/`); the handoff lists what to copy to the Mac.
  - The walking skeleton is complete (`poe serve-atlas`).
  - Active window in `feature_list.json`: `feat-033` (spike, questions in draft), `feat-034`, `feat-032`, `feat-031`, `feat-019`.
- **Last check:** 2026-12-17, Windows. `uv run poe check` green: ruff, format, pyright 0 errors, lint-imports 2/2, pytest 133 passed (15 deselected).
- **Next step:** the cross-tool review of `feat-026` in Antigravity, then the merge. After that, `feat-033` once its questions are ready.
- **Waiting on owner:**
  - cross-review feat-026 with Antigravity. First copy the gitignored files listed in [feat-026.md](docs/handoffs/feat-026.md#files-the-other-machine-needs-gitignored) to the Mac.
  - `feat-026` decisions ([handoff](docs/handoffs/feat-026.md#decisions-for-the-owner)): approve the gate or pick a variant; the average check; keep or drop the 495 Indian-language films the era rule admits; confirm that an empty box on the rating sheet means "no"; whether the example IDs and titles committed in `rating_key.json` and `gate_d_report.json` are acceptable.
  - Spike `feat-033`: read its questions and set `status: questions ready`; confirm or reword US5; decide which accounts to use (a Google Cloud project, which may need a billing account; Cloudflare Containers need the Workers Paid plan).
  - `feat-032`: write the 30–50 golden requests with their expected limits (needed at its `/spec`).
  - Refine `feat-019`: `feat-026` is answered, and it proposes no change to the vector text.
  - The position of `feat-033`/`feat-034` (before `feat-032`) is the agent's choice; move them if you want.
- **Unverified:**
  - `feat-026`: how fast the proposed gate admits films each day (needs two snapshots); how often the era signals change; whether the rating shares hold on a fresh sample; the flags' recall; the required-genre filter; the vector index size per film (spike 09's estimate); whether `q7_content.py eval` ran only once (the OpenAI usage page would settle it); CI on the PR.
  - Hosting: memory, cold start and latency from a host (`feat-033`), and Atlas M0 at K = 150 (`feat-021`).
  - `poe measure-e2e` on Windows against the 300 seeded real films (optional; the Mac measured 26 fictional films).
  - Remaining items from `feat-012` / `feat-017`: Batch support, aliasing safety, multi-month churn rates.

## Log (newest first, 1 line each; full details in `docs/handoffs/`)
- 2026-12-17 · Windows · Claude Code · `feat-026`: answered quality-signals spike Q1–Q7 (gate "E + unknown runtime + average check" 16,373 films, Trakt repeats TMDB, exact people/flag fields; owner rated 115 films; $0.052); reviewer 2 (14 + 3); cross-review pending → [feat-026.md](docs/handoffs/feat-026.md)
- 2026-12-15 · Windows · Claude Code · planning (no item): API deployed early (spike `feat-033`, then `feat-034`), extraction eval `feat-032` before `feat-031`, US5 proposed, two ideas in product.md section 8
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
