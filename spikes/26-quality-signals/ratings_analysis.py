"""feat-026 spike Q4: which film traits go with the owner's "no" answers? THROWAWAY, $0.

Tests the owner's notes of 2026-12-17 (spike doc, question 4) on the 115 rated films:
  - old films that "don't age well" are skipped, especially effects-heavy genres;
  - exceptions: well-known actors, and films critics rate very highly.
Traits per film (agent's definitions, all from data already pulled):
  - old: older than 25 years (the G7 line);
  - critic score: Metacritic, else Rotten Tomatoes % (Wikidata), 0-100;
  - star power: for the top-3 billed cast, the largest number of the 51,414 usable films in
    which that actor is billed in the top 5 (TMDB credits). A proxy for "well-known actor";
  - effects-heavy genre: Science Fiction, Fantasy, Action, Adventure or Horror (TMDB);
  - Indian-language: original language hi, ta, te, ml, kn, bn, mr or pa.
Then, for a few candidate rules for old films, how many rated old films each keeps and the
share of "yes" among them. 115 films (26 "no") is a small sample: directional only.
Also writes data/star_power.json (per film, gitignored) for gates.py.

Run: uv run --no-project --python 3.13 python spikes/26-quality-signals/ratings_analysis.py
Writes ratings_analysis_report.json.
"""

from __future__ import annotations

import json
import re
import sys
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import Any

SPIKE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SPIKE_DIR))
from common import DATA, read_jsonl  # noqa: E402

EFFECTS = {"Science Fiction", "Fantasy", "Action", "Adventure", "Horror"}
INDIAN = {"hi", "ta", "te", "ml", "kn", "bn", "mr", "pa"}
ROW = re.compile(r"^\|\s*(\d+)\s*\|.*\|\s*([^|]*?)\s*\|\s*$")
ANSWER = {"[x]": "yes", "[ ]": "no", "y": "yes", "n": "no"}

Film = dict[str, Any]


def critic(m: Film) -> float | None:
    return m["mc"] if m["mc"] is not None else m["rt"]


def main() -> None:
    details = {r["id"]: r for r in read_jsonl(DATA / "tmdb_details.jsonl") if "error" not in r}
    films = {m["id"]: m for m in read_jsonl(DATA / "signals.jsonl")}
    billed = Counter(n for d in details.values() for n in d["cast"][:5])
    star = {i: max((billed[n] for n in d["cast"][:3]), default=0) for i, d in details.items()}
    (DATA / "star_power.json").write_text(json.dumps(star), encoding="utf-8")

    answers: dict[int, str] = {}
    for line in (SPIKE_DIR / "rating_sheet.md").read_text("utf-8").split("\n"):
        if m := ROW.match(line):
            answers[int(m.group(1))] = ANSWER.get(m.group(2).strip().lower(), "blank")
    rated: list[Film] = []
    for k in json.loads((SPIKE_DIR / "rating_key.json").read_text("utf-8")):
        m = films[k["id"]]
        rated.append(
            m
            | {
                "answer": answers[k["n"]],
                "group": k["group"],
                "old": m["age"] > 25,
                "critic": critic(m),
                "star": star.get(m["id"], 0),
                "effects": bool(EFFECTS & set(m["genres"])),
                "indian": m["original_language"] in INDIAN,
            }
        )

    def rate(group: list[Film]) -> str:
        y = sum(1 for m in group if m["answer"] == "yes")
        return f"{y}/{len(group)} yes ({y / len(group):.0%})" if group else "0 films"

    out: dict[str, Any] = {"rated": len(rated), "all": rate(rated)}
    old = [m for m in rated if m["old"]]
    new = [m for m in rated if not m["old"]]
    out["by_trait"] = {
        "old (> 25 years)": rate(old),
        "not old": rate(new),
        "old, effects-heavy genre": rate([m for m in old if m["effects"]]),
        "old, other genres": rate([m for m in old if not m["effects"]]),
        "old, critic score >= 70": rate([m for m in old if (m["critic"] or 0) >= 70]),
        "old, critic score < 70 or none": rate([m for m in old if (m["critic"] or 0) < 70]),
        "old, star power >= 30": rate([m for m in old if m["star"] >= 30]),
        "old, star power < 30": rate([m for m in old if m["star"] < 30]),
        "not old, Indian-language": rate([m for m in new if m["indian"]]),
        "not old, other languages": rate([m for m in new if not m["indian"]]),
        "Indian-language, any age": rate([m for m in rated if m["indian"]]),
    }
    # Star-power distribution, to pick a line: G7 films' top-3 cast, by percentile.
    g7_star = sorted(star[i] for i, m in films.items() if m["g7"] and i in star)
    out["star_power_g7_percentiles"] = {
        p: g7_star[int(len(g7_star) * p / 100)] for p in (25, 50, 75, 90)
    }

    # Candidate rules for old films (all other films pass): keep when ...
    rules: dict[str, Callable[[Film], bool]] = {
        "keep all (B-like)": lambda m: True,
        "WR >= 6.3 (G7's rule)": lambda m: m["wr"] >= 6.3,
        "not effects-heavy": lambda m: not m["effects"],
        "critic >= 70 or star >= 30": lambda m: (m["critic"] or 0) >= 70 or m["star"] >= 30,
        "WR >= 6.3, or not effects-heavy, or critic >= 70, or star >= 30": lambda m: (
            m["wr"] >= 6.3 or not m["effects"] or (m["critic"] or 0) >= 70 or m["star"] >= 30
        ),
        "WR >= 6.3, or critic >= 70, or star >= 30": lambda m: (
            m["wr"] >= 6.3 or (m["critic"] or 0) >= 70 or m["star"] >= 30
        ),
    }
    out["old_film_rules"] = {
        name: {
            "kept": rate([m for m in old if rule(m)]),
            "dropped": rate([m for m in old if not rule(m)]),
        }
        for name, rule in rules.items()
    }
    # Sensitivity (review round 1): how the split on old films moves with each threshold.
    out["old_films_star_threshold_sweep"] = {
        f"star >= {t}": {
            "at_or_above": rate([m for m in old if m["star"] >= t]),
            "below": rate([m for m in old if m["star"] < t]),
        }
        for t in (15, 20, 25, 30, 35, 41)
    }
    out["old_films_critic_threshold_sweep"] = {
        f"critic >= {t}": {
            "at_or_above": rate([m for m in old if (m["critic"] or 0) >= t]),
            "below or none": rate([m for m in old if (m["critic"] or 0) < t]),
        }
        for t in (50, 60, 70, 80)
    }
    out["no_answers"] = [
        f"{m['title']} ({m['year']}, {m['original_language']}) {m['group']}; "
        f"critic {m['critic']}, star {m['star']}, effects {m['effects']}, WR {m['wr']:.2f}"
        for m in rated
        if m["answer"] == "no"
    ]
    (SPIKE_DIR / "ratings_analysis_report.json").write_text(
        json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    print(json.dumps(out, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
