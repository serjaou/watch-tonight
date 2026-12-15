---
id: feat-033
type: spike
status: draft   # draft -> questions ready (owner) -> answered
timebox: 2 sessions
---
# Spike: where to deploy the search API (and, later, the daily job, the UI and the MCP server)

## Why

- The search runs end to end only on a laptop. Deployment was planned last ([feat-025 in the backlog](../backlog.md#feat-025--deploy-readme-and-demo)), after ranking, the UI and the MCP server. On 2026-12-15 the owner decided to **deploy the API early**, so hosting problems show up while they are cheap to fix. The UI and the MCP server come later.
- The architecture names hosts but has never tried one: Google Cloud Run or Azure Container Apps on their free tiers, with Render Free plus a GitHub Actions cron as the fallback ([architecture, Cross-cutting](../architecture.md#6-cross-cutting)). That choice came from documentation in [spike 10, Hosting options](10-embedding-runtime.md#3-hosting-options-free-tiers-for-api-ui-and-daily-job), not from a deployment.
- The owner has budget on **Cloudflare** and asked whether it is a good place to deploy.
- User story: **US5**, a developer calls the search through a public HTTPS API ([product, User stories](../product.md#5-user-stories-mvp); wording to be confirmed by the owner).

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

Not started.
