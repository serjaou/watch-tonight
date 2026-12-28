"""An in-memory catalogue: `MovieRepository`, `CandidateSearch` and `RunLog` without a
database.

Part 1 of the walking skeleton runs on it; afterwards it stays as the fast test double
for the Atlas adapters of part 2 (feat-030) and the refresh job (feat-020).
"""

import math
from collections.abc import Iterable, Sequence
from datetime import datetime

from watch_tonight.domain.availability import (
    REFRESH_KIND,
    Availability,
    IngestionRun,
    freshness_date,
)
from watch_tonight.domain.limits import passes_checks
from watch_tonight.domain.movie import Candidate, Movie
from watch_tonight.domain.ports import CandidateQuery


def cosine_similarity(a: Sequence[float], b: Sequence[float]) -> float:
    if len(a) != len(b):
        raise ValueError(f"Vectors differ in length: {len(a)} and {len(b)}")
    norm = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    if norm == 0:
        return 0.0
    return sum(x * y for x, y in zip(a, b, strict=True)) / norm


class InMemoryCatalogue:
    """Exact (brute-force) vector search with the same pre-filter meaning as Atlas."""

    def __init__(self, movies: Iterable[Movie] = ()) -> None:
        self._movies: dict[int, Movie] = {m.id: m for m in movies}
        self._runs: dict[str, IngestionRun] = {}

    def movie(self, movie_id: int) -> Movie:
        """The stored movie (for tests)."""
        return self._movies[movie_id]

    @property
    def runs(self) -> list[IngestionRun]:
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
            movie = self._movies.get(update.id)
            if movie is not None:  # like the database: never creates a film
                self._movies[update.id] = movie.model_copy(update=update.model_dump(exclude={"id"}))

    async def start_run(self, run: IngestionRun) -> str:
        run_id = str(len(self._runs) + 1)
        self._runs[run_id] = run.model_copy(update={"id": run_id})
        return run_id

    async def finish_run(self, run: IngestionRun) -> None:
        if run.id not in self._runs:
            raise KeyError(f"No started run {run.id!r}")
        self._runs[run.id] = run

    async def last_completed_run(self, kind: str) -> IngestionRun | None:
        completed = [r for r in self._runs.values() if r.kind == kind and r.status == "completed"]
        return max(completed, key=lambda r: r.started_at, default=None)

    async def search(self, query: CandidateQuery) -> list[Candidate]:
        exclude = set(query.exclude_ids)
        matches = [
            Candidate(movie=m, score=cosine_similarity(query.vector, m.embedding))
            for m in self._movies.values()
            if m.embedding  # like Atlas, a movie without a vector is never a candidate
            and passes_checks(
                m, streamable_keys=query.streamable_any, exclude_ids=exclude, limits=query.limits
            )
        ]
        matches.sort(key=lambda c: (-c.score, c.movie.id))
        return matches[: query.limit]
