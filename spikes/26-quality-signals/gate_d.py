"""feat-026 spike Q4: candidate D, built from the owner's ratings and notes. THROWAWAY, $0.

The owner's notes (2026-12-17, spike doc question 4): skip old films that don't age well,
except those with well-known actors or very good critics. ratings_analysis.py found star power
and critic score separate the owner's answers on old films; effects-heavy genres barely did.

  - D:      C, but an old film (> 25 years) with WR below 6.3 needs a critic score >= 70 or a
            star-power >= 30 lead (instead of A_1000's 1,000 votes). The thresholds were
            chosen after the answers were seen: 30 lies between G7's median star power (25)
            and its top quarter (41), 70 is a round "very good" score; ratings_analysis.py
            tested them against the answers in the same run, and no other values were tried
            here (its threshold sweep shows the split barely moves between 20 and 35).
  - D_core: the same old-film rule on G7's vote rule only (no era-notability rescue).
  - "+ unknown runtime": the same, keeping films whose TMDB runtime is 0 (the owner said yes
    to 9 of the 10 rated ones); such a film would fail any maximum-runtime limit instead.
  - E:      D, but old films with >= 1,000 votes also stay, as in A_1000 (added after D's
            first run showed it drops Stuart Little, Moonraker and 38 more of A_1000's films).
  - "E + unknown runtime, no era rescue for Indian languages": counted only, for the owner's
    decision on Indian-language films (the rescue brings in many; the owner said no to 5 of
    C's 9 "no" additions, all Indian-language).
  - "E + unknown runtime, era rule needs a TMDB average >= 5.0": counted only. With 10-50
    votes WR is pulled toward C = 6.08, so a film averaging 3.3 can pass WR >= 5.0; this guard
    applies the raw average only to films that get in through the era rule (review round 1).
  - A_1000, B and C "+ unknown runtime": the same runtime change on every gate, so the gates
    can be compared on equal terms (review round 1).
Also reported: G7's exclusion reasons (the baseline in the spike doc), what the era rule admits
into "E + unknown runtime", and the two critic scales behind "critic score >= 70".
Each is compared with G7, A_1000, B and C on the full catalogue, and on the owner's ratings.
Profiling cost per gate uses spike 16's estimate: $1.03 (Batch) for G7's 14,478 films, twice
that at standard price.
The ratings are in-sample for D: the traits were chosen after seeing them, so the agreement
is optimistic; only a fresh sample can confirm it.

Run: uv run --no-project --python 3.13 python spikes/26-quality-signals/gate_d.py
Writes gate_d_report.json. Never touches rating_sheet.md.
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
from common import DATA, ERAS, REGIONS  # noqa: E402
from gates import SIGNALS, era_reference, load  # noqa: E402

KIB_PER_FILM = 7.74  # measured in question 5 (doc_size_report.json), incl. index estimate
BATCH_USD_PER_FILM = 1.03 / 14_478  # spike 16's Batch estimate for G7, per film
INDIAN = {"hi", "ta", "te", "ml", "kn", "bn", "mr", "pa"}  # as in ratings_analysis.py
ROW = re.compile(r"^\|\s*(\d+)\s*\|.*\|\s*([^|]*?)\s*\|\s*$")
ANSWER = {"[x]": "yes", "[ ]": "no"}


def main() -> None:
    films = load()
    ref = era_reference(films)
    star: dict[str, int] = json.loads((DATA / "star_power.json").read_text("utf-8"))
    for m in films:
        m["star"] = star.get(str(m["id"]), 0)
        m["critic"] = m["mc"] if m["mc"] is not None else m["rt"]

    def hits(m: dict[str, Any]) -> int:
        return sum(1 for s in SIGNALS if m[s] > 0 and m[s] >= ref[m["era"]][s])

    def old_ok(m: dict[str, Any]) -> bool:
        return not m["old_mediocre"] or (m["critic"] or 0) >= 70 or m["star"] >= 30

    def floor(m: dict[str, Any], runtime_known: bool = True) -> bool:
        data = (m["runtime"] > 0 or not runtime_known) and bool(m["genres"])
        return m["wr"] >= 5.0 and data

    a1000 = lambda m: m["vote_ok"] and (not m["old_mediocre"] or m["vote_count"] >= 1000)  # noqa: E731
    gates: dict[str, Callable[[dict[str, Any]], bool]] = {
        "G7 (today)": lambda m: m["g7"],
        "A_1000": lambda m: floor(m) and a1000(m),
        "B": lambda m: floor(m) and m["vote_ok"],
        "C": lambda m: floor(m) and (a1000(m) or hits(m) >= 2),
        "A_1000 + unknown runtime": lambda m: floor(m, runtime_known=False) and a1000(m),
        "B + unknown runtime": lambda m: floor(m, runtime_known=False) and m["vote_ok"],
        "C + unknown runtime": lambda m: (
            floor(m, runtime_known=False) and (a1000(m) or hits(m) >= 2)
        ),
        "D_core": lambda m: floor(m) and m["vote_ok"] and old_ok(m),
        "D": lambda m: floor(m) and (m["vote_ok"] or hits(m) >= 2) and old_ok(m),
        "D + unknown runtime": lambda m: (
            floor(m, runtime_known=False) and (m["vote_ok"] or hits(m) >= 2) and old_ok(m)
        ),
        # E: D, but an old film with >= 1,000 votes stays as in A_1000 ("old and popular stay",
        # owner 2026-11-21): D alone drops 40 of A_1000's 178, e.g. Stuart Little, Moonraker.
        "E": lambda m: (
            floor(m) and (m["vote_ok"] or hits(m) >= 2) and (old_ok(m) or m["vote_count"] >= 1000)
        ),
        "E + unknown runtime": lambda m: (
            floor(m, runtime_known=False)
            and (m["vote_ok"] or hits(m) >= 2)
            and (old_ok(m) or m["vote_count"] >= 1000)
        ),
        "E + unknown runtime, no era rescue for Indian languages": lambda m: (
            floor(m, runtime_known=False)
            and (m["vote_ok"] or (hits(m) >= 2 and m["original_language"] not in INDIAN))
            and (old_ok(m) or m["vote_count"] >= 1000)
        ),
        "E + unknown runtime, era rule needs a TMDB average >= 5.0": lambda m: (
            floor(m, runtime_known=False)
            and (m["vote_ok"] or (hits(m) >= 2 and m["vote_average"] >= 5.0))
            and (old_ok(m) or m["vote_count"] >= 1000)
        ),
        "E + unknown runtime, era rule needs a TMDB average >= 5.0, not for Indian languages": (
            lambda m: (
                floor(m, runtime_known=False)
                and (
                    m["vote_ok"]
                    or (
                        hits(m) >= 2
                        and m["vote_average"] >= 5.0
                        and m["original_language"] not in INDIAN
                    )
                )
                and (old_ok(m) or m["vote_count"] >= 1000)
            )
        ),
    }

    answers: dict[int, str] = {}
    for line in (SPIKE_DIR / "rating_sheet.md").read_text("utf-8").split("\n"):
        if r := ROW.match(line):
            answers[int(r.group(1))] = ANSWER.get(r.group(2).strip().lower(), "blank")
    key = json.loads((SPIKE_DIR / "rating_key.json").read_text("utf-8"))
    by_id = {m["id"]: m for m in films}
    rated = [(by_id[k["id"]], answers[k["n"]]) for k in key]  # 115 answers, 113 films

    g7_ids = {m["id"] for m in films if m["g7"]}
    well_known = [m for m in films if m["vote_ok"] and not m["g7"] and m["vote_count"] >= 1000]
    out: dict[str, Any] = {
        "rated_answers": len(rated),
        "rated_distinct_films": len({m["id"] for m, _ in rated}),
        "kib_per_film": KIB_PER_FILM,
        "gates": {},
    }

    def share(pairs: list[tuple[dict[str, Any], str]]) -> str:
        y = sum(1 for _, a in pairs if a == "yes")
        return f"{y}/{len(pairs)} yes ({y / len(pairs):.0%})" if pairs else "0 rated"

    kept_sets: dict[str, set[int]] = {}
    for name, rule in gates.items():
        kept = [m for m in films if rule(m)]
        ids = {m["id"] for m in kept}
        kept_sets[name] = ids
        added = [m for m in kept if m["id"] not in g7_ids]
        out["gates"][name] = {
            "kept": len(kept),
            "added_vs_g7": len(added),
            "removed_vs_g7": len(g7_ids - ids),
            "added_by_era": {e: sum(1 for m in added if m["era"] == e) for e in ERAS},
            "added_by_region": {r: sum(1 for m in added if r in m["regions"]) for r in REGIONS},
            "added_non_english": sum(1 for m in added if m["original_language"] != "en"),
            "added_indian_language": sum(1 for m in added if m["original_language"] in INDIAN),
            "well_known_225_kept": sum(1 for m in well_known if m["id"] in ids),
            "mission_impossible_ii": 955 in ids,
            "storage_mib_estimate": round(len(kept) * KIB_PER_FILM / 1024),
            "share_of_512_mib": f"{len(kept) * KIB_PER_FILM / 1024 / 512:.1%}",
            "profiling_usd_estimate": {
                "batch": round(len(kept) * BATCH_USD_PER_FILM, 2),
                "standard": round(2 * len(kept) * BATCH_USD_PER_FILM, 2),
            },
            "rated_kept": share([(m, a) for m, a in rated if m["id"] in ids]),
            "rated_dropped": share([(m, a) for m, a in rated if m["id"] not in ids]),
        }
    (DATA / "gate_members_e.json").write_text(  # q7_content.py picks its films from E
        json.dumps(sorted(kept_sets["E + unknown runtime"])), encoding="utf-8"
    )
    d, a = kept_sets["D"], kept_sets["A_1000"]
    out["A_1000_adds_that_D_drops"] = [
        f"{m['title']} ({m['year']}) {m['vote_count']} votes, critic {m['critic']}, "
        f"star {m['star']}"
        for m in sorted(films, key=lambda m: -m["vote_count"])
        if m["id"] in a and m["id"] not in d and m["id"] not in g7_ids
    ][:8]
    out["A_1000_adds_that_D_drops_count"] = len((a - g7_ids) - d)
    out["well_known_225_D_drops"] = [
        f"{m['title']} ({m['year']}) {m['vote_count']} votes, WR {m['wr']:.2f}, "
        f"critic {m['critic']}, star {m['star']}"
        for m in sorted(well_known, key=lambda m: -m["vote_count"])
        if m["id"] not in d and m["wr"] >= 5.0
    ]
    out["mi2_star_power"] = by_id[955]["star"]
    out["g7_indian_language"] = sum(
        1 for m in films if m["g7"] and m["original_language"] in INDIAN
    )

    # G7's exclusion reasons (spike doc, "What we already know" and the baseline check).
    reasons = {"too few votes": 0, "too few votes + old below 6.3": 0, "only old below 6.3": 0}
    reasons["other (WR below 5.0, combinations)"] = 0
    for m in films:
        if m["g7"]:
            continue
        few, old, bad = not m["vote_ok"], m["old_mediocre"], m["wr"] < 5.0
        key = (
            "too few votes"
            if few and not old and not bad
            else "too few votes + old below 6.3"
            if few and old and not bad
            else "only old below 6.3"
            if old and not few and not bad
            else "other (WR below 5.0, combinations)"
        )
        reasons[key] += 1
    rating_only = [m for m in films if not m["g7"] and m["vote_ok"]]
    out["g7_baseline"] = {
        "kept": len(g7_ids),
        "excluded_by_reason": reasons,
        "excluded_by_rating_only": len(rating_only),
        "of_which_ge_1000_votes": sum(1 for m in rating_only if m["vote_count"] >= 1000),
    }

    # What the era rule admits into "E + unknown runtime" (films that fail the vote rule).
    e_ids = kept_sets["E + unknown runtime"]
    era_in = [m for m in films if m["id"] in e_ids and not m["g7"] and not m["vote_ok"]]
    low_avg = [m for m in era_in if m["vote_average"] < 5.0]
    votes = sorted(m["vote_count"] for m in era_in)
    out["e_era_rule_admissions"] = {
        "films": len(era_in),
        "of_all_additions": out["gates"]["E + unknown runtime"]["added_vs_g7"],
        "tmdb_votes_min_median": [votes[0], votes[len(votes) // 2]],
        "tmdb_average_below_5": len(low_avg),
        "tmdb_average_below_5_indian_language": sum(
            1 for m in low_avg if m["original_language"] in INDIAN
        ),
        "examples_average_below_5": [
            f"{m['title']} ({m['year']}, {m['original_language']}) {m['vote_count']} votes, "
            f"average {m['vote_average']}, WR {m['wr']:.2f}"
            for m in sorted(low_avg, key=lambda m: -m["vote_count"])[:8]
        ],
    }

    # The two critic scales behind "critic >= 70" (Metacritic, else Rotten Tomatoes).
    both = [m for m in films if m["rt"] is not None and m["mc"] is not None]
    rts, mcs = sorted(m["rt"] for m in both), sorted(m["mc"] for m in both)
    by_critic_only = [
        m
        for m in films
        if m["id"] in e_ids
        and not m["g7"]
        and m["old_mediocre"]
        and m["vote_count"] < 1000
        and m["star"] < 30
    ]
    out["critic_scales"] = {
        "films_with_both": len(both),
        "median_rotten_tomatoes": rts[len(rts) // 2],
        "median_metacritic": mcs[len(mcs) // 2],
        "rotten_tomatoes_ge_70": sum(1 for v in rts if v >= 70),
        "metacritic_ge_70": sum(1 for v in mcs if v >= 70),
        "e_additions_kept_only_by_critic_score": len(by_critic_only),
        "of_which_score_from": {
            "metacritic": sum(1 for m in by_critic_only if m["mc"] is not None),
            "rotten_tomatoes": sum(1 for m in by_critic_only if m["mc"] is None),
        },
    }
    (SPIKE_DIR / "gate_d_report.json").write_text(
        json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    print(json.dumps(out, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
