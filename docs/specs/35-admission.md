---
id: feat-035
stories: [US1]
status: approved
---
# Admission with the feat-026 gate, without the era rule

## Goal
Every day, the job finds the films on a flat-rate service in ES, US or BO, admits those that pass the corpus gate approved in [spike 26, Summary and proposed changes](../spikes/26-quality-and-notability-signals.md#summary-and-proposed-changes-owner-review) (Option B star power, without the era rule), and stores each one with its TMDB metadata and Wikidata critic score, ready for `feat-021` to profile and embed. Stored films get today's TMDB votes, popularity and quality score at no extra calls. Search doesn't change: an admitted film can appear in results only after `feat-021` gives it a profile and a vector. Two parts were split out at `/spec` (owner, 2026-12-29): unknown runtime (`feat-037`) and the metadata re-fetch (`feat-038`), both in the **Proposed** section of [docs/backlog.md](../backlog.md#proposed-not-yet-ordered-by-the-owner).

## Acceptance tests (written or approved by the owner)
In `tests/acceptance/test_admission.py`. Tests 1, 4–10 run offline in `uv run poe check` with in-memory fakes. Tests 2 and 3 are `integration` tests (`mongodb-atlas-local`, `uv run poe test-all` and CI). Test 11 is `live_tmdb` (on demand; TMDB calls are free).

1. - [ ] **The gate admits and rejects at each threshold.** With WR from the pinned `C = 6.08`, `m = 50`, and a film's age = the run's year minus its release year:
   - the floor: WR just below 5.0 → rejected (`floor`); no genre → rejected (`floor`);
   - the vote rule: age 1 with 19 votes → rejected (`votes`), 20 → admitted; age 3: 59/60; age 10: 119/120; age 11: 199/200;
   - the old-film rule, for an age-26 film with WR below 6.3, 999 votes, critic score 69 and star power 14 → rejected (`old_film`). With 1,000 votes → admitted (`old_popular`); with critic score 70 → admitted (`critic`); with star power 15 → admitted (`star_power`). With WR 6.3 → admitted (`votes`). An age-25 film with WR 5.5 → admitted (`votes`);
   - the data checks on the bundle: no overview, no poster, runtime 0 → rejected (`data`).

   -> `test_gate_admits_and_rejects_at_each_threshold`
2. - [ ] **An admitted film is stored without a profile, and stored films keep theirs (`integration`).** Given local Atlas with 3 profiled films, and TMDB answers where the crawl lists 1 new film that passes the gate plus the 3 stored films with new vote numbers, when admission runs:
   - the new film's document has the [Data model](../architecture.md#5-data-model-mongodb-v1) metadata, `cast_ids`, `streamable` from its bundle, `availability_updated_at`, `quality_score`, `admitted_at`, `admitted_by: "votes"`, `gate_version` and `metadata_fetched_at`, and **no** `profile`, `embedding` or provenance keys;
   - on each stored film only `tmdb_vote_average`, `tmdb_vote_count`, `tmdb_popularity` and `quality_score` changed (profile, vector, availability and `updated_at` are untouched);
   - a second run with the same answers admits nothing and leaves every document identical.

   -> `test_admission_stores_unprofiled_films_and_keeps_stored_films_intact`
3. - [ ] **Search never returns a film without a profile (`integration`).** Given the 3 profiled films and a film written by admission that streams on `ES:8` and matches every limit, a search for ES with service 8 returns only profiled films, straight after the write (the search index stays queryable) -> `test_search_ignores_films_without_a_profile`
4. - [ ] **Star power counts TMDB person IDs over stored films.** Person 101 is among the 5 top-billed of 15 stored films; person 202, with the same name, of 14. An old film with WR below 6.3, under 1,000 votes and no critic score is admitted (`star_power`) when 101 is among its 3 top-billed. It is rejected (`old_film`) when only 202 is, or when 101 is billed 4th. The counts include films admitted earlier in the same run by the other rules, and not films admitted by star power in it -> `test_star_power_counts_person_ids_over_stored_films`
5. - [ ] **Failures never store a film half-done; a bad run fails loudly.** With 200 candidates that pass the gate:
   - 1 bundle call still fails after retries (HTTP 500): that film isn't stored, the other 199 are, the run is `completed` with `errors = 1`, and the next run admits it;
   - 3 fail (more than 1%), or more than 1% of crawl pages fail: the run is `failed` and the command exits non-zero; the films already admitted stay;
   - TMDB answers 401: the run is `failed` before any write;
   - a Wikidata batch still fails: its films skip the critic check (they can still pass star power), and the run is `failed` with that reason;
   - a bundle with no flat-rate offer in a launch country is not stored (`no_flat_rate`), and is a candidate again the next day.

   -> `test_admission_failures_skip_films_and_fail_the_run`
6. - [ ] **The critic score comes from Wikidata: Metacritic, else Rotten Tomatoes.** For old candidates with WR below 6.3, under 1,000 votes and star power under 15: Metacritic `70/100` → admitted (`critic`); only a Rotten Tomatoes Tomatometer of `70%` → admitted; Metacritic `65/100` with Rotten Tomatoes `80%` → rejected. Every admitted film gets `critic_score`, `critic_source`, `awards_count` and `critic_checked_at` -> `test_critic_score_from_wikidata_admits_old_films_and_is_stored`
7. - [ ] **The daily job admits, then refreshes availability.** One command runs admission, then [the availability refresh](20-availability-refresh.md). The refresh runs even when admission failed. Films admitted in the run are counted in the refresh's `stored`. The exit code is 0 only when both completed. Without `--allow-remote`, it exits non-zero before any write when the database isn't on this machine, and never prints the URI -> `test_daily_job_admits_then_refreshes`
8. - [ ] **Every admission run is recorded in `ingestion_runs`.** Its record has `kind: "admission"`, `status`, `started_at`, `finished_at`, `tmdb_calls` and `wikidata_queries`. It also has the counts `crawled`, `crawl_pages_failed`, `stored_before`, `signals_refreshed`, `candidates`, `admitted` by rule (`votes`, `old_popular`, `critic`, `star_power`), `rejected` by reason (`floor`, `votes`, `old_film`, `data`, `no_flat_rate`), `errors`, `star_power_checked` and `not_on_curated_service` -> `test_admission_run_is_recorded_with_counts`
9. - [ ] **The crawl covers each country by release window, under TMDB's page cap.** When a window reports 10,000 results or more, it is split until each part is under that; every page is requested once; a film listed in ES and US is one candidate; adult rows are skipped; every request asks for `watch_region`, `with_watch_monetization_types=flatrate`, `vote_count.gte=10` and `include_adult=false` -> `test_crawl_slices_windows_and_dedupes`
10. - [ ] **Critic scores refresh monthly.** 29 days after the last completed `critic_refresh`, a run queries Wikidata only for films never checked. At 30 days, it queries every stored film, changes only the critic fields, and records a completed `critic_refresh` run -> `test_critic_scores_refresh_monthly`
11. - [ ] **Real TMDB answers have the shapes admission expects (`live_tmdb`).** One `/discover/movie` page for BO in the current year parses, and the bundle of a known film maps to a stored film with 5 cast IDs and at least one genre -> `test_real_tmdb_answers_map_for_admission`

## Evidence (recorded in the handoff, not tests)
- **Local full run** (local Atlas): the time of each step and the films admitted by rule. Expected about **14.9k** (estimate: Option B's 16,267, minus about 1,322 era-rule films and the 22 films with runtime 0, on the 2026-11-16 catalogue; the catalogue has changed since).
- **First live run** on Cloud Run against M0: the run records, the duration, peak memory, and the M0 storage share afterwards. Then one normal daily run: its duration and that day's admissions ([Questions, Open](../architecture.md#open), Q12).
- **Spot check:** 20 random admitted films against TMDB (metadata, cast IDs, rule), and 10 random rejected candidates (reason).
- **Provider aliasing** on the full corpus: for each provider outside the curated list with 50 stored films or more in a launch country, the share of its films that also list each curated service there. The owner decides from it ([Product rules](../product.md#3-product-rules), P7); no aliasing in code.
- **Admitted films on no curated service:** count and share, for `feat-021`.
- `uv run poe check`, `uv run poe test-all` and `uv run poe test-live-tmdb` green. Cost: `$0`.

## Out of scope
- **Unknown runtime** → `feat-037`. The `runtime > 0` data check stays until then, as in G7.
- **Metadata re-fetch** (TMDB's 6-month limit) → `feat-038`. The 300 seeded films are due by 2027-06-18. This feature stores `metadata_fetched_at`, which `feat-038` starts from.
- The era rule (`feat-036`). Profiling and embedding (`feat-021`). A stored `star_power` for ranking (`feat-022` may add it).
- Aliasing code, re-checking stored films against the gate (the gate applies at admission only, [Offline pipeline](../architecture.md#4-offline-pipeline)), a cache of rejected candidates, and a fresh owner rating sample (owner, 2026-12-28: only if bad films show up in results).

## Design notes (with C# comparison where helpful)
- **The daily flow** (one job execution):
  1. **Crawl** `/discover/movie` per launch country, sliced by release window as in [spike 16, Q1](../spikes/16-recommendation-signals-and-ranking.md#q1-corpus-selection-the-1984-problem-retention) (4,290 calls in 256 s, measured there; ≈ 3.6 min at 20 calls a second, estimate).
  2. **Refresh the signals** of stored films the crawl lists: votes, popularity and `quality_score` (WR), at no extra calls.
  3. **Gate the candidates** (crawled, not stored) on crawl data. Films that need the critic check get Wikidata scores in batches of 400.
  4. **Fetch one bundle** (the seed's `append_to_response`) per film admitted so far; apply the data checks and require a flat-rate offer in a launch country; insert.
  5. **Star power:** read the cast counts once, fetch the bundles of the remaining old candidates (≈ 720 on the 2026-11-16 catalogue; ≈ 36 s), and insert those that reach 15.
  6. **Critic fields** for films never checked, and for every stored film when the last completed `critic_refresh` is 30 days old or more.
  7. Record the run. Then the availability refresh runs on every stored film, today's admissions included.
- **The gate, as pure functions in `domain/admission.py`**, with constants pinned like WR's (a change is a gate revision):
  - floor: WR ≥ 5.0 and at least one genre;
  - the vote rule (G7): 20 votes if age ≤ 1, 60 if ≤ 3, 120 if ≤ 10, else 200;
  - the old-film rule: age > 25 with WR < 6.3 needs 1,000 votes, or a critic score of 70, or star power of 15;
  - the data checks on the bundle: overview, poster, release year, `runtime > 0` (until `feat-037`). A film with no release year, or a future one, is skipped;
  - `admitted_by` is the first rule that applies: `votes`, `old_popular`, `critic`, `star_power`. `gate_version: 1`; `feat-036` makes it 2. The seeded films have none.
  - Indian-language films follow the same rules (owner, 2026-12-17).
- **Star power (Option B, owner, 2026-12-17):** over a candidate's 3 top-billed actors (TMDB credit `order`), the highest number of stored films that list that actor's **TMDB person ID** among their 5 top-billed (`cast_ids`). Spike 26 keyed actors by name, which merges two actors with one name.
  - The counts are read once per run, after the other admissions are stored, so the result never depends on order.
  - Spike 26 counted over G7 (median 14, top quarter 28); the stored corpus is a little larger, so the line is a little more lenient (not measured). The 300 seeded films have no `cast_ids` until `feat-038`: negligible.
  - A rejected candidate's bundle is never stored (TMDB terms); it is fetched again the next day.
- **Films without a profile get their own type.** `CatalogueMovie` holds what admission stores; `Movie` extends it with the profile, the vector and their provenance. The search keeps receiving `Movie`, so pyright guarantees every result has a profile, which the pitch needs (P2). In C#: `record Movie : CatalogueMovie`. Making `Movie.profile` optional instead would push a null check into every search step.
  - Unprofiled documents have no `profile`, `embedding` or provenance keys at all. The vector index skips documents without the vector path, and `wait_until_searchable` already counts only films with one (test 3).
- **Writes:** new films are insert-only (`UpdateOne` with `$setOnInsert`, `upsert=True`), so a stored film is never replaced. Stored films get `$set` on the signal fields, or the critic fields, only, in chunks of about 500. Never `upsert_many`, which replaces whole documents.
  - `FILTER_PATHS` doesn't change, so the cloud index needs no migration ([harness log, 2026-12-29](../harness-log/2026-12-29-feat-031-cloud-database-not-migrated.md)).
- **Wikidata ([spike 26, Question 1](../spikes/26-quality-and-notability-signals.md#question-1--sources-and-licences)):** a new `CriticSource` port. One SPARQL query per 400 TMDB IDs (P4947), one at a time, with 3 attempts and backoff (429 honours `Retry-After`).
  - Metacritic: P444 with P447 = Metacritic, values `NN/100`. Rotten Tomatoes: values `NN%` whose method (P459) is the Tomatometer or unstated. Awards: distinct P166. The highest value wins when there are several, as in spike 26.
  - `critic_score` is Metacritic if present, else Rotten Tomatoes. It stays internal, never shown ([Questions, Decided](../architecture.md#decided-owner-and-spikes-2026-11-13-to-2026-11-16), Q15). CC0.
  - The User-Agent names the app only, as spike 26 did; no contact details.
  - ≈ 5 min a month for ≈ 15k films (estimate from spike 26's 920 s for 51,414).
- **A curated service is not required.** Spike 26 measured the gate over every flat-rate service in the launch countries. A film on no curated service costs one availability call a day and about 2 KB until profiled. The run counts such films so `feat-021` can decide whether to profile them. If a film later moves to a curated service, it is already stored.
- **Failure policy** (as in `feat-020`): the run is `failed`, and exits non-zero, on a rejected key (before any write), when more than 1% of crawl pages or of bundle calls still fail after retries, or when a Wikidata batch still fails. Admitted films stay; a failed film stays a candidate.
- **Ports and layers ([Layers and ports](../architecture.md#2-layers-and-ports)):**
  - `MovieSource` gains `crawl(countries)` (the adapter owns TMDB's slicing and page cap) and a bundle read that returns the mapped film, its top-5 cast IDs and any data-check problems, or `None` on 404.
  - The repository gains: stored IDs, signal updates, insert of new films, cast counts (one aggregation) and critic updates. These can live in a separate port for the offline jobs if `MovieRepository` grows too wide.
  - The use case is `AdmitFilms` in `application`, with an injected clock. `IngestionRun.counts` becomes one model per run kind.
  - Entry points: `jobs/admit_films.py` (`uv run poe admit`, `--allow-remote`) and `jobs/daily.py` (admission, then the refresh).
- **Hosting** ([Cross-cutting](../architecture.md#6-cross-cutting)): the same Cloud Run Job, `watch-tonight-refresh`, keeps its name, so Cloud Scheduler and the failure alert don't change. `deploy.yml` switches its command to `watch_tonight.jobs.daily --allow-remote`, and its task timeout from 30 to 60 minutes.
  - Estimates: a normal day ≈ 4 min crawl, ≈ 1 min admission, ≈ 15 min refresh. The first run: ≈ 4 + ≈ 13 (≈ 15k bundles at 20 a second) + ≈ 5 (Wikidata) + ≈ 15 ≈ 37 min.
  - About 36,000 vCPU-seconds a month, inside the 240,000 free ([spike 33, question 5](../spikes/33-deployment-hosting.md#5-where-will-the-daily-job-the-ui-and-the-mcp-server-run)). 512 MiB stays unless the first run's peak says otherwise.
- **New fields** (architecture §5): `cast_ids`, `admitted_at`, `admitted_by`, `gate_version`, `metadata_fetched_at`, `critic_source` (`metacritic` | `rotten_tomatoes`) and `critic_checked_at`. New `ingestion_runs` kinds: `admission` and `critic_refresh`. An unprofiled film is under 2 KB (spike 26 measured 1,917 bytes for a whole document without its vector), so ≈ 15k films take ≈ 28 MiB (estimate).
- **Docs this feature updates:** architecture §4 (the gate and the daily flow), §5 (the fields and run kinds), §6 (the job command and timeout), Q12 (admissions per day from `ingestion_runs`); [decision record 0008](../decisions/0008-corpus-gate-and-hybrid-ranking.md) (an "Amended" item for the gate); [deployment.md, section 7](../deployment.md#7-daily-availability-refresh-job-feat-020); `docs/conventions.md` (`poe admit`, `poe daily`).
- **The backlog's notes on feat-035, and where each goes:**
  - Unknown runtime → `feat-037`, with the owner's choice: store `runtime: None`; the API result then shows no runtime (owner, 2026-12-29).
  - Films without a profile → **here** (the type split above).
  - Metadata re-fetch → `feat-038`.
  - Provider aliasing → **here**, measured only; the owner decides.
  - A monthly Wikidata pass → **here**.
  - From `feat-020`: admitted counts per run → **here** (test 8).

## Open questions (must be empty before status: approved)
- None. The owner chose the split and `runtime: None` on 2026-12-29.
