"""The daily availability refresh (feat-020, `docs/specs/20-availability-refresh.md`).

Every stored film gets one TMDB `/watch/providers` call, which answers for all countries at
once, and its availability fields are rewritten from the flat-rate offers (P1). Each run is
recorded in `ingestion_runs`; the response's freshness date (P6) comes from the last run that
completed. In C# terms this is a command handler, with the clock injected like `TimeProvider`.
"""

import asyncio
import logging
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Final, Literal

from watch_tonight.domain.availability import (
    MAX_ERROR_SHARE,
    REFRESH_KIND,
    Availability,
    RefreshCounts,
    next_availability,
)
from watch_tonight.domain.errors import MovieSourceAuthError, MovieSourceError
from watch_tonight.domain.ports import MovieRepository, MovieSource, RunLog
from watch_tonight.domain.providers import curated_service_keys
from watch_tonight.domain.runs import IngestionRun

RefreshRun = IngestionRun[RefreshCounts]

logger = logging.getLogger(__name__)

BATCH_SIZE: Final[int] = 500  # films per write; TMDB calls run concurrently within a batch
CONCURRENCY: Final[int] = 8  # calls in flight; the TMDB client also caps the request rate

Outcome = Literal["ok", "not_found", "error", "auth"]


@dataclass(frozen=True)
class _Answer:
    outcome: Outcome
    update: Availability | None = None


class _RunFailed(Exception):
    """Stops a run early; the message becomes the run's `failure_reason`."""


class RefreshAvailability:
    def __init__(
        self,
        source: MovieSource,
        movies: MovieRepository,
        runs: RunLog,
        *,
        clock: Callable[[], datetime],
        services: Iterable[str] | None = None,
        max_error_share: float = MAX_ERROR_SHARE,
        batch_size: int = BATCH_SIZE,
        concurrency: int = CONCURRENCY,
    ) -> None:
        self._source = source
        self._movies = movies
        self._runs = runs
        self._clock = clock
        self._services = list(services) if services is not None else curated_service_keys()
        self._max_error_share = max_error_share
        self._batch_size = batch_size
        self._concurrency = concurrency

    async def run(self) -> RefreshRun:
        """Refresh every stored film and return the finished run record.

        Every batch is refreshed even after errors pile up, so a partial TMDB outage leaves
        as few films stale as possible; the run is `failed` at the end when more than
        `max_error_share` of the stored films still failed after retries. It stops early
        only when TMDB rejects the key, or when every call of a batch failed (TMDB looks
        down). Films already written keep their new (correct) values. Database errors
        propagate after the failure is recorded, if the database still answers.
        """
        started = RefreshRun(
            kind=REFRESH_KIND, status="running", started_at=self._clock(), counts=RefreshCounts()
        )
        run = started.model_copy(update={"id": await self._runs.start_run(started)})
        tally = _Tally()
        try:
            await self._refresh_all(tally)
        except _RunFailed as failure:
            return await self._finish(run, tally, failure_reason=str(failure))
        except Exception as error:
            reason = f"unexpected error: {type(error).__name__}"
            try:
                await self._finish(run, tally, failure_reason=reason)
            except Exception:  # the database may be the thing that failed
                logger.exception("Could not record the failed run")
            raise
        return await self._finish(run, tally, failure_reason=None)

    async def _refresh_all(self, tally: "_Tally") -> None:
        states = sorted(await self._movies.availability_states(), key=lambda s: s.id)
        tally.stored = len(states)
        tally.final = {state.id: state.streamable for state in states}
        error_limit = self._max_error_share * len(states)
        gate = asyncio.Semaphore(self._concurrency)
        for start in range(0, len(states), self._batch_size):
            batch = states[start : start + self._batch_size]
            answers = await asyncio.gather(*(self._ask(state, gate) for state in batch))
            tally.tmdb_calls += len(answers)
            if any(answer.outcome == "auth" for answer in answers):
                raise _RunFailed("TMDB rejected the API key (HTTP 401)")
            updates = [a.update for a in answers if a.update is not None]
            for state, answer in zip(batch, answers, strict=True):
                tally.record(state, answer)
            await self._movies.apply_availability(updates)
            if not updates and tally.errors > error_limit:
                raise _RunFailed(
                    f"TMDB looks down: every call of a batch of {len(batch)} failed "
                    f"({tally.errors} of {len(states)} films failed so far)"
                )
        if tally.errors > error_limit:
            raise _RunFailed(
                f"{tally.errors} of {len(states)} films failed after retries "
                f"(limit {self._max_error_share:.0%})"
            )

    async def _ask(self, state: Availability, gate: asyncio.Semaphore) -> _Answer:
        async with gate:
            try:
                offers = await self._source.flat_rate_availability(state.id)
            except MovieSourceAuthError:
                return _Answer("auth")
            except MovieSourceError as error:
                logger.warning("TMDB failed for film %s: %s", state.id, error)
                return _Answer("error")
        outcome: Outcome = "not_found" if offers is None else "ok"
        return _Answer(outcome, next_availability(state, offers, self._clock()))

    async def _finish(
        self, run: RefreshRun, tally: "_Tally", *, failure_reason: str | None
    ) -> RefreshRun:
        finished = run.model_copy(
            update={
                "status": "failed" if failure_reason else "completed",
                "finished_at": self._clock(),
                "tmdb_calls": tally.tmdb_calls,
                "counts": tally.counts(),
                "streamable_per_service": tally.per_service(self._services),
                "failure_reason": failure_reason,
            }
        )
        await self._runs.finish_run(finished)
        return finished


class _Tally:
    """Running counts for one refresh, and each film's latest `streamable`."""

    def __init__(self) -> None:
        self.stored = 0
        self.tmdb_calls = 0
        self.refreshed = 0
        self.changed = 0
        self.left_everywhere = 0
        self.returned = 0
        self.not_found = 0
        self.errors = 0
        self.final: dict[int, list[str]] = {}

    def record(self, state: Availability, answer: _Answer) -> None:
        if answer.update is None:
            self.errors += 1
            return
        old, new = state.streamable, answer.update.streamable
        self.refreshed += 1
        self.not_found += answer.outcome == "not_found"
        self.changed += set(old) != set(new)
        self.left_everywhere += bool(old) and not new
        self.returned += not old and bool(new)
        self.final[state.id] = new

    def counts(self) -> RefreshCounts:
        return RefreshCounts(
            stored=self.stored,
            refreshed=self.refreshed,
            changed=self.changed,
            left_everywhere=self.left_everywhere,
            returned=self.returned,
            not_found=self.not_found,
            errors=self.errors,
        )

    def per_service(self, services: Sequence[str]) -> dict[str, int]:
        return {key: sum(key in keys for keys in self.final.values()) for key in services}
