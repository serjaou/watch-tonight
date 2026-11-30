---
id: feat-028
stories: [US1]
status: approved
---
# Walking skeleton, part 3: real embedder

## Goal
Replace part 2's fake `HashEmbedder` ([feat-030](30-atlas-local-search.md)) with `fastembed` `BAAI/bge-small-en-v1.5` (384-d, [ADR 0007](../decisions/0007-embeddings-fastembed-profile-template.md)) in the Atlas-backed app and the seed, so a mood finds films by meaning end to end, and measure what embedding really costs in time and memory on this laptop. The LLM stays fake until part 4 (`feat-029`).

## Acceptance tests (written or approved by the owner)
In `tests/acceptance/test_real_embedder.py`. Tests that load the model are marked `@pytest.mark.integration`. The fictional films and moods are written for the tests, never taken from TMDB.

- [ ] **A mood finds the film that matches it.** Given six fictional films with clearly different profiles (a light romantic comedy, a bleak war drama, a slow-burn horror, a cozy family animation, a tense heist thriller, a quiet meditative drama), embedded by the real embedder from `profile_text(profile)`, and part 1's fake LLM, which passes the text through as `semantic_description`, when `POST /search` is called with a mood written for each film, then that film is the first result and the trace has an `embed` timing. It runs on both catalogues, in memory and on local Atlas -> `tests/acceptance/test_real_embedder.py::test_mood_query_ranks_matching_film_first`
- [ ] **Queries get no instruction prefix.** Given the real embedder, when it embeds a text as a query and the same text as a document, then the two vectors are equal (cosine ≥ 0.9999), have 384 values and unit length, and the embedder names its model `BAAI/bge-small-en-v1.5`. A `fastembed` upgrade that starts adding a prefix fails here -> `tests/acceptance/test_real_embedder.py::test_query_vector_has_no_instruction_prefix`
- [ ] **Films embed spike 16's template.** Given a profile, `profile_text(profile)` is exactly `Tone: … | Pacing: … | Effort: … | Ending: … | Humor: … | Themes: … | Summary: …`, the format spike 16 measured: underscores become spaces, `Humor` is left out when it is `none`, and empty parts are dropped. (A fast test; no model.) -> `tests/acceptance/test_real_embedder.py::test_profile_text_matches_spike_16_template`
- [ ] **The seed stores real vectors.** Given a hand-written TMDB bundle and a profile, when the seed builds the film with the real embedder, then its `embedding` is the document vector of `profile_text(profile)` and its `embedding_model` is `BAAI/bge-small-en-v1.5` -> `tests/acceptance/test_real_embedder.py::test_seed_stores_real_vector_and_model_name`
- [ ] **The app refuses mixed vectors.** Given local Atlas holding a film whose `embedding_model` is another model, or missing, when the Atlas app starts, then startup fails with a message telling you to run `uv run poe seed`. Given only films with the embedder's model, or no films, it starts -> `tests/acceptance/test_real_embedder.py::test_atlas_app_refuses_to_start_with_another_embedding_model`

