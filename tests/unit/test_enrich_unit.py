"""Unit tests for feat-021 beyond the acceptance tests: the fields enrichment writes, how a
stored document is read back, and how the profiler reports a rejected key or quota."""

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
from tests.unit.builders import movie

from watch_tonight.domain.enrichment import (
    EnrichmentUpdate,
    GeneratedFields,
    Versions,
    needed_work,
)
from watch_tonight.domain.errors import LanguageModelAccessError, LanguageModelError
from watch_tonight.domain.movie import Profile
from watch_tonight.domain.profiling import ProfileInput, compute_profile_source_hash
from watch_tonight.infra.llm import PydanticAIMovieProfiler
from watch_tonight.infra.mongodb import (
    document_to_enrichment_state,
    enrichment_fields,
    movie_to_document,
)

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
