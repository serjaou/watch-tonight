# Architecture (v1)

**What this file is:** how watch-tonight is built. What it does and the rules it must keep are in `docs/product.md` (P1–P7); why each choice was made is in `docs/decisions/`.
**Status:** v1 (feat-012, 2026-11-16).
- It applies the spikes on TMDB (feat-008), Atlas (feat-009), embeddings (feat-010), the runtime LLM (feat-011) and recommendation quality (feat-016), plus the owner decisions in §7.
- ADRs 0005–0008 record the main choices.
- Points marked **(slice)** are confirmed while building, not before.

---

## 1. Components

```mermaid
flowchart LR
  subgraph Offline["Offline jobs (src/watch_tonight/jobs)"]
    T[TMDB API] -->|daily /discover crawl ES/US/BO| C[Crawl + admit, corpus gate]
    T -->|per-movie bundle| C
    T -->|watch providers, one call per stored film| R[Refresh availability, daily]
    WD[Wikidata SPARQL] -->|critic score, awards| C
    C --> DB[(MongoDB Atlas M0)]
    R --> DB
    DB --> E[Enrich, daily: gpt-6-luna writes the profile, fastembed its vector]
    E --> DB
  end
  subgraph Online
    U[User] --> W[Web UI]
    W --> API[FastAPI]
    A[AI assistant] --> MCP[MCP server]
    API --> S[SearchMovies use case]
    MCP --> S
    S -->|understand, re-rank + pitch| L[OpenAI gpt-6-luna]
    S -->|embed query, in-process| EM[fastembed]
    S -->|filtered vector search K=150| DB
  end
```

| Component | Package | Responsibility |
|---|---|---|
| Crawl + admit | `jobs` → `application` | Daily (feat-035): `/discover/movie` crawl of flat-rate films in ES/US/BO, sliced by release window. Films that pass the corpus gate (§4) and aren't stored yet are fetched (one bundle call each) and stored without a profile; stored films get today's TMDB numbers from the crawl. Each run is recorded in `ingestion_runs`. |
| Refresh | `jobs` → `application` | Daily (feat-020), after admission in the same job: `streamable`, `availability_updated_at` and `unstreamable_since` per stored movie (flat-rate only, P1), from one `/watch/providers` call per film; each run is recorded in `ingestion_runs`. |
| Enrich and embed | `jobs` → `application` | Daily (feat-021), the third step of the same job: the LLM writes the profile (v1 schema, ADR 0005) of each film that needs one, from TMDB data only, with normal OpenAI calls (not the Batch API; ADR 0006, amended), and the embedder turns `template(profile)` into a 384-d vector (ADR 0007). Both are written in one update, so a film is never half done. Each run is recorded in `ingestion_runs`. |
| SearchMovies | `application` | The one online use case. API and MCP call it and return the same response model (US4). |
| API, MCP server | `api`, `mcp_server` | Thin adapters: parse input, call the use case, map results and errors. |
| Web UI | `web/` | Thin React client of the API (Q10); mobile-friendly (≈ 375 px); shows the age and privacy notes (Q14). Tooling is decided in the UI slice. |

## 2. Layers and ports

`domain` ← `application` ← `infra`, `api`, `mcp_server`, `jobs` (enforced by import-linter; see `docs/conventions.md`).
- In C# terms, `domain` is the Core project with the interfaces, and `infra` holds the implementations.
- Each entry point (`api`, `mcp_server`, `jobs`) is a composition root that wires `infra` adapters into the use cases (FastAPI `Depends` ≈ ASP.NET Core DI).
- Shared wiring code, if any, lives in one module all three import, never in `api`, so the MCP server and the jobs don't depend on FastAPI.

Ports are `Protocol`s in `domain`:

