# Handoff: `feat-021` — Enrich and embed the full corpus

- **Status:** **done**, PR open. The PR changes `tests/acceptance/`, so it needs the owner's `tests-approved` label: the new `test_enrich_embed.py`, whose test 4 follows the owner's "floor of 5" decision (below).
- **Type:** `feature` · spec [docs/specs/21-enrich-embed.md](../specs/21-enrich-embed.md) (approved 2026-12-29)
- **Date:** 2026-12-29 to 2026-12-30
- **Machine · Tool:** Windows · Claude Code
- **Branch:** `feat-021-enrich-embed`
- **Reviewer (rounds / findings):** `2 (15 + 5)`: all fixed; finding 2 of round 1 was decided by the owner. See [Review](#review).
- **OpenAI spend:** **about $1.62**, from logged tokens: two local trials $0.0510, the M0 pass $1.5178, two deployed measurement runs about $0.048, the cold-start search about $0.001. The spec estimated about $1.75.

## Summary & outcome
- **What to redo** (`domain/enrichment.py`, `needed_work`): a film needs a profile and a vector when it has no profile, or its `prompt_version`, `model` or `source_hash` differs from today's; a vector only (no LLM call) when only `embedding_model` differs or the vector is missing; otherwise nothing. Availability, votes, popularity and critic fields never trigger it.
- **One run** (`application/enrich_films.py`, `EnrichFilms`): read every film's state, order by `tmdb_popularity` descending then `_id`, then in chunks of 100: up to 8 LLM calls at a time, one `embed_documents` call on a worker thread, one bulk write of `$set` (profile, vector, provenance, `updated_at`). Never a replace and never an upsert.
  - **Spending limit:** no call starts once the estimated cost reaches `max_cost_usd` ($0.10 by default); calls in flight finish and are stored. After the limit, the films still needing a profile are counted in `left_for_next_run` at once; vector-only films are still done.
  - **Failures:** the run fails when more than 1% **and** more than 5 films failed (owner, 2026-12-30); it stops at once on a rejected key or used-up quota (`LanguageModelAccessError`), and after 20 failures in a row ("OpenAI looks down"). An unexpected error (database, embedding) fails the run with counts that still add up, and re-raises.
- **The daily job** (`jobs/daily.py`): admission, the refresh, then enrichment; each runs even when an earlier one failed; exit 0 only when all three completed. Without `OPENAI_API_KEY` (or with a model that has no price row) the enrichment step fails with a message naming what is missing.
- **`uv run poe enrich`** (`jobs/enrich_films.py`): `--allow-remote`, `--max-cost` (default 0.10, finite, ≥ 0), `--limit`, `--concurrency`. It refuses a remote database, a missing key or a model without a price before any connection.
- **Search is now exact** (`infra/mongodb.py`, `search_pipeline`): `"exact": true`, no `numCandidates`, by the spec's rule and the M0 numbers below.
- **Hosting** (`deploy.yml`): the job gets the existing `OPENAI_API_KEY` secret and 1 GiB instead of 512 MiB.
- **Embedder:** `BATCH_SIZE` 64 → 16, to keep ONNX Runtime's working memory down (measured below).
- **Evidence scripts:** `scripts/enrichment_report.py` (a timed enrichment or daily-job run, peak memory, profile spread, 10 sample profiles) and `scripts/measure_vector_search.py` (read-only `$vectorSearch` measurement at K = 150).
- **Docs:** architecture §1–§6, Q3, Q4, Q6, Q7; [ADR 0006](../decisions/0006-runtime-llm-openai-pydantic-ai.md) item 6 (amended: normal calls, not the Batch API); [deployment.md §7](../deployment.md#7-daily-availability-refresh-job-feat-020); conventions (`poe enrich`, the two scripts); metrics; a Proposed item in the backlog for the warm p95.
- **The cloud database (M0) now holds 15,274 films, every one profiled with `p1` and embedded.** From the next daily job after the merge, enrichment handles the day's new and changed films (about 25 a day, about $0.003).

### Deviations from the spec
- **Acceptance test 4 changed** (owner decision, 2026-12-30): review finding 2 showed that one film that can never get a valid profile is 1 of about 25 on a normal day, more than 1%, so the job would fail and email every day. The owner chose a floor: the run fails only when more than 1% **and** more than 5 films failed. Test 4 now checks that 5 failures of 200 complete (exit 0) and 6 fail. The spec's test 4 and failure-policy note were updated to match.
- **Exact search** replaces `numCandidates` in `MongoCatalogue.search()`, as the spec's rule decides (below).
- **A separate `DocumentEmbedder` port** instead of adding `embed_documents` to `Embedder` (the spec's design note says "The embedder's port gains `embed_documents`"). Adding it to `Embedder` would break every search fake. `FastEmbedEmbedder` implements both.
- **`MissingSettingError` and `LanguageModelAccessError`** are new in `domain/errors.py`, so the application layer can catch them without importing infra. `PydanticAIMovieProfiler` maps Pydantic AI's `ModelAuthenticationError` (401/403) and `ModelQuotaExceededError` (`insufficient_quota`) to `LanguageModelAccessError`; an ordinary 429 stays a per-film error.
- **The job sets the OpenAI client's HTTP retries to 5** (`HTTP_RETRIES`; the online search keeps its default).
- **The job refuses a model with no row in the price table** (review finding 1): the estimate would be 0 and the limit would never stop a run.
- **Embedding batches of 16, not 64**, for the job's memory (measured below).
- **The local trial ran as the whole daily job** capped by cost (`$0.04`, then `$0.01`), not `poe enrich --limit 50`. It covers more: it also measured the daily job's memory.
- **A Cloud Run retry of a failed execution runs enrichment again**, so a bad day can spend up to $0.20.
- **The first live admission on M0 was not started by hand:** the scheduled 03:00 UTC job of 2026-12-30 ran it before the full pass.

## Evidence

### The first live admission on M0 (scheduled job, 2026-12-30)
```text
$ gcloud run jobs executions list --job=watch-tonight-refresh --region=europe-west1 --limit=1
watch-tonight-refresh-ctsg7  started 2026-12-30T03:00:14Z  completed 2026-12-30T03:34:59Z  succeeded 1
admission            completed  1186.2 s  admitted 14,974 (votes 14,494, old_popular 174, critic 58,
                                          star_power 248), 0 errors, not_on_curated_service 1,737
availability_refresh completed   832.7 s  15,274 refreshed, 12 changed, 0 errors
```
34.8 minutes against the 60-minute timeout, with 512 MiB (the job still had feat-035's settings). M0 before the pass: 15,274 films, 300 profiled (`spike16-base`), 25.5 MiB of data plus 1.4 MiB of indexes, 5.3% of M0.

### The first full pass on M0, from the laptop (2026-12-30)
The URI was read from Secret Manager into the environment and never printed; it was removed afterwards.
```text
$ uv run python scripts/enrichment_report.py --run --allow-remote --max-cost 2.50
enrichment  completed  started 16:00:31Z  finished 17:27:41Z  5229.9 s (87.2 min)
  needed_profile 15,274 · profiled 15,274 · embedded 15,274 · stored 15,274 · errors 0
  retries 0 · left_for_next_run 0
  input 30,017,595 / output 1,969,581 tokens · cost $1.51779627 ($0.0000994 a film)
2.92 films/s · LLM call p50 1.836 s, p95 2.754 s, max 22.795 s (15,274 calls)
embedding 15,274 texts in 153 calls, 679.9 s (22.5 texts/s, batch 16)
peak memory: 554.4 MiB (operating system), 553.9 MiB (sampled every 5 s)
OpenAI client HTTP retries: 2, with no status code (a timeout or a dropped connection)
M0 after: 15,274 films, all p1, all embedded with BAAI/bge-small-en-v1.5
  106.7 MiB of data + 1.4 MiB of indexes = 21.1% of M0's 512 MB (the vector index is not in this count)
  average document 7,325 bytes
```
- **Cost:** $1.52, under the spec's estimate (about $1.70) and the `--max-cost 2.50` cap. Per film: about 1,965 input and 129 output tokens.
- **Memory:** 554 MiB for 15,274 films, about 54% of the job's 1 GiB. A normal daily run handles about 25 films, so its peak is close to the 486 MiB of local trial 2.

**Profile spread over all 15,274 `p1` profiles** (spike 16's collapse would show here; it doesn't):
- `viewing_effort`: engaging 58%, easy 33%, demanding 8%, comfort_background 1%;
- `intensity`: 3 35%, 4 35%, 2 27%, 1 2%, 5 1%;
- `pacing`: medium 58%, fast 33%, slow 8%;
- `ending_feel`: tense_cathartic 28%, bleak_or_ambiguous 23%, bittersweet 21%, warm_resolved 19%, uplifting 10%;
- `humor_style`: none 45%;
- `tone` (up to 3 each): tense 42%, thoughtful 29%, dark 28%, funny 25%, exciting 25%, …, cozy 2%;
- `content_warnings`: violence 65%, strong_language 33%; 3,076 films with none.

10 random profiles are in `.harness/enrichment_profiles_cloud.txt` (gitignored: derived from TMDB data), e.g. Overboard (1987), Automata (2014), Nocebo (2022), Babysitting (2014).

### `$vectorSearch` on M0 at K = 150, and the search mode (2026-12-30, from the laptop)
```text
$ uv run python scripts/measure_vector_search.py --allow-remote
wait_until_searchable: exact search with limit 15,274 (above 10,000) works, all found in 1.6 s
filter set                                   works  results  breaking the pre-filter  recall at 1,500 / 3,000 / 10,000
broad: US, Netflix                           yes    150      0                        1.0 / 1.0 / 1.0
strict: BO, Netflix, kids                    yes    150      0                        1.0 / 1.0 / 1.0
content limits: US, Netflix + Prime, comedy,
  no gore, under 2 h, since 1990             yes    150      0                        1.0 / 1.0 / 1.0
net latency of exact search, p95 (total minus fetching the same films): 27.7, 39.2, 278.8 ms
search_mode_by_the_spec_rule: exact
```
- Each search took about 545–790 ms from the laptop; fetching the same 150 films by id took about 531–774 ms. So the time is the round trip and the transfer, not the search; the net figure is noisy (278.8 ms for the third set comes from a few slow fetches).
- **M0's own timing** (`explain`, `executionTimeMillisEstimate` of the `$vectorSearch` stage, the same 30 descriptions), p50 / p95 / max in ms:

| Filter set | Exact | Approximate, 3,000 candidates |
|---|---|---|
| broad: US, Netflix | 11 / 23 / 183 | 11 / 17 / 42 |
| strict: BO, Netflix, kids | 13 / 63 / 110 | 13 / 20 / 29 |
| content limits | 11 / 29 / 33 | 12 / 27 / 72 |

- **Decision:** exact. The spec's rule is "exact if its p95 is at most 500 ms for all 3 filter sets". Exact is well inside it, costs at most about 40 ms more at p95, and never misses a film that passes the pre-filter. All 54,000 results (30 × 3 × 4 modes × 150) passed the pre-filter when checked by value, the audience rule included.
- The explain output names the server, so only its timing fields were extracted, and the output was not saved.

### The deployed API on the full corpus (still approximate search, before this PR's deploy)
```text
$ uv run poe measure-deployed --out .harness/deployed_full_corpus.json     # 2026-12-30 17:44 UTC, warm, n = 30
30/30 HTTP 200 · HTTP p50 4.85 s · p95 8.70 s · max 9.11 s
understand      p50 1.74 s   p95 3.67 s
embed           p50 32 ms    p95 44 ms
retrieve        p50 73 ms    p95 105 ms
freshness       7 ms
pick_and_pitch  p50 2.67 s   p95 4.49 s
about 8,864 input tokens a search · $0.000807 a search · $0.024208 in all · 0 retries
```
- **The warm p95 misses the owner's 8 s target** (it was 5.68 s with 300 films, feat-034). The search isn't the cause; the two LLM calls are. Step 5 now always sees 25 candidates, so it reads more tokens. With 30 searches, p95 is the second-slowest one, so it is noisy. This is recorded as a Proposed item in the [backlog](../backlog.md#proposed-not-yet-ordered-by-the-owner) (re-measure after the exact-search deploy, then decide), not a change to this feature's scope.
- My first warm run's output was lost (I printed only the last 40 lines and saved no file), so it was run again: about $0.024 more.

### One search after a quiet period (2026-12-30, the same revision)
```text
$ uv run poe measure-deployed --cold-start --out .harness/deployed_cold.json     # 18:02 UTC
q01_en_light_romcom  HTTP 200  state success  5 results  27,299.6 ms  $0.00084478  0 retries
understand 2,895 ms · embed 34 ms · retrieve 72 ms · freshness 8 ms · check 1 ms · pick_and_pitch 2,992 ms
```
Cloud Run's logs (timestamps and messages only):
```text
17:59:19.36  INFO: Shutting down                       (15 min after the last warm search)
18:02:17.27  Starting new instance. Reason: AUTOSCALING
18:02:33.30  INFO: Started server process [1]         +16.03 s  container boot and imports
18:02:33.93  INFO: Application startup complete       +0.63 s
18:02:37.54  STARTUP HTTP probe succeeded after 4 attempts   +3.60 s
18:02:43.60  "POST /search HTTP/1.1" 200 OK            +6.07 s   (server-side latency 26.1 s)
```
- **27.3 s, over the roughly 20 s the owner accepted** for a first search after a quiet period (feat-034: 18.15 s). The extra time is the container boot, 16.0 s against 7.2 s in feat-034; the search itself took 6.1 s. One sample, and feat-021 changed nothing the API loads at startup, so this may be Cloud Run's variance; it goes into the same Proposed item. feat-034 noted that a startup probe every 2 s instead of 5 s would save 2–3 s at no cost.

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
- 10 random profiles are in `.harness/enrichment_profiles_local.txt`, e.g. Shrek (funny, whimsical, heartwarming; intensity 2; no warnings), Dunkirk (tense, epic, thoughtful; intensity 4; violence).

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
ONNX Runtime keeps the memory of its largest run. Batch 16 adds 108 MiB instead of 418 MiB, for 23% fewer texts a second. On the M0 pass, embedding took 680 s of 5,230 s.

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
- **Peak 486 MiB, about 47% of the job's 1 GiB** (it was 847 MiB at batch 64).
- The spec estimated "admission's 168.7 MiB plus about 250 MiB"; the film states (139 MiB) and ONNX's working memory weren't in that estimate.

### Checks
```text
$ uv run poe check            # after the exact-search change
270 passed, 32 deselected
$ uv run poe test-all         # the same commit, integration tests on local Atlas included
290 passed, 12 deselected in 178.40s (0:02:58)
```
The 7 acceptance tests in `tests/acceptance/test_enrich_embed.py` run in both.

## Review
Round 1 (reviewer subagent), 15 findings:
1. **Fixed:** the spending limit was silently off for a model without a price row (cost estimated as 0). The job now refuses such a model.
2. **Decided by the owner:** the 1% rule on small daily runs. One film that can never get a valid profile is 1 of about 25 a day, more than 1%: the job would fail (and email) every day. The owner chose a floor of 5 failed films (see Deviations).
3. **Fixed:** the measurement script's mode order (exact always first), a failed filter set dropped from the decision, laptop round-trip latency judged against a server-side budget (now net of fetching the same films), mean vs minimum recall (mean, minimum reported), the index not caught up (now checked first), host names in error text, and a shallow audience check (now by value).
4. **Fixed:** the deploy comment's memory claim (now the measured 486 MiB).
5. **Fixed (low):** counts after an unexpected error; `--max-cost nan`; the report script's options; `429` answers counted separately.
6. **Fixed (low), docs:** the cost line, the stale `updateSearchIndex` promise, the overlap with the 04:00 job.

Round 2: the round-1 fixes are correct and complete; nothing new costs money or data. 4 low findings and 1 doc tweak, all fixed:
1. Retries flagged by OpenAI's `x-should-retry` header carry no status code: now their own bucket.
2. The price-guard test depended on the shell's `WATCH_TONIGHT_MONGODB_URI` and `WATCH_TONIGHT_LLM_MODEL`: now pinned.
3. A failed `wait_until_searchable` now makes the search-mode decision "provisional", and our own timeout message is kept.
4. The pre-filter check now reports a total count, not only the first 20.
5. deployment.md: the first pass must not overlap 04:00.

The exact-search change came after round 2. It is a 3-line pipeline change with its own unit test, decided by the spec's rule.

- **Stop-gate blocks:** 1. The draft handoff first went to `docs/handoffs/`, where the harness allows only finished items; it moved to `docs/handoffs/drafts/` until now.

## Unverified
- **The daily job with enrichment on Cloud Run:** it runs for the first time at 04:00 Madrid after the merge deploys it. Its memory (1 GiB; 486 MiB locally for a normal day) and the third JSON line are unverified there.
- **The deployed API with exact search:** re-measure the warm searches after the deploy (p95 8.70 s before), and a few more first searches after a quiet period (27.3 s, one sample).
- **`updateSearchIndex` in place on M0:** still unverified; feat-021 didn't need it (architecture Q4).
