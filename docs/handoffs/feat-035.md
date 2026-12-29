# Handoff: `feat-035` — Admission with the feat-026 gate, without the era rule

- **Type:** `feature` · spec [docs/specs/35-admission.md](../specs/35-admission.md) (approved 2026-12-29)
- **Date:** 2026-12-29
- **Machine · Tool:** Windows · Claude Code
- **Branch:** `feat-035-admission`
- **Stop-gate blocks:** `1`. The harness test caught `feat-021` depending on `feat-035` after feat-035 left `feature_list.json` but before it was in `done_features.json`. Fixed by finishing the move.
- **Reviewer (rounds / findings):** `2 (10 + 6)`.
  - Round 1: 4 medium findings, all docs that didn't match the code or the measurements, and 6 low ones.
  - Round 2: 1 medium (an aliasing bound) and 5 low, all in docs.
  - All 16 are fixed ([Review](#review)).
- **Escaped / owner fixes:** `0`
- **Cost:** `$0` (TMDB and Wikidata are free; no LLM calls).

## Summary & outcome
- **The gate** (`domain/admission.py`, `GATE_VERSION = 1`, [ADR 0008](../decisions/0008-corpus-gate-and-hybrid-ranking.md) amended). It is spike 26's Option B without the era rule:
  - **floor:** WR ≥ 5.0 and at least one genre. WR uses the pinned C = 6.08 and m = 50.
  - **vote rule:** 20, 60, 120 or 200 votes, by age.
  - **old-film rule:** a film older than 25 years with WR below 6.3 needs 1,000 votes (`old_popular`), a critic score of 70 (`critic`) or star power of 15 (`star_power`).
  - **data checks:** an overview, a poster, a release year not in the future, `runtime > 0` and genres; plus a flat-rate offer.
  - The gate is a set of pure functions: `screen` on the crawl row, `old_film_rule`, `star_power`, `bundle_rejection`.
- **One run** (`application/admit_films.py`, `AdmitFilms`):
  1. crawl;
  2. today's TMDB numbers onto the stored films the crawl lists;
  3. screen the candidates, then Wikidata critic scores for the old films still undecided;
  4. bundles and insert for the films admitted so far;
  5. star power: the cast counts are read once, then the bundles of the films still undecided are fetched and the qualifying ones inserted;
  6. critic fields: films never checked, or a full monthly pass recorded as its own `critic_refresh` run;
  7. finish the run record.
  - Every timestamp in a run is the run's start.
- **Ports and adapters:**
  - `CatalogueSource` (the TMDB client: the sliced `/discover` crawl and one bundle);
  - `CriticSource` (`infra/wikidata.py`, SPARQL by TMDB ID, 400 films per query, User-Agent `watch-tonight/0.1 (non-commercial portfolio project; httpx)`);
  - `CatalogueStore` (Mongo and in-memory).
  - `RunLog` now stores `IngestionRun[CountsT]` with one counts model per kind (`domain/runs.py`). In C# terms that is `IngestionRun<TCounts> where TCounts : BaseModel`; pydantic validates it with Python 3.12+'s `class IngestionRun[CountsT: BaseModel]` syntax.
- **Data model:**
  - `CatalogueMovie` (the TMDB fields and the admission fields) is the stored film without a profile.
  - `Movie(CatalogueMovie)` adds the profile, the vector and provenance, like a derived class.
  - New fields: `cast_ids`, `admitted_at`, `admitted_by`, `gate_version`, `metadata_fetched_at`, `critic_source`, `critic_checked_at`.
  - New films are written with `$setOnInsert` + `upsert`, so a stored film is never replaced. Signals and critic fields are written with `$set` only. All writes go in chunks of 500.
- **The daily job** (`jobs/daily.py`, `uv run poe daily`): admission, then the availability refresh, which runs even when admission crashed. It exits 0 only when both completed.
  - `deploy.yml` now runs `python -m watch_tonight.jobs.daily --allow-remote` with a 60 min timeout.
  - `uv run poe admit` runs admission alone.
  - `jobs/common.py` holds the exit codes, the summary line and the remote-database refusal for all three jobs.
- **Docs:**
  - architecture §1, §2 (the new ports), §4 (the gate, the measured run, the daily flow, the failure policy, freshness), §5 (the new fields, the run kinds and their counts), §6 (the job command and timeout), Q12;
  - [ADR 0008](../decisions/0008-corpus-gate-and-hybrid-ranking.md): an "Amended" item;
  - [deployment.md §7](../deployment.md#7-daily-availability-refresh-job-feat-020): the first live run;
  - conventions (`poe admit`, `poe daily`, the report script);
  - metrics §1.2.

### Deviations from the spec (the reviewer judged all of them sound)
- **New ports** instead of new methods on `MovieSource`. The protected feat-020 acceptance test's `FakeSource` has only `flat_rate_availability`, so adding methods to that port would break it.
- **A lost crawl window fails the run.** A window whose first page failed can hide up to 10,000 films. Consequence: one transient failure fails the execution, and Cloud Run's single retry re-crawls and refreshes everything again.
- **A failed monthly critic refresh also fails the run.** This follows the spec's "a Wikidata batch still fails → failed", and has the same alert and retry effect.
- **The data checks also run on the crawl row** (overview, poster, release year), which saves bundle calls; the bundle is checked again. A film failing both a data check and the floor counts as `data`, so the rejection reasons don't compare one to one with spike 26.
- **The signals written with a new film come from the crawl row**, and every timestamp is the run's start. So `metadata_fetched_at` is at most one run early, the safe side for feat-038's 6-month limit.
- **An early stop when a whole batch of 20 or more bundle calls fails** ("TMDB looks down"), like the refresh's.
- **`scripts/measure_e2e.py` and `scripts/measure_embedder.py`** now count and load only profiled films. Otherwise, after admission, they would parse unprofiled documents or report about 15k films searched.
- **The refusal message** now reads "… Pass --allow-remote to use it." for all three jobs. The protected feat-020 test checks only for `--allow-remote`.

## Acceptance tests (`tests/acceptance/test_admission.py`, new; the PR needs the owner's `tests-approved` label)
All 11 pass. Tests 1 and 4–10 run offline; 2 and 3 are `integration`; 11 is `live_tmdb`. No existing file under `tests/acceptance/` or `evals/` was changed.

| # | Test | Result |
|---|---|---|
| 1 | `test_gate_admits_and_rejects_at_each_threshold` | pass |
| 2 | `test_admission_stores_unprofiled_films_and_keeps_stored_films_intact` (integration) | pass |
| 3 | `test_search_ignores_films_without_a_profile` (integration) | pass |
| 4 | `test_star_power_counts_person_ids_over_stored_films` | pass |
| 5 | `test_admission_failures_skip_films_and_fail_the_run` | pass |
| 6 | `test_critic_score_from_wikidata_admits_old_films_and_is_stored` | pass |
| 7 | `test_daily_job_admits_then_refreshes` | pass |
| 8 | `test_admission_run_is_recorded_with_counts` | pass |
| 9 | `test_crawl_slices_windows_and_dedupes` | pass |
| 10 | `test_critic_scores_refresh_monthly` | pass |
| 11 | `test_real_tmdb_answers_map_for_admission` (live_tmdb) | pass |

## Evidence: the local full run (2026-12-29, local Atlas, Windows laptop)
`uv run python scripts/admission_report.py --run` ran the daily job, as the Cloud Run Job will, on the local database (300 seeded films), then wrote `.harness/admission_report.json` (gitignored). Exit 0, nothing on stderr.

- **Times** (32.6 min in all):
  - admission 1,165.1 s (19.4 min): crawl 288.8 s, bundles 833.2 s, Wikidata queries 41.0 s in all (2 for admission, 39 in the monthly critic pass). The critic pass's run took 38.4 s including its writes;
  - availability refresh 788.5 s (13.1 min).
- **Peak memory:** 168.7 MiB. This is the process's working set on Windows, sampled every 5 s, not a Cloud Run figure; the job has 512 MiB there.
- **Admission run** (`completed`):
  - crawled 52,103 films, 51,811 candidates; crawl pages failed 0; bundle errors 0; critic errors 0;
  - 19,827 TMDB calls and 2 Wikidata queries;
  - **admitted 14,969**: votes 14,487, old_popular 174, critic 59, star_power 249 (the spec estimated about 14.9k);
  - rejected 36,842: votes 35,471, floor 874, old_film 359, data 138, no_flat_rate 0;
  - `star_power_checked` 608; `signals_refreshed` 292 of the 300 stored films (8 weren't in today's crawl); `critic_checked` 308;
  - `not_on_curated_service` 1,734.
- **Monthly critic refresh** (`completed`, the first one): 15,269 films checked in 39 Wikidata queries; 10,955 (71.7%) have a score (Metacritic 7,438, Rotten Tomatoes 3,517); 4,314 have none.
- **Availability refresh** (`completed`): 15,269 films (the new ones included), 0 changed, 0 errors. Admission's availability from the bundle matched the refresh's call for every film.
- **Storage:** 15,269 documents, 25.5 MiB of data (1,747 bytes on average), 19.6 MiB on disk, 1.2 MiB of indexes. That is about 5% of M0's 512 MB, before feat-021 adds profiles and vectors.
- **Films on no curated service:** 1,734 of 14,969 admitted (11.6%), for feat-021 to decide whether to profile them.
- **Spot check: 20 random admitted films**, re-fetched from TMDB:
  - **20/20** have the same title, year and 5 cast IDs as stored;
  - all 20 were admitted by `votes`, and the stored vote count and WR meet that rule for all 20 (query below).
  - Among them are *Waking Ned* (1998), *Children of Paradise* (1945), *Stoker* (2013), *Kung Fu Panda 4* (2024) and *If Beale Street Could Talk* (2018).
- **Spot check of the other rules:** 5 random `critic` and 5 random `star_power` films, checked against the stored numbers.
  - Star power is counted again over the films not admitted by star power. Those are the films stored before step 5; the 300 seeded films have no `cast_ids`.
  - **10/10 meet their rule.** One sits exactly on the line: *The Replacement Killers* has a top-3 count of 15.
  - *The Birth of a Nation* (1915) is admitted by its Rotten Tomatoes score of 90, which is what the gate says. Whether the corpus should hold such a film is a content question for later, not a gate bug.

  ```text
  $ docker exec watch-tonight-atlas-1 mongosh --quiet --eval '<$sample per rule, then the rule recomputed from the stored fields>'
  critic sample:
    618 "The Birth of a Nation" 1915 votes 630 WR 5.9132 critic 90 rotten_tomatoes rule holds
    29787 "Monkey Shines" 1988 votes 390 WR 6.2865 critic 71 metacritic rule holds
    31667 "The Paradine Case" 1947 votes 279 WR 6.2403 critic 71 rotten_tomatoes rule holds
    24831 "Piranha" 1978 votes 804 WR 5.9105 critic 71 metacritic rule holds
    9491 "Blue Steel" 1990 votes 488 WR 5.8378 critic 74 rotten_tomatoes rule holds
  star_power sample:
    10406 "Encino Man" 1992 votes 780 WR 5.8714 critic 17 top-3 counts [13,25,0] rule holds
    9546 "Ricochet" 1991 votes 398 WR 6.072 critic 49 top-3 counts [40,24,2] rule holds
    9844 "The Opposite of Sex" 1998 votes 227 WR 6.1628 critic 69 top-3 counts [18,7,12] rule holds
    11702 "The Replacement Killers" 1998 votes 624 WR 6.2837 critic 42 top-3 counts [14,10,15] rule holds
    9930 "Legal Eagles" 1986 votes 248 WR 6.0401 critic 57 top-3 counts [22,6,11] rule holds
  votes sample (the 20 re-fetched films):
    votes rule holds for 20 of 20
  ```
- **Spot check: 10 random rejected candidates:** 9 `votes`, 1 `floor`. All 10 reasons are right when recomputed by hand. Two examples:
  - *8213: Gacy House* (2010): 60 votes at 3.43 gives WR 4.63, below 5.0, so `floor`.
  - *Kung-Fu Master!* (1988): 80 votes at 6.31, age 38, needs 200 votes, so `votes`.

### Provider aliasing: the owner decides (product rule P7); no aliasing in code
For each provider outside the curated list with 50 or more stored films in a launch country: the share of its films that also list a curated service there. Names come from TMDB's provider list. The full table is in `.harness/aliasing_named_035.txt` (gitignored).
- **Near-identical (95% or more of its films are also on the main service), so aliasing would add at most 1% of their films in ES and up to 4% in US** (about 18 films for Paramount+ Roku):
  - ES:
    - Amazon Prime Video with Ads `2100` → Prime Video 100% (2,960 films);
    - Netflix Standard with Ads `1796` → Netflix 100% (2,261);
    - Sky Showtime Amazon Channel `2801` → SkyShowtime 100% (440);
    - HBO Max Amazon Channel `1825` → HBO Max 99% (289);
    - FlixOlé Amazon Channel `684` → FlixOlé 99% (192);
    - MUBI Amazon Channel `201` → MUBI 99% (102);
    - Apple TV Amazon Channel `2243` → Apple TV+ 100% (82).
  - US:
    - Amazon Prime Video with Ads `2100` → 100% (3,196);
    - Netflix Standard with Ads `1796` → 100% (2,270);
    - Peacock Premium Plus `387` → Peacock Premium 100% (514);
    - MGM Plus Roku Premium Channel `636` → MGM Plus 97% (293);
    - Paramount+ Roku Premium Channel `633` → Paramount Plus Premium 96% (457);
    - Starz Roku Premium Channel `634` → Starz 96% (112);
    - Apple TV Amazon Channel `2243` → Apple TV+ 100% (91).
- **Close (85–94%), US:**
  - MGM+ Amazon Channel `583` → MGM Plus 94%;
  - AMC Plus Apple TV channel `1854` and AMC+ Roku Premium Channel `635` → AMC+ 92%;
  - HBO Max Amazon Channel `1825` and Paramount+ Amazon Channel `582` → 91%;
  - MUBI Amazon Channel `201` → MUBI 86%;
  - Starz Amazon Channel `1794` → Starz 85%.
- **Not aliases** (a different catalogue):
  - fuboTV, Philo, YouTube TV, Acontra Plus and Tivify;
  - Starz Apple TV channel `1855` → Starz 28% (spike 08's old Starz ID);
  - US AMC+ Amazon Channel `528` → AMC+ 52% (683 films);
  - ES Atresplayer Amazon Channel `2162` → Atres Player 77% (60 films);
  - Shudder's Amazon and Apple channels → Shudder 78%;
  - Cinemax's Amazon and Apple channels → HBO Max 58–59%.
- **Reading:** the ad tiers and most channels list a subset of the main service's catalogue. So a user who picks the main service already gets their films, and aliasing would mostly not matter.

## Review
Round 1 (reviewer subagent, read-only) found no correctness bugs in the gate, the staged flow, the failure policy, the write shapes, the critic cadence, secrets or privacy. Its findings and the fixes:

| # | Severity | Finding | Fix |
|---|---|---|---|
| 1 | medium | The runbook named summary lines the job never prints (`critic_refresh`, `refresh`) | It now says two lines, `admission` and `availability_refresh`; `critic_refresh` appears only in `ingestion_runs` |
| 2 | medium | "fills most of M0's storage" was wrong | Replaced with the measured 25.5 MiB of data (about 5% of M0) |
| 3 | medium | "about 14,600 films, 37 minutes measured" in deployment.md and conventions.md before anything was measured | Replaced with the measured 14,969 films and 19.4 / 32.6 min |
| 4 | medium | A normal day "takes a few minutes" | About 20 min (estimated: the crawl, then the refresh of every stored film) |
| 5 | low | `measure_embedder.py` counted unprofiled films as searched | It counts embedded films only |
| 6 | low | Per-rule counts could overcount when another run stored a film first | `CatalogueStore.admit` returns the inserted IDs (Mongo `upserted_ids`); only those are counted. New unit test `test_admission_counts_only_the_films_it_stored`; the Mongo store test checks a mixed chunk |
| 7 | low | `star_power_checked` had no definition and counted bundles that failed their checks | It counts the films whose star power was computed; defined in `AdmissionCounts` and architecture §4 |
| 8 | low | ADR 0008 stated the 14.9k estimate as fact | "an estimated ≈ 14.9k" |
| 9 | low | Stale "G7" in the architecture diagram and Q12 | "corpus gate" |
| 10 | low | "A rejected key stops the run before any write" holds only on the crawl | Docstring and architecture §4 say "on the crawl, before any write; on a bundle call, at once" |

Round 2 confirmed the round-1 code fixes. It checked every number in the changed docs against `.harness/admission_report.json` and the named aliasing table, and found no new bug. Its findings, all in docs:

| # | Severity | Finding | Fix |
|---|---|---|---|
| 1 | medium | The aliasing bound "at most about 1%" was wrong for three US rows (96–97%) | "at most 1% in ES and up to 4% in US" |
| 2 | low | `deploy.yml`'s comment still said "about 37 min" | The measured 32.6 min with the refresh |
| 3 | low | metrics §1.2 called 32.6 min admission's time | "the daily job … 32.6 min, admission 19.4 of them" |
| 4 | low | The admitted films' rule check had no recorded output | The query output is pasted above, with a new check of 5 `critic` and 5 `star_power` films |
| 5 | low | "the critic pass took 38.4 s" mixed the query time and the run time | Both are named separately |
| 6 | low | The aliasing summary left out two channels of curated services | AMC+ Amazon Channel (52%) and Atresplayer Amazon Channel (77%) added to "Not aliases" |

## Commands and outputs
```text
$ uv run poe check            # after the round-1 fixes
All checks passed!            # ruff
0 errors, 0 warnings, 0 informations   # pyright
Contracts: 2 kept, 0 broken.  # import-linter
252 passed, 31 deselected in 22.63s

$ uv run poe test-all         # before the review (log .harness/test_all_035.log)
270 passed, 12 deselected in 157 s
$ uv run poe test-all         # after the round-1 fixes (log .harness/test_all_035_r2.log)
271 passed, 12 deselected in 181.00s (0:03:01)

$ uv run poe test-live-tmdb
2 passed

$ uv run python scripts/admission_report.py --run   # exit 0; .harness/admission_report.json
run: completed true, total_seconds 1953.8, peak_memory_mib 168.7
admission: completed, 14,969 admitted, 0 errors, 0 crawl pages failed
critic_refresh: completed, 15,269 checked, 10,955 with a score
availability_refresh: completed, 15,269 refreshed, 0 changed, 0 errors
```
`.env` was checked only by counting lines (`grep -c '^TMDB_API_KEY=' .env` → 1, `WATCH_TONIGHT_MONGODB_URI` → 1). The configured database is the local container, and the report script refuses any other.

## Unverified
- **The first live run** on Cloud Run against M0, after merge: its duration (60 min timeout), peak memory against 512 MiB, the M0 storage share, and whether M0 throttles about 15k signal and 15k availability updates a day in bulk writes of 500. Then one normal daily run: its duration and that day's admissions (Q12).
- The CI run of the pushed commit.
- The alert policy's text still says "availability refresh" (it now covers admission too).
