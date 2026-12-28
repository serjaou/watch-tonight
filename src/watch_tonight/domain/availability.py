"""The daily availability refresh (feat-020): what a stored film's availability becomes.

Pure rules, no I/O. TMDB's answer arrives here already reduced to `"country:provider"` keys
of flat-rate offers in the launch countries (P1); the TMDB adapter does that reduction.
"""

from datetime import datetime
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict, Field

REFRESH_KIND: Final[str] = "availability_refresh"
# A run fails when more than this share of stored films still fail after retries.
MAX_ERROR_SHARE: Final[float] = 0.01


class Availability(BaseModel):
    """The availability fields of one stored film: what the refresh reads and writes."""

    model_config = ConfigDict(frozen=True)

    id: int
    streamable: list[str]  # "country:provider", flat-rate only (P1)
    availability_updated_at: datetime
    unstreamable_since: datetime | None = None


def next_availability(
    current: Availability, offers: list[str] | None, refreshed_at: datetime
) -> Availability:
    """The film's availability after TMDB answered at `refreshed_at`.

    `offers` is `None` when TMDB doesn't know the film any more (HTTP 404): it streams
    nowhere. `unstreamable_since` is `None` while the film streams somewhere, the refresh
    time when it stops, and otherwise keeps its earliest date (architecture Q17), so
    eviction by age could find it.
    """
    streamable = list(dict.fromkeys(offers or []))
    if streamable:
        since = None
    elif not current.streamable and current.unstreamable_since is not None:
        since = min(current.unstreamable_since, refreshed_at)
    else:
        since = refreshed_at
    return Availability(
        id=current.id,
        streamable=streamable,
        availability_updated_at=refreshed_at,
        unstreamable_since=since,
    )


def freshness_date(
    *,
    last_completed_start: datetime | None,
    refresh_has_run: bool,
    newest_film: datetime | None,
    oldest_film: datetime | None,
) -> datetime | None:
    """The catalogue's "availability last refreshed" date for responses (P6).

    - The start of the last completed refresh: every film it refreshed is at least that fresh.
    - No refresh ever ran (a seeded catalogue): the newest film date, as before feat-020.
    - Refreshes ran but none completed: the oldest film date, so a failed or killed first run
      never makes the catalogue look fresher than its stalest film.
    """
    if last_completed_start is not None:
        return last_completed_start
    return oldest_film if refresh_has_run else newest_film


class RefreshCounts(BaseModel):
    """What one refresh did. `refreshed` includes `not_found`; `errors` are films whose
    call still failed after retries (they keep their last known availability)."""

    model_config = ConfigDict(frozen=True)

    stored: int = 0
    refreshed: int = 0
    changed: int = 0
    left_everywhere: int = 0
    returned: int = 0
    not_found: int = 0
    errors: int = 0


RunStatus = Literal["running", "completed", "failed"]


class IngestionRun(BaseModel):
    """One job run, as stored in `ingestion_runs` (architecture §4, §6)."""

    model_config = ConfigDict(frozen=True)

    id: str | None = None  # set by the run log when the run starts
    kind: str
    status: RunStatus
    started_at: datetime
    finished_at: datetime | None = None
    tmdb_calls: int = 0  # films asked (one call each); the client's retries aren't counted
    counts: RefreshCounts = Field(default_factory=RefreshCounts)
    # Stored films streamable on each curated service, e.g. {"ES:8": 120}.
    streamable_per_service: dict[str, int] = Field(default_factory=dict[str, int])
    failure_reason: str | None = None
