---
id: feat-026
type: spike
status: questions ready   # draft -> questions ready (owner, 2026-11-21) -> answered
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

**Status (2026-12-15, Windows, session 1 of 2):**
- Questions 1, 2, 3, 5 and 6 are answered.
- Question 4 has its candidates measured, but the conclusion waits for the owner's ratings.
- Question 7 has not run: only a $0 check of the test pool was done.

**Evidence:** throwaway scripts in [`spikes/26-quality-signals/`](../../spikes/26-quality-signals/).
- **Committed:** the scripts and their `*_report.json` / `*_stats.json` outputs, plus the rating sheet and its key.
- **Gitignored** (`data/`, Windows laptop only; [conventions](../conventions.md)): the TMDB details, the Wikidata pull, the page-view dump and its extract, and the per-film joined table `signals.jsonl`.
- **Inputs:** every figure uses spike 16's 2026-11-16 catalogue of **51,414 usable films** (poster and overview; `spikes/16-recommendation/data/catalog.jsonl`). The TMDB details and the Wikidata data were fetched on 2026-12-15.
- **Baseline check:** with pinned constants, the shared code reproduces every G7 figure in "What we already know":
  - 14,478 kept;
  - 25,575 / 9,692 / 843 / 826 by exclusion reason;
  - 1,129 films excluded by rating only, 225 of them with ≥ 1,000 votes.
- **Cost: $0.** There were no LLM calls. TMDB, Wikidata and Wikimedia are free.

### Question 1 · Sources and licences

- **Finding:** three free sources are usable now: TMDB (already used), Wikidata and Wikipedia page views.
  - Trakt is usable by its terms, but was **not measured**: it needs an app key from the owner.
  - MovieLens, OMDb and Letterboxd are ruled out.
