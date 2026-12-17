"""feat-026 spike Q4: candidate corpus gates, compared with G7, and the owner's rating sample.

THROWAWAY. Reads data/signals.jsonl (signals.py). Every candidate keeps G7's floor (quality
WR >= 5.0, so clearly bad films stay out) and adds the admission data checks (runtime > 0, at
least one genre; poster and overview are already required for "usable"):
  - G7:  today's gate (ADR 0008), shown with and without the data checks;
  - A_V: G7, but a film older than 25 years with WR below 6.3 is kept if it has >= V votes
         (V = 500, 1,000, 2,000; A_1000 is the spike file's starting point);
  - B:   G7 without the old-film rule;
  - C:   A_1000, plus films that fail the vote rule (or are old, mediocre and under 1,000
         votes) but are as notable as a film that only just passes the vote rule today. The
         reference is, per release era, the G7 films with need <= votes < 2 x need; a film is
         "notable for its era" when at least two of these reach that reference's median:
         Wikipedia languages, English Wikipedia views in 2026-11, box office in USD (TMDB
         revenue >= $10k, else Wikidata). Variants (any one signal; languages and views both)
         are counted but not sampled.
Writes gates_report.json, rating_sheet.md (blind, shuffled, for the owner) and rating_key.json
(which group each sampled film came from; the owner should not open it before rating).

Run: uv run --no-project --python 3.13 python spikes/26-quality-signals/gates.py
"""

from __future__ import annotations

import json
import random
import statistics
import sys
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import Any

SPIKE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SPIKE_DIR))
from common import DATA, ERAS, REGIONS, Movie, g7_vote_need, read_jsonl  # noqa: E402

SEED = 26
KIB_PER_FILM = 7.2  # spike 16's estimate from feat-009's synthetic documents; Q5 re-measures
SIGNALS = ("wiki_langs", "views", "box")
SAMPLE_SIZES = {"A_1000 adds": 25, "B adds, not A_1000": 20, "C adds, not A_1000": 40,
                "C just below": 20, "removed from G7": 10}  # fmt: skip
GENRES = {28: "Action", 12: "Adventure", 16: "Animation", 35: "Comedy", 80: "Crime",
          99: "Documentary", 18: "Drama", 10751: "Family", 14: "Fantasy", 36: "History",
          27: "Horror", 10402: "Music", 9648: "Mystery", 10749: "Romance",
          878: "Science Fiction", 10770: "TV Movie", 53: "Thriller", 10752: "War",
          37: "Western"}  # fmt: skip


def load() -> list[Movie]:
    films = read_jsonl(DATA / "signals.jsonl")
    for m in films:
        m["need"] = g7_vote_need(m["age"])
        m["vote_ok"] = m["vote_count"] >= m["need"]
        m["old_mediocre"] = m["age"] > 25 and m["wr"] < 6.3
        m["data_ok"] = m["runtime"] > 0 and bool(m["genres"])
        box = m["revenue"] if m["revenue"] >= 10_000 else (m["wd_box"] or 0)
        m["box"] = box
    return films


def era_reference(films: list[Movie]) -> dict[str, dict[str, float]]:
    """Per era, the median of each signal among G7 films that only just pass the vote rule
    and have that signal (box office is missing for many, so zeros would set a $0 bar)."""
    ref: dict[str, dict[str, float]] = {}
    for e in ERAS:
        group = [m for m in films if m["g7"] and m["era"] == e and m["vote_count"] < 2 * m["need"]]
        ref[e] = {"films": len(group)}
        for s in SIGNALS:
            have = [m[s] for m in group if m[s] > 0]
            ref[e][s] = statistics.median(have)
            ref[e][f"{s}_share"] = round(len(have) / len(group), 3)
    return ref


