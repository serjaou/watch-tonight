"""Enrichment (feat-021, `docs/specs/21-enrich-embed.md`): every stored film gets a profile and
a vector, so the films admission stores become searchable.

A run reads every film's profile inputs and provenance, keeps the films whose profile or
vector is out of date (`domain/enrichment.py`), most popular first, and works through them
in chunks: the chunk's profiles from the LLM (a few calls at a time), then all its vectors
in one embedding call, then one write. It stops starting LLM calls at its spending limit;
the films it didn't reach wait for the next run. Each run is recorded in `ingestion_runs`.
In C# terms this is a command handler with its clock injected, like `TimeProvider`.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Final

from watch_tonight.domain.availability import MAX_ERROR_SHARE
from watch_tonight.domain.enrichment import (
    DEFAULT_MAX_COST_USD,
    ENRICHMENT_KIND,
    EnrichmentCounts,
    EnrichmentState,
    EnrichmentUpdate,
    GeneratedFields,
    Versions,
    Work,
    needed_work,
    work_order,
)
from watch_tonight.domain.errors import LanguageModelAccessError, LanguageModelError
from watch_tonight.domain.movie import profile_text
from watch_tonight.domain.ports import (
    DocumentEmbedder,
    GeneratedProfile,
    MovieProfiler,
    ProfileStore,
    RunLog,
    Usage,
)
from watch_tonight.domain.profiling import ProfileInput
from watch_tonight.domain.runs import IngestionRun

EnrichmentRun = IngestionRun[EnrichmentCounts]
# How the daily job runs this step: build it only when its turn comes (the embedding model
# then loads after admission and the refresh), and return the finished run.
EnrichStep = Callable[[], Awaitable[EnrichmentRun]]

logger = logging.getLogger(__name__)

CHUNK_SIZE: Final[int] = 100  # films per embedding call and per write: a crash loses one
CONCURRENCY: Final[int] = 8  # LLM calls in flight; the OpenAI client retries 429s itself
# This many LLM calls failing in a row means OpenAI looks down: stop.
DOWN_STREAK: Final[int] = 20
# A run fails only when more than `max_error_share` of the films it tried AND more than this
# many failed (owner, 2026-12-30): a daily run tries about 25 films, so one film that never
# gets a valid profile would otherwise fail every run (and its Cloud Run retry).
MIN_ERRORS_TO_FAIL: Final[int] = 5
# Sums of float costs can land a hair under the limit (five calls at 0.001 → 0.004999…).
_COST_EPSILON: Final[float] = 1e-9


class _RunFailed(Exception):
    """Stops a run; the message becomes the run's `failure_reason`."""


@dataclass(frozen=True)
class _Done:
    """A film ready to embed: with a new profile, or (vector only) with its stored one."""

    state: EnrichmentState
    generated: GeneratedProfile | None


