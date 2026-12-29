"""The TMDB API client: the `MovieSource` and `CatalogueSource` ports (architecture §2,
feat-020, feat-035).

`httpx.AsyncClient` with a request-rate cap and retries. In C# terms: a typed `HttpClient`
with a Polly retry policy and a rate limiter; tests swap the transport for
`httpx.MockTransport`, like a fake `HttpMessageHandler`.

The API key never appears in errors or logs: errors name the path and the status only.
(httpx logs request URLs, key included, at INFO; the job doesn't enable INFO for httpx.)
"""

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable, Mapping
from datetime import date, datetime, timedelta
from types import TracebackType
from typing import Any, Final, Self, cast

import httpx

from watch_tonight.domain.admission import Crawl, CrawledFilm, FilmDetails
from watch_tonight.domain.errors import MovieSourceAuthError, MovieSourceError
from watch_tonight.infra.tmdb_mapping import (
    BUNDLE_PARTS,
    LAUNCH_COUNTRIES,
    crawled_film_from_row,
    film_details_from_bundle,
    flat_rate_keys_from_results,
)

logger = logging.getLogger(__name__)

TMDB_API: Final[str] = "https://api.themoviedb.org/3"
DISCOVER_PATH: Final[str] = "/discover/movie"
DISCOVER_LANGUAGE: Final[str] = "en-US"
DISCOVER_MIN_VOTES: Final[int] = 10  # below that is filler for any gate (spike 16, Q1)
PAGE_CAP: Final[int] = 500  # TMDB serves pages 1 to 500
PAGE_SIZE: Final[int] = 20
RESULT_CAP: Final[int] = PAGE_CAP * PAGE_SIZE
CRAWL_CONCURRENCY: Final[int] = 8  # pages in flight; the rate limiter caps the request rate
# Under the 25.2 requests a second spike 08 measured with no 429s.
REQUESTS_PER_SECOND: Final[float] = 20.0
MAX_ATTEMPTS: Final[int] = 3
BACKOFF_SECONDS: Final[float] = 1.0  # doubled on each retry
MAX_RETRY_AFTER_SECONDS: Final[float] = 30.0

Sleep = Callable[[float], Awaitable[None]]


