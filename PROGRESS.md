# Progress

## Now
- **Active feature:** none. `feat-033` (spike: where to deploy the search API) is answered on `feat-033-deployment-hosting` and awaits cross-review + PR merge.
- **State:**
  - [Spike report](docs/spikes/33-deployment-hosting.md#summary-and-proposed-changes-owner-review): all 5 questions answered; recommends **Google Cloud Run** (`europe-west1`, `1 vCPU / 1 GiB`, `min-instances=0`, `--cpu-boost`, `threads=1`, baked `221 MB` image, `$0.00/mo` at 1k–10k searches excluding OpenAI). Cloudflare Containers and Azure Container Apps marked **not tried**. Paid spend `$0.006518`. All throwaway cloud resources torn down (empty GCP project `watch-tonight-spike33` left at `$0.00`; Atlas `watch_tonight_spike33` DB dropped). Details in [feat-033.md](docs/handoffs/feat-033.md).
  - No gitignored raw spike files need copying to Windows: all evidence JSONs and `cli_observations.txt` are committed in `spikes/33-deploy/`.
  - Active window in `feature_list.json`: `feat-034`, `feat-032`, `feat-031`, `feat-019`.
- **Last check:** 2026-12-18 10:40, Mac. `uv run --no-sync poe check` green: ruff, format (52 files), pyright 0 errors, lint-imports 2/2, pytest 133 passed (15 deselected).
- **Next step:** run `/review` on `feat-033-deployment-hosting` in **Claude Code** on Windows (cross-review), then merge the PR. After that, `/spec` for `feat-034`.
- **Waiting on owner:**
  - `cross-review feat-033 with Claude Code` (no gitignored raw spike files needed).
  - `feat-033` decisions/cleanup: remove temporary `0.0.0.0/0` in Atlas Network Access until `feat-034`; keep or delete empty GCP project `watch-tonight-spike33` (`$0.00`); confirm US5 wording in `docs/product.md` §5; confirm Cloud Run `europe-west1` recommendation and note p95 warm `10.51 s` (`n = 10`) vs. initial `< 10 s` guess.
  - `refine feat-034`: write its spec via `/spec` once `feat-033` is merged.
  - `feat-032`: write the 30–50 golden requests with their expected limits (needed at its `/spec`).
  - `refine feat-019`: `feat-026` is answered and proposes no change to the vector text.
- **Unverified:**
  - `feat-033`: CI on the PR; cross-review with Claude Code; Cloudflare Containers & Azure Container Apps (not tried); true 15-min post-idle cold `POST /search` (`~15.7 s` estimated); Cloud Monitoring CPU `%` (not pulled); Atlas M0 at `K = 150` (`feat-021`).
  - `feat-026`: daily admission rate, era-signal churn, rating shares on fresh sample, flag recall, required-genre filter, vector index size per film, single-run `q7_content.py eval` check.
  - `poe measure-e2e` on Windows against the 300 seeded real films (optional); Batch support, aliasing safety, multi-month churn rates (`feat-012`/`feat-017`).

## Log (newest first, 1 line each; full details in `docs/handoffs/`)
- 2026-12-18 · Mac · Antigravity · `feat-033`: answered deployment spike Q1–Q5 (Cloud Run `europe-west1` 1 vCPU/1 GiB scale-0 `$0/mo`, `threads=1`, baked `221 MB` image, warm p50 `5.20 s`/p95 `10.51 s`, `$0.0065`; CF Containers/Azure not tried; torn down); reviewer 2 (6 + 0) → [feat-033.md](docs/handoffs/feat-033.md)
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
