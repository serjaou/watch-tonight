"""feat-026 spike Q2/Q3: coverage and distinctness of each signal on the 51,414 usable films.

THROWAWAY. Joins spike 16's 2026-11-16 catalogue with data/tmdb_details.jsonl (tmdb_details.py),
data/wikidata.json (wikidata.py) and data/pageviews_202611.json (pageviews.py), then measures:
  - Q2: the share of films with each signal, by release era, by launch country, and inside and
    outside the G7 corpus;
  - Q3: Spearman rank correlation between every pair of signals, on the films that have both.
Writes signals_report.json (aggregates, a few example titles) and data/signals.jsonl (one row
per film, gitignored: TMDB data) for gates.py.

Run: uv run --no-project --python 3.13 python spikes/26-quality-signals/signals.py
"""

from __future__ import annotations

import json
import re
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

SPIKE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SPIKE_DIR))
from common import DATA, ERAS, REGIONS, Movie, load_usable, passes_g7, read_jsonl, spearman  # noqa: E402

TOMATOMETER = "Q108403393"  # P459 "determination method" on RT scores: Tomatometer score
USD, WORLDWIDE = "Q4917", "Q13780930"
PAGEVIEW_MONTH = "202611"


def rt_pct(values: list[list[str]]) -> float | None:
    """Tomatometer 0-100: values like '93%' whose method is Tomatometer or unstated."""
    nums = [
        float(v[:-1])
        for v, method in values
        if re.fullmatch(r"\d{1,3}%", v) and method in ("", TOMATOMETER)
    ]
    return max(nums) if nums else None


def metacritic(values: list[str]) -> float | None:
    nums = [float(v.split("/")[0]) for v in values if re.fullmatch(r"\d{1,3}/100", v)]
    return max(nums) if nums else None


def box_office_usd(values: list[list[str]]) -> float | None:
    """Worldwide USD box office if stated, else the largest USD amount."""
    usd = [(float(a), place) for a, unit, place in values if unit == USD and float(a) > 0]
    world = [a for a, place in usd if place == WORLDWIDE]
    if world:
        return max(world)
    return max((a for a, _ in usd), default=None)


def join() -> list[Movie]:
    films = load_usable()
    details: dict[int, dict[str, Any]] = {}
    for r in read_jsonl(DATA / "tmdb_details.jsonl"):
        if "error" not in r:
            details[r["id"]] = r  # last row wins (resumed runs append)
    wd: dict[str, Any] = json.loads((DATA / "wikidata.json").read_text("utf-8"))
    views: dict[str, int] = json.loads(
        (DATA / f"pageviews_{PAGEVIEW_MONTH}.json").read_text("utf-8")
    )
    for m in films:
        d = details.get(m["id"], {})
        w = wd.get(str(m["id"]), {"items": []})
        m["has_details"] = bool(d)
        m["runtime"] = d.get("runtime", 0)
        m["genres"] = d.get("genres", [])
        m["revenue"] = d.get("revenue", 0)
        m["budget"] = d.get("budget", 0)
        m["has_wikidata"] = bool(w["items"])
        m["sitelinks"] = w.get("links", 0)
        m["wiki_langs"] = w.get("wiki", 0)
        m["enwiki"] = w.get("enwiki")
        m["rt"] = rt_pct(w.get("rt", []))
        m["mc"] = metacritic(w.get("mc", []))
        m["awards"] = w.get("awards", 0)
        m["noms"] = w.get("noms", 0)
        m["wd_box"] = box_office_usd(w.get("box", []))
        m["wd_box_any_currency"] = bool(w.get("box"))
        m["views"] = views.get(m["enwiki"].replace(" ", "_"), 0) if m["enwiki"] else 0
        m["g7"] = passes_g7(m)
    return films


# Each signal: category, a presence test (coverage) and a value for rank correlation.
SIGNALS: dict[str, tuple[str, Callable[[Movie], bool], Callable[[Movie], float]]] = {
    "tmdb_quality_wr": ("audience opinion", lambda m: True, lambda m: m["wr"]),
    "tmdb_votes": ("audience reach", lambda m: True, lambda m: m["vote_count"]),
    "tmdb_popularity": ("current interest", lambda m: True, lambda m: m["popularity"]),
    "tmdb_revenue": ("commercial reach", lambda m: m["revenue"] > 0, lambda m: m["revenue"]),
    "tmdb_budget": ("commercial reach", lambda m: m["budget"] > 0, lambda m: m["budget"]),
    "wikidata_box_office_usd": (
        "commercial reach", lambda m: m["wd_box"] is not None, lambda m: m["wd_box"],
    ),
    "rotten_tomatoes_pct": ("critics", lambda m: m["rt"] is not None, lambda m: m["rt"]),
    "metacritic": ("critics", lambda m: m["mc"] is not None, lambda m: m["mc"]),
    "wikipedia_languages": (
        "cultural notability", lambda m: m["wiki_langs"] > 0, lambda m: m["wiki_langs"],
    ),
    "awards_received": ("cultural notability", lambda m: m["awards"] > 0, lambda m: m["awards"]),
    "award_nominations": ("cultural notability", lambda m: m["noms"] > 0, lambda m: m["noms"]),
    "enwiki_views_2026_11": ("current interest", lambda m: m["views"] > 0, lambda m: m["views"]),
}  # fmt: skip
# Signals counted as zero (not missing) when the film has a Wikidata item but no value.
ZERO_IS_VALUE = {"awards_received", "award_nominations"}


