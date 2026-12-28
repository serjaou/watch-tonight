# watch-tonight

Describe how you feel tonight, pick your country and streaming services, and get **5 movies you can stream right now**, each with a short pitch grounded in the movie's data.

> **Status:** the search runs end to end behind `POST /search` on a local database, with the real language model and embedder (the "walking skeleton"). The film ingest, the web UI, the MCP server and the deployment are still to build. See [PROGRESS.md](PROGRESS.md) for the current state, [docs/backlog.md](docs/backlog.md) for what comes next and [docs/product.md](docs/product.md) for the product.

## Stack

- **Backend:** Python 3.13 · FastAPI · MongoDB Atlas Vector Search · OpenAI `gpt-6-luna` through Pydantic AI ([ADR 0006](docs/decisions/0006-runtime-llm-openai-pydantic-ai.md)) · `fastembed` embeddings ([ADR 0007](docs/decisions/0007-embeddings-fastembed-profile-template.md)) · MCP Python SDK (planned)
- **Frontend:** React web UI in `web/` (planned)
- **Tooling:** `uv` · `ruff` · `pyright` · `import-linter` · `pytest` · `poethepoet`
- **AI coding tools:** Google Antigravity (Mac) and Claude Code (Windows), sharing one harness ([ADR 0003](docs/decisions/0003-support-antigravity-and-claude-code.md))

## Machine setup (once per machine)

| Tool | macOS | Windows | Why |
|---|---|---|---|
| uv | `brew install uv` | `winget install --id=astral-sh.uv -e` | Installs Python 3.13 and the locked packages |
| pre-commit | `uv tool install pre-commit` | `uv tool install pre-commit` | Runs gitleaks and ruff before each commit |
| Docker / Colima | `brew install docker colima && colima start --cpu 4 --memory 4` (or Docker Desktop) | Docker Desktop (optional) | For `uv run poe test-all` (`mongodb-atlas-local` integration tests) and `poe db-up` |
| GitHub CLI | `brew install gh` (optional) | `winget install --id=GitHub.cli -e` (optional) | Lets `/start` read the last CI run |
| Google Cloud CLI | `brew install --cask google-cloud-sdk` (optional) | `winget install --id=Google.CloudSDK -e` (optional) | Only for the one-time cloud steps in [docs/deployment.md](docs/deployment.md); then `gcloud auth login` and `gcloud config set project watch-tonight-api` |

Then, in the repo:

```bash
uv sync              # creates .venv with Python 3.13 and the exact locked packages
pre-commit install   # adds the git hook (once per clone)
uv run poe check     # must be green before any work
```

## Repository settings (once, on GitHub)

Agents work on branches and open PRs; these settings make sure nothing reaches `main` unchecked ([ADR 0004](docs/decisions/0004-autonomous-task-runs-owner-gates.md)):

1. **Settings → Branches → Add branch ruleset** (or classic branch protection) for `main`:
   - require a pull request before merging;
   - require status checks to pass: `check` (workflow `CI`) and `gates` (workflow `PR gates`);
   - block force pushes.
2. **Issues → Labels → New label:** `tests-approved`. Only you add it, after reviewing changes to `tests/acceptance/` or `evals/`.

## Documentation

- [docs/workflow.md](docs/workflow.md) — **owner's 1-page SDLC & daily session cheat sheet**
- [AGENTS.md](AGENTS.md) — map and working rules for AI agents
- [PROGRESS.md](PROGRESS.md) — current session state and log
- [feature_list.json](feature_list.json) — the active window: the current item and the next few
- [docs/backlog.md](docs/backlog.md) — later items in the owner's priority order, with full detail
- [docs/product.md](docs/product.md) — product specification and rules
- [LEARNING.md](LEARNING.md) — Python & agentic engineering concept map and learning log

## Attribution

This product uses TMDB and the TMDB APIs but is not endorsed, certified, or otherwise approved by TMDB. Streaming availability by JustWatch.
