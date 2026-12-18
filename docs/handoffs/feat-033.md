# Handoff: `feat-033` — Spike: where to deploy the search API

- **Type:** `spike`
- **Date:** 2026-12-18
- **Machine · Tool:** Mac · Antigravity
- **Branch:** `feat-033-deployment-hosting`
- **Stop-gate blocks:** `0`
- **Reviewer (rounds / findings):** `2 (6 + 0)`
- **Escaped / owner fixes:** `20` (cross-review in Claude Code on Windows: 21 found, 20 fixed, 1 kept; see "Cross-review" below)
- **Paid spend:** `$0.006518` OpenAI (`11` searches on `gpt-6-luna`); GCP usage expected inside the free tier (estimated; no billing report was checked).

## Summary & Outcome

Answered all 5 questions in [docs/spikes/33-deployment-hosting.md](../spikes/33-deployment-hosting.md) (`status: answered`). Throwaway scripts and committed evidence live in `spikes/33-deploy/`; no files in `src/`, `tests/acceptance/`, `evals/`, or `docs/architecture.md` were edited.

- **Q1 (Run unchanged, memory/CPU, latency, threads):**
  - **Google Cloud Run (`europe-west1`, `1 vCPU`, Gen1 gVisor `x86_64`) — tried:** runs `scripts.serve_atlas:create` unchanged (`GET /docs` `200 OK` in `0.496 s`; `11/11` `POST /search` `200 OK`, `0` retries, `8` `success` / `2` `partial` warm + `1` `success` post-deploy against the 300-film seed).
  - **Warm 10 queries (Mac → `europe-west1` → Atlas `AWS eu-west-3` + OpenAI):** p50 `5,198.28 ms`, p95 `10,507.40 ms` (max `q10`, driven by OpenAI `understand` `6.29 s` + `pick_and_pitch` `3.74 s`), mean `6,036.76 ms`. Stage p50s: `understand` `2,071.97 ms`, `embed` `26.62 ms`, `retrieve` `37.71 ms`, `freshness` `7.45 ms` (`n = 10`, indexed `find_one` upper bound on RTT), `check` `0.20 ms`, `pick_and_pitch` `2,665.35 ms`.
  - **Cold start:** `DEPLOYMENT_ROLLOUT` `13.57–14.97 s` (`n = 3`); post-drain `AUTOSCALING` `7.72 s` to TCP ready (`7.79 s` to HTTP 200, `n = 1`). Post-deploy first `POST /search` (container warm, cold Atlas/OpenAI pool): `7,973.87 ms`. True 15-min post-idle cold `POST /search` was not waited for: estimated at `~16–23 s` (a `7.72 s` or `13.57–14.97 s` start plus the `7.97 s` first search, each a single measurement on different revisions).
  - **Memory:** Idle `VmRSS` on Cloud Run is `370–375 MiB` (`73%` of `512 MiB`). `512 MiB` tripped its limit (`549 MiB`) when `/_spike/bench-threads` loaded a second simultaneous model instance (graceful drain + restart); `1 GiB` peaked at `496.07 MiB` with no memory error after the thread sweep (`528 MiB` of headroom on paper; Cloud Run counted about `41 MiB` more than `VmHWM` in the `512 MiB` run, one observation). Memory while serving `/search` was not measured, and the `1 GiB` revision never served `/search`. Cloud Monitoring CPU `%` was not pulled.
  - **ONNX Runtime threads (`1 vCPU`, `os.cpu_count() = 2`, `n = 30`/setting):** `threads=1` trims the embedding tail by about `30–40 ms` (`p95 18.50 ms` on `512 MiB`, `29.28 ms` on `1 GiB` vs. `59.02–59.55 ms` default) but the gain is under `1%` of a search and p50 is slightly worse on `1 GiB`, so it is optional.
  - **Image size (`linux/amd64`):** `:baked` `221.341 MB` in Artifact Registry (`221,069,202 B` Docker content, `~578 MB` unpacked); `:nobake` `159,947,913 B` (`+61.1 MB` compressed / `+67.4 MB` unpacked for `BAAI/bge-small-en-v1.5`).
  - **Untried options:** Cloudflare Containers (**not tried**, owner skipped — no Workers Paid `$5/mo` subscription), Azure Container Apps (**not tried**, documented only), Cloudflare Python Workers (**not tried**, ruled out by `128 MB` limit and Pyodide/Wasm lacking native `onnxruntime`).
