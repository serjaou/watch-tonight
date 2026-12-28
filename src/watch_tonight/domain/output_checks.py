"""Step 2 and Step 6 LLM output checks and cosmetic normalizers (architecture §3).

Pure functions. Part 4 (feat-029) runs them inside the Pydantic AI output validators, which
gives one retry with these messages fed back to the model (ADR 0006); `SearchMovies` runs
them again on whatever the port returns, as a final guard. The messages are written for
the model to read.
"""

from collections.abc import Sequence
from typing import Final

from pydantic import BaseModel, ConfigDict

from watch_tonight.domain.content import normalize_person_name
from watch_tonight.domain.intent import QueryIntent
from watch_tonight.domain.search import MAX_PITCH_LENGTH, RESULTS_PER_PAGE

MAX_INTENT_TONES: Final[int] = 3
MAX_INTENT_THEMES: Final[int] = 5


class Pick(BaseModel):
    """One movie the LLM chose in step 5, with its pitch."""

    model_config = ConfigDict(frozen=True)

    movie_id: int
    pitch: str


def _clean_strings(values: Sequence[str], *, limit: int | None = None) -> list[str]:
    """Trim whitespace, drop blanks, deduplicate case-insensitively keeping order."""
    seen: set[str] = set()
    cleaned: list[str] = []
    for raw in values:
        text = raw.strip()
        key = text.casefold()
        if not text or key in seen:
            continue
        seen.add(key)
        cleaned.append(text)
        if limit is not None and len(cleaned) >= limit:
            break
    return cleaned


def _clean_person_names(values: Sequence[str]) -> list[str]:
    """Trim whitespace, drop blanks, deduplicate by normalized name keeping order."""
    seen: set[str] = set()
    cleaned: list[str] = []
    for raw in values:
        text = " ".join(raw.split())
        key = normalize_person_name(text)
        if not key or key in seen:
            continue
        seen.add(key)
        cleaned.append(text)
    return cleaned


def normalize_intent(intent: QueryIntent) -> QueryIntent:
    """Fix purely cosmetic step-2 problems deterministically without wasting a retry (ADR 0006)."""
    required_genres = list(dict.fromkeys(intent.genres_required))
    required_set = set(required_genres)
    preferred_genres = [
        genre for genre in dict.fromkeys(intent.genres_preferred) if genre not in required_set
    ]
    return intent.model_copy(
        update={
            "avoid": list(dict.fromkeys(intent.avoid)),
            "original_languages": list(dict.fromkeys(intent.original_languages)),
            "genres_required": required_genres,
            "genres_preferred": preferred_genres,
            "directors": _clean_person_names(intent.directors),
            "cast": _clean_person_names(intent.cast),
            "content_flags": list(dict.fromkeys(intent.content_flags)),
            "tone": list(dict.fromkeys(intent.tone))[:MAX_INTENT_TONES],
            "themes": _clean_strings(intent.themes, limit=MAX_INTENT_THEMES),
            "semantic_description": intent.semantic_description.strip(),
            "unmapped_constraints": _clean_strings(intent.unmapped_constraints),
        }
    )


def check_intent(intent: QueryIntent) -> list[str]:
    """Return every step-2 semantic problem found; an empty list means the intent is valid."""
    errors: list[str] = []
    if not intent.semantic_description.strip():
        errors.append("semantic_description must not be empty; describe the desired movie.")
    return errors


def check_picks(picks: Sequence[Pick], candidate_ids: Sequence[int]) -> list[str]:
    """Return every problem found; an empty list means the output is valid."""
    errors: list[str] = []
    expected = min(RESULTS_PER_PAGE, len(candidate_ids))
    if len(picks) != expected:
        errors.append(f"Pick exactly {expected} movies; you picked {len(picks)}.")
    known = set(candidate_ids)
    seen: set[int] = set()
    for pick in picks:
        if pick.movie_id not in known:
            errors.append(f"Movie {pick.movie_id} is not one of the candidates.")
        if pick.movie_id in seen:
            errors.append(f"Movie {pick.movie_id} is picked more than once.")
        seen.add(pick.movie_id)
        if not pick.pitch.strip():
            errors.append(f"The pitch for movie {pick.movie_id} is empty.")
        elif len(pick.pitch) > MAX_PITCH_LENGTH:
            errors.append(
                f"The pitch for movie {pick.movie_id} has {len(pick.pitch)} characters; "
                f"the limit is {MAX_PITCH_LENGTH}."
            )
    return errors
