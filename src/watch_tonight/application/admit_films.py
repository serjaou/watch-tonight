"""Admission (feat-035, `docs/specs/35-admission.md`): which films the daily job stores.

One run:
1. Crawl `/discover/movie` for the launch countries (the adapter slices it).
2. Write today's TMDB numbers onto the stored films the crawl lists (no extra calls).
3. Screen the candidates (crawled, not stored) on the crawl row; ask Wikidata for the critic
   score of the old films the screen leaves open.
4. Fetch the bundle of each film admitted so far; store those that pass the data checks and
   stream flat-rate in a launch country.
5. Star power: read the cast counts once, after step 4's films are stored, then fetch the
   bundles of the films still open and store those that reach the line.
6. Critic fields: for films never checked; for every stored film, as a separate
   `critic_refresh` run, when the last one is 30 days old.
7. Record the run in `ingestion_runs`.

New films are only ever inserted, never replaced, so a profiled film keeps its profile. In
C# terms this is a command handler with its ports injected, and the clock like `TimeProvider`.
"""

import asyncio
import logging
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Final

from watch_tonight.domain.admission import (
    ADMISSION_KIND,
    CRITIC_REFRESH_KIND,
    GATE_VERSION,
    STAR_POWER_BILLING,
    WIKIDATA_BATCH,
    AdmissionCounts,
    AdmittedCounts,
    CrawledFilm,
    CriticRefreshCounts,
    CriticUpdate,
    FilmDetails,
    RejectedCounts,
    RejectionReason,
    bundle_rejection,
    critic_refresh_due,
    critic_update,
    old_film_rule,
    screen,
    signals_from_crawl,
    star_power,
)
from watch_tonight.domain.availability import MAX_ERROR_SHARE
from watch_tonight.domain.errors import CriticSourceError, MovieSourceAuthError, MovieSourceError
from watch_tonight.domain.movie import AdmissionRule, CatalogueMovie
from watch_tonight.domain.ports import CatalogueSource, CatalogueStore, CriticSource, RunLog
from watch_tonight.domain.providers import curated_service_keys
from watch_tonight.domain.runs import IngestionRun

AdmissionRun = IngestionRun[AdmissionCounts]
CriticRefreshRun = IngestionRun[CriticRefreshCounts]

logger = logging.getLogger(__name__)

BUNDLE_BATCH: Final[int] = 500  # bundles per insert; TMDB calls run concurrently within one
CONCURRENCY: Final[int] = 8  # calls in flight; the TMDB client also caps the request rate
# A whole batch of at least this many bundle calls failing means TMDB looks down: stop.
DOWN_BATCH: Final[int] = 20


class _RunFailed(Exception):
    """Stops a run early; the message becomes the run's `failure_reason`."""


@dataclass(frozen=True)
class _Fetched:
    film: CrawledFilm
    details: FilmDetails | None  # None when the call still failed after retries


