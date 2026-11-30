# Handoff: `feat-028` — Walking skeleton, part 3: real embedder

- **Type:** `feature` · spec [docs/specs/28-real-embedder.md](../specs/28-real-embedder.md) (approved 2026-11-30)
- **Date:** 2026-11-30
- **Machine · Tool:** Windows · Claude Code
- **Stop-gate blocks:** `0`
- **Reviewer (rounds / findings):** `2 (8 + 1)`. Round 1 found 3 medium and 5 low issues:
  - medium: `poe check` imported `fastembed`; doc numbers that didn't trace to the raw outputs; the seed evidence was missing;
  - low: labels, MB vs MiB, the guard's advice, the tests' model folder, and the vector-less films question (left for the owner).
  
  Round 2 confirmed every fix and found 1 low (an ADR line overstated what the startup time is made of), fixed after it.
- **Escaped / owner fixes:** `0`

## Summary & Outcome
- **What works:**
  - The Atlas-backed app (`poe serve-atlas`) and the seed now use the real embedder: `fastembed` `BAAI/bge-small-en-v1.5`, 384-d, in process.
  - A mood finds films by meaning end to end, on the in-memory catalogue and on local Atlas.
  - The 300 seeded films carry real vectors and `embedding_model = BAAI/bge-small-en-v1.5`.
  - The LLM is still part 1's fake.
- **All 5 acceptance tests of the spec pass** (6 cases):
  - a mood ranks its film first (in memory and on Atlas);
  - queries get no instruction prefix;
  - films embed spike 16's template;
  - the seed stores real vectors;
  - the app refuses mixed vectors.
- **The checkpoint review's open question (Part D) is answered: `query_embed` adds no BGE instruction.** In `fastembed` 0.9.1, `OnnxTextEmbedding` doesn't override `TextEmbeddingBase.query_embed`, which just calls `embed()`. Spikes 11 and 16 therefore measured queries without the instruction. The adapter calls `embed()` for both sides; a test pins it and also watches `fastembed`'s `query_embed`. ADR 0007's wording is corrected.
- **Code:**
  - `infra/embedder.py`: `FastEmbedEmbedder`.
    - It loads and warms the model on creation, importing `fastembed` only then: the import took 3.6–4.9 s on this laptop.
    - `embed_query` runs on a worker thread (`asyncio.to_thread`), one model call at a time (a lock).
    - `embed_documents` works in batches of 64.
  - `domain/movie.py`: `profile_text(profile)`, spike 16's template, unchanged.
  - `infra/mongodb.py`: `MongoCatalogue.embedding_models()`.
  - `infra/settings.py`: `WATCH_TONIGHT_EMBEDDING_CACHE_DIR`, default `.cache/fastembed` (gitignored).
  - `api/app.py`: an optional `lifespan`.
  - `scripts/serve_atlas.py`: a uvicorn app factory (`--factory`) whose lifespan refuses to start on mixed embedding models.
  - `scripts/seed_skeleton.py`: `build_movies` embeds `profile_text` and prints the rate.
  - `scripts/measure_embedder.py`: `poe measure-embedder`.
  - CI caches the model folder in the `integration` job.
- **Dependency:** `fastembed` 0.9.1, which brings `onnxruntime` 1.32, `numpy` 2.5, `tokenizers`, `huggingface-hub` and their dependencies (ADR 0007).
- **Owner decisions (2026-11-30):** no query prefix; model tests are `integration`; `serve-atlas` refuses to start on mixed models; the full set of Windows measurements.
- **To confirm (owner):** the mixed-vector guard ignores films that have no vector (`embedding: []`), whatever their `embedding_model`. Such films are never searched, so they can't mix, and feat-020's jobs will create them. The spec says "another model, or missing" without covering this case, and the acceptance test pins it (`no_vector` in `test_atlas_app_refuses_to_start_with_another_embedding_model`).

