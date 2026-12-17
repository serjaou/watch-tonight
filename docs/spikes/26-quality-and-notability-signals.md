---
id: feat-026
type: spike
status: answered   # draft -> questions ready (owner, 2026-11-21) -> answered (2026-12-17)
timebox: 2 sessions
---
# Spike: quality and notability signals beyond TMDB, and a more generous corpus gate

## Why

The corpus gate decides which films can **ever** be recommended. Today it uses only TMDB votes and ratings (gate G7, [decision record 0008](../decisions/0008-corpus-gate-and-hybrid-ranking.md)). The [2026-11-16 checkpoint](../checkpoint-2026-11-16/review.md) found two problems:

1. **It drops well-known, watchable films.** 1,129 films have enough votes but are excluded only because of their rating; 225 of them have 1,000 votes or more. Most fail the rule "older than 25 years needs a quality score of at least 6.3". Examples: *Mission: Impossible II*, *Antz*, *Stuart Little*, *Waterworld*, *Deep Impact*, *Mad Max Beyond Thunderdome*, *The World Is Not Enough*, *Dune* (1984), *Scream 3*, *Charlie's Angels*. A wrong exclusion is invisible and permanent: nobody ever sees the film.
2. **It trusts one audience.** TMDB voters are not the whole audience we target.

### The owner's principles for the gate (2026-11-21)

- **Be generous.** These films are already on a subscription service, so they have passed a first selection. Storage is not a reason to be strict (see the table below).
- **The gate removes filler, not mediocre films.** Quality is judged per request by the ranking.
- **Popularity first.** How many people saw a film (or want to) is the safest first signal: vote counts, box office, lasting notability.
- **Ratings with caution.** Audience ratings punish light, simple films that are fun to watch. Use them to rank, and to exclude only films that are clearly bad.
- **Critics only to prioritise.** Critic scores raise films in the ranking. They never exclude a film, unless it is extremely bad.
- **Old and mediocre can go, but not old and popular.** Films older than 25 years with mediocre ratings can be left out **only if few people know them**. *Mission: Impossible II* (2000, rating 6.1, 7,967 votes) must stay in.
- **Several sources and categories.** Audience opinion, critics, commercial reach, cultural notability and current interest are kept apart, as Rotten Tomatoes keeps critics and audience apart. Wikidata is used **together with** TMDB, not only as a fallback. None of this needs an LLM.
- **An English-language bias is acceptable.** The owner accepts, and even prefers, a corpus biased toward English-language films. Coverage is measured by era and country only.

### The owner's notes after rating the sample (2026-12-17)

- **Old films that don't age well can go:** films with dated effects, or simply mediocre ones. Someone aged 15 to 45 is used to the pacing, acting, editing and effects of recent films, and is unlikely to pick an old, mediocre one.
- **Two exceptions:**
  - **Well-known actors.** People are curious about a star's early work: *Once Bitten* (1985, with Jim Carrey), *Chain Reaction* (1996), *Mississippi Masala* (1991).
  - **Very good critics.** Masterpieces stay worth watching for their originality or uniqueness: Kubrick's films, or classics such as *Star Wars* and *Alien*.
- **Dramas and other genres that rely little on effects usually age better.** Compare the old *Dune* or *Blade Runner* with the new ones.

## What we already know

- **Catalogue:** 51,527 films on a subscription in ES, US or BO with at least 10 TMDB votes; 51,414 have a poster and an overview (spike 16, `spikes/16-recommendation/data/catalog.jsonl`, gitignored, on the Windows laptop only).
- **Why films fail G7 today** (recomputed 2026-11-20 from that file, pinned constants C = 6.08, m = 50):

  | Reason | Films |
  |---|---:|
  | Too few votes for their age | 25,575 |
  | Too few votes, and older than 25 years with quality below 6.3 | 9,692 |
  | **Only** older than 25 years with quality below 6.3 | 843 |
  | Other (quality below 5.0, combinations) | 826 |

- **Gentler rules for old films, measured on the same file (2026-11-21):**

  | Rule for films older than 25 years with quality below 6.3 | Corpus | Added vs G7 | Storage (estimate) |
  |---|---:|---:|---:|
  | Excluded (G7 today) | 14,478 | — | ~102 MiB |
  | Kept if ≥ 2,000 votes | 14,544 | +66 | ~102 MiB |
  | Kept if ≥ 1,000 votes (keeps *Mission: Impossible II*) | 14,656 | +178 | ~103 MiB |
  | Kept if ≥ 500 votes | 14,844 | +366 | ~105 MiB |
  | Rule removed | 15,321 | +843 | ~108 MiB |

  Removing the rule completely also lets in obscure titles such as *Clownhouse*, *Phantasm III* and *Omen IV*. All options cost at most ~6 MiB, so **the choice is about what gets in, not about space**.
