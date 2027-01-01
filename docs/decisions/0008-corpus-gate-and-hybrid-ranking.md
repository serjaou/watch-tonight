# 0008. Corpus gate G7, TMDB-only quality signals and a hybrid re-score

- **Date:** 2026-11-16
- **Status:** Accepted (owner decisions Q15 and Q17; evidence in feat-016). Decision 1 amended 2026-12-28 (feat-035); decision 3 amended 2027-01-01 (feat-022: fixed scales, an effort term, an era fade and tuned weights).
- **Context:**
  - **The catalogue:** 51,527 films are on flat-rate in ES, US and BO (≥ 10 TMDB votes). Most are low-engagement filler, the "1984 problem": pure cosine similarity can't tell a forgotten TV movie from a beloved classic.
  - **The gate (feat-016):** an age-aware gate (G7) keeps 14,478 films: 17% pre-2000 and 3,203 from the last 3 years, with no notorious filler, at ≈ 20% of M0.
  - **IMDb** adds 2% and its licence bars building a database. **Reviews** add no measured profile quality. A **Wikidata critic score** (CC0) is a distinct signal (Spearman 0.58–0.59 with audience quality).
  - **Retrieval depth:** broad queries need candidates down to vector rank 114, so K = 150.
  - **The hybrid re-score** raised the top-5 quality (mean WR 6.61 → 6.89). Its relevance gain was within judge noise, and it can push demanding classics into "easy" requests.
- **Decision:**
  1. **Admission gate G7:**
     - TMDB votes ≥ 20 / 60 / 120 / 200 for films ≤ 1 / ≤ 3 / ≤ 10 / > 10 years old;
     - Bayesian WR ≥ 5.0 (`WR = v/(v+m)·R + m/(v+m)·C`). `C` and `m` are **pinned** at `C = 6.08` (catalogue mean) and `m = 50` (median votes) from the 2026-11-16 catalogue, and recomputed only on purpose;
     - WR ≥ 6.3 when the film is more than 25 years old;
     - the admission data checks: overview, poster, `runtime > 0`, at least one genre.
     - It applies at admission only. Films that leave streaming are kept (Q17).
     - **Amended 2026-12-28 (feat-035, spike 26):** the old-film rule is no longer "WR ≥ 6.3". A film more than 25 years old with WR below 6.3 is still admitted when it has 1,000 TMDB votes, a Wikidata critic score of 70 (Metacritic, else the Rotten Tomatoes Tomatometer), or star power of 15 (one of its 3 top-billed actors is among the 5 top-billed of 15 stored films). This is spike 26's Option B without its era rule (`feat-036`); on the 2026-11-16 catalogue it keeps an estimated ≈ 14.9k films. The floor (WR ≥ 5.0, at least one genre), the vote rule and the data checks are unchanged, plus a release year not in the future. Each stored film records the rule that admitted it (`admitted_by`) and `gate_version: 1`.
  2. **Signals:** `quality_score` = TMDB WR, refreshed daily. `critic_score` and `awards_count` come from Wikidata and are used internally only (since feat-035, also by the old-film rule; re-read every 30 days). No IMDb, no reviews (Q15).
  3. **Ranking:**
     - `$vectorSearch` with K = 150, then a deterministic step-4 score:
       `w_sem·sim + w_qual·qual + w_era·era + w_pop·pop`, weighted by `specificity`, with `era_mode` switching the era term and `acclaim_preference` adjusting quality and popularity, and `sim` on a fixed scale (not min-max over K);
     - then one film per `collection_id`, and the top 25 to step 5.
     - The starting weights are the ones in spike 16 §5 Q4. They were set with min-max similarity, so feat-022 sets the fixed scale and re-tunes the weights together.
     - When `critic_score` is missing (60% of 2020+ films), the critic blend falls back to TMDB WR.
     - **Amended 2027-01-01 (feat-022, [spec 22](../specs/22-ranking-evals.md); the full run is in `evals/ranking/report.json`):**
       - **Fixed scales:** both search adapters return cosine (Atlas's `vectorSearchScore` is `(1 + cos) / 2`, and its adapter converts it). Similarity maps linearly from 0.57–0.83 to 0–1, and popularity is `log1p(popularity) / log1p(30)`, capped at 1. Both were measured on the full corpus on 2026-12-31: candidate cosines from 0.578 (1st percentile) to 0.829 (highest); popularity 28.5 at the 99th percentile.
       - **Effort fit (a new term):** `1 − |effort rank difference| / 3` when the request names a viewing effort (comfort/background, easy, engaging, demanding), else 1. It fixes "easy request → demanding classic": no demanding film in the top 5 of the 9 easy eval requests (spike 16's weights: 1).
       - **Era:** for `modern_default`, the era term is 1 up to 20 years old, then falls in a straight line to 0 at 50, whatever the rating. The first rule (a well-rated old film keeps the full term) put films over 30 years old in 35% of the top-5 places of requests without an era wish, and the owner found the results "too old" (2027-01-01). `classic_or_any_era`: always 1.
       - **Weights** (similarity / quality / era / popularity / effort): broad 0.45 / 0.30 / 0.20 / 0.30 / 0.3; medium 0.60 / 0.20 / 0.20 / 0.20 / 0.3; specific 0.80 / 0.10 / 0.10 / 0.10 / 0.15. They are spike 16's weights times one of 96 grid settings, tuned offline on 34 requests labelled by a `gpt-6-luna` judge (median of 3 votes). The owner's rule picked them: within 0.05 of the best top-5 relevance and of the best top-5 rating, the most popular. TMDB's rating and TMDB's popularity count the same, since both come only from TMDB. `crowd_pleaser` still adds 0.10 to the popularity weight, and `hidden_gem` still inverts the popularity term.
       - **Kept:** cast co-match count first, +0.05 per matched preferred genre (`feat-031`), one film per collection, ties broken by raw cosine then id.
       - **Result against the previous order** (similarity plus the genre boost), top 5 of the 34 requests: judged relevance 1.44 → 1.55 (0–2), WR 6.75 → 7.50, median TMDB popularity 3.1 → 12.5, films over 30 years old (no era wish) 21% → 5%, non-English films (no language wish) 33% → 18%.
- **Consequences:**
  - The weights are hand-set. The ranking and evals feature tunes them on 30–50 owner-labelled queries, and must fix the "easy request → demanding classic" failure (an effort or runtime signal) before relying on the quality weight for broad queries. *(Done in feat-022 with an LLM judge instead of owner labels, and an effort term: see the amendment to decision 3.)*
  - The daily `/discover` crawl both admits new films and refreshes the popularity and vote fields, so the ranking inputs stay current without extra calls.
  - The `numCandidates` value and the `$vectorSearch` latency at K = 150 need the full corpus on M0, so they're measured in feat-021. The skeleton's 300 films are too few.