## Measurements (Windows laptop, 2026-11-30)
- **Machine:** 13th Gen Intel Core i7-1365U, 12 logical CPUs, mains power, Balanced power plan, Python 3.13.18, `fastembed` 0.9.1, `onnxruntime` 1.32.0.
- **Script:** `uv run poe measure-embedder`. Run 3 is the committed script; its full output is below.
- **Runs 1 and 2** used earlier versions of the script, so read their columns with these differences:
  - their `import_s` timed importing the adapter module (`fastembed` plus settings), not `import fastembed` alone;
  - their `memory_mb_*` values are MiB;
  - run 1's `downloaded_mb` (191.5) counted Hugging Face's symlinks, so it counted the model three times;
  - run 2's thread comparison was one pass in a fixed order.

| What | Run 1 | Run 2 | Run 3 |
|---|---|---|---|
| Cold start, model cached (5 fresh processes, median) | adapter import 5.86 s, load 0.94 s, first embedding 54 ms, process 10.96 s | adapter import 4.51 s, load 1.40 s, first 93 ms, process 9.17 s | `import fastembed` 4.42 s (3.82–4.88), load 0.89 s (0.64–1.30), first 42 ms, process 9.66 s (8.50–13.18) |
| First-ever download (one process) | load with download 10.35 s | 8.58 s, 64.1 MiB | 8.74 s, 67.2 MB (64.1 MiB) |
| Warm `embed_query`, in process (200 calls) | p50 65.6, p95 102.7 ms | p50 110.8, p95 167.3 ms | p50 62.7, p95 96.8 ms |
| Bare model call: default threads vs 4 threads (p50) | not measured | 93.7 vs 30.9 ms (60 calls each, one pass) | 89.8 vs 29.8 ms (3 rotated rounds of 20) |
| `serve-atlas` start → ready | 11.8 s | 9.77 s | 13.68 s |
| Memory after warm-up → after 100 requests (MiB) | 235.0 → 237.4 | 236.0 → 238.5 | 234.9 → 237.6 |
| First request: HTTP, `embed` stage | 702 ms, 97 ms | 384 ms, 135 ms | 444 ms, 104 ms |
| Trace `embed` stage, 100 requests (p50 / p95) | 82.9 / 146.6 ms | 86.0 / 148.7 ms | 92.0 / 141.0 ms |
| HTTP total, 100 requests, fake LLM (p50 / p95) | 217 / 343 ms | 216 / 373 ms | 242 / 408 ms |

- **Seed** (`poe seed`, 300 films): the model loaded in 0.76 s, and embedding the 300 profiles took 16.79 s, **17.9 films/s**. Spike 16 measured 14 per second on this laptop.
- **What this says:**
  - On this laptop, a warm query embedding costs tens of milliseconds, not spike 10's 5 ms on the Mac. Through the API, the `embed` stage was p50 83–92 ms in three runs. That is still under 2% of the LLM time measured in feat-011 (p50 ≈ 5 s).
  - ONNX Runtime's default thread pool is about 3× slower than 4 threads on this CPU, which has 2 fast and 8 efficient cores. The right setting depends on the deployment host, so it's in `docs/backlog.md` **Proposed**, not in this feature.
  - The API process holds about 235 MiB, well under 512 MB. That's a bare process, not a container.
  - Startup takes 10–14 s on this laptop. In fresh processes, `import fastembed` is 3.6–4.9 s and the model load 0.6–1.6 s; the rest (interpreter start, other imports) wasn't broken down.
  - The first request's extra time (384–702 ms over HTTP, with a normal `embed` stage) is not the embedder: the warm-up works.
- **Real data, by eye** (the 300 films, ES with all 8 services, identical in all three runs):
  - romantic comedy: 5 of 5 fit;
  - crime thriller: 5 of 5 fit;
  - "cozy animated family adventure": 3 of 5 are animated (*My Oni Girl*, *Craig Before the Creek*, *Planes: Fire & Rescue*). The first result, *Miracle on 34th Street* (1994), and *Ramona and Beezus* are gentle live-action family films. Sensible, but "animated" isn't a hard limit today. That is feat-031's content limits, and the 300-film pool is small.

