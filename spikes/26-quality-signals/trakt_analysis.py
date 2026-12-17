"""feat-026 spike Q1-Q3: what Trakt adds, measured on trakt.py's sample. THROWAWAY, $0.

1. Coverage: the share of the 2,000-film random sample that Trakt knows (found by IMDb ID), and
   with >= 10 / >= 50 Trakt votes, by era, region, G7 kept/excluded and candidate E
   ("E + unknown runtime", gate_d.py) kept/excluded.
2. Distinctness: Spearman of Trakt rating, votes and watchers against the session-1 signals, on
   random-sample films where both are present (Trakt rating only with >= 10 Trakt votes).
3. Separation of the owner's answers (question 4, in-sample, directional): for each signal, the
   rank correlation between the signal and the answer (yes = 1, no = 0) on the rated films,
   and the yes share by Trakt-watcher tercile.
4. Do the films E adds look watched? Trakt watchers of E's additions vs G7's boundary films
   (need <= TMDB votes < 2 x need), random sample.

Run: uv run --no-project --python 3.13 python spikes/26-quality-signals/trakt_analysis.py
Reads data/trakt.jsonl, data/signals.jsonl, data/gate_members_e.json, data/star_power.json,
rating_sheet.md and rating_key.json. Writes trakt_report.json (aggregates only: Trakt's rows
stay in the gitignored data/ folder).
"""

from __future__ import annotations

import json
import re
import statistics
import sys
from pathlib import Path
from typing import Any

SPIKE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SPIKE_DIR))
from common import DATA, ERAS, REGIONS, g7_vote_need, read_jsonl, spearman  # noqa: E402

ROW = re.compile(r"^\|\s*(\d+)\s*\|.*\|\s*([^|]*?)\s*\|\s*$")
ANSWER = {"[x]": "yes", "[ ]": "no", "y": "yes", "n": "no"}
MIN_VOTES_FOR_RATING = 10

Film = dict[str, Any]


def pct(k: int, n: int) -> str:
    return f"{k}/{n} ({k / n:.1%})" if n else "0/0"


def quantiles(vals: list[float]) -> dict[str, float] | None:
    if len(vals) < 4:
        return None
    q = statistics.quantiles(vals, n=4)
    return {"n": len(vals), "p25": q[0], "median": q[1], "p75": q[2]}


