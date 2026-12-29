"""Unit tests for feat-034 deployment configuration, wiring, and guardrails."""

from __future__ import annotations

import sys
import types
from pathlib import Path
from typing import Any

import httpx
import pytest
from scripts import serve_atlas
from tests.acceptance.walking_skeleton_fixtures import (
    FILMS,
    FixedEmbedder,
    ScriptedLanguageModel,
)

from watch_tonight.api import factory
from watch_tonight.api.app import create_app
from watch_tonight.application.search_movies import SearchMovies
from watch_tonight.infra.embedder import FastEmbedEmbedder
from watch_tonight.infra.memory import InMemoryCatalogue
from watch_tonight.infra.settings import Settings

REPO_ROOT = Path(__file__).resolve().parents[2]


async def test_default_health_check_without_callback_returns_200() -> None:
    catalogue = InMemoryCatalogue(FILMS)
    use_case = SearchMovies(ScriptedLanguageModel(), FixedEmbedder(), catalogue, catalogue)
    transport = httpx.ASGITransport(app=create_app(use_case))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_serve_atlas_reexports_production_factory_symbols() -> None:
    assert serve_atlas.create is factory.create
    assert serve_atlas.create_atlas_app is factory.create_atlas_app
    assert serve_atlas.check_embedding_model is factory.check_embedding_model
    assert serve_atlas.MixedEmbeddingModelsError is factory.MixedEmbeddingModelsError


def test_factory_and_embedder_forward_embedding_threads(monkeypatch: pytest.MonkeyPatch) -> None:
    captured_embedder_args: dict[str, Any] = {}
    fake_llm = ScriptedLanguageModel()
    fake_app = create_app(
        SearchMovies(fake_llm, FixedEmbedder(), InMemoryCatalogue(FILMS), InMemoryCatalogue(FILMS))
    )

    def fake_create_llm(cfg: Settings) -> ScriptedLanguageModel:
        return fake_llm

    def fake_embedder_cls(cache_dir: Path, *, threads: int | None = None) -> FixedEmbedder:
        captured_embedder_args["cache_dir"] = cache_dir
        captured_embedder_args["threads"] = threads
        return FixedEmbedder()

    def fake_create_atlas_app(
        mongodb_uri: str,
        database: str,
        embedder: Any,
        language_model: Any = None,
    ) -> Any:
        return fake_app

    monkeypatch.setattr(factory, "create_openai_language_model", fake_create_llm)
    monkeypatch.setattr(factory, "FastEmbedEmbedder", fake_embedder_cls)
    monkeypatch.setattr(factory, "create_atlas_app", fake_create_atlas_app)

    cfg = Settings(_env_file=None, embedding_threads=1)  # type: ignore[call-arg]
    assert factory.create(cfg) is fake_app
    assert captured_embedder_args["threads"] == 1

    # Verify FastEmbedEmbedder forwards `threads` to fastembed.TextEmbedding.
    captured_text_embedding: dict[str, Any] = {}

    class StubTextEmbedding:
        def __init__(self, model_name: str, *, cache_dir: str, threads: int | None = None) -> None:
            captured_text_embedding["model_name"] = model_name
            captured_text_embedding["cache_dir"] = cache_dir
            captured_text_embedding["threads"] = threads

        def embed(self, texts: list[str], *, batch_size: int = 64) -> list[list[float]]:
            return [[0.0] * 384 for _ in texts]

    fake_fastembed = types.ModuleType("fastembed")
    fake_fastembed.TextEmbedding = StubTextEmbedding  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "fastembed", fake_fastembed)

    FastEmbedEmbedder(Path(".cache/test-fastembed"), threads=1)
    assert captured_text_embedding["threads"] == 1