- **Clearly bad films stay out.** 12 films have quality below 5.0 despite 2,000 votes or more: *Fantastic Four* (2015), *Batman & Robin*, *The Last Airbender*, *Death Note* (2017), *Catwoman*, *Scary Movie 5*, *Movie 43*, *Zoolander 2* and 4 more. They stay excluded unless the owner decides otherwise.
- **Signals already measured in spike 16:** IMDb mostly repeats TMDB (rank correlation 0.83), and its licence rules it out (re-checked 2026-11-20: *"personal and non-commercial use"*, and not *"to create any kind of online/offline database of movie information"*). Wikidata critic scores are a different signal (rank correlation 0.58 with TMDB quality), covering 70% of G7 films but only 40% of those from 2020 on.
- **Limits:**
  - **Storage:** the free database tier has 512 MiB in total. At the current size estimate (≈ 7 KiB per film, still to be re-measured), 14.5k films ≈ 20%, 25k ≈ 34%, and all 51k ≈ 71%.
  - **Growth (feat-017, one 5.3-day window):** G7 admits ≈ 24.5 films a day; the whole ≥ 10-vote crawl gains ≈ 101.7 a day (some only crossing the 10-vote line). A more generous gate grows faster, and storage grows with admissions, not with films leaving ([spike 16, Q1](16-recommendation-signals-and-ranking.md#q1-corpus-selection-the-1984-problem-retention)).
    - Seen in that window: *The Anacondas* (2025), which spike 16 gave as an example of a film G7 drops, passed G7 on 2026-11-21. It went from 17 to 20 votes (the minimum for recent films), and its average fell from 3.6 to 3.2. With 20 votes its quality score is pulled towards the mean (≈ 5.26), so the "quality at least 5.0" floor barely filters recent films with few votes.
  - **Money:** OpenAI profiling costs ≈ $0.00007 per film with the Batch API and ≈ $0.00014 without. It is paid again for every film each time the profile prompt changes.

## Questions

1. **Sources and licences.** Which free sources can a public, non-commercial app use, and what does each give?
   - Candidates:
     - **TMDB:** rating, vote count, daily popularity, box-office revenue and budget (same per-movie call).
     - **Wikidata (CC0):** critic scores (Rotten Tomatoes %, Metacritic), awards and nominations, box office, and the number of Wikipedia language editions with an article about the film.
     - **Wikipedia page views** (Wikimedia API or monthly dumps): long-term interest.
     - **Trakt:** ratings, watcher counts.
     - Any other found during the spike.
   - For each: the licence or terms (quoted, with link and date), how to get it (bulk download, SPARQL query or per-film API), rate limits, and how often it changes.
   - *Changes:* which signals the ingest job collects, attribution text, `docs/architecture.md` §4–§5.
2. **Coverage.** For each signal, what share of the 51,414 films has it, by release era (pre-1970, 1970s … 2020s) and by launch country (ES, US, BO)?
   - *Changes:* whether a signal can be used in the gate (needs broad coverage) or only in the ranking (with a fallback when missing).
3. **Distinctness.** How similar is each signal to TMDB's quality score, and to the others (rank correlation)? Which category does each belong to (audience opinion, critics, commercial reach, cultural notability, current interest)?
   - *Changes:* which signals are worth keeping. A signal that repeats another adds cost, not information.
4. **The gate.** Following the owner's principles above, which gate admits the films we want without letting filler back in?
   - **Candidates** (the agent proposes them; their thresholds are part of the question):
     - **A:** G7, but old films below 6.3 are kept when popular (≥ 1,000 votes is the starting point).
     - **B:** G7 with the old-film rule removed.
     - **C:** A, plus other popularity signals for films that fail the vote rule. A film gets in if, for example, its box office or its number of Wikipedia languages is high enough, even with few TMDB votes.
   - In every candidate: the admission data checks stay (overview, poster, runtime > 0, at least one genre); clearly bad films (quality below 5.0) stay out; critic scores never exclude.
   - For each candidate: how many films it adds and removes compared with G7, by era and country, and what it does to the 225 well-known films above.
   - **The owner rates short samples**, answering yes / no / unsure to "would I be happy to see this recommended, for some mood?":
     - about 40 random films the candidate **adds**;
     - about 20 films it still **excludes**, chosen just below its thresholds;
     - any films G7 kept that the candidate **removes**.
   - **Target (agent's proposal; the owner may change it):** at least 80% "yes" on the films a gate adds, and mostly "no" on the films just below its thresholds.
   - *Changes:* the gate in decision record 0008 and architecture §4, corpus size.
5. **Size, cost and refresh.** For the chosen gate:
   - corpus size, and its share of the free tier, **re-measured with realistic documents** (the current per-film size comes from synthetic data);
   - one-time profiling cost, with and without the Batch API, and the cost of re-profiling after a prompt change;
   - extra calls in the daily job, and how often each signal needs refreshing (daily, monthly, rarely).
   - *Changes:* whether it fits the free tier and the budget; the retention and eviction rule.
6. **Ranking inputs (proposal only).** Which signal or signals should drive quality for each preference the intent can express: *crowd-pleaser*, *critically acclaimed*, *hidden gem*, *any*? How should missing values be handled?
   - The weights are tuned later, against the owner's golden set, in the ranking-and-evals task (feat-022). This spike only proposes the inputs.
   - *Changes:* the inputs of the step-4 score (decision record 0008).
7. **Content in the search.** Can the search handle content requests ("an action movie", "a heist set in Paris", "based on a true story", "a Christopher Nolan film") by combining two ideas: **exact mirror fields** for facts (genres, director, main cast; all from TMDB, no LLM), and **content in each movie's vector text** (genres, TMDB keywords, a one-line premise next to the profile)? Two risks must be tested explicitly:
   - **7a · Dilution.** Adding content to the vector text may weaken the mood signal (spike 16 found TMDB text alone worse than the profile alone: 1.12 vs 1.30).
     - Test: compare "profile only" with "profile + content" on spike 16's 12 requests and on about 10 content requests.
     - Pass condition: content requests improve, and mood requests don't drop by more than the judge's noise (about 0.1).
   - **7b · Over-filtering by genre.** TMDB's 19 genres are coarse: "feel-good" is not a genre, and "rom-com" is two (Romance + Comedy).
     - Test: for each content request that names a genre, compare a **hard filter** (only that genre), a **boost** (that genre ranks higher) and **nothing**.
     - Count the relevant films the hard filter removes, and list the words that don't map cleanly to a TMDB genre.
     - Expected outcome: a rule for when the intent marks a genre as **required** ("only horror") and when as **preferred** ("an action movie").
   - **7c · Which content fields become exact mirror fields** (genres, director, main cast, keyword flags such as "based on a true story"), and how the intent expresses them.
   - **Owner (2026-11-24):** content limits **will be added**; the v1 list of hard limits is not frozen ([ADR 0005](../decisions/0005-closed-vocabulary-mirror-schema.md)). This question decides how, not whether.
   - **Content requests (draft; the owner edits this list):** "an action movie that critics liked", "a heist movie", "something based on a true story", "a Christopher Nolan film", "a movie with Meryl Streep", "a time-travel movie", "a courtroom drama", "a Christmas movie for the family", "a sports underdog story", "a horror comedy".
   - Method: re-use spike 16's 300 profiled films (check first that the pool has matches for each request) and the same blind judge.
   - *Changes:* the embedding template (decision record 0007), the mirror schema and the intent (decision record 0005), architecture §3 and §5.

## How

- Throwaway scripts in `spikes/26-quality-signals/`, never `src/`.
- Re-use spike 16's catalogue. `data/catalog.jsonl` exists only on the Windows laptop; on the Mac, re-create it with `spikes/16-recommendation/catalog.py` (about 4 minutes, TMDB only).
  - feat-017's newer crawl (2026-11-21, 51,884 films) is next to it as `data/catalog_2026-11-21.jsonl`. The numbers above come from `data/catalog.jsonl` (2026-11-16).
- Wikidata through bulk SPARQL queries keyed by TMDB ID, as spike 16 did. Page views from monthly dumps or a sample, not 50k individual calls, unless the API's rate limit allows it comfortably.
- Every number in the report says whether it is **measured**, **estimated** or **from documentation** (with link and date), and points to its raw output file. Commit each script together with the output it produced (checkpoint review, finding 3).
- **Cost:** $0 for questions 1–6 (no LLM). Question 7: about $0.01–0.05 (judging, and re-embedding 300 films locally for free).
- **Owner time:** about 30 minutes to rate the question 4 samples, plus editing the content requests in question 7.
- **Order (owner, 2026-11-21):** after the walking skeleton (feat-018; since 2026-11-24 in four parts: feat-018, feat-030, feat-028, feat-029) and the reviewer spike checklist (feat-027, so this spike is reviewed with it), and before profile design (feat-019), which depends on question 7. It must also be answered before the ingest task (feat-020), because it changes the gate. It does not block the walking skeleton, which uses a fixed set of 300 films.

## Out of scope

- Tuning the ranking weights (feat-022, with the golden set).
- IMDb data in any form (licence; re-checked 2026-11-20).
- Coverage or balance by the film's original language (an English-language bias is accepted; owner, 2026-11-21).
- Paid data sources, unless the owner approves one after question 1.
- Changing the launch countries.

## Findings & Evidence

**Status: all seven questions are answered** (Windows laptop, two sessions). The summary for the owner is at the end: [Summary and proposed changes](#summary-and-proposed-changes-owner-review).
- **Session 1 (2026-12-15):** questions 1, 2, 3, 5 and 6, and the measurement of question 4's candidates.
- **Session 2 (2026-12-17):** the owner's ratings and question 4's answer, Trakt on a sample (questions 1–3), and question 7.

**Evidence:** throwaway scripts in [`spikes/26-quality-signals/`](../../spikes/26-quality-signals/).
- **Committed:** the scripts and their `*_report.json` / `*_stats.json` outputs, plus the rating sheet (with the owner's answers) and its key.
- **Gitignored** (`data/`, Windows laptop only; [conventions](../conventions.md)): the TMDB details, the Wikidata pull, the page-view dump and its extract, the per-film joined table `signals.jsonl`, the Trakt rows, and question 7's profiles and per-request details.
- **Inputs:** every figure uses spike 16's 2026-11-16 catalogue of **51,414 usable films** (poster and overview; `spikes/16-recommendation/data/catalog.jsonl`). The TMDB details and the Wikidata data were fetched on 2026-12-15, Trakt on 2026-12-17.
- **Baseline check:** with pinned constants, the shared code reproduces every G7 figure in "What we already know" ([gate_d_report.json](../../spikes/26-quality-signals/gate_d_report.json), `g7_baseline`):
  - 14,478 kept;
  - 25,575 / 9,692 / 843 / 826 by exclusion reason;
  - 1,129 films excluded by rating only, 225 of them with ≥ 1,000 votes.
- **Cost: $0.052, all in question 7** (`gpt-6-luna`; tokens counted by the scripts × spike 16's list prices of $0.10 / $0.50 per 1M input / output tokens, not a billed amount):
  - $0.040 to profile 280 more films ([q7_profile_stats.json](../../spikes/26-quality-signals/q7_profile_stats.json));
  - $0.012 for the intents and the judge ([q7_report.json](../../spikes/26-quality-signals/q7_report.json), `llm`).
  - TMDB, Wikidata, Wikimedia and Trakt are free.

### Question 1 · Sources and licences

- **Finding:** three free sources are usable now: TMDB (already used), Wikidata and Wikipedia page views.
  - Trakt is usable by its terms, and was measured on a random sample (session 2): it knows every sampled film, but mostly repeats TMDB (questions 2 and 3). It is not proposed.
  - MovieLens, OMDb and Letterboxd are ruled out.
- **Terms**, quoted from the pages, read on 2026-12-15 (the Wikimedia rate limits were re-read on 2026-12-17):

  | Source | What it gives | Terms (quoted) | How we get it, limits | Changes |
  |---|---|---|---|---|
  | **TMDB** | Rating, votes, daily popularity; **budget and revenue** in the same per-film call the ingest already makes | *"The license in Paragraph 1.A above does not permit any commercial use of TMDB, the TMDB APIs, or TMDB Content."* ([API terms](https://www.themoviedb.org/api-terms-of-use), *"last updated on: October 20, 2023"*). Storage and attribution: [spike 08](08-tmdb-and-providers.md), question 1–2 | Per film: 0 extra calls for budget and revenue. With credits, keywords and release dates, one timed call took 1.2 s and 87 KB ([console_log.md](../../spikes/26-quality-signals/console_log.md)), so 24 workers were used; they sustained 19.6 calls/s ([tmdb_details_stats.json](../../spikes/26-quality-signals/tmdb_details_stats.json)). The page-view parse ran at the same time | Votes, popularity: daily (the daily crawl returns them at no extra calls; [architecture §4](../architecture.md#4-offline-pipeline)). Budget, revenue: rarely (not measured) |
  | **Wikidata** | Rotten Tomatoes %, Metacritic, awards, nominations, box office, Wikipedia language editions | *"All structured data (i.e. the main, Property, Lexeme, and EntitySchema namespaces) is released into the public domain under Creative Commons Zero."* ([Licensing](https://www.wikidata.org/wiki/Wikidata:Licensing), raw page text) | Bulk SPARQL keyed by TMDB ID: 129 queries of 400 films, 920 s for all 51,414 films, 0 failed ([wikidata_stats.json](../../spikes/26-quality-signals/wikidata_stats.json); the few retries were printed to the console only and not kept). Limits: *"One client (user agent + IP) is allowed 60 seconds of processing time each 60 seconds"*, *"access to the service is limited to 5 parallel queries per IP"* ([user manual](https://www.mediawiki.org/wiki/Wikidata_Query_Service/User_Manual)) | Slow: see question 5 |
  | **Wikipedia page views** | Views per article, per day or month | *"All Analytics datasets are available under the Creative Commons CC0 dedication."* ([dump readme](https://dumps.wikimedia.org/other/pageview_complete/readme.html)) | **Monthly dump:** `pageviews-202611-user.bz2` is 3,856,644,062 bytes. Downloaded in 763 s ([console_log.md](../../spikes/26-quality-signals/console_log.md)) and filtered in 1,279 s on this laptop, while the TMDB details fetch was running ([pageviews_stats_202611.json](../../spikes/26-quality-signals/pageviews_stats_202611.json)). **Per-article API:** the limits table gives the row *"Unauthenticated bot requests with a compliant User-Agent header"* a *"Limit (req/min)"* of *"200"* ([rate limits](https://www.mediawiki.org/wiki/Wikimedia_APIs/Rate_limits), *"last edited on 8 November 2026"*, read 2026-12-17), so ~3.25 h for our 38,996 articles (estimate) | Monthly |
  | **Trakt** (sample) | Rating, votes, watchers, plays, lists | *"Standard API access is free for commercial and noncommercial use."* *"You may combine Trakt ratings with other sources into your own score."* *"Caching does not permit building a reusable copy of Trakt's catalog"* ([API use policy](https://developer.trakt.tv/docs/api-use-policy), updated October 20, 2026) | Needs a Client ID: *"Creating an app requires a verified GitHub account."* ([create an app](https://developer.trakt.tv/docs/create-an-app)). Limit: *"UNAUTHED_API_GET_LIMIT \| Client ID + public IP \| GET \| all \| 500 calls every 5 minutes"* ([rate limits](https://developer.trakt.tv/docs/rate-limiting)), so ~8.6 h for one call per film on 51k films (estimate). **Measured (2026-12-17):** looked up by IMDb ID, two calls per film (`/movies/{id}?extended=full` and `/movies/{id}/stats`), paced at one call per 0.62 s: 4,214 calls, all HTTP 200, in 2,637 s ([trakt.py](../../spikes/26-quality-signals/trakt.py), [trakt_stats.json](../../spikes/26-quality-signals/trakt_stats.json)) | Not measured |
  | MovieLens (ruled out) | Ratings | *"We typically do not permit public redistribution"*; the latest dataset was *"Last updated 9/2018"* ([MovieLens](https://grouplens.org/datasets/movielens/)) | — | Stale |
  | OMDb (ruled out) | Per-film metadata | *"All content licensed under CC BY-NC 4.0"* ([OMDb](https://www.omdbapi.com/)); free key: *"FREE! (1,000 daily limit)"* ([API key](https://www.omdbapi.com/apikey.aspx)), so 52 days for one pass over 51k films | — | — |
  | Letterboxd (ruled out) | — | *"At this time we are not granting access for data-analysis, visualization or recommendation projects"* ([API](https://letterboxd.com/api-beta/)) | — | — |

  - Not checked: Box Office Mojo, The Numbers, JustWatch, Simkl.
- **Attribution:**
  - TMDB: unchanged, as in spike 08.
  - Wikidata and Wikimedia (CC0): require none. A credit line is a courtesy.
  - Trakt, if it is ever used: *"[App name] uses Trakt but is not endorsed or certified by Trakt"* ([API use policy](https://developer.trakt.tv/docs/api-use-policy), read 2026-12-15).
  - Rotten Tomatoes and Metacritic numbers stay internal, for ranking only, and their brand names are not displayed (spike 16's caution, unchanged).

### Question 2 · Coverage

- **Finding:** only TMDB's own signals cover every film. Wikipedia languages (86%) and English Wikipedia views (76%) come next, but are thin for the 2020s. Critics (36%), box office (27%) and awards (8%) are too sparse for the gate and fit only the ranking, with a fallback.
- **Share of the 51,414 films with each signal** ([signals_report.json](../../spikes/26-quality-signals/signals_report.json), `coverage`). Eras by release year; countries are films on a subscription there; G7 = in or out of today's corpus:

  | Signal (category) | All | pre-1970 | 1970s | 1980s | 1990s | 2000s | 2010s | 2020s | ES | US | BO | in G7 | out of G7 |
  |---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
  | TMDB rating, votes, popularity | 100% | 100% | 100% | 100% | 100% | 100% | 100% | 100% | 100% | 100% | 100% | 100% | 100% |
  | Wikipedia languages ≥ 1 (notability) | 85.8% | 97.5% | 95.6% | 95.3% | 95.0% | 95.0% | 82.1% | 72.2% | 90.6% | 84.4% | 86.9% | 96.8% | 81.5% |
  | English Wikipedia views, Nov 2026 (current interest) | 75.8% | 94.1% | 86.9% | 88.1% | 87.3% | 86.8% | 69.1% | 60.1% | 80.9% | 75.5% | 78.9% | 92.7% | 69.1% |
  | Rotten Tomatoes or Metacritic (critics) | 36.3% | 30.8% | 27.8% | 40.4% | 48.4% | 47.6% | 40.8% | 23.9% | 42.4% | 36.9% | 41.5% | 71.6% | 22.4% |
  | – with a Rotten Tomatoes % | 36.0% | 30.6% | 27.7% | 40.3% | 48.1% | 47.0% | 40.6% | 23.7% | 42.2% | 36.6% | 41.3% | 71.3% | 22.2% |
  | – with a Metacritic score | 17.0% | 5.9% | 8.6% | 16.6% | 23.2% | 31.8% | 16.9% | 14.7% | 22.5% | 17.3% | 25.1% | 48.9% | 4.5% |
  | Box office, TMDB revenue or Wikidata (commercial reach) | 26.9% | 14.7% | 15.7% | 35.3% | 40.1% | 39.4% | 27.2% | 21.9% | 32.6% | 26.3% | 33.5% | 61.1% | 13.5% |
  | – TMDB revenue > 0 | 26.0% | 13.5% | 14.8% | 34.2% | 39.5% | 38.6% | 26.1% | 21.5% | 31.5% | 25.5% | 32.7% | 59.8% | 12.8% |
  | – Wikidata box office in USD | 7.2% | 4.0% | 5.5% | 12.0% | 11.7% | 11.1% | 8.0% | 3.3% | 10.3% | 7.0% | 11.6% | 20.7% | 1.9% |
  | Award nominations ≥ 1 (notability) | 9.7% | 15.5% | 9.6% | 15.4% | 14.6% | 12.2% | 8.1% | 4.5% | 13.3% | 8.7% | 10.3% | 19.1% | 6.0% |
  | Awards received ≥ 1 (notability) | 7.7% | 10.0% | 8.1% | 10.3% | 12.8% | 9.9% | 6.6% | 4.4% | 10.5% | 6.9% | 7.5% | 15.5% | 4.7% |

  - **Join rates:**
    - 46,766 films (91.0%) have a Wikidata item and 38,997 (75.8%) an English Wikipedia article.
    - 38,963 of the 38,996 unique article titles we looked up had views in November (two TMDB IDs share *"Varan the Unbelievable"*).
    - TMDB details exist for 51,413 films: one film returned 404.
    - 360 films have a TMDB revenue between $1 and $9,999. These look like data errors, and gate candidate C ignores revenue below $10k.
  - **Critics on G7 compared with spike 16:** 71.6% here, 69.8% in [critics_report.json](../../spikes/16-recommendation/critics_report.json). The pull is a month later and keyed by TMDB ID instead of IMDb ID.
  - **Coverage limits:** Rotten Tomatoes counts the Tomatometer only (method `Q108403393` or unstated). Box office counts only amounts in US dollars.
- **Trakt, on a sample** (session 2; [trakt_analysis.py](../../spikes/26-quality-signals/trakt_analysis.py), [trakt_report.json](../../spikes/26-quality-signals/trakt_report.json), `coverage`). The sample is 2,000 random films with an IMDb ID, which 51,389 of the 51,414 have (seed 26):
  - Trakt knows **all 2,000**. 94.2% have at least 10 Trakt votes, and 77.6% at least 100 watchers.
  - Coverage rises with recency, the opposite of Wikipedia's: films with ≥ 10 Trakt votes are 84.3% of pre-1970 films and **98.4% of 2020s films** (72.2% of 2020s films have a Wikipedia article in any language).
  - By country: ES 94.8%, US 94.6%, BO 96.6% with ≥ 10 votes. In G7: 100%; out of G7: 91.8%.
- **What this changes:** a signal can't **exclude** a film when it is missing, because most films have no critic score, box office or award. Only TMDB votes and rating apply to every film. Wikipedia languages and views can **admit** a film the vote rule misses (question 4, candidate C), never exclude one.

### Question 3 · Distinctness

- **Finding:** the signals form three groups. Within a group they repeat each other.
  1. **Reach**: TMDB votes and popularity, revenue, Wikidata box office, Wikipedia languages and English views. Their pairwise rank correlation is 0.63–0.98; at two decimal places 13 of the 15 pairs fall between 0.65 and 0.79 (12 of 15 at three decimal places, since revenue vs English views is 0.645).
     - Wikipedia languages behave like reach (0.72 with TMDB votes), not like a separate "cultural notability" signal.
     - Budget correlates with this group (0.55–0.77), but it measures spending, not how many people saw a film.
  2. **Critics**: Rotten Tomatoes and Metacritic correlate at 0.92, so they are one signal.
  3. **Audience opinion**: TMDB's quality score (WR).
  - Critics relate to audience opinion (0.56–0.58) and a little to awards (0.28–0.43), but not to reach: −0.27 to +0.11 with every reach signal and budget.
  - Awards and nominations relate weakly to everything (at most 0.51, between themselves), most to Metacritic (0.40–0.43).
- **Spearman rank correlation** ([signals_report.json](../../spikes/26-quality-signals/signals_report.json), `spearman`). Each pair is measured on the films that have both signals; *n* is in the report, between 2,816 and 51,414. Awards and nominations count 0 for films that have a Wikidata item but no award.

  | | TMDB WR | votes | popularity | revenue | budget | WD box office | RT % | Metacritic | WP languages | awards | nominations |
  |---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
  | votes | 0.37 | | | | | | | | | | |
  | popularity | 0.32 | 0.77 | | | | | | | | | |
  | revenue | 0.29 | 0.68 | 0.68 | | | | | | | | |
  | budget | 0.21 | 0.64 | 0.65 | 0.70 | | | | | | | |
  | WD box office | 0.23 | 0.79 | 0.75 | **0.98** | 0.77 | | | | | | |
  | RT % | 0.56 | −0.05 | −0.08 | −0.09 | −0.27 | −0.12 | | | | | |
  | Metacritic | 0.58 | −0.00 | −0.02 | −0.11 | −0.26 | −0.12 | **0.92** | | | | |
  | WP languages | 0.36 | 0.72 | 0.65 | 0.67 | 0.57 | 0.75 | 0.03 | 0.11 | | | |
  | awards | 0.27 | 0.21 | 0.16 | 0.14 | 0.05 | 0.15 | 0.30 | 0.43 | 0.28 | | |
  | nominations | 0.29 | 0.25 | 0.20 | 0.23 | 0.14 | 0.26 | 0.28 | 0.40 | 0.35 | 0.51 | |
  | EN views Nov 2026 | 0.30 | 0.69 | 0.73 | 0.65 | 0.55 | 0.68 | −0.06 | 0.06 | 0.63 | 0.15 | 0.19 |

- **Worth keeping:**
  - TMDB WR (audience) and TMDB votes (reach) cover every film.
  - One critic score: Metacritic, else Rotten Tomatoes, as spike 16 proposed.
  - The awards count is distinct but sparse.
- **Repeats:**
  - Wikidata box office repeats TMDB revenue (0.98), and has 7% coverage against 26%.
  - Budget is not reach: it is how much was spent.
  - Page views and Wikipedia languages largely repeat TMDB votes and popularity. They earn their place only where TMDB votes are few (question 4).
- **Limit:** this is correlation over all films, not a test of ranking quality. Ranking is tuned on the golden set (feat-022).
- **Trakt, on the 2,000-film sample** ([trakt_report.json](../../spikes/26-quality-signals/trakt_report.json), `spearman_random_sample`; films where both values exist, and Trakt's rating only with ≥ 10 Trakt votes):
  - **Trakt's rating repeats TMDB's quality score: 0.84** (n = 1,883), as IMDb's did (0.83, spike 16). With critics it is 0.58 (Rotten Tomatoes, n = 751) and 0.54 (Metacritic, n = 347), like TMDB's.
  - **Trakt's votes and watchers are reach:** 0.89 and 0.84 with TMDB votes, 0.77 each with English views. Watchers and votes correlate at 0.98 with each other.
  - So Trakt is a second audience, not a new kind of signal.
- **Trakt and the owner's answers** (`owner_answers`; 115 answers, in-sample; *n* = 115 except Trakt rating *n* = 114 and critic score *n* = 78): no signal tracks the answers overall. The rank correlation with "yes" is between −0.13 and +0.20 for every signal.
  - Among the 70 answers on old films (critic score *n* = 64, others *n* = 70), star power stands out (0.44). Trakt's rating gives 0.18, the critic score 0.14, TMDB votes 0.08 and Trakt watchers 0.05.
  - The yes share falls slightly as Trakt watchers rise: 84%, 76% and 72% from the lowest third to the highest.

### Question 4 · The gate

- **Answer (the agent's proposal): candidate "E + unknown runtime", with an average check on the era rule.** It keeps **16,373 films**: 1,895 more than G7, none removed, ≈ 124 MiB (24.2% of the free tier) ([gate_d.py](../../spikes/26-quality-signals/gate_d.py), [gate_d_report.json](../../spikes/26-quality-signals/gate_d_report.json), row "E + unknown runtime, era rule needs a TMDB average >= 5.0"). A film gets in when all three hold:
  1. **Floor:** WR ≥ 5.0 and at least one genre. A runtime of 0 (unknown in TMDB) no longer excludes a film; such a film fails any maximum-runtime limit instead.
  2. **Reach:** it passes G7's vote rule for its age, **or** it is notable for its era (candidate C's rule, below) **and** has a raw TMDB average of 5.0 or more (the average check, below).
  3. **Old films:** if it is older than 25 years with WR below 6.3, it has 1,000 TMDB votes or more (as in A_1000), **or** a critic score of 70 or more (Metacritic, else Rotten Tomatoes), **or** a lead actor with a star power of 30 or more (from the owner's notes; defined below).
  - It keeps *Mission: Impossible II* and 178 of the 225 well-known films. The other 47 have WR below 5.0.
  - The owner said yes to 67 of the 81 rated answers it keeps (83%), and to 22 of the 34 it leaves out (65%). These shares are optimistic (see "Limits" at the end of this question).
  - **Two choices are left to the owner** (below): the average check, and whether the era rule should also admit Indian-language films.
- **Session 1 measured candidates A, B and C** (the rest of this list and the first table); session 2 added D and E from the owner's ratings and notes, and the average check after review round 1.
- **Every candidate** keeps the quality floor (WR ≥ 5.0) and adds the admission data checks (runtime > 0, at least one genre). The "+ unknown runtime" variants of session 2 drop the runtime check.
  - The data checks remove **22 G7 films**, all with runtime 0 in TMDB on 2026-12-15. No G7 film lacks a genre.
- **Candidates** ([gates.py](../../spikes/26-quality-signals/gates.py), [gates_report.json](../../spikes/26-quality-signals/gates_report.json)). Storage is from question 5:

  | Gate | Kept | Added vs G7 | Non-English among added | 225 well-known films kept | Storage (estimate) |
  |---|---:|---:|---:|---:|---:|
  | G7 today | 14,478 | — | — | 0 | 109 MiB (21.3%) |
  | G7 + data checks | 14,456 | 0 | 0 | 0 | 109 MiB (21.3%) |
  | **A_2000**: old and below 6.3 kept from 2,000 votes | 14,522 | 66 | 2 | 66 | 110 MiB (21.4%) |
  | **A_1000**: the same, from 1,000 votes | 14,634 | 178 | 6 | 178 | 111 MiB (21.6%) |
  | **A_500**: the same, from 500 votes | 14,822 | 366 | 16 | 178 | 112 MiB (21.9%) |
  | **B**: old-film rule removed | 15,299 | 843 | 62 | 178 | 116 MiB (22.6%) |
  | **C**: A_1000, plus films notable for their era | 16,558 | 2,102 | 855 | 178 | 125 MiB (24.4%) |
  | C variant, any one era signal (not sampled) | 21,224 | 6,768 | 3,410 | 178 | 160 MiB (31.2%) |
  | C variant, languages and views (not sampled) | 15,916 | 1,460 | 567 | 178 | 120 MiB (23.5%) |

  - Every row except "G7 today" removes those 22 films ("Removed vs G7" is 22 for all of them, including "G7 + data checks").
  - ***Mission: Impossible II*** (7,967 votes, WR 6.14) is kept by every candidate (A, B and C) and by none of the G7 rows.
  - **Of the 225 well-known films**, all candidates keep at most 178. The other **47 have quality below 5.0** and stay out everywhere, for example *Fantastic Four* (2015, WR 4.44), *Batman & Robin* (4.41), *The Last Airbender* (4.65) and *Death Note* (2017, 4.30).
  - **Where A and B add films:** almost all from 1970–2009, since the old-film rule only touches films over 25 years old. A_1000's 178: 1970s 9, 1980s 47, 1990s 100, 2000s 22.
- **Candidate C, "notable for its era":**
  - **Rule:** a film that fails the vote rule (or is old, below 6.3 and under 1,000 votes) gets in when **at least two of three** signals reach the median of films of its era that only just pass the vote rule today (G7 films with between 1× and 2× the votes they need).
  - **The three signals:** Wikipedia languages, English views in November 2026, and box office in USD (TMDB revenue ≥ $10k, else Wikidata).
  - **Era medians**, among those films that have the signal (`era_reference_medians`):

    | Era | Reference films | Languages | Views (Nov 2026) | Box office (share with one) |
    |---|---:|---:|---:|---:|
    | pre-1970 | 379 | 25 | 3,974 | $3.2M (38%) |
    | 1970s | 142 | 21 | 4,979 | $6.0M (39%) |
    | 1980s | 150 | 19 | 4,498 | $7.1M (65%) |
    | 1990s | 166 | 17 | 4,696 | $5.2M (68%) |
    | 2000s | 510 | 16 | 2,762 | $5.0M (60%) |
    | 2010s | 1,461 | 9 | 1,379 | $2.4M (39%) |
    | 2020s | 1,658 | 5 | 1,696 | $1.1M (24%) |

    Per-era thresholds are needed because languages pile up with age: in the 2010s, a film that only just passes has 9 languages, against 25 for a pre-1970 one.
  - **C's 2,102 additions:**
    - By era: pre-1970 129, 1970s 88, 1980s 237, 1990s 403, 2000s 196, 2010s 527, 2020s 522.
    - By country: ES 1,162, US 1,722, BO 872.
    - 855 (41%) are not in English. A's 6 of 178 are.
    - Examples from the sample: *The Black Hole* (1979, 588 votes; the owner said no), *Honeymoon in Vegas* (1992), *In Harm's Way* (1965), *Badhaai Do* (2022).
  - **The two variants were counted, not sampled:**
    - "any one of three" adds 6,768 films, three times as many as C, and comes close to an "any signal" gate;
    - "languages and views" (both Wikipedia, no box office) adds 1,460.
- **The owner's rating sample:** [rating_sheet.md](../../spikes/26-quality-signals/rating_sheet.md) (115 rows on 113 films, shuffled, groups hidden in [rating_key.json](../../spikes/26-quality-signals/rating_key.json), fixed seed 26):

  | Group | Films in the group | Sampled | What a "yes" means |
  |---|---:|---:|---|
  | A_1000 adds | 178 | 25 | A_1000 is right to add them |
  | B adds, A_1000 doesn't (old, below 6.3, 200–999 votes) | 665 | 20 | Just below A_1000's line: mostly "yes" means lower the line (A_500 or B) |
  | C adds beyond A_1000 | 1,924 | 40 | The era-notability rescue works |
  | Just below C (one of three signals only) | 4,666 | 20 | Mostly "no" means C's line is in the right place |
  | Removed from G7 (runtime 0) | 22 | 10 | Mostly "yes" means the runtime check costs good films |

  - **Target:** at least 80% "yes" on films a gate adds, and mostly "no" on the films just below its line. This is the agent's proposal; the owner may change it.
- **The owner's answers** (2026-12-17): all 115 rows, on 113 films (*Honeymoon in Vegas* and *Ebirah, Horror of the Deep* were drawn into two groups each), so the counts below are answers, not films ([ratings.py](../../spikes/26-quality-signals/ratings.py) → [ratings_report.json](../../spikes/26-quality-signals/ratings_report.json)).
  - The sheet asked for y / n / ?; the owner ticked boxes instead. A ticked box is read as yes and an empty one as no, so there is no "unsure". This reading is the agent's, not yet confirmed by the owner.

  | Group | Sampled | Yes | What it says |
  |---|---:|---:|---|
  | A_1000 adds | 25 | 20 (80%) | A_1000 meets the 80% target |
  | B adds, A_1000 doesn't | 20 | 13 (65%) | Below A_1000's vote line, "yes" drops: removing the old-film rule (B) admits more films the owner doesn't want |
  | C adds beyond A_1000 | 40 | 31 (78%) | The era rule is close to the target |
  | Just below C's line | 20 | 16 (80%) | **Not** "mostly no": the owner's "no" doesn't start at C's line |
  | Removed from G7 (runtime 0) | 10 | 9 (90%) | The runtime check costs good films |

  - **The owner said yes to 89 of the 115 (77%).** So no gate meets the second half of the target: on these films near G7's edge (115 answers, one rater), votes and notability don't predict the owner's "no". This supports "be generous": the gate admits, and the ranking judges.
- **What the 26 "no" answers have in common** ([ratings_analysis.py](../../spikes/26-quality-signals/ratings_analysis.py), [ratings_analysis_report.json](../../spikes/26-quality-signals/ratings_analysis_report.json)), checked against the owner's notes:

  | Answers on | Yes |
  |---|---:|
  | Older than 25 years | 51/70 (73%) |
  | Newer | 38/45 (84%) |
  | Old, a lead actor with star power ≥ 30 | 42/48 (88%) |
  | Old, star power < 30 | 9/22 (41%) |
  | Old, critic score ≥ 70 | 7/8 (88%) |
  | Old, critic score < 70 or none | 44/62 (71%) |
  | Old, effects-heavy genre (science fiction, fantasy, action, adventure, horror) | 31/44 (70%) |
  | Old, other genres | 20/26 (77%) |
  | Newer, Indian language (Hindi, Tamil, Telugu, Malayalam, Kannada, Bengali, Marathi, Punjabi) | 8/13 (62%) |
  | Newer, other languages | 30/32 (94%) |

  - **Star power** = for the 3 main actors of a film, the highest number of catalogue films (of the 51,414) in which that actor is in the top 5 of the credits. Among G7 films, the median is 25 and the top quarter starts at 41 (`star_power_g7_percentiles`). *Mission: Impossible II* scores 42 ([gate_d_report.json](../../spikes/26-quality-signals/gate_d_report.json), `mi2_star_power`).
  - **The notes hold for actors and critics.** Well-known actors make the clearest split (88% against 41%). Genre barely separates (70% against 77%), so no candidate uses it.
  - Among old films, "WR ≥ 6.3, or critic ≥ 70, or star power ≥ 30" keeps 52 answers, 45 of them yes (87%), and leaves out 18, 6 of them yes (33%).
  - **Two kinds of "no" are not about the gate:**
    - **Extreme content:** *Cannibal Holocaust* and *Salò, or the 120 Days of Sodom* are well known or acclaimed, so every candidate keeps them. Content warnings and the ranking deal with them.
    - **Indian-language films:** 5 of the 9 "no" among C's additions (*Laxmii*, *Samrat Prithviraj*, *Bewakoofiyaan*, *Hasee Toh Phasee*, *Bholaa*). See the owner's choice below.
- **Candidates D and E, built from the notes** ([gate_d.py](../../spikes/26-quality-signals/gate_d.py)):
  - **D:** C, but an old film below 6.3 needs a critic score ≥ 70 or star power ≥ 30 instead of 1,000 votes — and in both D and E the old-film rule applies to all films, including those admitted by the era rule (unlike C, where the era rule bypassed it). **D_core** is the same rule without the era rule.
  - **E:** D, but an old film with 1,000 votes or more also stays, as in A_1000. D alone drops 40 of A_1000's 178 films (`A_1000_adds_that_D_drops_count`), for example *Stuart Little*, *Moonraker* and *Mortal Kombat*, against "old and popular stay".
  - **"+ unknown runtime":** also keeps the 22 G7 films whose TMDB runtime is 0.
  - **The thresholds were chosen after the answers were seen.** 30 lies between G7's median star power (25) and its top quarter (41); 70 is a round "very good" critic score. No other values were tried for the gates.
    - The split barely depends on them ([ratings_analysis_report.json](../../spikes/26-quality-signals/ratings_analysis_report.json), `old_films_star_threshold_sweep`, 70 answers on old films): for star power from 15 to 35, the yes share is 80–89% at or above the line and 36–55% below it.
    - The critic line matters less: 8 answers on old films have a score of 70 or more (`old_films_critic_threshold_sweep`).
- **The era rule and films with few votes** (review round 1; `e_era_rule_admissions` in [gate_d_report.json](../../spikes/26-quality-signals/gate_d_report.json)):
  - 1,444 of E + unknown runtime's 2,017 additions get in through the era rule. They have few TMDB votes: median 75, minimum 10, below G7's own minimum of 20 for the newest films.
  - With so few votes, WR leans toward the mean (6.08), so the WR ≥ 5.0 floor barely judges them (the same effect as *The Anacondas* under G7, in "What we already know").
  - **122 of them have a raw TMDB average below 5.0**, 72 of them in an Indian language. The ones with the most votes include *The Runner* (2015, 199 votes, average 4.85, WR 5.10) and *Elektra Luxx* (2011, 172 votes, average 4.7, WR 5.01).
  - **The average check:** a film that gets in only through the era rule also needs a raw TMDB average of 5.0 or more. It keeps the other 1,322 of those films; the rated shares barely move (table below).
- **Every candidate on the owner's answers** ([gate_d_report.json](../../spikes/26-quality-signals/gate_d_report.json)). "Yes among kept" counts the rated answers on films a gate admits; "yes among left out" counts those on films it doesn't. G7 admits only the 10 runtime-0 films of the sample, since every other group was drawn from films it excludes:

  | Gate | Kept | Added vs G7 | Removed | Indian-language added | 225 well-known kept | Yes among kept | Yes among left out | Storage |
  |---|---:|---:|---:|---:|---:|---:|---:|---:|
  | G7 today | 14,478 | — | — | — | 0 | 9/10 (90%) | 80/105 (76%) | 109 MiB (21.4%) |
  | A_1000 | 14,634 | 178 | 22 | 0 | 178 | 20/25 (80%) | 69/90 (77%) | 111 MiB (21.6%) |
  | B | 15,299 | 843 | 22 | 0 | 178 | 41/58 (71%) | 48/57 (84%) | 116 MiB (22.6%) |
  | C | 16,558 | 2,102 | 22 | 571 | 178 | 59/75 (79%) | 30/40 (75%) | 125 MiB (24.4%) |
  | D_core | 14,989 | 533 | 22 | 0 | 138 | 35/41 (85%) | 54/74 (73%) | 113 MiB (22.1%) |
  | D | 16,433 | 1,977 | 22 | 567 | 138 | 58/69 (84%) | 31/46 (67%) | 124 MiB (24.3%) |
  | D + unknown runtime | 16,455 | 1,977 | 0 | 567 | 138 | 67/79 (85%) | 22/36 (61%) | 124 MiB (24.3%) |
  | E | 16,473 | 2,017 | 22 | 567 | 178 | 60/74 (81%) | 29/41 (71%) | 125 MiB (24.3%) |
  | E + unknown runtime | 16,495 | 2,017 | 0 | 567 | 178 | 69/84 (82%) | 20/31 (65%) | 125 MiB (24.4%) |
  | E + unknown runtime, no era rule for Indian languages | 15,928 | 1,450 | 0 | 0 | 178 | 64/74 (86%) | 25/41 (61%) | 120 MiB (23.5%) |
  | **E + unknown runtime + average check** (proposed) | **16,373** | **1,895** | **0** | 495 | 178 | **67/81 (83%)** | **22/34 (65%)** | 124 MiB (24.2%) |
  | E + unknown runtime + average check, no era rule for Indian languages | 15,878 | 1,400 | 0 | 0 | 178 | 62/72 (86%) | 27/43 (63%) | 120 MiB (23.4%) |

  - Storage here is kept films × 7.74 KiB. Question 5's `doc_size_report.json` uses each gate's own mean document size and skips the 22 runtime-0 films, so G7 is 21.3% there (still 7.74 KiB/film, counted over 14,456 documents instead of 14,478); other gates match or differ by at most 0.1 point (for example, "C variant, any one" in the first table is 31.2% at its 7.71 KiB/film mean vs 31.3% at 7.74 KiB).
  - **The shares compare gates on the same answers; they don't estimate a gate's overall yes share.** The groups were sampled at very different rates, from about 0.4% of the films just below C's line to 45% of the runtime-0 films.
  - **The proposed gate's 1,895 additions** by era: pre-1970 115, 1970s 80, 1980s 217, 1990s 360, 2000s 178, 2010s 475, 2020s 470. By country: ES 1,060, US 1,555, BO 773.
- **Why E, on equal terms.** Keeping runtime-0 films is independent of the gate: it adds the same 22 films to any of them, and the owner said yes to 9 of the 10 rated ones. With that change applied to every gate:

  | Gate + unknown runtime | Kept | Yes among kept | Yes among left out |
  |---|---:|---:|---:|
  | A_1000 | 14,656 | 29/35 (83%) | 60/80 (75%) |
  | B | 15,321 | 50/68 (74%) | 39/47 (83%) |
  | C | 16,580 | 68/85 (80%) | 21/30 (70%) |
  | E | 16,495 | 69/84 (82%) | 20/31 (65%) |

  - E leaves out the fewest films the owner wanted: 65% yes among those it leaves out, against 70–83%. Its "yes among kept" is within a few points of A_1000's and C's; on 35–85 answers per gate, such gaps don't separate the gates.
  - **So the choice rests on what the notes and the data support:** E keeps all 178 popular old films and *Mission: Impossible II*, follows the owner's notes on old films (actors and critics), and admits films a second audience watches (next point).
  - D + unknown runtime splits slightly better (85% and 61%), but drops 40 popular old films, against "old and popular stay".
  - **A second audience agrees that E's additions are watched** (Trakt's random sample, `trakt_watchers_quantiles` in [trakt_report.json](../../spikes/26-quality-signals/trakt_report.json)): the 95 sampled films E adds have a median of 1,016 Trakt watchers. This was measured before the average check, which would remove 5 of the 95. That is close to the 1,195.5 of the 184 sampled films G7 only just admits (1× to 2× the votes they need), and about six times the 173 of the films E leaves out (*n* = 1,333).
- **The owner's first choice: the average check.** Proposed by the agent: it applies "clearly bad films stay out" to films the WR floor can't judge, and removes 122 films. On the rated answers it changes little: 3 answers move to "left out" (2 of them yes), and the shares move from 82% and 65% to 83% and 65%. Without it, the gate is "E + unknown runtime" (16,495 films).
- **The owner's second choice: Indian-language films.** With the average check, the era rule admits 495 Indian-language films: 26% of the 1,895 additions, against 2.1% of G7 (311 of 14,478; `g7_indian_language`). Without the check it admits 567. The owner said yes to 8 of the 14 rated answers on Indian-language films, of any age (57%; [ratings_analysis_report.json](../../spikes/26-quality-signals/ratings_analysis_report.json)).
  - **Keep them** (the agent's proposal): the gate shouldn't encode one viewer's taste. The intent's language filter and the ranking can.
  - **Or leave them to the vote rule:** the last row of the table. 15,878 films (1,400 added), and the rated answers on films it keeps have the highest yes share (86%).
- **Limits:**
  - **In-sample:** the traits of D and E, their thresholds and the average check were all chosen after the answers came in, and the same 115 answers compare the candidates. The shares are optimistic; only a fresh sample can confirm them.
  - **Small samples:** 10–40 answers per group, and one rater.
  - **One critic line over two scales:** among the 8,609 films with both scores, the Rotten Tomatoes median is 71 and Metacritic's 60, so 70 is easier to reach on Rotten Tomatoes: 4,410 of them (51%) against 2,658 (31%) (`critic_scales`). Only 41 of E's additions depend on the critic line, 38 of them through Rotten Tomatoes. A separate line per source was not tested.
  - **Star power needs the credits of every catalogue film**, not only of the corpus (question 5).

### Question 5 · Size, cost and refresh

- **Size, re-measured with realistic documents:**
  - **Per film: 7.74 KiB, against the 7.2 KiB assumed so far (+7.5%).** The documents are built by the product's own mapping (`movie_from_bundle`, `movie_to_document`) from the real TMDB fields of every film ([doc_size.py](../../spikes/26-quality-signals/doc_size.py), [doc_size_report.json](../../spikes/26-quality-signals/doc_size_report.json)).
  - **Not real per film:**
    - the profile (one of spike 16's 300 real profiles, picked at random);
    - the vector (384 random floats: same size in BSON);
    - the streaming offers (assumed 2 per country).
  - **Measured:**
    - 21,312 of 21,334 unique gate films were built: `movie_from_bundle` skipped the 22 G7 films with runtime 0 (or missing), so G7's row in `doc_size_report.json` (`109.3 MiB`, `21.3%`) is counted over 14,456 documents rather than 14,478;
    - mean BSON size is 6,815–6,849 bytes per gate, and 6,815 bytes over all 21,312 documents built, of which 1,917 bytes are not the vector;
    - on local Atlas (MongoDB 8.0.38), the 16,558 C documents took 102,637,568 bytes of storage plus 450,560 bytes of the default `_id` index, for 113,243,807 bytes of BSON (ratio **0.91**).
  - **Estimated:** the vector index, using spike 09's HNSW estimate (≈ 1,696 bytes per film; not measured here).
  - **Excluded from these totals:** secondary indexes, the newly proposed `content_flags` field, and any persisted storage for catalogue-wide (~51k) gate inputs (credits/star power, Wikidata, page views).
  - **Totals per gate:** the storage column in question 4, from 109 MiB (21.3%) for G7 to 125 MiB (24.4%) for C. The proposed "E + unknown runtime + average check" is ≈ 124 MiB (24.2%, 16,373 films; [gate_d_report.json](../../spikes/26-quality-signals/gate_d_report.json)).
- **Growth:**
  - G7 admits ≈ 24.5 films a day (spike 16, one 5.3-day window).
  - **Not measured for A to E.** It needs two snapshots of the new signals.
  - A and B change only which old films are admitted, so their daily rate should stay close to G7's (a judgement, not measured). C, D and E also admit recent films through the era rule, so they should grow faster than G7 (not measured).
- **Profiling cost** (estimate): spike 16's measured tokens and price list give $1.03 via the Batch API ($2.06 standard) for G7's 14,478 films, so ≈ $0.0000711 per film (Batch).
  - The same cost is paid again after every profile-prompt change.

  | Gate | Batch | Standard |
  |---|---:|---:|
  | G7 + data checks | $1.03 | $2.06 |
  | A_1000 | $1.04 | $2.08 |
  | B | $1.09 | $2.18 |
  | C | $1.18 | $2.36 |
  | C variant, any one signal | $1.51 | $3.02 |
  | E + unknown runtime | $1.17 | $2.35 |
  | **E + unknown runtime + average check** (proposed) | **$1.16** | **$2.33** |
  | E + unknown runtime + average check, no era rule for Indian languages | $1.13 | $2.26 |

  - Every row is kept films × $1.03 / 14,478 (Batch), and twice that at standard price. The E rows are in [gate_d_report.json](../../spikes/26-quality-signals/gate_d_report.json) (`profiling_usd_estimate`); the others are computed from the counts in question 4 the same way.

- **Refresh, measured over 29.3 days** ([refresh.py](../../spikes/26-quality-signals/refresh.py), [refresh_report.json](../../spikes/26-quality-signals/refresh_report.json)): spike 16's Wikidata pull (2026-11-16) against this one (2026-12-15), on 37,200 films in both.
  - **2.18%** of the films changed in any signal: Rotten Tomatoes values 1.81%, Metacritic 0.69%, award and nomination counts 0.08% each.
  - 312 films (0.84%) gained a Rotten Tomatoes score.
  - The two pulls were keyed differently (IMDb ID, then TMDB ID), so this over-counts edits.
  - **So a monthly refresh is enough for critic scores and awards.**
  - **Not measured:** how fast the era rule's own inputs change. The comparison covers only Rotten Tomatoes, Metacritic, awards and nominations, not the Wikipedia language count or box office, and page views were read for one month only (November 2026). So how often a film's era-rule result flips from month to month is unknown.
- **Extra work in the daily job:**
  - **TMDB budget and revenue:** 0 extra calls (same per-film call).
  - **Wikidata:** one bulk pass, monthly, plus new catalogue films, for the **whole catalogue**: the era rule needs Wikipedia languages and box office, and the old-film rule needs critic scores, for films outside the corpus. Measured: 920 s for all 51,414 films.
  - **Page views:** needed by the era rule (C, D and E). The rule decides on films **outside** the corpus, so it needs views for the whole catalogue, not only for admitted films.
    - The monthly dump costs a 3.86 GB download and ≈ 21 minutes of parsing on this laptop (measured while the TMDB details fetch was also running), heavy for a free host.
    - The per-article API: ≈ 3.25 h for the catalogue's 38,996 articles (estimate, at the documented 200 per minute; question 1), once, and again whenever all views are refreshed.
    - Then new catalogue films only: ≈ 100 calls a day (estimate, from the crawl's ≈ 101.7 new films a day).
  - **Credits, for star power:** the product's per-film TMDB call already includes credits ([tmdb_mapping.py](../../src/watch_tonight/infra/tmdb_mapping.py)), but star power counts actors across the **whole catalogue**, so every catalogue film needs that call, not only admitted films.
    - Once: measured 44,690 calls in 2,276.6 s with 24 workers, ≈ 38 minutes, while the page-view parse was also running ([tmdb_details_stats.json](../../spikes/26-quality-signals/tmdb_details_stats.json)); for all 51,414 films ≈ 44 minutes at the same rate (estimate).
    - Then ≈ 100 calls a day for new catalogue films (estimate).
    - **6-month TMDB caching limit:** if raw credits for all ~51k films are retained, TMDB's terms require re-fetching them at least every 6 months ([architecture §4](../architecture.md#4-offline-pipeline); larger than the current ≈ 14.5k calls / ≈ 10 min for admitted films only).
    - **Keying:** this spike keyed `star_power` by actor display name (`ratings_analysis.py`) because `tmdb_details.py` dropped TMDB person IDs, which merges distinct actors who share a name. `feat-020` should key star power by TMDB person ID instead.

### Question 6 · Ranking inputs (proposal only)

- **Proposal** (weights are tuned later, in feat-022):

  | `acclaim_preference` | Quality input | Popularity input | When values are missing |
  |---|---|---|---|
  | `crowd_pleaser` | TMDB WR (audience opinion) | TMDB votes, higher is better (log scale) | None: both cover 100% |
  | `critically_acclaimed` | Critic score (Metacritic, else Rotten Tomatoes), with the awards count as a small bonus | None. Critics barely correlate with reach (question 3), so popularity would dilute the preference | No critic score (28.4% of G7 films; 76.1% of all 2020s films): use the film's TMDB WR percentile in the corpus in its place, so a missing score is never read as a bad one |
  | `hidden_gem` | TMDB WR, or the critic score when present | Fewer votes than the median for its era is better | As for `critically_acclaimed` |
  | `any` | TMDB WR (as now) | Small weight on votes (as now) | — |

  - The coverage figures in that table come from question 2 (critics: 71.6% of G7 films; 23.9% of 2020s films).
- **Optional candidate to test in `feat-022`: `star_power` (owner, 2026-12-17).** Under Option B (admitted-corpus star power), every admitted movie already stores its top 5 cast, so storing `star_power` on every `movies` document costs zero extra API calls (one MongoDB aggregation). Inside G7 (*n* = 14,478, measured read-only from `data/signals.jsonl` and `data/tmdb_details.jsonl`), `star_g7` correlates only moderately with `vote_count` (0.47 overall; 0.35 on old films > 25y) and `popularity` (0.39 overall; 0.34 old), and −0.05 with WR — so it is not redundant with reach. `feat-022` should test a small weight on `star_power` for `any` and `crowd_pleaser` on the golden set, and leave it **off** for `hidden_gem` and `critically_acclaimed` (so recognizable casts don't push out indie/foreign films with unknown actors).
- **Not proposed as ranking inputs:**
  - Revenue, box office, page views and Wikipedia languages repeat TMDB votes (question 3).
  - Budget measures spending.
  - TMDB popularity is already a current-interest signal for every film.
  - Trakt's rating repeats TMDB's quality score (0.84) and its watchers repeat TMDB votes (question 3). Its policy also forbids *"a reusable copy of Trakt's catalog"* (question 1), which a stored per-film field could become.

### Question 7 · Content in the search

- **Answer:**
  - **Exact mirror fields do the work for facts.** Matching names (director, cast) and a short list of keyword flags exactly raised the content requests from 1.19 to 1.76 relevance (scale 0–2). Profile vectors alone found **no** Christopher Nolan or Meryl Streep film.
  - **Content in the vector text: no clear gain (7a).** Adding genres and keywords to the profile moved the means by less than the judge's noise, while moving single requests a lot in both directions. Adding a premise sentence lowered mood requests by 0.10. So the vector text stays profile-only ([decision record 0007](../decisions/0007-embeddings-fastembed-profile-template.md) unchanged).
  - **Genres are a boost, not a filter (7b).** The intent never marked a genre as required in 22 requests. A hard filter on the named genres removed 19 films the judge found relevant; a boost did as well or better. No request insisted on a genre, so the "required" path was never exercised.
- **Step 0 ($0, [pool_check.py](../../spikes/26-quality-signals/pool_check.py), [pool_check_report.json](../../spikes/26-quality-signals/pool_check_report.json)):** spike 16's 300-film pool has few or no matches for several draft requests.
  - The counts come from rough rules over TMDB genres, keywords, directors and cast; they are not judgements:

    | Request | Matches in the pool |
    |---|---:|
    | something based on a true story | 22 |
    | an action movie that critics liked | 13 |
    | a heist movie | 5 |
    | a courtroom drama | 5 (rough; includes *Aliens*) |
    | a time-travel movie | 4 |
    | a sports underdog story | 4 |
    | a horror comedy | 4 |
    | a movie with Meryl Streep | 3 |
    | a Christmas movie for the family | 2 |
    | a Christopher Nolan film | **0** |

  - So the pool can't test "a Christopher Nolan film" at all, and tests the Christmas, Meryl Streep and courtroom requests on 2–3 films.
- **Step 1: a larger pool** (owner, 2026-12-17: "I don't mind to spend a bit to have this right"). [q7_content.py](../../spikes/26-quality-signals/q7_content.py) `profile` picked up to 30 films per content request from E's corpus ("E + unknown runtime", 16,495 films; outside spike 16's pool; seed 26), matched by similar rough rules (`SELECT` in the script, which differs from the pool check's rules for some requests), and profiled them with spike 16's base prompt: **280 films, 0 errors, $0.040** ([q7_profile_stats.json](../../spikes/26-quality-signals/q7_profile_stats.json)).
  - E has only 12 Christopher Nolan films, so that request has 12; every other request picked 30 (two films matched two requests and were deduplicated by `picked.setdefault`, leaving 280 instead of 282).
  - The test pool is **580 films**: spike 16's 300 and these 280.
- **Step 2: the comparison** (`eval`, $0.012):
  - **Requests:** spike 16's 12 mood requests and the 10 draft content requests (the owner kept the draft list).
  - **Intent:** spike 16's v1 intent plus five content fields: `genres_required`, `genres_preferred`, `directors`, `cast`, and `content_flags`, a closed list (`based_on_true_story`, `christmas`, `time_travel`, `heist`, `courtroom`, `sports`). Each flag is a rule over the film's TMDB keywords.
  - **Seven methods.** Each returns its top 5 after spike 16's hard filters (runtime, intensity, warnings, years, audience, language), ordered by vector similarity only (no quality or popularity score):

    | Method | Movie vector text | Exact fields |
    |---|---|---|
    | P (today) | profile | none |
    | PC | profile + genres + the first 10 keywords | none |
    | PCO | PC + the overview's first sentence | none |
    | FN | profile | directors, cast and flags as filters; genres ignored |
    | FH | profile | FN + every named genre as a filter |
    | FB | profile | FN + required genres as a filter, preferred genres as a boost (+0.05 similarity each) |
    | FB_PC | PC | as FB |

  - **Judge:** spike 16's blind judge (relevance 0–2) scores the union of all methods' results, shuffled, **twice**. 35 of the 224 judged items (16%) got different scores in the two passes. The table shows the mean of the top 5; an empty slot counts 0.
- **Results** ([q7_report.json](../../spikes/26-quality-signals/q7_report.json), `relevance_at5`):

  | Method | 12 mood requests | 10 content requests |
  |---|---:|---:|
  | P (today) | 1.233 | 1.190 |
  | PC | 1.292 | 1.220 |
  | PCO | 1.133 | 1.190 |
  | FN | 1.233 | **1.760** |
  | FH | 1.275 | 1.750 |
  | **FB** | **1.333** | 1.750 |
  | FB_PC | 1.308 | 1.690 |

- **Per content request** (sum of the top 5's relevance, out of 10; `per_request`):

  | Request | P | PC | FN | FB | Exact field the intent used |
  |---|---:|---:|---:|---:|---|
  | a Christopher Nolan film | 0 | 0 | 10 | 10 | `directors` |
  | a movie with Meryl Streep | 0 | 0 | 8.5 | 8.5 | `cast` |
  | something based on a true story | 2 | 6 | 10 | 10 | flag `based_on_true_story` |
  | a heist movie | 8 | 9 | 10 | 10 | flag `heist` |
  | a courtroom drama | 9.5 | 8 | 9.5 | 9.5 | flag `courtroom` |
  | a time-travel movie | 9 | 8 | 9 | 8 | flag `time_travel` |
  | a Christmas movie for the family | 8.5 | 9.5 | 8.5 | 9 | flag `christmas` |
  | a sports underdog story | 7.5 | 8.5 | 7.5 | 7.5 | flag `sports` |
  | a horror comedy | 8.5 | 6 | 8.5 | 8.5 | genres only |
  | an action movie that critics liked | 6.5 | 6 | 6.5 | 6.5 | genre only; the intent has `acclaim_preference`, which `eval` ignores (ranks by similarity only) |

  - The profile vectors already find time travel, courtroom, Christmas, sports and horror comedy (7.5–9.5 of 10). They miss **people** completely, and mostly miss **"based on a true story"**, which describes a film's source, not its mood.
  - "Critics liked" needs the ranking's quality input (question 6, `critically_acclaimed`), which this test leaves out.
- **7a · Dilution (content in the vector text):**
  - The pass condition: content requests improve, and mood requests drop by no more than the judge's noise (≈ 0.1, [spike 16's estimate](16-recommendation-signals-and-ranking.md#q3-mirror-schema-v1-queryintent--movies--moviesprofile) from 57 pairs judged twice; this spike's two passes disagreed on 35 of 224 items). PC meets the second part (mood +0.06), not the first (content +0.03, within the noise).
  - PC moves single requests a lot, in both directions: "Movie night with my kids" 2.5 → 8 and "based on a true story" 2 → 6, but "a feel-good movie" 8.5 → 6 and "a horror comedy" 8.5 → 6 (out of 10).
  - PCO, with the premise, lowers mood requests by 0.10.
  - **So:** the vector text stays profile-only, and facts go into exact fields.
- **7b · Genres, filter or boost:**
  - In all 22 requests, the intent put named genres in `genres_preferred` and never in `genres_required`, as its prompt asks unless the text insists ("only horror").
  - A filter on every named genre (FH) removes **19 films the judge found relevant** (15 in mood requests, 4 in content requests; `relevant_lacking_named_genre`). It left 3 films for "a slow-burn sci-fi mystery" (1 of 10, against 3.5 without it) and 1 film for "a Korean thriller".
  - The boost (FB) is the best method on mood requests: 1.333 against 1.233 for P, a gain at the judge's noise level. It helped where the request names a genre clearly: "a hidden gem horror movie" 7 → 9, "Quiero llorar con una historia de amor…" 5.5 → 9, "a classic 80s adventure movie" 7 → 8.5. It cost a little on two: the sci-fi mystery 3.5 → 3 and the 90s neo-noir 8 → 7.5.
  - **Rule (proposed; only half tested):** a named or implied genre is **preferred** (boost). It is **required** (filter) only when the text insists ("only horror", "it has to be a western").
    - **Not tested:** no request insisted on a genre, so the intent never filled `genres_required` and the required-genre filter never ran. Only one boost size (+0.05) was tried.
  - **Words with no TMDB genre** (the intent added no genre for them, so they stay in the semantic description): "light", "feel-good", "slow-burn", "single-location", "submarine", "neo-noir", "twist ending", "hidden gem". "Heist", "courtroom", "true story", "time travel", "Christmas" and "underdog" became flags, with a nearby genre as preferred (heist → Crime; courtroom and underdog → Drama; Christmas → Family; time travel → Science Fiction).
- **7c · Which fields become exact mirror fields:**
  - **Directors and main cast**, as TMDB credits them: needed, since vectors can't find people.
  - **Keyword flags**, a closed list from TMDB keywords. `based_on_true_story` is needed; `heist` helps a little. `time_travel`, `courtroom`, `christmas` and `sports` add nothing here, because the profile already captures them. They cost nothing to mirror, but each one filters out films that lack the keyword (see "Limits").
  - **Genres**, already in TMDB's data: a boost when preferred, a filter when required.
  - **The intent** expresses them in the five fields above. The prompt addition is `UNDERSTAND_V2` in [q7_content.py](../../spikes/26-quality-signals/q7_content.py).
- **Limits:**
  - **A dense pool.** Among the 580 films, each content request with an exact field has 12–75 films left after it (2–13%; `pool_sizes` in [q7_report.json](../../spikes/26-quality-signals/q7_report.json)). In E's corpus, matches are rarer: for example 175 time-travel films (outside spike 16's pool) and 12 Nolan films among 16,495 ([q7_profile_stats.json](../../spikes/26-quality-signals/q7_profile_stats.json)). With more films competing, vector-only search will likely do worse than here, and exact fields matter more (a judgement, not measured).
  - **The flags' recall is not measured.** The new films were picked with the same keyword rules the flags use, so the test shows that the flags are precise, not that they find every matching film. A true story whose TMDB keywords lack "based on true story" is invisible to the flag.
  - **One judge**, the same model as the profiles; 22 requests; ranking by similarity only. Differences under ≈ 0.1 are noise (spike 16's estimate).
  - **Limited metadata sent to the judge.** Each film line in `q7_content.py` (lines 339–344) contains only `tmdb_id`, title (year), language and the first 300 characters of the overview — no directors, cast, genres or critic scores. For "a movie with Meryl Streep", all 5 `FN`/`FB` results feature Streep, yet *The Ant Bully* (2006) scored 0.5 instead of 2 (giving 8.5/10), and "an action movie that critics liked" relied on the judge's parametric memory.
  - **Empty semantic description on a pure exact-field request.** For "a movie with Meryl Streep", `UNDERSTAND_V2` emitted `semantic_description: ""` (`data/q7_details.json`), so every method embedded `""` — a concrete edge case for `feat-031` to handle when a request specifies only exact fields.

## Summary and proposed changes (owner review)

**Owner decisions (2026-12-17, after cross-tool review):**
- **Gate & average check:** approved `"E + unknown runtime + average check"`, with **Option B** for star power below (replaces catalogue-wide `star_all ≥ 30`).
- **Star power (Option B — admitted-corpus only):** fetching credits for all 51,414 catalogue films is skipped as overkill. Instead, count top-5 cast appearances across the **already-admitted** corpus only (whose credits `tmdb_mapping.py` already fetches) and fetch credits only for the candidate old-mediocre films that pass floor + reach and fail both `votes ≥ 1,000` and `critic ≥ 70` (**720 films** here, ≈ 37 s at 19.6 calls/s, instead of ~35,000 extra calls / ~44 min and 6-month re-fetches of ~51k). On G7, `star_g7` has median 14 and p75 28; threshold **`≥ 15`** keeps **16,267 films** (+1,789 vs G7, 0 removed, 493 Indian-language added, 178/225 well-known kept, *Mission: Impossible II* kept; ≈ 123.0 MiB / 24.0% of M0; ≈ $1.16 Batch / $2.31 standard). Rated shares (in-sample): 64/75 (85.3%) yes/kept, 25/40 (62.5%) yes/out across all 115 answers; **59/66 (89.4%)** yes/kept, 22/35 (62.9%) yes/out excluding the 14 Indian-language answers (computed read-only from `data/signals.jsonl` and `data/tmdb_details.jsonl` without re-running `gate_d.py`; full output in [feat-026.md](../handoffs/feat-026.md#verification-evidence)). In `feat-020`, key actor counts by **TMDB person ID** (not display name) over the `movies` collection.
- **Indian-language films:** keep them under the exact same rules as every other film (no language exclusion).
- **Checkboxes:** `[x]` = yes, `[ ]` = no; treat the 14 Indian-language answers as **unsure** when interpreting the sheet (the 101-answer counts above exclude them).
- **Committed examples:** keep `rating_sheet.md`, `rating_key.json`, and `gate_d_report.json` committed as-is ([conventions.md](../conventions.md) updated to allow small human-rated evaluation samples).
- **All other agent decisions** (in [feat-026.md](../handoffs/feat-026.md)): approved.

*(The numbered summary below retains the original spike proposal, Option A with catalogue-wide `star_all ≥ 30` = 16,373 films, so every figure stays matched to the committed `gate_d_report.json`.)*

1. **Signals (questions 1–3):**
   - **For every film:** TMDB's quality score (audience opinion) and votes (reach), as today.
   - **For the ranking, when present:** one critic score (Metacritic, else Rotten Tomatoes) and the awards count, from Wikidata (CC0), internal only, as spike 16 decided. The critic score also admits old films in the gate (70 or more).
   - **For the gate only:** the three era signals (Wikipedia languages, English Wikipedia views, box office in US dollars), the raw TMDB average (the average check) and star power, from TMDB credits.
   - **Not used:** Trakt (it repeats TMDB), budget (it measures spending), MovieLens, OMDb, Letterboxd and IMDb. Wikidata box office is only a fallback for TMDB revenue, which it repeats.
2. **Gate (question 4), the agent's proposal: "E + unknown runtime + average check"**, 16,373 films (1,895 more than G7, none removed). It keeps *Mission: Impossible II* and every well-known old film with WR ≥ 5.0. It admits an old film with a mediocre rating only when it is popular, acclaimed by critics, or led by a well-known actor, following the owner's notes.
   - **The owner's choices:** the average check (without it: 16,495 films); and whether to keep the 495 Indian-language films the era rule admits (the agent's proposal) or leave them to the vote rule (15,878 films).
3. **Size and cost (question 5):** ≈ 124 MiB (24.2% of the free tier). Profiling costs ≈ $1.16 with the Batch API ($2.33 standard), paid again after each profile-prompt change. New ingest work, all for the whole catalogue:
   - Wikidata: one bulk pass a month (≈ 15 minutes, measured), for the era signals, critic scores and awards;
   - page views: ≈ 3.25 h once, then ≈ 100 calls a day, plus a full refresh at a rate not yet known (estimates);
   - TMDB credits, for star power: ≈ 44 minutes once, then ≈ 100 calls a day (estimates), plus a full re-fetch every 6 months if raw credits are retained (TMDB caching limit; key by TMDB person ID, not display name).
4. **Ranking inputs (question 6):** the proposal table, for feat-022 to tune.
5. **Content in the search (question 7):**
   - directors, main cast and a closed list of keyword flags become exact mirror fields;
   - the intent gets five content fields;
   - a named genre is preferred (a boost) unless the text insists (the "required" path is proposed, not tested);
   - the vector text stays profile-only.

**Proposed changes for later tasks.** This spike changes no decision record and no architecture text itself:

| Where | Change | Applied by | From |
|---|---|---|---|
| [Decision record 0008](../decisions/0008-corpus-gate-and-hybrid-ranking.md), [architecture §4](../architecture.md#4-offline-pipeline) | The corpus gate becomes "E + unknown runtime + average check", or a variant, after the owner's choices. A runtime of 0 means unknown: such a film fails any maximum-runtime limit instead of being excluded. **P3 note:** `movie_from_bundle` currently rejects `runtime == 0`, while [limits.py](../../src/watch_tonight/domain/limits.py) (`_breaks_runtime`) and [mongodb.py](../../src/watch_tonight/infra/mongodb.py) (`build_prefilter`) currently treat `0` as passing `<= max_runtime`; allowing unknown runtime requires updating all three (plus any deterministic evals that check runtime) or storing `runtime: None` instead of `0` | `feat-020` (ingest) | Question 4 |
| [Architecture §4](../architecture.md#4-offline-pipeline) and [§5](../architecture.md#5-data-model-mongodb-v1) | The ingest collects Wikipedia languages, English Wikipedia views, box office and critic scores for the whole catalogue; Wikidata refreshes monthly. For star power (**Option B**, owner 2026-12-17), count top-5 cast appearances across the **already-admitted** `movies` collection (keyed by TMDB person ID, not display name) and fetch credits only for candidate old-mediocre films failing `votes ≥ 1,000` and `critic ≥ 70` (no 51k-wide credits fetch) | `feat-020` | Questions 1, 4 and 5 |
| `feat-021` | Enrich ≈ 16.4k films (≈ $1.16 with the Batch API) | `feat-021` | Question 5 |
| [Decision record 0005](../decisions/0005-closed-vocabulary-mirror-schema.md), [architecture §3 step 2](../architecture.md#step-2-understand) and [§5](../architecture.md#5-data-model-mongodb-v1) | Mirror fields `directors`, `cast` and `content_flags`. Intent fields `genres_required`, `genres_preferred`, `directors`, `cast` and `content_flags`. A preferred genre boosts; a required one filters | `feat-031` (content limits) | Question 7 |
| [Decision record 0007](../decisions/0007-embeddings-fastembed-profile-template.md) | No change: the vector text stays profile-only | `feat-019` (profile design) | Question 7 |
| Ranking ([architecture §3 step 4](../architecture.md#step-4-check-and-rank-candidates)) | Quality and popularity inputs for each acclaim preference; also test a small `star_power` weight as a candidate input for `any` / `crowd_pleaser` (not `hidden_gem` / `critically_acclaimed`) | `feat-022` | Question 6 |

**Still open:**
- how fast E admits films each day (it needs two snapshots of the new signals);
- how often the era rule's inputs (Wikipedia languages, box office, views) change, so how often they need refreshing;
- whether the shares behind the gate choice hold on a fresh sample (they are in-sample);
- whether one critic line of 70 is right for both Metacritic and Rotten Tomatoes;
- whether the keyword flags miss films whose TMDB keywords lack the flag (their recall);
- the required-genre filter and the boost size, with requests that insist on a genre ("only horror"); the extraction eval (feat-032) can cover the intent side;
- the vector index size per film (spike 09's estimate, not measured here).
