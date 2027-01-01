# Backlog

**What this file is:** the later MVP items, in the owner's priority order, with full detail.
- `feature_list.json` holds only the active window: the item in progress and the next few `todo` items.
- **Moving an item into the window:**
  - Its JSON entry gets the same id, type, stories, dependencies and spec path, plus a one-paragraph description ending with `Detail: docs/backlog.md#<id>`.
  - Its section here **stays**, marked `→ in feature_list.json (<date>)`, until the item is done, so no detail is lost.
  - When `/spec` writes the spec, it copies the section's **Notes** into the spec's design notes or open questions.
- **Only the owner orders "Ordered".** Agent ideas and proposed splits go under **Proposed**. The refill (handoff) and the start rule never take items from Proposed.

**Why it exists** (owner, 2026-11-16): keep `feature_list.json` small and readable without losing detail just to meet a line limit. Detail and priority matter more than counts.

## Ordered (owner's priority; skeleton first, then deepen each stage, feat-012)

---

## feat-018 · Walking skeleton: search end to end → in feature_list.json (2026-11-16) → part 1 done (2026-11-25, [handoff](handoffs/feat-018.md))
- **Type:** feature · **Stories:** US1, US2, US3 · **Depends on:** feat-012, feat-016 · **Spec:** `docs/specs/18-walking-skeleton.md`
- **Description:** in `feature_list.json`. This section holds notes for `/spec`, added after the [2026-11-16 checkpoint](checkpoint-2026-11-16/review.md) (owner, 2026-11-21).
- **Notes:**
  - **Split it** ([review, finding 7](checkpoint-2026-11-16/review.md#finding-7-keep-the-walking-skeleton-thin)). One possible cut:
    - (a) the end-to-end path with fake LLM and embedder ports, the real local database, all response states, and the first deterministic evals;
    - (b) the real LLM adapter: Pydantic AI, the retry with the error fed back verified on the real model, cost in the trace;
    - (c) the real embedder and the first latency numbers.
    - **Decided** (owner, 2026-11-22 on the Mac, 2026-11-24 on Windows): four parts, in this order: part 1 in-memory (`feat-018`), part 2 local Atlas (`feat-030`), part 3 real embedder (`feat-028`), part 4 real LLM (`feat-029`).
  - **The owner writes part of it** ([review, finding 4](checkpoint-2026-11-16/review.md#finding-4-the-learning-record-misses-the-ai-engineering-half)): for example the step-4 checks (re-check every rule by value) with their unit tests. The agent reviews that code.
    - **Changed** (owner, 2026-11-22): the agent writes the slice; then a `/defend` session, and the owner refactors or extends a module.
  - **Verify, don't assume** ([review, finding 2](checkpoint-2026-11-16/review.md#finding-2-some-weak-numbers-became-facts-in-the-decision-records)):
    - query-embedding time end to end (the 5 ms figure is a warm, in-process number from the Mac);
    - the five tested filters together with a large exclusion list, plus the new ones (`year`, `original_language`, the age ratings, and the audience rule with its null case);
    - creating, updating and dropping the search index from code (spike 09 never verified update and drop);
    - that `query_embed` adds BGE's query instruction (spike 10 embedded queries with `embed`).
  - **Pin the `mongodb-atlas-local` image** to a version close to the cloud's (M0 runs MongoDB 8.0; spike 09 used `latest`, which was 9.0).
  - **Start from the v1 intent.** Genre, people and content fields will be added after spike feat-026 (question 7) decides how (owner, 2026-11-24: the list is not frozen); don't add them here.
  - The seed uses spike 16's ~300 movies in a local database, so the skeleton doesn't wait for the ingest task.

## feat-030 · Walking skeleton, part 2: search on local Atlas → in feature_list.json (2026-11-24) → done (2026-11-25, [handoff](handoffs/feat-030.md))
- **Type:** feature · **Stories:** US1, US2, US3 · **Depends on:** feat-018 · **Spec:** `docs/specs/30-atlas-local-search.md` (draft)
- **Description:** in `feature_list.json`; the detail is in the draft spec. It takes over the database half of the original feat-018: the verification list above (filters, index lifecycle, image pin), the seed of spike 16's 300 films, and Q4 on Windows.
- **Notes from part 1** ([feat-018 handoff](handoffs/feat-018.md), 2026-11-25):
  - The acceptance helper (`ApiClient` in `tests/acceptance/walking_skeleton_fixtures.py`) runs `asyncio.run` per request, a new event loop each time; a shared async Mongo client breaks with that, so switch to async tests on one loop.
  - `httpx` stays (2026-11-25): the tests use `httpx.ASGITransport`, not Starlette's `TestClient` (which now expects `httpx2`); the seed's TMDB calls use `httpx` too.
  - `MovieRepository.latest_availability_update()` (the top-level freshness date, added 2026-11-25) needs a MongoDB implementation: the newest `availability_updated_at`, served by an index on that field. Later (feat-020), the last *completed* refresh from `ingestion_runs` is more honest: after a crashed refresh, the newest film date overstates freshness.
  - Create the client with `tz_aware=True`: pymongo returns naive datetimes otherwise, and the evals require dates with a time zone.

## feat-028 · Walking skeleton, part 3: real embedder → in feature_list.json (2026-11-24) → done (2026-11-30, [handoff](handoffs/feat-028.md))
- **Type:** feature · **Stories:** US1 · **Depends on:** feat-030 · **Spec:** [`docs/specs/28-real-embedder.md`](specs/28-real-embedder.md) (approved 2026-11-30)
- **Description:** the in-process `fastembed` (`BAAI/bge-small-en-v1.5`, 384-d) `Embedder` adapter in `infra`.
- **Notes** (from the Mac `/spec` draft, 2026-11-22):
  - Verify that `query_embed` adds BGE's query instruction ([checkpoint, Part D](checkpoint-2026-11-16/review.md#part-d--smaller-notes)).
  - Embed the 300 seeded profiles with `template(profile)` (ADR 0007), replacing part 2's fake vectors.
  - Measure cold-start and warm query-embedding time end to end; the 5 ms figure is warm and in-process on the Mac ([checkpoint, finding 2](checkpoint-2026-11-16/review.md#finding-2-some-weak-numbers-became-facts-in-the-decision-records)).

## feat-029 · Walking skeleton, part 4: real LLM → in feature_list.json (2026-11-24) → done (2026-12-14, [handoff](handoffs/feat-029.md))
- **Type:** feature · **Stories:** US1, US2 · **Depends on:** feat-028 · **Spec:** [`docs/specs/29-real-llm.md`](specs/29-real-llm.md) (approved 2026-12-14)
- **Description:** the `LanguageModel` adapter in `infra` with Pydantic AI (`OpenAIChatModel`, `gpt-6-luna`, `NativeOutput`, `reasoning_effort="none"`; ADR 0006).
- **Notes** (from the Mac `/spec` draft, 2026-11-22, and the Windows review, 2026-11-24):
  - The step-2 and step-6 check functions from part 1 (`domain`) run as output validators raising `ModelRetry`: one retry with the error fed back, verified on the real model.
  - Real token counts and cost in the `trace`; the deterministic evals from part 1 re-run on the real model.
  - The first end-to-end latency numbers (architecture Q7).
  - A small paid spend (cents), reported in the handoff.
  - From part 1 (2026-11-25): if the adapter raises after spending tokens (invalid output twice), the usage can't reach the trace today, because the port's exception carries none; decide how (e.g. an exception carrying a `Usage`). The trace has no `retries` field yet; decide how retries are reported (`docs/metrics.md`).

## feat-033 · Spike: where to deploy the search API → in feature_list.json (2026-12-15) → done (2026-12-18, [handoff](handoffs/feat-033.md))
- **Type:** spike · **Stories:** US5 · **Depends on:** feat-029 · **Spec:** [`docs/spikes/33-deployment-hosting.md`](spikes/33-deployment-hosting.md) (answered)
- **Description:** in `feature_list.json`; the questions are in the spike file.
- **Notes:**
  - The owner decided on 2026-12-15 to deploy the API early, before the UI and the MCP server, and has budget on Cloudflare. The plan was to deploy the current API to both Google Cloud Run and Cloudflare Containers; only Cloud Run was tried, because the owner chose not to take the Workers Paid plan (2026-12-17). The owner confirmed the Cloud Run recommendation on 2026-12-18.
  - Placed right after `feat-026` by the agent; the owner may move it.

## feat-034 · Deploy the search API → in feature_list.json (2026-12-15) → done (2026-12-18, [handoff](handoffs/feat-034.md))
- **Type:** feature · **Stories:** US5 · **Depends on:** feat-033 · **Spec:** [`docs/specs/34-deploy-api.md`](specs/34-deploy-api.md) (approved 2026-12-18)
- **Description:** the first public deployment, API only: the current API on the host spike feat-033 picks, against the cloud Atlas M0 database with the 300 seeded films; deployed by GitHub Actions on merge to `main`; secrets on the host; the response states over HTTP; first latency and cost measured from the host (architecture Q7).
- **Notes:**
  - Split from `feat-025` (owner, 2026-12-15). `feat-025` keeps the hosting of the daily job, the UI and the MCP server, the README and the demo.
  - The seed's profiles come from spike 16's local files (gitignored: `scripts/seed_skeleton.py` reads `spikes/16-recommendation/pool_b_profiles.jsonl`; it was first on the Windows laptop only, and the feat-033 spike seeded from the Mac, so check the machine you use); the full corpus replaces them in `feat-021`.
  - No rate limiting or spend cap in the code: the owner sets usage limits on the OpenAI platform (owner, 2026-12-15).
  - ONNX Runtime's thread count (the Proposed item from feat-028's measurements): spike feat-033 measured it. `threads=1` trims the embedding tail a little; it is optional, not required.
  - From spike feat-033 (full list in its [Changes proposed](spikes/33-deployment-hosting.md#summary-and-proposed-changes-owner-review)):
    - Re-seed the cloud database: it holds no films now, because the spike's database was dropped (the cluster listed only `admin` and `local` before the spike). The "300 seeded films" in the description above need seeding.
    - Build the Docker image on `linux/amd64` only, with a root `.dockerignore` and a multi-stage `Dockerfile`; keep secrets in Secret Manager.
    - Create a dedicated Atlas user with read/write on the app database only (the spike used the broad `.env` user).
    - Set `--max-instances` and `--concurrency` on purpose.
    - Measure one real first request after a quiet period, and the p95 with more than 10 searches (the spike's `10.51 s` is the slowest of 10).
    - The temporary `0.0.0.0/0` rule in Atlas Network Access and the empty GCP project `watch-tonight-spike33` stay until this feature (owner, 2026-12-18).

## feat-032 · Constraint-extraction eval and golden set → in feature_list.json (2026-12-15) → done (2026-12-27, [handoff](handoffs/feat-032.md))
- **Type:** feature · **Stories:** US2 · **Depends on:** feat-029 · **Spec:** [`docs/specs/32-extraction-eval.md`](specs/32-extraction-eval.md) (approved 2026-12-27)
- **Description:** the eval that measures how well step 2 turns free text, including non-English text, into the hard limits; required by the MVP definition of done ([product, Definition of done](product.md#7-definition-of-done-mvp)). It runs on 30–50 requests the owner writes, each with its expected limits, and records a baseline.
- **Notes:**
  - Moved out of `feat-022` and placed before `feat-031` (owner, 2026-12-15): `feat-031` changes the step-2 prompt (genre, director, cast), so it needs a baseline to show it didn't make the existing limits worse. `feat-031` then adds its content requests to this eval.
  - The owner writes the golden requests (the Proposed "Golden set" item, from the [checkpoint review, finding 5](checkpoint-2026-11-16/review.md#finding-5-evaluation-is-the-real-bottleneck-start-the-golden-set-early)). `feat-022` later reuses the same requests and adds relevance labels.
  - It calls the real model, so it runs on demand (like `poe test-live-llm`), not in CI; a run costs cents. It lives in `evals/`, so the PR needs the owner's `tests-approved` label.

## feat-031 · Content limits in the search → in feature_list.json (2026-11-24) → done (2026-12-28, [handoff](handoffs/feat-031.md))
- **Type:** feature · **Stories:** US2 · **Depends on:** feat-026, feat-029, feat-032 (owner, 2026-12-15) · **Spec:** [`docs/specs/31-content-limits.md`](specs/31-content-limits.md) (approved 2026-12-27)
- **Description:** in `feature_list.json`; placed right after `feat-026` (owner, 2026-11-24). The detail is in the Proposed entry it came from, below.

## feat-020 · Ingest and daily refresh → in feature_list.json (2026-12-27) → done as the daily availability refresh (2026-12-28, [handoff](handoffs/feat-020.md))
- **Type:** feature · **Stories:** US1 · **Depends on:** feat-030, feat-026 (the corpus gate may change) · **Spec:** [`docs/specs/20-availability-refresh.md`](specs/20-availability-refresh.md) (approved 2026-12-28)
- **Split at `/spec`** (owner, 2026-12-28): this item is now only the **daily availability refresh** of stored films, with the curated service list, `ingestion_runs`, the freshness date from the last completed run, and the job on Cloud Run.
  - Admission becomes `feat-035`, ordered next (below). The era rule becomes `feat-036`, under **Proposed**.
  - The description and notes below stay until those items are done. The spec says where each note went.
- **Description:**
  - The daily `/discover` crawl of ES/US/BO flat-rate films, with **G7 admission** (ADR 0008, pinned WR constants) and the admission data checks (overview, poster, `runtime > 0`, ≥ 1 genre).
  - One TMDB bundle per admitted film; Wikidata signals by TMDB ID.
  - Availability refresh with `unstreamable_since`; refresh of popularity, votes and `quality_score` from the crawl.
  - The curated provider list per country (spike 08 Q5).
  - `ingestion_runs` and idempotency.
- **Notes:**
  - **From feat-030 (2026-11-25):** `infra/tmdb_mapping.py` (`movie_from_bundle`) maps a bundle to the data model and can be reused; but the refresh must keep the earliest `unstreamable_since` (the mapping sets the refresh time), or eviction by age (Q17) never triggers. `MovieRepository.latest_availability_update()` could then read the last completed refresh from `ingestion_runs`.
  - **Likely split at `/spec` time:**
    - (a) the daily availability refresh over stored films, observable through P1/P6 in search;
    - (b) crawl + G7 admission + bundle fetch.
  - "Films missing from every region's crawl get `streamable: []`" was checked against `/watch/providers` in feat-017 (spike 16 Q1): it held for all 32 G7 leavers, and 2 of 325 sampled leavers were `/discover` misses (a hidden film, never a wrong one). Decide at `/spec` whether a periodic `/watch/providers` re-check of `streamable: []` films is worth its calls.
  - **Make a failed daily run visible** (for example GitHub Actions' failure email, if the job runs there; spike feat-033, question 5). Availability is only as correct as the last refresh.
  - Record admitted and departed counts per run in `ingestion_runs`: feat-017's rates (≈ 24.5 admissions and ≈ 6 departures a day for G7) come from one 5.3-day window.
  - **Metadata re-fetch policy:** for recent films (keywords and certifications fill in after release), plus a **full re-ingest at least every 6 months**, because TMDB's terms (section 1.C) don't allow caching its data for longer (≈ 14.5k calls, ≈ 10 min at 25 req/s; spike 08 Q1, [review, finding 1](checkpoint-2026-11-16/review.md#finding-1-the-tmdb-spike-took-its-storage-rule-from-the-wrong-source)).
  - **Provider aliasing (P1 risk)** of ad tiers and channels onto a parent service (e.g. ES:119/ES:2100):
    - Aliases are applied only when writing `streamable`, and only if catalogue overlap is measured as near-identical: the share of films listed on the alias ID that also list the parent.
    - Otherwise, ask the owner (P7).
    - Spike 08 Q5 offered aliasing only as an option, without evidence.

## feat-035 · Admission with the feat-026 gate, without the era rule → in feature_list.json (2026-12-28) → done (2026-12-29, [handoff](handoffs/feat-035.md))
- **Type:** feature · **Stories:** US1 · **Depends on:** feat-020 (TMDB client, `ingestion_runs`) · **Spec:** `docs/specs/35-admission.md`
- **Origin:** split from `feat-020` at `/spec`, and ordered right after it, before `feat-021` (owner, 2026-12-28). `feat-021` depends on it, because this item stores the corpus that `feat-021` enriches. Many of feat-020's notes above land here; [the feat-020 spec](specs/20-availability-refresh.md) says which.
- **Split at `/spec`** (owner, 2026-12-29): unknown runtime becomes `feat-037` and the metadata re-fetch `feat-038`, both under **Proposed**. The description and notes below stay until those items are done; [the feat-035 spec](specs/35-admission.md) says where each note went.
- **Description:**
  - **The daily `/discover/movie` crawl** of flat-rate films in ES, US and BO: `vote_count ≥ 10`, sliced by release window. It took ≈ 4,300 calls, ≈ 4 min in [spike 16, Q1](spikes/16-recommendation-signals-and-ranking.md#q1-corpus-selection-the-1984-problem-retention).
    - It also refreshes `tmdb_popularity`, `tmdb_vote_*` and `quality_score` (WR with pinned `C = 6.08`, `m = 50`) at no extra calls.
  - **Admission:** the gate "E + unknown runtime + average check" from [spike 26](spikes/26-quality-and-notability-signals.md#summary-and-proposed-changes-owner-review), without the era rule (that is `feat-036`, Proposed):
    - the floor: WR ≥ 5.0 and at least one genre;
    - G7's vote rule for the film's age;
    - the old-film rule: an old film with WR below 6.3 needs 1,000 votes or more, or a critic score of 70 or more (Wikidata), or star power of 15 or more (Option B, owner, 2026-12-17).
    - Star power is counted over the **admitted** films, keyed by TMDB person ID, so the cast's person IDs must be stored. Credits are fetched only for the ≈ 720 candidate old films with mediocre ratings.
    - Plus the admission data checks: an overview and a poster.
  - **One TMDB bundle per admitted film**, stored without a profile or vector until `feat-021`.
  - **Wikidata** `critic_score` and `awards_count` by TMDB ID (P4947), refreshed monthly.
  - **Admitted counts per run** in `ingestion_runs` (architecture Q12).
- **Notes:**
  - **Unknown runtime:** a runtime of 0 means unknown, and such a film fails any maximum-runtime limit. Today `movie_from_bundle` rejects it, while `_breaks_runtime` in `limits.py` and `build_prefilter` in `mongodb.py` let it pass. Change all three and the deterministic evals, or store `runtime: None`. The result then has no runtime, which changes the response model.
  - **Films without a profile:** `Movie.profile` becomes optional, or a separate type holds unprofiled films. The vector index skips documents without a vector.
  - **Metadata re-fetch:** recent films, whose keywords and certifications fill in after release, plus a full re-ingest at least every 6 months (TMDB terms, section 1.C). The 300 seeded films were fetched on 2026-12-18, so they are due by 2027-06-18. A change in the profile inputs triggers re-enrichment through `source_hash`.
  - **Provider aliasing:** measure, on the full corpus, the share of films listed on an ad tier or channel that also list the main service. Alias only if the catalogues are near-identical; otherwise ask the owner (P7).
  - A monthly Wikidata pass was enough for critic scores and awards in [spike 26, question 5](spikes/26-quality-and-notability-signals.md#question-5--size-cost-and-refresh).

## feat-021 · Enrich and embed the full corpus → in feature_list.json (2026-12-28) → done (2026-12-30, [handoff](handoffs/feat-021.md))
- **Type:** feature · **Stories:** US1 · **Depends on:** feat-019, feat-035 (was feat-020 before the split, owner, 2026-12-28) · **Spec:** `docs/specs/21-enrich-embed.md`
- **Description:**
  - Enrich the films the corpus gate admits (≈ 14.5k with G7; spike feat-026 may change the gate) with `gpt-6-luna`, through the Batch API or normal calls (see Notes), and embed `template(profile)` (ADR 0006, 0007).
  - Build the Atlas M0 vector index with every filter path declared.
  - Re-run only when `source_hash`, `prompt_version` or the model changes.
- **Notes:**
  - **From feat-030 (2026-11-25), check on M0:** the in-place `updateSearchIndex` of a vector index (it fails on `mongodb-atlas-local` 8.0.38, so the code drops and re-creates, which means 503s until the index is queryable); the audience pre-filter (`$or` with `$eq: null`, works locally); `numCandidates` (now `20 × limit`, capped at 10,000); whether `exact: true` with a `limit` above 10,000 is accepted (`wait_until_searchable` at 14.5k films).
  - First run on M0 at full scale, so it **measures `$vectorSearch` latency at K = 150 and sets `numCandidates`** (Q7).
  - Check whether Pydantic AI supports the Batch API, or whether the batch job uses the `openai` SDK directly.
  - **Batch or not** (owner concern, 2026-11-19): Batch fits the request/response `LanguageModel` port badly, and each provider's batch API works differently (OpenAI, Anthropic and Google all discount batch jobs by about 50%). Options:
    - (a) **skip Batch in the MVP:** normal calls through the same port, about $1 more, once, for 14.5k films (agent's recommendation);
    - (b) give enrichment **its own port** ("write profiles for these movies"), with a direct adapter and a batch adapter.
    - Decide at `/spec`. Profiling is paid again for every film each time the profile prompt changes, so the corpus size multiplies every prompt iteration.
  - **Exact vs approximate search** (checkpoint discussion, 2026-11-20): measure `exact: true` against approximate search at K = 150, especially with strict filters (for example one Bolivian service plus kids). At about 15k films, exact search may be fast enough and never misses. Also measure the approximate index's recall against exact.

## feat-022 · Ranking and quality evals → in feature_list.json (2026-12-28)
- **Type:** feature · **Stories:** US1, US2 · **Depends on:** feat-021 · **Spec:** [`docs/specs/22-ranking-evals.md`](specs/22-ranking-evals.md) (draft, 2026-12-31)
- **Split at `/spec`** (owner, 2026-12-31): this item is now the hybrid ranking and the ranking eval. The pitch-quality eval becomes `feat-039`, under **Proposed**. Relevance labels come from an LLM judge that the owner checks on about 50 pairs, not from the owner labelling everything (owner, 2026-12-31). At checkpoint 2 (owner, 2027-01-01): the judge is trusted on its self-agreement instead, the owner checks the final top 5 of 10 requests, old films fade with age for requests without an era wish, and an English-language preference goes to Proposed. The spec says where each note below went.
- **Description:**
  - The hybrid step-4 re-score (ADR 0008), with a fixed-scale similarity and `collection_id` dedupe.
  - Relevance labels on the golden requests from `feat-032` (30–50, owner-written) to tune the weights and the scale.
  - Fix the "easy request → demanding classic" failure.
  - *(The constraint-extraction eval moved to `feat-032`, owner, 2026-12-15.)*
  - The **pitch-quality eval**: an LLM judge calibrated on the owner's labels (owner, 2026-11-16). *(→ `feat-039`, 2026-12-31.)*
- **Notes:**
  - **Likely split at `/spec` time:**
    - the hybrid score with the golden set;
    - the pitch-quality eval.
  - The judge disagreed with itself on 26% of items in feat-016, so measure judge agreement before trusting small differences.

## feat-023 · Web UI → in feature_list.json (2026-12-29)
- **Type:** feature · **Stories:** US1, US2, US3 · **Depends on:** feat-018 · **Spec:** `docs/specs/23-web-ui.md`
- **Description:**
  - A thin React client: mood form, country and services pickers (curated list), results with posters, pitches, services and availability date.
  - Attribution (P5); age and privacy notes (product §2, Q14).
  - The "couldn't apply" note for unmapped constraints; mobile-friendly.
- **Notes:**
  - UI tooling and hosting are decided here (Q10).
  - **Slow first search after a quiet period** (owner, 2026-12-28, [product.md §6](product.md#6-scope)): the API scales to zero, so the first search after a quiet period takes about 20 s (18.15 s measured once in feat-034). The UI says so while it waits, e.g. *"Waking up the search, this can take about 20 seconds"*.

## feat-024 · MCP server → in feature_list.json (2026-12-30)
- **Type:** feature · **Stories:** US4 · **Depends on:** feat-018 · **Spec:** `docs/specs/24-mcp-server.md`
- **Description:** an MCP tool over the `SearchMovies` use case. It returns the same structured results as the API, with links, notes and attribution.

## feat-036 · The era rule of the corpus gate
- **Origin:** split from `feat-020` at `/spec` (2026-12-28). Ordered after `feat-024` and before `feat-025` (owner, 2026-12-28), so the UI and the MCP server aren't delayed and the deployed demo runs on the full approved gate. `feat-021`'s enrichment only adds what is missing, so the films it admits are enriched by the daily job.
- **Type:** feature · **Stories:** US1 · **Depends on:** `feat-035` · **Spec:** `docs/specs/36-era-rule.md`
- **The rule:** admit a film that fails the vote rule when at least 2 of its 3 era signals reach the median for its era: Wikipedia languages, English Wikipedia views, and box office in US dollars (TMDB revenue of $10k or more, else Wikidata). It also needs a raw TMDB average of 5.0 or more (the average check).
  - Indian-language films follow the same rules (owner, 2026-12-17).
  - It adds ≈ 1,322 films ([spike 26, question 4](spikes/26-quality-and-notability-signals.md#question-4--the-gate)).
- **Inputs for the whole catalogue (≈ 51k films)**, from [spike 26, question 5](spikes/26-quality-and-notability-signals.md#question-5--size-cost-and-refresh):
  - a monthly Wikidata bulk pass (≈ 15 min, measured);
  - page views, through the per-article API (≈ 3.25 h once, estimated, then ≈ 100 calls a day) or the monthly dump (a 3.86 GB download).
- **The era medians are pinned as constants**, like WR's `C` and `m`, and recomputed only as a gate revision.
- **Still open from spike 26:** how fast the rule admits films each day, and how often its inputs change.

## feat-025 · Deploy, README and demo
- **Type:** feature · **Stories:** — · **Depends on:** feat-022, feat-023, feat-024, feat-034, feat-036 (owner, 2026-12-28) · **Spec:** `docs/specs/25-deploy-readme.md`
- **Description:**
  - Deploy the UI and the MCP server where spike `feat-033` recommends. The API is deployed earlier, in `feat-034` (owner, 2026-12-15), and the daily job in `feat-020` (owner, 2026-12-28). Measure latency from the host again with the full corpus (Q7).
  - README with the architecture diagram, eval results, cost per query and design decisions; a 3-minute demo (product §7).

---

## Proposed (not yet ordered by the owner)

Agent ideas and proposed splits wait here until the owner moves them into **Ordered**. Never built from here.

- **`feat-035` · Admission with the feat-026 gate, without the era rule** (split from `feat-020` at `/spec`, 2026-12-28). **→ in `feature_list.json` and Ordered, right after `feat-020` (owner, 2026-12-28).** The detail is in its [Ordered section](#feat-035--admission-with-the-feat-026-gate-without-the-era-rule--in-feature_listjson-2026-12-28).
- **`feat-036` · The era rule of the corpus gate** (split from `feat-020` at `/spec`, 2026-12-28). **→ Ordered after `feat-024`, before `feat-025` (owner, 2026-12-28).** The detail is in its [Ordered section](#feat-036--the-era-rule-of-the-corpus-gate).
- **`feat-037` · Admit films with unknown runtime** (split from `feat-035` at `/spec`, owner, 2026-12-29).
  - **Type:** feature · **Stories:** US1, US2 · **Depends on:** `feat-035` · **Spec:** `docs/specs/37-unknown-runtime.md`
  - **What:** TMDB uses runtime 0 for "unknown". Such a film is admitted and stored with **`runtime: None`** (owner, 2026-12-29). It fails any maximum-runtime limit, and the API result shows no runtime: the field becomes nullable, a small change to the API response (US5).
  - **Changes:** the data check in admission and `movie_from_bundle`; `_breaks_runtime` in `domain/limits.py`; `build_prefilter` in `infra/mongodb.py` (check that the Atlas `lte` filter doesn't match a null runtime); the response model; the deterministic evals that check runtime (owner-approved, they need the `tests-approved` label).
  - **Why it can wait:** 22 G7 films had runtime 0 on 2026-12-15, and the owner said yes to 9 of the 10 rated ([spike 26, question 4](spikes/26-quality-and-notability-signals.md#question-4--the-gate)). The daily crawl re-checks every film that isn't stored, so they are admitted on the first run after this item ships.
- **`feat-038` · Re-fetch stored metadata within TMDB's 6-month limit** (split from `feat-035` at `/spec`, owner, 2026-12-29).
  - **Type:** feature · **Stories:** US1 · **Depends on:** `feat-035` · **Spec:** `docs/specs/38-metadata-refetch.md`
  - **Deadline:** TMDB's terms (section 1.C) allow caching its data for at most 6 months. The 300 seeded films were fetched on 2026-12-18, so they are due by **2027-06-18**; the films of `feat-035`'s first run are due 6 months after it.
  - **Proposal from the `feat-035` `/spec`:** each day, re-fetch the bundles of the films with the oldest `metadata_fetched_at` (stored films ÷ 150, about 100 calls), so no film passes about 5 months; plus films released in the last year, monthly, because their keywords and certifications fill in after release.
  - It never touches the profile, the vector or availability. A change in the profile inputs triggers re-enrichment through `source_hash` (`feat-021`). It also gives the 300 seeded films their `cast_ids`, which star power counts.
- **`feat-039` · Pitch-quality eval** (split from `feat-022` at `/spec`, owner, 2026-12-31).
  - **Type:** feature · **Stories:** US1 · **Depends on:** `feat-022` · **Spec:** `docs/specs/39-pitch-eval.md`
  - **What:** an on-demand eval of the pitches from [Step 5: Re-rank and pitch](architecture.md#step-5-re-rank-and-pitch): an LLM judge rates each pitch against the pitch rule ([product rule P2](product.md#3-product-rules): about the movie and never about the user, every fact from the movie's data, no spoilers, makes you want to watch it), calibrated on the owner's ratings (owner, 2026-11-16). The length limit is already a deterministic eval.
  - **Notes:**
    - The spike 16 judge disagreed with itself on 26% of items, so measure the judge's self-agreement and its agreement with the owner before trusting small differences.
    - Reuse what `feat-022` builds: its request set, its cached intents and candidates, the judge's batching, caching and cost guard, and its owner-check rating sheet.

- **Prefer English-language films when the request names no language** (from feat-022's checkpoint 2, owner, 2027-01-01). In the first ranking eval, 23–26% of the new top-5 films were not in English for requests that named no language (today's order: 33%). The owner rated an Indian film 0 for a request that didn't ask for one, and [product.md](product.md#2-the-one-task-mvp) already accepts a lean toward English-language films. Proposal: a small score lift for English-language films when `original_languages` is empty, like the preferred-genre lift (0.05), measured with the ranking eval. Decide first whether a mood text written in Spanish should lift Spanish-language films instead (users in ES and BO).
- **Step 2 never marks a request "specific", and misses "golden age" as an era** (found by feat-022's ranking eval, 2027-01-01). On the 34 eval requests, step 2 chose `specificity: specific` for none: all 4 requests written to be specific came back `medium`, so the weights for specific requests are never used. For *"a classic Hollywood film from the golden age"*, step 2 chose `classic_or_any_era` with no year limit, so *Once Upon a Time in... Hollywood* (2019) ranks first. Proposal: step-2 prompt rules for both, with the ranking eval's hint report (`uv run poe eval-ranking report`) and the extraction eval as the checks.
- **Catch a deployed database that lags the code** (from the 2026-12-29 incident, [harness log](harness-log/2026-12-29-feat-031-cloud-database-not-migrated.md)): feat-031 added four filter paths and three document fields; the cloud database wasn't migrated after the merge, so for about 22 hours every live search with a content limit failed with *Service unavailable*. Proposal:
  - `GET /health` (the Cloud Run startup probe and the deploy smoke check) also checks that the live vector index declares every path in `FILTER_PATHS`, and answers 503 if not. A new revision then never takes traffic, and the deploy run fails visibly, instead of serving 503s on some searches.
  - Until then: `/handoff` lists any change to `FILTER_PATHS` or the document shape as a required post-merge step under **Waiting on owner**, not under *Unverified*.
- **Bring the search latency back within the owner's targets on the full corpus** (from feat-021's measurement, 2026-12-30, [handoff](handoffs/feat-021.md)): with 15,274 films, 30 warm searches on the deployed API had p95 **8.70 s**, over the owner's 8 s target ([product.md §6](product.md#6-scope)); with 300 films (feat-034) it was 5.68 s. The search itself is not the cause (retrieve p95 105 ms). The two LLM calls are: `understand` p95 3.67 s (2.16 s before) and `pick_and_pitch` p95 4.49 s. Step 5 now always gets 25 candidates, about 8,860 input tokens a search (cost per search $0.000807, up from $0.000554). With 30 searches the p95 is the second-slowest one, so it is noisy. Proposal:
  - first, re-measure after the exact-search deploy with 60 searches, to see whether the miss is real;
  - if it is: fewer or shorter candidate cards for step 5 (fewer tokens, faster and cheaper), measured against the ranking eval so quality doesn't drop. `feat-022` (ranking) changes step 4 and may be the natural place for it.
  - **The first search after a quiet period** took **27.3 s** in the same session (one sample), over the roughly 20 s accepted (feat-034: 18.15 s). The container boot took 16.0 s against 7.2 s; feat-021 changed nothing the API loads at startup, so measure a few more before acting. A free trim: the startup probe every 2 s instead of 5 s (2–3 s, noted in feat-034).
- **Second OpenAI model behind Pydantic AI `FallbackModel`** → moved to [product.md, Future enhancements](product.md#8-future-enhancements) (owner, 2026-12-15).
- **Spike checklist for the reviewer, and cross-tool review** (chore, from the [2026-11-16 checkpoint review](checkpoint-2026-11-16/review.md#finding-3-the-reviewer-cant-catch-spike-errors-and-reviews-with-the-same-model)): add a spike/design-doc section to `.agents/agents/reviewer.md` (every number traced to a raw output, measured/estimated/documented labels, extrapolations and not-run options marked, terms claims quoted, handoff says no more than the report), and a rule that spikes and design documents are reviewed with the other machine's tool before merge. **→ done in `feat-027` (2026-12-15, [handoff](handoffs/feat-027.md)).**
  - Evidence from feat-017: the reviewer got this checklist in its prompt (trace each number to an output file, re-check derived arithmetic, labels and sample sizes, script logic). It recomputed every figure from the raw data and found 8 real issues, including one that contradicted an owner decision. The prompt is quoted in `docs/handoffs/feat-017.md`.
- **Clean up stale and duplicated numbers** (chore, from the [checkpoint review, finding 8](checkpoint-2026-11-16/review.md#finding-8-the-same-numbers-live-in-too-many-places)): fix the stale lines it lists (`docs/metrics.md` §1.3–§1.4, README stack and status, spike 11 and 16 summaries), and reduce `docs/metrics.md` §1.4 to links to the spike reports. **→ done in `feat-027` (2026-12-15, [handoff](handoffs/feat-027.md)).**
- **"5 more" reuses the first intent** → moved to [product.md, Future enhancements](product.md#8-future-enhancements) (owner, 2026-12-15).
- **Golden set of 30–50 requests with expected filters** (owner work, from the [checkpoint review, finding 5](checkpoint-2026-11-16/review.md#finding-5-evaluation-is-the-real-bottleneck-start-the-golden-set-early)): start early, because it needs the owner's time; it feeds the constraint-extraction eval right after the walking skeleton, and later the ranking evals. **→ in `feature_list.json` as `feat-032` (owner, 2026-12-15).**
- **Walking skeleton Slice B (`feat-028`): real `fastembed` `Embedder` adapter and seed embeddings** (proposed split from `feat-018` `/spec`, 2026-11-22): implement the in-process `fastembed` (`BAAI/bge-small-en-v1.5`, 384-d) `Embedder` adapter in `infra`, verify that `query_embed` prefixes BGE's query instruction (Checkpoint Part D), embed the ~300 spike-16 seed profiles using `template(profile)` (ADR 0007), and measure cold-start and warm query-embedding latency end to end (Checkpoint Finding 2). Depends on `feat-018`. **→ in `feature_list.json` as `feat-028`, part 3, after `feat-030` (owner, 2026-11-24).**
- **Walking skeleton Slice C (`feat-029`): real Pydantic AI `gpt-6-luna` `LanguageModel` adapter and end-to-end live search** (proposed split from `feat-018` `/spec`, 2026-11-22): implement the `LanguageModel` adapter in `infra` with Pydantic AI (`OpenAIChatModel`, `gpt-6-luna`, `NativeOutput`, `reasoning_effort="none"`, ADR 0006), verify `ModelRetry` with validation error feedback on the live model for steps 2 and 6, populate real token counts and USD cost in `trace`, and measure the first end-to-end search latency numbers (architecture Q7). Depends on `feat-018`, `feat-028`. **→ in `feature_list.json` as `feat-029`, part 4 (owner, 2026-11-24).**
- **Content limits in the search: genre, director, main cast, keyword flags** (owner requirement, 2026-11-24: "those additional constraints are added"; the v1 list is not frozen, [ADR 0005](decisions/0005-closed-vocabulary-mirror-schema.md)): build what spike feat-026 question 7 recommends.
  - New `QueryIntent` fields and intent-prompt rules (including when a genre is *required*, "only horror", and when only *preferred*, "an action movie"); the mirror fields (`genres` and `credits` are already in the data model, §5); their pre-filter paths and step-4 checks; content in the vector text if the spike recommends it.
  - Extend the deterministic evals, and add the content requests to the extraction eval.
  - Suggested position: right after `feat-026`, since it needs the spike's answer and the real LLM (`feat-029`). Depends on `feat-026`, `feat-029`. **→ in `feature_list.json` as `feat-031`, right after `feat-026` (owner, 2026-11-24).**
- **Does BGE's query instruction help?** (from the feat-028 `/spec`, 2026-11-30): `fastembed` 0.9.1 adds no instruction to queries for `bge-small-en-v1.5`, so spikes 11 and 16 measured retrieval without it, and feat-028 keeps it that way. Once a ranking eval exists (`feat-022`, or the profile-quality eval in `feat-019`), compare `semantic_description` with and without BGE's *"Represent this sentence for searching relevant passages: "* prefix. Our queries are written in the style of the film profiles, a case where the model card calls the instruction optional, so it may help, do nothing or hurt.
- **Set ONNX Runtime's thread count on the host it is deployed to** (from feat-028's measurements, 2026-11-30): on the Windows laptop (i7-1365U, 2 fast and 8 efficient cores), a bare model call took p50 90 ms with ONNX Runtime's default thread pool and 30 ms with 4 threads (60 calls each, in 3 rotated rounds; a single pass the run before gave 94 and 31 ms) ([feat-028 handoff](handoffs/feat-028.md)). The best value depends on the host's CPUs (a 1-vCPU Cloud Run instance differs from a laptop), so measure it there and pass `threads` to `TextEmbedding`. A candidate for the deploy feature (`feat-025`). Also measure the cold start there: importing `fastembed` took 3.6–4.9 s on the laptop, and the API 9.8–13.7 s to start, which matters if the API scales to zero. **→ measured in spike `feat-033` (question 1): a small gain, so optional in `feat-034` (2026-12-18).**
- **References in specs are links, and the query steps get headings** (from the owner's feat-018 spec review, 2026-11-24): the owner couldn't find "the deterministic step-4 checks" in `docs/architecture.md`. They are there (§3, step 4, *Check and rank candidates*), but the steps are a numbered list with no headings, and the spec used a different name. Proposal: (1) give each query step its own heading in architecture §3, so links can point to it and GitHub's outline lists it; (2) a `/spec` rule: link every reference to another document to its section on first use, using the name that document uses; (3) keep one source per fact (architecture for how, product for rules); learning guides and specs link to it, never copy it. **→ done in part (4) of `feat-027` (2026-12-15, [handoff](handoffs/feat-027.md)).**
- **Spike reports 08, 09 and 10 still state weak numbers as facts** (found in feat-027's review, 2026-12-15; all three are in the [checkpoint review](checkpoint-2026-11-16/review.md#finding-2-some-weak-numbers-became-facts-in-the-decision-records)'s finding 2 family, and feat-027 only pointed readers at the checkpoint guide instead of editing them): (1) spike 10 §4 says 20,000 profiles "takes 11.77 minutes", but the raw key is `estimated_20k_profiles_s`, scaled from 200 distinct profiles repeated five times; (2) spike 09 §1's 768-d disk cell says `~183.4 (measured delta)`, while `spikes/09-atlas/report.json` has a live 768-d value of 291.57 MB; (3) spike 08 §5 shows per-service counts from a `/discover` query that the checkpoint guide rates as upper limits, with no caveat in the report. Proposal: one-line *Update* notes in each report, as spike 08 §7 has.
