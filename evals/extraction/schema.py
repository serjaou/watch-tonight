"""Golden-dataset schema and coverage validator for the constraint-extraction eval (feat-032).

In C# terms, these Pydantic models act like strongly typed DTOs with `IValidatableObject`:
any malformed prompt, unknown `ContentWarning`, invalid ISO 639-1 language code, or reversed
year range in `golden.json` fails fast during `uv run poe check`.
"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Final, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from watch_tonight.domain.vocabulary import Audience, ContentWarning, Intensity

# Product rule P4 (docs/product.md §3) and MVP DoD size range (30-50 golden requests).
PROMPT_MAX_CHARS: Final[int] = 500
MIN_GOLDEN_CASES: Final[int] = 30
MAX_GOLDEN_CASES: Final[int] = 50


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


class ExpectedConstraints(BaseModel):
    """Expected v1 Channel-1 hard limits plus `unmapped_constraints` for one golden case."""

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
        if (
            self.year_min is not None
            and self.year_max is not None
            and self.year_min > self.year_max
        ):
            raise ValueError(f"year_min {self.year_min} is after year_max {self.year_max}")
        return self

    def is_unconstrained_hard_limits(self) -> bool:
        """True when all 7 Channel-1 hard limits are unset/empty."""
        return (
            self.max_runtime_minutes is None
            and self.max_intensity is None
            and not self.avoid
            and self.year_min is None
            and self.year_max is None
            and self.audience is None
            and not self.original_languages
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
    if not any(c.expected.is_unconstrained_hard_limits() for c in cases):
        violations.append("no unconstrained case (needed to measure false-positive rate)")
    if not any(c.language != "en" for c in cases):
        violations.append("no non-English case (Q9)")
    if not any(c.expected.unmapped_constraints.expected for c in cases):
        violations.append("no case expects unmapped_constraints (Q18)")
    return violations
