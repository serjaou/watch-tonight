---
id: feat-033
type: spike
status: answered   # draft -> questions ready (owner) -> answered
timebox: 2 sessions
---
# Spike: where to deploy the search API (and, later, the daily job, the UI and the MCP server)

## Why

- The search runs end to end only on a laptop. Deployment was planned last ([feat-025 in the backlog](../backlog.md#feat-025--deploy-readme-and-demo)), after ranking, the UI and the MCP server. On 2026-12-15 the owner decided to **deploy the API early**, so hosting problems show up while they are cheap to fix. The UI and the MCP server come later.
- The architecture names hosts but has never tried one: Google Cloud Run or Azure Container Apps on their free tiers, with Render Free plus a GitHub Actions cron as the fallback ([architecture, Cross-cutting](../architecture.md#6-cross-cutting)). That choice came from documentation in [spike 10, Hosting options](10-embedding-runtime.md#3-hosting-options-free-tiers-for-api-ui-and-daily-job), not from a deployment.
- The owner has budget on **Cloudflare** and asked whether it is a good place to deploy.
- User story: **US5**, a developer calls the search through a public HTTPS API ([product, User stories](../product.md#5-user-stories-mvp); wording confirmed by the owner, 2026-12-18).

## What we already know

- **What has to run:** one Python process (FastAPI). It loads the embedding model in process (`fastembed` on ONNX Runtime, which is native code), talks to MongoDB Atlas over normal TCP connections (`pymongo`) and to OpenAI over HTTPS ([ADR 0006](../decisions/0006-runtime-llm-openai-pydantic-ai.md), [ADR 0007](../decisions/0007-embeddings-fastembed-profile-template.md)).
- **Memory:** the whole API with the model loaded used a 235 MiB working set on the Windows laptop ([feat-028](../handoffs/feat-028.md)). Spike 10 measured 279 MB for a bare process on the Mac, and +212 MB of installed packages plus model; no container image was ever built ([architecture, Cross-cutting](../architecture.md#6-cross-cutting)).
- **Start time:** on the Windows laptop, `poe serve-atlas` took 9.8–13.7 s to start in three runs, and `import fastembed` alone 3.6–4.9 s ([conventions, Windows notes](../conventions.md#windows-notes-seen-in-feat-011)). Spike 10's Mac took 0.58 s for import plus model load. On a host that stops the API when idle, the first visitor waits for this.
- **The model** is a 67 MB download, kept in `.cache/fastembed` ([conventions](../conventions.md#commands)).
- **Search time** on the Mac with local Atlas: p50 4.28 s, p95 6.58 s over 10 searches, most of it in the two LLM calls ([architecture, Measured so far](../architecture.md#measured-so-far)). Never measured from a host.
- **The cloud database exists:** the Atlas M0 cluster from spike 09 (`MONGODB_URI` in `.env`). `$vectorSearch` there was p95 121 ms at 40 results ([spike 09, Latency](09-atlas-vector-search.md#5-latency)). Which region it is in, and whether that suits a host, wasn't checked.
- **Cost:** OpenAI usage only, about $0.0005 per search ([feat-029](../handoffs/feat-029.md)). The owner sets usage limits on the OpenAI platform; there is no rate limiting in the code (owner, 2026-12-15).
- **Cloudflare, from the agent's own knowledge** (up to mid-2026; **not checked against current docs**, which question 1 does):
  - Workers, including Python Workers, run Python on WebAssembly with a small memory limit (about 128 MB). That probably rules out the API as it is: a native ONNX model, `pymongo` sockets, about 235 MiB.
  - Cloudflare Containers run a normal Docker image, started and routed by a Worker. They need the Workers Paid plan (a monthly fee) and bill usage above an included amount.
  - Cloudflare Pages hosts static sites, such as the React UI later, on a free plan.

## Questions

Each answer: the finding, plus evidence (docs link and date, command and output, measurements). Options that aren't tried are marked as not tried.

1. **Can the API run there unchanged, and how well?** Build one Docker image of the current API and deploy it, as a throwaway, to **Google Cloud Run** and to **Cloudflare Containers**. Azure Container Apps is compared from documentation only, unless both fail. For each host:
   - memory and CPU used during the 10 test searches; the image size;
   - cold start (the first request after the API was idle) and warm latency p50/p95, measured from a laptop;
   - whether the API can be kept warm, and what that costs;
   - ONNX Runtime's best thread count on that host ([Proposed item in the backlog](../backlog.md#proposed-not-yet-ordered-by-the-owner), from feat-028's measurements).

   Also confirm from current docs that Cloudflare Workers (Python) can't run the API as it is, so they aren't tried.
   - *Changes:* the host, the instance size, keeping one instance warm or not, the Dockerfile.
2. **What does it cost per month?** At about 1,000 searches a month and at 10 times that: the free allowance, the price beyond it, and any plan fee (such as Cloudflare's Workers Paid plan). The budget is zero by default, and any recurring cost needs the owner's approval ([product, Product core](../product.md#1-product-core)).
   - *Changes:* the host; the owner's approval.
3. **How does the host reach the database?** The Atlas M0 region closest to each host, and the latency it adds; how the host's outgoing addresses fit Atlas's IP access list (a fixed address, or all addresses with strong credentials); where the database connection string and the OpenAI key are stored.
   - *Changes:* the M0 region (a new free cluster if needed), network and secret settings.
4. **How does a change get deployed?** A GitHub Actions workflow that builds the image and deploys it on merge to `main`; how the model gets into the image (built in, or downloaded at start) and what that does to the cold start.
   - *Changes:* a new workflow, the Dockerfile.
5. **Where will the daily job, the UI and the MCP server run?** From documentation only, so later features don't hit surprises:
   - the daily crawl and availability refresh: roughly 10–15 minutes of TMDB calls a day (the refresh is estimated at 7–14 minutes in [spike 08, Rate of change](08-tmdb-and-providers.md#7-rate-of-change); the crawl took about 4 minutes in [spike 16, Q1](16-recommendation-signals-and-ranking.md#q1-corpus-selection-the-1984-problem-retention)). Candidates: GitHub Actions cron, Cloud Run jobs, a Cloudflare cron that starts a container. Also how a failed run becomes visible, because availability is only as correct as the last refresh;
   - the React UI: Cloudflare Pages or the API's host;
   - the MCP server over HTTP: in the API's container, or its own.
   - *Changes:* plans for the daily job (feat-020), the UI (feat-023) and the MCP server (feat-024).

## Out of scope

- Building the daily job, the UI or the MCP server.
- Moving to Cloudflare's own AI or vector services (Workers AI, Vectorize). That would reopen the decided embedding, LLM and database choices (ADRs 0006–0008).

## How

- Throwaway files in `spikes/33-deploy/` (a Dockerfile and deployment notes), never `src/`. feat-034 builds the real deployment.
- Accounts are the owner's: a Google Cloud project (Cloud Run may need a billing account even inside the free tier; check) and the Cloudflare account (Containers need the Workers Paid plan if it isn't active yet). The agent never turns on a paid plan.
- Data: the 300 seeded films in the cloud database (or the fictional films). OpenAI cost of the test searches: a few cents.
- After measuring, tear the deployments down, or keep the chosen one for feat-034 if the owner agrees.

---

## Findings & Evidence

**Dates run:** 2026-12-17 – 2026-12-18 (Mac, Antigravity).
**Paid spend:** **`$0.006518`** OpenAI (11 searches on `gpt-6-luna`; the app's own token count times the model's price, summed from `spikes/33-deploy/cloudrun_unchanged_1vcpu_512mi.json`; the OpenAI usage page was not checked). GCP usage is **expected** to be inside the free tier (**estimated**: no billing report was checked). All throwaway cloud resources were torn down after measuring (see [Teardown](#teardown)).
**Label key:** every figure below is marked **(measured)**, **(estimated)**, or **(documented, 2026-12-17)**, or **re-read 2026-12-18** where the cross-review opened the vendor page again. Where no file records a result (the Docker error text, the Atlas TLS error, the teardown), the text says **observed, not saved**. Untried options are marked **not tried**.
**Provenance note:** `cloudrun_unchanged_1vcpu_512mi.json`, `cloudrun_probe_*.json`, and `cost_model_out.json` are directly script-emitted. `atlas_info.json` is emitted by `check_atlas.py` with a hand-added `measured_at` field. `local_measurements.json` and [cli_observations.txt](../../spikes/33-deploy/cli_observations.txt) are transcribed verbatim from session CLI/logging stdout (no generating script; `local_measurements.json`'s `onnx_threads_local_arm64` block used the pre-edit `bench_threads.py`). `cloudrun_coldstarts.json` holds timestamps copied from the Cloud Logging output plus seconds derived from them (the cross-review recomputed them and they match).

### Summary and proposed changes (owner review)

**In plain words:** The API runs on Google Cloud Run with no code change. A search takes about 5 seconds, almost all of it waiting for OpenAI. Hosting is expected to cost nothing (estimated) at 1,000 to 10,000 searches a month, because that usage fits inside Google's free monthly allowance and Cloud Run is not billed while it is stopped; it needs a billing account on file. OpenAI costs about `$0.57` and `$5.70` a month at those volumes. The price of stopping is the first visitor after a quiet period, who waits roughly 16 to 23 seconds (estimated, not measured). Keeping one copy running all the time removes that wait for about `$12` a month. Cloudflare Containers and Azure Container Apps were not tried. The owner confirmed this recommendation and the US5 wording on 2026-12-18.

- **Recommended API host (`feat-034`):** **Google Cloud Run** in **`europe-west1` (Belgium, Tier 1)**, **`1 vCPU` / `1 GiB` RAM**, **`--min-instances=0`**, **`--cpu-boost`**, **`--cpu-throttling`** (request-based billing).
  - **Why:** The current API runs **unchanged** (`11/11` `200 OK`, `/docs` `200 OK`), hosting costs **`$0.00/mo`** at both 1,000 and 10,000 searches/mo inside the free tier (estimated; OpenAI is extra, about `$0.57` and `$5.70` a month), and reaches the existing Atlas M0 cluster in `AWS eu-west-3` (Paris) with **`7.45 ms`** p50 `freshness` (`n = 10`, indexed `find_one` upper bound on network RTT, measured).
  - **Why `1 GiB` instead of `512 MiB`:** Real Cloud Run Gen1 (gVisor, `x86_64`) idle `VmRSS` after loading the model is **`370–375 MiB`** (`73%` of `512 MiB`). `512 MiB` worked for the 10-query benchmark, but loading a second model instance during the thread sweep tripped Cloud Run's memory limit (`549 MiB > 512 MiB`, graceful drain + restart). `1 GiB` peaked at `496.07 MiB` after the same sweep with no memory error, and still costs **`$0.00/mo`** when scaled to zero. Memory while serving `/search` was **not measured**: the revision that served the 10 searches had no stats endpoint, and the `1 GiB` revision never served `/search`. Cloud Run's own count ran about `41 MiB` above `VmHWM` in the `512 MiB` run (`549` vs. `507.66 MiB`, one observation), so the real headroom is smaller than `1,024 − 496`; `feat-034` checks it again.
  - **Why `min-instances=0`:** Keeping 1 instance warm (`1 vCPU / 1 GiB`) costs roughly **`$11.91–$12.04/mo`** (or **`$12.66–$12.93/mo`** if idle memory is also excluded from the free tier; estimated) — outside the zero-cost budget. What scale-to-zero costs: an `AUTOSCALING` start to ready took **`7.72 s`** (`n = 1`, `512 MiB` spike-wrapper revision after a drain, measured); the three starts after new deployments took **`13.57–14.97 s`** (`n = 3`, measured). The first search after a quiet period was **not measured**; it is estimated at **`~16–23 s`** (a `7.72 s` or `13.57–14.97 s` start, plus the `7.97 s` first search, `n = 1`). `feat-034` should measure one real post-idle request. With scale-to-zero, the p95 depends on how many searches arrive after an idle stop: a cold search is estimated above the `10 s` guess in `docs/product.md` §6, so if more than about `5%` of searches are cold, the p95 is a cold wait. `feat-034` measures the share of cold requests. The choices then are `--min-instances=1` (about `$12/mo`, needs the owner's approval) or a separate target for the first request.
  - **Why `threads=1`:** Cloud Run reports `os.cpu_count() = 2` inside a `1 vCPU` container. Passing **`threads=1`** to `fastembed`'s `TextEmbedding` trims the embedding tail by about `30–40 ms` in the thread sweep (p95 **`18.5 ms`** on `512 MiB` and **`29.3 ms`** on `1 GiB` vs. **`59.0–59.6 ms`** with `default`, `n = 30`/setting, so each p95 is decided by the 2 worst calls; measured) and shortens model load+warmup. The gain is small: in the real 10-search run (default threads) `embed` never passed `37.85 ms`, under `1%` of a `~5.2 s` search, and on `1 GiB` `threads=1` has a slightly worse p50 (`17.39` vs. `12.89 ms`). It is cheap and optional, not a requirement.
  - **Why bake the model:** Baking `BAAI/bge-small-en-v1.5` adds **`+61.1 MB`** compressed (`+67.4 MB` unpacked; total **`221.3 MB`** in Artifact Registry, well under the `0.5 GiB` free tier) and removes the startup download from Hugging Face Hub (`~1 s` seen once in a Cloud Build log from GCP `europe-west1`, `n = 1`; `~9 s` / `+11 s` total init penalty on local Mac, measured; plus runtime outage/rate-limit risk).
- **Cloudflare Containers:** **not tried** (owner decision, 2026-12-17: no Workers Paid `$5/mo` subscription). Documented pricing is included in Q2 for comparison.
- **Azure Container Apps:** **not tried** (documented only, per Q1; Cloud Run succeeded).
- **Cloudflare Python Workers:** **not tried** (ruled out from documentation, per Q1).
- **Future components (Q5, documented only):**
  - **Daily job:** **Cloud Run Jobs + Cloud Scheduler** (reuses the API image, no 60-day inactivity auto-disable, both fit inside the free tier). Alternative: GitHub Actions cron (free on public repos, built-in failure email, but auto-disables after 60 days without repo commits).
  - **React UI (`feat-023`):** **Cloudflare Pages** (Free plan; unlimited static requests, 500 builds/mo, PR previews; does not require Workers Paid).
  - **MCP server (`feat-024`):** Inside the **same Cloud Run container/service** to share the `~375 MiB` loaded embedding model and MongoDB pool and avoid a second cold start.
- **Changes proposed for `feat-034` / architecture:**
  1. Confirm **Cloud Run (`europe-west1`, `1 vCPU / 1 GiB`, `min-instances=0`, `--cpu-boost`)** as the MVP API host in `docs/architecture.md` §6 (replacing "Cloud Run or Azure Container Apps"), and correct the line there (Cross-cutting, about the spike) that says the spike deploys to both Cloud Run and Cloudflare Containers: only Cloud Run was tried.
  2. Add a multi-stage `Dockerfile` (removing the `42.7 MB` `uv` binary from the final image) with `BAAI/bge-small-en-v1.5` baked in, a root `.dockerignore`, and a build on `linux/amd64` only. Optional, small gain (see "Why `threads=1`"): a configurable `WATCH_TONIGHT_EMBEDDING_THREADS` setting (default `None` locally, `1` on Cloud Run `1 vCPU`).
  3. Keep the existing Atlas M0 cluster in `AWS eu-west-3` (Paris) for now (`7.45 ms` p50 `freshness` to `europe-west1`, `n = 10`, indexed `find_one` upper bound on RTT — negligible next to `~4.7 s` of LLM calls); recreating on GCP `europe-west1` is optional and unnecessary for latency.
  4. The warm p95 of **`10.51 s`** is the single slowest of 10 searches (a `6.29 s` OpenAI `understand` call), measured from a laptop on the `512 MiB` revision. It can neither confirm nor refute the initial `< 10 s` target in `docs/product.md` §6; `feat-034` measures it again from the host with more searches.
5. Set `--max-instances` and `--concurrency` on purpose (the spike's deploy used `1` and `10`; the recommended flags above don't say, and the code has no rate limit).
6. Create a dedicated Atlas database user with read/write on the app database only, and keep its connection string in Secret Manager. The spike used the existing `.env` user, which could list all databases.
7. Re-seed the cloud database. It holds no films now: the spike's database was dropped and only `admin` and `local` remain. The seed needs the profile files named in the [feat-034 notes](../backlog.md#feat-034--deploy-the-search-api--in-feature_listjson-2026-12-15).
8. Measure one real post-idle first request (start plus first search); the `~16–23 s` above is an estimate.
- **Owner decisions (2026-12-18):**
  - Host choice confirmed: Cloud Run in `europe-west1`, as recommended above.
  - **US5** wording in `docs/product.md` §5 confirmed.
  - The temporary **`0.0.0.0/0`** rule in Atlas Network Access and the empty GCP project `watch-tonight-spike33` (`$0.00`) stay until `feat-034`. The owner is also fine with removing them now (`gcloud projects delete watch-tonight-spike33` deletes the project).

---

### 1. Can the API run there unchanged, and how well?

#### 1a. Image sizes and local container baseline (measured)

Built from [spikes/33-deploy/Dockerfile](../../spikes/33-deploy/Dockerfile) (`python:3.13-slim`, `uv 0.13.7`, `--locked --no-dev --no-cache`, `UV_COMPILE_BYTECODE=1`, no extra OS `apt` packages needed). Raw numbers in [local_measurements.json](../../spikes/33-deploy/local_measurements.json).

| Variant (`linux/amd64`) | Compressed OCI content | Artifact Registry repo size | Unpacked layer sum | Docker disk usage (containerd) |
|---|---:|---:|---:|---:|
| `:baked` (`BAKE_MODEL=1`) | `221.1 MB` (`221,069,202 B`) | `221.341 MB` | `~578 MB` | `799 MB` |
| `:nobake` (`BAKE_MODEL=0`) | `159.9 MB` (`159,947,913 B`) | — | `~511 MB` | `671 MB` |
| **Model delta** | **`+61.1 MB`** (`+58.3 MiB`) | — | **`+67.4 MB`** | `+128 MB` |

Layer breakdown of `:baked` (`docker history`): Debian trixie base `87.7 MB`, Python deps `4.93 MB`, Python 3.13.18 `40.5 MB`, `uv`/`uvx` `42.7 MB` (removable via multi-stage build in `feat-034`), `.venv` (54 locked packages, compiled `.pyc`) `334 MB`, `BAAI/bge-small-en-v1.5` model cache `67.4 MB`, app/scripts `< 1 MB`.

Local native `linux/arm64` (Colima, no QEMU) vs. emulated `linux/amd64` (QEMU):
- **Emulated `linux/amd64` (`--memory 512m`):** `init_s = 22.64 s`, `VmRSS = 485,340 kB` (`474 MiB`); `--memory 256m` exited `137` (OOMKilled). Inflated by QEMU user-mode emulation overhead.
- **Native `linux/arm64` (`--cpus 1`, baked):** `init_s = 1.76 s` (`512m`) / `1.56 s` (`256m`), `VmRSS = 272,012 kB` (`265.6 MiB`) and cgroup `memory.peak = 222.07 MiB` (`512m`); `256m` had `VmRSS = 272,372 kB` (cgroup peak not recorded).
- **Native `linux/arm64` (`--cpus 1`, download at start):** `download_plus_init_s = 12.78 s` (`~9 s` unauthenticated Hugging Face download + `~3.8 s` init/load).

#### 1b. Google Cloud Run (`europe-west1`) — **tried (measured)**

Deployed to `watch-tonight-spike33` in `europe-west1` (`--platform=managed`, `--min-instances=0`, `--max-instances=1`, `--cpu=1`, `--cpu-boost`, `--cpu-throttling`, `--concurrency=10`, `--port=8080`, Gen1 default `Linux-4.19.0-gvisor-x86_64-with-glibc2.41`) using a native `linux/amd64` image built via Cloud Build (`1m15s`, digest `sha256:4353d1d87414c36fdca8a3f1f40d9f8b0182d145dac71065199b688e474a695e`).

- **Unchanged API:** Revision `watch-tonight-spike33-00002-5l4` (`scripts.serve_atlas:create`, `1 vCPU / 512 MiB`) passed Cloud Run's default TCP startup probe on port 8080, returned **`200 OK`** on `GET /docs` (`0.496 s`), and returned **`200 OK` on `11/11` `POST /search` calls** (`0` retries; 8 `success` with 5 films, 2 `partial` with 1 film on the 10 warm queries against the 300-film ES/US/BO seed; 1 `success` on the post-deploy first search). Raw output: [cloudrun_unchanged_1vcpu_512mi.json](../../spikes/33-deploy/cloudrun_unchanged_1vcpu_512mi.json).
- **Warm latency (10 queries, on the `512 MiB` revision, Mac → Cloud Run `europe-west1` → Atlas `AWS eu-west-3` + OpenAI):**

| Metric | p50 (ms) | p95 (ms) | min (ms) | max (ms) |
|---|---:|---:|---:|---:|
| **Total HTTP (end to end)** | **5,198.28** | **10,507.40** | 4,702.10 | 10,507.40 |
| `understand` (LLM 1) | 2,071.97 | 6,292.72 | 1,677.93 | 6,292.72 |
| `embed` (`fastembed`, default threads) | 26.62 | 37.85 | 15.76 | 37.85 |
| `retrieve` (`$vectorSearch`, 300 films) | 37.71 | 67.92 | 18.05 | 67.92 |
| `freshness` (MongoDB index read) | **7.45** | 17.26 | 6.88 | 17.26 |
| `check` (step 4) | 0.20 | 0.42 | 0.03 | 0.42 |
| `pick_and_pitch` (LLM 2) | 2,665.35 | 3,741.00 | 1,300.04 | 3,741.00 |

Mean warm HTTP latency: **`6,036.76 ms`** (`6.04 s`). Because `n = 10`, nearest-rank p95 is the single slowest search and equals max (`q10_en_ui_constraints`, where OpenAI `understand` took `6,292.72 ms` + `pick_and_pitch` `3,741.00 ms`). Combined non-LLM p50 stages (`embed` + `retrieve` + `freshness` + `check`) are `~72 ms` (`< 2%` of total search time). Every p50 in this section is nearest-rank (the 5th of 10 sorted values); the usual median (mean of the 5th and 6th) is slightly higher.

- **Cold start (measured from Cloud Logging; [cloudrun_coldstarts.json](../../spikes/33-deploy/cloudrun_coldstarts.json)):**

| Revision / config | Reason | Boot → Uvicorn (s) | Lifespan Atlas check (s) | Total → TCP ready (s) | `factory_init_ms` |
|---|---|---:|---:|---:|---:|
| `00002-5l4` (`512 MiB`, unchanged) | `DEPLOYMENT_ROLLOUT` | 13.41 | 0.55 | **13.97** | — |
| `00003-97h` (`512 MiB`, spike wrapper) | `DEPLOYMENT_ROLLOUT` | 14.33 | 0.64 | **14.97** | 4,975.85 |
| `00003-97h` (`512 MiB`, after drain) | **`AUTOSCALING`** | **7.37** | **0.35** | **7.72** (`7.79` to HTTP 200) | 1,942.37 |
| `00004-6jg` (`1 GiB`, spike wrapper) | `DEPLOYMENT_ROLLOUT` | 13.03 | 0.54 | **13.57** | 4,237.29 |

- **Post-deploy first `POST /search` (container already warm from startup probe; cold Atlas/OpenAI pool):** **`7,973.87 ms`** (`retrieve: 349.35 ms`, `understand: 3,350.29 ms`, `pick_and_pitch: 3,415.34 ms`, `embed: 32.21 ms`).
- **True post-idle cold `POST /search` (not measured directly; did not wait 15 min for scale-to-zero):** adding the `7.72 s` `AUTOSCALING` boot (`n = 1`, post-drain) + `7.97 s` first-search runtime (`n = 1`) gives **`~15.7 s` (estimated)**; using the `13.57–14.97 s` rollout starts instead gives **`~21.5–22.9 s` (estimated)**. Both parts are single measurements on different revisions, so read `~16–23 s` as a range, not a result.
- **Memory and CPU (measured via [spike_server.py](../../spikes/33-deploy/spike_server.py)):**
  - `512 MiB` ([cloudrun_probe_1vcpu_512mi.json](../../spikes/33-deploy/cloudrun_probe_1vcpu_512mi.json)): idle `VmRSS = 371.54 MiB` (`VmHWM = 374.48 MiB`), `Threads = 9`. Loading a second `TextEmbedding` during `/_spike/bench-threads` pushed `VmHWM` to `507.66 MiB` and logged `Memory limit of 512 MiB exceeded with 549 MiB used` (request still returned `200 OK`; Cloud Run then gracefully drained the instance and started a fresh one on the next request).
  - `1 GiB` ([cloudrun_probe_1vcpu_1gi.json](../../spikes/33-deploy/cloudrun_probe_1vcpu_1gi.json)): idle `VmRSS = 375.15 MiB` (`VmHWM = 375.58 MiB`); after `/_spike/bench-threads`, `VmRSS = 490.77 MiB` (`VmHWM = 496.07 MiB`) on the **same** instance (no memory error; `528 MiB` of headroom on paper, but Cloud Run's count was about `41 MiB` above `VmHWM` in the `512 MiB` run (one observation); glibc did not return freed heap pages to the OS after `gc.collect()`).
  - *Not measured:* memory while serving `/search` (the revision that served the 10 searches had no stats endpoint; the `1 GiB` revision never served `/search`), and CPU utilization % (not pulled from Cloud Monitoring).
- **ONNX Runtime thread count on Cloud Run (`1 vCPU`, `os.cpu_count() = 2`, 3 rotated rounds × 10 queries = 30 calls/setting; measured):**

| `threads` | `512 MiB` p50 / p95 / max (ms) | `1 GiB` p50 / p95 / max (ms) | `1 GiB` load+warmup p50 (`n = 3` rounds, ms) |
|---|---:|---:|---:|
| `default` (`None`) | 17.70 / 59.02 / 64.32 | 12.89 / 59.55 / 62.20 | 314.65 |
| **`1`** | **15.32 / 18.50 / 27.07** | **17.39 / 29.28 / 30.38** | **260.92** |
| `2` | 13.56 / 64.62 / 64.62 | 19.67 / 68.46 / 77.21 | 396.65 |
| `4` | 14.49 / 94.10 / 96.54 | 11.52 / 85.47 / 85.77 | 630.59 |

*(Note: on local `arm64` Docker at `--cpus 0.25` — simulating Cloudflare `basic` — `os.cpu_count()` was `4` and `threads=1` was `3.5×` faster p50 (`115.5` vs. `398.9 ms`) and `6.6×` faster load+warmup (`593` vs. `3,906 ms`) than `default`.)*

- **Keeping warm:** Supported via `--min-instances=1` (documented, 2026-12-17). Cost in Q2 below (`~$8.67–$12.04/mo` estimated, `512 MiB–1 GiB`; up to `$12.93/mo` if idle memory is excluded from the free tier).

#### 1c. Cloudflare Containers, Cloudflare Python Workers, and Azure Container Apps

- **Cloudflare Containers — not tried** (owner decision, 2026-12-17: requires Workers Paid `$5/mo`, which the owner does not subscribe to). From docs (2026-12-17): requires `linux/amd64` images; image size must fit the instance disk (`lite`: 1/16 vCPU, 256 MiB RAM, 2 GB disk; `basic`: 1/4 vCPU, 1 GiB RAM, 4 GB disk; `standard-1`: 1/2 vCPU, 4 GiB RAM, 8 GB disk). Given Cloud Run's measured `372 MiB` idle `VmRSS` on `x86_64`, `lite` (`256 MiB`) would OOM; **`basic` (`1 GiB`)** is the minimum viable size. Region placement is dynamic across eligible Cloudflare data centers (no manual single-region pin). Keeping warm is controlled via `sleepAfter` / Durable Object inactivity timeout.
- **Cloudflare Python Workers — not tried (ruled out, documented 2026-12-17):** Strict **128 MB** memory limit on the Free and Paid plans (re-read 2026-12-18; Enterprise not checked), shared across JS heap, Pyodide core, and Wasm memory. Runs CPython on Pyodide/WebAssembly; arbitrary native Linux `.so` C++ extensions like `onnxruntime` are not supported (not re-checked; the memory limit alone rules it out). Our API uses `~372 MiB` RSS and native `onnxruntime`.
- **Azure Container Apps — not tried (documented 2026-12-17, Consumption plan):** Same monthly free grant as Cloud Run per subscription (`180,000` vCPU-s, `360,000` GiB-s, `2M` HTTP requests), scales to zero, similar per-second active/idle billing. Not tried because Cloud Run succeeded. The `$0.00` in the cost table assumes this free grant and no container-registry cost; neither was checked.

*Evidence links (checked 2026-12-17):* `https://cloud.google.com/run/pricing`, `https://developers.cloudflare.com/containers/`, `https://developers.cloudflare.com/workers/languages/python/`, `https://azure.microsoft.com/en-us/pricing/details/container-apps/`.

---

### 2. What does it cost per month?

Cloud Run and Cloudflare Containers arithmetic is computed in [spikes/33-deploy/cost_model.py](../../spikes/33-deploy/cost_model.py) → [cost_model_out.json](../../spikes/33-deploy/cost_model_out.json) **(estimated from documented 2026-12-17 rates)**; Azure Container Apps' `$0.00` follows from sharing Cloud Run's `180k`/`360k`/`2M` free grant (not modelled in `cost_model.py`). Assumptions: 30-day month (`2,592,000 s`), `6.04 s` mean request duration (measured mean of 10 warm Cloud Run calls), `0.5 vCPU-s` active CPU per search (estimated), `0.2061 GiB` compressed image (`221.341 MB`, measured in [cli_observations.txt](../../spikes/33-deploy/cli_observations.txt)). **Excludes OpenAI** (`~$0.00057/search` warm measured ≈ `$0.57` at 1k, `$5.70` at 10k; `$0.00047` in feat-029) and **`europe-west1` egress** (Cloud Run's `1 GB` free egress is North America only, so `europe-west1` egress is billed from byte 0). The answers to callers are `~3 KB` each, but the prompts sent to OpenAI add about `20 KB` per search (about `5,000` input tokens at an assumed `~4` bytes per token), so `10k` searches send about `0.23 GB`; at Google's internet-egress rate (not checked) that is a few cents, not exactly zero. The model also leaves out the seconds a new instance spends starting. An upper bound that cannot be reached: if every one of `10k` searches started a new instance (about `14 s` of CPU each, from the rollout starts above), the free vCPU-seconds would be passed by about `$0.5`. A more realistic bound: if an instance stays up about `15` minutes after its last request (assumed, not checked), a month has at most about `2,880` starts, about `40,000` extra vCPU-s, which still fits inside the free tier. The note in `cost_model_out.json` (and `cost_model.py`) that egress is `~30 MB`, `< $0.01/mo` is superseded by this paragraph; the script output was not regenerated.

- **Google Cloud Run (Tier 1, e.g. `europe-west1`, request-based billing):** requires an open billing account even inside the free tier (documented, re-read in the cross-review on 2026-12-18). Monthly free tier (pooled per billing account, Tier 1 equivalent): `180,000` vCPU-s, `360,000` GiB-s, `2,000,000` requests, `1 GB` North America egress. Overages: `$0.000024/vCPU-s` active, `$0.0000025/vCPU-s` idle (`min-instances`), `$0.0000025/GiB-s` memory, `$0.40/M` requests. Artifact Registry: `0.5 GiB-month` free, then `$0.10/GiB-month`. Secret Manager: `6` active secret versions free.
- **Cloudflare Containers:** requires **Workers Paid (`$5.00/mo`)**. Includes `25 GiB-h` (`90,000 GiB-s`) memory, `375 vCPU-min` (`22,500 vCPU-s`) active CPU, `200 GB-h` (`720,000 GB-s`) disk, plus `1M` Durable Objects requests and `400,000 GB-s` DO duration. Overages: `$0.0000025/GiB-s` memory (billed while awake), `$0.000020/vCPU-s` active CPU, `$0.00000007/GB-s` disk (billed while awake). Egress: `1 TB/mo` free in NA/EU, then `$0.025/GB`.

- **Azure Container Apps (Consumption plan, no base plan fee):** Same monthly free grant per subscription (`180,000` vCPU-s, `360,000` GiB-s, `2,000,000` requests). Beyond the free grant, active vCPU is `~$0.000024/vCPU-s` (varies by region; exact regional memory, idle, and request overage rates on Azure's pricing page, documented 2026-12-17).

| Option | Config / scaling | 1,000 searches/mo | 10,000 searches/mo |
|---|---|---:|---:|
| **Cloud Run** (recommended) | `1 vCPU / 1 GiB`, `min-instances=0` | **`$0.00`** (`6,040` vCPU-s / GiB-s) | **`$0.00`** (`60,400` vCPU-s / GiB-s) |
| Cloud Run | `1 vCPU / 512 MiB`, `min-instances=0` | `$0.00` | `$0.00` |
| Cloud Run (warm, conservative\*) | `1 vCPU / 512 MiB`, `min-instances=1` | `$8.80` | `$8.67` |
| Cloud Run (warm, conservative\*) | `1 vCPU / 1 GiB`, `min-instances=1` | `$12.04` | `$11.91` |
| Cloudflare Containers (`basic`) | `0.25 vCPU / 1 GiB`, `sleepAfter=10s`† | `$5.00` | `$5.18` |
| Cloudflare Containers (`basic`) | `0.25 vCPU / 1 GiB`, `sleepAfter=1m`† | `$5.00` | `$6.56` |
| Cloudflare Containers (`basic`) | `0.25 vCPU / 1 GiB`, always warm | `$11.93` | `$11.93` |
| Cloudflare Containers (`standard-1`) | `0.5 vCPU / 4 GiB`, `sleepAfter=1m`† | `$5.44` | `$11.70` |
| Cloudflare Containers (`standard-1`) | `0.5 vCPU / 4 GiB`, always warm | `$32.10` | `$32.10` |
| Azure Container Apps (not tried) | Consumption, `1 vCPU / 1 GiB`, scale 0 | `$0.00` | `$0.00` |

*\*Conservative model applies the `180,000` vCPU-s free tier only to active CPU (billing idle `min-instances` vCPU directly at `$0.0000025/vCPU-s`), while applying the `360,000` GiB-s memory free tier to `active + idle` memory (`cost_model.py:49`). At 10k searches, more seconds shift from billed idle to free-tier active, lowering the total by `$0.13`. If idle memory is also excluded from the free tier (`total_no_idle_mem_free_usd` in `cost_model_out.json`), 1k/10k totals rise to **`$9.70` / `$9.49`** (`512 MiB`) and **`$12.93` / `$12.66`** (`1 GiB`).*
*†Worst-case isolated arrivals: each search keeps the container awake for `sleepAfter + 6.04 s`. Includes the `$5.00/mo` Workers Paid base fee; excludes any Durable Objects overage (negligible at 1k–10k).*

---

### 3. How does the host reach the database?

- **Existing Atlas M0 cluster (measured via [check_atlas.py](../../spikes/33-deploy/check_atlas.py) → [atlas_info.json](../../spikes/33-deploy/atlas_info.json)):** `cluster0.n32tseq.mongodb.net` is on **AWS `eu-west-3` (Paris)**, MongoDB `8.0.40`. Ping from this Mac (`n = 10`): `226.46 ms` (original `check_atlas.py` `len // 2` index 5; nearest-rank p50 is `225.70 ms`), `234.80 ms` max/p95.
- **Cloud Run `europe-west1` (Belgium) ↔ Atlas `AWS eu-west-3` (Paris):** cross-cloud, `~300 km` apart. Measured `freshness` stage (`n = 10`, single indexed `find_one` — upper bound on network RTT): **`7.45 ms` p50** (`6.88 ms` min); `$vectorSearch` `retrieve` (300 films, `n = 10`): **`37.71 ms` p50**. `europe-west1` is also a Cloud Run **Tier 1** region (free-tier eligible) and an Atlas M0 GCP region (`WESTERN_EUROPE`, documented 2026-12-17), so moving M0 to GCP `europe-west1` later is easy, though not needed for latency right now.
- **IP access list:** Atlas M0 does **not** support VPC peering or private endpoints (documented, 2026-12-17). Neither Cloud Run nor Cloudflare Containers provides a free static outbound IP:
  - Cloud Run static IP requires Cloud NAT + VPC egress (gateway `~$0.044/hr` + IP `~$0.005/hr` + `$0.045/GiB` + connector/egress fees — documented, 2026-12-17).
  - Cloudflare Containers static IP requires a paid third-party proxy (e.g. QuotaGuard — documented, 2026-12-17).
  - **Zero-cost option:** allow **`0.0.0.0/0`** in Atlas Network Access, protected by TLS (always enforced by `mongodb+srv`) and a strong SCRAM-SHA-256 database user. The spike used the existing `.env` user, which could list every database ([atlas_info.json](../../spikes/33-deploy/atlas_info.json)) and drop one, so it is **not** least-privilege: `feat-034` should create a dedicated user with read/write on the app database only. *(Observed during the spike, output not saved: without the IP entry, Atlas rejected connections during the TLS handshake with `TLSV1_ALERT_INTERNAL_ERROR`.)*
- **Secrets:**
  - **Cloud Run (`feat-034`):** **Secret Manager** (`6` active secret versions free — we need `2` for the API: `WATCH_TONIGHT_MONGODB_URI` and `OPENAI_API_KEY`, plus `1` later for `TMDB_API_KEY`), mounted as env vars. *(In this spike, we used a temporary gitignored `--env-vars-file` deleted immediately after deploy so secrets never appeared in CLI args or logs.)*
  - **Cloudflare Containers:** `wrangler secret put`, forwarded into the container via `envVars` in the `Container` class.

---

### 4. How does a change get deployed?

- **GitHub Actions → Cloud Run (documented 2026-12-17):** on push to `main`, authenticate without long-lived JSON keys using **Workload Identity Federation** (`google-github-actions/auth@v3` with `permissions: id-token: write`), build/push the `linux/amd64` image to `europe-west1-docker.pkg.dev` (natively on `ubuntu-latest`, or via `gcloud builds submit` using Cloud Build's 2,500 free build-min/mo), and deploy with `google-github-actions/deploy-cloudrun@v3`.
- **Docker build pitfall caught during this spike (observed; the error text was not saved):** On this Apple Silicon Mac, Docker 29 with Colima's containerd store and **no `buildx`** (legacy builder) reused the `arm64` `python:3.13-slim` base layers during the second `docker build --platform linux/amd64` and emitted mixed OCI/Docker media types; Cloud Run rejected the push with `ContainerImageImportFailed`. Building natively via **Cloud Build** (`gcloud builds submit`) produced a clean `linux/amd64` image in **`1m15s`** (uploading only `438.2 KiB`). In `feat-034`, always build deployment images on `linux/amd64` CI (`ubuntu-latest`) or Cloud Build, and add a root `.dockerignore` (without one, `.venv` + `spikes/` is `~633 MB`).
- **Model in image vs. download at start:** **Bake it into the image.**
  - Cost of baking: **`+61.1 MB`** compressed (`221.3 MB` total vs. `0.5 GiB` Artifact Registry free tier; deduplicated layers mean code-only deploys add `< 1 MB`, and a cleanup policy keeping 2 images stays under `0.5 GiB`).
  - Cost of downloading at start: **`+11 s`** init penalty locally (`12.78 s` vs. `1.56–1.76 s`), `~1 s` seen once in a Cloud Build log line (`n = 1`, not measured on Cloud Run), plus a hard runtime dependency on Hugging Face Hub availability and unauthenticated rate limits on every cold start.
  - Also declare `ARG BAKE_MODEL=1` **after** `uv sync` so toggling it does not invalidate the `334 MB` dependency layer (and `uv sync` layer stays cached across code-only edits).

---

### 5. Where will the daily job, the UI and the MCP server run?

All options below are **documented only (2026-12-17)** — not tried.

- **Daily crawl and availability refresh (`feat-020`, `~10–15 min/day` = `~18,000–27,000 s/mo`; upper bound `27,000 s/mo` at 15 min/day):**
  - **Cloud Run Jobs + Cloud Scheduler (recommended):** reuses the same Docker image and Secret Manager secrets; `27,000` vCPU-s and `13,500–27,000` GiB-s (`512 MiB`–`1 GiB`) fit easily inside Cloud Run's instance-based/jobs free tier (`240,000` vCPU-s, `450,000` GiB-s/mo); `1` job fits inside Cloud Scheduler's `3` free jobs/mo. Does **not** auto-disable on repo inactivity. Failure visibility: add a Cloud Monitoring alerting policy (email) on failed job execution.
  - **GitHub Actions cron (alternative):** free on public repos with built-in email notification on failure, zero extra GCP config. **Caveat:** GitHub **automatically disables** scheduled workflows in public repositories after **60 consecutive days** without repository activity (commits on default branch).
  - **Cloudflare Cron + Container:** requires Workers Paid (`$5/mo`); `7.5 h/mo` on `basic` (`27,000 GiB-s`, `108,000 GB-s`, plus an estimated `60.0 vCPU-s/run` = `1,800 vCPU-s/mo` in `cost_model.py`) shares the account's included quota.
- **React UI (`feat-023`):** **Cloudflare Pages (Free plan)** — unlimited free static asset requests, `20,000` files/deploy (`25 MiB`/file), `500` builds/mo, automatic Git previews. *(Does **not** require Workers Paid.)* Alternative: **Cloudflare Workers Static Assets** (also Free, unlimited static requests, deployed via Wrangler/GitHub Actions).
- **MCP server over HTTP (`feat-024`):** Run inside the **same Cloud Run container/service** (e.g. mounted alongside `/search`) so it shares the `~375 MiB` `fastembed` model and MongoDB connection pool and avoids paying a second cold start or maintaining a second service.

---

### Documentation links (checked 2026-12-17)

- Google Cloud Run pricing, free tier & jobs: `https://cloud.google.com/run/pricing`
- Google Cloud Artifact Registry pricing: `https://cloud.google.com/artifact-registry/pricing`
- Google Cloud Secret Manager pricing: `https://cloud.google.com/secret-manager/pricing`
- Google Cloud NAT pricing: `https://cloud.google.com/vpc/network-pricing`
- Google Cloud Build pricing: `https://cloud.google.com/build/pricing`
- Google Cloud Scheduler pricing: `https://cloud.google.com/scheduler/pricing`
- Google Cloud free tier and billing requirement: `https://cloud.google.com/free/docs/free-cloud-features`
- GitHub Actions Cloud Run deploy: `https://github.com/google-github-actions/deploy-cloudrun`
- GitHub Actions scheduled workflows (60-day inactivity): `https://docs.github.com/en/actions/writing-workflows/choosing-when-your-workflow-runs/events-that-trigger-workflows#schedule`
- MongoDB Atlas M0 limitations & GCP regions: `https://www.mongodb.com/docs/atlas/reference/free-shared-limitations/`
- Cloudflare Containers & pricing: `https://developers.cloudflare.com/containers/` · `https://developers.cloudflare.com/containers/pricing/`
- Cloudflare Python Workers & Durable Objects pricing: `https://developers.cloudflare.com/workers/languages/python/` · `https://developers.cloudflare.com/durable-objects/platform/pricing/`
- Cloudflare Pages & Workers Static Assets: `https://developers.cloudflare.com/pages/platform/limits/` · `https://developers.cloudflare.com/workers/static-assets/`
- Azure Container Apps pricing: `https://azure.microsoft.com/en-us/pricing/details/container-apps/`

---

### Cross-review check of documented prices and limits (Claude Code, 2026-12-18)

The in-task review could not open web pages. These four decisive claims were read again from the vendor pages on 2026-12-18 (verbatim quotes; the pages show no date):

- **Cloud Run free tier** (`cloud.google.com/run/pricing`): "CPU - First 180,000 vCPU-seconds free per month", "RAM - First 360,000 GiB-seconds free per month", "Requests - 2 million requests free per month", "The free tier usage is aggregated across projects by billing account and resets every month." Egress: "a free tier of 1GiB free data transfer within North America per month". Prices: `$0.000024` per vCPU-second active, `$0.0000025` per vCPU-second idle (minimum instance), `$0.0000025` per GiB-second of memory. All match the figures above.
- **Billing account** (`docs.cloud.google.com/free/docs/free-cloud-features`): "A Google Cloud billing account is required to access the Google Cloud Free Tier." Whether a free-trial account is enough, and for how long, was not checked.
- **Cloudflare Workers memory** (`developers.cloudflare.com/workers/platform/limits/`): "Each isolate can consume up to 128 MB of memory, including the JavaScript heap and WebAssembly allocations." On the Free and Paid plans.
- **Cloudflare Containers** (`developers.cloudflare.com/containers/pricing/`): included in the Workers Paid plan at "$5 USD per month", with 25 GiB-hours of memory, 375 vCPU-minutes and 200 GB-hours of disk; `lite` (1/16 vCPU, 256 MiB), `basic` (1/4 vCPU, 1 GiB), `standard-1` (1/2 vCPU, 4 GiB).

Everything else in this report that is documented was read on 2026-12-17 and not re-checked on 2026-12-18. That includes Azure Container Apps (its free grant, prices, and whether a container registry costs money), Artifact Registry, Secret Manager, Cloud Build, Cloud NAT, Cloud Run Jobs and Cloud Scheduler, the Cloudflare Containers overage rates, Cloudflare Pages, the GitHub 60-day rule and the Atlas M0 limits.

---

### Teardown

Done on 2026-12-18. No command output was kept, so this list rests on the agent's report:
- Deleted Cloud Run service `watch-tonight-spike33` (`europe-west1`).
- Deleted Artifact Registry repository `spike33` (`europe-west1`).
- Deleted Cloud Build buckets `gs://watch-tonight-spike33_cloudbuild` and `gs://739481553458-europe-west1-cloudbuild-logs`.
- Dropped throwaway Atlas M0 database `watch_tonight_spike33` (remaining databases: `['admin', 'local']`).
- Removed local temporary token `spikes/33-deploy/data/spike_token.txt`.
- Left empty GCP project `watch-tonight-spike33` (`$0.00`) for owner inspection/deletion or reuse in `feat-034`.
