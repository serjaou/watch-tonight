# Handoff: `feat-020` — Daily availability refresh

- **Type:** `feature` · spec [docs/specs/20-availability-refresh.md](../specs/20-availability-refresh.md) (approved 2026-12-28)
- **Date:** 2026-12-28
- **Machine · Tool:** Windows · Claude Code
- **Branch:** `feat-020-availability-refresh`
- **Stop-gate blocks:** `0`
- **Reviewer (rounds / findings):** `2 (9 + 2)`: round 1 had 2 medium and 7 low findings, round 2 had 2 low ones. All are fixed or turned into owner questions ([Review](#review)).
- **Escaped / owner fixes:** `0`

## Summary & outcome
- **`/spec` (2026-12-28):** the owner split the old "Ingest and daily refresh" into three items:
  - `feat-020`, this item;
  - `feat-035`, admission with the feat-026 gate without the era rule. It is ordered next, and `feat-021` now depends on it;
  - `feat-036`, the era rule (Proposed).
  - The owner also chose a per-film `/watch/providers` refresh instead of the crawl inference, a Cloud Run Job now instead of in `feat-025`, and more curated services.
- **Refresh:** `RefreshAvailability` (`application/refresh_availability.py`) gives every stored film one TMDB `/movie/{id}/watch/providers` call and rewrites only `streamable`, `availability_updated_at` and `unstreamable_since`:
  - flat-rate offers in ES, US and BO only (P1);
  - a 404 counts as streaming nowhere;
  - `unstreamable_since` keeps its earliest date and clears when the film returns.
  - The rules are pure functions in `domain/availability.py`.
  - Batches of 500 films, 8 calls in flight. Writes are `$set` bulk updates (no replace, no upsert).
- **Failure policy:**
  - A call that still fails after retries, or returns an answer of the wrong shape, leaves that film's last known availability and date.
  - Every batch is still refreshed. The run is `failed` at the end when more than 1% of films failed.
  - It stops early only on a rejected key (401, nothing written) or when every call of a batch failed ("TMDB looks down").
  - The job exits 1 on failure (2 when it refuses to start), so the Cloud Run execution fails and the alert fires.
- **Runs and freshness (P6):** every run is recorded in `ingestion_runs` (`RunLog` port; `kind`, `status`, dates, `tmdb_calls`, counts, stored films per curated service, `failure_reason`). The response's top-level `availability_updated_at` is the start of the last completed refresh. Before one completes, it is the newest film date when no refresh ever ran (a seeded catalogue), else the oldest one, so a failed or killed first run never advances it (`freshness_date`, shared by both adapters).
- **TMDB client (`infra/tmdb.py`, the `MovieSource` port):**
  - `httpx.AsyncClient` with a v3 key or a v4 token; the key never appears in errors.
  - At most 20 requests a second, retries on 429 (`Retry-After`), 5xx and request errors, 3 attempts with doubling backoff, no retry on 401 or other 4xx.
- **Curated services (`domain/providers.py`, a code constant):** ES 12, US 15 and BO 7 services. Added:
  - US Paramount Plus Premium `2303` and Essential `2616`, Starz `43`, MGM Plus `34`, AMC+ `526`, Criterion Channel `258`, Shudder `99`, MUBI `11`;
  - ES Movistar Plus+ `2241`, Atres Player `62`, FlixOlé `393`, MUBI `11`;
  - BO Apple TV+ `350`, MUBI `11`.
  - Spike 08's Starz ID `1855` is now "Starz Apple TV channel" in TMDB's list, so the list uses standalone Starz, `43`. The spec was corrected after approval; the owner OK'd it on 2026-12-28.
- **Second spec correction (owner OK, 2026-12-28; spec updated in the follow-up PR):** the spec said "with no completed run, the newest film date". The code keeps that only when no refresh ever ran, and uses the oldest film date once a refresh has run but none completed. Otherwise a failed first run would advance the date, against the spec's "a failed run doesn't advance the response's freshness date".
- **Job and hosting:**
  - `python -m watch_tonight.jobs.refresh_availability` (`uv run poe refresh`). It refuses a remote database without `--allow-remote` and prints one JSON summary line.
  - `deploy.yml` now creates or updates the Cloud Run Job `watch-tonight-refresh` with the API's image: 1 vCPU, 512 MiB, 30 min task timeout, 1 retry, secrets `WATCH_TONIGHT_MONGODB_URI` and `TMDB_API_KEY`, no OpenAI key.
  - [docs/deployment.md §7](../deployment.md#7-daily-availability-refresh-job-feat-020) holds the one-time steps: the secret before merging; after the first deploy, a manual run, Cloud Scheduler at 04:00 Europe/Madrid and the failure alert.
- **Dependency:** `httpx` moved from the dev group to the runtime dependencies. The production TMDB client imports it, and the image installs without dev packages. It was already in `uv.lock` (`0.28.1`) and is what the seed script uses for the same TMDB calls; the lock diff only moves it. The openai SDK pulls in `httpx2`, a different package.
- **Docs:** architecture §1, §2, step 1, §4, §5 (`ingestion_runs` schema, no `providers` collection), §6 (job hosting) and Q12; deployment runbook §7; conventions (`live_tmdb` marker, `poe refresh`, `poe test-live-tmdb`); metrics §1.2.

## Acceptance tests (`tests/acceptance/test_availability_refresh.py`)
All 11 pass. Tests 1, 3–7, 9 and 11 run offline. Tests 2 and 8 are `integration` (local Atlas). Test 10 is `live_tmdb`: it also checks curated names loosely, so a channel or ad-tier ID fails it.

| # | Test | Result |
|---|---|---|
| 1 | `test_refresh_keeps_only_flat_rate_offers_in_launch_countries` | pass |
| 2 | `test_film_that_left_a_service_is_not_returned_after_refresh` (integration) | pass |
| 3 | `test_unstreamable_since_keeps_earliest_date_and_clears_on_return` | pass |
| 4 | `test_film_unknown_to_tmdb_becomes_unstreamable` | pass |
| 5 | `test_tmdb_failures_keep_last_known_availability_and_fail_the_run_past_one_percent` | pass |
| 6 | `test_response_freshness_is_last_completed_refresh` | pass |
| 7 | `test_each_run_is_recorded_with_counts_and_status` | pass |
| 8 | `test_refresh_is_idempotent_and_changes_only_availability_fields` (integration) | pass |
| 9 | `test_api_accepts_curated_services_and_rejects_others` | pass |
| 10 | `test_curated_service_ids_exist_in_tmdb` (live_tmdb) | pass |
| 11 | `test_job_refuses_remote_database_without_flag` | pass |

Unit tests in `tests/unit/test_availability_refresh_unit.py` cover:
- the availability and freshness rules;
- the TMDB client: retries, 401 and 4xx, 404, malformed answers, key versus token, rate spacing;
- batching past the error limit, and the "whole batch failed" stop;
- the job's exit when the database is down, with no host printed;
- the Mongo `$set` shape and the run document round trip.

`tests/unit/test_deploy_config.py` gained a guard test for the job step in `deploy.yml`.

## Evidence

### Local run on the 300 seeded films (local Atlas, real TMDB, 2026-12-28)
The local `watch_tonight` database (local Atlas, `uv run poe db-up`) held spike 16's 300 films, last refreshed on 2026-11-30 (`newest 2026-11-30 11:30:54Z`, `runs 0` before the first run).

First run (`uv run poe refresh`, exit 0, `real 0m18.829s`):
```text
{"counts": {"changed": 119, "errors": 0, "left_everywhere": 7, "not_found": 0, "refreshed": 300, "returned": 1, "stored": 300}, "duration_s": 16.1, "failure_reason": null, "finished_at": "2026-12-28T17:41:21.188059Z", "id": "6b329f3168dbb47a83e19130", "kind": "availability_refresh", "started_at": "2026-12-28T17:41:05.045201Z", "status": "completed", "streamable_per_service": {"BO:11": 4, "BO:119": 38, "BO:1899": 18, "BO:337": 20, "BO:350": 0, "BO:531": 3, "BO:8": 29, "ES:11": 3, "ES:119": 54, "ES:149": 44, "ES:1773": 8, "ES:1899": 6, "ES:2241": 28, "ES:337": 16, "ES:350": 1, "ES:393": 9, "ES:62": 1, "ES:63": 70, "ES:8": 27, "US:11": 1, "US:15": 11, "US:1899": 15, "US:2303": 6, "US:258": 25, "US:2616": 5, "US:337": 16, "US:34": 10, "US:350": 0, "US:386": 8, "US:43": 6, "US:526": 9, "US:8": 25, "US:9": 66, "US:99": 5}, "tmdb_calls": 300}
```
- Rate: 300 calls in 16.1 s ≈ 18.6 calls/s (the client caps at 20/s).
- Full-corpus estimate (not measured): ≈ 16.3k films ÷ 18.6 calls/s ≈ 876 s ≈ 15 min, inside the job's 30-minute timeout.
- The run used the code before review round 1. Round 1 changed the failure handling only, which this run (0 errors) doesn't exercise.

Spot check, right after the first run: 20 random stored films (seed `20261228`) compared with a direct `/movie/{id}/watch/providers` call parsed by separate code (flat-rate offers in ES, US and BO):
```text
spot check: 20/20 match
latest_availability_update: 2026-12-28 17:41:05.045000+00:00
unstreamable films: 8 with since: 8
```
The freshness date is the run's `started_at` (MongoDB stores milliseconds).

Second run, same day (idempotency on real data):
```text
completed {'changed': 0, 'errors': 0, 'left_everywhere': 0, 'not_found': 0, 'refreshed': 300, 'returned': 0, 'stored': 300} 15.8 300
```

### Curated services (live TMDB, 2026-12-28)
`uv run poe test-live-tmdb`, after the name check was added:
```text
1 passed, 244 deselected in 12.04s
```

### Checks
Recorded at the end of the session; see [Final checks](#final-checks).

### Cloud Run, live (2026-12-28, after the merge)
PR #12 was merged as `24013ea` (20:13 UTC), before the `TMDB_API_KEY` secret existed. The deploy run's API steps passed, but its job step failed: *"Permission denied on secret: projects/651420348141/secrets/TMDB_API_KEY/versions/latest for Revision service account watch-tonight-runtime@…"* (run `52376562828`). Then:
- **The secret:** created (`TMDB_API_KEY`, automatic replication, version 1), with the value piped from `.env`. A SHA-256 comparison of the stored value with `.env` printed `stored value matches .env: True`. Only `watch-tonight-runtime` has `roles/secretmanager.secretAccessor` on it.
- **Re-run of the failed deploy** (`gh run rerun 52376562828 --failed`): `deploy: success`. The job `watch-tonight-refresh` is at generation 2 with:
  - image `watch-tonight-api:24013ea…`;
  - command `/app/.venv/bin/python -m watch_tonight.jobs.refresh_availability --allow-remote`;
  - account `watch-tonight-runtime`, 1 CPU and 512 MiB;
  - `taskCount 1`, `maxRetries 1`, `timeoutSeconds 1800`;
  - secret env vars `WATCH_TONIGHT_MONGODB_URI` and `TMDB_API_KEY`.
- **First execution, by hand** (`watch-tonight-refresh-24fbk`, `gcloud run jobs execute --wait`): completed. Its summary line in Cloud Logging:
  ```text
  {"counts": {"changed": 43, "errors": 0, "left_everywhere": 2, "not_found": 0, "refreshed": 300, "returned": 0, "stored": 300}, "duration_s": 16.3, "failure_reason": null, "finished_at": "2026-12-28T20:37:48.857823Z", "id": "6b32c88c417c32d97209fbe8", "kind": "availability_refresh", "started_at": "2026-12-28T20:37:32.597111Z", "status": "completed", ...}
  ```
  - Since the 2026-12-18 seed, 43 of 300 films changed, 2 left every service and none returned.
  - Its `streamable_per_service` equals the local run's above (checked by comparing the two JSON objects: `per-service identical: True`). Both databases hold the same 300 films, refreshed from TMDB a few hours apart.
- **Spot check on M0:** 20 random films (seed `20261228`) compared with a direct `/watch/providers` call: `spot check: 20/20 match`, `films not refreshed today: 0`.
- **Cloud Scheduler:** `watch-tonight-refresh-daily`, `0 4 * * *` Europe/Madrid, `ENABLED`, POST to `run.googleapis.com/v2/…/jobs/watch-tonight-refresh:run` with an OAuth token of `watch-tonight-scheduler`. That account has `roles/run.invoker` on this job only and no project roles. A forced run (`gcloud scheduler jobs run`) started execution `watch-tonight-refresh-rk68n`, which completed: `counts {'changed': 0, 'errors': 0, …, 'refreshed': 300, …}`, 16.3 s.
- **M0 after both runs:** 2 `completed` runs in `ingestion_runs`, with the index `{kind, status, started_at}`. `latest_availability_update()` returns `2026-12-28 20:43:12.590000+00:00`, the second run's start. 300 films, 8 with `streamable: []`. `GET /health` returns `200 {"status":"ok"}`.
- **The failure alert** (the owner approved its future cost on 2026-12-28):
  - Created an email notification channel through the Monitoring REST API, because `gcloud`'s channel commands need the `beta` component, which isn't installed.
  - Created the alert policy `watch-tonight-refresh failed` (`gcloud monitoring policies create`). It has one condition: `run.googleapis.com/job/completed_execution_count` with `result = "failed"` for this job, summed over 300 s, above 0. That is one metric reference.
  - Test: one execution without `--allow-remote` (`watch-tonight-refresh-vcvq4`) logged *"Refusing to refresh: WATCH_TONIGHT_MONGODB_URI isn't on this machine. Pass --allow-remote to refresh it."* and `Container called exit(2).` twice (the task and its retry). The execution `failed`, and no run record was written (`after 20:50: 0`).
  - The alert opened at `2026-12-28T21:00:42Z`, about 5 minutes after the failure: `OPEN … watch-tonight-refresh failed`. **The owner confirms the email arrived.**

## Cost
`$0`: TMDB calls are free, and Cloud Run Jobs and Cloud Scheduler (1 of 3 free jobs) are inside the free tier (spike 33 estimate). The Secret Manager secret is 3 of 6 free versions. Cloud Monitoring alerting is free today. The [pricing page](https://cloud.google.com/stackdriver/pricing) (read 2026-12-28) says *"Starting no sooner than September 1, 2027, Cloud Monitoring will begin charging for alerting"*, at *"$0.35 per month for each metric reference in an alerting policy"* plus *"$0.50 per 1,000,000 points returned"*. The owner approved this future cost on 2026-12-28, and the alert was created.

## Review
Round 1 (reviewer subagent): 9 findings (2 medium, 7 low), all fixed:
1. **(medium) Early stop:** the run stopped refreshing once errors passed 1%. It now refreshes every batch and fails at the end, stopping early only on 401 or a fully failed batch. A unit test uses a small batch size.
2. **(medium) Alert pricing:** it was paraphrased. It is now quoted word for word with the date read, and the approval is under "Waiting on owner". The reviewer recalled the price as "per condition" and "per million time series". The page read on 2026-12-28 says per metric reference and per million points, and that page is what's quoted.
3. **(low) Malformed answer:** a non-JSON or wrongly shaped answer crashed the run. It is now one film's error, with a unit test.
4. **(low) First-run freshness:** a failed first run advanced the freshness date. Fixed by `freshness_date`, with unit tests.
5. **(low) `tmdb_calls`:** it counts films asked, not HTTP requests. Now documented on the model.
6. **(low) Runbook log command:** it would print the JSON summary as blank. It now uses `--format=json`.
7. **(low) Database down:** no test covered the exit when the database is unreachable. A unit test now checks exit 1 with no host printed.
8. **(low) Starz correction:** the approved spec was edited after approval (Starz `1855` → `43`), and test 10 checked IDs only. Test 10 now checks names loosely and would have failed on `1855`. The owner's OK is requested.
9. **(low) Architecture gaps:** the "16.3k films" figure had no source, and the `MovieRepository` row was stale. The figure is now linked to the spike 26 summary, and the row is fixed.

Round 2 confirmed all 9 fixes. It found 2 new low issues:
1. **Freshness fallback:** it differs from the approved spec's line "with no completed run, the newest film date". Now listed for the owner's OK in PROGRESS.md and above; the spec text waits for it.
2. **Stale backlog entry:** feat-020's backlog section still said "(draft)" and "both under Proposed". Fixed.

## Final checks
`uv run poe check` (2026-12-28 18:04 UTC, Windows, after review round 2):
```text
All checks passed!
80 files already formatted
0 errors, 0 warnings, 0 informations
Domain layer is independent KEPT
Application layer depends only on domain KEPT
Contracts: 2 kept, 0 broken.
218 passed, 27 deselected in 22.78s
```
`uv run pytest -m integration tests/acceptance/test_availability_refresh.py tests/acceptance/test_atlas_local_search.py` (after review round 1, local Atlas): `9 passed`. The full `uv run poe test-all` before review round 1: `227 passed`, with 1 failure, the harness index check. It failed only because this handoff file existed before its index rows; those rows are now added and `poe check` above includes the check.
