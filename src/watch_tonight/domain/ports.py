"""Ports: what the use case needs from the outside world (architecture §2).

A `Protocol` is like a C# interface that a class satisfies by its shape, without
declaring `: IMyInterface`; pyright checks the match. Adapters live in `infra`.
"""

from collections.abc import Sequence
from datetime import datetime
from typing import Protocol

from pydantic import BaseModel, ConfigDict

from watch_tonight.domain.availability import Availability, IngestionRun
from watch_tonight.domain.intent import QueryIntent
from watch_tonight.domain.limits import AppliedLimits
from watch_tonight.domain.movie import Candidate, Movie, Profile
from watch_tonight.domain.output_checks import Pick
from watch_tonight.domain.profiling import ProfileInput


class Usage(BaseModel):
    """Tokens, estimated cost, and validation retries of one LLM call; the trace adds them up."""

    model_config = ConfigDict(frozen=True)

    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    retries: int = 0


class Understanding(BaseModel):
    model_config = ConfigDict(frozen=True)

    intent: QueryIntent
    usage: Usage


class Pitches(BaseModel):
    model_config = ConfigDict(frozen=True)

    picks: list[Pick]
    usage: Usage


class GeneratedProfile(BaseModel):
    """Output of offline movie profiling (feat-019): profile + provenance + token usage."""

    model_config = ConfigDict(frozen=True)

    profile: Profile
    usage: Usage
    prompt_version: str
    model: str
    source_hash: str


class CandidateQuery(BaseModel):
    """Step 3: the query vector plus the pre-filter the database applies before ranking."""

    model_config = ConfigDict(frozen=True)

    vector: list[float]
    streamable_any: list[str]  # "country:provider" keys of the selected services
    exclude_ids: list[int]
    limits: AppliedLimits
    limit: int


class LanguageModel(Protocol):
    async def understand(self, text: str) -> Understanding:
        """Step 2: the free text as a `QueryIntent`. Raises when it can't."""
        ...

    async def pick_and_pitch(self, intent: QueryIntent, candidates: Sequence[Candidate]) -> Pitches:
        """Step 5: up to 5 picks from `candidates`, each with a pitch about the movie (P2)."""
        ...


class MovieProfiler(Protocol):
    async def profile(self, movie_input: ProfileInput) -> GeneratedProfile:
        """Offline enrichment: write one movie's emotional profile from its TMDB metadata."""
        ...


class Embedder(Protocol):
    async def embed_query(self, text: str) -> list[float]:
        """Step 3a: the query vector."""
        ...


class CandidateSearch(Protocol):
    async def search(self, query: CandidateQuery) -> list[Candidate]:
        """Step 3b: the nearest movies that pass the pre-filter, best first."""
        ...


class MovieRepository(Protocol):
    async def upsert_many(self, movies: Sequence[Movie]) -> None:
        """Insert or replace movies by id."""
        ...

    async def latest_availability_update(self) -> datetime | None:
        """When availability was last refreshed (P6), by `availability.freshness_date`: the
        start of the last completed availability refresh; with none, a film date from the
        catalogue; `None` when the catalogue is empty."""
        ...

    async def availability_states(self) -> list[Availability]:
        """Every stored film's availability fields, by id."""
        ...

    async def apply_availability(self, updates: Sequence[Availability]) -> None:
        """Write these availability fields, and only them, onto the stored films."""
        ...


class MovieSource(Protocol):
    """TMDB (architecture §2). feat-035 adds the `/discover` crawl and the movie bundle."""

    async def flat_rate_availability(self, movie_id: int) -> list[str] | None:
        """The film's flat-rate offers in the launch countries as `"country:provider"`
        keys (P1), or `None` when TMDB doesn't know the film (HTTP 404).

        Raises `MovieSourceError` when the call still fails after retries, and
        `MovieSourceAuthError` when the credentials are rejected.
        """
        ...


class RunLog(Protocol):
    """The `ingestion_runs` records of the offline jobs."""

    async def start_run(self, run: IngestionRun) -> str:
        """Record a run that has started; returns its id."""
        ...

    async def finish_run(self, run: IngestionRun) -> None:
        """Replace the record of a started run (`run.id`) with its final state."""
        ...

    async def last_completed_run(self, kind: str) -> IngestionRun | None:
        """The completed run of this kind that started last, if any."""
        ...
