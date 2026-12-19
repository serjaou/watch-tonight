# Handoff: `feat-034` — Deploy the search API

- **Type:** `feature` · spec [docs/specs/34-deploy-api.md](../specs/34-deploy-api.md) (approved 2026-12-18)
- **Date:** 2026-12-18
- **Machine · Tool:** Mac (Apple M1, Darwin arm64) · Antigravity
- **Stop-gate blocks:** `0`
- **Reviewer (rounds / findings):** `2 (14 + 1)`.
  - Round 1 found 1 high, 7 medium, and 6 low issues: unlabelled free-tier/image-size claims in `docs/architecture.md` §6; `Dockerfile` model-bake layer order (`COPY src` before baking) and missing `UV_PYTHON_DOWNLOADS=never` / `UV_PYTHON_PREFERENCE=only-system`; missing explicit `project_id` in `.github/workflows/deploy.yml`; unguarded `resp.json()`, missing `input_mean`/`output_mean`, and `--rounds <= 0` handling in `scripts/measure_deployed.py`; env isolation, unclosed `AsyncMongoClient`, and non-empty `second_ids` guard in `tests/acceptance/test_deploy_api.py`; missing unit tests for `embedding_threads` wiring, `serve_atlas` re-exports, and `deploy.yml` path filters/probe flags; stale `poe test-all` marker note in `docs/conventions.md` and stale `--service-account` note in `docs/deployment.md`. All 14 fixed.
  - Round 2 returned 0 high, 0 medium, and 1 low (link `203.1 MB` in `docs/architecture.md` to this handoff once committed — fixed in this handoff).
- **Escaped / owner fixes:** `0`

## Summary & Outcome
- **Public HTTPS API is live:** `https://watch-tonight-api-651420348141.europe-west1.run.app` (Google Cloud Run, project `watch-tonight-api`, region `europe-west1`, revision `watch-tonight-api-00001-q54`, `1 vCPU / 1 GiB`, `--min-instances=0`, `--max-instances=2`, `--concurrency=10`, `--timeout=60`, `--cpu-boost`, `--cpu-throttling`, `--allow-unauthenticated`, dedicated runtime SA `watch-tonight-runtime@watch-tonight-api.iam.gserviceaccount.com`, HTTP startup probe on `GET /health`). Temporary spike project `watch-tonight-spike33` was deleted.
- **Least-privilege Atlas M0 & seed:** Owner created dedicated database user `watch_tonight_api` (`readWrite` on `watch_tonight` only) and stored its URI in GCP Secret Manager (`WATCH_TONIGHT_MONGODB_URI`, alongside `OPENAI_API_KEY`). Verified `ping` on `watch_tonight` (`ok=1`), `list_database_names()` returned `[]` (no visibility into `admin`/`local`), and reading another database failed with `OperationFailure code=8000 (AtlasError)`. Seeded all **300 of 300** spike-16 films with real `BAAI/bge-small-en-v1.5` vectors (`300 upserted; 300 in 'movies'; 300 searchable`).
- **API, container & CD workflow:**
  - Moved the production composition root from `scripts/serve_atlas.py` to `src/watch_tonight/api/factory.py` (`scripts/serve_atlas.py` re-exports all symbols for backward compatibility).
  - Added `GET /health` (pings the app DB on `watch_tonight`: `200 {"status": "ok"}` or `503 {"status": "unavailable"}`), `GET /` (`307` redirect to `/docs`), and optional `WATCH_TONIGHT_EMBEDDING_THREADS` (`1` on Cloud Run, default `None` locally).
  - Added multi-stage `Dockerfile` (drops `uv`/`uvx`, pins system Python, bakes `BAAI/bge-small-en-v1.5` before `COPY src`, runs non-root `USER app`; compressed Artifact Registry size **`203.148 MB`**, down from `221.341 MB` in spike 33) and root `.dockerignore` (build context `478.2 kB`).
  - Added `.github/workflows/deploy.yml` (push to `main` on app/Docker path changes + `workflow_dispatch`, keyless Workload Identity Federation via `github-pool`/`github-provider` scoped to `serjaou/watch-tonight` `refs/heads/main`, GitHub repo variables `GCP_PROJECT_ID`, `GCP_WORKLOAD_IDENTITY_PROVIDER`, `GCP_SERVICE_ACCOUNT`, `linux/amd64` build with GHA cache, Artifact Registry cleanup policy keeping 3 latest versions, and `$0` post-deploy smoke test).
  - Added `docs/deployment.md` runbook, `scripts/measure_deployed.py` (`uv run poe measure-deployed`), `@pytest.mark.live_deploy` (`uv run poe test-deployed`), and updated `docs/architecture.md` §3/§6/§7 and `docs/conventions.md`.
