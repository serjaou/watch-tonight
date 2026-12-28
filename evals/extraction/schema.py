"""Golden-dataset schema and coverage validator for the constraint-extraction eval (feat-032).

In C# terms, these Pydantic models act like strongly typed DTOs with `IValidatableObject`:
any malformed prompt, unknown `ContentWarning`, invalid ISO 639-1 language code, or reversed
year range in `golden.json` fails fast during `uv run poe check`.
"""

from __future__ import annotations

import unicodedata
from pathlib import Path
from typing import Annotated, Final, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from watch_tonight.domain.vocabulary import (
    Audience,
    ContentFlag,
    ContentWarning,
    Intensity,
    TmdbGenre,
)


def _norm_name(name: str) -> str:
    decomposed = unicodedata.normalize("NFD", name)
    without_marks = "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")
    return " ".join(without_marks.casefold().split())


# Product rule P4 (docs/product.md §3) and golden-set size range (v1 30-50, extended in feat-031).
PROMPT_MAX_CHARS: Final[int] = 500
MIN_GOLDEN_CASES: Final[int] = 30
MAX_GOLDEN_CASES: Final[int] = 70


class ExpectedUnmapped(BaseModel):
    """Expected `unmapped_constraints` behaviour (architecture Q18).

    When `expected` is False, the model must return an empty list.
    When `expected` is True, the model must return a non-empty list and every required
    substring in `substrings` must appear case-insensitively in at least one entry.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    expected: bool
    substrings: list[Annotated[str, Field(min_length=1)]] = Field(default_factory=list)

    @model_validator(mode="after")
    def _validate_substrings(self) -> Self:
        if not self.expected and self.substrings:
            raise ValueError("substrings must be empty when expected is False")
        if any(not item.strip() for item in self.substrings):
            raise ValueError("substrings must not contain blank entries")
        return self


def _empty_avoid() -> list[ContentWarning]:
    return []


def _empty_genres() -> list[TmdbGenre]:
    return []


def _empty_flags() -> list[ContentFlag]:
    return []


class ExpectedConstraints(BaseModel):
    """Expected Channel-1 hard limits, content fields, and `unmapped_constraints` for one case."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    max_runtime_minutes: Annotated[int, Field(gt=0)] | None = None
    # None means the model must leave max_intensity unset; a non-empty list gives every
    # acceptable integer in 1..5 (e.g. [2, 3] for "not too intense").
    max_intensity: list[Intensity] | None = None
    avoid: list[ContentWarning] = Field(default_factory=_empty_avoid)
    year_min: Annotated[int, Field(ge=1880, le=2100)] | None = None
    year_max: Annotated[int, Field(ge=1880, le=2100)] | None = None
    audience: Audience | None = None
    original_languages: list[Annotated[str, Field(pattern=r"^[a-z]{2}$")]] = Field(
        default_factory=list
    )
    genres_required: list[TmdbGenre] = Field(default_factory=_empty_genres)
    genres_preferred: list[TmdbGenre] = Field(default_factory=_empty_genres)
    directors: list[Annotated[str, Field(min_length=1)]] = Field(default_factory=list)
    cast: list[Annotated[str, Field(min_length=1)]] = Field(default_factory=list)
    content_flags: list[ContentFlag] = Field(default_factory=_empty_flags)
    unmapped_constraints: ExpectedUnmapped = Field(
        default_factory=lambda: ExpectedUnmapped(expected=False)
    )

    @model_validator(mode="after")
    def _validate_constraints(self) -> Self:
        if self.max_intensity is not None:
            if not self.max_intensity:
                raise ValueError("max_intensity must be null or a non-empty list of 1..5 values")
            if len(set(self.max_intensity)) != len(self.max_intensity):
                raise ValueError("max_intensity must not contain duplicate values")
        if len(set(self.avoid)) != len(self.avoid):
            raise ValueError("avoid must not contain duplicate values")
        if len(set(self.original_languages)) != len(self.original_languages):
            raise ValueError("original_languages must not contain duplicate values")
        if len(set(self.genres_required)) != len(self.genres_required):
            raise ValueError("genres_required must not contain duplicate values")
        if len(set(self.genres_preferred)) != len(self.genres_preferred):
            raise ValueError("genres_preferred must not contain duplicate values")
        overlap = set(self.genres_required) & set(self.genres_preferred)
        if overlap:
            raise ValueError(
                f"genres cannot appear in both required and preferred: {sorted(overlap)}"
            )
        if len(set(self.content_flags)) != len(self.content_flags):
            raise ValueError("content_flags must not contain duplicate values")
        norm_directors = [_norm_name(d) for d in self.directors]
        if any(not n for n in norm_directors) or len(set(norm_directors)) != len(norm_directors):
            raise ValueError("directors must contain unique non-blank names")
        norm_cast = [_norm_name(c) for c in self.cast]
        if any(not n for n in norm_cast) or len(set(norm_cast)) != len(norm_cast):
            raise ValueError("cast must contain unique non-blank names")
        if (
            self.year_min is not None
            and self.year_max is not None
            and self.year_min > self.year_max
        ):
            raise ValueError(f"year_min {self.year_min} is after year_max {self.year_max}")
        return self

    def is_unconstrained_hard_limits(self) -> bool:
        """True when all 11 hard-filter fields (v1 + content hard limits) are unset/empty."""
        return (
            self.max_runtime_minutes is None
            and self.max_intensity is None
            and not self.avoid
            and self.year_min is None
            and self.year_max is None
            and self.audience is None
            and not self.original_languages
            and not self.genres_required
            and not self.directors
            and not self.cast
            and not self.content_flags
        )


