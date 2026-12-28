"""Pure domain helpers for content limits: name normalization and keyword flags (feat-031).

Used identically at ingest/persistence time (to build indexed mirror fields) and at query
time (in step 3 pre-filters and step 4 checks) so both sides agree bit-for-bit.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Sequence
from typing import Final

from watch_tonight.domain.vocabulary import ContentFlag

SPORTS_KEYWORDS: Final[frozenset[str]] = frozenset(
    {
        "boxing",
        "baseball",
        "basketball",
        "american football",
        "soccer",
        "ice hockey",
        "underdog",
        "football (soccer)",
        "tennis",
        "wrestling",
    }
)


def normalize_person_name(name: str) -> str:
    """Normalize a director or cast name for exact case- and accent-insensitive matching.

    Decomposes Unicode (NFD), drops combining diacritical marks (`Mn`), casefolds, and
    collapses internal whitespace (`"Alfonso Cuarón"` -> `"alfonso cuaron"`).
    """
    decomposed = unicodedata.normalize("NFD", name)
    without_marks = "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")
    return " ".join(without_marks.casefold().split())


def derive_content_flags(keywords: Sequence[str]) -> list[ContentFlag]:
    """Derive closed-vocabulary `content_flags` from TMDB keywords (spike feat-026 Q7)."""
    lowered = [kw.casefold().strip() for kw in keywords if kw.strip()]
    lowered_set = set(lowered)

    def _has_substring(needle: str) -> bool:
        return any(needle in kw for kw in lowered)

    flags: list[ContentFlag] = []
    if _has_substring("based on true story") or "biography" in lowered_set:
        flags.append("based_on_true_story")
    if _has_substring("christmas"):
        flags.append("christmas")
    if _has_substring("courtroom"):
        flags.append("courtroom")
    if _has_substring("heist"):
        flags.append("heist")
    if _has_substring("sport") or bool(SPORTS_KEYWORDS & lowered_set):
        flags.append("sports")
    if _has_substring("time travel"):
        flags.append("time_travel")
    return flags