- **All 8 acceptance tests pass** (`tests/acceptance/test_deploy_api.py`): 3 offline in `poe check`, 1 integration in `poe test-all`, 4 live HTTPS in `poe test-deployed`.
- **Owner decisions (2026-12-18):** clean GCP project (`watch-tonight-api`, deleting `watch-tonight-spike33`); `--min-instances=0`, `--max-instances=2`, `--concurrency=10`; `GET /health` (Atlas ping 200/503) + `GET /` → `/docs`; path-filtered `main` + `workflow_dispatch` CD on `ubuntu-latest` with keyless WIF.

## Measurements (Cloud Run `europe-west1` → Atlas M0 `AWS eu-west-3`, 2026-12-18)
- **Image size (Artifact Registry):** **`203.148 MB`** (compressed multi-stage `linux/amd64` with `BAAI/bge-small-en-v1.5` baked in, no `uv`; built in `1m22s`, build context `478.2 kB`).
- **Warm latency & cost (`n = 30`, 3 rounds × 10 diverse queries, `30/30` HTTP 200, `24 success`, `6 partial`, `0` retries):**

| Metric (`n = 30` warm searches, `threads=1`) | p50 | p95 | min | max | mean |
|---|---:|---:|---:|---:|---:|
| **Total HTTP (Mac → Cloud Run)** | **4,701.45 ms** | **5,678.36 ms** | 2,915.39 ms | 5,843.93 ms | 4,573.67 ms |
| `understand` (LLM 1) | 1,609.10 ms | 2,155.52 ms | 1,404.31 ms | 2,580.53 ms | 1,676.72 ms |
| `embed` (`fastembed`, `threads=1`) | 24.50 ms | 32.85 ms | 20.56 ms | 53.43 ms | 26.51 ms |
| `retrieve` (Atlas M0 `$vectorSearch`, 300 films) | 29.32 ms | 35.04 ms | 16.10 ms | 37.52 ms | 27.85 ms |
| `freshness` (MongoDB index read) | 7.09 ms | 8.32 ms | 6.75 ms | 8.36 ms | 7.24 ms |
| `check` (step 4) | 0.15 ms | 0.27 ms | 0.03 ms | 0.82 ms | 0.17 ms |
| `pick_and_pitch` (LLM 2) | 2,699.53 ms | 3,016.63 ms | 952.50 ms | 3,429.93 ms | 2,473.41 ms |

