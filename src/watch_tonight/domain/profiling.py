"""Offline movie profiling inputs, version constant, and deterministic `source_hash` (feat-019).

Pure domain module (no I/O, no framework calls). `feat-021` reuses `ProfileInput` and
`compute_profile_source_hash` so enrichment only re-runs when the inputs sent to the LLM
or `PROFILE_PROMPT_VERSION` actually change (architecture §4).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Sequence
from typing import Final

from pydantic import BaseModel, ConfigDict, Field

from watch_tonight.domain.movie import CatalogueMovie

PROFILE_PROMPT_VERSION: Final[str] = "p1"
MAX_PROFILE_KEYWORDS: Final[int] = 15
MAX_PROFILE_DIRECTORS: Final[int] = 2
MAX_PROFILE_CAST: Final[int] = 5


def _clean_text(value: str | None) -> str:
    if not value:
        return ""
    return " ".join(value.split())


def _clean_certification(value: str | None) -> str | None:
    cleaned = _clean_text(value)
    if not cleaned or cleaned == "NR":
        return None
    return cleaned


def _clean_list(
    values: Sequence[str],
    *,
    limit: int | None = None,
    drop_stingers: bool = False,
) -> list[str]:
    seen: set[str] = set()
    cleaned: list[str] = []
    for raw in values:
        text = _clean_text(raw)
        key = text.casefold()
        if not text or key in seen:
            continue
        if drop_stingers and "stinger" in key:
            continue
        seen.add(key)
        cleaned.append(text)
        if limit is not None and len(cleaned) >= limit:
            break
    return cleaned


class ProfileInput(BaseModel):
    """The TMDB metadata fed to the offline profile enricher (no reviews, Q15)."""

    model_config = ConfigDict(frozen=True)

    tmdb_id: int
    title: str
    year: int
    runtime: int
    original_language: str
    genres: list[str] = Field(default_factory=list)
    tagline: str | None = None
    overview: str = ""
    keywords: list[str] = Field(default_factory=list)
    directors: list[str] = Field(default_factory=list)
    cast: list[str] = Field(default_factory=list)
    certification_us: str | None = None
    certification_es: str | None = None

    @classmethod
    def from_movie(cls, movie: CatalogueMovie) -> ProfileInput:
        """Project a stored film (with or without a profile) down to the exact fields used to
        write its profile."""
        return cls(
            tmdb_id=movie.id,
            title=movie.title,
            year=movie.year,
            runtime=movie.runtime,
            original_language=movie.original_language,
            genres=list(movie.genres),
            tagline=movie.tagline,
            overview=movie.overview or "",
            keywords=list(movie.keywords),
            directors=list(movie.credits.directors),
            cast=list(movie.credits.cast),
            certification_us=movie.certification_us,
            certification_es=movie.certification_es,
        )


def canonical_profile_input(movie_input: ProfileInput) -> ProfileInput:
    """Normalize whitespace, drop `*stinger` keywords, and cap lists to prompt bounds.

    Both `format_profile_prompt` and `compute_profile_source_hash` call this helper so
    the hash covers the exact payload sent to the LLM.
    """
    tagline = _clean_text(movie_input.tagline) or None
    return ProfileInput(
        tmdb_id=movie_input.tmdb_id,
        title=_clean_text(movie_input.title),
        year=movie_input.year,
        runtime=movie_input.runtime,
        original_language=_clean_text(movie_input.original_language).lower(),
        genres=_clean_list(movie_input.genres),
        tagline=tagline,
        overview=_clean_text(movie_input.overview),
        keywords=_clean_list(movie_input.keywords, limit=MAX_PROFILE_KEYWORDS, drop_stingers=True),
        directors=_clean_list(movie_input.directors, limit=MAX_PROFILE_DIRECTORS),
        cast=_clean_list(movie_input.cast, limit=MAX_PROFILE_CAST),
        certification_us=_clean_certification(movie_input.certification_us),
        certification_es=_clean_certification(movie_input.certification_es),
    )


def compute_profile_source_hash(movie_input: ProfileInput) -> str:
    """Return a deterministic 64-char hex SHA-256 over the canonical profiling inputs."""
    canonical = canonical_profile_input(movie_input)
    payload = canonical.model_dump(mode="json")
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode(
        "utf-8"
    )
    return hashlib.sha256(encoded).hexdigest()
