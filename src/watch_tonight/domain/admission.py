"""Admission: which films the daily job stores (feat-035, `docs/specs/35-admission.md`).

The corpus gate approved in spike 26 (Option B star power, without the era rule), as pure
functions with pinned constants: changing one is a gate revision (`GATE_VERSION`). No I/O;
the TMDB and Wikidata adapters bring the data in already parsed.

The gate runs in stages, because each stage costs more than the one before:
1. `screen` on the `/discover` row (free: the crawl already has it): the data checks it can
   see, the floor, the vote rule, and the old-film rule's vote branch.
2. The critic score from Wikidata, only for old films the screen left open.
3. The TMDB bundle: the data checks on the full record, and a flat-rate offer.
4. Star power, from the cast counts of stored films, for the old films still open.
"""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict, Field

from watch_tonight.domain.movie import AdmissionRule, CatalogueMovie, CriticSourceName

ADMISSION_KIND: Final[str] = "admission"
CRITIC_REFRESH_KIND: Final[str] = "critic_refresh"
GATE_VERSION: Final[int] = 1  # feat-036 (the era rule) makes it 2

# Weighted rating (WR) with pinned constants (architecture §4, ADR 0008).
PRIOR_MEAN: Final[float] = 6.08  # C
PRIOR_VOTES: Final[int] = 50  # m
FLOOR_WR: Final[float] = 5.0
# The old-film rule: a film older than OLD_AGE years with WR below OLD_WR needs one of these.
OLD_AGE: Final[int] = 25
OLD_WR: Final[float] = 6.3
OLD_POPULAR_VOTES: Final[int] = 1_000
CRITIC_LINE: Final[float] = 70.0
STAR_POWER_LINE: Final[int] = 15
STAR_POWER_BILLING: Final[int] = 3  # a candidate's top-billed actors that count
CAST_IDS_SIZE: Final[int] = 5  # a stored film's top-billed actors (`cast_ids`)

CRITIC_REFRESH_DAYS: Final[int] = 30
WIKIDATA_BATCH: Final[int] = 400  # TMDB ids per SPARQL query (spike 26)

RejectionReason = Literal["floor", "votes", "old_film", "data", "no_flat_rate"]


def weighted_rating(vote_average: float, vote_count: int) -> float:
    """WR = v/(v+m)·R + m/(v+m)·C: few votes pull the average towards C."""
    votes = max(vote_count, 0)
    return (votes * vote_average + PRIOR_VOTES * PRIOR_MEAN) / (votes + PRIOR_VOTES)


def vote_need(age: int) -> int:
    """The vote rule (G7): newer films need fewer votes."""
    if age <= 1:
        return 20
    if age <= 3:
        return 60
    if age <= 10:
        return 120
    return 200


class CrawledFilm(BaseModel):
    """One film as `/discover/movie` lists it, merged across the countries that list it."""

    model_config = ConfigDict(frozen=True)

    id: int
    title: str
    release_date: str  # "YYYY-MM-DD", or "" when TMDB has none
    vote_average: float
    vote_count: int
    popularity: float
    genre_ids: list[int] = Field(default_factory=list[int])
    has_overview: bool
    has_poster: bool
    countries: list[str] = Field(default_factory=list[str])

    @property
    def year(self) -> int | None:
        head = self.release_date[:4]
        return int(head) if len(head) == 4 and head.isdigit() else None


class Crawl(BaseModel):
    """What one crawl found. A lost window is one whose first page failed: its page count,
    and so its films, are unknown."""

    model_config = ConfigDict(frozen=True)

    films: list[CrawledFilm]
    pages: int = 0  # `/discover` requests (one TMDB call each), the failed ones included
    pages_failed: int = 0  # the first pages of lost windows included
    windows_lost: int = 0


class FilmDetails(BaseModel):
    """One TMDB bundle, mapped. `movie` is `None` when the bundle fails a data check (or
    TMDB doesn't know the film); `problems` says why."""

    model_config = ConfigDict(frozen=True)

    movie: CatalogueMovie | None
    problems: list[str] = Field(default_factory=list[str])


@dataclass(frozen=True)
class Screening:
    """The gate's verdict on the crawl row: admitted, rejected, or open (an old film with
    WR below the line, which needs a critic score or star power)."""

    admitted_by: AdmissionRule | None = None
    rejected_for: RejectionReason | None = None

    @property
    def is_open(self) -> bool:
        return self.admitted_by is None and self.rejected_for is None


def screen(film: CrawledFilm, *, run_year: int) -> Screening:
    """Stage 1 of the gate, on the crawl row. Age is the run's year minus the release year.

    A film with no release year, a future one, no overview or no poster fails a data check
    here already, which saves its bundle call (the bundle is checked again)."""
    year = film.year
    if year is None or year > run_year or not film.has_overview or not film.has_poster:
        return Screening(rejected_for="data")
    wr = weighted_rating(film.vote_average, film.vote_count)
    if wr < FLOOR_WR or not film.genre_ids:
        return Screening(rejected_for="floor")
    age = run_year - year
    if film.vote_count < vote_need(age):
        return Screening(rejected_for="votes")
    if age <= OLD_AGE or wr >= OLD_WR:
        return Screening(admitted_by="votes")
    if film.vote_count >= OLD_POPULAR_VOTES:
        return Screening(admitted_by="old_popular")
    return Screening()


