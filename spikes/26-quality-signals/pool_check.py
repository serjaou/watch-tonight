"""feat-026 spike Q7 (step 0, $0): does spike 16's 300-film pool hold matches for each draft
content request? THROWAWAY.

A request can only be tested on the pool if some films in it match. Each draft request in
docs/spikes/26-quality-and-notability-signals.md (question 7) gets a rough exact-field rule
over TMDB genres, keywords, directors and main cast (data/tmdb_details.jsonl), plus Wikidata
critic scores for the first one. The rules only count candidates; they are not the judge.

Run: uv run --no-project --python 3.13 python spikes/26-quality-signals/pool_check.py
Writes pool_check_report.json (counts and up to 5 example titles per request).
"""

from __future__ import annotations

import json
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

SPIKE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SPIKE_DIR))
from common import DATA, SPIKE16_DATA, read_jsonl  # noqa: E402

Film = dict[str, Any]


def kw(f: Film, *words: str) -> bool:
    return any(w in k.lower() for k in f["keywords"] for w in words)


RULES: dict[str, Callable[[Film], bool]] = {
    "an action movie that critics liked": lambda f: "Action" in f["genres"]
    and ((f["rt"] or 0) >= 75 or (f["mc"] or 0) >= 65),
    "a heist movie": lambda f: kw(f, "heist", "robbery"),
    "something based on a true story": lambda f: kw(f, "based on true story", "biography",
                                                    "based on a true story"),
    "a Christopher Nolan film": lambda f: "Christopher Nolan" in f["directors"],
    "a movie with Meryl Streep": lambda f: "Meryl Streep" in f["cast"],
    "a time-travel movie": lambda f: kw(f, "time travel"),
    "a courtroom drama": lambda f: kw(f, "courtroom", "trial", "lawyer"),
    "a Christmas movie for the family": lambda f: kw(f, "christmas") and "Family" in f["genres"],
    "a sports underdog story": lambda f: kw(f, "underdog", "sports", "boxing", "baseball",
                                            "basketball", "football", "soccer"),
    "a horror comedy": lambda f: {"Horror", "Comedy"} <= set(f["genres"])
    or kw(f, "horror comedy", "comedy horror"),
}  # fmt: skip


def main() -> None:
    pool = [m["id"] for m in read_jsonl(SPIKE16_DATA / "pool_b_movies.jsonl")]
    details = {r["id"]: r for r in read_jsonl(DATA / "tmdb_details.jsonl") if "error" not in r}
    signals = {m["id"]: m for m in read_jsonl(DATA / "signals.jsonl")}
    films = []
    for i in pool:
        d = details.get(i)
        if d:
            s = signals.get(i, {})
            films.append(d | {"rt": s.get("rt"), "mc": s.get("mc")})
    out: dict[str, Any] = {"pool": len(pool), "with_details": len(films), "requests": {}}
    for request, rule in RULES.items():
        hits = [f for f in films if rule(f)]
        out["requests"][request] = {
            "matches": len(hits),
            "examples": [f"{f['title']} ({f['release_date'][:4]})" for f in hits[:5]],
        }
    (SPIKE_DIR / "pool_check_report.json").write_text(
        json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    print(json.dumps(out, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