class RateLimiter:
    """Spaces request starts at least `1 / per_second` apart, across concurrent callers."""

    def __init__(
        self,
        per_second: float,
        *,
        sleep: Sleep = asyncio.sleep,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._interval = 1.0 / per_second
        self._sleep = sleep
        self._monotonic = monotonic
        self._next_start = 0.0
        self._lock = asyncio.Lock()

    async def wait(self) -> None:
        async with self._lock:
            now = self._monotonic()
            start = max(now, self._next_start)
            self._next_start = start + self._interval
        if start > now:
            await self._sleep(start - now)


def release_windows(until_year: int) -> list[tuple[date, date]]:
    """Release-date windows that cover 1900 to `until_year` (spike 16's `catalog.py`):
    wide for old years, which list few films, and one year each from 2016."""
    edges = [(1900, 1959), (1960, 1969), (1970, 1979), (1980, 1989), (1990, 1994), (1995, 1999)]
    edges += [(year, year + 1) for year in range(2000, 2016, 2)]
    edges += [(year, year) for year in range(2016, until_year + 1)]
    return [
        (date(first, 1, 1), date(min(last, until_year), 12, 31))
        for first, last in edges
        if first <= until_year
    ]


def discover_params(country: str, start: date, end: date) -> dict[str, str]:
    """One window's `/discover/movie` query: flat-rate offers in the country, released in
    the window, with 10 votes or more, no adult films, most popular first."""
    return {
        "watch_region": country,
        "with_watch_monetization_types": "flatrate",
        "primary_release_date.gte": start.isoformat(),
        "primary_release_date.lte": end.isoformat(),
        "vote_count.gte": str(DISCOVER_MIN_VOTES),
        "include_adult": "false",
        "include_video": "false",
        "sort_by": "popularity.desc",
        "language": DISCOVER_LANGUAGE,
    }


def _retry_after(response: httpx.Response, fallback: float) -> float:
    try:
        return min(float(response.headers["Retry-After"]), MAX_RETRY_AFTER_SECONDS)
    except (KeyError, ValueError):
        return fallback


class TmdbClient:
    """TMDB v3 API with a v3 API key (query parameter) or a v4 read token (Bearer header)."""

    def __init__(
        self,
        api_key: str,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        requests_per_second: float = REQUESTS_PER_SECOND,
        max_attempts: int = MAX_ATTEMPTS,
        backoff_seconds: float = BACKOFF_SECONDS,
        timeout_seconds: float = 20.0,
        sleep: Sleep = asyncio.sleep,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        is_token = api_key.startswith("eyJ")  # a v4 read token is a JWT
        headers = {"Authorization": f"Bearer {api_key}"} if is_token else {}
        self._auth_params: dict[str, str] = {} if is_token else {"api_key": api_key}
        self._client = httpx.AsyncClient(
            base_url=TMDB_API, headers=headers, timeout=timeout_seconds, transport=transport
        )
        self._limiter = RateLimiter(requests_per_second, sleep=sleep, monotonic=monotonic)
        self._max_attempts = max_attempts
        self._backoff = backoff_seconds
        self._sleep = sleep

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._client.aclose()

    async def flat_rate_availability(self, movie_id: int) -> list[str] | None:
        path = f"/movie/{movie_id}/watch/providers"
        body = await self._get_json(path)
        if body is None:
            return None
        try:  # an answer of an unexpected shape is one film's error, not the run's
            results: Mapping[str, Any] = body.get("results") or {}
            return flat_rate_keys_from_results(results)
        except (AttributeError, KeyError, TypeError, ValueError):
            raise MovieSourceError(f"TMDB {path}: unexpected answer shape") from None

    # --- CatalogueSource (feat-035) ---

    async def crawl(self, *, until_year: int) -> Crawl:
        """`/discover/movie` for each launch country and release window (spike 16, Q1).

        TMDB serves at most 500 pages of 20 results per query, so a window with 10,000
        results or more is split in two by date until each part is under that. Page 1 of
        each part is the planning call and is reused; the other pages run concurrently. A
        failed page is counted; a failed page 1 loses its window (its size is unknown). A
        rejected key (401) is raised.
        """
        tally = _CrawlTally()
        for country in LAUNCH_COUNTRIES:
            for start, end in release_windows(until_year):
                await self._crawl_window(country, start, end, tally)
        return Crawl(
            films=list(tally.films.values()),
            pages=tally.pages,
            pages_failed=tally.pages_failed,
            windows_lost=tally.windows_lost,
        )

    async def discover_page(
        self, country: str, start: date, end: date, *, page: int = 1
    ) -> tuple[list[CrawledFilm], int]:
        """One `/discover/movie` page of the crawl's query: its films (adult rows dropped)
        and the window's total result count."""
        params = discover_params(country, start, end) | {"page": str(page)}
        body = await self._get_json(DISCOVER_PATH, params) or {}
        tally = _CrawlTally()
        tally.add(body, country)
        return list(tally.films.values()), int(body.get("total_results") or 0)

    async def film_details(self, movie_id: int, *, fetched_at: datetime) -> FilmDetails:
        path = f"/movie/{movie_id}"
        body = await self._get_json(
            path, {"append_to_response": BUNDLE_PARTS, "language": DISCOVER_LANGUAGE}
        )
        if body is None:
            return FilmDetails(movie=None, problems=["TMDB doesn't know the film (HTTP 404)"])
        try:  # an answer of an unexpected shape is one film's error, not the run's
            return film_details_from_bundle(body, fetched_at=fetched_at)
        except (AttributeError, KeyError, TypeError, ValueError):
            raise MovieSourceError(f"TMDB {path}: unexpected answer shape") from None

    async def _crawl_window(
        self, country: str, start: date, end: date, tally: "_CrawlTally"
    ) -> None:
        params = discover_params(country, start, end)
        tally.pages += 1
        try:
            first = await self._get_json(DISCOVER_PATH, params | {"page": "1"})
        except MovieSourceAuthError:
            raise
        except MovieSourceError as error:
            logger.warning("TMDB crawl lost %s %s..%s: %s", country, start, end, error)
            tally.pages_failed += 1
            tally.windows_lost += 1
            return
        if first is None:  # /discover never answers 404; treat it as an empty window
            return
        total = int(first.get("total_results") or 0)
        if total >= RESULT_CAP and start < end:  # too many to page through: split in two
            middle = start + timedelta(days=(end - start).days // 2)
            await self._crawl_window(country, start, middle, tally)
            await self._crawl_window(country, middle + timedelta(days=1), end, tally)
            return
        if total >= RESULT_CAP:
            logger.warning(
                "TMDB crawl: %s on %s lists %s films; read 10,000", country, start, total
            )
        tally.add(first, country)
        last_page = min(PAGE_CAP, int(first.get("total_pages") or 1))
        gate = asyncio.Semaphore(CRAWL_CONCURRENCY)

        async def page(number: int) -> dict[str, Any] | MovieSourceError | None:
            async with gate:
                try:
                    return await self._get_json(DISCOVER_PATH, params | {"page": str(number)})
                except MovieSourceError as error:  # the auth error included; checked below
                    return error

        answers = await asyncio.gather(*(page(n) for n in range(2, last_page + 1)))
        tally.pages += len(answers)
        for answer in answers:
            if isinstance(answer, MovieSourceAuthError):
                raise answer
            if isinstance(answer, MovieSourceError):
                logger.warning("TMDB crawl page failed (%s): %s", country, answer)
                tally.pages_failed += 1
            elif answer is not None:
                tally.add(answer, country)

    async def provider_names(self, country: str) -> dict[int, str]:
        """TMDB's movie watch providers for a country: id → name (for the curated list)."""
        body = await self._get_json("/watch/providers/movie", {"watch_region": country})
        if body is None:
            raise MovieSourceError(f"TMDB /watch/providers/movie ({country}): HTTP 404")
        rows: list[Mapping[str, Any]] = body.get("results") or []
        return {int(row["provider_id"]): str(row["provider_name"]) for row in rows}

    async def _get_json(
        self, path: str, params: Mapping[str, str] | None = None
    ) -> dict[str, Any] | None:
        """The JSON object, or `None` on 404. Retries 429 (after `Retry-After`), 5xx and
        request errors (timeouts and broken bodies included) up to `max_attempts`, with
        doubling backoff. A 200 that isn't a JSON object is a `MovieSourceError`."""
        query = self._auth_params | dict(params or {})
        for attempt in range(1, self._max_attempts + 1):
            backoff = self._backoff * 2 ** (attempt - 1)
            last = attempt == self._max_attempts
            await self._limiter.wait()
            try:
                response = await self._client.get(path, params=query)
            except httpx.RequestError as error:
                if last:
                    raise MovieSourceError(f"TMDB {path}: {type(error).__name__}") from None
                await self._sleep(backoff)
                continue
            status = response.status_code
            if status == 200:
                try:
                    body: object = response.json()
                except ValueError:
                    body = None
                if not isinstance(body, dict):
                    raise MovieSourceError(f"TMDB {path}: the answer isn't a JSON object")
                return cast(dict[str, Any], body)
            if status == 404:
                return None
            if status == 401:
                raise MovieSourceAuthError("TMDB rejected the API key (HTTP 401)")
            if status == 429 or status >= 500:
                if last:
                    raise MovieSourceError(f"TMDB {path}: HTTP {status}")
                await self._sleep(_retry_after(response, backoff) if status == 429 else backoff)
                continue
            raise MovieSourceError(f"TMDB {path}: HTTP {status}")  # other 4xx: no retry
        raise AssertionError("unreachable")  # the loop always returns or raises


class _CrawlTally:
    """The films found so far, merged by id across countries, and the page counts."""

    def __init__(self) -> None:
        self.films: dict[int, CrawledFilm] = {}
        self.pages = 0  # every /discover request: page 1 of a window that was split included
        self.pages_failed = 0
        self.windows_lost = 0

    def add(self, body: Mapping[str, Any], country: str) -> None:
        rows: list[Mapping[str, Any]] = body.get("results") or []
        for row in rows:
            try:
                film = crawled_film_from_row(row, country)
            except (KeyError, TypeError, ValueError):
                logger.warning("TMDB crawl: skipped a row of an unexpected shape")
                continue
            if film is None:
                continue
            known = self.films.get(film.id)
            if known is None:
                self.films[film.id] = film
            elif country not in known.countries:
                self.films[film.id] = known.model_copy(
                    update={"countries": [*known.countries, country]}
                )
