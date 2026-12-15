# Handoff: `feat-027` — Reviewer spike checklist, cross-tool review, and stale-number cleanup

- **Type:** `chore`
- **Date:** 2026-12-15
- **Machine · Tool:** Windows · Claude Code
- **Stop-gate blocks:** `0`
- **Reviewer (rounds / findings):** `2 (7 + 8)`
- **Escaped / owner fixes:** `0`

## Summary & Outcome
All four parts of the item, from the [2026-11-16 checkpoint review](../checkpoint-2026-11-16/review.md) (findings 3 and 8). Documentation and harness rules only; no code changed.

1. **Reviewer checklist** ([`.agents/agents/reviewer.md`](../../.agents/agents/reviewer.md), new section "Spikes and design documents"): the six checks of finding 3 (numbers trace to a raw output, labelled measured/estimated/documented, sample sizes stated, options not run marked, terms quoted, summaries say no more than the report). Added after review: never re-run a spike script (paid APIs, overwritten outputs), report "not verifiable" when the committed script can't be tied to the committed output, and a chore with `spec: null` is reviewed against its `description`.
2. **Cross-tool review rule** ([AGENTS.md](../../AGENTS.md) Workflow, [docs/workflow.md](../workflow.md) section 3, [ADR 0004](../decisions/0004-autonomous-task-runs-owner-gates.md) decision 6): one definition of when it applies (a `spike` task, or a task whose main output is a design document), plus a close-out. The `/handoff` and `/review` skills carry the matching steps.
3. **Stale lines:**
   - [docs/metrics.md](../metrics.md): §1.3 now says `feat-019`; §1.4 is a table of links to the spike report sections plus a link to the checkpoint guide's own trust rating for each spike. No numbers.
   - [README](../../README.md): status and stack match the walking skeleton.
   - [Spike 11](../spikes/11-runtime-llm.md): the Gemini fallback is marked not adopted ([ADR 0006](../decisions/0006-runtime-llm-openai-pydantic-ai.md), decision 4); summary items 1, 3 and 5 follow the ADR.
   - [Spike 16](../spikes/16-recommendation-signals-and-ranking.md): the pre-spike catalogue estimate is dropped in favour of Q1; step 3 says K = 150 and that its latency is still to be measured.
4. **Links:** each query step in [architecture §3](../architecture.md#3-query-flow-online) has its own heading (`#step-4-check-and-rank-candidates`, …, `#measured-so-far`), and the [`/spec` skill](../../.agents/skills/spec/SKILL.md) has the rule "link every reference to its section on first use; one source per fact" (with a carve-out for values an acceptance test must assert).

## Decisions I made that the owner should confirm
- **The cross-tool close-out is my default**, not something the checkpoint review specified: the other tool's `/review` session fixes (max 2 rounds), pushes to the same branch, adds a "Cross-review" section to the handoff file, updates the metrics row's "Escaped / owner fixes" cell, and clears the waiting line and PR line. Change it if you want the other tool to report only.
- **This chore is not cross-reviewed.** Its main output is harness rules; the edits to spikes 11 and 16 are cleanups and the architecture edit is layout only, which the rule excludes. Round 2 did find a wrong sentence in a new spike 16 line (fixed, not re-reviewed). If you want a second look, run `/review` on this branch in Antigravity.
- **ADR 0004 amended** with decision 6 (one line) so the new owner step is recorded where the other gates are.
- **`gh` stays optional:** the PROGRESS.md "Waiting on owner" line is the required record of a pending cross-review; the PR description line is best effort.

## Mistakes the reviewer caught in my own edits
Three claims I first wrote were not supported by their sources; the reviewer verified them against the raw files ([harness-log entry](../harness-log/2026-12-15-feat-027-claims-not-checked-against-source.md)):
- spike 11: "FallbackModel verified live for 401 and 503" (a Gemini-first run answered 3 of 3 from Gemini; a fallback on 503 was never seen live);
- metrics §1.4: spike 08's 24.5-hour churn "replaced by feat-017" (spike 08 §7 says the Popular-500 figures are still the only measurement of provider swaps within a country);
- spike 16: "only 384-d was measured" (`spikes/09-atlas/report.json` also has a live 768-d measurement, 291.57 MB).

## Outside the item, recorded in `docs/backlog.md` (Proposed)
Spike 10 §4 states an estimate as a measurement; spike 09's 768-d disk cell disagrees with its raw report; spike 08 §5 still shows per-service counts the checkpoint guide rates as upper limits.

## Not verified
- Round 2's fixes (small edits across docs and skills) were not re-reviewed: the limit is 2 rounds ([ADR 0004](../decisions/0004-autonomous-task-runs-owner-gates.md)). I re-ran the link check (59 added links, 0 problems) and `poe check` after them.
- The cross-tool process has never been run; the first spike or design task will test it.
- Round 1 reviewer's claim that spike 09's "bit-for-bit parity" line is overstated, and that the index update/drop claim was never shown, were not checked by me; they are the checkpoint guide's findings and stay open there.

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
133 passed, 15 deselected in 10.86s
```

Link check (a throwaway script comparing every markdown link added in `git diff` with the target file and its GitHub heading slug):
```text
checked 59 links, 0 problems
```

Raw-source checks behind the corrections (read-only):
```text
spikes/09-atlas/report.json  atlas_m0.corpus_384d.coll_stats.total_collection_disk_mb = 108.76
spikes/09-atlas/report.json  atlas_m0.corpus_768d.coll_stats.total_collection_disk_mb = 291.57
spikes/10-embedding/report.json  runtimes.fastembed_bge_small_en_v1_5.estimated_20k_profiles_s = 706.0   (key says "estimated")
spikes/11-llm/runs_pydantic_ai.json  fallback: broken_key_then_openai -> gpt-6-luna; gemini_free_then_openai x3 -> gemini-3.5-flash-lite
```
