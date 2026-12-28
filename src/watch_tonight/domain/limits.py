"""Step 4, *Check and rank candidates*: every rule re-checked by value, never by an LLM.

See the query flow in `docs/architecture.md` §3, step 4. The database pre-filters the same
rules in step 3; step 4 checks them again because a rule that must never break should not
rely on one layer (like validating in the domain despite a database CHECK constraint).

Each hard limit is its own unit: a field in `AppliedLimits`, a line in `merge_limits`, a
check function, and an entry in `LIMIT_CHECKS`. Adding one (genre, director, ...) adds a
unit and changes none of the others (owner, 2026-11-24; ADR 0005).
"""

from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from typing import Final

from pydantic import BaseModel, ConfigDict

from watch_tonight.domain.content import normalize_person_name
from watch_tonight.domain.intent import QueryIntent
from watch_tonight.domain.movie import Candidate, Movie
from watch_tonight.domain.search import SearchRequest
from watch_tonight.domain.vocabulary import Audience, ContentFlag, ContentWarning, TmdbGenre

# Boost added to similarity per matched preferred genre in step 4 (spike feat-026 Q7b).
PREFERRED_GENRE_BOOST: Final[float] = 0.05


class AppliedLimits(BaseModel):
    """The hard limits (and preferred-genre boost) in force for one search (architecture §3)."""

    model_config = ConfigDict(frozen=True)

    max_runtime: int | None = None
    max_intensity: int | None = None
    avoid: frozenset[ContentWarning] = frozenset()
    year_min: int | None = None
    year_max: int | None = None
    original_languages: frozenset[str] = frozenset()
    audience: Audience | None = None
    genres_required: frozenset[TmdbGenre] = frozenset()
    genres_preferred: frozenset[TmdbGenre] = frozenset()
    # Normalized via `normalize_person_name` for exact case-/accent-insensitive matching.
    directors: frozenset[str] = frozenset()
    cast: frozenset[str] = frozenset()
    content_flags: frozenset[ContentFlag] = frozenset()


def _stricter_max(*values: int | None) -> int | None:
    present = [v for v in values if v is not None]
    return min(present) if present else None


def _normalized_names(names: Iterable[str]) -> frozenset[str]:
    return frozenset(norm for raw in names if (norm := normalize_person_name(raw)))


def merge_limits(request: SearchRequest, intent: QueryIntent) -> AppliedLimits:
    """When the UI and the text set the same limit, the stricter one applies (P3)."""
    required_genres = frozenset(intent.genres_required)
    return AppliedLimits(
        max_runtime=_stricter_max(request.max_runtime, intent.max_runtime_minutes),
        max_intensity=_stricter_max(request.max_intensity, intent.max_intensity),
        avoid=frozenset(request.avoid) | frozenset(intent.avoid),
        year_min=intent.year_min,
        year_max=intent.year_max,
        original_languages=frozenset(intent.original_languages),
        audience=intent.audience,
        genres_required=required_genres,
        genres_preferred=frozenset(intent.genres_preferred) - required_genres,
        directors=_normalized_names(intent.directors),
        cast=_normalized_names(intent.cast),
        content_flags=frozenset(intent.content_flags),
    )


# --- The audience rule (architecture Q16) ------------------------------------------------


class AudienceRule(BaseModel):
    """Which films suit an audience: by US rating, else Spanish rating, else the profile."""

    model_config = ConfigDict(frozen=True)

    us_ratings: frozenset[str]
    es_ratings: frozenset[str]
    max_intensity: int
    excluded_warnings: frozenset[ContentWarning]


# The single source of the rule: step 4 checks it here, and the Atlas adapter builds the
# same rule as a pre-filter from this table.
AUDIENCE_RULES: Final[Mapping[Audience, AudienceRule]] = {
    "kids": AudienceRule(
        us_ratings=frozenset({"G", "PG"}),
        es_ratings=frozenset({"A", "Ai", "7", "7i"}),
        max_intensity=2,
        excluded_warnings=frozenset(
            {
                "violence",
                "gore",
                "sexual_content",
                "nudity",
                "sexual_violence",
                "horror_scares",
                "drug_use",
                "strong_language",
                "self_harm",
                "child_harm",
                "animal_harm",
            }
        ),
    ),
    "teens": AudienceRule(
        us_ratings=frozenset({"G", "PG", "PG-13"}),
        es_ratings=frozenset({"A", "Ai", "7", "7i", "12"}),
        max_intensity=3,
        excluded_warnings=frozenset({"sexual_content", "nudity", "sexual_violence", "gore"}),
    ),
}


def suits_audience(movie: Movie, audience: Audience) -> bool:
    """US certification first, else the Spanish one, else the emotional profile."""
    rule = AUDIENCE_RULES[audience]
    if movie.certification_us is not None:
        return movie.certification_us in rule.us_ratings
    if movie.certification_es is not None:
        return movie.certification_es in rule.es_ratings
    profile = movie.profile
    return profile.intensity <= rule.max_intensity and rule.excluded_warnings.isdisjoint(
        profile.content_warnings
    )


# --- One check per hard limit: True means the movie breaks it ---------------------------


