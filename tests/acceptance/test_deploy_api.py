"""Acceptance tests for spec 34: deploy the search API (US5).

Tests 1-3 run offline in `uv run poe check` ($0).
Test 4 is marked `@pytest.mark.integration` (`uv run poe test-all` and CI).
Tests 5-8 are marked `@pytest.mark.live_deploy`, excluded from `poe check`, `poe test-all`,
and CI, and run on demand via `uv run poe test-deployed` against `WATCH_TONIGHT_API_URL`
(failing fast if unset; spends < $0.01 OpenAI). Test names match `docs/specs/34-deploy-api.md`.
"""

from __future__ import annotations

import os
import time
from collections.abc import Iterator
from datetime import datetime
from typing import Any

import httpx
import pytest
from evals.deterministic.checks import JUSTWATCH_NOTICE, TMDB_NOTICE
from fastapi import FastAPI
from pydantic import ValidationError
from testcontainers.community.mongodb import MongoDBAtlasLocalContainer
from tests.acceptance.walking_skeleton_fixtures import (
    FILMS,
    FixedEmbedder,
    ScriptedLanguageModel,
)

from watch_tonight.api.app import create_app
from watch_tonight.api.factory import create as create_production_app
from watch_tonight.api.factory import create_atlas_app
from watch_tonight.application.search_movies import SearchMovies
from watch_tonight.domain.search import SearchResponse
from watch_tonight.infra.embedder import FastEmbedEmbedder
from watch_tonight.infra.llm import MissingApiKeyError
from watch_tonight.infra.memory import InMemoryCatalogue
from watch_tonight.infra.mongodb import ATLAS_LOCAL_IMAGE
from watch_tonight.infra.settings import Settings

integration = pytest.mark.integration
live_deploy = pytest.mark.live_deploy
on_module_loop = pytest.mark.asyncio(loop_scope="module")


def _in_memory_use_case() -> SearchMovies:
    catalogue = InMemoryCatalogue(FILMS)
    return SearchMovies(ScriptedLanguageModel(), FixedEmbedder(), catalogue, catalogue)


async def _get(app: FastAPI, path: str) -> httpx.Response:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(
        transport=transport, base_url="http://test", follow_redirects=False
    ) as client:
        return await client.get(path)


# --- Offline acceptance tests (run in `uv run poe check`, $0) ----------------------------


async def test_health_reports_database_availability() -> None:
    async def ok_check() -> bool:
        return True

    async def false_check() -> bool:
        return False

    async def raising_check() -> bool:
        raise RuntimeError("Atlas connection timed out")

    ok_response = await _get(create_app(_in_memory_use_case(), health_check=ok_check), "/health")
    assert ok_response.status_code == 200
    assert ok_response.json() == {"status": "ok"}

    unhealthy_response = await _get(
        create_app(_in_memory_use_case(), health_check=false_check), "/health"
    )
    assert unhealthy_response.status_code == 503
    assert unhealthy_response.json() == {"status": "unavailable"}

    error_response = await _get(
        create_app(_in_memory_use_case(), health_check=raising_check), "/health"
    )
    assert error_response.status_code == 503
    assert error_response.json() == {"status": "unavailable"}


async def test_root_redirects_to_docs_and_openapi_documents_endpoints() -> None:
    app = create_app(_in_memory_use_case())

    root_response = await _get(app, "/")
    assert root_response.status_code == 307
    assert root_response.headers["location"] == "/docs"

    docs_response = await _get(app, "/docs")
    assert docs_response.status_code == 200
    assert "text/html" in docs_response.headers["content-type"]

    openapi_response = await _get(app, "/openapi.json")
    assert openapi_response.status_code == 200
    spec: dict[str, Any] = openapi_response.json()
    paths: dict[str, Any] = spec["paths"]
    assert "/" not in paths
    assert {"200", "422", "503"} <= set(paths["/search"]["post"]["responses"])
    assert {"200", "503"} <= set(paths["/health"]["get"]["responses"])


