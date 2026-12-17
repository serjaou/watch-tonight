# Handoff: `feat-026` — Spike: quality and notability signals beyond TMDB, and a more generous corpus gate

- **Type:** `spike`
- **Date:** 2026-12-17 (sessions on 2026-12-15 and 2026-12-17)
- **Machine · Tool:** Windows · Claude Code
- **Stop-gate blocks:** `0`
- **Reviewer (rounds / findings):** `2 (14 + 3)`
- **Escaped / owner fixes:** `14` *(cross-review with Antigravity: 15 found — 7 material/medium, 8 low — 14 fixed, 1 latent script-quirk group left untouched; round 2: 0)*

## Summary & Outcome
All seven questions are answered in the [spike report](../spikes/26-quality-and-notability-signals.md#findings--evidence). The owner's summary and the changes proposed for later tasks are at [its end](../spikes/26-quality-and-notability-signals.md#summary-and-proposed-changes-owner-review).

1. **Sources (question 1):** TMDB, Wikidata (CC0) and Wikipedia page views (CC0) are usable. Trakt is usable by its terms and was measured on a 2,000-film sample, but it repeats TMDB. MovieLens, OMDb and Letterboxd are ruled out.
2. **Coverage and distinctness (questions 2–3):** only TMDB covers every film. The signals fall into three groups: reach, critics and audience opinion.
3. **Gate (question 4):** the spike proposed "E + unknown runtime + average check", 16,373 films (1,895 more than G7, none removed). The owner approved it with **Option B** star power (admitted corpus only, `≥ 15`: **16,267 films**, +1,789 vs G7, 0 removed; see below). It keeps *Mission: Impossible II* and the popular old films, and follows the owner's notes on old films (well-known actors, very good critics).
4. **Size and cost (question 5):** 7.74 KiB per film, re-measured with realistic documents; ≈ 124 MiB (24.2% of the free tier); profiling ≈ $1.16 with the Batch API.
5. **Ranking inputs (question 6):** a proposal for feat-022 to tune.
6. **Content in the search (question 7):** exact mirror fields for people and a short list of keyword flags; genres as a boost; the vector text stays profile-only.

- **Paid spend: $0.052** (OpenAI `gpt-6-luna`, question 7 only: $0.040 to profile 280 films, $0.012 for intents and judge). Tokens × list prices, not a billed amount.
- **Owner time:** rating 115 answers (113 films), creating a Trakt app.

## Decisions for the owner (resolved 2026-12-17)
- **The gate & average check:** **approved** `"E + unknown runtime + average check"`, with **Option B** star power below (16,267 films; +1,789 vs G7, 0 removed; ≈ 123.0 MiB / 24.0% of M0; ≈ $1.16 Batch / $2.31 standard).
- **Indian-language films:** **keep them** under the exact same rules as every other film (no language exclusion; 493 added under Option B).
- **Your checkboxes:** **confirmed** — ticked = yes, empty = no; treat the 14 Indian-language answers as **unsure** (101 non-Indian answers: 59/66 = 89.4% yes/kept, 22/35 = 62.9% yes/out under Option B).
- **Committed examples:** **keep as-is** (small human-rated evaluation samples explicitly allowed in [conventions.md](../conventions.md)).

## Decisions I made that the owner confirmed (2026-12-17)
- **Star power (changed to Option B):** instead of fetching credits for all 51,414 catalogue films (~44 min once + 6-month re-fetch), count top-5 cast appearances across the **already-admitted** corpus only (threshold `≥ 15`, G7 median 14 / p75 28; keyed by TMDB person ID in `feat-020`) and fetch credits only for the candidate old-mediocre films failing `votes ≥ 1,000` and `critic ≥ 70` (720 films here, ≈ 37 s at 19.6 calls/s).
- **Star power in ranking (added 2026-12-17):** because Option B already gives `star_power` for every admitted movie at zero extra API cost (and `star_g7` correlates only 0.47 with `vote_count` and 0.39 with `popularity` inside G7), `star_power` is also noted in Question 6 as a **candidate** ranking input for `feat-022` to test (small weight on `any` / `crowd_pleaser` only, not `hidden_gem` / `critically_acclaimed`).
- **Candidates D and E**, **runtime 0 means unknown**, **question 7's extra films**, and **Trakt sampled (2,000 random + rated)**: all **approved** as-is.

## Review
- **Round 1** (14 findings: 7 material, 7 low groups), all fixed in `f73138e`:
  - era-rule admissions with very low averages, which led to the average check;
  - the gate comparison mixed in the runtime change, so the gates are now compared on equal terms;
  - the thresholds' provenance, now stated with a sweep;
  - PROGRESS.md was stale (fixed at this handoff);
  - critic scores are needed for the whole catalogue, and one line of 70 spans two scales;
  - the refresh conclusion went beyond what was measured;
  - the required-genre path was never tested;
  - small source and wording fixes.
- **Round 2** (3 low findings), all fixed in the handoff commit. The reviewer confirmed every round-1 fix and recomputed the new numbers. The re-runs changed no earlier value; they only added entries.
  - N1: the "votes and popularity refresh daily" claim cited spike 16, which doesn't say it. It now cites [architecture §4](../architecture.md#4-offline-pipeline).
  - N2: the Trakt watchers of E's additions were measured before the average check. The doc now says so; the check would remove 5 of the 95 sampled films (I recomputed this).
  - N3: the terms table said "all read on 2026-12-15", but the Wikimedia limits were re-read on 2026-12-17.

## Not verified
- How fast the proposed gate admits films each day (it needs two snapshots of the new signals).
- How often the era rule's inputs (Wikipedia languages, box office, views) change.
- Whether the in-sample shares hold on a fresh rating sample.
- The flags' recall; the required-genre filter and the boost size.
- The vector index size per film (spike 09's estimate).
- The page-view API time (documented limit, not measured).
- Whether `q7_content.py eval` ran once: its spend counter resets per run. The OpenAI usage page would settle it.
- CI on the PR.

## Files the other machine needs (gitignored)
For the cross-review on the Mac, copy these from the Windows laptop. Reviewers read them; no script needs re-running:
- `spikes/26-quality-signals/data/` without `pageviews-202611-user.bz2` (3.86 GB; its extract `pageviews_202611.json` is enough). About 86 MB: `tmdb_details.jsonl`, `signals.jsonl`, `wikidata.json`, `pageviews_202611.json`, `star_power.json`, `gate_members.json`, `gate_members_e.json`, `trakt.jsonl`, `q7_profiles.jsonl`, `q7_details.json`. Files starting with `_` are throwaway probes.
- `spikes/16-recommendation/data/catalog.jsonl` (25.6 MB), `spikes/16-recommendation/data/pool_b_movies.jsonl` and `spikes/16-recommendation/pool_b_profiles.jsonl`.

## Cross-review
- **Date · Machine · Tool:** 2026-12-17 · Mac · Antigravity
- **Rounds / findings:** `2 (15 + 0)` — 7 material/medium, 8 low in round 1; all gitignored raw files listed above were present locally and checked read-only (no spike scripts re-run). Underlying numbers, coverage, Spearman, era medians, star power, Trakt metrics (including N2 = 5/95), `refresh_report.json` and `q7_report.json` recomputed with 0 mismatches.
- **Fixed (14 of 15):**
  1. *(material)* Spike report "Removed vs G7" note wrongly excluded "G7 + data checks" instead of "G7 today".
  2. *(material)* `doc_size.py` skipped 22 runtime-0 G7 films (`21,312` of `21,334` unique gate films built), explaining G7's `21.3%` vs `21.4%` gap (not per-gate mean size); noted in Q4 and Q5, plus what `≈ 124 MiB` excludes (secondary indexes, `content_flags`, stored catalogue-wide gate inputs).
  3. *(material)* Runtime-0 handoff row now warns of the **P3** risk: `movie_from_bundle` rejects `runtime == 0`, while `domain/limits.py` (`_breaks_runtime`) and `infra/mongodb.py` (`build_prefilter`) currently treat `0` as passing `<= max_runtime`; `feat-020` must update all three (plus any deterministic evals checking runtime) or store `runtime: None`.
  4. *(material)* Candidate D description clarified that in D and E the old-film rule applies to all films including era-rule admissions (unlike C, where the era rule bypassed it).
  5. *(material)* `spikes/26-quality-signals/data/.gitignore` was untracked (self-ignoring `*`); added `spikes/*/data/` to tracked root `.gitignore`.
  6. *(material)* Q5 credits section now notes TMDB's 6-month caching limit if raw credits for ~51k films are retained, and that `feat-020` should key star power by TMDB person ID rather than display name.
  7. *(material)* Added two Q7 limits: the blind judge received only `tmdb_id`, title (year), language and `overview[:300]` (no cast/directors/genres/critics; e.g. *The Ant Bully* scored `0.5` despite featuring Meryl Streep), and `UNDERSTAND_V2` emitted `semantic_description: ""` for `"a movie with Meryl Streep"`.
  8. *(low)* Linked Trakt's attribution quote to its API use policy.
  9. *(low)* Fixed average-check share wording (`82%` and `65%` → `83%` and `65%`, not "stay at 83% and 65%").
  10. *(low)* Noted the 2-film deduplication overlap in Q7's `280` profiled films (`9 × 30 + 12 = 282`).
  11. *(low)* Corrected `"the intent has no critics field"` → `acclaim_preference` exists on `QueryIntent` and is ignored by `eval`.
  12. *(low)* Fixed `3.7 GB` → `3.86 GB` for `pageviews-202611-user.bz2` in this handoff.
  13. *(low)* Fixed "films" vs "answers" wording (`52 answers` in spike report, `115 rows on 113 films` in sample intro, `115 answers (113 films)` in handoff/PROGRESS); noted `gate_d_report.json` has 56 entries / 48 distinct titles and that `rating_sheet.md`, `gates_report.json` and `q7_report.json` also contain committed titles/IDs.
  14. *(low)* Added minor rounding/sample-size clarifications (`0.645` at 3 dp → 12 vs 13 of 15 reach pairs; `n = 114 / 78 / 64` for Trakt/critic correlations with owner answers; `n = 1,333` for `excluded_by_e`; `3.25 h` page-view API estimate; 2 TMDB IDs sharing *"Varan the Unbelievable"*).
- **Not fixed (1 of 15, intentional):**
  15. *(low)* Latent quirks in throwaway spike scripts that do not affect any committed number (`gate_d.py:230` even-length median indexing, `gates.py:57` missing `>= 10_000` floor on `wd_box` fallback, `trakt_analysis.py:197–199` un-deduplicated `with_imdb` count, `gate_d.py:245–265` `e_additions_kept_only_by_critic_score` computed before the average check, `gate_d.py:12` docstring `"20 and 35"`). Left untouched so committed scripts stay aligned with committed outputs without re-running.
- **Not verifiable read-only:** `pageviews-202611-user.bz2` raw line/row counts (intentionally omitted locally); live web quotes/rate limits/OpenAI list prices (Trakt attribution source confirmed via web search); per-pass Q7 judge completeness (only mean relevance and disagreement count are saved); local Atlas `collStats` and manual timings; TMDB person-ID collisions in `star_power`; single-run OpenAI billing; owner checkbox intent.

## Verification Evidence
```text
$ uv run poe check
Poe => ruff check src tests scripts evals
All checks passed!
Poe => ruff format --check src tests scripts evals
52 files already formatted
Poe => pyright
0 errors, 0 warnings, 0 informations
Poe => lint-imports
Domain layer is independent KEPT
Application layer depends only on domain KEPT
Contracts: 2 kept, 0 broken.
Poe => pytest -m 'not integration and not live_llm'
133 passed, 15 deselected in 13.40s
```
(Final run, 2026-12-17, after the round-2 fixes and the handoff edits.)

Spike scripts (outside `poe check`):
```text
$ uv run ruff check spikes/26-quality-signals --exclude spikes/26-quality-signals/data
All checks passed!
```

Session 2 runs (each script writes the committed report named next to it):
```text
$ uv run python spikes/26-quality-signals/q7_content.py profile        -> q7_profile_stats.json
280 films picked, 280 to profile
"picked": 280, "profiled_this_run": 280, "errors": 0,
"llm": {"usd": 0.0401195, "in": 212375, "out": 37764, "calls": 280}

$ uv run python spikes/26-quality-signals/q7_content.py eval           -> q7_report.json
"pool": {"films": 580, "spike16_pool": 300, "new": 280}
"relevance_at5": mood P 1.233 PC 1.292 PCO 1.133 FN 1.233 FH 1.275 FB 1.333 FB_PC 1.308
                 content P 1.19 PC 1.22 PCO 1.19 FN 1.76 FH 1.75 FB 1.75 FB_PC 1.69
"judge_disagreements": "35/224 items"
"llm": {"usd": 0.0120691, "in": 72306, "out": 9677, "calls": 66}

$ uv run --no-project --python 3.13 python spikes/26-quality-signals/trakt.py   -> trakt_stats.json
"films_wanted": 2107, "rows": 2107, "found": 2107,
"http_status_this_run": {"200": 4214}, "seconds_this_run": 2637.3

$ uv run --no-project --python 3.13 python spikes/26-quality-signals/trakt_analysis.py   -> trakt_report.json
sample frame: usable films with an IMDb ID in TMDB: 51389/51414 (100.0%)
coverage all: found 2000/2000, votes >= 10 1883/2000 (94.2%)

$ uv run --no-project --python 3.13 python spikes/26-quality-signals/gate_d.py   -> gate_d_report.json
E + unknown runtime + average check: kept 16373, added 1895, removed 0,
  rated kept 67/81 yes (83%), left out 22/34 yes (65%), 124 MiB 24.2%, $1.16 / $2.33
g7_baseline: kept 14478; 25575 / 9692 / 843 / 826; rating only 1129, of which >= 1000 votes 225
```

Link check (a throwaway script comparing each relative link with its target file and GitHub heading slug):
```text
docs/spikes/26-quality-and-notability-signals.md   checked 69 links, 0 problems
docs/handoffs/feat-026.md                          checked 5 links, 0 problems
PROGRESS.md                                        checked 27 links, 0 problems
docs/metrics.md                                    checked 75 links, 0 problems
```

Round-2 check of N2 (sampled E additions the average check would drop):
```text
added in sample: 95 dropped by average check: 5
```

Owner-decision check (2026-12-17, Mac; read-only against `data/signals.jsonl` and `data/tmdb_details.jsonl`, `gate_d.py` not re-run):
```text
Old mediocre films needing star-power check: 720
star_g7 on G7: median=14, p75=28
Option B (E + unknown runtime + average check, star_g7 >= 15):
  kept=16267, added=1789, removed=0, ind_added=493
  wk225_check=225, wk_kept=178, MI2_in=True
  storage=123.0 MiB (24.0%), batch=$1.16, std=$2.31
  all 115 answers:   yes/kept=64/75 (85.3%) | yes/out=25/40 (62.5%)
  101 non-Indian:    yes/kept=59/66 (89.4%) | yes/out=22/35 (62.9%)

Inside G7 (n=14478) — Spearman of star_g7:
  vs vote_count: 0.474 (old >25y n=2627: 0.345; recent n=11851: 0.504)
  vs popularity: 0.391 (old >25y n=2627: 0.343; recent n=11851: 0.407)
  vs wr: -0.052 | vs revenue: 0.432
All 51,414 films — star_g7 vs star_all: 0.843
```
