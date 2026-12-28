"""Owner-rated sample schema and TMDB-terms safety validators for profile eval (feat-019).

In C# terms, these Pydantic models act like strongly typed DTOs with `IValidatableObject`:
any malformed rating, unknown vocabulary token, duplicate TMDB ID, or forbidden raw TMDB
text field fails fast during `uv run poe check`.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated, Final, Literal, Self, cast, get_args

from pydantic import BaseModel, ConfigDict, Field, model_validator

from watch_tonight.domain.vocabulary import (
    ContentWarning,
    EndingFeel,
    HumorStyle,
    Intensity,
    Pacing,
    Tone,
    ViewingEffort,
)

MIN_SAMPLE_MOVIES: Final[int] = 25
MAX_SAMPLE_MOVIES: Final[int] = 35

# Keys that must never appear in committed `evals/profile/` files (TMDB terms & conventions.md).
FORBIDDEN_TMDB_AND_PROSE_KEYS: Final[frozenset[str]] = frozenset(
    {
        "overview",
        "tagline",
        "keywords",
        "reviews",
        "raw_response",
        "bundle",
        "summary",
        "profile",
    }
)

# Restated directly from architecture Q16 so the eval never hides a bug in `src/domain/limits.py`.
Q16_KIDS_EXCLUDED_WARNINGS: Final[frozenset[ContentWarning]] = frozenset(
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
)

SEVERE_CONTENT_WARNINGS: Final[frozenset[ContentWarning]] = frozenset(
    {
        "violence",
        "gore",
        "sexual_content",
        "nudity",
        "drug_use",
        "self_harm",
        "child_harm",
        "sexual_violence",
        "horror_scares",
    }
)


def _empty_tones() -> list[Tone]:
    return []


def _empty_warnings() -> list[ContentWarning]:
    return []


class ExpectedTone(BaseModel):
    """Acceptable and forbidden `tone` values for one owner-rated movie."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    any_of: list[Tone] = Field(min_length=1)
    min_overlap: Annotated[int, Field(ge=1, le=3)] = 1
    forbidden: list[Tone] = Field(default_factory=_empty_tones)

    @model_validator(mode="after")
    def _validate_tones(self) -> Self:
        if len(set(self.any_of)) != len(self.any_of):
            raise ValueError("tone.any_of must not contain duplicates")
        if len(set(self.forbidden)) != len(self.forbidden):
            raise ValueError("tone.forbidden must not contain duplicates")
        if self.min_overlap > len(self.any_of):
            raise ValueError(
                f"tone.min_overlap ({self.min_overlap}) exceeds len(any_of) ({len(self.any_of)})"
            )
        overlap = set(self.any_of) & set(self.forbidden)
        if overlap:
            raise ValueError(f"tones cannot be both any_of and forbidden: {sorted(overlap)}")
        return self


class ExpectedWarnings(BaseModel):
    """Required and acceptable-optional `content_warnings` for one movie."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    required: list[ContentWarning] = Field(default_factory=_empty_warnings)
    optional: list[ContentWarning] = Field(default_factory=_empty_warnings)

    @model_validator(mode="after")
    def _validate_warnings(self) -> Self:
        if len(set(self.required)) != len(self.required):
            raise ValueError("content_warnings.required must not contain duplicates")
        if len(set(self.optional)) != len(self.optional):
            raise ValueError("content_warnings.optional must not contain duplicates")
        overlap = set(self.required) & set(self.optional)
        if overlap:
            raise ValueError(
                f"content_warnings cannot be both required and optional: {sorted(overlap)}"
            )
        return self


class ExpectedProfile(BaseModel):
    """Owner-rated expectations across the 7 structured fields plus Q16 kids-safety flag."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    intensity: list[Intensity] = Field(min_length=1, max_length=3)
    viewing_effort: list[ViewingEffort] = Field(min_length=1, max_length=2)
    pacing: list[Pacing] = Field(min_length=1, max_length=2)
    ending_feel: list[EndingFeel] = Field(min_length=1, max_length=2)
    humor_style: list[HumorStyle] = Field(min_length=1, max_length=2)
    tone: ExpectedTone
    content_warnings: ExpectedWarnings = Field(default_factory=ExpectedWarnings)
    kids_safe_if_uncertified: bool

    @model_validator(mode="after")
    def _validate_unique_lists(self) -> Self:
        for name, values in (
            ("intensity", self.intensity),
            ("viewing_effort", self.viewing_effort),
            ("pacing", self.pacing),
            ("ending_feel", self.ending_feel),
            ("humor_style", self.humor_style),
        ):
            if len(set(values)) != len(values):
                raise ValueError(f"{name} must not contain duplicate values")
        if not self.kids_safe_if_uncertified:
            has_required_adult_warning = bool(
                set(self.content_warnings.required) & Q16_KIDS_EXCLUDED_WARNINGS
            )
            if min(self.intensity) <= 2 and not has_required_adult_warning:
                raise ValueError(
                    "kids_safe_if_uncertified=False contradicts intensity<=2 with no required "
                    "Q16-excluded content warning (a Q16-kids-passing profile would match expected)"
                )
        return self