def old_film_rule(*, critic_score: float | None, star_power: int | None) -> AdmissionRule | None:
    """Stages 2 and 4 for an open film: the rule that admits it, or `None` (`old_film`)."""
    if critic_score is not None and critic_score >= CRITIC_LINE:
        return "critic"
    if star_power is not None and star_power >= STAR_POWER_LINE:
        return "star_power"
    return None


def star_power(cast_ids: Sequence[int], cast_counts: Mapping[int, int]) -> int:
    """The highest number of stored films (by `cast_counts`: TMDB person id → films that
    bill that person among their top 5) of the candidate's 3 top-billed actors."""
    return max((cast_counts.get(p, 0) for p in cast_ids[:STAR_POWER_BILLING]), default=0)


def bundle_rejection(details: FilmDetails) -> RejectionReason | None:
    """Stage 3: the bundle's data checks, then a flat-rate offer in a launch country."""
    if details.movie is None:
        return "data"
    if not details.movie.streamable:
        return "no_flat_rate"
    return None


# --- Signals -------------------------------------------------------------------------------


class TmdbSignals(BaseModel):
    """Today's TMDB numbers of a stored film, from the crawl (no extra calls)."""

    model_config = ConfigDict(frozen=True)

    id: int
    tmdb_vote_average: float
    tmdb_vote_count: int
    tmdb_popularity: float
    quality_score: float


def signals_from_crawl(film: CrawledFilm) -> TmdbSignals:
    return TmdbSignals(
        id=film.id,
        tmdb_vote_average=film.vote_average,
        tmdb_vote_count=film.vote_count,
        tmdb_popularity=film.popularity,
        quality_score=round(weighted_rating(film.vote_average, film.vote_count), 4),
    )


class CriticSignals(BaseModel):
    """What Wikidata says about one film. Scores are 0 to 100; the highest wins when Wikidata
    has several (as in spike 26)."""

    model_config = ConfigDict(frozen=True)

    metacritic: float | None = None
    rotten_tomatoes: float | None = None  # the Tomatometer, or a score with no method stated
    awards: int = 0  # distinct awards received (P166)


class CriticUpdate(BaseModel):
    """The critic fields of one film, as written. `awards_count` is `None` when Wikidata has
    no item for the film."""

    model_config = ConfigDict(frozen=True)

    id: int
    critic_score: float | None
    critic_source: CriticSourceName | None
    awards_count: int | None
    critic_checked_at: datetime


def critic_update(
    movie_id: int, signals: CriticSignals | None, checked_at: datetime
) -> CriticUpdate:
    """Metacritic if present, else Rotten Tomatoes (architecture Q15: internal only)."""
    if signals is None:
        return CriticUpdate(
            id=movie_id,
            critic_score=None,
            critic_source=None,
            awards_count=None,
            critic_checked_at=checked_at,
        )
    if signals.metacritic is not None:
        score, source = signals.metacritic, "metacritic"
    elif signals.rotten_tomatoes is not None:
        score, source = signals.rotten_tomatoes, "rotten_tomatoes"
    else:
        score, source = None, None
    return CriticUpdate(
        id=movie_id,
        critic_score=score,
        critic_source=source,
        awards_count=signals.awards,
        critic_checked_at=checked_at,
    )


def critic_refresh_due(last_completed_start: datetime | None, now: datetime) -> bool:
    """Every stored film's critic fields are re-read when the last completed `critic_refresh`
    started 30 or more calendar days ago (UTC), or never ran."""
    if last_completed_start is None:
        return True
    return (now.date() - last_completed_start.date()).days >= CRITIC_REFRESH_DAYS


# --- Run counts ----------------------------------------------------------------------------


class AdmittedCounts(BaseModel):
    model_config = ConfigDict(frozen=True)

    votes: int = 0
    old_popular: int = 0
    critic: int = 0
    star_power: int = 0


class RejectedCounts(BaseModel):
    model_config = ConfigDict(frozen=True)

    floor: int = 0
    votes: int = 0
    old_film: int = 0
    data: int = 0
    no_flat_rate: int = 0


class AdmissionCounts(BaseModel):
    """What one admission run did.

    - `crawled`: distinct films the crawl listed; `candidates`: those not stored yet.
    - `errors`: bundle calls that still failed after retries (the film stays a candidate).
    - `star_power_checked`: old films whose star power was computed (their bundle was
      fetched and passed the data and flat-rate checks).
    - `critic_checked`: films whose critic fields were written; `critic_errors`: films whose
      Wikidata batch still failed.
    - `not_on_curated_service`: admitted films that stream on no curated service (for
      feat-021, which decides whether to profile them).
    """

    model_config = ConfigDict(frozen=True)

    crawled: int = 0
    crawl_pages_failed: int = 0
    stored_before: int = 0
    signals_refreshed: int = 0
    candidates: int = 0
    admitted: AdmittedCounts = Field(default_factory=AdmittedCounts)
    rejected: RejectedCounts = Field(default_factory=RejectedCounts)
    errors: int = 0
    star_power_checked: int = 0
    not_on_curated_service: int = 0
    critic_checked: int = 0
    critic_errors: int = 0


class CriticRefreshCounts(BaseModel):
    """What one monthly critic refresh did: `stored` films, `checked` (written), how many
    have a critic score now, and `errors` (films whose Wikidata batch still failed)."""

    model_config = ConfigDict(frozen=True)

    stored: int = 0
    checked: int = 0
    with_score: int = 0
    errors: int = 0