## Evidence (recorded in the handoff, not tests)
Measured on the Windows laptop, each number labelled with machine and date, from a committed `scripts/measure_embedder.py` and its output ([checkpoint finding 2](../checkpoint-2026-11-16/review.md#finding-2-some-weak-numbers-became-facts-in-the-decision-records)):
- **Cold start:** 5 fresh processes with the model already downloaded: import, model load and first embedding, each timed. The first-ever download once: size and time.
- **Warm, in process:** `embed_query` p50 and p95 over 200 calls.
- **End to end:** the trace's `embed` stage and the full HTTP time, p50 and p95, over 100 `POST /search` calls to `serve-atlas` on the 300 seeded films (fake LLM); also the first request after startup.
- **Memory:** the `serve-atlas` process after warm-up and after the 100 calls (a bare process on Windows, not a container).
- **Seed:** embedding throughput for the 300 profiles (films per second), the stored count, and one sample's `embedding_model`.
- **Real data, by eye:** 3 moods against the 300 films, the top 5 titles of each.

## Out of scope
- Comparing BGE's query instruction against none: a question for the ranking evals, added to the **Proposed** list in `docs/backlog.md`.
- The real LLM (`feat-029`); the hybrid score (`feat-022`).
- The embed job, re-embedding in place, and keeping search safe during a model migration (`feat-020`, `feat-021`).
- The container image with the model baked in, and memory under load in a container (`feat-025`).
- Measurements on the Mac.
- `poe serve` (part 1, in memory) keeps the fake embedder.

## Design notes (with C# comparison)
- **Adapter:** `FastEmbedEmbedder` in `infra` wraps `fastembed.TextEmbedding("BAAI/bge-small-en-v1.5")`, which is Qdrant's quantized ONNX build (67 MB), the one spikes 10 and 16 measured. Its constructor loads the model and embeds one warm-up text, so the composition root loads it at startup and the first request is warm. In C#, that's an eager singleton warmed in `IHostedService.StartAsync`.
- **One function for queries and films** (owner, 2026-11-30): both go through `embed()`. In `fastembed` 0.9.1, `query_embed()` is just `embed()` for this model: `OnnxTextEmbedding` doesn't override `TextEmbeddingBase.query_embed`, and the model's description says query prefixes are "not so necessary" (checked in the source, 2026-11-30). Spikes 11 and 16 measured their quality numbers that way. Calling `embed()` makes this explicit, and the no-prefix test catches a change. This answers the [checkpoint review's Part D](../checkpoint-2026-11-16/review.md#part-d--smaller-notes) and corrects ADR 0007's "with the model's query instruction (`query_embed`)".
- **Ports:** `Embedder.embed_query` is unchanged. The adapter also has `embed_documents(texts)` (batches of 64) for the seed; it joins the port when the application gets an embed step (`feat-020`).
- **Not blocking the event loop:** `embed_query` runs the model through `asyncio.to_thread`, like `await Task.Run(...)` for CPU work. Python's event loop is one thread, so a 5 ms synchronous call would stall every other request. ONNX Runtime releases the GIL while it computes, so the worker thread really runs alongside.
- **Vectors:** numpy `float32` arrays become plain Python `float` lists, because pymongo can't store numpy arrays. BGE vectors come out unit length. The Atlas index is unchanged: cosine, 384 dimensions.
- **Film text:** `profile_text(profile)` (ADR 0007's `template(profile)`) moves unchanged from `spikes/16-recommendation/schemas_v1.py` into `domain`. The seed embeds it instead of part 2's hash of title plus summary. Queries embed `semantic_description` alone; per ADR 0007, the template gave no gain on the query side ([query flow, step 3](../architecture.md#3-query-flow-online)).
- **Model cache:** a setting `WATCH_TONIGHT_EMBEDDING_CACHE_DIR`, defaulting to `.cache/fastembed` in the repo (gitignored). `fastembed`'s own default is the system temp folder, which cleanup tools empty, causing surprise downloads and failures when offline. CI's integration job caches the folder (`actions/cache`, keyed on the model name and the `fastembed` version).
- **Mixed-vector guard** (owner, 2026-11-30): `MongoCatalogue` gains a way to list the stored `embedding_model` values. `serve-atlas` checks them at startup (FastAPI lifespan) and stops when a film has another model or none. An empty catalogue starts. Spike 10 explains why mixed vectors give meaningless scores ([changing models later](../spikes/10-embedding-runtime.md#5-changing-models-later-embedding_model-per-document)).
- **Re-seeding:** `poe seed` re-fetches the 300 TMDB bundles (free, about a minute) and replaces part 2's fake vectors. There is no separate re-embed command until `feat-020`.
- **Tests** (owner, 2026-11-30): tests that load the model are `integration`, so `poe check` stays offline and fast with `HashEmbedder`. The new test file starts its own Atlas container (a few lines, as in feat-030's file), so feat-030's tests stay untouched.
- **New dependency:** `fastembed` (runtime), required by ADR 0007. It brings ONNX Runtime (CPU), `tokenizers`, `numpy` and `huggingface-hub`, about 148 MB installed (spike 10). No cost, no account.
- **Verify, don't assume:** the 5 ms figure was warm, in process, on an 8-core Mac, and the 279 MB memory figure came from a bare process. This feature measures both on Windows, end to end. Container numbers wait for deployment.
- **From the backlog notes** (Mac `/spec` draft, 2026-11-22): checking the query instruction, embedding the 300 seeded profiles with the template, and measuring cold and warm embedding time are covered above.

## Open questions (must be empty before status: approved)
- None (the query prefix, test placement, mixed-vector guard and measurements were decided by the owner on 2026-11-30; see the design notes).
