"""Unit tests for feat-021 beyond the acceptance tests: the fields enrichment writes, how a
stored document is read back, and how the profiler reports a rejected key or quota."""

import logging
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Final

import pytest
from pydantic_ai.exceptions import (
    ModelAuthenticationError,
    ModelHTTPError,
    ModelQuotaExceededError,
    ModelRateLimitError,
    ModelRequestRejectedError,
)
from pydantic_ai.messages import ModelMessage, ModelResponse
from pydantic_ai.models.function import AgentInfo, FunctionModel
from tests.acceptance.test_enrich_embed import VERSIONS as ACCEPTANCE_VERSIONS
from tests.acceptance.test_enrich_embed import (
    FakeEmbedder,
    FakeProfiler,
    RecordingCatalogue,
    current,
    unprofiled,
)
from tests.unit.builders import movie

from watch_tonight.application.enrich_films import EnrichFilms
from watch_tonight.domain.enrichment import (
    EnrichmentUpdate,
    GeneratedFields,
    Versions,
    needed_work,
)
from watch_tonight.domain.errors import (
    LanguageModelAccessError,
    LanguageModelError,
    MissingSettingError,
)
from watch_tonight.domain.limits import AppliedLimits
from watch_tonight.domain.movie import Profile
from watch_tonight.domain.ports import CandidateQuery
from watch_tonight.domain.profiling import ProfileInput, compute_profile_source_hash
from watch_tonight.infra.llm import PydanticAIMovieProfiler
from watch_tonight.infra.memory import InMemoryCatalogue
from watch_tonight.infra.mongodb import (
    document_to_enrichment_state,
    enrichment_fields,
    movie_to_document,
    search_pipeline,
)
from watch_tonight.infra.settings import LOCAL_MONGODB_URI, Settings
from watch_tonight.jobs.enrich_films import parse_args, refusal, run_enrichment

WHEN: Final = datetime(2026, 12, 30, 4, 0, tzinfo=UTC)
VERSIONS: Final = Versions(prompt_version="p1", model="gpt-6-luna", embedding_model="m")
PROFILE: Final = Profile(
    tone=["light"],
    pacing="medium",
    intensity=2,
    viewing_effort="easy",
    ending_feel="warm_resolved",
    humor_style="none",
    content_warnings=[],
    themes=["friendship"],
    summary="A made-up summary.",
)


def test_enrichment_fields_write_the_vector_and_the_profile_together() -> None:
    vector_only = EnrichmentUpdate(id=1, embedding=[0.5, 0.5], embedding_model="m", updated_at=WHEN)
    assert set(enrichment_fields(vector_only)) == {"embedding", "embedding_model", "updated_at"}

    generated = GeneratedFields(
        profile=PROFILE, prompt_version="p1", model="gpt-6-luna", source_hash="a" * 64
    )
    fields = enrichment_fields(vector_only.model_copy(update={"generated": generated}))
    assert set(fields) == {
        "embedding",
        "embedding_model",
        "updated_at",
        "profile",
        "prompt_version",
        "model",
        "source_hash",
    }
    assert fields["profile"] == PROFILE.model_dump()
    assert (fields["prompt_version"], fields["source_hash"]) == ("p1", "a" * 64)


def test_enrichment_state_is_read_from_a_stored_document() -> None:
    film = movie(7)
    source_hash = compute_profile_source_hash(ProfileInput.from_movie(film))
    stored = movie_to_document(film) | {
        "has_vector": True,
        "embedding_model": "m",
        "prompt_version": "p1",
        "model": "gpt-6-luna",
        "source_hash": source_hash,
    }
    del stored["embedding"]  # the query never reads the vector itself
    state = document_to_enrichment_state(stored)
    assert state.film.id == 7
    assert state.profile == film.profile
    assert state.has_vector
    assert needed_work(state, VERSIONS) is None

    # A stored profile that no longer validates (a value left the vocabulary) is redone.
    broken = stored | {"profile": film.profile.model_dump() | {"tone": ["made-up-tone"]}}
    assert document_to_enrichment_state(broken).profile is None
    assert needed_work(document_to_enrichment_state(broken), VERSIONS) == "profile"

    # A film admission stored: no profile, no vector, no provenance.
    admitted = {
        k: v for k, v in movie_to_document(film).items() if k not in {"profile", "embedding"}
    }
    state = document_to_enrichment_state(admitted | {"has_vector": False})
    assert (state.profile, state.has_vector, state.prompt_version) == (None, False, None)


