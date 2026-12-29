"""Wikidata's critic scores and awards: the `CriticSource` port (feat-035, spike 26).

One SPARQL query per batch of TMDB ids (property P4947), one query at a time: the Wikidata
Query Service allows 5 parallel queries per IP and 60 s of processing a minute. The answer
is in "long" format, one UNION branch per signal, so awards and scores never multiply into a
cross product. Wikidata's structured data is CC0; the scores stay internal (Q15).

The User-Agent names the app only, without contact details (the Wikimedia policy asks for
a descriptive one).
"""

import asyncio
import logging
import re
from collections.abc import Mapping, Sequence
from types import TracebackType
from typing import Any, Final, Self

import httpx

from watch_tonight.domain.admission import CriticSignals
from watch_tonight.domain.errors import CriticSourceError
from watch_tonight.infra.tmdb import Sleep

logger = logging.getLogger(__name__)

SPARQL_ENDPOINT: Final[str] = "https://query.wikidata.org/sparql"
USER_AGENT: Final[str] = "watch-tonight/0.1 (non-commercial portfolio project; httpx)"
METACRITIC: Final[str] = "Q150248"  # P447 "review score by"
ROTTEN_TOMATOES: Final[str] = "Q105584"
TOMATOMETER: Final[str] = "Q108403393"  # P459 "determination method": Tomatometer score
MAX_ATTEMPTS: Final[int] = 3
BACKOFF_SECONDS: Final[float] = 15.0  # multiplied by the attempt number, as in spike 26
MAX_RETRY_AFTER_SECONDS: Final[float] = 120.0

QUERY: Final[str] = """
SELECT ?tmdb ?kind ?val ?method WHERE {
  VALUES ?tmdb { %s }
  ?item wdt:P4947 ?tmdb .
  {
    BIND("item" AS ?kind)
  } UNION {
    ?item p:P444 ?s . ?s ps:P444 ?val ; pq:P447 wd:%s . BIND("mc" AS ?kind)
  } UNION {
    ?item p:P444 ?s . ?s ps:P444 ?val ; pq:P447 wd:%s .
    OPTIONAL { ?s pq:P459 ?method . }
    BIND("rt" AS ?kind)
  } UNION {
    ?item wdt:P166 ?val . BIND("award" AS ?kind)
  }
}
"""

_METACRITIC_VALUE = re.compile(r"(\d{1,3})\s*/\s*100")
_TOMATOMETER_VALUE = re.compile(r"(\d{1,3})\s*%")


def sparql_query(movie_ids: Sequence[int]) -> str:
    values = " ".join(f'"{int(movie_id)}"' for movie_id in movie_ids)
    return QUERY % (values, METACRITIC, ROTTEN_TOMATOES)


def _short(uri: str) -> str:
    return uri.rsplit("/", 1)[-1]


def critic_signals_from_bindings(rows: Sequence[Mapping[str, Any]]) -> dict[int, CriticSignals]:
    """The query's rows as signals per TMDB id. A Metacritic value counts when it reads
    `NN/100`; a Rotten Tomatoes value when it reads `NN%` and its method is the Tomatometer
    or isn't stated. The highest wins; awards are counted once each."""
    seen: set[int] = set()
    metacritic: dict[int, list[float]] = {}
    tomatometer: dict[int, list[float]] = {}
    awards: dict[int, set[str]] = {}
    for row in rows:
        movie_id = int(row["tmdb"]["value"])
        seen.add(movie_id)
        kind = row["kind"]["value"]
        value = str(row.get("val", {}).get("value", "")).strip()
        if kind == "mc" and (match := _METACRITIC_VALUE.fullmatch(value)):
            metacritic.setdefault(movie_id, []).append(float(match.group(1)))
        elif kind == "rt" and (match := _TOMATOMETER_VALUE.fullmatch(value)):
            method = _short(str(row.get("method", {}).get("value", "")))
            if method in ("", TOMATOMETER):
                tomatometer.setdefault(movie_id, []).append(float(match.group(1)))
        elif kind == "award" and value:
            awards.setdefault(movie_id, set()).add(value)
    return {
        movie_id: CriticSignals(
            metacritic=max(metacritic[movie_id]) if movie_id in metacritic else None,
            rotten_tomatoes=max(tomatometer[movie_id]) if movie_id in tomatometer else None,
            awards=len(awards.get(movie_id, set())),
        )
        for movie_id in sorted(seen)
    }


class WikidataClient:
    """SPARQL over httpx; tests swap the transport for `httpx.MockTransport`."""

    def __init__(
        self,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        max_attempts: int = MAX_ATTEMPTS,
        backoff_seconds: float = BACKOFF_SECONDS,
        timeout_seconds: float = 90.0,
        sleep: Sleep = asyncio.sleep,
    ) -> None:
        self._client = httpx.AsyncClient(
            headers={"Accept": "application/sparql-results+json", "User-Agent": USER_AGENT},
            timeout=timeout_seconds,
            transport=transport,
        )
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

    async def critic_signals(self, movie_ids: Sequence[int]) -> dict[int, CriticSignals]:
        if not movie_ids:
            return {}
        rows = await self._query(sparql_query(movie_ids))
        try:
            return critic_signals_from_bindings(rows)
        except (KeyError, TypeError, ValueError, AttributeError):
            raise CriticSourceError("Wikidata: unexpected answer shape") from None

    async def _query(self, query: str) -> list[Mapping[str, Any]]:
        """The result rows. Retries 429 (after `Retry-After`), 5xx and request errors up to
        `max_attempts`; anything else, or the last failure, is a `CriticSourceError`."""
        for attempt in range(1, self._max_attempts + 1):
            backoff = self._backoff * attempt
            last = attempt == self._max_attempts
            try:
                response = await self._client.post(SPARQL_ENDPOINT, data={"query": query})
            except httpx.RequestError as error:
                if last:
                    raise CriticSourceError(f"Wikidata: {type(error).__name__}") from None
                await self._sleep(backoff)
                continue
            status = response.status_code
            if status == 200:
                try:
                    rows: list[Mapping[str, Any]] = response.json()["results"]["bindings"]
                except (ValueError, KeyError, TypeError):
                    raise CriticSourceError("Wikidata: the answer isn't SPARQL JSON") from None
                return rows
            if status == 429 or status >= 500:
                if last:
                    raise CriticSourceError(f"Wikidata: HTTP {status}")
                wait = _retry_after(response, backoff) if status == 429 else backoff
                logger.warning("Wikidata HTTP %s; retrying in %.0f s", status, wait)
                await self._sleep(wait)
                continue
            raise CriticSourceError(f"Wikidata: HTTP {status}")  # other 4xx: no retry
        raise AssertionError("unreachable")  # the loop always returns or raises


def _retry_after(response: httpx.Response, fallback: float) -> float:
    try:
        return min(float(response.headers["Retry-After"]), MAX_RETRY_AFTER_SECONDS)
    except (KeyError, ValueError):
        return fallback