class AdmitFilms:
    def __init__(
        self,
        source: CatalogueSource,
        critics: CriticSource,
        store: CatalogueStore,
        runs: RunLog,
        *,
        clock: Callable[[], datetime],
        services: Iterable[str] | None = None,
        max_error_share: float = MAX_ERROR_SHARE,
        bundle_batch: int = BUNDLE_BATCH,
        concurrency: int = CONCURRENCY,
        critic_batch: int = WIKIDATA_BATCH,
    ) -> None:
        self._source = source
        self._critics = critics
        self._store = store
        self._runs = runs
        self._clock = clock
        self._services = set(services if services is not None else curated_service_keys())
        self._max_error_share = max_error_share
        self._bundle_batch = bundle_batch
        self._concurrency = concurrency
        self._critic_batch = critic_batch

    async def run(self) -> AdmissionRun:
        """Admit today's films and return the finished run record.

        The run goes on after a failed page, bundle or Wikidata batch, so it admits what it
        can; it is `failed` at the end when more than `max_error_share` of the crawl pages
        or of the bundle calls still failed after retries, a crawl window was lost, or a
        Wikidata batch failed. It stops early only when TMDB rejects the key (on the crawl,
        before any write; on a bundle call, at once) or a whole batch of bundle calls failed.
        Films already stored stay. Database
        errors propagate after the failure is recorded, if the database still answers.
        """
        started = AdmissionRun(
            kind=ADMISSION_KIND,
            status="running",
            started_at=self._clock(),
            counts=AdmissionCounts(),
        )
        run = started.model_copy(update={"id": await self._runs.start_run(started)})
        tally = _Tally(now=started.started_at)
        try:
            await self._admit(tally)
        except _RunFailed as failure:
            return await self._finish(run, tally, [str(failure)])
        except Exception as error:
            try:
                await self._finish(run, tally, [f"unexpected error: {type(error).__name__}"])
            except Exception:  # the database may be the thing that failed
                logger.exception("Could not record the failed run")
            raise
        return await self._finish(run, tally, self._problems(tally))

    async def _admit(self, t: "_Tally") -> None:
        stored = await self._store.stored_ids()
        t.stored_before = len(stored)
        try:
            crawl = await self._source.crawl(until_year=t.now.year)
        except MovieSourceAuthError:
            raise _RunFailed("TMDB rejected the API key (HTTP 401)") from None
        t.tmdb_calls += crawl.pages
        t.crawl_pages = crawl.pages
        t.crawl_pages_failed = crawl.pages_failed
        t.windows_lost = crawl.windows_lost
        t.crawled = len(crawl.films)

        # 2. Today's numbers for the stored films the crawl lists.
        signals = [signals_from_crawl(f) for f in crawl.films if f.id in stored]
        await self._store.apply_signals(signals)
        t.signals_refreshed = len(signals)

        # 3. Screen the candidates; the critic score for the old films left open.
        candidates = sorted((f for f in crawl.films if f.id not in stored), key=lambda f: f.id)
        t.candidates = len(candidates)
        admitted: list[tuple[CrawledFilm, AdmissionRule]] = []
        open_films: list[CrawledFilm] = []
        for film in candidates:
            verdict = screen(film, run_year=t.now.year)
            if verdict.rejected_for is not None:
                t.reject(verdict.rejected_for)
            elif verdict.admitted_by is not None:
                admitted.append((film, verdict.admitted_by))
            else:
                open_films.append(film)
        critic = await self._critic_updates([f.id for f in open_films], t)
        still_open: list[CrawledFilm] = []
        for film in open_films:
            update = critic.get(film.id)
            score = update.critic_score if update else None
            if old_film_rule(critic_score=score, star_power=None) == "critic":
                admitted.append((film, "critic"))
            else:
                still_open.append(film)

        # 4. The bundles of the films admitted so far.
        rules: dict[int, AdmissionRule] = {f.id: rule for f, rule in admitted}
        for batch in _batches([f for f, _ in admitted], self._bundle_batch):
            fetched = await self._fetch(batch, t)
            keep = [x for x in fetched if self._passes_bundle(x, t)]
            await self._insert([(x, rules[x.film.id]) for x in keep], critic, t)

        # 5. Star power for the old films still open, over the films stored by now.
        if still_open:
            bundles: list[_Fetched] = []
            for batch in _batches(still_open, self._bundle_batch):
                bundles += await self._fetch(batch, t)
            valid = [x for x in bundles if self._passes_bundle(x, t)]
            t.star_power_checked = len(valid)
            people = {p for x in valid for p in _cast_ids(x)[:STAR_POWER_BILLING]}
            counts = await self._store.cast_counts(people)
            by_star_power: list[tuple[_Fetched, AdmissionRule]] = []
            for x in valid:
                update = critic.get(x.film.id)
                rule = old_film_rule(
                    critic_score=update.critic_score if update else None,
                    star_power=star_power(_cast_ids(x), counts),
                )
                if rule is None:
                    t.reject("old_film")
                else:
                    by_star_power.append((x, rule))
            await self._insert(by_star_power, critic, t)

        # 6. Critic fields.
        last = await self._runs.last_completed_run(CRITIC_REFRESH_KIND)
        if critic_refresh_due(last.started_at if last else None, t.now):
            await self._refresh_critics(t)
        else:
            ids = await self._store.critic_check_ids(every_film=False)
            updates = await self._critic_updates(ids, t)
            await self._store.apply_critic(list(updates.values()))
            t.critic_checked += len(updates)

    def _passes_bundle(self, fetched: _Fetched, t: "_Tally") -> bool:
        if fetched.details is None:  # the call failed: counted in `errors`
            return False
        reason = bundle_rejection(fetched.details)
        if reason is not None:
            t.reject(reason)
            return False
        return True

    async def _fetch(self, films: Sequence[CrawledFilm], t: "_Tally") -> list[_Fetched]:
        """One bundle per film, concurrently. A failed call is counted and its film skipped
        (it stays a candidate)."""
        gate = asyncio.Semaphore(self._concurrency)

        async def one(film: CrawledFilm) -> _Fetched | MovieSourceAuthError:
            async with gate:
                try:
                    details = await self._source.film_details(film.id, fetched_at=t.now)
                except MovieSourceAuthError as error:
                    return error
                except MovieSourceError as error:
                    logger.warning("TMDB bundle failed for film %s: %s", film.id, error)
                    return _Fetched(film, None)
            return _Fetched(film, details)

        answers = await asyncio.gather(*(one(film) for film in films))
        t.tmdb_calls += len(answers)
        t.bundle_calls += len(answers)
        if any(isinstance(a, MovieSourceAuthError) for a in answers):
            raise _RunFailed("TMDB rejected the API key (HTTP 401)")
        fetched = [a for a in answers if isinstance(a, _Fetched)]
        failed = sum(x.details is None for x in fetched)
        t.errors += failed
        if failed == len(fetched) >= DOWN_BATCH:
            raise _RunFailed(
                f"TMDB looks down: every bundle call of a batch of {failed} failed "
                f"({t.errors} of {t.bundle_calls} so far)"
            )
        return fetched

    async def _insert(
        self,
        admitted: Sequence[tuple[_Fetched, AdmissionRule]],
        critic: dict[int, CriticUpdate],
        t: "_Tally",
    ) -> None:
        movies: list[CatalogueMovie] = []
        for fetched, rule in admitted:
            assert fetched.details is not None and fetched.details.movie is not None
            fields = signals_from_crawl(fetched.film).model_dump(exclude={"id"}) | {
                "admitted_at": t.now,
                "admitted_by": rule,
                "gate_version": GATE_VERSION,
            }
            if (update := critic.get(fetched.film.id)) is not None:
                fields |= update.model_dump(exclude={"id"})
            movies.append(fetched.details.movie.model_copy(update=fields))
        if not movies:
            return
        inserted = await self._store.admit(movies)
        if len(inserted) != len(movies):  # e.g. another run stored them meanwhile
            logger.warning("%s admitted films were stored already", len(movies) - len(inserted))
        for movie, (_, rule) in zip(movies, admitted, strict=True):
            if movie.id not in inserted:  # counted by the run that stored it
                continue
            t.admitted[rule] += 1
            t.not_on_curated_service += not (set(movie.streamable) & self._services)
            t.critic_checked += movie.critic_checked_at is not None

    async def _critic_updates(
        self, movie_ids: Sequence[int], t: "_Tally"
    ) -> dict[int, CriticUpdate]:
        """The critic fields of these films, one Wikidata query per batch. The films of a
        batch that still fails get none (they skip the critic check)."""
        updates: dict[int, CriticUpdate] = {}
        for batch in _batches(movie_ids, self._critic_batch):
            t.wikidata_queries += 1
            try:
                signals = await self._critics.critic_signals(batch)
            except CriticSourceError as error:
                logger.warning("Wikidata batch of %s films failed: %s", len(batch), error)
                t.critic_errors += len(batch)
                continue
            for movie_id in batch:
                updates[movie_id] = critic_update(movie_id, signals.get(movie_id), t.now)
        return updates

    async def _refresh_critics(self, t: "_Tally") -> None:
        """The monthly pass over every stored film, recorded as its own `critic_refresh` run
        (written batch by batch, so a failure keeps what was read)."""
        started = CriticRefreshRun(
            kind=CRITIC_REFRESH_KIND,
            status="running",
            started_at=self._clock(),
            counts=CriticRefreshCounts(),
        )
        run = started.model_copy(update={"id": await self._runs.start_run(started)})
        ids = await self._store.critic_check_ids(every_film=True)
        queries = checked = with_score = errors = 0
        for batch in _batches(ids, self._critic_batch):
            queries += 1
            try:
                signals = await self._critics.critic_signals(batch)
            except CriticSourceError as error:
                logger.warning("Wikidata batch of %s films failed: %s", len(batch), error)
                errors += len(batch)
                continue
            updates = [critic_update(i, signals.get(i), t.now) for i in batch]
            await self._store.apply_critic(updates)
            checked += len(updates)
            with_score += sum(u.critic_score is not None for u in updates)
        reason = f"Wikidata failed for {errors} of {len(ids)} films" if errors else None
        await self._runs.finish_run(
            run.model_copy(
                update={
                    "status": "failed" if reason else "completed",
                    "finished_at": self._clock(),
                    "wikidata_queries": queries,
                    "counts": CriticRefreshCounts(
                        stored=len(ids), checked=checked, with_score=with_score, errors=errors
                    ),
                    "failure_reason": reason,
                }
            )
        )
        if reason:
            t.critic_refresh_failure = f"the monthly critic refresh failed: {reason}"

    def _problems(self, t: "_Tally") -> list[str]:
        """Why a run that went to the end failed, if it did."""
        problems: list[str] = []
        limit = f"after retries (limit {self._max_error_share:.0%})"
        if t.windows_lost:
            problems.append(f"{t.windows_lost} crawl windows lost: their first page failed")
        if t.crawl_pages_failed > self._max_error_share * t.crawl_pages:
            problems.append(f"{t.crawl_pages_failed} of {t.crawl_pages} crawl pages failed {limit}")
        if t.errors > self._max_error_share * t.bundle_calls:
            problems.append(f"{t.errors} of {t.bundle_calls} bundle calls failed {limit}")
        if t.critic_errors:
            problems.append(f"Wikidata failed for {t.critic_errors} films")
        if t.critic_refresh_failure:
            problems.append(t.critic_refresh_failure)
        return problems

    async def _finish(self, run: AdmissionRun, t: "_Tally", problems: list[str]) -> AdmissionRun:
        finished = run.model_copy(
            update={
                "status": "failed" if problems else "completed",
                "finished_at": self._clock(),
                "tmdb_calls": t.tmdb_calls,
                "wikidata_queries": t.wikidata_queries,
                "counts": t.counts(),
                "failure_reason": "; ".join(problems) or None,
            }
        )
        await self._runs.finish_run(finished)
        return finished


