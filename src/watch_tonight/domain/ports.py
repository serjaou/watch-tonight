"""Ports: what the use case needs from the outside world (architecture §2).

A `Protocol` is like a C# interface that a class satisfies by its shape, without
declaring `: IMyInterface`; pyright checks the match. Adapters live in `infra`.
"""

from collections.abc import Collection, Sequence
from datetime import datetime
from typing import Any, Protocol

from pydantic import BaseModel, ConfigDict

from watch_tonight.domain.admission import (
    Crawl,
    CriticSignals,
    CriticUpdate,
    FilmDetails,
    TmdbSignals,
)
from watch_tonight.domain.availability import Availability
from watch_tonight.domain.enrichment import EnrichmentState, EnrichmentUpdate
from watch_tonight.domain.intent import QueryIntent
from watch_tonight.domain.limits import AppliedLimits
from watch_tonight.domain.movie import Candidate, CatalogueMovie, Movie, Profile
from watch_tonight.domain.output_checks import Pick
from watch_tonight.domain.profiling import ProfileInput
from watch_tonight.domain.runs import IngestionRun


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


class DocumentEmbedder(Protocol):
    """The same embedding model, for the films' profile texts (feat-021). A port of its own,
    so the search's embedder fakes don't have to implement it."""

    @property
    def model_name(self) -> str:
        """What films store as `embedding_model`."""
        ...

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        """One vector per text, in order. Synchronous and CPU-bound: call it on a worker
        thread."""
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
    """TMDB (architecture §2): availability for the daily refresh. The admission's reads
    are in `CatalogueSource`, which the same TMDB adapter implements."""

    async def flat_rate_availability(self, movie_id: int) -> list[str] | None:
        """The film's flat-rate offers in the launch countries as `"country:provider"`
        keys (P1), or `None` when TMDB doesn't know the film (HTTP 404).

        Raises `MovieSourceError` when the call still fails after retries, and
        `MovieSourceAuthError` when the credentials are rejected.
        """
        ...


class CatalogueSource(Protocol):
    """TMDB for admission (feat-035): what streams in the launch countries, and one film's
    full record."""

    async def crawl(self, *, until_year: int) -> Crawl:
        """Every film `/discover/movie` lists on a flat-rate service in a launch country,
        released up to `until_year`, merged across countries. The adapter owns TMDB's
        slicing and page cap. A failed page is counted, not raised.

        Raises `MovieSourceAuthError` when the credentials are rejected.
        """
        ...

    async def film_details(self, movie_id: int, *, fetched_at: datetime) -> FilmDetails:
        """The film's TMDB bundle as a `CatalogueMovie` (its availability as of
        `fetched_at`), or the data checks it fails.

        Raises `MovieSourceError` when the call still fails after retries, and
        `MovieSourceAuthError` when the credentials are rejected.
        """
        ...


class CriticSource(Protocol):
    """Wikidata's critic scores and awards (feat-035; CC0, internal only)."""

    async def critic_signals(self, movie_ids: Sequence[int]) -> dict[int, CriticSignals]:
        """One query for these TMDB ids: the signals of each film Wikidata has an item
        for. A film it has no item for is missing from the answer.

        Raises `CriticSourceError` when the query still fails after retries.
        """
        ...


class CatalogueStore(Protocol):
    """The writes and reads admission needs on the stored films (feat-035). Separate from
    `MovieRepository`, which the search and the refresh use."""

    async def stored_ids(self) -> set[int]:
        """The ids of every stored film."""
        ...

    async def apply_signals(self, updates: Sequence[TmdbSignals]) -> None:
        """Write today's TMDB numbers, and only them, onto stored films."""
        ...

    async def admit(self, movies: Sequence[CatalogueMovie]) -> set[int]:
        """Insert new films; a film already stored is left as it is. Returns the ids it
        inserted."""
        ...

    async def cast_counts(self, person_ids: Collection[int]) -> dict[int, int]:
        """For each of these TMDB person ids, the number of stored films that bill that
        person among their top 5 (`cast_ids`). Ids with no film are missing."""
        ...

    async def critic_check_ids(self, *, every_film: bool) -> list[int]:
        """The films whose critic fields to (re)read: every stored film, or only those never
        checked."""
        ...

    async def apply_critic(self, updates: Sequence[CriticUpdate]) -> None:
        """Write the critic fields, and only them, onto stored films."""
        ...


class ProfileStore(Protocol):
    """What enrichment reads and writes on the stored films (feat-021). Separate from
    `CatalogueStore` (admission) and `MovieRepository` (search and refresh)."""

    async def enrichment_states(self) -> list[EnrichmentState]:
        """Every stored film with its profile and what built it and its vector."""
        ...

    async def apply_enrichment(self, updates: Sequence[EnrichmentUpdate]) -> None:
        """Write each film's vector, and its new profile and provenance when there is one,
        in one update per film. No other field changes."""
        ...


class RunLog(Protocol):
    """The `ingestion_runs` records of the offline jobs. Each run kind has its own counts
    model; `IngestionRun[Any]` accepts any of them (in C#, `IngestionRun<object>`)."""

    async def start_run(self, run: IngestionRun[Any]) -> str:
        """Record a run that has started; returns its id."""
        ...

    async def finish_run(self, run: IngestionRun[Any]) -> None:
        """Replace the record of a started run (`run.id`) with its final state."""
        ...

    async def last_completed_run(self, kind: str) -> IngestionRun[Any] | None:
        """The completed run of this kind that started last, if any."""
        ...
