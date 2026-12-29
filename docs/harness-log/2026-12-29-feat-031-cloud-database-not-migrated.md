# Harness Log: `2026-12-29` · Windows · Claude Code (`feat-031`) — The cloud database wasn't migrated after a schema change

- **Finding:**
  - `feat-031` added four filter paths to the vector index (`genres`, `content_flags`, `directors_normalized`, `cast_normalized`) and three document fields. Its merge deployed the new API code to Cloud Run on 2026-12-28 at 02:45 UTC.
  - The cloud M0 database, seeded on 2026-12-18, kept the old index and documents.
  - Every live search whose understood request had a required genre, a director, an actor or a content flag failed. Atlas answered *"Path 'genres' needs to be indexed as filter"*, and the API turned that into *Service unavailable*. Plain mood searches kept working.
  - Found on 2026-12-29 while triaging the "Unverified" list in `PROGRESS.md`. It was confirmed with a read-only `$vectorSearch` probe: the `streamable`-only filter worked, the `genres` filter failed. It was fixed the same night, about 22 hours after the deploy: a backup to `.cache/backups/` (gitignored), then a re-seed with `scripts/seed_skeleton.py --allow-remote`. The re-seed rebuilt the index with all 13 paths and wrote the new fields to all 300 films.
  - Check after the fix: the genre, director and content-flag filters return results. Two live director searches returned HTTP 200: one *Partial* with no match on the chosen services, and one with *Ice Age: Dawn of the Dinosaurs* for Carlos Saldanha on Netflix ES. `/health` returned 200.
- **Layer:** `state` / `verification`.
- **Root cause:**
  - The step was known. [feat-031's handoff](../handoffs/feat-031.md) says the cloud database must be re-seeded after the merge, but it filed the step under *Unverified* ("re-seeding the live Atlas M0 300-film cluster"), which reads as optional.
  - It then carried over in `PROGRESS.md` for several sessions.
  - Nothing in CD or in the API checks that the live index matches the code. `GET /health` only pings the database, so the deploy's smoke check passed.
- **Harness change:**
  - Proposed in [docs/backlog.md](../backlog.md#proposed-not-yet-ordered-by-the-owner), "Catch a deployed database that lags the code": `GET /health` also checks the live index declares every `FILTER_PATHS` path. A new revision then fails its startup probe, and the deploy fails visibly.
  - Until the owner orders it, the rule below applies.
- **Lesson:** a change to `FILTER_PATHS` or to the shape of stored documents is a migration of a deployed database. List it at `/handoff` as a required post-merge step under **Waiting on owner** (or do it right after the merge), never under *Unverified*.
