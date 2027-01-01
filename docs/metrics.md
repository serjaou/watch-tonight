# Metrics

**What this file is:** the product, system, eval and process metrics for `watch-tonight` — where each number comes from, what its target is, and the per-feature `/handoff` index (`feat-006`, `feat-015`).
**Related docs:** [docs/product.md](product.md) (rules P1–P7, response states, MVP DoD), [docs/architecture.md](architecture.md) (query `trace`, `ingestion_runs`, `eval_runs`, open questions Q1–Q13), [docs/harness-log.md](harness-log.md) (agent/harness failures).

---

## 1. Product, System & Eval Metrics

### 1.1 Online query metrics
Raw data comes from the per-response `trace` returned by `SearchMovies` ([docs/architecture.md](architecture.md) §3 step 7 and §6).

| Metric | Source in `trace` | Target / Budget | Notes |
|---|---|---|---|
| **End-to-end latency (`p50` / `p95`, ms)** | Sum of `trace.timings_ms` (feat-018); measured end to end with the real LLM in feat-029 | Warm `p95 < 8,000 ms`; a first search after a quiet period of about 20 s is accepted ([docs/product.md](product.md) §6, owner 2026-12-28). Measured: warm p95 `5,678 ms` on Cloud Run with 300 films (feat-034); `8,700 ms` with the full corpus of 15,274 films, over the target (feat-021, `n = 30`) | Includes validation, LLM intent, query embedding, Atlas `$vectorSearch`, deterministic filter check, and LLM re-rank + pitch |
| **Stage latency (`p50` / `p95`, ms)** | `trace.timings_ms.{understand,embed,retrieve,check,pick_and_pitch}` (feat-018) | Component baselines measured in `feat-009` Q5 (`retrieve`), `feat-010` Q2 (`embed`), `feat-011` Q4 (`understand`, `rerank_and_pitch`) | Pinpoints bottlenecks and decides whether the 2 LLM calls stay separate |
| **Response state distribution (`%`)** | `response.state` | Track share of `Success`, `Partial`, `Results without pitches`, `Invalid input`, and `Service unavailable` ([docs/product.md](product.md) §4) | Distinguishes thin catalogue coverage (`Partial`) from step-6 LLM failures (`Results without pitches`, `Q8`) and step-2/infra failures (`Service unavailable`) |
| **LLM retry rate** | `trace.retries.{understand,pick_and_pitch}` (feat-029; `pick_and_pitch` omitted when step 5 is skipped) | Baseline measured in `feat-011` Q3; 0/20 calls retried in `feat-029` Q7 run | Counts how often structured output or deterministic validation (step 2 or step 6) triggers a retry |
| **Tokens & estimated cost per query (`USD`)** | `trace.tokens.{input,output}`, `trace.cost_usd` (feat-018; a rejected step-5 answer still counts) | **$0 by default** ([docs/product.md](product.md) §1); any paid service or recurring cost requires owner approval | Sum of both online LLM calls + query embedding; reported in README ([docs/product.md](product.md) §7) |

### 1.2 Offline pipeline metrics
Raw data comes from the `ingestion_runs` collection in MongoDB ([docs/architecture.md](architecture.md) §4–§5).