def test_production_factory_fails_fast_and_validates_embedding_threads(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail_if_loaded(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("FastEmbedEmbedder must not load when OPENAI_API_KEY is missing")

    monkeypatch.setattr("watch_tonight.api.factory.FastEmbedEmbedder", fail_if_loaded)
    missing_key_settings = Settings(_env_file=None, openai_api_key=None)  # type: ignore[call-arg]
    with pytest.raises(MissingApiKeyError, match="OPENAI_API_KEY"):
        create_production_app(missing_key_settings)

    monkeypatch.delenv("WATCH_TONIGHT_EMBEDDING_THREADS", raising=False)
    default_settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert default_settings.embedding_threads is None

    monkeypatch.setenv("WATCH_TONIGHT_EMBEDDING_THREADS", "1")
    threaded_settings = Settings(_env_file=None)  # type: ignore[call-arg]
    assert threaded_settings.embedding_threads == 1

    monkeypatch.setenv("WATCH_TONIGHT_EMBEDDING_THREADS", "0")
    with pytest.raises(ValidationError):
        Settings(_env_file=None)  # type: ignore[call-arg]


# --- Integration acceptance test (`uv run poe test-all` and CI) --------------------------


@pytest.fixture(scope="module")
def health_atlas_uri() -> Iterator[str]:
    with MongoDBAtlasLocalContainer(ATLAS_LOCAL_IMAGE) as container:
        yield container.get_connection_url()


@integration
@on_module_loop
async def test_atlas_health_ping_returns_200_when_up_and_503_when_down(
    health_atlas_uri: str,
) -> None:
    embedder = FastEmbedEmbedder(Settings().embedding_cache_dir)
    live_app = create_atlas_app(health_atlas_uri, "test_deploy_health", embedder)
    async with live_app.router.lifespan_context(live_app):
        transport = httpx.ASGITransport(app=live_app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            ok_response = await client.get("/health")
    assert ok_response.status_code == 200
    assert ok_response.json() == {"status": "ok"}

    # Unreachable database: ping fails within connect()'s short server-selection timeout.
    down_app = create_atlas_app(
        "mongodb://127.0.0.1:1/?directConnection=true", "test_deploy_health", embedder
    )
    try:
        started = time.perf_counter()
        transport = httpx.ASGITransport(app=down_app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            down_response = await client.get("/health")
        elapsed = time.perf_counter() - started
    finally:
        await down_app.state.mongo_client.close()
    assert down_response.status_code == 503
    assert down_response.json() == {"status": "unavailable"}
    assert elapsed < 8.0


# --- Live deployed HTTPS acceptance tests (`uv run poe test-deployed`) -------------------


def _require_deployed_url() -> str:
    url = os.environ.get("WATCH_TONIGHT_API_URL", "").strip().rstrip("/")
    if not url:
        pytest.fail(
            "WATCH_TONIGHT_API_URL is not set; live_deploy tests fail fast instead of skipping."
        )
    if not url.startswith("https://"):
        pytest.fail(f"WATCH_TONIGHT_API_URL must use https:// (got {url!r}).")
    return url


def _assert_tz_aware_iso(value: str) -> None:
    parsed = datetime.fromisoformat(value)
    assert parsed.tzinfo is not None, f"Timestamp lacks timezone: {value!r}"


@live_deploy
def test_live_https_search_returns_valid_movies_with_constraints_attribution_and_freshness() -> (
    None
):
    base_url = _require_deployed_url()
    en_request: dict[str, Any] = {
        "text": "Something light and funny for a relaxed evening",
        "country": "ES",
        "providers": [8, 337],
        "max_runtime": 110,
    }
    es_request: dict[str, Any] = {
        "text": "Quiero una película entretenida y emocionante para ver esta noche",
        "country": "ES",
        "providers": [8, 337],
    }

    with httpx.Client(base_url=base_url, timeout=60.0) as client:
        en_resp = client.post("/search", json=en_request)
        es_resp = client.post("/search", json=es_request)

    for label, resp, max_runtime in (
        ("en", en_resp, 110),
        ("es", es_resp, None),
    ):
        assert resp.status_code == 200, f"{label}: HTTP {resp.status_code} {resp.text}"
        body: dict[str, Any] = resp.json()
        parsed = SearchResponse.model_validate(body)
        assert parsed.state == "success", f"{label}: state={parsed.state}"
        assert len(parsed.results) == 5, f"{label}: expected 5 results"
        assert parsed.attribution.tmdb == TMDB_NOTICE
        assert parsed.attribution.availability == JUSTWATCH_NOTICE
        _assert_tz_aware_iso(body["availability_updated_at"])
        assert parsed.trace.cost_usd > 0
        for result, raw_result in zip(parsed.results, body["results"], strict=True):
            assert result.services, f"{label}: missing services on {result.id}"
            assert {s.id for s in result.services} <= {8, 337}
            if max_runtime is not None:
                assert result.runtime <= max_runtime, f"{label}: runtime {result.runtime} > 110"
            assert result.pitch is not None
            assert 1 <= len(result.pitch) <= 350
            _assert_tz_aware_iso(raw_result["availability_updated_at"])


@live_deploy
def test_live_https_invalid_input_returns_422() -> None:
    base_url = _require_deployed_url()
    cases: list[tuple[str, dict[str, Any]]] = [
        ("over_500_chars", {"text": "a" * 501, "country": "ES", "providers": [8]}),
        (
            "unknown_field",
            {"text": "Something light", "country": "ES", "providers": [8], "mood_extra": "nope"},
        ),
        ("unsupported_country", {"text": "Something light", "country": "FR", "providers": [8]}),
        ("empty_providers", {"text": "Something light", "country": "ES", "providers": []}),
    ]

    with httpx.Client(base_url=base_url, timeout=30.0) as client:
        for name, payload in cases:
            resp = client.post("/search", json=payload)
            assert resp.status_code == 422, f"{name}: HTTP {resp.status_code} {resp.text}"
            body: dict[str, Any] = resp.json()
            assert body.get("state") == "invalid_input", f"{name}: {body}"
            assert body.get("errors"), f"{name}: missing errors in {body}"


@live_deploy
def test_live_https_excludes_shown_ids_and_returns_partial_when_few_match() -> None:
    base_url = _require_deployed_url()
    first_request: dict[str, Any] = {
        "text": "Something engaging and well-paced for tonight",
        "country": "ES",
        "providers": [8, 337],
    }

    with httpx.Client(base_url=base_url, timeout=60.0) as client:
        first_resp = client.post("/search", json=first_request)
        assert first_resp.status_code == 200, first_resp.text
        first_body = SearchResponse.model_validate(first_resp.json())
        assert len(first_body.results) == 5
        shown_ids = [movie.id for movie in first_body.results]

        second_resp = client.post("/search", json={**first_request, "exclude_ids": shown_ids})
        assert second_resp.status_code == 200, second_resp.text
        second_body = SearchResponse.model_validate(second_resp.json())
        second_ids = [movie.id for movie in second_body.results]
        assert second_ids, "Expected at least one movie after excluding the first 5"
        assert not set(shown_ids) & set(second_ids), (
            f"Excluded IDs repeated: {set(shown_ids) & set(second_ids)}"
        )

        partial_resp = client.post(
            "/search",
            json={
                "text": "Any very short movie",
                "country": "BO",
                "providers": [337],
                "max_runtime": 65,
            },
        )
        assert partial_resp.status_code == 200, partial_resp.text
        partial_raw: dict[str, Any] = partial_resp.json()
        partial_body = SearchResponse.model_validate(partial_raw)
        assert partial_body.state == "partial"
        assert len(partial_body.results) < 5
        assert any(note.code == "partial" for note in partial_body.notes)
        assert partial_body.attribution.tmdb == TMDB_NOTICE
        assert partial_body.attribution.availability == JUSTWATCH_NOTICE
        _assert_tz_aware_iso(partial_raw["availability_updated_at"])


@live_deploy
def test_live_https_docs_and_health_are_public() -> None:
    base_url = _require_deployed_url()
    with httpx.Client(base_url=base_url, timeout=30.0, follow_redirects=False) as client:
        root_resp = client.get("/")
        assert root_resp.status_code == 307
        assert root_resp.headers["location"] == "/docs"

        docs_resp = client.get("/docs")
        assert docs_resp.status_code == 200

        openapi_resp = client.get("/openapi.json")
        assert openapi_resp.status_code == 200
        assert "/search" in openapi_resp.json()["paths"]

        health_resp = client.get("/health")
        assert health_resp.status_code == 200
        assert health_resp.json() == {"status": "ok"}
