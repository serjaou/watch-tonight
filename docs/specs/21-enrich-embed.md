---
id: feat-021
stories: [US1]
status: approved
---
# Enrich and embed the full corpus

## Goal
Every stored film gets a profile and a vector, so every admitted film becomes searchable. A new step at the end of the daily job writes the profile with feat-019's profiler (normal OpenAI calls, not the Batch API) and the vector with the embedder. It only redoes a film when its profile inputs, the prompt, the model or the embedding model changed, and it stops at a spending limit per run. The first full pass (about 15.3k films) runs once, from the laptop against the cloud database. Then `$vectorSearch` is measured on the full corpus on M0 at K = 150, and the search mode is chosen from those measurements. Owner decisions, 2026-12-29: normal calls, profile every stored film, first pass from the laptop, a limit of $0.10 per run.

## Acceptance tests (written or approved by the owner)
In `tests/acceptance/test_enrich_embed.py`. Tests 2–7 run offline in `uv run poe check`, with a fake profiler and a fake embedder that returns fixed vectors. Test 1 is an `integration` test (`mongodb-atlas-local`, `uv run poe test-all` and CI). No test calls OpenAI.

1. - [ ] **An admitted film becomes searchable after enrichment, and nothing else changes (`integration`).** Local Atlas holds 3 films that are already current (profile `p1`, current `source_hash`, current models) and 2 films stored by admission without a profile, on `ES:8`. When enrichment runs:
   - the 2 new films get `profile`, `embedding`, `embedding_model`, `prompt_version: "p1"`, `model: "gpt-6-luna"`, `source_hash` and `updated_at`. Every other field of every document stays identical (availability, today's TMDB numbers, critic fields, admission fields);
   - the profiler is never called for the 3 current films;
   - a search for ES with service 8 returns the 2 new films, once the index has caught up;
   - a second run calls the profiler and the embedder 0 times and changes no document.

   -> `test_enrichment_makes_admitted_films_searchable_and_touches_nothing_else`
2. - [ ] **Only what changed is redone.** For one stored film:
   - no profile → profile and vector;
   - `prompt_version` is not `p1` (the 300 seeded films have `spike16-base`) → profile and vector;
   - `model` is not `gpt-6-luna` → profile and vector;
   - a changed profile input (overview, keywords, certification…) changes `source_hash` → profile and vector;
   - only `embedding_model` differs → a new vector from the stored profile, with 0 LLM calls;
   - only `streamable`, votes, popularity or critic fields changed → nothing.

   -> `test_only_films_with_changed_inputs_or_versions_are_redone`
3. - [ ] **The spending limit stops a run cleanly.** 20 films need a profile, each fake call costs $0.001, the limit is $0.005, and the run makes 1 call at a time:
   - exactly 5 films get a profile and a vector, the most popular first (`tmdb_popularity` descending, then `_id`);
   - the run is `completed` with `left_for_next_run = 15`;
   - the next run starts with the 6th most popular film.
   - With several calls at a time, no new call starts once the estimate reaches the limit; calls already sent finish and are stored.

   -> `test_spend_limit_stops_the_run_and_the_next_run_continues`
4. - [ ] **A failure never leaves a film half done, and a bad run fails loudly.** With 200 films to profile:
   - 1 film's profile is still invalid after the retry (`LanguageModelError`). That film keeps no profile and no vector. The other 199 are stored. The run is `completed` with `errors = 1`, and its spent tokens count towards the cost. The next run tries it again;
   - 5 films fail (more than 1%, but not more than 5): the run is `completed` with `errors = 5`. 6 films fail (more than 1% and more than 5): the run is `failed` and the command exits non-zero. The films already stored keep their profiles (owner, 2026-12-30: a floor of 5, so one stubborn film doesn't fail every daily run of about 25 films; this replaced "3 films fail → failed");
   - OpenAI rejects the key, or the quota is used up: the run is `failed` at once and nothing is written;
   - a whole batch of 20 calls fails: the run stops early ("OpenAI looks down");
   - a film's profile and vector are written in one update, never one without the other.

   -> `test_enrichment_failures_skip_films_and_fail_the_run`
5. - [ ] **Every enrichment run is recorded in `ingestion_runs`.** The record has:
   - `kind: "enrichment"`, `status`, `started_at`, `finished_at` and `failure_reason`;
   - the counts `stored`, `needed_profile`, `needed_vector_only`, `profiled`, `embedded`, `errors` and `left_for_next_run`;
   - `max_cost_usd` and the usage: `input_tokens`, `output_tokens`, `cost_usd` (estimated from the price table, not billed) and `retries`.

   -> `test_enrichment_run_is_recorded_with_counts_and_spend`
6. - [ ] **The daily job enriches after admission and the refresh.** One command runs admission, the [availability refresh](20-availability-refresh.md), then enrichment.
   - Enrichment runs even when an earlier step failed.
   - Films admitted that day are enriched in the same execution.
   - The exit code is 0 only when all three steps completed.
   - Without `OPENAI_API_KEY`, admission and the refresh still run, the enrichment step fails, and the job exits non-zero. Its output names the variable and never prints a secret.

   -> `test_daily_job_admits_refreshes_then_enriches`
7. - [ ] **`uv run poe enrich` is safe to run by hand.**
   - Without `--allow-remote`, it exits non-zero before any write when the database isn't on this machine, and never prints the URI.
   - Without `OPENAI_API_KEY`, it exits non-zero naming the variable, before any database write or LLM call.
   - `--max-cost` sets the run's spending limit (default $0.10), and `--limit N` profiles at most N films.

   -> `test_enrich_command_guards_and_options`

## Evidence (recorded in the handoff, not tests)
- **Local trial** (local Atlas, about $0.04): `uv run poe enrich --limit 50`, plus the 300 seeded films, which `p1` re-profiles. It records the time per call (p50, p95), films per second, embedding speed, retries, tokens and estimated cost.
- **First full pass on the cloud database** (from the laptop, `--allow-remote --max-cost 2.50`). It starts after the first live admission run on M0 has completed, a step the owner is waiting on. It records:
  - duration, films profiled, errors, retries, `429` answers, tokens and estimated cost (about $1.70). The owner compares the cost with the OpenAI usage page;
  - M0 storage afterwards, as a share of 512 MB. Estimate: about 25 MiB today plus about 5 KB of vector and profile per film, so about 110 MiB.
- **Profile spread at scale:** how `viewing_effort`, `tone` and `intensity` are spread over the whole corpus, so a collapse like spike 16's shows up. Also 10 random profiles (title, fields, summary) in a gitignored file for the owner to read.
- **`$vectorSearch` on M0 at K = 150** ([Step 3: Retrieve](../architecture.md#step-3-retrieve)), with a read-only script. It uses 30 fixed mood descriptions with 3 filter sets: a broad one (US, Netflix), a strict one (BO, one service, `kids`) and content limits. For each set:
  - exact search against approximate search at `numCandidates` 1,500, 3,000 (today's `20 × limit`) and 10,000: latency p50 and p95, and how many of exact search's 150 results approximate search also finds (recall);
  - whether the audience pre-filter works on M0;
  - whether `wait_until_searchable` works at about 15k films: it runs exact search with `limit` set to the film count, which is above 10,000.
- **The deployed API on the full corpus:** 30 warm searches (`scripts/measure_deployed.py`), p50 and p95 against the 8 s target in [product.md §6](../product.md#6-scope), plus one search after a quiet period.
- `uv run poe check` and `uv run poe test-all` pass. Total OpenAI spend reported (about $1.75 with the trial).

## Out of scope
- **The Batch API.** Normal calls were chosen (owner, 2026-12-29). ADR 0006 gets an "Amended" item.
- Ranking weights, the fixed similarity scale, and the pitch-quality eval: `feat-022`.
- Re-fetching TMDB metadata: `feat-038`. When a re-fetch changes a film's profile inputs, this feature's `source_hash` check re-profiles it.
- Storing vectors as packed binary to save space. If M0 storage gets tight, it goes to Proposed.
- A new owner-rated profile sample. feat-019's 30-film eval stays the quality gate for the prompt.
- Retiring `scripts/seed_skeleton.py`.

## Design notes (with C# comparison where helpful)
- **Which films, and what to redo:** a pure function in `domain/enrichment.py` compares a film's stored provenance with today's versions (test 2). The provenance is `source_hash` from `compute_profile_source_hash(ProfileInput.from_movie(...))`, `prompt_version`, `model` and `embedding_model`, as in [Offline pipeline](../architecture.md#4-offline-pipeline). It answers "profile and vector", "vector only" or "nothing". Every stored film is a candidate, including the 11.6% on no curated service and the films that stream nowhere today (owner, 2026-12-29: about $0.19 more, and a film that moves to a curated service is searchable at once).
- **Order and the spending limit:** most popular first, so a run cut short by the limit has already done the films most likely to be shown.
  - The estimate is tokens × the price table in `infra/llm.py`, the same number the search trace uses.
  - At $0.10 a run (about 900 films), a deployed prompt change re-profiles the corpus over about 17 days instead of all at 04:00 with nobody watching. A manual run passes `--max-cost`.
- **One run** (`application/enrich_films.py`, `EnrichFilms`, with an injected clock):
  1. read every film's profile inputs and provenance, about 18 MB from M0 a day (estimate);
  2. choose and order the work;
  3. in chunks of 100: profile the chunk's films with up to 8 calls at a time;
  4. embed all the chunk's profile texts in one `embed_documents` call on a worker thread (`asyncio.to_thread`, like `Task.Run`);
  5. write the chunk with one bulk write, a `$set` of the profile, vector and provenance fields only (never a replace).
  - A crash loses at most one chunk's spend, about $0.01.
  - `updated_at` is the run's start.
- **Ports ([Layers and ports](../architecture.md#2-layers-and-ports)):**
  - `MovieProfiler` (feat-019) is used as it is.
  - The embedder's port gains `embed_documents`, which `FastEmbedEmbedder` already has.
  - A new `ProfileStore` port has two methods: the enrichment state of every film, and a profile-and-vector write. It is separate from `CatalogueStore`, as admission's port is separate from `MovieRepository`. `MongoCatalogue` and the in-memory catalogue implement it.
- **Failure policy (as in feat-020 and feat-035):**
  - The run fails, and the command exits non-zero, when more than 1% of attempted films, and more than 5 films, still fail (the floor: owner, 2026-12-30, from review finding 2). Without it, one film that never gets a valid profile would fail every daily run, its Cloud Run retry and the alert, because it is retried every day.
  - It stops at once on a rejected key or a used-up quota (OpenAI's `insufficient_quota`).
  - It stops early when a whole batch of 20 calls fails.
  - Ordinary `429` rate-limit answers and `5xx` errors are retried by the OpenAI client inside Pydantic AI. A film whose call still fails is counted in `errors` and tried again the next run.
- **The daily job:** `daily_ingest` gains an optional third step. `run_daily(admit, refresh)` keeps working, so the protected feat-035 test (`test_daily_job_admits_then_refreshes`) still passes. `jobs/enrich_films.py` adds `uv run poe enrich` (`--allow-remote`, `--max-cost`, `--limit`, `--concurrency`).
- **Hosting** ([Cross-cutting](../architecture.md#6-cross-cutting)): the Cloud Run Job `watch-tonight-refresh` keeps its name, schedule and alert. `deploy.yml` changes it in two ways:
  - it adds the existing `OPENAI_API_KEY` secret;
  - it raises memory from 512 MiB to 1 GiB, because the embedder adds about 250 MiB (feat-028) to admission's 168.7 MiB peak. A local run of the daily job measures the new peak first.
  - Estimate: about 35 min a day at 1 GiB is about 63,000 GiB-seconds a month, next to the API's 60,400 at 10k searches ([spike 33, question 2](../spikes/33-deployment-hosting.md#2-what-does-it-cost-per-month)). Both fit in the 360,000 free.
  - A normal day enriches about 25 new films, a few seconds of calls, plus the model load.
- **Search mode, chosen from the M0 measurements:** if exact search's p95 is at most 500 ms for all 3 filter sets, `search()` uses `exact: true` (no `numCandidates`), because it never misses a film. Otherwise it stays approximate, with the smallest `numCandidates` whose recall is at least 95%. The 500 ms leaves room inside the 8 s target: the warm p95 was 5.68 s with retrieval at 35 ms in [feat-034](../handoffs/feat-034.md). `FILTER_PATHS` doesn't change, so the cloud vector index needs no migration ([harness log, 2026-12-29](../harness-log/2026-12-29-feat-031-cloud-database-not-migrated.md)).
- **Cost:** feat-019 measured $0.003336 for 30 films with `p1`, about $0.000111 a film, with OpenAI's prompt cache. That gives about $1.70 for about 15.3k films, about $0.003 a day for about 25 new films, and about $1.70 again for each future prompt version. The 300 seeded films are re-profiled once because their `prompt_version` is `spike16-base`, which changes the live demo's results.
- **Docs this feature updates:**
  - architecture §1 (Enrich: normal calls), §2 (the ports), §3 step 3 and "Measured so far" (the search mode and the M0 numbers), §4 (Enrichment and Idempotency), §5 (the `enrichment` run kind), §6 (the job's third step, memory and secret; the cost line), Q6 (no Batch) and Q7 (measured on the full corpus);
  - ADR 0006 (an "Amended" item: normal calls for enrichment);
  - [deployment.md §7](../deployment.md#7-daily-availability-refresh-job-feat-020): the third step, the secret, the memory and the first pass;
  - `docs/conventions.md` (`poe enrich`) and metrics.
- **The backlog's notes on feat-021, and where each goes:**
  - Batch or not → decided: normal calls, through the existing port.
  - Pydantic AI's Batch support → not needed.
  - The M0 checks from feat-030: the audience pre-filter and `exact` with a `limit` above 10,000 → measured here. `numCandidates` → measured here, and it decides the search mode. In-place `updateSearchIndex` → not needed, because the index definition doesn't change.
  - Exact against approximate search, and recall → measured here.
  - `$vectorSearch` latency at K = 150 → measured here.

## Open questions (must be empty before status: approved)
- None. The owner chose normal calls, every film, the first pass from the laptop, and $0.10 a run on 2026-12-29.
