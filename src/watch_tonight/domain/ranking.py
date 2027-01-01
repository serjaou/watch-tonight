"""Step 4's hybrid score (ADR 0008, decision 3; feat-022, `docs/specs/22-ranking-evals.md`).

    score = w_sim·sim + w_qual·qual + w_era·era + w_pop·pop + w_effort·effort
            + genre_boost · (matched preferred genres)

Every term is on a fixed 0-1 scale, so a film's score never depends on which other films
the search returned (spike 16 found that min-max scaling over the candidates moved results
even when the right film was inside K). The weights come from the request's `specificity`;
`era_mode` and `acclaim_preference` change how the terms are computed.

Pure functions only: like a static domain service in C#, no I/O and no clock. The caller
passes the current year.
"""

import math
from dataclasses import dataclass
from typing import Final

from watch_tonight.domain.intent import QueryIntent
from watch_tonight.domain.movie import Candidate, Movie
from watch_tonight.domain.vocabulary import AcclaimPreference, Specificity, ViewingEffort

# From the least to the most effort, as the anchored vocabulary defines them (feat-019).
EFFORT_ORDER: Final[tuple[ViewingEffort, ...]] = (
    "comfort_background",
    "easy",
    "engaging",
    "demanding",
)
# The value of a term whose data is missing. Every admitted film has a `quality_score`
# (feat-035's gate needs it), so in practice only test fixtures and old seed films lack one.
UNKNOWN_TERM: Final[float] = 0.5


@dataclass(frozen=True)
class TermWeights:
    """How much each term counts, for one `specificity`."""

    similarity: float
    quality: float
    era: float
    popularity: float
    effort: float


@dataclass(frozen=True)
class RankingWeights:
    """All the numbers of the hybrid score. A frozen dataclass is like a C# `record`."""

    broad: TermWeights
    medium: TermWeights
    specific: TermWeights
    # Cosine similarity maps linearly from [similarity_low, similarity_high] to [0, 1].
    similarity_low: float
    similarity_high: float
    # `log1p(tmdb_popularity)` is divided by this, then capped at 1.
    popularity_scale: float
    crowd_pleaser_popularity: float = 0.10  # added to the popularity weight
    preferred_genre_boost: float = 0.05  # per matched preferred genre (spike feat-026 Q7b)
    # For `modern_default`, the era term fades from 1 at `old_film_age` years old to 0 at
    # `faded_film_age` (owner, 2027-01-01).
    old_film_age: int = 20
    faded_film_age: int = 50

    def for_specificity(self, specificity: Specificity) -> TermWeights:
        return {"broad": self.broad, "medium": self.medium, "specific": self.specific}[specificity]


@dataclass(frozen=True)
class ScoreTerms:
    """One film's terms, before weighting; the eval report shows them."""

    similarity: float
    quality: float
    era: float
    popularity: float
    effort: float
    genre_matches: int


def _clip(value: float) -> float:
    return min(1.0, max(0.0, value))


def similarity_term(cosine: float, weights: RankingWeights) -> float:
    span = weights.similarity_high - weights.similarity_low
    return _clip((cosine - weights.similarity_low) / span)


def quality_term(movie: Movie, acclaim: AcclaimPreference) -> float | None:
    """TMDB's weighted rating on 5-8 → 0-1; for `critically_acclaimed`, blended 50/50 with
    the critic score (0-100). Without a critic score, the TMDB rating alone (ADR 0008)."""
    if movie.quality_score is None:
        return None
    quality = _clip((movie.quality_score - 5.0) / 3.0)
    if acclaim == "critically_acclaimed" and movie.critic_score is not None:
        quality = 0.5 * quality + 0.5 * _clip(movie.critic_score / 100.0)
    return quality


def popularity_term(movie: Movie, acclaim: AcclaimPreference, weights: RankingWeights) -> float:
    if movie.tmdb_popularity is None:
        return UNKNOWN_TERM
    popularity = _clip(math.log1p(max(0.0, movie.tmdb_popularity)) / weights.popularity_scale)
    return 1.0 - popularity if acclaim == "hidden_gem" else popularity


