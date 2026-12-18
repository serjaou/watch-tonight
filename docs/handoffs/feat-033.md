# Handoff: `feat-033` — Spike: where to deploy the search API

- **Type:** `spike`
- **Date:** 2026-12-18
- **Machine · Tool:** Mac · Antigravity
- **Branch:** `feat-033-deployment-hosting`
- **Stop-gate blocks:** `0`
- **Reviewer (rounds / findings):** `2 (6 + 0)`
- **Escaped / owner fixes:** pending cross-review
- **Paid spend:** `$0.006518` OpenAI (`11` searches on `gpt-6-luna`); GCP usage inside Always Free tiers.

## Summary & Outcome

Answered all 5 questions in [docs/spikes/33-deployment-hosting.md](../spikes/33-deployment-hosting.md) (`status: answered`). Throwaway scripts and committed evidence live in `spikes/33-deploy/`; no files in `src/`, `tests/acceptance/`, `evals/`, or `docs/architecture.md` were edited.

- **Q1 (Run unchanged, memory/CPU, latency, threads):**
  - **Google Cloud Run (`europe-west1`, `1 vCPU`, Gen1 gVisor `x86_64`) — tried:** runs `scripts.serve_atlas:create` unchanged (`GET /docs` `200 OK` in `0.496 s`; `11/11` `POST /search` `200 OK`, `0` retries, `8` `success` / `2` `partial` warm + `1` `success` post-deploy against the 300-film seed).
  - **Warm 10 queries (Mac → `europe-west1` → Atlas `AWS eu-west-3` + OpenAI):** p50 `5,198.28 ms`, p95 `10,507.40 ms` (max `q10`, driven by OpenAI `understand` `6.29 s` + `pick_and_pitch` `3.74 s`), mean `6,036.76 ms`. Stage p50s: `understand` `2,071.97 ms`, `embed` `26.62 ms`, `retrieve` `37.71 ms`, `freshness` `7.45 ms` (`n = 10`, indexed `find_one` upper bound on RTT), `check` `0.20 ms`, `pick_and_pitch` `2,665.35 ms`.
  - **Cold start:** `DEPLOYMENT_ROLLOUT` `13.57–14.97 s` (`n = 3`); post-drain `AUTOSCALING` `7.72 s` to TCP ready (`7.79 s` to HTTP 200, `n = 1`). Post-deploy first `POST /search` (container warm, cold Atlas/OpenAI pool): `7,973.87 ms`. True 15-min post-idle cold `POST /search` was not waited for (`~15.7 s` estimated).
  - **Memory:** Idle `VmRSS` on Cloud Run is `370–375 MiB` (`73%` of `512 MiB`). `512 MiB` tripped its limit (`549 MiB`) when `/_spike/bench-threads` loaded a second simultaneous model instance (graceful drain + restart); `1 GiB` peaked at `496.07 MiB` with zero OOM (`528 MiB` headroom). Cloud Monitoring CPU `%` was not pulled.
  - **ONNX Runtime threads (`1 vCPU`, `os.cpu_count() = 2`, `n = 30`/setting):** `threads=1` is best (`p95 18.50 ms` on `512 MiB`, `29.28 ms` on `1 GiB` vs. `59.02–59.55 ms` default; fastest load+warmup p50).
  - **Image size (`linux/amd64`):** `:baked` `221.341 MB` in Artifact Registry (`221,069,202 B` Docker content, `~578 MB` unpacked); `:nobake` `159,947,913 B` (`+61.1 MB` compressed / `+67.4 MB` unpacked for `BAAI/bge-small-en-v1.5`).
  - **Untried options:** Cloudflare Containers (**not tried**, owner skipped — no Workers Paid `$5/mo` subscription), Azure Container Apps (**not tried**, documented only), Cloudflare Python Workers (**not tried**, ruled out by `128 MB` limit and Pyodide/Wasm lacking native `onnxruntime`).
- **Q2 (Monthly cost, estimated from 2026-12-17 docs):** Cloud Run `1 vCPU / 1 GiB` with `min-instances=0` is `$0.00/mo` at both `1,000` and `10,000` searches/mo (excluding OpenAI and negligible `europe-west1` egress). Keeping `min-instances=1` is `$11.91–$12.04/mo` (`$12.66–$12.93/mo` if idle memory is excluded from the free tier). Cloudflare Containers starts at `$5.00/mo` (Workers Paid). All calculations in `spikes/33-deploy/cost_model.py` → `cost_model_out.json`.
- **Q3 (Database route & secrets):** Existing Atlas M0 (`cluster0.n32tseq.mongodb.net`) is on `AWS eu-west-3` (Paris), MongoDB `8.0.40` (`226.46 ms` ping from Mac, `225.70 ms` nearest-rank p50; `7.45 ms` p50 `freshness` from Cloud Run `europe-west1`). Atlas M0 has no VPC peering; zero-cost access uses `0.0.0.0/0` + TLS + strong SCRAM-SHA-256 credentials. Secrets via Secret Manager (`6` free active versions).
- **Q4 (Deploy workflow & model):** GitHub Actions → Artifact Registry → Cloud Run via Workload Identity Federation (`google-github-actions/auth@v3` + `deploy-cloudrun@v3`), building natively on `linux/amd64` (CI or Cloud Build — avoids the Docker 29 + Colima legacy builder mixed-arch bug hit during the spike). Bake the model into the image (`+61.1 MB` avoids HF Hub startup download and runtime dependency).
- **Q5 (Daily job, UI, MCP — documented only):** Cloud Run Jobs + Cloud Scheduler for the daily job (or GitHub Actions cron, noting the 60-day inactivity auto-disable rule); Cloudflare Pages (Free) for the React UI; MCP server inside the same Cloud Run container.
- **Teardown:** Deleted Cloud Run service `watch-tonight-spike33`, Artifact Registry repo `spike33`, both Cloud Build GCS buckets (`watch-tonight-spike33_cloudbuild`, `739481553458-europe-west1-cloudbuild-logs`), dropped Atlas DB `watch_tonight_spike33`, and deleted local `spikes/33-deploy/data/spike_token.txt`. Empty GCP project `watch-tonight-spike33` left at `$0.00`.

## Gitignored Raw Files for Cross-Review

None required. All evidence JSON files and `spikes/33-deploy/cli_observations.txt` are committed directly in `spikes/33-deploy/`. (`spikes/33-deploy/data/` held only the staged Docker context and the deleted temporary token.)

## Verification Evidence

```text
Mac, 2026-12-18 (final post-review check):
$ uv run --no-sync poe check
Poe => ruff check src tests scripts evals
All checks passed!
Poe => ruff format --check src tests scripts evals
52 files already formatted
Poe => pyright
0 errors, 0 warnings, 0 informations
Poe => lint-imports
Contracts: 2 kept, 0 broken.
Poe => pytest -m 'not integration and not live_llm'
133 passed, 15 deselected in 2.62s

Reviewer subagent (07ab9a93-cb93-4e7f-b764-19a2d9b6be39):
Round 1: 6 findings (5 medium, 1 low) — all 6 fixed.
Round 2: "No findings."
```

## Cross-review

Pending cross-review with Claude Code on Windows before merge (`cross-review feat-033 with Claude Code`).