def pct(k: int, n: int) -> str:
    return f"{k}/{n} ({k / n:.1%})" if n else "0/0"


def coverage(films: list[Movie], has: Callable[[Movie], bool]) -> dict[str, Any]:
    out: dict[str, Any] = {"all": pct(sum(1 for m in films if has(m)), len(films))}
    by_era = {}
    for e in ERAS:
        group = [m for m in films if m["era"] == e]
        by_era[e] = f"{sum(1 for m in group if has(m)) / len(group):.1%}"
    out["by_era"] = by_era
    by_region = {}
    for r in REGIONS:
        group = [m for m in films if r in m["regions"]]
        by_region[r] = f"{sum(1 for m in group if has(m)) / len(group):.1%}"
    out["by_region"] = by_region
    for label, group in (
        ("g7_kept", [m for m in films if m["g7"]]),
        ("g7_excluded", [m for m in films if not m["g7"]]),
    ):
        out[label] = f"{sum(1 for m in group if has(m)) / len(group):.1%}"
    return out


def main() -> None:
    films = join()
    n = len(films)
    out: dict[str, Any] = {
        "films": n,
        "g7_kept": sum(1 for m in films if m["g7"]),
        "joined": {
            "tmdb_details": pct(sum(1 for m in films if m["has_details"]), n),
            "wikidata_item": pct(sum(1 for m in films if m["has_wikidata"]), n),
            "enwiki_article": pct(sum(1 for m in films if m["enwiki"]), n),
            "wikidata_box_office_any_currency": pct(
                sum(1 for m in films if m["wd_box_any_currency"]), n
            ),
            "tmdb_revenue_ge_10k_usd": pct(sum(1 for m in films if m["revenue"] >= 10_000), n),
        },
        "eras": {e: sum(1 for m in films if m["era"] == e) for e in ERAS},
        "regions": {r: sum(1 for m in films if r in m["regions"]) for r in REGIONS},
    }
    out["coverage"] = {
        name: {"category": cat} | coverage(films, has) for name, (cat, has, _) in SIGNALS.items()
    }
    out["coverage"]["critics_rt_or_metacritic"] = {"category": "critics"} | coverage(
        films, lambda m: m["rt"] is not None or m["mc"] is not None
    )
    out["coverage"]["box_office_tmdb_or_wikidata"] = {"category": "commercial reach"} | coverage(
        films, lambda m: m["revenue"] > 0 or m["wd_box"] is not None
    )

    # Q3: Spearman for every pair, on films where both signals are present.
    names = list(SIGNALS)

    def present(name: str, m: Movie) -> bool:
        if name in ZERO_IS_VALUE:
            return m["has_wikidata"]
        return SIGNALS[name][1](m)

    matrix: dict[str, dict[str, Any]] = {}
    for i, a in enumerate(names):
        for b in names[i + 1 :]:
            both = [m for m in films if present(a, m) and present(b, m)]
            rho = spearman([SIGNALS[a][2](m) for m in both], [SIGNALS[b][2](m) for m in both])
            matrix.setdefault(a, {})[b] = {"rho": round(rho, 3), "n": len(both)}
    out["spearman"] = matrix
    out["spearman_notes"] = (
        "Films with both signals present. Awards and nominations count 0 for films with a "
        "Wikidata item and none (ties get average ranks)."
    )
    (SPIKE_DIR / "signals_report.json").write_text(
        json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    keep = ("id", "title", "year", "age", "era", "regions", "original_language", "vote_count",
            "vote_average", "wr", "popularity", "genre_ids", "g7", "runtime", "genres",
            "revenue", "budget", "has_wikidata", "sitelinks", "wiki_langs", "enwiki", "rt", "mc",
            "awards", "noms", "wd_box", "views")  # fmt: skip
    with (DATA / "signals.jsonl").open("w", encoding="utf-8") as f:
        for m in films:
            f.write(json.dumps({k: m[k] for k in keep}, ensure_ascii=False) + "\n")
    print(json.dumps(out, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