class GoldenCase(BaseModel):
    """One realistic user request with its expected hard limits."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    id: Annotated[str, Field(min_length=1, pattern=r"^[a-z0-9][a-z0-9_-]*$")]
    language: Annotated[str, Field(pattern=r"^[a-z]{2}$")]
    tags: list[Annotated[str, Field(min_length=1)]] = Field(default_factory=list)
    text: str
    expected: ExpectedConstraints
    notes: str = ""

    @model_validator(mode="after")
    def _validate_text_bounds(self) -> Self:
        length = len(self.text.strip())
        if length == 0 or length > PROMPT_MAX_CHARS:
            raise ValueError(
                f"case {self.id!r}: prompt must be 1..{PROMPT_MAX_CHARS} chars after strip "
                f"(got {length})"
            )
        return self


class GoldenDataset(BaseModel):
    """Top-level `evals/extraction/golden.json` container."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    schema_version: Literal[1] = 1
    cases: list[GoldenCase] = Field(min_length=1)

    @model_validator(mode="after")
    def _validate_unique_ids(self) -> Self:
        seen: set[str] = set()
        duplicates: list[str] = []
        for case in self.cases:
            if case.id in seen:
                duplicates.append(case.id)
            seen.add(case.id)
        if duplicates:
            raise ValueError(f"duplicate golden case IDs: {sorted(set(duplicates))}")
        return self


def load_golden_dataset(path: Path) -> GoldenDataset:
    """Load and validate a golden dataset JSON file as UTF-8."""
    return GoldenDataset.model_validate_json(path.read_text(encoding="utf-8"))


def check_golden_coverage(dataset: GoldenDataset) -> list[str]:
    """Verify the golden set meets size (30-50) and v1 constraint/language coverage rules.

    Returns a list of human-readable violations; an empty list means full coverage.
    """
    violations: list[str] = []
    count = len(dataset.cases)
    if not (MIN_GOLDEN_CASES <= count <= MAX_GOLDEN_CASES):
        violations.append(
            f"golden set has {count} cases; expected {MIN_GOLDEN_CASES}..{MAX_GOLDEN_CASES}"
        )

    cases = dataset.cases
    if not any(c.expected.max_runtime_minutes is not None for c in cases):
        violations.append("no case expects max_runtime_minutes")
    if not any(c.expected.max_intensity is not None for c in cases):
        violations.append("no case expects max_intensity")
    if not any(c.expected.avoid for c in cases):
        violations.append("no case expects avoid content warnings")
    if not any(c.expected.year_min is not None for c in cases):
        violations.append("no case expects year_min")
    if not any(c.expected.year_max is not None for c in cases):
        violations.append("no case expects year_max")
    if not any(c.expected.audience == "kids" for c in cases):
        violations.append("no case expects audience='kids'")
    if not any(c.expected.audience == "teens" for c in cases):
        violations.append("no case expects audience='teens'")
    if not any(c.expected.original_languages for c in cases):
        violations.append("no case expects original_languages")
    if not any(c.expected.genres_required for c in cases):
        violations.append("no case expects genres_required")
    if not any(c.expected.genres_preferred for c in cases):
        violations.append("no case expects genres_preferred")
    if not any(c.expected.directors for c in cases):
        violations.append("no case expects directors")
    if not any(c.expected.cast for c in cases):
        violations.append("no case expects cast")
    if not any(c.expected.content_flags for c in cases):
        violations.append("no case expects content_flags")
    if not any(c.expected.is_unconstrained_hard_limits() for c in cases):
        violations.append("no unconstrained case (needed to measure false-positive rate)")
    if not any(c.language != "en" for c in cases):
        violations.append("no non-English case (Q9)")
    if not any(c.expected.unmapped_constraints.expected for c in cases):
        violations.append("no case expects unmapped_constraints (Q18)")
    return violations