class SampleMovie(BaseModel):
    """One owner-rated movie in `evals/profile/sample.json` (no raw TMDB text)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: Annotated[int, Field(gt=0)]
    title: Annotated[str, Field(min_length=1)]
    year: Annotated[int, Field(ge=1880, le=2100)]
    original_language: Annotated[str, Field(pattern=r"^[a-z]{2}$")]
    tags: list[Annotated[str, Field(min_length=1)]] = Field(default_factory=list)
    expected: ExpectedProfile
    notes: str = ""

    @model_validator(mode="after")
    def _validate_title(self) -> Self:
        if not self.title.strip():
            raise ValueError(f"movie {self.id}: title must not be blank")
        return self


class ProfileSample(BaseModel):
    """Top-level `evals/profile/sample.json` container."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    schema_version: Literal[1] = 1
    movies: list[SampleMovie] = Field(min_length=1)

    @model_validator(mode="after")
    def _validate_unique_ids(self) -> Self:
        seen: set[int] = set()
        duplicates: list[int] = []
        for movie in self.movies:
            if movie.id in seen:
                duplicates.append(movie.id)
            seen.add(movie.id)
        if duplicates:
            raise ValueError(f"duplicate sample movie TMDB IDs: {sorted(set(duplicates))}")
        return self


def find_forbidden_keys(payload: object, *, _path: str = "$") -> list[str]:
    """Recursively scan parsed JSON for forbidden TMDB text or LLM prose keys."""
    found: list[str] = []
    if isinstance(payload, dict):
        mapping = cast(dict[object, object], payload)
        for key, value in mapping.items():
            key_str = str(key)
            child_path = f"{_path}.{key_str}"
            if key_str in FORBIDDEN_TMDB_AND_PROSE_KEYS:
                found.append(child_path)
            found.extend(find_forbidden_keys(value, _path=child_path))
    elif isinstance(payload, list):
        items = cast(list[object], payload)
        for idx, item in enumerate(items):
            found.extend(find_forbidden_keys(item, _path=f"{_path}[{idx}]"))
    return found


def load_profile_sample(path: Path) -> ProfileSample:
    """Load and validate an owner-rated profile sample JSON file as UTF-8."""
    raw_text = path.read_text(encoding="utf-8")
    parsed: object = json.loads(raw_text)
    forbidden = find_forbidden_keys(parsed)
    if forbidden:
        raise ValueError(f"{path} contains forbidden TMDB/prose keys: {', '.join(forbidden[:5])}")
    return ProfileSample.model_validate(parsed)


def check_sample_coverage(sample: ProfileSample) -> list[str]:
    """Verify size (25-35) and required coverage across effort, intensity, tone, Q16, and language.

    Returns a list of human-readable violations; an empty list means full coverage.
    """
    violations: list[str] = []
    count = len(sample.movies)
    if not (MIN_SAMPLE_MOVIES <= count <= MAX_SAMPLE_MOVIES):
        violations.append(
            f"sample has {count} movies; expected {MIN_SAMPLE_MOVIES}..{MAX_SAMPLE_MOVIES}"
        )

    movies = sample.movies
    covered_efforts = {e for m in movies for e in m.expected.viewing_effort}
    for effort in get_args(ViewingEffort):
        if effort not in covered_efforts:
            violations.append(f"no sample movie covers viewing_effort={effort!r}")

    covered_intensities = {i for m in movies for i in m.expected.intensity}
    for level in get_args(Intensity):
        if level not in covered_intensities:
            violations.append(f"no sample movie covers intensity={level}")

    if not any("cozy" in m.expected.tone.any_of for m in movies):
        violations.append("no sample movie covers tone='cozy'")

    if not any(m.expected.kids_safe_if_uncertified for m in movies):
        violations.append("no sample movie is kids-safe (kids_safe_if_uncertified=True)")

    if not any(m.expected.kids_safe_if_uncertified and "kids_fallback" in m.tags for m in movies):
        violations.append(
            "no kids-safe sample movie is tagged 'kids_fallback' for Q16 profile fallback"
        )

    if not any(not m.expected.kids_safe_if_uncertified for m in movies):
        violations.append("no sample movie is kids-unsafe (kids_safe_if_uncertified=False)")

    if not any(m.original_language != "en" for m in movies):
        violations.append("no non-English film in sample")

    if not any(
        bool(set(m.expected.content_warnings.required) & SEVERE_CONTENT_WARNINGS) for m in movies
    ):
        violations.append("no sample movie expects severe content warnings")

    return violations