class EnrichFilms:
    def __init__(
        self,
        profiler: MovieProfiler,
        embedder: DocumentEmbedder,
        store: ProfileStore,
        runs: RunLog,
        *,
        versions: Versions,
        clock: Callable[[], datetime],
        max_cost_usd: float = DEFAULT_MAX_COST_USD,
        limit: int | None = None,
        concurrency: int = CONCURRENCY,
        chunk_size: int = CHUNK_SIZE,
        max_error_share: float = MAX_ERROR_SHARE,
        min_errors_to_fail: int = MIN_ERRORS_TO_FAIL,
    ) -> None:
        if versions.embedding_model != embedder.model_name:
            # Films would store one model name while the run compares against another, and
            # every run would redo every vector.
            raise ValueError(
                f"versions.embedding_model {versions.embedding_model!r} is not the "
                f"embedder's {embedder.model_name!r}"
            )
        self._profiler = profiler
        self._embedder = embedder
        self._store = store
        self._runs = runs
        self._versions = versions
        self._clock = clock
        self._max_cost = max_cost_usd
        self._limit = limit
        self._concurrency = concurrency
        self._chunk_size = chunk_size
        self._max_error_share = max_error_share
        self._min_errors_to_fail = min_errors_to_fail

    async def run(self) -> EnrichmentRun:
        """Enrich what is out of date and return the finished run record.

        The run fails when more than `max_error_share` of the films it tried, and more than
        `min_errors_to_fail` films, still failed. It stops at once when OpenAI rejects the
        key or the quota is used up, or when `DOWN_STREAK` calls fail in a row. Films already
        written keep their new profile. Reaching the spending limit is not a failure.
        Database and embedding errors propagate after the failure is recorded, if the
        database still answers.
        """
        started = EnrichmentRun(
            kind=ENRICHMENT_KIND,
            status="running",
            started_at=self._clock(),
            counts=EnrichmentCounts(max_cost_usd=self._max_cost),
        )
        run = started.model_copy(update={"id": await self._runs.start_run(started)})
        tally = _Tally()
        try:
            await self._enrich_all(tally, updated_at=run.started_at)
        except _RunFailed as failure:
            return await self._finish(run, tally, failure_reason=str(failure))
        except Exception as error:
            reason = f"unexpected error: {type(error).__name__}"
            # Every film not written and not failed waits for the next run, including the
            # chunk that was lost and the chunks not reached.
            tally.left_for_next_run = (
                tally.needed_profile + tally.needed_vector_only - tally.embedded - tally.errors
            )
            try:
                await self._finish(run, tally, failure_reason=reason)
            except Exception:  # the database may be the thing that failed
                logger.exception("Could not record the failed run")
            raise
        return await self._finish(run, tally, failure_reason=None)

    async def _enrich_all(self, tally: "_Tally", *, updated_at: datetime) -> None:
        states = await self._store.enrichment_states()
        tally.stored = len(states)
        work: list[tuple[EnrichmentState, Work]] = [
            (state, kind)
            for state in work_order(states)
            if (kind := needed_work(state, self._versions)) is not None
        ]
        tally.needed_profile = sum(kind == "profile" for _, kind in work)
        tally.needed_vector_only = len(work) - tally.needed_profile
        if self._limit is not None and len(work) > self._limit:
            tally.left_for_next_run += len(work) - self._limit
            work = work[: self._limit]
        gate = asyncio.Semaphore(self._concurrency)
        position = 0
        while position < len(work):
            chunk = work[position : position + self._chunk_size]
            position += len(chunk)
            done = await asyncio.gather(*(self._prepare(s, k, gate, tally) for s, k in chunk))
            await self._write([d for d in done if d is not None], tally, updated_at)
            logger.info(
                "Enrichment: %d of %d films handled, %d profiled, %d errors, $%.4f spent",
                position,
                len(work),
                tally.profiled,
                tally.errors,
                tally.cost_usd,
            )
            if tally.stop_reason is not None:
                tally.left_for_next_run += len(work) - position
                raise _RunFailed(tally.stop_reason)
            if self._spent_out(tally):
                # No call starts past the limit, so the films still needing a profile wait
                # for the next run; vector-only films need no call and are still done.
                rest = work[position:]
                vector_only = [item for item in rest if item[1] == "vector"]
                if len(vector_only) < len(rest):
                    tally.left_for_next_run += len(rest) - len(vector_only)
                    logger.info(
                        "Spending limit $%.2f reached: %d films wait for the next run",
                        self._max_cost,
                        tally.left_for_next_run,
                    )
                    work = work[:position] + vector_only
        if tally.errors > max(self._max_error_share * tally.attempted, self._min_errors_to_fail):
            raise _RunFailed(
                f"{tally.errors} of {tally.attempted} films failed after the retry (limit: "
                f"more than {self._max_error_share:.0%} and more than {self._min_errors_to_fail})"
            )

    async def _prepare(
        self, state: EnrichmentState, kind: Work, gate: asyncio.Semaphore, tally: "_Tally"
    ) -> _Done | None:
        """A new profile from the LLM, or nothing to do before embedding (vector only).
        `None` when the film is skipped (limit reached, run stopping) or its call failed."""
        if kind == "vector":
            return _Done(state, generated=None)
        async with gate:
            # Checked when the call would start, so no new call starts past the limit;
            # calls already sent finish and are stored.
            if tally.stop_reason is not None or self._spent_out(tally):
                tally.left_for_next_run += 1
                return None
            tally.attempted += 1
            try:
                generated = await self._profiler.profile(ProfileInput.from_movie(state.film))
            except LanguageModelAccessError as error:
                tally.failed(error.usage)
                tally.stop_reason = "OpenAI rejected the key, or the quota is used up"
                return None
            except LanguageModelError as error:
                logger.warning("Profile failed for film %s: %s", state.film.id, error)
                tally.failed(error.usage)
                if tally.failure_streak >= DOWN_STREAK and tally.stop_reason is None:
                    tally.stop_reason = f"OpenAI looks down: {DOWN_STREAK} calls in a row failed"
                return None
        tally.succeeded(generated.usage)
        return _Done(state, generated)

    def _spent_out(self, tally: "_Tally") -> bool:
        return tally.cost_usd >= self._max_cost - _COST_EPSILON

    async def _write(self, done: Sequence[_Done], tally: "_Tally", updated_at: datetime) -> None:
        """Embed the chunk's profile texts in one call, then write each film's profile and
        vector together, so a film never has one without the other."""
        if not done:
            return
        profiles = [d.generated.profile if d.generated else d.state.profile for d in done]
        texts = [profile_text(profile) for profile in profiles if profile is not None]
        if len(texts) != len(done):  # needed_work never asks for a vector without a profile
            raise ValueError("A film to embed has no profile")
        # On a worker thread (like `await Task.Run(...)`): the model is CPU-bound, and a
        # synchronous call would stall the event loop and the LLM calls in flight.
        vectors = await asyncio.to_thread(self._embedder.embed_documents, texts)
        updates = [
            EnrichmentUpdate(
                id=d.state.film.id,
                embedding=vector,
                embedding_model=self._embedder.model_name,
                updated_at=updated_at,
                generated=None
                if d.generated is None
                else GeneratedFields(
                    profile=d.generated.profile,
                    prompt_version=d.generated.prompt_version,
                    model=d.generated.model,
                    source_hash=d.generated.source_hash,
                ),
            )
            for d, vector in zip(done, vectors, strict=True)
        ]
        await self._store.apply_enrichment(updates)
        tally.profiled += sum(update.generated is not None for update in updates)
        tally.embedded += len(updates)

    async def _finish(
        self, run: EnrichmentRun, tally: "_Tally", *, failure_reason: str | None
    ) -> EnrichmentRun:
        finished = run.model_copy(
            update={
                "status": "failed" if failure_reason else "completed",
                "finished_at": self._clock(),
                "counts": tally.counts(self._max_cost),
                "failure_reason": failure_reason,
            }
        )
        await self._runs.finish_run(finished)
        return finished