def main() -> None:
    films = {m["id"]: m for m in read_jsonl(DATA / "signals.jsonl")}
    corpus_e = set(json.loads((DATA / "gate_members_e.json").read_text("utf-8")))
    star = {int(k): v for k, v in json.loads((DATA / "star_power.json").read_text("utf-8")).items()}
    trakt = {r["id"]: r for r in read_jsonl(DATA / "trakt.jsonl")}
    rows: list[Film] = []
    for i, t in trakt.items():
        m = films[i]
        rows.append(
            m
            | {
                "in_random_sample": t["in_random_sample"],
                "found": t["found"],
                "t_rating": t.get("rating"),
                "t_votes": t.get("votes") or 0,
                "t_watchers": t.get("watchers") or 0,
                "t_plays": t.get("plays") or 0,
                "t_lists": t.get("lists") or 0,
                "e": i in corpus_e,
                "star": star.get(i, 0),
                "critic": m["mc"] if m["mc"] is not None else m["rt"],
            }
        )
    sample = [r for r in rows if r["in_random_sample"]]

    # 1. Coverage.
    def cover(group: list[Film]) -> dict[str, str]:
        return {
            "found": pct(sum(1 for r in group if r["found"]), len(group)),
            "votes_ge_10": pct(sum(1 for r in group if r["t_votes"] >= 10), len(group)),
            "votes_ge_50": pct(sum(1 for r in group if r["t_votes"] >= 50), len(group)),
            "watchers_ge_100": pct(sum(1 for r in group if r["t_watchers"] >= 100), len(group)),
        }

    coverage: dict[str, Any] = {"all": cover(sample)}
    coverage["by_era"] = {e: cover([r for r in sample if r["era"] == e]) for e in ERAS}
    coverage["by_region"] = {g: cover([r for r in sample if g in r["regions"]]) for g in REGIONS}
    coverage["g7_kept"] = cover([r for r in sample if r["g7"]])
    coverage["g7_excluded"] = cover([r for r in sample if not r["g7"]])
    coverage["e_kept"] = cover([r for r in sample if r["e"]])
    coverage["e_excluded"] = cover([r for r in sample if not r["e"]])

    # 2. Spearman against session-1 signals (random sample, both present).
    others: dict[str, Any] = {
        "tmdb_quality_wr": lambda r: r["wr"],
        "tmdb_votes": lambda r: r["vote_count"],
        "tmdb_popularity": lambda r: r["popularity"],
        "rotten_tomatoes_pct": lambda r: r["rt"],
        "metacritic": lambda r: r["mc"],
        "wikipedia_languages": lambda r: r["wiki_langs"] or None,
        "enwiki_views_2026_11": lambda r: r["views"] or None,
        "box_office_usd": lambda r: (
            r["wd_box"] if r["wd_box"] is not None else (r["revenue"] or None)
        ),
    }
    trakt_sigs: dict[str, Any] = {
        "trakt_rating": lambda r: (
            r["t_rating"] if r["t_votes"] >= MIN_VOTES_FOR_RATING and r["t_rating"] else None
        ),
        "trakt_votes": lambda r: r["t_votes"] if r["found"] else None,
        "trakt_watchers": lambda r: r["t_watchers"] if r["found"] else None,
    }
    corr: dict[str, dict[str, Any]] = {}
    for tn, tf in trakt_sigs.items():
        corr[tn] = {}
        for on, of in {**others, **{k: v for k, v in trakt_sigs.items() if k != tn}}.items():
            pairs = [(tf(r), of(r)) for r in sample]
            pairs = [(a, b) for a, b in pairs if a is not None and b is not None]
            corr[tn][on] = {
                "rho": round(spearman([a for a, _ in pairs], [b for _, b in pairs]), 2)
                if len(pairs) >= 30
                else None,
                "n": len(pairs),
            }

    # 3. The owner's answers (rated films, in-sample).
    answers: dict[int, str] = {}
    for line in (SPIKE_DIR / "rating_sheet.md").read_text("utf-8").split("\n"):
        if m := ROW.match(line):
            answers[int(m.group(1))] = ANSWER.get(m.group(2).strip().lower(), "blank")
    by_id = {r["id"]: r for r in rows}
    rated: list[Film] = []
    for k in json.loads((SPIKE_DIR / "rating_key.json").read_text("utf-8")):
        if k["id"] in by_id and answers[k["n"]] in ("yes", "no"):
            rated.append(by_id[k["id"]] | {"yes": 1 if answers[k["n"]] == "yes" else 0})
    separation_sigs = {
        **{
            "tmdb_votes": others["tmdb_votes"],
            "tmdb_quality_wr": others["tmdb_quality_wr"],
            "tmdb_popularity": others["tmdb_popularity"],
            "enwiki_views_2026_11": lambda r: r["views"] or 0,
            "wikipedia_languages": lambda r: r["wiki_langs"] or 0,
            "critic_mc_else_rt": lambda r: r["critic"],
            "star_power": lambda r: r["star"],
        },
        **trakt_sigs,
    }

    def separation(group: list[Film]) -> dict[str, Any]:
        out = {}
        for name, f in separation_sigs.items():
            pairs = [(f(r), r["yes"]) for r in group if f(r) is not None]
            out[name] = {
                "rho_with_yes": round(spearman([a for a, _ in pairs], [b for _, b in pairs]), 2)
                if len(pairs) >= 20
                else None,
                "n": len(pairs),
            }
        return out

    watched = sorted(r["t_watchers"] for r in rated)
    t1, t2 = watched[len(watched) // 3], watched[2 * len(watched) // 3]

    def yes_share(group: list[Film]) -> str:
        return pct(sum(r["yes"] for r in group), len(group))

    ratings = {
        "rated_rows": len(rated),
        "found_on_trakt": pct(sum(1 for r in rated if r["found"]), len(rated)),
        "separation_all": separation(rated),
        "separation_old_gt_25_years": separation([r for r in rated if r["age"] > 25]),
        "yes_by_trakt_watchers_tercile": {
            f"low (< {t1})": yes_share([r for r in rated if r["t_watchers"] < t1]),
            f"mid ({t1}-{t2 - 1})": yes_share([r for r in rated if t1 <= r["t_watchers"] < t2]),
            f"high (>= {t2})": yes_share([r for r in rated if r["t_watchers"] >= t2]),
        },
        "note": "in-sample (the ratings shaped the candidates); 0 counts for a film Trakt lacks",
    }

    # 4. E's additions vs G7's boundary films (random sample).
    boundary = [
        r
        for r in sample
        if r["g7"] and g7_vote_need(r["age"]) <= r["vote_count"] < 2 * g7_vote_need(r["age"])
    ]
    added = [r for r in sample if r["e"] and not r["g7"]]
    excluded = [r for r in sample if not r["e"]]
    watchers = {
        "g7_boundary_films": quantiles([r["t_watchers"] for r in boundary]),
        "e_additions": quantiles([r["t_watchers"] for r in added]),
        "excluded_by_e": quantiles([r["t_watchers"] for r in excluded]),
        "all_g7_kept": quantiles([r["t_watchers"] for r in sample if r["g7"]]),
    }

    stats_path = SPIKE_DIR / "trakt_stats.json"
    stats = json.loads(stats_path.read_text("utf-8")) if stats_path.exists() else "fetch running"
    with_imdb = sum(
        1 for d in read_jsonl(DATA / "tmdb_details.jsonl") if "error" not in d and d.get("imdb_id")
    )
    report = {
        "fetch": stats,
        "sample_frame": f"usable films with an IMDb ID in TMDB: {pct(with_imdb, len(films))}",
        "random_sample": len(sample),
        "coverage": coverage,
        "spearman_random_sample": corr,
        "spearman_note": f"trakt_rating only with >= {MIN_VOTES_FOR_RATING} Trakt votes; "
        "rho shown when n >= 30",
        "owner_answers": ratings,
        "trakt_watchers_quantiles": watchers,
    }
    (SPIKE_DIR / "trakt_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps({k: report[k] for k in ("random_sample", "coverage")}, indent=1)[:3000])
    print(json.dumps(report["owner_answers"], indent=1))
    print(json.dumps(report["trakt_watchers_quantiles"], indent=1))


if __name__ == "__main__":
    main()
