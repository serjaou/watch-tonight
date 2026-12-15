# watch-tonight: agent guide
Movie recommender: free-text mood + country + streaming services → 5 movies streamable now, each with a grounded pitch about the movie (never about the user; see `docs/product.md` P2).
Python 3.13 · FastAPI · MongoDB Atlas Vector Search · OpenAI `gpt-6-luna` via Pydantic AI (ADR 0006) · fastembed (ADR 0007) · React web UI in web/.

The owner is learning Python and agentic engineering through this project.
Explain non-obvious Python and framework choices with a C# comparison. Prefer small, reviewable steps.
The owner uses Antigravity on a Mac and Claude Code on a Windows laptop. Everything here applies to both tools (ADR 0003).

## Map (read on demand, not all at once)
- PROGRESS.md: current state and next step. Read first.
- feature_list.json: the active window (`in_progress` + the next few `todo`/`blocked` items). Source of truth for current scope; completed items live in `docs/handoffs/done_features.json`.
- docs/backlog.md: the later items in the owner's priority order, with full detail; they move into feature_list.json when they come next
- docs/product.md: problem, users, scope, out of scope, product rules P1–P7
- docs/conventions.md: commands, code and test conventions, what the harness tests check
- docs/architecture.md: components, layers and ports, query flow, data model, open questions (v1 since feat-012; ADRs 0005–0008)
- docs/specs/: one spec per non-trivial feature
- docs/spikes/: timeboxed investigations answering design unknowns (questions first, answers with evidence)
- docs/decisions/: why things are the way they are (ADRs)
- docs/metrics.md: product, eval, spike and process metrics index; full task handoffs in `docs/handoffs/<feat-id>.md`
- docs/harness-log.md: index of past agent/harness failures; full incident notes in `docs/harness-log/`
- docs/workflow.md: the owner's guide to the workflow (human-facing; the rules are here)
- .agents/: skills, reviewer subagent and Stop hook. Source of truth for both tools; `.claude/` only points here
- LEARNING.md: concept map and index of learning sessions; full session notes in `docs/learning/`
- docs/inception/: historical brief and harness proposal. Superseded; don't act on it

## Startup Workflow
1. `git pull`, then `./init.sh` (runs `uv sync` and `uv run poe check`; in PowerShell run those two by hand). If the check or the latest CI run of the branch fails, fixing it is the task. If a tool is missing, point the owner to "Machine setup" in README.md; don't install it yourself.
2. Read the "Now" section of PROGRESS.md, then the active feature in feature_list.json and its spec/spike doc.
3. Pick the session task (first rule that matches):
   a. An item is `in_progress` or `todo` and **ready** (see Definition of Ready) → build it.
   b. The top unblocked `todo` feature has no spec or a `draft` spec → run `/spec` with the owner.
   c. `/spec` uncovers an unknown that changes the design → create a `spike` entry and `docs/spikes/NN-slug.md`, and run it.
   d. No `todo` items remain → move the top item(s) of the **Ordered** section of `docs/backlog.md` into feature_list.json, following that file's rules. If none are ordered, stop and ask the owner to slice or order the next features (from `docs/product.md` or the **Proposed** section). Never invent features.
4. Report in at most 8 lines: branch, check and CI result, the item and whether it is ready, a 3-line plan, blocking questions. If the item is ready and the next step is clear, continue; otherwise wait for "go".

