"""An in-memory catalogue: `MovieRepository`, `CandidateSearch`, `CatalogueStore`,
`ProfileStore` and `RunLog` without a database.

Part 1 of the walking skeleton runs on it; afterwards it stays as the fast test double
for the Atlas adapters of part 2 (feat-030), the refresh job (feat-020), admission
(feat-035) and enrichment (feat-021).
"""

import math
from collections import Counter
from collections.abc import Collection, Iterable, Sequence
from datetime import datetime
from typing import Any

from watch_tonight.domain.admission import CriticUpdate, TmdbSignals
from watch_tonight.domain.availability import REFRESH_KIND, Availability, freshness_date
from watch_tonight.domain.enrichment import EnrichmentState, EnrichmentUpdate
from watch_tonight.domain.limits import passes_checks
from watch_tonight.domain.movie import Candidate, CatalogueMovie, Movie
from watch_tonight.domain.ports import CandidateQuery
from watch_tonight.domain.runs import IngestionRun


def cosine_similarity(a: Sequence[float], b: Sequence[float]) -> float:
    if len(a) != len(b):
        raise ValueError(f"Vectors differ in length: {len(a)} and {len(b)}")
    norm = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    if norm == 0:
        return 0.0
    return sum(x * y for x, y in zip(a, b, strict=True)) / norm


class InMemoryCatalogue:
    """Exact (brute-force) vector search with the same pre-filter meaning as Atlas.

    It stores `CatalogueMovie`s; only `Movie`s (with a profile) with a vector are searched,
    like Atlas, whose vector index skips documents without one."""

    def __init__(self, movies: Iterable[CatalogueMovie] = ()) -> None:
        self._movies: dict[int, CatalogueMovie] = {m.id: m for m in movies}
        self._runs: dict[str, IngestionRun[Any]] = {}

    def movie(self, movie_id: int) -> CatalogueMovie:
        """The stored film (for tests)."""
        return self._movies[movie_id]

    def films(self) -> list[CatalogueMovie]:
        """Every stored film, by id (for tests)."""
        return [self._movies[i] for i in sorted(self._movies)]

    @property
    def runs(self) -> list[IngestionRun[Any]]:
        """Every recorded run, in start order (for tests)."""
        return list(self._runs.values())

    async def upsert_many(self, movies: Sequence[Movie]) -> None:
        for movie in movies:
            self._movies[movie.id] = movie

    async def latest_availability_update(self) -> datetime | None:
        last_refresh = await self.last_completed_run(REFRESH_KIND)
        dates = [m.availability_updated_at for m in self._movies.values()]
        return freshness_date(
            last_completed_start=last_refresh.started_at if last_refresh else None,
            refresh_has_run=any(r.kind == REFRESH_KIND for r in self._runs.values()),
            newest_film=max(dates, default=None),
            oldest_film=min(dates, default=None),
        )

    async def availability_states(self) -> list[Availability]:
        return [
            Availability(
                id=m.id,
                streamable=m.streamable,
                availability_updated_at=m.availability_updated_at,
                unstreamable_since=m.unstreamable_since,
            )
            for m in sorted(self._movies.values(), key=lambda m: m.id)
        ]

    async def apply_availability(self, updates: Sequence[Availability]) -> None:
        for update in updates:
            self._update(update.id, update.model_dump(exclude={"id"}))

    # --- CatalogueStore (feat-035) ---

    async def stored_ids(self) -> set[int]:
        return set(self._movies)

    async def apply_signals(self, updates: Sequence[TmdbSignals]) -> None:
        for update in updates:
            self._update(update.id, update.model_dump(exclude={"id"}))

    async def admit(self, movies: Sequence[CatalogueMovie]) -> set[int]:
        inserted: set[int] = set()
        for movie in movies:
            if movie.id not in self._movies:  # like `$setOnInsert`: never replaces a film
                self._movies[movie.id] = movie
                inserted.add(movie.id)
        return inserted

    async def cast_counts(self, person_ids: Collection[int]) -> dict[int, int]:
        wanted = set(person_ids)
        counts = Counter(
            person
            for movie in self._movies.values()
            for person in set(movie.cast_ids)
            if person in wanted
        )
        return dict(counts)

    async def critic_check_ids(self, *, every_film: bool) -> list[int]:
        return sorted(
            m.id for m in self._movies.values() if every_film or m.critic_checked_at is None
        )

    async def apply_critic(self, updates: Sequence[CriticUpdate]) -> None:
        for update in updates:
            self._update(update.id, update.model_dump(exclude={"id"}))

    # --- ProfileStore (feat-021) ---

    async def enrichment_states(self) -> list[EnrichmentState]:
        states: list[EnrichmentState] = []
        for movie in sorted(self._movies.values(), key=lambda m: m.id):
            if isinstance(movie, Movie):
                states.append(
                    EnrichmentState(
                        film=movie,
                        profile=movie.profile,
                        has_vector=bool(movie.embedding),
                        embedding_model=movie.embedding_model,
                        prompt_version=movie.prompt_version,
                        model=movie.model,
                        source_hash=movie.source_hash,
                    )
                )
            else:
                states.append(EnrichmentState(film=movie))
        return states

    async def apply_enrichment(self, updates: Sequence[EnrichmentUpdate]) -> None:
        for update in updates:
            movie = self._movies.get(update.id)
            if movie is None:  # like the database: an update never creates a film
                continue
            fields: dict[str, Any] = {
                "embedding": update.embedding,
                "embedding_model": update.embedding_model,
                "updated_at": update.updated_at,
            }
            if update.generated is not None:
                fields |= update.generated.model_dump()
                fields["profile"] = update.generated.profile
            elif not isinstance(movie, Movie):
                raise ValueError(f"Film {update.id} has no profile to go with its vector")
            # A `CatalogueMovie` becomes a `Movie` once it has a profile and a vector.
            data = movie.model_dump() | fields
            self._movies[update.id] = Movie.model_validate(data)

    def _update(self, movie_id: int, fields: dict[str, Any]) -> None:
        movie = self._movies.get(movie_id)
        if movie is not None:  # like the database: an update never creates a film
            self._movies[movie_id] = movie.model_copy(update=fields)

    # --- RunLog ---

    async def start_run(self, run: IngestionRun[Any]) -> str:
        run_id = str(len(self._runs) + 1)
        self._runs[run_id] = run.model_copy(update={"id": run_id})
        return run_id

    async def finish_run(self, run: IngestionRun[Any]) -> None:
        if run.id not in self._runs:
            raise KeyError(f"No started run {run.id!r}")
        self._runs[run.id] = run

    async def last_completed_run(self, kind: str) -> IngestionRun[Any] | None:
        completed = [r for r in self._runs.values() if r.kind == kind and r.status == "completed"]
        return max(completed, key=lambda r: r.started_at, default=None)

    # --- CandidateSearch ---

    async def search(self, query: CandidateQuery) -> list[Candidate]:
        exclude = set(query.exclude_ids)
        matches = [
            Candidate(movie=m, score=cosine_similarity(query.vector, m.embedding))
            for m in self._movies.values()
            # like Atlas: a film without a profile or a vector is never a candidate
            if isinstance(m, Movie)
            and m.embedding
            and passes_checks(
                m, streamable_keys=query.streamable_any, exclude_ids=exclude, limits=query.limits
            )
        ]
        matches.sort(key=lambda c: (-c.score, c.movie.id))
        return matches[: query.limit]
