"""Enrichment (feat-021, `docs/specs/21-enrich-embed.md`): which stored films need a new
profile and vector, in what order, and what one run did.

Pure domain module (no I/O). A film is redone only when something that built its profile or
its vector changed (architecture §4, Idempotency): its profile inputs (`source_hash`), the
prompt version, the LLM, or the embedding model.
"""

from collections.abc import Iterable
from datetime import datetime
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict

from watch_tonight.domain.movie import CatalogueMovie, Profile
from watch_tonight.domain.profiling import ProfileInput, compute_profile_source_hash

ENRICHMENT_KIND: Final[str] = "enrichment"
# The spending limit of one run, in estimated USD (owner, 2026-12-29): about 900 films. A
# manual run raises it with `--max-cost`.
DEFAULT_MAX_COST_USD: Final[float] = 0.10

# "profile": a new profile from the LLM, then its vector. "vector": only a new vector from
# the stored profile (no LLM call), when only the embedding model changed.
Work = Literal["profile", "vector"]


class Versions(BaseModel):
    """What builds profiles and vectors today: the prompt, the LLM and the embedding model."""

    model_config = ConfigDict(frozen=True)

    prompt_version: str
    model: str
    embedding_model: str


class EnrichmentState(BaseModel):
    """A stored film with what built its profile and vector, as read before a run. `film`
    holds the profile inputs; the vector itself isn't read (only whether there is one)."""

    model_config = ConfigDict(frozen=True)

    film: CatalogueMovie
    profile: Profile | None = None
    has_vector: bool = False
    embedding_model: str | None = None
    prompt_version: str | None = None
    model: str | None = None
    source_hash: str | None = None


def needed_work(state: EnrichmentState, versions: Versions) -> Work | None:
    """What this film needs today, or `None` when its profile and vector are current.

    Only the profile inputs count: a change in availability, votes, popularity or critic
    fields changes nothing (they aren't in `ProfileInput`).
    """
    if state.profile is None:
        return "profile"
    if state.prompt_version != versions.prompt_version or state.model != versions.model:
        return "profile"
    if state.source_hash != compute_profile_source_hash(ProfileInput.from_movie(state.film)):
        return "profile"
    if not state.has_vector or state.embedding_model != versions.embedding_model:
        return "vector"
    return None


def work_order(states: Iterable[EnrichmentState]) -> list[EnrichmentState]:
    """Most popular first (`tmdb_popularity` descending, then id), so a run cut short by its
    spending limit has already done the films most likely to be shown."""
    return sorted(states, key=lambda s: (-(s.film.tmdb_popularity or 0.0), s.film.id))


class GeneratedFields(BaseModel):
    """A new profile and what built it."""

    model_config = ConfigDict(frozen=True)

    profile: Profile
    prompt_version: str
    model: str
    source_hash: str


class EnrichmentUpdate(BaseModel):
    """What a run writes onto one stored film, in one update, and nothing else: always the
    vector, and the new profile with it unless only the vector was redone."""

    model_config = ConfigDict(frozen=True)

    id: int
    embedding: list[float]
    embedding_model: str
    updated_at: datetime
    generated: GeneratedFields | None = None


class EnrichmentCounts(BaseModel):
    """What one enrichment run did.

    - `stored`: films read; `needed_profile` and `needed_vector_only`: films that needed that
      work when the run started.
    - `profiled`: new profiles written; `embedded`: vectors written (with a new profile, or
      alone); `errors`: films whose LLM call still failed (they keep their old state).
    - `left_for_next_run`: films that needed work but weren't attempted: the spending limit,
      `--limit`, or a run stopped early.
    - The usage is the LLM's, failed calls included; `cost_usd` is estimated from the price
      table, not billed.
    """

    model_config = ConfigDict(frozen=True)

    stored: int = 0
    needed_profile: int = 0
    needed_vector_only: int = 0
    profiled: int = 0
    embedded: int = 0
    errors: int = 0
    left_for_next_run: int = 0
    max_cost_usd: float = DEFAULT_MAX_COST_USD
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    retries: int = 0