@pytest.mark.parametrize(
    ("category", "status", "access"),
    [
        (ModelAuthenticationError, 401, True),  # the key is rejected
        (ModelQuotaExceededError, 429, True),  # the credit is used up
        (ModelRateLimitError, 429, False),  # wait and retry: an ordinary error for one film
    ],
)
async def test_profiler_reports_a_rejected_key_or_used_up_quota_as_an_access_error(
    category: type[ModelRequestRejectedError | ModelQuotaExceededError | ModelRateLimitError],
    status: int,
    access: bool,
) -> None:
    def refuse(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        raise ModelHTTPError.for_category(category, status_code=status, model_name="gpt-6-luna")

    profiler = PydanticAIMovieProfiler(FunctionModel(refuse))
    film = ProfileInput(tmdb_id=1, title="Made-up", year=2020, runtime=100, original_language="en")
    with pytest.raises(LanguageModelError) as caught:
        await profiler.profile(film)
    assert isinstance(caught.value, LanguageModelAccessError) is access


async def test_after_the_spending_limit_only_vector_only_films_are_still_handled(
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO, logger="watch_tonight.application.enrich_films")
    # 6 films need a profile (most popular first), 2 only a vector (an older embedding model,
    # no popularity, so last). Chunks of 2, one call at a time, the limit reached after 2.
    needs_profile = [unprofiled(9800 + i, popularity=100.0 - i) for i in range(6)]
    vector_only = [
        current(movie(9900 + i)).model_copy(update={"embedding_model": "old/model"})
        for i in range(2)
    ]
    catalogue = RecordingCatalogue([*needs_profile, *vector_only])
    profiler = FakeProfiler(cost=0.001)
    embedder = FakeEmbedder()
    run = await EnrichFilms(
        profiler,
        embedder,
        catalogue,
        catalogue,
        versions=ACCEPTANCE_VERSIONS,
        clock=lambda: WHEN,
        max_cost_usd=0.002,
        concurrency=1,
        chunk_size=2,
    ).run()

    assert run.status == "completed"
    assert profiler.calls == [9800, 9801]
    # The two vector-only films are still embedded, in one more chunk; the 4 films that need
    # a profile are not walked chunk by chunk once the limit is reached.
    assert embedder.calls == 2
    assert {u.id for u in catalogue.updates} == {9800, 9801, 9900, 9901}
    progress = [r.getMessage() for r in caplog.records if "films handled" in r.getMessage()]
    assert any("Spending limit" in r.getMessage() for r in caplog.records)
    assert [line.split(" films handled")[0] for line in progress] == [
        "Enrichment: 2 of 8",
        "Enrichment: 4 of 4",
    ]
    assert (run.counts.profiled, run.counts.embedded, run.counts.left_for_next_run) == (2, 4, 4)


class SecondCallFails(FakeEmbedder):
    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        if self.calls == 1:
            self.calls += 1
            raise RuntimeError("made-up embedding failure")
        return super().embed_documents(texts)


async def test_counts_add_up_after_an_unexpected_error() -> None:
    # Chunks of 2: the first is written, the second's embedding fails, the third is never
    # reached. Its 4 films wait for the next run, so the record still adds up.
    catalogue = RecordingCatalogue([unprofiled(9850 + i, popularity=100.0 - i) for i in range(6)])
    enrich = EnrichFilms(
        FakeProfiler(cost=0.001),
        SecondCallFails(),
        catalogue,
        catalogue,
        versions=ACCEPTANCE_VERSIONS,
        clock=lambda: WHEN,
        chunk_size=2,
    )
    with pytest.raises(RuntimeError, match="embedding"):
        await enrich.run()
    (record,) = catalogue.runs
    counts = record.counts
    assert record.failure_reason == "unexpected error: RuntimeError"
    assert (counts.profiled, counts.embedded, counts.errors, counts.left_for_next_run) == (
        2,
        2,
        0,
        4,
    )
    assert counts.cost_usd == pytest.approx(0.004)  # pyright: ignore[reportUnknownMemberType]


async def test_enrichment_refuses_a_model_without_a_price(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Without a price the cost estimate is 0, so the spending limit would never stop a run.
    # The environment is pinned: a shell that points at the cloud database (deployment.md's
    # first-pass snippet) or sets another model must not change the answer.
    monkeypatch.setenv("WATCH_TONIGHT_MONGODB_URI", LOCAL_MONGODB_URI)
    monkeypatch.delenv("WATCH_TONIGHT_LLM_MODEL", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "made-up-key")
    settings = Settings(_env_file=None).model_copy(update={"llm_model": "gpt-made-up-2027"})  # pyright: ignore[reportCallIssue]
    reason = refusal(settings, allow_remote=False)
    assert reason is not None and "gpt-made-up-2027" in reason and "MODEL_PRICING" in reason
    assert refusal(Settings(_env_file=None), allow_remote=False) is None  # pyright: ignore[reportCallIssue]

    with pytest.raises(MissingSettingError, match="gpt-made-up-2027"):
        await run_enrichment(settings, InMemoryCatalogue([]), InMemoryCatalogue([]))


def test_search_is_exact_at_k_150() -> None:
    # feat-021's measurement on M0 (architecture §3, step 3): exact search, no candidate cap.
    query = CandidateQuery(
        vector=[0.1] * 384,
        streamable_any=["ES:8"],
        exclude_ids=[],
        limits=AppliedLimits(),
        limit=150,
    )
    stage = search_pipeline(query, audience_in_prefilter=True)[0]["$vectorSearch"]
    assert stage["exact"] is True
    assert "numCandidates" not in stage
    assert stage["limit"] == 150


@pytest.mark.parametrize("value", ["nan", "inf", "-0.01"])
def test_max_cost_must_be_a_finite_number_of_zero_or_more(value: str) -> None:
    with pytest.raises(SystemExit):
        parse_args(["--max-cost", value])
