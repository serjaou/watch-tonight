"""feat-026 spike Q5: how fast do the Wikidata signals change? THROWAWAY.

Compares spike 16's pull (spikes/16-recommendation/data/wikidata_signals.json, written
2026-11-16, keyed by IMDb ID, films with >= 20 TMDB votes) with this spike's pull
(data/wikidata.json, 2026-12-15, keyed by TMDB ID), joined through the IMDb ID in
data/tmdb_details.jsonl. For each signal: the share of films whose value changed.
Caveat: the two queries differ (IMDb P345 vs TMDB P4947 as the key), so a film whose items
differ between the two keys can show a change that is not an edit; this over-counts edits.

Run: uv run --no-project --python 3.13 python spikes/26-quality-signals/refresh.py
Writes refresh_report.json.
"""

from __future__ import annotations

import json
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SPIKE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SPIKE_DIR))
from common import DATA, SPIKE16_DATA, read_jsonl  # noqa: E402


def main() -> None:
    old_path = SPIKE16_DATA / "wikidata_signals.json"
    new_path = DATA / "wikidata.json"
    old: dict[str, Any] = json.loads(old_path.read_text("utf-8"))
    new: dict[str, Any] = json.loads(new_path.read_text("utf-8"))
    imdb = {
        r["id"]: r["imdb_id"]
        for r in read_jsonl(DATA / "tmdb_details.jsonl")
        if "error" not in r and r.get("imdb_id")
    }
    pairs = []
    for tmdb_id, n in new.items():
        i = imdb.get(int(tmdb_id))
        if i and i in old and n["items"]:
            pairs.append((old[i], n))
    changed = {"rotten_tomatoes_values": 0, "metacritic_values": 0, "awards_count": 0,
               "nominations_count": 0, "any": 0}  # fmt: skip
    gained = {"rotten_tomatoes": 0, "metacritic": 0}
    for o, n in pairs:
        rt_old, rt_new = set(o["rt"]), {v for v, _ in n["rt"]}
        mc_old, mc_new = set(o["mc"]), set(n["mc"])
        flags = {
            "rotten_tomatoes_values": rt_old != rt_new,
            "metacritic_values": mc_old != mc_new,
            "awards_count": o["awards"] != n["awards"],
            "nominations_count": o["noms"] != n["noms"],
        }
        for k, v in flags.items():
            changed[k] += v
        changed["any"] += any(flags.values())
        gained["rotten_tomatoes"] += not rt_old and bool(rt_new)
        gained["metacritic"] += not mc_old and bool(mc_new)
    t_old = datetime.fromtimestamp(old_path.stat().st_mtime, UTC)
    t_new = datetime.fromtimestamp(new_path.stat().st_mtime, UTC)
    days = (t_new - t_old).total_seconds() / 86400
    n = len(pairs)
    out = {
        "old_file_written": t_old.isoformat(),
        "new_file_written": t_new.isoformat(),
        "days_between": round(days, 1),
        "films_compared": n,
        "changed": {k: f"{v}/{n} ({v / n:.2%})" for k, v in changed.items()},
        "gained_a_score": {k: f"{v}/{n} ({v / n:.2%})" for k, v in gained.items()},
    }
    (SPIKE_DIR / "refresh_report.json").write_text(json.dumps(out, indent=2), encoding="utf-8")
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
