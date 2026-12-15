"""feat-026 spike: shared helpers (catalogue loading, G7, eras, Spearman). THROWAWAY.

The catalogue is spike 16's 2026-11-16 crawl (spikes/16-recommendation/data/catalog.jsonl,
gitignored, Windows laptop only). "Usable" = released by 2026 with a poster and an overview:
51,414 films (spike 16, Q1).
"""

from __future__ import annotations

import json
import math
import statistics
import sys
from pathlib import Path
from typing import Any

SPIKE_DIR = Path(__file__).resolve().parent
DATA = SPIKE_DIR / "data"
SPIKE16_DATA = SPIKE_DIR.parent / "16-recommendation" / "data"
THIS_YEAR = 2026  # the 2026-11-16 crawl, as in spike 16's corpus.py
C_PINNED, M_PINNED = 6.08, 50  # G7 WR constants (docs/architecture.md section 4, ADR 0008)
REGIONS = ("ES", "US", "BO")
ERAS = ("pre-1970", "1970s", "1980s", "1990s", "2000s", "2010s", "2020s")

Movie = dict[str, Any]

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    # split("\n"), not splitlines(): TMDB overviews contain U+2028/U+2029 (conventions.md).
    return [json.loads(x) for x in path.read_text("utf-8").split("\n") if x]


def wr(votes: int, avg: float) -> float:
    """Bayesian weighted rating with the pinned G7 constants."""
    return (votes / (votes + M_PINNED)) * avg + (M_PINNED / (votes + M_PINNED)) * C_PINNED


def g7_vote_need(age: int) -> int:
    return 20 if age <= 1 else 60 if age <= 3 else 120 if age <= 10 else 200


def passes_g7(m: Movie) -> bool:
    return (
        m["vote_count"] >= g7_vote_need(m["age"])
        and m["wr"] >= 5.0
        and (m["age"] <= 25 or m["wr"] >= 6.3)
    )


def era(year: int) -> str:
    return "pre-1970" if year < 1970 else f"{year // 10 * 10}s"


def load_usable() -> list[Movie]:
    """The 51,414 usable films, with year, age, era and pinned WR added."""
    out = []
    for m in read_jsonl(SPIKE16_DATA / "catalog.jsonl"):
        y = m["release_date"][:4]
        if not y.isdigit() or int(y) > THIS_YEAR:
            continue
        if not m["has_poster"] or not m["overview"].strip():
            continue
        m["year"] = int(y)
        m["age"] = THIS_YEAR - m["year"]
        m["era"] = era(m["year"])
        m["vote_count"] = m["vote_count"] or 0
        m["vote_average"] = m["vote_average"] or 0.0
        m["wr"] = wr(m["vote_count"], m["vote_average"])
        out.append(m)
    return out


def spearman(xs: list[float], ys: list[float]) -> float:
    """Rank correlation with average ranks for ties (many signals are counts with ties)."""

    def ranks(v: list[float]) -> list[float]:
        order = sorted(range(len(v)), key=lambda i: v[i])
        r = [0.0] * len(v)
        i = 0
        while i < len(order):
            j = i
            while j + 1 < len(order) and v[order[j + 1]] == v[order[i]]:
                j += 1
            avg = (i + j) / 2
            for k in range(i, j + 1):
                r[order[k]] = avg
            i = j + 1
        return r

    rx, ry = ranks(xs), ranks(ys)
    mx, my = statistics.mean(rx), statistics.mean(ry)
    cov = sum((a - mx) * (b - my) for a, b in zip(rx, ry, strict=True))
    den = math.sqrt(sum((a - mx) ** 2 for a in rx) * sum((b - my) ** 2 for b in ry))
    return cov / den if den else float("nan")
