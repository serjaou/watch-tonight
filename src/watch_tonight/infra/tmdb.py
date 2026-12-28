"""The TMDB API client: the `MovieSource` port (architecture §2, feat-020).

`httpx.AsyncClient` with a request-rate cap and retries. In C# terms: a typed `HttpClient`
with a Polly retry policy and a rate limiter; tests swap the transport for
`httpx.MockTransport`, like a fake `HttpMessageHandler`.

The API key never appears in errors or logs: errors name the path and the status only.
(httpx logs request URLs, key included, at INFO; the job doesn't enable INFO for httpx.)
"""

import asyncio
import time
from collections.abc import Awaitable, Callable, Mapping
from types import TracebackType
from typing import Any, Final, Self, cast

import httpx

from watch_tonight.domain.errors import MovieSourceAuthError, MovieSourceError
from watch_tonight.infra.tmdb_mapping import flat_rate_keys_from_results

TMDB_API: Final[str] = "https://api.themoviedb.org/3"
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
