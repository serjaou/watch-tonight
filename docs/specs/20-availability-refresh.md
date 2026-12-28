---
id: feat-020
stories: [US1]
status: approved
---
# Daily availability refresh

## Goal
Every day, a scheduled job refreshes which services stream each stored film, so search never shows a film that isn't streamable as of the last refresh ([Product rules](../product.md#3-product-rules), P1). Every response's freshness date then comes from the last refresh that completed (P6). The job runs on Cloud Run against the live M0 database: its 300 films' availability hasn't changed since the 2026-12-18 seed. This item is the first of three slices of the original feat-020 (owner, 2026-12-28). Admission (`feat-035`) comes next, before `feat-021`. The era rule (`feat-036`) is in the **Proposed** section of [docs/backlog.md](../backlog.md#proposed-not-yet-ordered-by-the-owner).

## Acceptance tests (written or approved by the owner)
In `tests/acceptance/test_availability_refresh.py`. Tests 1, 3–7, 9 and 11 run offline in `uv run poe check` with in-memory fakes. Tests 2 and 8 are `integration` tests (`mongodb-atlas-local`, `uv run poe test-all` and CI). Test 10 is `live_tmdb`: it runs on demand only, and TMDB calls are free.

1. - [ ] **Only flat-rate offers in launch countries become availability (P1).** Given a stored film whose `/watch/providers` answer lists ES 8 and US 9 under `flatrate`, ES 2 under `rent`, US 10 under `buy`, US 73 under `free`, US 300 under `ads`, and FR 8 under `flatrate`, when the refresh runs, its `streamable` is exactly `["ES:8", "US:9"]` and its `availability_updated_at` is the time of its refresh -> `test_refresh_keeps_only_flat_rate_offers_in_launch_countries`
2. - [ ] **A film that leaves a service stops appearing for that service, right after the refresh (P1 end to end, `integration`).** Given local Atlas with seeded films, film X on `ES:8` only and film Y moved from `ES:8` to `ES:337`, when the refresh runs and a search for ES with service 8 runs straight after (no wait for the search index), then neither X nor Y is returned. X has `streamable: []` and `unstreamable_since` set -> `test_film_that_left_a_service_is_not_returned_after_refresh`
3. - [ ] **`unstreamable_since` keeps the earliest date and clears when the film returns** ([Questions, Decided](../architecture.md#decided-owner-and-spikes-2026-11-13-to-2026-11-16), Q17). Run 1 at T1: the film has no flat-rate offer, so `unstreamable_since = T1`. Run 2 at T2: still none, so it stays T1. Run 3 at T3: back on `ES:8`, so it is `None` -> `test_unstreamable_since_keeps_earliest_date_and_clears_on_return`
4. - [ ] **A film TMDB doesn't know any more (HTTP 404) counts as not streamable.** Its `streamable` becomes `[]` with `unstreamable_since` set, and the run counts it under `not_found`, not under `errors` -> `test_film_unknown_to_tmdb_becomes_unstreamable`
5. - [ ] **TMDB failures keep the last known availability; a bad run fails loudly.** Given 200 stored films:
   - When 1 film's call still fails after retries (HTTP 500), that film keeps its old `streamable` and `availability_updated_at`, the other 199 are refreshed, and the run is `completed` with `errors = 1`.
   - When 3 fail (more than 1%), the run is `failed` and the command exits non-zero. The 197 refreshed films keep their new values.
   - When TMDB answers 401 (bad key), the run is `failed` before any film is written.

   -> `test_tmdb_failures_keep_last_known_availability_and_fail_the_run_past_one_percent`
6. - [ ] **The response's freshness date is the last completed refresh (P6, [Step 7: Respond](../architecture.md#step-7-respond)).** Given a refresh that completed and started at T1, and a later run that failed at T2, a search's top-level `availability_updated_at` is T1. With no completed run (a seeded catalogue), it is the newest film's `availability_updated_at`, as today -> `test_response_freshness_is_last_completed_refresh`
7. - [ ] **Every run is recorded in `ingestion_runs`.** After a run, its record has `kind: "availability_refresh"`, `status`, `started_at`, `finished_at` and `tmdb_calls`. It also has the counts `stored`, `refreshed`, `changed`, `left_everywhere`, `returned`, `not_found` and `errors`, and the number of stored films streamable on each curated service. A run that crashes stays `running` and never counts as completed for test 6 -> `test_each_run_is_recorded_with_counts_and_status`
8. - [ ] **The refresh is idempotent and touches availability only (`integration`).** Two runs with the same TMDB answers leave every film document identical except `availability_updated_at`. No other field changes in either run (`profile`, `embedding`, `updated_at`, metadata), so the vector stays and nothing needs re-enriching -> `test_refresh_is_idempotent_and_changes_only_availability_fields`
9. - [ ] **The curated service list is accepted by the API.** `POST /search` accepts each newly curated service (for example US `2303` Paramount Plus Premium, ES `2241` Movistar Plus+, BO `350` Apple TV+). It rejects a service left out on purpose (US `2528` YouTube TV) with HTTP 422 -> `test_api_accepts_curated_services_and_rejects_others`
10. - [ ] **Every curated service exists in TMDB (`live_tmdb`).** Every curated ID is in TMDB's `/watch/providers/movie?watch_region=<country>` list for its country -> `test_curated_service_ids_exist_in_tmdb`
11. - [ ] **The job refuses a remote database unless told.** Without `--allow-remote`, the command exits non-zero before any write when the database isn't on this machine, and its output never contains the URI (the same rule as the seed script, owner, 2026-11-25) -> `test_job_refuses_remote_database_without_flag`

## Evidence (recorded in the handoff, not tests)
- **Live run on Cloud Run against M0:** the job's `ingestion_runs` record (counts, duration, calls a second) and its exit code. Also how many of the 300 films changed, left or returned since the 2026-12-18 seed.
- **Spot check:** right after the live run, 20 random stored films compared with a direct `/watch/providers` call. Expected: 20 of 20 match.
- **Scheduling and alert:** one execution started by Cloud Scheduler, and one execution failed on purpose. The owner confirms the alert email arrived.
- **CD:** a merge to `main` updates the job's image along with the service's.
- **Full-corpus estimate:** the measured rate scaled to ≈ 16.3k films, labelled as an estimate.
- `uv run poe check`, `uv run poe test-all` and `pytest -m live_tmdb` green. Cost: `$0`.

## Out of scope
- Moved to `feat-035`: the `/discover` crawl, admission with the gate from spike feat-026 ([Summary and proposed changes](../spikes/26-quality-and-notability-signals.md#summary-and-proposed-changes-owner-review)), one TMDB bundle per film, Wikidata signals and star power. Also unknown runtime, the 6-month metadata re-fetch and the refresh of `tmdb_popularity`, `tmdb_vote_*` and `quality_score` (the crawl brings them at no extra calls).
- Moved to `feat-036`: the gate's era rule.
- **Aliasing** ad tiers and channels (for example ES 2100 Amazon Prime Video with Ads) onto a main service. Not aliasing can only hide a film, never show a wrong one (P1). The overlap is measured on the full corpus in `feat-035`.
- Enriching and embedding new films (`feat-021`); eviction ([Questions, Decided](../architecture.md#decided-owner-and-spikes-2026-11-13-to-2026-11-16), Q17).
- An endpoint that lists the services (the UI slice, `feat-023`, decides); a daily check that curated IDs still exist (test 10 covers it on demand); a lock against two runs at once (the writes are idempotent and the scheduler fires once a day).

## Design notes (with C# comparison where helpful)
- **Per-film refresh** (owner, 2026-12-28). Each stored film gets one `/movie/{id}/watch/providers` call, which returns all countries at once, and `streamable` is read from `flatrate` only. That is the source spike 08 found accurate for P1 ([4. Flat-rate vs rent/buy](../spikes/08-tmdb-and-providers.md#4-flat-rate-vs-rentbuy)).
  - This replaces the plan in [Offline pipeline](../architecture.md#4-offline-pipeline): crawl `/discover`, then set `streamable: []` with no call for films the crawl doesn't list.
  - Call counts end up close either way, because almost every stored film is listed.
  - It needs no crawl, and a `/discover` miss can't hide a film (2 of 325 sampled leavers in [spike 16, Q1](../spikes/16-recommendation-signals-and-ranking.md#q1-corpus-selection-the-1984-problem-retention)).
  - So the backlog note about re-checking `streamable: []` films goes away.
- **Rules, as pure functions in `domain`:** the new `streamable` is the deduplicated `"country:provider"` keys of `flatrate` offers in ES, US and BO. `infra/tmdb_mapping.py`'s `flat_rate_keys` does this today for a bundle; reuse it or move it.
  - `unstreamable_since`: `None` when `streamable` isn't empty; the refresh time when it empties; otherwise the earliest date is kept (the note on `movie_from_bundle`).
  - A 404 means `[]`. A failed call leaves the film untouched.
- **Ports and layers ([Layers and ports](../architecture.md#2-layers-and-ports)):**
  - `MovieSource` (architecture's name) gets one method now: `watch_providers(movie_id)`, which returns the offers, or `None` for a 404. `feat-035` adds the crawl and the bundle.
  - `MovieRepository` gains a read of each film's availability state and a write of availability updates.
  - A new `RunLog` port (`start`, `finish`, `last_completed`) holds `ingestion_runs`.
  - The use case is `RefreshAvailability` in `application`, with an injected clock (C#: a command handler with `TimeProvider`).
  - The entry point is `jobs/refresh_availability.py`: the composition root plus a CLI, `uv run poe refresh` with `--allow-remote`.
- **MongoDB:** bulk `UpdateOne` with `$set` on `streamable`, `availability_updated_at` and `unstreamable_since`, in chunks of about 500. Never `upsert_many`, which replaces the whole document.
  - New collection `ingestion_runs`, with an index on `{kind, status, started_at}`.
  - The search index may lag a write by a few seconds. P1 still holds because [Step 4: Check and rank candidates](../architecture.md#step-4-check-and-rank-candidates) re-checks `streamable` by value on the fetched document (test 2).
- **Freshness (P6):** `latest_availability_update()` returns the `started_at` of the last completed `availability_refresh`. That is conservative: every film refreshed in that run is at least that fresh.
  - With no completed run, it returns the newest film date if no refresh ever ran (a seeded catalogue, as today), and the oldest film date if a refresh ran but none completed. So a failed or killed first run never makes the catalogue look fresher than its stalest film (owner, 2026-12-28, correcting "the newest film date" after review). This is the honest date the feat-030 note in the backlog asked for.
  - Each result keeps its own date, so a film whose call failed shows its older one.
- **TMDB client (`infra/tmdb.py`):** `httpx.AsyncClient` with a v3 key or a v4 token, as in `scripts/seed_skeleton.py`.
  - At most 20 requests a second, under the 25.2 measured safe in [3. Rate limits](../spikes/08-tmdb-and-providers.md#3-rate-limits).
  - It retries 429 (honouring `Retry-After`), 5xx and timeouts, 3 attempts with backoff. 401 stops the run.
  - Unit tests use `httpx.MockTransport`, like a fake `HttpMessageHandler` in C#.
- **Failure policy:** the run is `failed` if more than 1% of stored films still fail after retries, on 401, or if the database is unreachable. The process then exits non-zero, so the Cloud Run execution fails and the alert fires.
  - A failed run doesn't advance the response's freshness date. Films it already refreshed keep their correct new values.
- **Curated services** (owner, 2026-12-28). The list stays a code constant in `domain/providers.py`: versioned, reviewed in PRs, and read by the API without a database call. The `providers` collection that [Data model (MongoDB, v1)](../architecture.md#5-data-model-mongodb-v1) mentions is dropped.
  - The list keeps today's services and adds those below, from [5. Coverage (ES, US, BO)](../spikes/08-tmdb-and-providers.md#5-coverage-es-us-bo):
    - **US:** Paramount Plus Premium `2303`, Paramount Plus Essential `2616`, Starz `43` (spike 08's `1855` is now "Starz Apple TV channel" in TMDB's list, checked 2026-12-28; correction OK'd by the owner, 2026-12-28), MGM Plus `34`, AMC+ `526`, Criterion Channel `258`, Shudder `99`, MUBI `11`.
    - **ES:** Movistar Plus+ `2241`, Atres Player `62`, FlixOlé `393`, MUBI `11`.
    - **BO:** Apple TV+ `350`, MUBI `11`.
  - Live-TV bundles (YouTube TV, fuboTV, Philo) and Tivify stay out. The names are checked against TMDB's list when building (test 10).
- **Hosting** ([5. Where will the daily job, the UI and the MCP server run?](../spikes/33-deployment-hosting.md#5-where-will-the-daily-job-the-ui-and-the-mcp-server-run); owner, 2026-12-28): Cloud Run Job `watch-tonight-refresh` in the existing project, `europe-west1`. This moves hosting of the daily job from `feat-025` into this item.
  - It uses the same image, with the command `python -m watch_tonight.jobs.refresh_availability --allow-remote` (fastembed isn't loaded).
  - 1 vCPU and 512 MiB, a 30-minute task timeout (≈ 14 min estimated at full corpus, at 20 a second) and 1 retry.
  - Cloud Scheduler runs it daily at 04:00 Europe/Madrid.
  - Secrets: a new `TMDB_API_KEY` in Secret Manager, plus the existing least-privilege MongoDB URI.
  - `deploy.yml` updates the job's image on each deploy.
  - **Failure alert:** Cloud Monitoring emails on a failed execution. Spike 33 didn't check alerting prices: if an alerting policy costs anything, stop and ask the owner (budget, [Product core](../product.md#1-product-core)).
  - The owner does the one-time GCP steps: the job, the scheduler, the secret, the alert, and deploy-account permission to update the job.
- **Docs this feature updates:** architecture §1 and §4 (per-film refresh, admission is `feat-035`), §5 (`ingestion_runs`, no `providers` collection), §6 (job hosting), and Q12 (rates over months come from `ingestion_runs` once `feat-035` counts admissions).
- **The backlog's notes on feat-020, and where each goes:**
  - Reuse `tmdb_mapping.py` and keep the earliest `unstreamable_since`; `latest_availability_update()` from `ingestion_runs`: **here**.
  - Make a failed daily run visible: **here** (the alert).
  - The likely split: **done** (owner, 2026-12-28).
  - Re-check `streamable: []` films with `/watch/providers`: **not needed** (per-film refresh).
  - Admitted and departed counts per run: departures here (`left_everywhere`), admissions in **`feat-035`**.
  - Metadata re-fetch policy and full re-ingest every 6 months: **`feat-035`**. The 300 seeded films were fetched on 2026-12-18, so they are due by 2027-06-18.
  - Provider aliasing: **`feat-035`**.

## Open questions (must be empty before status: approved)
- None. The owner answered the split, the job host, per-film refresh and the services on 2026-12-28.