- **Terms**, quoted from the pages, all read on 2026-12-15:

  | Source | What it gives | Terms (quoted) | How we get it, limits | Changes |
  |---|---|---|---|---|
  | **TMDB** | Rating, votes, daily popularity; **budget and revenue** in the same per-film call the ingest already makes | *"The license in Paragraph 1.A above does not permit any commercial use of TMDB, the TMDB APIs, or TMDB Content."* ([API terms](https://www.themoviedb.org/api-terms-of-use), *"last updated on: October 20, 2023"*). Storage and attribution: [spike 08](08-tmdb-and-providers.md), question 1–2 | Per film: 0 extra calls for budget and revenue. With credits, keywords and release dates, one timed call took 1.2 s and 87 KB ([console_log.md](../../spikes/26-quality-signals/console_log.md)), so 24 workers were used; they sustained 19.6 calls/s ([tmdb_details_stats.json](../../spikes/26-quality-signals/tmdb_details_stats.json)) | Votes, popularity: daily. Budget, revenue: rarely (not measured) |
  | **Wikidata** | Rotten Tomatoes %, Metacritic, awards, nominations, box office, Wikipedia language editions | *"All structured data (i.e. the main, Property, Lexeme, and EntitySchema namespaces) is released into the public domain under Creative Commons Zero."* ([Licensing](https://www.wikidata.org/wiki/Wikidata:Licensing), raw page text) | Bulk SPARQL keyed by TMDB ID: 129 queries of 400 films, 920 s for all 51,414 films; 3 retries (one 429, one 502, one cut response), 0 failed ([wikidata_stats.json](../../spikes/26-quality-signals/wikidata_stats.json)). Limits: *"One client (user agent + IP) is allowed 60 seconds of processing time each 60 seconds"*, *"access to the service is limited to 5 parallel queries per IP"* ([user manual](https://www.mediawiki.org/wiki/Wikidata_Query_Service/User_Manual)) | Slow: see question 5 |
  | **Wikipedia page views** | Views per article, per day or month | *"All Analytics datasets are available under the Creative Commons CC0 dedication."* ([dump readme](https://dumps.wikimedia.org/other/pageview_complete/readme.html)) | **Monthly dump:** `pageviews-202611-user.bz2` is 3,856,644,062 bytes. Downloaded in 763 s ([console_log.md](../../spikes/26-quality-signals/console_log.md)) and filtered in 1,279 s on this laptop ([pageviews_stats_202611.json](../../spikes/26-quality-signals/pageviews_stats_202611.json)). **Per-article API:** *"Unauthenticated bot requests with a compliant User-Agent"* get 200 requests a minute ([rate limits](https://www.mediawiki.org/wiki/Wikimedia_APIs/Rate_limits), edited 8 November 2026), so ~3.3 h for our 38,996 articles (estimate) | Monthly |
  | **Trakt** (not measured) | Ratings, watcher counts | *"Standard API access is free for commercial and noncommercial use."* *"You may combine Trakt ratings with other sources into your own score."* *"Caching does not permit building a reusable copy of Trakt's catalog"* ([API use policy](https://developer.trakt.tv/docs/api-use-policy), updated October 20, 2026) | Needs a Client ID: *"Creating an app requires a verified GitHub account."* ([create an app](https://developer.trakt.tv/docs/create-an-app)). Limit: *"UNAUTHED_API_GET_LIMIT \| Client ID + public IP \| GET \| all \| 500 calls every 5 minutes"* ([rate limits](https://developer.trakt.tv/docs/rate-limiting)), so ~8.6 h for one call per film on 51k films (estimate) | — |
  | MovieLens (ruled out) | Ratings | *"We typically do not permit public redistribution"*; the latest dataset was *"Last updated 9/2018"* ([MovieLens](https://grouplens.org/datasets/movielens/)) | — | Stale |
  | OMDb (ruled out) | Per-film metadata | *"All content licensed under CC BY-NC 4.0"* ([OMDb](https://www.omdbapi.com/)); free key: *"FREE! (1,000 daily limit)"* ([API key](https://www.omdbapi.com/apikey.aspx)), so 52 days for one pass over 51k films | — | — |
  | Letterboxd (ruled out) | — | *"At this time we are not granting access for data-analysis, visualization or recommendation projects"* ([API](https://letterboxd.com/api-beta/)) | — | — |

  - Not checked: Box Office Mojo, The Numbers, JustWatch, Simkl.
- **Attribution:**
  - TMDB: unchanged, as in spike 08.
  - Wikidata and Wikimedia (CC0): require none. A credit line is a courtesy.
  - Trakt, if it is ever used: *"[App name] uses Trakt but is not endorsed or certified by Trakt"*.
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
  | – Rotten Tomatoes % only | 36.0% | 30.6% | 27.7% | 40.3% | 48.1% | 47.0% | 40.6% | 23.7% | 42.2% | 36.6% | 41.3% | 71.3% | 22.2% |
  | – Metacritic only | 17.0% | 5.9% | 8.6% | 16.6% | 23.2% | 31.8% | 16.9% | 14.7% | 22.5% | 17.3% | 25.1% | 48.9% | 4.5% |
  | Box office, TMDB revenue or Wikidata (commercial reach) | 26.9% | 14.7% | 15.7% | 35.3% | 40.1% | 39.4% | 27.2% | 21.9% | 32.6% | 26.3% | 33.5% | 61.1% | 13.5% |
  | – TMDB revenue > 0 | 26.0% | 13.5% | 14.8% | 34.2% | 39.5% | 38.6% | 26.1% | 21.5% | 31.5% | 25.5% | 32.7% | 59.8% | 12.8% |
  | – Wikidata box office in USD | 7.2% | 4.0% | 5.5% | 12.0% | 11.7% | 11.1% | 8.0% | 3.3% | 10.3% | 7.0% | 11.6% | 20.7% | 1.9% |
  | Award nominations ≥ 1 (notability) | 9.7% | 15.5% | 9.6% | 15.4% | 14.6% | 12.2% | 8.1% | 4.5% | 13.3% | 8.7% | 10.3% | 19.1% | 6.0% |
  | Awards received ≥ 1 (notability) | 7.7% | 10.0% | 8.1% | 10.3% | 12.8% | 9.9% | 6.6% | 4.4% | 10.5% | 6.9% | 7.5% | 15.5% | 4.7% |

  - **Join rates:**
    - 46,766 films (91.0%) have a Wikidata item and 38,997 (75.8%) an English Wikipedia article.
    - 38,963 of the 38,996 article titles we looked up had views in November.
    - TMDB details exist for 51,413 films: one film returned 404.
    - 360 films have a TMDB revenue between $1 and $9,999. These look like data errors, and gate candidate C ignores revenue below $10k.
  - **Critics on G7 compared with spike 16:** 71.6% here, 69.8% in [critics_report.json](../../spikes/16-recommendation/critics_report.json). The pull is a month later and keyed by TMDB ID instead of IMDb ID.
  - **Coverage limits:** Rotten Tomatoes counts the Tomatometer only (method `Q108403393` or unstated). Box office counts only amounts in US dollars.
- **What this changes:** a signal can't **exclude** a film when it is missing, because most films have no critic score, box office or award. Only TMDB votes and rating apply to every film. Wikipedia languages and views can **admit** a film the vote rule misses (question 4, candidate C), never exclude one.

### Question 3 · Distinctness

- **Finding:** the signals form three groups. Within a group they repeat each other.
  1. **Reach**: TMDB votes and popularity, revenue, Wikidata box office, Wikipedia languages and English views. Their pairwise rank correlation is 0.63–0.98, and 13 of the 15 pairs fall between 0.65 and 0.79.
     - Wikipedia languages behave like reach (0.72 with TMDB votes), not like a separate "cultural notability" signal.
     - Budget correlates with this group (0.55–0.77), but it measures spending, not how many people saw a film.
  2. **Critics**: Rotten Tomatoes and Metacritic correlate at 0.92, so they are one signal.
  3. **Audience opinion**: TMDB's quality score (WR).
  - Critics relate to audience opinion (0.56–0.58) and a little to awards (0.28–0.43), but not to reach: −0.27 to +0.11 with every reach signal and budget.
  - Awards and nominations relate weakly to everything (at most 0.51, between themselves), most to Metacritic (0.40–0.43).
- **Spearman rank correlation** ([signals_report.json](../../spikes/26-quality-signals/signals_report.json), `spearman`). Each pair is measured on the films that have both signals; *n* is in the report, between 3,698 and 51,414. Awards and nominations count 0 for films that have a Wikidata item but no award.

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

### Question 4 · The gate (candidates measured; conclusion waits for the owner's ratings)

- **Every candidate** keeps the quality floor (WR ≥ 5.0) and adds the admission data checks (runtime > 0, at least one genre).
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

  - Every candidate except "G7 + data checks" also removes those 22 films. "Removed vs G7" is 22 for all of them.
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
    - Examples from the sample (not yet rated): *The Black Hole* (1979, 588 votes), *Honeymoon in Vegas* (1992), *In Harm's Way* (1965), *Badhaai Do* (2022).
  - **The two variants were counted, not sampled:**
    - "any one of three" adds 6,768 films, three times as many as C, and comes close to an "any signal" gate;
    - "languages and views" (both Wikipedia, no box office) adds 1,460.
- **The owner's rating sample:** [rating_sheet.md](../../spikes/26-quality-signals/rating_sheet.md) (115 films, shuffled, groups hidden in [rating_key.json](../../spikes/26-quality-signals/rating_key.json), fixed seed 26):

  | Group | Films in the group | Sampled | What a "yes" means |
  |---|---:|---:|---|
  | A_1000 adds | 178 | 25 | A_1000 is right to add them |
  | B adds, A_1000 doesn't (old, below 6.3, 200–999 votes) | 665 | 20 | Just below A_1000's line: mostly "yes" means lower the line (A_500 or B) |
  | C adds beyond A_1000 | 1,924 | 40 | The era-notability rescue works |
  | Just below C (one of three signals only) | 4,666 | 20 | Mostly "no" means C's line is in the right place |
  | Removed from G7 (runtime 0) | 22 | 10 | Mostly "yes" means the runtime check costs good films |

  - **Target:** at least 80% "yes" on films a gate adds, and mostly "no" on the films just below its line. This is the agent's proposal; the owner may change it.
  - [ratings.py](../../spikes/26-quality-signals/ratings.py) scores the sheet into `ratings_report.json`.
- **Not answered until the ratings:** which candidate to pick, and the change to ADR 0008 and architecture §4.

### Question 5 · Size, cost and refresh

- **Size, re-measured with realistic documents:**
  - **Per film: 7.74 KiB, against the 7.2 KiB assumed so far (+7.5%).** The documents are built by the product's own mapping (`movie_from_bundle`, `movie_to_document`) from the real TMDB fields of every film ([doc_size.py](../../spikes/26-quality-signals/doc_size.py), [doc_size_report.json](../../spikes/26-quality-signals/doc_size_report.json)).
  - **Not real per film:**
    - the profile (one of spike 16's 300 real profiles, picked at random);
    - the vector (384 random floats: same size in BSON);
    - the streaming offers (assumed 2 per country).
  - **Measured:**
    - mean BSON size is 6,815–6,849 bytes per gate, and 6,815 bytes over all 21,312 documents built, of which 1,917 bytes are not the vector;
    - on local Atlas (MongoDB 8.0.38), the 16,558 C documents took 102,637,568 bytes of storage plus 450,560 bytes of indexes, for 113,243,807 bytes of BSON (ratio **0.91**).
  - **Estimated:** the vector index, using spike 09's HNSW estimate (≈ 1,696 bytes per film; not measured here).
  - **Totals per gate:** the storage column in question 4, from 109 MiB (21.3%) for G7 to 125 MiB (24.4%) for C.
- **Growth:**
  - G7 admits ≈ 24.5 films a day (spike 16, one 5.3-day window).
  - **Not measured for A, B or C.** It needs two snapshots of the new signals.
  - A and B change only which old films are admitted, so their daily rate should stay close to G7's (a judgement, not measured).
- **Profiling cost** (estimate): spike 16's measured tokens and price list give $1.03 via the Batch API ($2.06 standard) for G7's 14,478 films, so ≈ $0.0000711 per film (Batch).
  - The same cost is paid again after every profile-prompt change.

  | Gate | Batch | Standard |
  |---|---:|---:|
  | G7 + data checks | $1.03 | $2.06 |
  | A_1000 | $1.04 | $2.08 |
  | B | $1.09 | $2.18 |
  | C | $1.18 | $2.36 |
  | C variant, any one signal | $1.51 | $3.02 |

- **Refresh, measured over 29.3 days** ([refresh.py](../../spikes/26-quality-signals/refresh.py), [refresh_report.json](../../spikes/26-quality-signals/refresh_report.json)): spike 16's Wikidata pull (2026-11-16) against this one (2026-12-15), on 37,200 films in both.
  - **2.18%** of the films changed in any signal: Rotten Tomatoes values 1.81%, Metacritic 0.69%, award and nomination counts 0.08% each.
  - 312 films (0.84%) gained a Rotten Tomatoes score.
  - The two pulls were keyed differently (IMDb ID, then TMDB ID), so this over-counts edits.
  - **So a monthly Wikidata refresh is enough.**
- **Extra work in the daily job:**
  - **TMDB budget and revenue:** 0 extra calls (same per-film call).
  - **Wikidata:** one bulk pass. Measured 920 s for 51,414 films; ≈ 5 minutes for a 16.5k corpus (estimate, scaled). Monthly, plus new admissions.
  - **Page views:** only needed if C is chosen.
    - The monthly dump costs a 3.86 GB download and ≈ 21 minutes of parsing on this laptop (measured), heavy for a free host.
    - The per-article API would take ≈ 83 minutes a month for 16.5k articles (estimate, at the documented 200 per minute).
    - Daily admissions need only ≈ 25 calls (estimate).

### Question 6 · Ranking inputs (proposal only)

- **Proposal** (weights are tuned later, in feat-022):

  | `acclaim_preference` | Quality input | Popularity input | When values are missing |
  |---|---|---|---|
  | `crowd_pleaser` | TMDB WR (audience opinion) | TMDB votes, higher is better (log scale) | None: both cover 100% |
  | `critically_acclaimed` | Critic score (Metacritic, else Rotten Tomatoes), with the awards count as a small bonus | None. Critics barely correlate with reach (question 3), so popularity would dilute the preference | No critic score (28.4% of G7 films; 76.1% of all 2020s films): use the film's TMDB WR percentile in the corpus in its place, so a missing score is never read as a bad one |
  | `hidden_gem` | TMDB WR, or the critic score when present | Fewer votes than the median for its era is better | As for `critically_acclaimed` |
  | `any` | TMDB WR (as now) | Small weight on votes (as now) | — |

  - The coverage figures in that table come from question 2 (critics: 71.6% of G7 films; 23.9% of 2020s films).
- **Not proposed as ranking inputs:**
  - Revenue, box office, page views and Wikipedia languages repeat TMDB votes (question 3).
  - Budget measures spending.
  - TMDB popularity is already a current-interest signal for every film.

### Question 7 · Content in the search (not run)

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
- **Next:** the owner edits the request list. Then either drop the requests the pool can't test, or profile about 50 more films that match them (≈ $0.007 at standard price, estimate), and run the comparison (≈ $0.01–0.05).