def main() -> None:
    films = load()
    ref = era_reference(films)

    def hits(m: Movie) -> int:
        return sum(1 for s in SIGNALS if m[s] > 0 and m[s] >= ref[m["era"]][s])

    def a_core(v: int) -> Callable[[Movie], bool]:
        return lambda m: m["vote_ok"] and (not m["old_mediocre"] or m["vote_count"] >= v)

    def floor(m: Movie) -> bool:
        return m["wr"] >= 5.0 and m["data_ok"]

    a1000 = a_core(1000)
    gates: dict[str, Callable[[Movie], bool]] = {
        "G7 (today, no data checks)": lambda m: m["g7"],
        "G7 + data checks": lambda m: m["g7"] and m["data_ok"],
        "A_500": lambda m: floor(m) and a_core(500)(m),
        "A_1000": lambda m: floor(m) and a1000(m),
        "A_2000": lambda m: floor(m) and a_core(2000)(m),
        "B": lambda m: floor(m) and m["vote_ok"],
        "C (A_1000 + 2 of 3 era signals)": lambda m: floor(m) and (a1000(m) or hits(m) >= 2),
        "C variant: any 1 of 3 (not sampled)": lambda m: floor(m) and (a1000(m) or hits(m) >= 1),
        "C variant: languages and views (not sampled)": lambda m: (
            floor(m)
            and (
                a1000(m)
                or (
                    m["wiki_langs"] >= ref[m["era"]]["wiki_langs"] > 0
                    and m["views"] >= ref[m["era"]]["views"] > 0
                )
            )
        ),
    }
    g7_ids = {m["id"] for m in films if m["g7"]}
    well_known = [m for m in films if m["vote_ok"] and not m["g7"] and m["vote_count"] >= 1000]
    out: dict[str, Any] = {
        "films": len(films),
        "g7": len(g7_ids),
        "data_checks_fail": {
            "all_usable": sum(1 for m in films if not m["data_ok"]),
            "in_g7": sum(1 for m in films if m["g7"] and not m["data_ok"]),
            "in_g7_runtime_0": sum(1 for m in films if m["g7"] and m["runtime"] <= 0),
            "in_g7_no_genre": sum(1 for m in films if m["g7"] and not m["genres"]),
        },
        "era_reference_medians": ref,
        "well_known_excluded_by_rating_only": len(well_known),
        "well_known_quality_below_5": sum(1 for m in well_known if m["wr"] < 5.0),
        "well_known_quality_below_5_examples": [
            f"{m['title']} ({m['year']}) {m['vote_count']} votes, WR {m['wr']:.2f}"
            for m in sorted(well_known, key=lambda m: -m["vote_count"])
            if m["wr"] < 5.0
        ][:6],
        "kib_per_film_assumed": KIB_PER_FILM,
    }
    gate_out: dict[str, Any] = {}
    kept_sets: dict[str, set[int]] = {}
    for name, rule in gates.items():
        kept = [m for m in films if rule(m)]
        ids = {m["id"] for m in kept}
        kept_sets[name] = ids
        added = [m for m in kept if m["id"] not in g7_ids]
        removed = [m for m in films if m["id"] in g7_ids and m["id"] not in ids]
        gate_out[name] = {
            "kept": len(kept),
            "added_vs_g7": len(added),
            "removed_vs_g7": len(removed),
            "added_by_era": {e: sum(1 for m in added if m["era"] == e) for e in ERAS},
            "added_by_region": {r: sum(1 for m in added if r in m["regions"]) for r in REGIONS},
            "added_non_english": sum(1 for m in added if m["original_language"] != "en"),
            "well_known_225_kept": sum(1 for m in well_known if m["id"] in ids),
            "storage_mib_estimate": round(len(kept) * KIB_PER_FILM / 1024),
            "share_of_512_mib": f"{len(kept) * KIB_PER_FILM / 1024 / 512:.0%}",
            "most_voted_added": [
                f"{m['title']} ({m['year']}) {m['vote_count']} votes"
                for m in sorted(added, key=lambda m: -m["vote_count"])[:5]
            ],
        }
    out["gates"] = gate_out
    (DATA / "gate_members.json").write_text(  # for doc_size.py (gitignored: catalogue IDs)
        json.dumps({n: sorted(s) for n, s in kept_sets.items()}), encoding="utf-8"
    )
    mi2 = next(m for m in films if m["id"] == 955)
    out["mission_impossible_ii"] = {n: 955 in s for n, s in kept_sets.items()} | {
        "votes": mi2["vote_count"], "wr": round(mi2["wr"], 2),
    }  # fmt: skip

    # --- the owner's rating sample ------------------------------------------------------------
    rng = random.Random(SEED)
    by_id = {m["id"]: m for m in films}
    a_ids, b_ids = kept_sets["A_1000"], kept_sets["B"]
    c_ids = kept_sets["C (A_1000 + 2 of 3 era signals)"]
    pools = {
        "A_1000 adds": sorted(a_ids - g7_ids),
        "B adds, not A_1000": sorted(b_ids - a_ids - g7_ids),
        "C adds, not A_1000": sorted(c_ids - a_ids - g7_ids),
        # Just below C: pass the floor, fail A_1000, exactly one of the three era signals.
        "C just below": sorted(
            m["id"]
            for m in films
            if m["id"] not in c_ids and floor(m) and not a1000(m) and hits(m) == 1
        ),
        "removed from G7": sorted(g7_ids - kept_sets["G7 + data checks"]),
    }
    out["rating_pools"] = {k: len(v) for k, v in pools.items()}
    sheet = SPIKE_DIR / "rating_sheet.md"
    if sheet.exists() and "[x]" in sheet.read_text("utf-8"):
        # The owner rated the sheet on 2026-12-17: never overwrite the answers.
        raise SystemExit("rating_sheet.md already holds the owner's answers; not overwriting")
    picked: list[tuple[str, int]] = []
    for group, ids in pools.items():
        for i in rng.sample(ids, min(SAMPLE_SIZES[group], len(ids))):
            picked.append((group, i))
    rng.shuffle(picked)
    key = []
    lines = [
        "# Rating sheet: feat-026, question 4",
        "",
        "For each film, answer **y** (yes), **n** (no) or **?** (unsure) in the last column:",
        "*would I be happy to see this recommended, for some mood?*",
        "",
        "The films are shuffled and the reason each one is here is hidden (in `rating_key.json`;",
        "please don't open it before rating). Use the TMDB link if you don't know a film.",
        "",
        "| # | Film | Language | Genres | TMDB | Answer |",
        "|---:|---|---|---|---|:---:|",
    ]
    for n, (group, i) in enumerate(picked, 1):
        m = by_id[i]
        genres = ", ".join(m["genres"]) or ", ".join(GENRES.get(g, "?") for g in m["genre_ids"])
        title = m["title"].replace("|", "/")
        lines.append(
            f"| {n} | {title} ({m['year']}) | {m['original_language']} | {genres} | "
            f"[link](https://www.themoviedb.org/movie/{i}) |  |"
        )
        key.append({
            "n": n, "group": group, "id": i, "title": m["title"], "year": m["year"],
            "votes": m["vote_count"], "wr": round(m["wr"], 2), "wiki_langs": m["wiki_langs"],
            "views": m["views"], "box": m["box"], "signal_hits": hits(m),
        })  # fmt: skip
    (SPIKE_DIR / "rating_sheet.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (SPIKE_DIR / "rating_key.json").write_text(
        json.dumps(key, indent=1, ensure_ascii=False), encoding="utf-8"
    )
    out["rating_sample"] = dict(Counter(g for g, _ in picked))
    (SPIKE_DIR / "gates_report.json").write_text(
        json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    print(json.dumps(out, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
