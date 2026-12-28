# Progress

## Now
- **Active feature:** none. `feat-031` (Content limits in the search: genre, director, main cast, keyword flags, US2) is complete on branch `feat-031-content-limits` with a PR open to `main`.
- **State:**
  - **Content limits shipped (`feat-031`, [feat-031.md](docs/handoffs/feat-031.md)):** `genres_required` (`AND`), `genres_preferred` (`+0.05` step-4 boost), `directors` (`OR`, normalized), `cast` (`OR`, normalized + co-match priority), and 6 TMDB-keyword `content_flags` (`AND`) across `domain`, `infra/tmdb_mapping.py`, `infra/mongodb.py` (13 `FILTER_PATHS`, verified on `mongodb-atlas-local`), `infra/llm.py`, `evals/deterministic/`, and `evals/extraction/`. Vector text stays profile-only (ADR 0007).
  - **Extraction eval (`evals/extraction/`, `gpt-6-luna`):** zero-regression check on `feat-032`'s 45 cases jumped `91.1%` → **`97.8%`** (`+6.7pp`, `100%` non-EN). Extended 60-case baseline: **`98.3%`** hard-limits exact (11 fields, `59/60`), `85.0%` all fields (+preferred/unmapped), **`100.0%`** unconstrained zero-FP (`14/14`), `0` language FPs, `$0.005957`/60q.
  - **Public HTTPS API (`feat-034`, `main`):** `https://watch-tonight-api-651420348141.europe-west1.run.app` (Cloud Run `europe-west1`, Atlas M0 300 seeded films — re-seed M0 with `seed_skeleton.py --allow-remote` after merging `feat-031` so `movies_vector` has the 4 new filter paths).
  - Active window in `feature_list.json`: `feat-019`, `feat-020`, `feat-021`.
- **Last check:** 2026-12-28, Mac, on `feat-031-content-limits`. `uv run poe check` green (175 passed, 23 deselected); `poe test-all` green (187 passed); updated Atlas integration test green (1 passed); `pytest -m live_llm tests/acceptance/test_content_limits.py` green (1 passed).
- **Next step:** owner reviews the 15 new content cases in `evals/extraction/golden.json`, adds `tests-approved` label, and merges the `feat-031` PR to `main` (then re-seed Atlas M0 for the 4 new filter paths); then `/spec` for `feat-019`.
- **Waiting on owner:**
  - Review new `evals/extraction/golden.json` content cases, add `tests-approved` label, and merge the `feat-031` PR to `main` (and re-seed cloud Atlas M0 if testing content limits on the public URL).
  - `refine feat-019`: run `/spec` for profile design and owner-rated sample (`feat-026` keeps vector text profile-only).
  - `docs/product.md` §6: confirm the p95 target and cold-start policy using `feat-034`'s real numbers (warm p95 `5.68 s`, post-idle cold start `18.15 s`).
- **Unverified:**
  - CI run of `feat-031-content-limits`; full `poe test-live-llm` over `test_real_llm.py`; cloud Atlas M0 re-seed with the 4 new `feat-031` filter paths.
  - `feat-033` / `feat-021`: Atlas M0 at `K = 150` on full corpus; whether a free-trial billing account suffices for GCP free tier; Cloudflare Containers and Azure Container Apps (not tried).
  - `feat-026`: daily admission rate, era-signal churn, rating shares on fresh sample, flag recall, vector index size per film, single-run `q7_content.py eval` check.

## Log (newest first, 1 line each; full details in `docs/handoffs/`)
- 2026-12-28 · Mac · Antigravity · `feat-031`: content limits (`genres_required`/`preferred`, normalized `directors`/`cast` + co-match priority, 6 `content_flags`), 13 Atlas pre-filter paths, zero regression (`91.1%`→`97.8%`), 60q baseline `98.3%` hard, `8/8` acceptance; reviewer 2 (4 + 0) → [feat-031.md](docs/handoffs/feat-031.md)
- 2026-12-27 · Mac · Antigravity · `feat-032`: constraint-extraction eval (`evals/extraction/`, `poe eval-extraction`), 45 golden cases, `gpt-6-luna` baseline `91.1%` hard / `88.9%` all, `100%` zero-FP, `$0.0039`, `7/7` acceptance; reviewer 2 (4 + 0) → [feat-032.md](docs/handoffs/feat-032.md)
- 2026-12-18 · Mac · Antigravity · `feat-034`: deployed search API to Cloud Run (`watch-tonight-api`, `203.1 MB`, 300 films, least-privilege Atlas user, WIF CD, `/health`, `/`→`/docs`); warm p50 `4.70 s`/p95 `5.68 s`, real cold start `18.15 s`, mem `42.6%`, `8/8` acceptance; reviewer 2 (14 + 1) → [feat-034.md](docs/handoffs/feat-034.md)
- 2026-12-18 · Windows · Claude Code · `feat-033` cross-review: 2 rounds (11 + 10 findings, 20 fixed, 1 kept); numbers recomputed and sound, overstated wording fixed (post-idle wait `~16–23 s` estimated, hosting `$0` excludes OpenAI, `threads=1` optional); vendor pages re-read → [feat-033.md](docs/handoffs/feat-033.md)
- 2026-12-18 · Mac · Antigravity · `feat-033`: answered deployment spike Q1–Q5 (Cloud Run `europe-west1` 1 vCPU/1 GiB scale-0, hosting estimated `$0/mo`, baked `221 MB` image, warm p50 `5.20 s`/p95 `10.51 s`, `$0.0065`; CF Containers/Azure not tried; torn down); reviewer 2 (6 + 0) → [feat-033.md](docs/handoffs/feat-033.md)
- 2026-12-17 · Windows · Claude Code · `feat-026`: answered quality-signals spike Q1–Q7 (gate "E + unknown runtime + average check" 16,373 films — owner approved Option B star power 16,267 films, Trakt repeats TMDB, exact people/flag fields; owner rated 115 answers (113 films); $0.052); reviewer 2 (14 + 3); cross-review Antigravity 2 (15 + 0, 14 fixed) → [feat-026.md](docs/handoffs/feat-026.md)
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