## Workflow (ADR 0004)
- Run a ready task end to end without asking: build → `uv run poe check` → `/review` → fix findings (at most 2 rounds) → `/handoff` → PR → report and stop. Start the next task only after the owner merges.
- Stop and ask the owner when a human decision is needed: the spec looks wrong, an unknown changes the design, the check is still red after 3 attempts, or a review finding changes the scope.
- **Cross-tool review** ([checkpoint review, finding 3](docs/checkpoint-2026-11-16/review.md#finding-3-the-reviewer-cant-catch-spike-errors-and-reviews-with-the-same-model)): a `spike` task, or a task whose main output is a design document (a spike report, an ADR, or a change to how `docs/architecture.md` says the system works; wording or layout edits don't count), needs one more review before merge **with the other machine's tool**: work built in Claude Code is reviewed in Antigravity, and the other way round. The in-task `/review` uses the same model that wrote the work, and a spike's scripts sit outside `uv run poe check`. Other tasks that touch a design document keep only the in-task review, whose checklist still covers those edits.
  - At `/handoff`: write `cross-review feat-XXX with <other tool>` under "Waiting on owner" and on the first line of the PR description. List any gitignored raw spike files the other machine needs (`docs/conventions.md`); the owner copies them by hand first.
  - The owner types `/review` on the branch from the other machine. That session follows the `/review` skill (fix findings, at most 2 rounds), pushes to the same branch, adds a "Cross-review" section to `docs/handoffs/<feat-id>.md` (tool, date, findings, what was fixed), updates the task's row in `docs/metrics.md` ("Escaped / owner fixes"), and clears the waiting line in PROGRESS.md and the PR line (`gh pr edit --body` if `gh` is installed, otherwise it tells the owner to edit the PR). The owner merges after that.
- If the owner says "step by step" (for a task or the session), stop after each phase and wait.
- `/defend` and `/tutor` run only when the owner asks; they are not workflow steps.

## Working rules
- One feature at a time, in `feature_list.json` order, then `docs/backlog.md` order (only the owner reorders either).
- **Definition of Ready** (derived, never a status in `feature_list.json`): all `dependencies` are `done`, and:
  - `type: "chore"` → no spec needed;
  - `type: "spike"` → explicit questions listed in `docs/spikes/NN-slug.md` (throwaway code in `spikes/`, never `src/`, 1–2 sessions max);
  - `type: "feature"` → spec in `docs/specs/NN-slug.md` has `status: approved` and no open design-changing questions.
- If implementation proves an approved spec wrong, stop coding, set the spec back to `draft`, explain the gap and get owner approval. Size guides, not caps (owner, 2026-11-16): about 1 page, up to about 10 acceptance tests ordered by relevance and priority, a few sessions. Propose a split when a feature holds behaviours that could ship separately. Never drop relevant detail just to meet a number.
- Never edit tests/acceptance/ or evals/ unless the owner asks for it in this session. CI fails a PR that touches them until the owner adds the `tests-approved` label; never add it yourself.
- Never commit to or push `main`, never commit secrets, never add a dependency without explaining why.
- Never add a paid service or a recurring cost without the owner's approval (budget: zero cost by default, `docs/product.md` §1).
- **Definition of Done:** acceptance tests pass (or spike questions answered in `docs/spikes/`) + `uv run poe check` passes + evidence recorded. Paste commands and outputs; don't just claim.
- Stay in scope. Record ideas outside the feature, and proposed splits, in the **Proposed** section of `docs/backlog.md`, for the owner to order, instead of doing them.

## End of Session (`/handoff`: at the end of every task, and when the owner ends the session, even mid-task)
1. Rewrite the "Now" section of PROGRESS.md. If no item after the active one is ready, add `Waiting on owner: refine feat-XXX` (refine one ahead). Add a 1-line entry to the top of "Log" linking to `docs/handoffs/<feat-id>.md` when complete.
2. When the task is complete, write `docs/handoffs/<feat-id>.md` (summary, outcome, full command + output evidence), move the feature from `feature_list.json` to the top of `docs/handoffs/done_features.json` with `status: "done"` and a 1-line `evidence` summary referencing `docs/handoffs/<feat-id>.md`, and add its index row to `docs/metrics.md`. If fewer than 3 `todo` items remain, refill `feature_list.json` from the **Ordered** section of `docs/backlog.md`.
3. Ask: "What do I know now that the next session needs and is not in the repo?" Save it where it belongs (ADR, conventions, spec, PROGRESS.md, `docs/harness-log/` + index row in `docs/harness-log.md`).
4. Commit (WIP is fine) and push the feature branch, so the next session restarts from a clean tree. When the task is complete, open a PR to `main`. Report what is still unverified.

## Commands
- `./init.sh`: `uv sync` + `uv run poe check` in one step, for session start (macOS, Linux, Git Bash).
- `uv run poe check`: lint, format check, types, architecture rules and fast tests (backend and, once it exists, web/). Must pass before stopping.
- `uv run poe test-all`: also runs the integration tests (needs Docker).
- `uv run poe fmt`: format. More commands (one test, single steps) in docs/conventions.md.