- **Q2 (Monthly cost, estimated from 2026-12-17 docs):** Cloud Run `1 vCPU / 1 GiB` with `min-instances=0` is `$0.00/mo` at both `1,000` and `10,000` searches/mo (estimated; excluding OpenAI, about `$0.57` and `$5.70` a month, and a few cents of `europe-west1` egress). Keeping `min-instances=1` is `$11.91–$12.04/mo` (`$12.66–$12.93/mo` if idle memory is excluded from the free tier). Cloudflare Containers starts at `$5.00/mo` (Workers Paid). All calculations in `spikes/33-deploy/cost_model.py` → `cost_model_out.json`.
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

- **Tool and date:** Claude Code (Windows), 2026-12-18. `uv run poe check` was green before the review and after the fixes (133 passed, 15 deselected).
- **Round 1 (reviewer subagent): 11 findings.**
  - The numbers were sound: every p50/p95, cold start, image size, memory figure, cost-model row and the `$0.006518` spend recomputed from the committed files.
  - Wording overstated the evidence in several places, now fixed in the spike report: the first-visitor wait after a quiet period (only the best start, `7.72 s`, was quoted; now `~16–23 s`, estimated); memory while serving searches (not measured); `threads=1` (small gain, optional); the Summary's `$0.00/mo` (hosting only, OpenAI extra); stale `(to confirm)` text; "least-privilege", "verified" and "measured" labels without a saved output; p50 convention; the missing "slowest of 10" note for p95.
  - Also fixed: the `feat-034` notes in `docs/backlog.md` now carry the spike's proposals, including that the cloud database holds no films (re-seed needed), a dedicated database user, `--max-instances`/`--concurrency`, and measuring a real post-idle request.
  - One item kept: the GCP project number sits in four evidence files in a public repo (not a credential, the service is deleted); the owner decides whether to redact it.
- **Round 2 (reviewer subagent): 10 findings, all fixed.** The "In plain words" paragraph credited the `$0` to scale-to-zero instead of Google's free allowance; the cold-start and the p95 target were not connected; stale lines in this handoff and in `docs/backlog.md`; the cold-start billing worst case was unreachable (now also a realistic bound); egress arithmetic (`0.23 GB`); the `cost_model_out.json` egress note is superseded; the vendor quotes section overclaimed (free-trial clause dropped, the "not re-checked" list completed); the label key; the `41 MiB` figure is one observation; the seed-profile path. No third round was run (ADR 0004 allows two).
- **Checked against the vendor pages on 2026-12-18** (the in-task review had no web access): the Cloud Run free tier and prices, the billing-account requirement, the Workers `128 MB` limit and the Containers price and instance sizes. All matched. Quotes are in the spike report.
- **Left for the owner:** `docs/product.md` §6 still says the p95 target is "to confirm after the spike"; the spike now defers it to `feat-034` (the file says agents don't edit it on their own). `docs/architecture.md` §6 still says the spike deploys to both Cloud Run and Cloudflare Containers; the spike lists the correction under its proposed changes for `feat-034`, because a spike doesn't edit the architecture.
- **Owner decisions in this session (2026-12-18):** Cloud Run `europe-west1` confirmed; US5 wording confirmed (the "(to confirm)" markers in `docs/product.md` removed); the temporary `0.0.0.0/0` rule in Atlas and the empty GCP project stay until `feat-034`, and the owner is also fine with removing them.