| Port | Implemented in `infra` by | Used for |
|---|---|---|
| `MovieSource` | TMDB client `infra/tmdb.py` (httpx, at most 20 req/s, retries on 429/5xx/timeouts; feat-020) | Watch providers per film (feat-020) |
| `CatalogueSource` | The same TMDB client (feat-035) | The sliced `/discover` crawl (the adapter owns TMDB's 500-page cap) and one film's bundle, mapped to a `CatalogueMovie` or the data checks it fails |
| `CriticSource` | Wikidata SPARQL `infra/wikidata.py` (CC0, one query per 400 films, one at a time; feat-035) | `critic_score` (Metacritic, else Rotten Tomatoes), `awards_count`, looked up by TMDB ID (P4947); internal only (Q15) |
| `CatalogueStore` | MongoDB (feat-035) | Admission's writes: stored IDs, today's TMDB numbers, insert-only new films, cast counts for star power, critic fields |
| `ProfileStore` | MongoDB and the in-memory catalogue (feat-021) | Enrichment: every film's profile inputs and provenance (`source_hash`, `prompt_version`, `model`, `embedding_model`, whether it has a vector), and one `$set` per film of the profile, the vector and the provenance |
| `MovieProfiler` | OpenAI `gpt-6-luna` via Pydantic AI (feat-019) | One film's profile from its TMDB data, with the tokens it cost; a rejected key or a used-up quota is a `LanguageModelAccessError`, which stops an enrichment run at once (feat-021) |
| `RunLog` | MongoDB `ingestion_runs` (feat-020) | Start, finish and read job runs, with one counts model per run kind (feat-035); the last completed refresh is the freshness date (P6) |
| `MovieRepository` | MongoDB via `pymongo.AsyncMongoClient` (Motor is deprecated, feat-009) | Read/write movies; read and write availability fields (feat-020) |
| `CandidateSearch` | Atlas `$vectorSearch`, one vector index with the filter paths declared | Filtered vector search, K = 150 |
| `LanguageModel` | OpenAI `gpt-6-luna` via Pydantic AI (ADR 0006) | Query intent, re-rank + pitches |
| `Embedder` | `fastembed` `BAAI/bge-small-en-v1.5`, 384-d, ONNX CPU, in-process (ADR 0007) | The query vector (step 3a) |
| `DocumentEmbedder` | The same `FastEmbedEmbedder` (feat-021) | Profile vectors, a batch at a time, with the model name stored as `embedding_model` (the same model as the query vector) |

Keeping each external service behind a port lets a provider be swapped without touching `application`, and lets unit tests use in-memory fakes.

## 3. Query flow (online)

```mermaid
sequenceDiagram
  participant U as Client (web UI, API or MCP)
  participant S as SearchMovies
  participant L as LLM (gpt-6-luna)
  participant E as Embedder (in process)
  participant D as MongoDB Atlas
  U->>S: text + country + services (+ UI limits, exclude_ids)
  S->>S: 1. Validate (length, country, services)
  S->>L: 2. Understand the text
  L-->>S: QueryIntent (hard limits, description, ranking hints, unmapped)
  S->>E: 3a. Embed the description
  S->>D: 3b. Vector search, K = 150, with pre-filters
  D-->>S: up to 150 candidates
  S->>S: 4. Re-check every limit by value, rank, one per collection, keep 25
  opt at least one candidate
    S->>L: 5. Pick up to 5 and write pitches
    L-->>S: picks + pitches
    S->>S: 6. Check the answer (one retry with the error fed back)
  end
  S-->>U: 7. State, results, notes, attribution, freshness, trace
```

Each step has its own heading below, so other documents can link to it. The [walkthrough in the checkpoint guide](checkpoint-2026-11-16/03-the-architecture.md#2-one-search-step-by-step) follows one example request through them.

US3 needs no accounts: the client sends the IDs it has already shown as `exclude_ids`.

### Step 1: Validate

The request is `{text, country, providers[], max_runtime?, max_intensity?, avoid[]?, exclude_ids[]}`.

- Checks: P4 (text ≤ 500 chars, not empty), supported country, at least one provider from the curated list for that country (spike 08 Q5), and at most 5,000 `exclude_ids` (the size spike 09 tested). Any other field is rejected, so a misspelled limit can't be silently ignored (owner, 2026-11-25).
  - The skeleton seeds a minimal static list of the main services.
  - The curated list is a code constant, `domain/providers.py` (feat-020, owner 2026-12-28): ES 12, US 15 and BO 7 services, checked against TMDB's provider list by a `live_tmdb` test. Live-TV bundles and Tivify are left out.
  - Ad tiers and channels are not aliased onto a parent service, which can only hide a film (P1-safe). feat-035 measures the catalogue overlap on the full corpus; aliasing is applied only when writing `streamable`, and only if the overlap proves it safe for P1.
- UI constraints are picked from fixed options (`max_intensity` and `avoid` from the closed vocabulary), so they never go through the LLM (P3).
- Failure → *Invalid input* state.

### Step 2: Understand

The LLM turns the text, in any language (Q9), into a `QueryIntent` (ADR 0005) with three channels:

- **hard filters** from the closed vocabulary: `max_runtime_minutes`, `max_intensity`, `avoid`, `year_min`/`year_max`, `audience` (kids/teens), `original_languages`, plus content limits (spike `feat-026` Q7, `feat-031`): `genres_required` (`AND`, standard TMDB genres), `directors` (`OR`, normalized), `cast` (`OR`, normalized), and `content_flags` (`AND`, closed keyword-derived list); plus `genres_preferred` (ranking boost in step 4, not a hard filter);
- **semantic fields:** `tone`, `pacing`, `viewing_effort`, `ending_feel`, `humor_style`, `themes`, and an English `semantic_description` written in profile style;
- **ranking controls:** `specificity`, `era_mode`, `acclaim_preference`;
- **`unmapped_constraints`:** things the text asks to avoid or require that the vocabulary can't express (e.g. "no spiders"). They are not applied, and the response tells the user (Q18).

UI constraints are merged in as given. When the UI and the text set the same constraint, the stricter one applies (e.g. UI 120 min + text "under 90 minutes" → 90), and `avoid` lists are combined, so P3 holds for both.

Validation errors are retried once with the error fed back (`ModelRetry`, ADR 0006; verified on real `gpt-6-luna` in feat-029). Cosmetic problems are fixed deterministically instead (e.g. tones truncated to 3, themes to 5). If the call still fails, spent usage is logged and the response is *Service unavailable* (Q8).

### Step 3: Retrieve

Embed `semantic_description`, read the catalogue's last availability refresh (for step 7, P6), then run `$vectorSearch` with `limit = 150` and a pre-filter:

- `streamable` contains one of `{country}:{provider}`;
- `runtime ≤ max_runtime`, `_id ∉ exclude_ids`;
- `profile.intensity ≤`, `profile.content_warnings ∉ avoid`;
- the `year` range, `original_language` in the list;
- the `audience` rule (Q16);
- content limits (`feat-031`): `genres` (`$and` of `$eq` for `genres_required`), `content_flags` (`$and` of `$eq`), `directors_normalized` (`$in`), and `cast_normalized` (`$in`).

Each candidate's `score` is its cosine similarity to the query. Atlas returns `vectorSearchScore = (1 + cos) / 2`, so its adapter converts it, and the in-memory adapter computes cosine directly (feat-022).

- **What's verified:** spike 09 verified the first five filters together on M0, including `$nin` on 5,000 IDs.
- **Verified in feat-030** (`mongodb-atlas-local` 8.0.38, Windows, 2026-11-25): the v1 filters (`streamable`, `runtime`, `_id` 5,000-id `$nin`, `profile.intensity`, `profile.content_warnings`, `year`, `original_language`, and the certification/`audience` `$or` with `$eq: null`) in one `$vectorSearch`.
- **Verified in feat-031** (`mongodb-atlas-local` 8.0.38, Mac, 2026-12-28): the content pre-filters (`genres` `$and`/`$eq`, `content_flags` `$and`/`$eq`, `directors_normalized` `$in`, and `cast_normalized` `$in`) combined with `runtime`, `exclude_ids`, and `audience`. Step 4 still re-checks every hard limit.
- **Verified on M0 in feat-021** (2026-12-30, the full corpus, 15,274 films, `scripts/measure_vector_search.py`): the audience pre-filter and the content pre-filters work on M0. All 54,000 results (30 descriptions × 3 filter sets × 4 search modes × 150 films) passed the pre-filter when checked by value, as step 4 does.
- **Search mode (feat-021): exact search** (`"exact": true`, no `numCandidates`), so no film that passes the pre-filter is missed. The spec's rule: exact if its p95 is at most 500 ms for all 3 filter sets, else the smallest `numCandidates` with 95% recall. On M0, M0's own timing of the search stage (`explain`) was p50 11–13 ms and p95 23–63 ms for exact, against 17–27 ms for approximate at 3,000; recall of approximate search was 100% at 1,500, 3,000 and 10,000. Revisit when the corpus grows well past 15k films.
- **Also learned in feat-030:** `$vectorSearch` on a missing index returns an empty result, not an error, so the adapter checks the index when a search finds nothing and answers 503; `updateSearchIndex` fails for vector indexes on the local image, so a definition change drops and re-creates the index; pymongo's `timeoutMS` replaces the short server-selection timeout (a down database took 10 s instead of 3 s), so the client bounds stalled reads with `socketTimeoutMS` instead.
- `wait_until_searchable` (exact search with `limit` = the film count) works on M0 above 10,000: it found all 15,274 films in 1.6 s.

### Step 4: Check and rank candidates

Deterministic, in `application`:

- Drop every candidate that breaks P1 (availability re-checked), US3 (`_id` in `exclude_ids`) or P3 (runtime, avoid, intensity, year, language, audience, `genres_required`, `directors`, `cast`, and `content_flags`, re-checked by value, never by an LLM).
- Re-score with the hybrid formula in `domain/ranking.py` ([ADR 0008](decisions/0008-corpus-gate-and-hybrid-ranking.md), decision 3 as amended by feat-022): similarity on a fixed scale, plus quality, era, popularity and effort fit, and `+0.05` per matched `genres_preferred` (`feat-031`).
  - The weights depend on `specificity`. `era_mode: modern_default` fades films older than 20 years (no era credit at 50). `acclaim_preference` blends in the critic score (`critically_acclaimed`), inverts popularity (`hidden_gem`) or adds to its weight (`crowd_pleaser`). The request's `viewing_effort` scores each film's effort by distance.
  - Order: cast co-match count first (when several actors are requested), then the hybrid score, then raw cosine, then id. The scales and weights were tuned with the ranking eval ([spec 22](specs/22-ranking-evals.md), `uv run poe eval-ranking`).
- Keep one film per `collection_id` (films without a collection are never deduped) and pass the top 25 to step 5.
- If fewer than 5 remain, the response will be *Partial*, with the product.md §4 note.

### Step 5: Re-rank and pitch

- The LLM picks up to 5 of the 25 and writes a pitch for each, following P2 and ADR 0001 (≤ 350 chars).
- It sees each candidate's data and profile fields, plus the intent's semantic fields as context.
- Because it only sees valid candidates, the flow stays at 2 LLM calls per query.
- If step 4 left no candidates, this step is skipped: the response is *Partial* with no results (owner, 2026-11-24).

### Step 6: Check the LLM's output

Deterministic:

- Every picked ID is one of the step-4 candidates (no invented titles); no duplicates; exactly `min(5, number of candidates)` picks; pitch length (P2); valid schema.
- On failure, retry once with the error fed back.
- The checks are pure functions in `domain`. The LLM adapter runs them in its output validators, which gives the retry (ADR 0006); `SearchMovies` runs them again on what the adapter returns, as a final guard (owner, 2026-11-24).
- If it still fails (or the LLM is down at this step), return up to 5 step-4 candidates **by hybrid score**, without pitches: the *Results without pitches* state (Q8).
- It is never *Partial* because of the LLM. But if step 4 already left fewer than 5 candidates, the response also carries the *Partial* note.

### Step 7: Respond

- `state` (*Success*, *Partial* or *Results without pitches*) and `notes`: zero or more user-facing notes. These are the pitches note, the *Partial* note, and the "couldn't apply" note listing `unmapped_constraints` (Q18).
- Each result: title, year, runtime, poster URL, services, pitch (when available), TMDB link, and its own `availability_updated_at` (P6).
- At the top level, the catalogue's last availability refresh (P6), so a response with no results still has it (owner, 2026-11-25).
- Also attribution (P5) and a `trace`: stage timings, tokens, estimated cost, and per-stage `retries` (feat-029; spent usage on step-5 failures reaches `trace` via `LanguageModelError`).

### Measured so far

- **Live Cloud Run → Atlas M0 on the full corpus (15,274 films, [feat-021](handoffs/feat-021.md), 2026-12-30, still approximate search at `numCandidates` 3,000):**
  - Warm (`n = 30`, 3 × 10 queries): HTTP p50 **`4.85 s`**, p95 **`8.70 s`**, max `9.11 s`, so the warm p95 **misses the 8 s target** ([product.md §6](product.md#6-scope)). The LLM calls are the cause, not the search: `understand` p50 `1.74 s` / p95 `3.67 s`, `pick_and_pitch` p50 `2.67 s` / p95 `4.49 s`, `retrieve` p50 `73 ms` / p95 `105 ms`, `embed` p50 `32 ms`. Step 5 now always sees 25 candidates (about 8,860 input tokens a search), so the mean cost rose to **`$0.000807`/query** from `$0.000554`. 30/30 HTTP 200, 0 retries. With `n = 30` the p95 is the second-slowest search, so it is noisy.
  - First search after a quiet period (`n = 1`, 15 min after the instance shut down): HTTP **`27.3 s`**, over the roughly 20 s accepted. The container boot took `16.0 s` (`7.2 s` in feat-034), the startup probe `3.6 s` more, the search `6.1 s`.
- **Live Cloud Run (`europe-west1`, `1 vCPU / 1 GiB`, `threads=1`) → Atlas M0 (`AWS eu-west-3`, 300 seeded films) + OpenAI `gpt-6-luna` ([feat-034](handoffs/feat-034.md), 2026-12-18):**
  - Warm (`n = 30`, 3 × 10 diverse queries): HTTP p50 **`4.70 s`**, p95 **`5.68 s`**, max `5.84 s` (`understand` p50 `1.61 s` / p95 `2.16 s`, `embed` p50 `24.5 ms` / p95 `32.9 ms`, `retrieve` p50 `29.3 ms` / p95 `35.0 ms`, `freshness` p50 `7.1 ms`, `check` p50 `0.15 ms`, `pick_and_pitch` p50 `2.70 s` / p95 `3.02 s`); mean cost **`$0.000554`/query** (`0` retries, `30/30` HTTP 200); Cloud Monitoring memory `42.2%–42.6%` of `1 GiB` (`~436 MiB`), CPU `1.4%–2.3%` while serving.
  - Real post-idle cold start (`n = 1`, after 15+ min scale-to-zero): HTTP **`18.15 s`** (`10.19 s` `AUTOSCALING` boot + `/health` startup probe + `7.20 s` first search; `17.22 s` server-side).
- **End to end with real LLM + real embedder + local Atlas (feat-029, Apple M1 Mac, 26 fictional films, 10 diverse queries, 2026-12-14):** HTTP p50 `4.28 s`, p95 `6.58 s` (`understand` p50 `1.59 s` / p95 `3.47 s`, `embed` p50 `16.7 ms` / p95 `20.1 ms`, `retrieve` p50 `19.8 ms` / p95 `104.9 ms`, `pick_and_pitch` p50 `2.60 s` / p95 `3.06 s`); mean cost **`$0.000474`/query** (`0` retries, `10/10` deterministic evals).
- both LLM calls together (feat-011, simpler 40-candidate prompt with TMDB overviews, laptop in Spain): p50 ≈ 5.0 s and p95 ≈ 6.3 s, cost ≈ $0.00067 per query;
- query embedding: ≈ 5 ms warm and in process on the Mac (feat-010). On the Windows laptop, the trace's `embed` stage over 100 requests to the API was p50 83–92 ms and p95 141–149 ms in three runs (feat-028). ONNX Runtime's thread count matters there: a bare call took p50 90 ms with the default thread pool and 30 ms with 4 threads (60 calls each, in rotated rounds). Still small next to the LLM calls;
- `$vectorSearch` on M0: p95 121 ms at limit 40 (feat-009).

## 4. Offline pipeline

- **The corpus gate** (`gate_version: 1`, feat-035; G7 from feat-016 with spike 26's Option B old-film rule, [ADR 0008](decisions/0008-corpus-gate-and-hybrid-ranking.md) as amended) over the flat-rate films of ES, US and BO. A film's age is the run's year minus its release year. It requires:
  - the floor: Bayesian `quality_score` (WR) ≥ 5.0 and at least one genre;
  - the vote rule: TMDB votes ≥ 20 if the film is ≤ 1 year old, ≥ 60 if ≤ 3, ≥ 120 if ≤ 10, otherwise ≥ 200;
  - the old-film rule: a film more than 25 years old with WR below 6.3 needs 1,000 votes, or a critic score of 70 (Metacritic, else the Rotten Tomatoes Tomatometer, from Wikidata), or **star power** of 15: one of its 3 top-billed actors is among the 5 top-billed (`cast_ids`, by TMDB person ID) of 15 stored films;
  - admission data checks: an overview, a poster (Q13), a release year not in the future, `runtime > 0` (TMDB uses 0 for unknown, which would wrongly pass `runtime ≤ max`; `feat-037` changes this), and at least one genre; plus a flat-rate offer in a launch country.
  - `admitted_by` records the first rule that applies: `votes`, `old_popular`, `critic` or `star_power`. Indian-language films follow the same rules (owner, 2026-12-17). The era rule is `feat-036` (it will make the gate version 2).
  - Estimated ≈ 14.9k films on the 2026-11-16 catalogue (spike 26's Option B, without the era rule and the films with runtime 0). **Measured** on 2026-12-29 (local run, [feat-035 handoff](handoffs/feat-035.md)): 14,969 admitted from 52,103 crawled films (votes 14,487, old_popular 174, critic 59, star_power 249); 11.6% of them stream on no curated service.
- **WR constants are pinned:** `C = 6.08` and `m = 50`, computed from the 2026-11-16 catalogue (feat-016). They are recomputed only on purpose, as a gate revision, so `quality_score` and the gate don't drift day to day. So are the gate's thresholds (`domain/admission.py`).
- **Admission over time:** the gate applies at admission only: a stored film that later drops below it stays. A rejected candidate is not remembered; it is screened again the next day.
- **The daily job** (`jobs/daily.py`, feat-035 and feat-021): admission, then the availability refresh, then enrichment. Each step runs even when an earlier one failed, and the job exits non-zero unless all three completed. Admission's steps:
  1. crawl `/discover/movie` per launch country and release window, splitting a window until it holds fewer than 10,000 results (TMDB serves 500 pages of 20);
  2. write today's TMDB votes, popularity and WR onto the stored films the crawl lists (no extra calls);
  3. screen the candidates on the crawl row (data, floor, vote rule, the old-film rule's 1,000 votes); old films left open get their critic score from Wikidata;
  4. fetch the bundle of each film admitted so far, apply the data checks, and insert it (insert-only, never a replace, without a profile);
  5. star power: read the cast counts once (so the result never depends on order), fetch the bundles of the old films still open, and insert those that reach 15;
  6. critic fields for films never checked, and for every stored film when the last completed `critic_refresh` run started 30 or more days ago (its own run record).
  - A run fails, and the job exits non-zero, on a rejected key (on the crawl, before any write; on a bundle call, at once), when a whole batch of 20 or more bundle calls fails ("TMDB looks down"), when more than 1% of crawl pages or of bundle calls still fail after retries, when a crawl window is lost (its first page failed), or when a Wikidata batch fails. Admitted films stay; a film whose call failed stays a candidate. A failed execution is retried once by Cloud Run, which repeats the crawl and the whole refresh.
  - `star_power_checked` counts the old films whose star power was computed; a film failing both a data check and the floor counts as `data` (checked first), so the rejection reasons don't compare one to one with spike 26.
- **Inputs:**
  - TMDB metadata, keywords (drop `*stinger`), credits, certifications (US and ES), collection;
  - Wikidata critic score and awards (CC0, internal only).
  - **No IMDb data and no reviews** (Q15).
- **Metadata freshness:**
  - TMDB `popularity`, `vote_*` and `quality_score` are refreshed daily from the crawl, at no extra calls (feat-035), for the stored films the crawl lists.
  - Other metadata is fetched at admission (`metadata_fetched_at`) and fetched again on purpose: a new schema field, or TMDB's storage terms. TMDB's terms allow caching its data for at most 6 months, so all stored metadata is re-fetched at least every 6 months (spike 08 Q1).
  - `feat-038` owns the re-fetch: recent films (whose keywords and certifications fill in after release), plus a rolling re-fetch so no film is older than 6 months (the 300 seeded films are due by 2027-06-18). When a re-fetch changes the profile inputs, `source_hash` triggers re-enrichment.
  - Critic scores are re-read from Wikidata every 30 days (feat-035).
- **Profile quality drives recommendation quality.** The profile design feature anchors the vocabulary definitions (`viewing_effort` came out nearly binary in feat-016), writes the enrichment prompt, and adds a profile-quality eval on an owner-rated sample.
- **Enrichment** (feat-021, `application/enrich_films.py`; owner decisions, 2026-12-29): normal OpenAI calls to `gpt-6-luna` through the `MovieProfiler` port, not the Batch API. Every stored film is profiled, including the ones on no curated service, so a film that moves to a curated service is searchable at once. The first full pass (2026-12-30) measured $0.0000994 a film with `p1`: **$1.52 for the 15,274 films**, about $0.003 a day for the new films.
  1. Read every film's profile inputs and provenance, and decide what each needs (`domain/enrichment.py`): a profile and a vector, a vector only (from the stored profile, no LLM call), or nothing.
  2. Order the work by `tmdb_popularity` descending, then `_id`, so a run cut short has done the films most likely to be shown.
  3. In chunks of 100: profile the films with up to 8 calls at a time, embed the chunk's profile texts in one call on a worker thread, and write the chunk in one bulk write (`$set` of the profile, vector and provenance; never a replace). A crash loses at most one chunk's spend.
  - **The spending limit:** each run stops starting calls once its estimated cost (tokens × the price table in `infra/llm.py`) reaches `max_cost_usd`, $0.10 by default (about 1,000 films); the rest are counted in `left_for_next_run` and come first next time. Calls already in flight finish, so a run can go a little over (by $0.0008 with 8 in flight in the local trial). The job refuses to start when the configured model has no row in the price table, because the estimate would be 0 and the limit would never stop it. So a deployed prompt change re-profiles the corpus over about 16 days rather than at once. A manual run (`uv run poe enrich --max-cost …`) raises it.
  - **Failures:** the OpenAI client retries `429` and `5xx` answers (5 times in the job). A film whose call still fails keeps no profile and no vector and is tried again next run. The run fails when more than 1% of attempted films, and more than 5 films, failed (the floor keeps one stubborn film from failing every daily run of about 25; owner, 2026-12-30), and stops at once on a rejected key or a used-up quota, or when 20 calls in a row fail ("OpenAI looks down").
- **Idempotency:**
  - each movie stores a `source_hash` of the inputs used to build its profile, plus `prompt_version`, `model` and `embedding_model`;
  - a film is profiled again only when it has no profile or one of the first three changed, and gets a new vector only when it was profiled or `embedding_model` changed; availability, votes, popularity and critic fields never trigger it;
  - every job run is recorded in `ingestion_runs` (counts, duration, errors; §5).
- **Refresh and retention (Q17):**
  - Keep films that leave streaming (`streamable: []`, `unstreamable_since` set). No eviction job in the MVP.
  - **Availability refresh (feat-020, owner 2026-12-28):** every stored film gets one `/movie/{id}/watch/providers` call a day (it answers for all countries), not an inference from the `/discover` crawl. So a `/discover` miss (2 of 325 sampled leavers in feat-017) can't hide a film, and no guard against a broken crawl is needed.
    - A 404 means the film streams nowhere. A call that still fails after retries (or returns an answer of the wrong shape) leaves the film's last known availability and date. Every batch is still refreshed; the run fails at the end when more than 1% of films failed. It stops early only on a rejected key or when every call of a batch failed (TMDB looks down).
    - The response's freshness date is the start of the last completed refresh. Before any refresh completes, it is the newest film date if no refresh ever ran (a seeded catalogue), else the oldest one, so a failed first run never advances it.
    - `unstreamable_since` keeps its earliest date while the film stays unstreamable and clears when it returns.
    - Measured on 300 films (Windows, local Atlas, 2026-12-28): 16.1 s at ≈ 18.6 calls/s, so ≈ 15 min for the ≈ 16.3k films of the feat-026 gate (16,267 with Option B, [spike 26 summary](spikes/26-quality-and-notability-signals.md#summary-and-proposed-changes-owner-review); estimate). Since the 2026-11-30 refresh, 119 of 300 changed, 7 left every service and 1 returned.
  - **Churn (feat-017, one 5.3-day window):** G7 films leave all launch countries at ≈ 6 a day and are admitted at ≈ 24.5 a day, mostly older films entering a service. Storage grows with admissions (≈ +63 MiB a year, extrapolated), about 4× faster than films leave, so the gate, not eviction, is the main storage lever. Detail: spike 16 Q1.

## 5. Data model (MongoDB, v1)

```jsonc
// movies (_id = TMDB id)
{
  "_id": 603, "title": "The Matrix", "original_title": "The Matrix", "original_language": "en",
  "year": 1999, "runtime": 136, "genres": ["Action", "Science Fiction"],
  "keywords": ["simulated reality"], "content_flags": [], "overview": "…", "tagline": "…",
  "credits": {"directors": ["…"], "cast": ["… top 5"]},
  "directors_normalized": ["…"], "cast_normalized": ["…"], // indexed lowercased, accent-stripped (feat-031)
  "collection_id": 2344, "certification_us": "R", "certification_es": "18",   // null when none (Q16)
  "poster_path": "/abc123.jpg",                       // URL built at display time
  "cast_ids": [6384, 2975, 530, 1331, 9374],         // TMDB person IDs of the top 5 (feat-035)
  "tmdb_vote_average": 8.2, "tmdb_vote_count": 27000, "tmdb_popularity": 31.4,
  "quality_score": 8.1,                               // Bayesian WR from TMDB votes (refreshed daily)
  "critic_score": 73, "critic_source": "metacritic",  // Wikidata, internal only (Q15); or "rotten_tomatoes"
  "awards_count": 4,                                  // null when Wikidata has no item for the film
  "critic_checked_at": "…",                           // last Wikidata lookup (every 30 days)
  "streamable": ["ES:8", "US:8"],                     // "country:provider", flat-rate only (P1)
  "availability_updated_at": "2026-11-16T03:00:00Z",
  "unstreamable_since": null,                         // set when streamable empties (Q17)
  "admitted_at": "…", "admitted_by": "votes",         // votes | old_popular | critic | star_power
  "gate_version": 1,                                  // the seeded films have none of these three
  "metadata_fetched_at": "…",                         // when the TMDB bundle was fetched (feat-038)
  // Admission stores a film without the fields below; feat-021 adds them. The vector index
  // skips a document without `embedding`, so search never returns an unprofiled film.
  "profile": {
    "tone": ["dark", "tense"], "pacing": "fast", "intensity": 4,
    "viewing_effort": "engaging", "ending_feel": "tense_cathartic", "humor_style": "none",
    "content_warnings": ["violence"], "themes": ["identity", "control"],
    "summary": "… how it feels to watch, ≤ 400 chars"
  },
  "embedding": [/* 384 floats */], "embedding_model": "BAAI/bge-small-en-v1.5",
  "prompt_version": "p1", "model": "gpt-6-luna", "source_hash": "…", "updated_at": "…"
}
// ingestion_runs (feat-020; index {kind, status, started_at})
{
  "_id": ObjectId("…"), "kind": "availability_refresh", "status": "completed", // running | completed | failed
  "started_at": "…", "finished_at": "…", "tmdb_calls": 300,
  "counts": {"stored": 300, "refreshed": 300, "changed": 119, "left_everywhere": 7, "returned": 1,
             "not_found": 0, "errors": 0},
  "streamable_per_service": {"ES:8": 27, "US:9": 66}, // every curated service
  "failure_reason": null
}
// Each kind has its own counts (feat-035). "admission": crawled, crawl_pages_failed,
// stored_before, signals_refreshed, candidates, admitted {votes, old_popular, critic,
// star_power}, rejected {floor, votes, old_film, data, no_flat_rate}, errors,
// star_power_checked, not_on_curated_service, critic_checked, critic_errors; its record also
// has "wikidata_queries". "critic_refresh" (monthly): stored, checked, with_score, errors.
// "enrichment" (feat-021): stored, needed_profile, needed_vector_only, profiled, embedded,
// errors, left_for_next_run, max_cost_usd, input_tokens, output_tokens, cost_usd (estimated
// from the price table, not billed), retries.
// also: eval_runs. The curated services are a code constant (domain/providers.py), not a
// collection (owner, 2026-12-28).
```

- `streamable` is flattened to strings so the pre-filter stays a simple indexed field.
- Filter paths declared in the vector index: `_id` (for `exclude_ids`), `streamable`, `runtime`, `year`, `original_language`, `certification_us`, `certification_es`, `profile.intensity`, `profile.content_warnings`, `genres`, `content_flags`, `directors_normalized`, `cast_normalized`. Every path used in the filter must be declared, or Atlas raises `OperationFailure` (spike 09).
- **No `review_snippets`** (Q15).
- **No `evidence` field:** profiles keep the 9 v1 fields above (owner decision, `feat-019`).

## 6. Cross-cutting

- **Configuration and secrets:** `pydantic-settings` reads environment variables (`.env` locally, never committed; `.env.example` lists them). Like `IOptions<T>` bound from configuration.
- **Errors:**
  - Domain exceptions (e.g. `PromptValidationError`) map to the response states.
  - API: 422 for invalid input, 503 for *Service unavailable*. MCP: a tool error with the same message.
  - No made-up results when the LLM or the database is down.
- **Observability:** the per-response `trace` and the `ingestion_runs` records; which metrics are reported, and how, is in `docs/metrics.md`.
- **Evals (`evals/`, owner-approved, protected by the PR gate):**
  - deterministic evals run in CI at 100%: P1, P3 on the constraints as applied, P4, pitch length, real catalogue IDs, output schema;
  - quality evals:
    - constraint extraction (P3): golden queries with expected filters, including non-English input;
    - ranking relevance (feat-022): 34 requests, the step-4 top 25 labelled by a `gpt-6-luna` judge (median of 3 votes, trusted when it agrees with itself on fit for at least 80% of films), plus the owner's check of the final top 5; it tunes the hybrid weights (ADR 0008);
    - profile quality on an owner-rated sample;
    - pitch quality judged by an LLM calibrated against owner labels (`feat-039`, Proposed).
  - The LLM judge disagreed with itself on 26% of items in feat-016, so judge-based differences under about 0.1 are not evidence.
- **Tests:**
  - unit tests on `domain` and `application` with fake ports;
  - integration tests on `infra` against the `mongodb-atlas-local` container, marked `integration`;
  - acceptance tests per spec.
- **Hosting:** MVP API on **Google Cloud Run** (`europe-west1`, `1 vCPU / 1 GiB`, scale-to-zero `--min-instances=0`, `--max-instances=2`, `--concurrency=10`, `--cpu-boost`; estimated inside the free tier in [spike 33](spikes/33-deployment-hosting.md#2-what-does-it-cost-per-month), noting `europe-west1` egress is billed from byte 0 — a few cents at 10k searches — and deployed in `feat-034`).
  - The in-process embedder (`BAAI/bge-small-en-v1.5`, `+67.4 MB` unpacked cache) is baked into a multi-stage `linux/amd64` image (`203.1 MB` compressed in Artifact Registry, measured in [feat-034](handoffs/feat-034.md); down from `221.3 MB` single-stage in [spike 33](spikes/33-deployment-hosting.md#1a-image-sizes-and-local-container-baseline-measured)). On Cloud Run Gen1 (`x86_64`), measured *idle* `VmRSS` after loading the model is ≈ 370–375 MiB ([spike 33, Memory and CPU](spikes/33-deployment-hosting.md#1b-google-cloud-run-europe-west1--tried-measured)), and Cloud Monitoring memory utilization while serving 30 searches stayed at `42.2%–42.6%` of `1 GiB` (`~436 MiB`, [feat-034](handoffs/feat-034.md)); `WATCH_TONIGHT_EMBEDDING_THREADS=1` is an optional minor tail-latency trim on `1 vCPU`.
  - [Spike 33](spikes/33-deployment-hosting.md#summary-and-proposed-changes-owner-review) (`feat-033`) deployed the API to Google Cloud Run only; Cloudflare Containers (`$5/mo` Workers Paid plan) and Azure Container Apps were not tried (owner decision, 2026-12-17/18).
  - **Daily job (feat-020, feat-035, feat-021):** Cloud Run Job `watch-tonight-refresh` (same image, `python -m watch_tonight.jobs.daily --allow-remote`: admission, the availability refresh, then enrichment; 1 vCPU / 1 GiB since feat-021, because enrichment loads the embedder; 60 min timeout, 1 retry; secrets `TMDB_API_KEY`, the database URI and, since feat-021, `OPENAI_API_KEY`), deployed by `deploy.yml` and started daily at 04:00 Europe/Madrid by Cloud Scheduler; a failed execution emails the owner through a Cloud Monitoring alert ([deployment runbook](deployment.md#7-daily-availability-refresh-job-feat-020)). It keeps its feat-020 name, so the schedule and the alert didn't change. A retried execution can spend another day's enrichment limit ($0.10).
  - Planned for later slices (documented only in [spike 33, Q5](spikes/33-deployment-hosting.md#5-where-will-the-daily-job-the-ui-and-the-mcp-server-run)): React UI on Cloudflare Pages Free (`feat-023`), and MCP server inside the same Cloud Run container (`feat-024`).
- **Cost:** OpenAI usage only (Q6): ≈ $0.67 per 1,000 queries; enrichment $1.52 once for the corpus (measured, feat-021; and again for each new prompt version), then ≈ $0.003 a day, at most $0.10 a run (feat-021); capped by the prepaid balance. No rate limiting or spend cap on the online searches: the owner sets usage limits on the OpenAI platform (owner, 2026-12-15). Everything else is free tier. Images are linked from TMDB, never stored.

## 7. Questions

### Open

| # | Question | Answered by | Changes |
|---|---|---|---|
| Q7 | p95 latency target: **set by the owner on 2026-12-28** ([product.md §6](product.md#6-scope)): warm p95 under 8 s, and a first search after a quiet period of about 20 s accepted (scale to zero, $0). Measured locally in feat-029 (HTTP p50 `4.28 s`, p95 `6.58 s`) and on live Cloud Run in [feat-034](handoffs/feat-034.md) (300 films, `n = 30` warm: HTTP p50 **`4.70 s`**, p95 **`5.68 s`**, max `5.84 s`; `n = 1` real post-idle cold start: **`18.15 s`**). **On the full corpus in [feat-021](handoffs/feat-021.md)** (15,274 films, 2026-12-30): the search on M0 at K = 150 takes p95 ≤ 63 ms by M0's own timing, but the deployed warm HTTP p95 was **`8.70 s`**, over the 8 s target, because the two LLM calls got slower (step 5 now always sees 25 candidates); one search after a quiet period took **`27.3 s`** (a 16 s container boot). Still open: re-measure after the exact-search deploy and decide whether the LLM steps need trimming. | feat-029 (done, local), feat-034 (done, Cloud Run 300 films), feat-021 (done, full M0 corpus) | Number of LLM calls, K, caching, warm target vs. cold-start policy |
| Q12 | How often new films are admitted, and the churn rate. Plan: the daily `/discover` crawl admits films that pass the corpus gate (G7 until feat-035). **Measured in feat-017** over one 5.3-day window: ≈ 24.5 G7 admissions and ≈ 6 departures a day, and ≈ 31 G7 films a day lost flat-rate in at least one launch country, so the crawl, availability refresh and admission stay daily (spike 16 Q1). Still open: the rates over months, from `ingestion_runs` (departures since feat-020, `left_everywhere`; admissions by rule since feat-035, `counts.admitted`), and the re-fetch cadence (feat-038). | feat-017 (done), feat-020 (refresh, done), feat-035 (admission, done), feat-038 (re-fetch) | Job schedule, cost |

### Decided (owner and spikes, 2026-11-13 to 2026-11-16)

| # | Question | Decision | Recorded in |
|---|---|---|---|
| Q1 | TMDB terms | Free licence for non-commercial apps. Stored metadata is re-fetched at least every 6 months (section 1.C); raw TMDB data is never redistributed or committed. Don't persist reviews (Q15). Don't train models on TMDB data. Attribution: the TMDB logo and the notice in P5, plus "Streaming availability by JustWatch". | docs/spikes/08-tmdb-and-providers.md Q1–Q2 |
| Q2 | TMDB rate limits and coverage; is BO usable? | 25 req/s measured with 0 `429`s; ≈ 14 min for 20k bundle calls. **BO is usable** (62% of the Popular 500 are on flat-rate). G7 coverage: ES 9,952, US 11,961, BO 6,835 films. | spike 08 Q3–Q5, spike 16 §5 Q1 |
| Q3 | Atlas free tier and pre-filters | The 14.5k-film corpus fits M0 at ≈ 20% (384-d). Up to 3 vector indexes, and we need 1. The **5 tested filters** (`streamable`, `runtime`, `_id` `$nin` on 5,000 IDs, `profile.intensity`, `profile.content_warnings`) combine in one `$vectorSearch`. feat-030 verified all of them together with the v1 additions and the audience rule on `mongodb-atlas-local` (§3 step 3), and feat-021 on M0 with the full corpus. **Measured in feat-021:** 15,274 profiled and embedded films take 106.7 MiB of data plus 1.4 MiB of indexes, 21.1% of M0's 512 MB (the vector index is not in that count). | spike 09 Q1–Q2, feat-030, feat-021 |
| Q4 | Does `mongodb-atlas-local` run `$vectorSearch` on both machines? | **Yes on Windows** (feat-030, 2026-11-25: 8.0.38 via testcontainers and compose, 7 integration cases green) and on the Mac (feat-009). In-place `updateSearchIndex` of a vector index fails locally, so the code drops and re-creates. Still unverified on M0: feat-021 didn't change the index definition, so it didn't need it. | feat-009, feat-030 |
| Q5 | Embedding model and runtime; hosting | `fastembed` `BAAI/bge-small-en-v1.5` (384-d) in-process: p50 5 ms, 279 MB RSS, +212 MB image (Mac). Through the API on the Windows laptop: p50 83–92 ms, 235 MiB (feat-028). Hosting on Cloud Run or ACA (free). | ADR 0007, spike 10, feat-028 |
| Q6 | Runtime LLM: provider, model, cost, data use, framework, fallback | **OpenAI only, `gpt-6-luna`**, online and for enrichment (normal calls, not the Batch API; owner, 2026-12-29, feat-021). The owner approved a small usage-based spend, capped by the prepaid balance. **No Gemini.** No second provider as fallback; an outage maps to *Service unavailable* / *Results without pitches* (Q8). Framework: Pydantic AI. | ADR 0006, spike 11 |
| Q8 | What to return when the LLM fails | The understanding call fails → *Service unavailable*. The re-rank call fails or its output stays invalid after a retry → the valid results without pitches. | product.md §4, query steps 2 and 6 |
| Q9 | Non-English input | Any input language. UI, titles and pitches are in English, and the UI says so. The LLM writes the intent in English. | product.md §2, query step 2 |
| Q10 | Frontend framework | React. Tooling is decided in the UI slice. | §1 |
| Q11 | How "avoid", intensity and the other constraints are checked | The LLM translates the free text into a `QueryIntent` over a closed vocabulary that mirrors the profile and movie fields. The data layer applies the filters as Atlas pre-filters, and step 4 re-checks them deterministically. | ADR 0005, spike 16 §5 Q3 |
| Q13 | Movies without a TMDB poster | Left out at admission. None of the 980 films sampled in feat-008 (Popular 500 plus 480 deep flat-rate) lacked one. | spike 08 Q6, §4 |
| Q14 | Minors | General-audience app for adults, OpenAI only. The UI shows the age note and the privacy note (product.md §2). | product.md §2, spike 11 §Q2 |
| Q15 | External data for quality and enrichment | **No IMDb data** (its licence bars building a database; it adds ≈ 2%). **No TMDB reviews** in enrichment (no gain, +35% tokens). Quality comes from TMDB WR. `critic_score` and `awards_count` come from Wikidata (CC0), internal only. | ADR 0008, spike 16 §5 Q2 |
| Q16 | `audience` filter when a film has no certification | US certification, else ES, else the profile:<br>- kids: US G/PG, else ES `A`/`Ai`/`7`/`7i`, else `intensity ≤ 2` and none of violence, gore, sexual_content, nudity, sexual_violence, horror_scares, drug_use, strong_language, self_harm, child_harm, animal_harm;<br>- teens: US ≤ PG-13, else ES up to `12`, else `intensity ≤ 3` and none of sexual_content, nudity, sexual_violence, gore.<br>Certifications are the first non-empty, non-`NR` value in TMDB `release_dates`. | product.md P3, ADR 0005, spike 16 §5 Q3 |
| Q18 | Constraints the closed vocabulary can't express (e.g. "no spiders") | They are not applied, and the response says so with a short note, e.g. *"We couldn't apply: no spiders"*. Results are still returned. (Owner, 2026-11-16.) | §3 steps 2 and 7, ADR 0005 |
| Q17 | Movies that leave streaming | Keep them (`streamable: []`). No eviction job in the MVP. `unstreamable_since` allows adding eviction if storage passes ≈ 60% of M0. | spike 16 §5 Q1, §4 |