def _cast_ids(fetched: _Fetched) -> list[int]:
    assert fetched.details is not None and fetched.details.movie is not None
    return fetched.details.movie.cast_ids


def _batches[T](items: Sequence[T], size: int) -> list[Sequence[T]]:
    return [items[start : start + size] for start in range(0, len(items), size)]


@dataclass
class _Tally:
    """Running counts for one admission run."""

    now: datetime  # the run's start: the time stamp of every film it writes
    stored_before: int = 0
    crawled: int = 0
    crawl_pages: int = 0
    crawl_pages_failed: int = 0
    windows_lost: int = 0
    signals_refreshed: int = 0
    candidates: int = 0
    tmdb_calls: int = 0
    bundle_calls: int = 0
    errors: int = 0
    wikidata_queries: int = 0
    star_power_checked: int = 0
    not_on_curated_service: int = 0
    critic_checked: int = 0
    critic_errors: int = 0
    critic_refresh_failure: str | None = None
    admitted: Counter[AdmissionRule] = field(default_factory=Counter[AdmissionRule])
    rejected: Counter[RejectionReason] = field(default_factory=Counter[RejectionReason])

    def reject(self, reason: RejectionReason) -> None:
        self.rejected[reason] += 1

    def counts(self) -> AdmissionCounts:
        return AdmissionCounts(
            crawled=self.crawled,
            crawl_pages_failed=self.crawl_pages_failed,
            stored_before=self.stored_before,
            signals_refreshed=self.signals_refreshed,
            candidates=self.candidates,
            admitted=AdmittedCounts.model_validate(dict(self.admitted)),
            rejected=RejectedCounts.model_validate(dict(self.rejected)),
            errors=self.errors,
            star_power_checked=self.star_power_checked,
            not_on_curated_service=self.not_on_curated_service,
            critic_checked=self.critic_checked,
            critic_errors=self.critic_errors,
        )