def _breaks_runtime(movie: Movie, limits: AppliedLimits) -> bool:
    return limits.max_runtime is not None and movie.runtime > limits.max_runtime


def _breaks_intensity(movie: Movie, limits: AppliedLimits) -> bool:
    return limits.max_intensity is not None and movie.profile.intensity > limits.max_intensity


def _breaks_avoid(movie: Movie, limits: AppliedLimits) -> bool:
    return not limits.avoid.isdisjoint(movie.profile.content_warnings)


def _breaks_year(movie: Movie, limits: AppliedLimits) -> bool:
    too_old = limits.year_min is not None and movie.year < limits.year_min
    too_new = limits.year_max is not None and movie.year > limits.year_max
    return too_old or too_new


def _breaks_original_language(movie: Movie, limits: AppliedLimits) -> bool:
    return bool(limits.original_languages) and (
        movie.original_language not in limits.original_languages
    )


def _breaks_audience(movie: Movie, limits: AppliedLimits) -> bool:
    return limits.audience is not None and not suits_audience(movie, limits.audience)


def _breaks_genres_required(movie: Movie, limits: AppliedLimits) -> bool:
    return bool(limits.genres_required) and not limits.genres_required.issubset(movie.genres)


def _breaks_directors(movie: Movie, limits: AppliedLimits) -> bool:
    return bool(limits.directors) and limits.directors.isdisjoint(
        _normalized_names(movie.credits.directors)
    )


def _breaks_cast(movie: Movie, limits: AppliedLimits) -> bool:
    return bool(limits.cast) and limits.cast.isdisjoint(_normalized_names(movie.credits.cast))


def _breaks_content_flags(movie: Movie, limits: AppliedLimits) -> bool:
    return bool(limits.content_flags) and not limits.content_flags.issubset(movie.content_flags)


LimitCheck = Callable[[Movie, AppliedLimits], bool]

LIMIT_CHECKS: Final[Mapping[str, LimitCheck]] = {
    "runtime": _breaks_runtime,
    "intensity": _breaks_intensity,
    "avoid": _breaks_avoid,
    "year": _breaks_year,
    "original_language": _breaks_original_language,
    "audience": _breaks_audience,
    "genres_required": _breaks_genres_required,
    "directors": _breaks_directors,
    "cast": _breaks_cast,
    "content_flags": _breaks_content_flags,
}


def broken_limits(movie: Movie, limits: AppliedLimits) -> list[str]:
    """The names of the hard limits this movie breaks; empty when it passes them all."""
    return [name for name, breaks in LIMIT_CHECKS.items() if breaks(movie, limits)]


def is_streamable(movie: Movie, streamable_keys: Collection[str]) -> bool:
    """P1: streamable on at least one selected service in the selected country."""
    return any(key in streamable_keys for key in movie.streamable)


def passes_checks(
    movie: Movie,
    *,
    streamable_keys: Collection[str],
    exclude_ids: Collection[int],
    limits: AppliedLimits,
) -> bool:
    """Availability (P1), not already shown (US3), and every hard limit (P3)."""
    return (
        is_streamable(movie, streamable_keys)
        and movie.id not in exclude_ids
        and not broken_limits(movie, limits)
    )


def one_per_collection(candidates: Iterable[Candidate]) -> list[Candidate]:
    """Keep the first (best-ranked) film of each collection; films without one all stay."""
    seen: set[int] = set()
    kept: list[Candidate] = []
    for candidate in candidates:
        collection_id = candidate.movie.collection_id
        if collection_id is not None:
            if collection_id in seen:
                continue
            seen.add(collection_id)
        kept.append(candidate)
    return kept


def _cast_match_count(movie: Movie, limits: AppliedLimits) -> int:
    """How many requested cast members appear in the film (ranks co-star matches first)."""
    if not limits.cast:
        return 0
    return len(limits.cast & _normalized_names(movie.credits.cast))


def _boosted_score(candidate: Candidate, limits: AppliedLimits) -> float:
    """Similarity plus `+0.05` per matched preferred genre (spike feat-026 Q7b)."""
    if not limits.genres_preferred:
        return candidate.score
    matches = len(limits.genres_preferred & set(candidate.movie.genres))
    return candidate.score + PREFERRED_GENRE_BOOST * matches


def check_and_rank(
    candidates: Sequence[Candidate],
    *,
    streamable_keys: Collection[str],
    exclude_ids: Collection[int],
    limits: AppliedLimits,
    keep: int,
) -> list[Candidate]:
    """Drop every candidate that breaks a rule, order by cast co-match then boosted score.

    Until the hybrid score (feat-022), candidates are ordered by cast co-match count
    (so multi-actor co-star films rank above solo matches) then similarity + preferred-genre
    boost; ties are broken by id so the order is stable.
    """
    valid = [
        c
        for c in candidates
        if passes_checks(
            c.movie, streamable_keys=streamable_keys, exclude_ids=exclude_ids, limits=limits
        )
    ]
    ranked = sorted(
        valid,
        key=lambda c: (-_cast_match_count(c.movie, limits), -_boosted_score(c, limits), c.movie.id),
    )
    return one_per_collection(ranked)[:keep]