| Metric | Source | Target / Budget | Notes |
|---|---|---|---|
| **Job counts & duration (`ingest`, `refresh`, `enrich`, `embed`)** | `ingestion_runs.{kind,status,started_at,finished_at,tmdb_calls,counts}` (the refresh since feat-020: `counts.{stored,refreshed,changed,left_everywhere,returned,not_found,errors}`, plus `streamable_per_service`; admission since feat-035: `wikidata_queries` and `counts.{crawled,candidates,admitted.<rule>,rejected.<reason>,errors,star_power_checked,not_on_curated_service,critic_checked,critic_errors}`; the monthly `critic_refresh`: `counts.{stored,checked,with_score,errors}`; enrichment since feat-021: `counts.{stored,needed_profile,needed_vector_only,profiled,embedded,errors,retries,left_for_next_run,input_tokens,output_tokens,cost_usd,max_cost_usd}`) | Bounded by TMDB rate limits (`feat-008` Q3), laptop/host CPU (`feat-010` Q4), and LLM rate limits (`feat-011` Q1). The daily job (admission + refresh + enrichment) has a 60 min timeout; the first daily job with a full admission took 32.6 min locally, admission 19.4 of them ([feat-035](handoffs/feat-035.md)). The first full enrichment of 15,274 films took 87.2 min from the laptop for $1.52, 2.92 films a second ([feat-021](handoffs/feat-021.md)) | `skipped` verifies idempotency (`source_hash`, `prompt_version`, `embedding_model`) |
| **Enrichment cost per 1,000 profiles (`USD` & tokens)** | `ingestion_runs` (`enrichment` runs: `counts.{input_tokens,output_tokens,cost_usd}`) | Measured in `feat-011` Q1; must fit zero-cost / owner-approved small spend for 5–20k movies; at most $0.10 a daily run (owner, feat-021) | **Measured in feat-021** on the full corpus with normal calls: **$0.099 per 1,000 profiles**, about 1,965 input and 129 output tokens a film ($1.52 for 15,274 films) |
| **Catalogue coverage & poster completeness** | `movies` collection / `feat-008` Q5–Q6 | ES, US and BO flat-rate movie counts per provider; `%` with English overview, keywords, reviews, and `poster_path` | Answers whether BO launches (`Q2`) and how to handle missing posters (`Q13`) |
| **Availability freshness & daily churn** | `movies.availability_updated_at`, `ingestion_runs` / `feat-017` | Refreshed daily ([docs/product.md](product.md) §6); every result shows its `availability_updated_at` (P6) | Baseline from `feat-017` (two complete crawls 5.3 days apart): G7 films leave all launch countries ≈ 6/day and are admitted ≈ 24.5/day; the whole ≥ 10-vote crawl ≈ 34.5 left and ≈ 101.7 arrived per day ([spike 16 Q1](spikes/16-recommendation-signals-and-ranking.md#q1-corpus-selection-the-1984-problem-retention)). Replaces the one-day estimate of `feat-008` Q7 (`Q12`) |

### 1.3 Eval & quality metrics
Raw data comes from `evals/` (protected by the `tests-approved` PR gate) and `eval_runs` ([docs/product.md](product.md) §3 & §7, [docs/architecture.md](architecture.md) §6).

| Eval suite | What it checks | Gate / Target | When it runs |
|---|---|---|---|
| **Deterministic product-rule evals** | P1 (streamable flat-rate in country/provider), P3 on constraints as applied (runtime, max intensity, avoid), P4 (prompt ≤ 500 chars), P2 pitch length (≤ 350 chars), real catalogue IDs (no invented movies), valid output schema | **100% pass in CI** ([docs/product.md](product.md) §7) | Every CI run once the end-to-end slice exists |
| **Constraint extraction eval (P3)** | How accurately step 2 extracts structured filters over the closed vocabulary (`Q11`), content limits (`feat-031`), and `unmapped_constraints` (`Q18`) from free text, including non-English prompts (`Q9`), on 60 golden queries (`evals/extraction/golden.json`) | Baseline (`feat-031`, 2026-12-28, `gpt-6-luna`): `98.3%` hard-limits exact (11 fields, `59/60`), `85.0%` all fields (+preferred genres/unmapped), `100.0%` unconstrained zero-FP (`14/14`), `98.0%` EN / `100.0%` non-EN hard (`0` lang FPs), `$0.0060`/60q ([baseline.json](../evals/extraction/baseline.json), [feat-031.md](handoffs/feat-031.md)) | On-demand (`uv run poe eval-extraction`), not in CI |
| **Ranking eval (`feat-022`)** | Step 4's top 5 and top 25 on 34 requests ([spec 22](specs/22-ranking-evals.md)): relevance labelled by a `gpt-6-luna` judge (0–2, median of 3 votes), top-5 TMDB rating, median popularity, films over 30 years old and non-English films where not asked, demanding films in easy requests | Ship rule against today's order (relevance at most 0.05 lower, rating higher, no demanding film in an easy request's top 5, no unlabelled top-5 film, at most 10% old films); the judge agrees with itself on fit for at least 80% of films; the owner marks at least 80% of the final top 5 of 10 requests good or fine. `evals/ranking/report.json`, checked by acceptance test 5 | On demand (`uv run poe eval-ranking`; spends OpenAI credit, cents); on ranking, profile or embedding changes |
| **Pitch quality eval (P2, ADR 0001; `feat-039`, Proposed)** | LLM-as-judge calibrated against owner labels: facts grounded in movie data, about the movie never the user, no spoilers, ≤ 350 chars | Recorded baseline; tracked on prompt/model changes | Offline eval (`evals/`) |
| **Emotional profile quality** | 30-film profile sample (`evals/profile/sample.json`, [docs/architecture.md](architecture.md) §4; provisional agent-drafted labels pending owner review on PR); checks 7 structured fields, Q16 kids-safety FNs, effort/tone/intensity spread, and deterministic summary/themes rules | Baseline (`feat-019`, 2026-12-28, `gpt-6-luna`, `prompt_version="p1"`, provisional sample): `83.3%` all-7 match (`+6.7pp` vs spike-16 unanchored `76.7%`), `100.0%` viewing_effort (all 4 buckets) / pacing / humor / tone (17/17 used), `96.7%` intensity exact (`100.0%` within-1, MAE `0.03`), `93.3%` warnings (`95.0%` req recall, `F1=95.4%`), `1` Q16 kids-safety FN (`The Intouchables`, US=R), `100%` summary/themes checks, `$0.0033`/30 films ([baseline.json](../evals/profile/baseline.json), [feat-019.md](handoffs/feat-019.md)) | On-demand (`uv run poe eval-profile`), not in CI |

### 1.4 Where the spike numbers live (`feat-008`…`016`)
Each spike keeps its numbers in its report in `docs/spikes/`. This table only points to them, because a number copied here drifts from its report ([checkpoint review, finding 8](checkpoint-2026-11-16/review.md#finding-8-the-same-numbers-live-in-too-many-places)). The last column links to the checkpoint guide's rating of how far to trust each spike's numbers. When a spike finishes, `/handoff` adds a row with links, never numbers.

| Spike | Numbers live in these sections | How far to trust them |
|---|---|---|
| `feat-008` TMDB and providers | [Rate limits](spikes/08-tmdb-and-providers.md#3-rate-limits), [coverage in ES, US and BO](spikes/08-tmdb-and-providers.md#5-coverage-es-us-bo), [English data and missing posters](spikes/08-tmdb-and-providers.md#6-english-data--missing-poster_path-architecture-q13), [rate of change](spikes/08-tmdb-and-providers.md#7-rate-of-change) (read its *Update* note first) | [Checkpoint guide, spike 08](checkpoint-2026-11-16/04-spikes-foundations.md#3-spike-08--tmdb-terms-rate-limits-and-streaming-coverage) |
| `feat-009` Atlas vector search | [Free tier limits](spikes/09-atlas-vector-search.md#1-free-tier-limits), [pre-filters](spikes/09-atlas-vector-search.md#2-pre-filters), [local image](spikes/09-atlas-vector-search.md#3-local-image), [latency](spikes/09-atlas-vector-search.md#5-latency) | [Checkpoint guide, spike 09](checkpoint-2026-11-16/04-spikes-foundations.md#4-spike-09--mongodb-atlas-free-tier-and-vector-search) |
| `feat-010` Embedding runtime | [Quality](spikes/10-embedding-runtime.md#1-quality-baaibge-small-en-v15-384-d-on-200-tmdb-movies-across-10-mood-queries), [runtime options](spikes/10-embedding-runtime.md#2-runtime-options-comparison-a-pytorch-vs-b-onnx-fastembed-vs-c-hosted-api--atlas), [hosting options](spikes/10-embedding-runtime.md#3-hosting-options-free-tiers-for-api-ui-and-daily-job), [batch cost](spikes/10-embedding-runtime.md#4-batch-cost-embedding-20000-profiles-on-laptop-cpu), [changing models later](spikes/10-embedding-runtime.md#5-changing-models-later-embedding_model-per-document), [multilingual model](spikes/10-embedding-runtime.md#6-multilingual-model-viability-paraphrase-multilingual-minilm-l12-v2-vs-baaibge-small-en-v15) | [Checkpoint guide, spike 10](checkpoint-2026-11-16/04-spikes-foundations.md#5-spike-10--embeddings-which-model-and-how-heavy). The embedder was measured again on Windows in [feat-028](handoffs/feat-028.md) |
| `feat-011` Runtime LLM | [Limits and cost](spikes/11-runtime-llm.md#1-limits-and-cost), [data use](spikes/11-runtime-llm.md#2-data-use), [structured output](spikes/11-runtime-llm.md#3-structured-output), [latency](spikes/11-runtime-llm.md#4-latency), [framework](spikes/11-runtime-llm.md#5-framework-pydantic-ai-2680-vs-plain-sdks), [fallback](spikes/11-runtime-llm.md#6-fallback) (not adopted, see its note) | [Checkpoint guide, spike 11](checkpoint-2026-11-16/05-spike-llm.md#7-how-sure-are-we). End-to-end numbers with the real LLM are in [architecture §3, Measured so far](architecture.md#measured-so-far) |
| `feat-033` Deployment hosting | [Run unchanged, memory, latency and threads](spikes/33-deployment-hosting.md#1-can-the-api-run-there-unchanged-and-how-well), [monthly cost](spikes/33-deployment-hosting.md#2-what-does-it-cost-per-month), [database route and secrets](spikes/33-deployment-hosting.md#3-how-does-the-host-reach-the-database), [deploy workflow and model baking](spikes/33-deployment-hosting.md#4-how-does-a-change-get-deployed), [daily job, UI and MCP](spikes/33-deployment-hosting.md#5-where-will-the-daily-job-the-ui-and-the-mcp-server-run) | [Cross-review in the handoff](handoffs/feat-033.md#cross-review) |
| `feat-026` Quality signals and corpus gate | [Sources and licences](spikes/26-quality-and-notability-signals.md#question-1--sources-and-licences), [coverage](spikes/26-quality-and-notability-signals.md#question-2--coverage), [distinctness](spikes/26-quality-and-notability-signals.md#question-3--distinctness), [the gate and the owner's ratings](spikes/26-quality-and-notability-signals.md#question-4--the-gate), [size, cost and refresh](spikes/26-quality-and-notability-signals.md#question-5--size-cost-and-refresh), [content in the search](spikes/26-quality-and-notability-signals.md#question-7--content-in-the-search) | [Cross-review in the handoff](handoffs/feat-026.md#cross-review) |
| `feat-016` Recommendation signals and ranking | [Corpus gate and retention](spikes/16-recommendation-signals-and-ranking.md#q1-corpus-selection-the-1984-problem-retention) (includes feat-017's churn), [external data](spikes/16-recommendation-signals-and-ranking.md#q2-external-data-imdb-critics-and-awards-transient-reviews), [hybrid ranking and retrieval depth](spikes/16-recommendation-signals-and-ranking.md#q4-hybrid-ranking-and-retrieval-depth) | [Checkpoint guide, spike 16](checkpoint-2026-11-16/06-spike-recommendation-quality.md#8-how-sure-are-we) |

---

## 2. Process & Harness Metrics (`/handoff` Index)

Tracks whether the harness catches issues before they reach the owner and how each task went (ADR 0004). Full outcome notes and command outputs for each finished task live in `docs/handoffs/<feat-id>.md`.
- **Rule:** when a task reaches `status: "done"` at `/handoff`, create `docs/handoffs/<feat-id>.md`, move the item from `feature_list.json` to `docs/handoffs/done_features.json`, and add a compact index row at the top of the table below (newest first). `tests/harness/test_harness.py` checks that every `done` item in `docs/handoffs/done_features.json` has both a row here and its `docs/handoffs/<feat-id>.md` detail file.
- **Columns:** **Stop-gate blocks** (times `stop_gate.py` blocked a turn), **Reviewer (rounds / findings)** (e.g. `2 (12 + 2)` or `1 (0)`), **Escaped / owner fixes** (issues found after `/handoff` or in PR review).

| ID | Type | Date | Machine · Tool | Stop-gate blocks | Reviewer (rounds / findings) | Escaped / owner fixes | Handoff Details |
|---|---|---|---|---:|---|---:|---|
| `feat-021` | `feature` | 2026-12-30 | Windows · Claude Code | 1 | 2 (15 + 5) | 0 | [feat-021.md](handoffs/feat-021.md) |
| `feat-035` | `feature` | 2026-12-29 | Windows · Claude Code | 1 | 2 (10 + 6) | 0 | [feat-035.md](handoffs/feat-035.md) |
| `feat-020` | `feature` | 2026-12-28 | Windows · Claude Code | 0 | 2 (9 + 2) | 0 | [feat-020.md](handoffs/feat-020.md) |
| `feat-019` | `feature` | 2026-12-28 | Mac · Antigravity | 1 | 2 (6 + 0) | 0 | [feat-019.md](handoffs/feat-019.md) |
| `feat-031` | `feature` | 2026-12-28 | Mac · Antigravity | 0 | 2 (4 + 0) | 1 | [feat-031.md](handoffs/feat-031.md) |
| `feat-032` | `feature` | 2026-12-27 | Mac · Antigravity | 1 | 2 (4 + 0) | 0 | [feat-032.md](handoffs/feat-032.md) |
| `feat-034` | `feature` | 2026-12-18 | Mac · Antigravity | 0 | 2 (14 + 1) | 0 | [feat-034.md](handoffs/feat-034.md) |
| `feat-033` | `spike` | 2026-12-18 | Mac · Antigravity | 0 | 2 (6 + 0) | 20 *(cross-review: 21 found, 20 fixed, 1 kept)* | [feat-033.md](handoffs/feat-033.md) |
| `feat-026` | `spike` | 2026-12-17 | Windows · Claude Code | 0 | 2 (14 + 3) | 14 *(cross-review: 15 found, 14 fixed, 1 kept)* | [feat-026.md](handoffs/feat-026.md) |
| `feat-027` | `chore` | 2026-12-15 | Windows · Claude Code | 0 | 2 (7 + 8) | 0 | [feat-027.md](handoffs/feat-027.md) |
| `feat-029` | `feature` | 2026-12-14 | Mac · Antigravity | 0 | 2 (4 + 0) | 0 | [feat-029.md](handoffs/feat-029.md) |
| `feat-028` | `feature` | 2026-11-30 | Windows · Claude Code | 0 | 2 (8 + 1) | 0 | [feat-028.md](handoffs/feat-028.md) |
| `feat-030` | `feature` | 2026-11-25 | Windows · Claude Code | 0 | 2 (13 + 3) | 0 | [feat-030.md](handoffs/feat-030.md) |
| `feat-018` | `feature` | 2026-11-25 | Windows · Claude Code | 0 | 2 (13 + 3) | 0 | [feat-018.md](handoffs/feat-018.md) |
| `feat-017` | `chore` | 2026-11-21 | Windows · Claude Code | 0 | 2 (6 + 2) | 0 | [feat-017.md](handoffs/feat-017.md) |
| `feat-012` | `chore` | 2026-11-16 | Windows · Claude Code | 0 | 2 (18 + 9) | 0 | [feat-012.md](handoffs/feat-012.md) |
| `feat-016` | `spike` | 2026-11-16 | Windows · Claude Code | 0 | 2 (14 + 7) | 0 | [feat-016.md](handoffs/feat-016.md) |
| `feat-011` | `spike` | 2026-11-16 | Windows · Claude Code | 0 | 2 (9 + 6) | 0 | [feat-011.md](handoffs/feat-011.md) |
| `feat-010` | `spike` | 2026-11-15 | Mac · Antigravity | 0 | 1 (0) | 0 | [feat-010.md](handoffs/feat-010.md) |
| `feat-008` | `spike` | 2026-11-15 | Mac · Antigravity | 0 | 1 (0) | 0 | [feat-008.md](handoffs/feat-008.md) |
| `feat-009` | `spike` | 2026-11-15 | Mac · Antigravity | 0 | 1 (0) | 0 | [feat-009.md](handoffs/feat-009.md) |
| `feat-015` | `chore` | 2026-11-14 | Mac · Antigravity | 0 | 1 (0) | 0 | [feat-015.md](handoffs/feat-015.md) |
| `feat-006` | `chore` | 2026-11-13 | Mac · Antigravity | 0 | 1 (0) | 0 | [feat-006.md](handoffs/feat-006.md) |
| `feat-014` | `chore` | 2026-11-13 | Mac · Antigravity | 0 | 2 (2 + 0) | 0 | [feat-014.md](handoffs/feat-014.md) |
| `feat-013` | `chore` | 2026-11-13 | Windows · Claude Code | 0 | 2 (7 + 3) | 0 | [feat-013.md](handoffs/feat-013.md) |
| `feat-005` | `chore` | 2026-11-13 | Windows · Claude Code | 0 | 2 (12 + 2) | 0 | [feat-005.md](handoffs/feat-005.md) |
| `feat-007` | `chore` | 2026-11-12 | Mac · Antigravity | 1 *(intentional test)* | 1 (0) | 0 | [feat-007.md](handoffs/feat-007.md) |
| `feat-004` | `chore` | 2026-11-12 | Windows · Claude Code | 1 *(intentional test)* | n/a *(fixed reviewer diff)* | 1 *(piped commit slip)* | [feat-004.md](handoffs/feat-004.md) |
| `feat-000` | `feature` | 2026-11-12 | Mac · Antigravity | 0 | 1 (0) | 0 | [feat-000.md](handoffs/feat-000.md) |
| `feat-001` | `chore` | 2026-11-11 | Mac · Antigravity | 0 | n/a *(bootstrap)* | 3 *(see harness-log.md)* | [feat-001.md](handoffs/feat-001.md) |