class _Tally:
    """Running counts and spend for one run, shared by the calls in flight (one event loop
    thread, so no lock is needed between awaits)."""

    def __init__(self) -> None:
        self.stored = 0
        self.needed_profile = 0
        self.needed_vector_only = 0
        self.profiled = 0
        self.embedded = 0
        self.errors = 0
        self.left_for_next_run = 0
        self.attempted = 0
        self.failure_streak = 0
        self.stop_reason: str | None = None
        self.input_tokens = 0
        self.output_tokens = 0
        self.cost_usd = 0.0
        self.retries = 0

    def _spend(self, usage: Usage) -> None:
        self.input_tokens += usage.input_tokens
        self.output_tokens += usage.output_tokens
        self.cost_usd += usage.cost_usd
        self.retries += usage.retries

    def succeeded(self, usage: Usage) -> None:
        self._spend(usage)
        self.failure_streak = 0

    def failed(self, usage: Usage) -> None:
        """A call that still failed: its spent tokens count, and the film is an error."""
        self._spend(usage)
        self.errors += 1
        self.failure_streak += 1

    def counts(self, max_cost_usd: float) -> EnrichmentCounts:
        return EnrichmentCounts(
            stored=self.stored,
            needed_profile=self.needed_profile,
            needed_vector_only=self.needed_vector_only,
            profiled=self.profiled,
            embedded=self.embedded,
            errors=self.errors,
            left_for_next_run=self.left_for_next_run,
            max_cost_usd=max_cost_usd,
            input_tokens=self.input_tokens,
            output_tokens=self.output_tokens,
            cost_usd=round(self.cost_usd, 8),
            retries=self.retries,
        )