## Notes for later features
- **feat-029 (real LLM):** `serve_atlas.create` is the composition root. Swap `EchoLanguageModel` there, and keep the lifespan guard.
- **feat-020 / feat-021 (embed job, full corpus):**
  - reuse `profile_text` and `FastEmbedEmbedder.embed_documents`;
  - the `embedding_models()` check is ready for a migration guard;
  - the seed's films per second gives a rough estimate: 14.5k films ≈ 13–14 min here.
- **feat-025 (deploy):**
  - bake the model into the image (`WATCH_TONIGHT_EMBEDDING_CACHE_DIR`);
  - measure cold start, memory under load and ONNX threads on the host (Proposed item).
- **Windows:** `docker` may point at a context whose pipe doesn't exist (`$env:DOCKER_CONTEXT = 'default'`), and uvicorn colours its log lines unless given `--no-use-colors`. Both are recorded in `docs/conventions.md` and the script.

## Verification Evidence
```text
$ uv run poe check   (2026-11-30 13:17 CET, Windows)
Poe => ruff check src tests scripts evals
All checks passed!
Poe => ruff format --check src tests scripts evals
47 files already formatted
Poe => pyright
0 errors, 0 warnings, 0 informations
Poe => lint-imports
Domain layer is independent KEPT
Application layer depends only on domain KEPT
Contracts: 2 kept, 0 broken.
Poe => pytest -m 'not integration'
117 passed, 12 deselected in 7.99s

$ uv run pytest tests/acceptance/test_real_embedder.py -rA   (Docker via testcontainers, model cached)
PASSED tests/acceptance/test_real_embedder.py::test_mood_query_ranks_matching_film_first[memory]
PASSED tests/acceptance/test_real_embedder.py::test_mood_query_ranks_matching_film_first[atlas]
PASSED tests/acceptance/test_real_embedder.py::test_query_vector_has_no_instruction_prefix
PASSED tests/acceptance/test_real_embedder.py::test_profile_text_matches_spike_16_template
PASSED tests/acceptance/test_real_embedder.py::test_seed_stores_real_vector_and_model_name
PASSED tests/acceptance/test_real_embedder.py::test_atlas_app_refuses_to_start_with_another_embedding_model
6 passed in 21.72s

$ uv run poe test-all   (after review round 1)
129 passed in 159.51s (0:02:39)

$ uv run python -X importtime -c "import watch_tonight.infra.embedder" 2>&1 | Select-String fastembed   (after round 1)
(no lines: the adapter module no longer imports fastembed)

$ $env:DOCKER_CONTEXT = 'default'; uv run poe db-up; uv run poe seed
Model: BAAI/bge-small-en-v1.5, loaded in 0.76 s
Profiles: 300 (spike 16, variant base)
TMDB bundles: 300 of 300
Embedded 300 profiles in 16.79 s (17.9 films/s)
Stored: 300 upserted; 300 in 'movies'; 300 searchable
Sample: {'_id': 170, 'title': '28 Days Later', 'year': 2002, 'certification_us': 'R', 'certification_es': '18', 'streamable': ['ES:2241', 'ES:149', 'BO:1899'], 'availability_updated_at': datetime.datetime(2026, 11, 30, 11, 30, 54, 412000, tzinfo=FixedOffset(datetime.timedelta(0), 'UTC')), 'embedding_model': 'BAAI/bge-small-en-v1.5'}

$ fastembed 0.9.1 source check (throwaway env, 2026-11-30)
OnnxTextEmbedding: no override   (of query_embed)
TextEmbeddingBase.query_embed: yield from self.embed([query]) / self.embed(query)
BAAI/bge-small-en-v1.5 → Qdrant/bge-small-en-v1.5-onnx-Q, model_optimized.onnx, 0.067 GB,
  "Prefixes for queries/documents: not so necessary"

$ uv run python scripts/measure_embedder.py   (run 3, 2026-11-30 12:10 UTC)
{
  "machine": {"platform": "Windows-11-10.0.26300-SP0", "cpu": "13th Gen Intel(R) Core(TM) i7-1365U",
              "logical_cpus": 12, "python": "3.13.18", "fastembed": "0.9.1", "onnxruntime": "1.32.0"},
  "cold_start_cached_model": {
    "runs": [
      {"import_fastembed_s": 3.82,  "load_s": 1.301, "first_embed_s": 0.067, "process_total_s": 8.5},
      {"import_fastembed_s": 4.423, "load_s": 0.887, "first_embed_s": 0.068, "process_total_s": 13.179},
      {"import_fastembed_s": 4.653, "load_s": 0.888, "first_embed_s": 0.04,  "process_total_s": 10.168},
      {"import_fastembed_s": 4.875, "load_s": 0.729, "first_embed_s": 0.042, "process_total_s": 9.658},
      {"import_fastembed_s": 4.393, "load_s": 0.641, "first_embed_s": 0.028, "process_total_s": 9.402}],
    "median": {"import_fastembed_s": 4.423, "load_s": 0.887, "first_embed_s": 0.042, "process_total_s": 9.658}},
  "first_ever_download": {"import_fastembed_s": 3.571, "load_s": 8.737, "first_embed_s": 0.064,
                          "process_total_s": 16.528, "downloaded_mb": 67.2, "downloaded_mib": 64.1},
  "warm_in_process": {
    "embed_query":     {"n": 200, "p50_ms": 62.71, "p95_ms": 96.81, "min_ms": 35.33, "max_ms": 158.07},
    "bare_model_call": {"n": 200, "p50_ms": 62.11, "p95_ms": 90.79, "min_ms": 37.85, "max_ms": 181.05}},
  "onnx_threads_bare_call": {
    "threads=default": {"n": 60, "p50_ms": 89.83, "p95_ms": 179.2,  "min_ms": 49.49, "max_ms": 202.07},
    "threads=2":       {"n": 60, "p50_ms": 47.07, "p95_ms": 120.95, "min_ms": 29.39, "max_ms": 177.32},
    "threads=4":       {"n": 60, "p50_ms": 29.78, "p95_ms": 89.0,   "min_ms": 17.81, "max_ms": 102.47},
    "threads=6":       {"n": 60, "p50_ms": 48.83, "p95_ms": 89.98,  "min_ms": 23.32, "max_ms": 118.86}},
  "end_to_end_serve_atlas": {
    "catalogue": {"films": 300, "embedding_models": ["BAAI/bge-small-en-v1.5"]},
    "startup_s": 13.68, "memory_mib_after_warm_up": 234.9,
    "first_request": {"http_ms": 443.68, "embed_stage_ms": 103.84},
    "trace_embed_stage": {"n": 100, "p50_ms": 92.01, "p95_ms": 140.99, "min_ms": 48.41, "max_ms": 248.64},
    "http_total":        {"n": 100, "p50_ms": 242.43, "p95_ms": 408.05, "min_ms": 134.75, "max_ms": 545.52},
    "memory_mib_after_requests": 237.6,
    "top5_for_3_moods": {
      "A light, funny romantic comedy ... warm, happy ending.": ["More the Merrier (2021)", "The 40 Year-Old Virgin (2005)", "Plus One (2019)", "Bride Wars (2009)", "Frozen Hot Boys (2025)"],
      "A tense, gritty crime thriller ... rainy city.": ["Max Payne (2008)", "Blood Work (2002)", "Death Wish (1974)", "F/X (1986)", "Shinjuku Incident (2009)"],
      "A cozy, gentle animated adventure ... uplifting.": ["Miracle on 34th Street (1994)", "My Oni Girl (2024)", "Ramona and Beezus (2010)", "Craig Before the Creek (2023)", "Planes: Fire & Rescue (2014)"]}}
}
(the script prints one JSON object; it's reflowed here, with the mood texts shortened)
```

**CI on PR #1** (`a809a00`): `check` pass (21 s); `integration` pass (76 s, including the first model download; the cache `fastembed-bge-small-en-v1.5-…` was saved, 58 MiB); `gates` waits for the owner's `tests-approved` label.

## Unverified
- Everything on the Mac (owner: run `uv run poe test-all` there).
- Container numbers: image size with the model baked in, memory under load, cold start on the host (feat-025).
- Whether BGE's query instruction would help (backlog **Proposed**, needs a ranking eval).
- The owner's confirmation that films without a vector don't count for the mixed-vector guard.