def test_dockerfile_is_multistage_bakes_model_before_src_and_runs_non_root() -> None:
    text = (REPO_ROOT / "Dockerfile").read_text(encoding="utf-8")
    stages = [line for line in text.splitlines() if line.startswith("FROM ")]
    assert len(stages) == 2, "Expected multi-stage builder + runtime Dockerfile"
    builder_part, runtime_part = text.split(stages[1], 1)

    assert "UV_PYTHON_DOWNLOADS=never" in builder_part
    assert "UV_PYTHON_PREFERENCE=only-system" in builder_part
    assert "uv sync --locked --no-dev --no-install-project" in builder_part
    assert builder_part.index("ARG BAKE_MODEL") > builder_part.index(
        "uv sync --locked --no-dev --no-install-project"
    )
    assert builder_part.index("ARG BAKE_MODEL") < builder_part.index("COPY src ./src")
    assert "BAAI/bge-small-en-v1.5" in builder_part

    # Runtime stage drops uv, puts model cache layer below .venv, runs non-root, serves package.
    assert "ghcr.io/astral-sh/uv" not in runtime_part
    assert "/uv " not in runtime_part
    assert "/uvx" not in runtime_part
    assert runtime_part.index("/app/.cache/fastembed /app/.cache/fastembed") < runtime_part.index(
        "/app/.venv /app/.venv"
    )
    assert "USER app" in runtime_part
    assert "watch_tonight.api.factory:create" in runtime_part
    assert "scripts.serve_atlas" not in runtime_part


def test_dockerignore_excludes_secrets_and_local_bloat_but_keeps_readme() -> None:
    lines = {
        line.strip()
        for line in (REPO_ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
        if line.strip() and not line.strip().startswith("#")
    }
    for required in (".env", ".env.*", ".venv", ".git", "spikes/", "docs/", "tests/", "evals/"):
        assert required in lines, f"Missing {required!r} in .dockerignore"
    assert "README.md" not in lines, "hatchling needs README.md during uv sync"


def test_deploy_workflow_enforces_wif_path_filters_and_cloud_run_guardrails() -> None:
    text = (REPO_ROOT / ".github" / "workflows" / "deploy.yml").read_text(encoding="utf-8")
    for token in (
        "id-token: write",
        "workflow_dispatch:",
        "'src/**'",
        "'Dockerfile'",
        "'.dockerignore'",
        "'.github/workflows/deploy.yml'",
        "google-github-actions/auth@v3",
        "google-github-actions/deploy-cloudrun@v3",
        "project_id: ${{ vars.GCP_PROJECT_ID }}",
        "platforms: linux/amd64",
        "europe-west1",
        "--min-instances=0",
        "--max-instances=2",
        "--concurrency=10",
        "--timeout=60",
        "--memory=1Gi",
        "--cpu=1",
        "--cpu-boost",
        "--cpu-throttling",
        "--allow-unauthenticated",
        "--service-account=watch-tonight-runtime@",
        "--startup-probe=httpGet.path=/health",
        "WATCH_TONIGHT_EMBEDDING_THREADS=1",
        "WATCH_TONIGHT_MONGODB_URI=WATCH_TONIGHT_MONGODB_URI:latest",
        "OPENAI_API_KEY=OPENAI_API_KEY:latest",
    ):
        assert token in text, f"Missing {token!r} in deploy.yml"


def test_deploy_workflow_deploys_the_daily_job_with_the_same_image() -> None:
    """feat-020, feat-035, feat-021: the daily job (admission, the availability refresh,
    then enrichment) runs as a Cloud Run Job built from the API's image, under the feat-020
    job name."""
    text = (REPO_ROOT / ".github" / "workflows" / "deploy.yml").read_text(encoding="utf-8")
    job_step = text.split("Deploy the daily job, admission, availability refresh and enrichment")
    assert len(job_step) == 2, "the daily job's deploy step is missing or renamed"
    for token in (
        'gcloud run jobs deploy "${REFRESH_JOB}"',
        "${SERVICE}:${{ github.sha }}",
        "--args=-m,watch_tonight.jobs.daily,--allow-remote",
        '--service-account="watch-tonight-runtime@',
        "WATCH_TONIGHT_MONGODB_URI=WATCH_TONIGHT_MONGODB_URI:latest",
        "TMDB_API_KEY=TMDB_API_KEY:latest",
        # Enrichment (feat-021): the OpenAI key, and room for the embedding model.
        "OPENAI_API_KEY=OPENAI_API_KEY:latest",
        "--memory=1Gi",
        "--max-retries=1",
        "--task-timeout=60m",
    ):
        assert token in job_step[1], f"Missing {token!r} in the daily job's deploy step"
    assert "REFRESH_JOB: watch-tonight-refresh" in text
    assert "--memory=512Mi" not in job_step[1]