def era_term(
    movie: Movie, intent: QueryIntent, *, current_year: int, weights: RankingWeights
) -> float:
    """For `modern_default`: 1 up to `old_film_age` years old, then a straight line down to
    0 at `faded_film_age`, whatever the film's rating. For `classic_or_any_era`: always 1.

    ADR 0008 first let a well-rated old film keep the full term. Most classics are well
    rated, so the ranking eval found films over 30 years old in 35% of the top-5 places of
    requests without an era wish; the owner chose this fade at checkpoint 2 (2027-01-01).
    """
    if intent.era_mode != "modern_default":
        return 1.0
    age = current_year - movie.year
    span = weights.faded_film_age - weights.old_film_age
    return _clip(1.0 - (age - weights.old_film_age) / span)


def effort_term(movie: Movie, intent: QueryIntent) -> float:
    """1 when the film's viewing effort is what the request asks for, less with each step
    away (a demanding film for an easy request scores 1/3). 1 for every film when the
    request says nothing about effort. This fixes spike 16's "easy request → demanding
    classic" failure."""
    if intent.viewing_effort is None:
        return 1.0
    distance = abs(
        EFFORT_ORDER.index(movie.profile.viewing_effort) - EFFORT_ORDER.index(intent.viewing_effort)
    )
    return 1.0 - distance / (len(EFFORT_ORDER) - 1)


def score_terms(
    candidate: Candidate,
    intent: QueryIntent,
    *,
    genres_preferred: frozenset[str],
    current_year: int,
    weights: RankingWeights,
) -> ScoreTerms:
    movie = candidate.movie
    quality = quality_term(movie, intent.acclaim_preference)
    return ScoreTerms(
        similarity=similarity_term(candidate.score, weights),
        quality=UNKNOWN_TERM if quality is None else quality,
        era=era_term(movie, intent, current_year=current_year, weights=weights),
        popularity=popularity_term(movie, intent.acclaim_preference, weights),
        effort=effort_term(movie, intent),
        genre_matches=len(genres_preferred & set(movie.genres)),
    )


def weighted_score(terms: ScoreTerms, intent: QueryIntent, weights: RankingWeights) -> float:
    w = weights.for_specificity(intent.specificity)
    popularity_weight = w.popularity + (
        weights.crowd_pleaser_popularity if intent.acclaim_preference == "crowd_pleaser" else 0.0
    )
    return (
        w.similarity * terms.similarity
        + w.quality * terms.quality
        + w.era * terms.era
        + popularity_weight * terms.popularity
        + w.effort * terms.effort
        + weights.preferred_genre_boost * terms.genre_matches
    )


def hybrid_score(
    candidate: Candidate,
    intent: QueryIntent,
    *,
    genres_preferred: frozenset[str],
    current_year: int,
    weights: RankingWeights,
) -> float:
    terms = score_terms(
        candidate,
        intent,
        genres_preferred=genres_preferred,
        current_year=current_year,
        weights=weights,
    )
    return weighted_score(terms, intent, weights)


# The shipped numbers, tuned by the ranking eval (feat-022, `uv run poe eval-ranking report`,
# 2027-01-01; `evals/ranking/report.json` holds the full run). Spike 16 §5 Q4's weights
# times the grid setting the tuning rule chose, `grid_q1.0_p2.0_e2.0_eff0.3`: quality x1,
# popularity x2 (so the TMDB rating and TMDB popularity count the same), era x2, effort 0.3
# (0.15 for specific requests). Among the settings that pass the ship rule and are within
# 0.05 of the best top-5 relevance and of the best top-5 rating, it is the most popular
# (owner, 2027-01-01). The scales were measured on the cloud database on 2026-12-31
# (15,274 films with a vector; the 34 eval requests x K = 150):
# - candidate cosines: 1st percentile 0.578, highest 0.829 → 0.57 to 0.83;
# - TMDB popularity: 99th percentile 28.5 → `log1p(30)`.
RANKING_WEIGHTS: Final[RankingWeights] = RankingWeights(
    broad=TermWeights(similarity=0.45, quality=0.30, era=0.20, popularity=0.30, effort=0.3),
    medium=TermWeights(similarity=0.60, quality=0.20, era=0.20, popularity=0.20, effort=0.3),
    specific=TermWeights(similarity=0.80, quality=0.10, era=0.10, popularity=0.10, effort=0.15),
    similarity_low=0.57,
    similarity_high=0.83,
    popularity_scale=math.log1p(30.0),
)
