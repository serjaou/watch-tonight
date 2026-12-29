# Handoff: `feat-021` — Enrich and embed the full corpus

- **Status:** **in progress.** The code, tests, local trials and docs are done. The first full pass on the cloud database (M0), the `$vectorSearch` measurements there, the search-mode change that follows from them, and the deployed-API measurement wait for the first live admission run on M0 ([deployment.md §7](../../deployment.md#7-daily-availability-refresh-job-feat-020)).
- **Type:** `feature` · spec [docs/specs/21-enrich-embed.md](../../specs/21-enrich-embed.md) (approved 2026-12-29)
- **Date:** 2026-12-29
- **Machine · Tool:** Windows · Claude Code
- **Branch:** `feat-021-enrich-embed`
- **Reviewer (rounds / findings):** `2 (15 + 5)`: 19 fixed, 1 waits for the owner; see [Review](#review).
- **Where this file goes:** it moves to `docs/handoffs/feat-021.md` (links one level up) when the task is complete; the harness allows files there only for finished items.
- **Cost so far:** `$0.0510` OpenAI, estimated from logged tokens (two local trials). The spec's estimate for the whole feature is about $1.75.

## Summary & outcome
- **What to redo** (`domain/enrichment.py`, `needed_work`): a film needs a profile and a vector when it has no profile, or its `prompt_version`, `model` or `source_hash` differs from today's; a vector only (no LLM call) when only `embedding_model` differs or the vector is missing; otherwise nothing. Availability, votes, popularity and critic fields never trigger it.
- **One run** (`application/enrich_films.py`, `EnrichFilms`): read every film's state, order by `tmdb_popularity` descending then `_id`, then in chunks of 100: up to 8 LLM calls at a time, one `embed_documents` call on a worker thread, one bulk write of `$set` (profile, vector, provenance, `updated_at`). Never a replace and never an upsert.
  - **Spending limit:** no call starts once the estimated cost reaches `max_cost_usd` ($0.10 by default); calls in flight finish and are stored. After the limit, the films still needing a profile are counted in `left_for_next_run` at once; vector-only films are still done.
  - **Failures:** the run fails above 1% failed films, stops at once on a rejected key or used-up quota (`LanguageModelAccessError`), stops after 20 failures in a row ("OpenAI looks down"). An unexpected error (database, embedding) fails the run with counts that still add up, and re-raises.
- **The daily job** (`jobs/daily.py`): admission, the refresh, then enrichment; each runs even when an earlier one failed; exit 0 only when all three completed. Without `OPENAI_API_KEY` (or with a model that has no price row) the enrichment step fails with a message naming what is missing.
- **`uv run poe enrich`** (`jobs/enrich_films.py`): `--allow-remote`, `--max-cost` (default 0.10, finite, ≥ 0), `--limit`, `--concurrency`. It refuses a remote database, a missing key or a model without a price before any connection.
- **Hosting** (`deploy.yml`): the job gets the existing `OPENAI_API_KEY` secret and 1 GiB instead of 512 MiB.
- **Embedder:** `BATCH_SIZE` 64 → 16, to keep ONNX Runtime's working memory down (measured below).
- **Evidence scripts:** `scripts/enrichment_report.py` (a timed enrichment or daily-job run, peak memory, profile spread, 10 sample profiles) and `scripts/measure_vector_search.py` (read-only `$vectorSearch` measurement at K = 150).
- **Docs:** architecture §1, §2, §4, §5, §6, Q4, Q6; [ADR 0006](../../decisions/0006-runtime-llm-openai-pydantic-ai.md) item 6 (amended: normal calls, not the Batch API); [deployment.md §7](../../deployment.md#7-daily-availability-refresh-job-feat-020); conventions (`poe enrich`, the two scripts). Architecture §3 step 3, "Measured so far" and Q7 wait for the M0 numbers.

### Deviations from the spec
- **A separate `DocumentEmbedder` port** instead of adding `embed_documents` to `Embedder` (the spec's design note says "The embedder's port gains `embed_documents`"). Adding it to `Embedder` would break every search fake. `FastEmbedEmbedder` implements both.
- **`MissingSettingError` and `LanguageModelAccessError`** are new in `domain/errors.py`, so the application layer can catch them without importing infra. `PydanticAIMovieProfiler` maps Pydantic AI's `ModelAuthenticationError` (401/403) and `ModelQuotaExceededError` (`insufficient_quota`) to `LanguageModelAccessError`; an ordinary 429 stays a per-film error.
- **The job sets the OpenAI client's HTTP retries to 5** (`HTTP_RETRIES`; the online search keeps its default).
- **The job refuses a model with no row in the price table** (review finding 1): the estimate would be 0 and the limit would never stop a run.
- **The local trial ran as the whole daily job** capped by cost (`$0.04`, then `$0.01`), not `poe enrich --limit 50`. It covers more: it also measured the daily job's memory. It profiled the 395 most popular films; only 3 of them were among the 300 seeded films, so 297 still have `spike16-base` locally.
- **A Cloud Run retry of a failed execution runs enrichment again**, so a bad day can spend up to $0.20.

## Evidence

### Local trial 1: the daily job, enrichment capped at $0.04 (2026-12-29, Windows, local Atlas)
```text
$ uv run python scripts/enrichment_report.py --daily --max-cost 0.04
admission            completed  328.4 s  admitted 29 (votes 21, star_power 8), 0 errors
availability_refresh completed  797.2 s  15,298 refreshed, 409 changed, 20 left everywhere, 0 errors
enrichment           completed  120.0 s  profiled 395, embedded 395, errors 0, retries 0,
                                         left_for_next_run 14,903, needed_profile 15,298,
                                         input 783,093 / output 51,631 tokens, cost $0.04076192
total 1250.1 s · peak memory 847.4 MiB (sampled every 5 s) · OpenAI client retries 0
LLM call p50 1.804 s, p95 3.504 s, max 5.687 s (395 calls) · 3.29 films/s · $0.00010319 a film
embedding 395 texts in 4 calls, 15.5 s (25.4 texts/s, batch 64)
```
- The spend went $0.0008 over the limit: the calls already in flight when the estimate reached it.
- The log showed a flaw, fixed in `0624bd9`: after the limit, the loop walked all 153 remaining chunks, skipping every film.
- **Profile spread over the 395 `p1` profiles** (spike 16's collapse would show here):
  - `viewing_effort`: engaging 243, easy 115, demanding 34, comfort_background 3;
  - `intensity`: 4: 178, 3: 120, 2: 85, 5: 9, 1: 3;
  - `pacing`: fast 189, medium 171, slow 35; `ending_feel`: tense_cathartic 142, bleak_or_ambiguous 71, uplifting 69, bittersweet 66, warm_resolved 47;
  - `tone` (up to 3 each): exciting 203, tense 165, funny 105, dark 101, whimsical 95, epic 77, thoughtful 76, heartwarming 75, …, cozy 10;
  - `content_warnings`: violence 331, strong_language 123, horror_scares 43, …; 49 films with none.
  - These are the most popular films (blockbusters), so "engaging", "exciting" and violence lead; the spread over the whole corpus comes with the M0 pass.
- **10 random profiles** are in `.harness/enrichment_profiles_local.txt` (gitignored: derived from TMDB data), e.g. Shrek (funny, whimsical, heartwarming; intensity 2; no warnings), Dunkirk (tense, epic, thoughtful; intensity 4; violence), Green Book, Toy Story 2, Frankenstein (2025).

### Memory: where the 847 MiB went, and batch 16
One process, the local database, no LLM calls (`scripts/admission_report.memory_mib`, Windows working set):
```text
start 52.3 · after reading 15,298 enrichment states 191.6 · embedder loaded 359.9
embedded chunk 1 (100 texts) 606.7 · chunk 2 609.9 · chunk 3 626.9 · chunk 4 627.2
```
The same 400 stored profile texts, embedded in chunks of 100, one fresh process per batch size:
```text
batch 64: loaded 228.7 MiB, after 400 texts 646.3 MiB, 18.7 texts/s
batch 32: loaded 228.3 MiB, after 400 texts 446.6 MiB, 16.2 texts/s
batch 16: loaded 227.9 MiB, after 400 texts 336.1 MiB, 14.4 texts/s
batch 8:  loaded 228.7 MiB, after 400 texts 284.5 MiB, 15.3 texts/s
```
ONNX Runtime keeps the memory of its largest run. Batch 16 adds 108 MiB instead of 418 MiB, for 23% fewer texts a second: about 4 more minutes over the whole first pass, nothing on a normal day.

### Local trial 2: the daily job with the fixes, enrichment capped at $0.01
```text
$ uv run python scripts/enrichment_report.py --daily --max-cost 0.01
admission            completed  286.5 s  admitted 0, 0 errors
availability_refresh completed  776.5 s  15,298 refreshed, 0 errors
enrichment           completed   31.5 s  profiled 100, embedded 100, errors 0,
                                         left_for_next_run 14,803, input 198,329 / output 13,180
                                         tokens, cost $0.0102589
INFO … Enrichment: 100 of 14903 films handled, 100 profiled, 0 errors, $0.0103 spent
INFO … Spending limit $0.01 reached: 14803 films wait for the next run
total 1098.0 s · peak memory 485.9 MiB (sampled every 5 s) · OpenAI client retries 0
LLM call p50 1.74 s, p95 3.371 s · embedding 100 texts in 5.1 s (19.5 texts/s, batch 16)
```
- **Peak 486 MiB, about 47% of the job's 1 GiB** (it was 847 MiB at batch 64). It is a 5-second sample, so a short spike could be missed; the main parts (the film states, the model, ONNX's working memory) stay allocated, so the sample sits on their plateau. `enrichment_report.py` now also records the operating system's own peak, for the M0 pass.
- The spec estimated "admission's 168.7 MiB plus about 250 MiB"; the measured film states (139 MiB) and ONNX's working memory weren't in that estimate.
- Local storage after 790 profiled films: 28.2 MiB of data, 1,929 bytes a document on average.

### `$vectorSearch` measurement script, local smoke run (not the M0 evidence)
`uv run python scripts/measure_vector_search.py` on the local database (790 films with a vector): `wait_until_searchable` found 790; all 3 filter sets worked; every exact result passed the pre-filter by value (the audience rule too); recall 1.0 at every `numCandidates`; net exact p95 19.4, 16.6 and 10.1 ms. These numbers decide nothing (790 films on a laptop); they show the script works.
- The first local run failed the content-limit set: *"Path 'genres' needs to be indexed as filter"*. The local index predated feat-031 because only `scripts/seed_skeleton.py` updates it; `ensure_catalogue` brought it to 13 paths. M0 was re-seeded with 13 paths on 2026-12-29 ([harness log](../../harness-log/2026-12-29-feat-031-cloud-database-not-migrated.md)).

### Checks
```text
$ uv run poe check            # after review round 1
269 passed, 32 deselected
$ uv run poe test-all         # before review round 1
284 passed, 12 deselected in 194.77s
$ gcloud run jobs executions list --job=watch-tonight-refresh --region=europe-west1 --limit=5
watch-tonight-refresh-2npl2  2026-12-29T03:00:14Z  2026-12-29T03:01:34Z  1   (the last run: before the feat-035 deploy)
```

## Review
Round 1 (reviewer subagent):
1. **Fixed:** the spending limit was silently off for a model without a price row (cost estimated as 0). The job now refuses such a model.
2. **Owner decision pending:** the 1% rule on small daily runs. One film that can never get a valid profile is 1 of about 25 a day, more than 1%: the job would fail (and email) every day.
3. **Fixed:** the measurement script's mode order (exact always first), a failed filter set dropped from the decision, laptop round-trip latency judged against a server-side budget (now net of fetching the same films), mean vs minimum recall (mean, minimum reported), the index not caught up (now checked first), host names in error text, and a shallow audience check (now by value).
4. **Fixed:** the deploy comment's memory claim (now the measured 486 MiB).
5. **Fixed (low):** counts after an unexpected error; `--max-cost nan`; the report script's options; `429` answers counted separately.
6. **Fixed (low), docs:** the cost line, the stale `updateSearchIndex` promise, the overlap with the 04:00 job. The embedder numbers' source is the "Memory" section above.

Round 2: the round-1 fixes are correct and complete; nothing new costs money or data. 4 low findings and 1 doc tweak, all fixed:
1. Retries flagged by OpenAI's `x-should-retry` header carry no status code: now their own bucket.
2. The price-guard test depended on the shell's `WATCH_TONIGHT_MONGODB_URI` and `WATCH_TONIGHT_LLM_MODEL`: now pinned.
3. A failed `wait_until_searchable` now makes the search-mode decision "provisional", and our own timeout message is kept.
4. The pre-filter check now reports a total count, not only the first 20.
5. deployment.md: the first pass takes about 80 + 18 minutes (estimate), so it must not overlap 04:00.

- **Stop-gate blocks:** 1. The draft handoff first went to `docs/handoffs/`, where the harness allows only finished items; it moved to `docs/handoffs/drafts/`.

## Still to do
- The first live admission on M0 (the owner starts the job, or 04:00 Madrid runs it).
- The first full pass from the laptop: `uv run python scripts/enrichment_report.py --run --allow-remote --max-cost 2.50` with `WATCH_TONIGHT_MONGODB_URI` from Secret Manager (records duration, films, errors, retries by status, tokens, cost, the OS peak, M0 storage, the profile spread over the corpus).
- `scripts/measure_vector_search.py --allow-remote`, then the search mode in `MongoCatalogue.search()` by the spec's rule, then architecture §3 step 3, "Measured so far" and Q7.
- 30 warm searches and one cold one on the deployed API (`uv run poe measure-deployed`).
- `uv run poe test-all` again, the metrics row, `done_features.json`, PROGRESS.md, the PR.