- **Tokens & OpenAI cost:** `146,171` input / `10,611` output tokens (`4,872.37` / `353.70` mean per query); **`$0.016620`** total (**`$0.000554`/query**). Total session OpenAI spend across 4 live acceptance tests + 30 warm + 1 cold start (`39` searches): **`~$0.02`**.
- **Real post-idle cold start (`n = 1`, after scale-to-zero):**
  - Container logged `INFO: Shutting down` at `2026-12-19T02:25:17.409752Z` (`15m07s` after the last warm request) and Cloud Monitoring showed `0` instances at `02:26:00Z`.
  - First `POST /search` (`q01_en_light_romcom`) returned HTTP `200`, `state="success"`, `5` results, `0` retries, `$0.000729`:
    - **Client wall-clock HTTP:** **`18,154.28 ms` (`18.15 s`)** (Cloud Run server-side: `17.22 s`).
    - **Cloud Logging breakdown:** `AUTOSCALING` start `02:27:16.086Z` → uvicorn started `02:27:23.290Z` (`+7.20 s`) → Atlas `check_embedding_model` complete `02:27:23.629Z` (`+0.34 s`) → HTTP `/health` startup probe succeeded (attempt 2) `02:27:26.274Z` (`+2.65 s` waiting for the `periodSeconds=5` probe tick) → `POST /search` `200 OK` `02:27:33.474Z` (`+7.20 s`: `understand` `4,284.35 ms`, `embed` `25.68 ms`, `retrieve` `31.67 ms`, `freshness` `7.13 ms`, `check` `0.16 ms`, `pick_and_pitch` `2,825.31 ms`).
    - *Note for later:* reducing `--startup-probe` `periodSeconds=5` to `2` would trim `~2–3 s` off cold-start wait at no cost.
- **Cloud Monitoring memory & CPU while serving `/search` (`02:07Z–02:13Z`):**
  - **Memory utilization (`1 GiB`):** `42.2%` after boot → **`42.4%–42.6%`** (`~436 MiB`) steady-state across all 30 searches (`~588 MiB` headroom, flat with no leak).
  - **CPU utilization (`1 vCPU`):** `16.5%` during startup/model load → **`1.4%–2.3%`** while serving 30 searches (`0.8%` idle).

## Verification Evidence
```text
$ uv run poe check
Poe => ruff check src tests scripts evals
All checks passed!
Poe => ruff format --check src tests scripts evals
56 files already formatted
Poe => pyright
0 errors, 0 warnings, 0 informations
Poe => lint-imports
Domain layer is independent KEPT
Application layer depends only on domain KEPT
Contracts: 2 kept, 0 broken.
Poe => pytest -m 'not integration and not live_llm and not live_deploy'
142 passed, 20 deselected in 2.20s

$ TESTCONTAINERS_DOCKER_SOCKET_OVERRIDE=/var/run/docker.sock uv run poe test-all
153 passed, 7 deselected in 60.33s (0:01:00)

$ WATCH_TONIGHT_API_URL=https://watch-tonight-api-651420348141.europe-west1.run.app uv run poe test-deployed
4 passed, 156 deselected in 29.66s

$ gcloud artifacts repositories describe watch-tonight --location=europe-west1 --project=watch-tonight-api --format="value(sizeBytes)"
Repository Size: 203.148MB

$ uv run python .../verify_and_seed_atlas.py
ping watch_tonight: ok=1
WARNING: list_database_names succeeded: []
read on other_db_probe blocked as expected: code=8000 (AtlasError)
Model: BAAI/bge-small-en-v1.5, loaded in 0.65 s
Profiles: 300 (spike 16, variant base)
TMDB bundles: 300 of 300
Embedded 300 profiles in 7.73 s (38.8 films/s)
Stored: 300 upserted; 300 in 'movies'; 300 searchable
```

## Notes for next session / owner
- **PR gate:** This PR adds `tests/acceptance/test_deploy_api.py`, so `pr-gates.yml` requires the owner to add the **`tests-approved`** label before merging.
- **Unverified until merge:** `.github/workflows/deploy.yml` triggers on `push` to `main`, so its first live GitHub Actions WIF build-and-deploy run happens right after this PR merges (its exact `gcloud run deploy` flags and Dockerfile were already verified end to end).
- **`docs/product.md` §6 (owner decision):** Warm p95 is **`5.68 s`** (well under `10 s`) and a real post-idle cold start is **`18.15 s`**. Decide whether to confirm `< 10 s` for warm searches with a separate note for the first request after a quiet period (keeping `$0/mo` scale-to-zero).
