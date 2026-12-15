---
name: review
description: >-
  Run the independent read-only Reviewer subagent to check the current diff
  against the active feature's spec. Use after implementation and `uv run poe
  check` pass, or when the owner types /review.
---

# Independent code review (`/review`)

1. `uv run poe check` must pass first. If it fails, report that and stop: don't run the reviewer.
2. Spawn the read-only reviewer with the instructions in [.agents/agents/reviewer.md](../../agents/reviewer.md) and the active spec path (`docs/specs/NN-slug.md`, or `docs/spikes/NN-slug.md` for a spike; see PROGRESS.md). For a spike or design document the reviewer also applies its **Spikes and design documents** checklist:
   - **In Antigravity:** use the `reviewer` subagent via `invoke_subagent` (`TypeName: "reviewer"`, loaded from `.agents/agents/reviewer.md`) and pass it the spec path.
   - **In Claude Code:** use the `reviewer` subagent (`.claude/agents/reviewer.md`, which loads the same instructions) and pass it the spec path.
3. Fix the findings, then rerun `uv run poe check` and the reviewer: at most 2 rounds (ADR 0004).
   - Stop and ask the owner instead if a finding changes the scope or the spec.
   - In the final report, quote any finding you didn't fix and say why.
   - If the owner asked for "step by step", show the findings verbatim and wait instead of fixing.
4. A spike or design task needs one more review before merge, with the **other machine's tool** (rule in [AGENTS.md](../../../AGENTS.md), Workflow). You can't run that from here: `/handoff` records it as waiting on the owner, and the owner starts it by typing `/review` on the branch from the other machine. When that happens, run steps 1–3 and then the close-out in AGENTS.md: add a "Cross-review" section to `docs/handoffs/<feat-id>.md`, update the task's "Escaped / owner fixes" cell in `docs/metrics.md`, and clear the waiting line in PROGRESS.md and the PR line (`gh pr edit --body` if `gh` is installed, otherwise tell the owner to edit the PR).
