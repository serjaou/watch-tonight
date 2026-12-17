"""feat-026 spike Q1-Q3: Trakt ratings and watcher counts on a sample. THROWAWAY.

Trakt's standard limit is "500 calls every 5 minutes" per Client ID and IP (rate-limit docs,
read 2026-12-15), so one call per film for all 51,414 films would take ~8.6 h. Instead: a random
sample of 2,000 usable films with an IMDb ID (seed 26), plus the 115 films the owner rated in
question 4. Two calls per film, looked up by IMDb ID:
  GET /movies/{imdb}?extended=full  -> rating, votes
  GET /movies/{imdb}/stats          -> watchers, plays, collectors, lists, favorited
Paced at one call per 0.62 s (~484 per 5 minutes). Resumable. The Client ID comes from .env
(TRAKT_CLIENT_ID), never printed. Trakt's policy allows combining its ratings into our own
score but "Caching does not permit building a reusable copy of Trakt's catalog", so the rows
stay in the gitignored data/ folder and only aggregates are committed.

Run: uv run --no-project --python 3.13 python spikes/26-quality-signals/trakt.py
Writes data/trakt.jsonl (gitignored) and trakt_stats.json.
"""

from __future__ import annotations

import json
import random
import sys
import time
import urllib.error
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SPIKE_DIR = Path(__file__).resolve().parent
REPO = SPIKE_DIR.parents[1]
sys.path.insert(0, str(SPIKE_DIR))
from common import DATA, read_jsonl  # noqa: E402

OUT = DATA / "trakt.jsonl"
SAMPLE = 2_000
PACE_S = 0.62
STATS_KEYS = ("watchers", "plays", "collectors", "lists", "favorited")


def client_id() -> str:
    for line in (REPO / ".env").read_text("utf-8-sig").splitlines():
        if line.startswith("TRAKT_CLIENT_ID="):
            return line.split("=", 1)[1].strip().strip("'\"")
    raise SystemExit("TRAKT_CLIENT_ID not set in .env")


class Trakt:
    def __init__(self) -> None:
        self.headers = {
            "Content-Type": "application/json",
            "trakt-api-version": "2",
            "trakt-api-key": client_id(),
            "User-Agent": "watch-tonight-spike/0.2 (non-commercial portfolio project)",
        }
        self.status: dict[str, int] = {}
        self.last = 0.0

    def get(self, path: str) -> dict[str, Any] | None:
        for attempt in range(5):
            wait = PACE_S - (time.perf_counter() - self.last)
            if wait > 0:
                time.sleep(wait)
            self.last = time.perf_counter()
            req = urllib.request.Request("https://api.trakt.tv" + path, headers=self.headers)
            try:
                with urllib.request.urlopen(req, timeout=30) as r:
                    self.status[str(r.status)] = self.status.get(str(r.status), 0) + 1
                    return json.loads(r.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                self.status[str(exc.code)] = self.status.get(str(exc.code), 0) + 1
                if exc.code == 404:
                    return None
                if exc.code == 429 or exc.code >= 500:
                    time.sleep(float(exc.headers.get("Retry-After", "10")) * (attempt + 1))
                    continue
                return None
            except (urllib.error.URLError, TimeoutError):
                time.sleep(5 * (attempt + 1))
        return None


def main() -> None:
    films = read_jsonl(DATA / "signals.jsonl")
    imdb = {
        r["id"]: r["imdb_id"]
        for r in read_jsonl(DATA / "tmdb_details.jsonl")
        if "error" not in r and r.get("imdb_id")
    }
    with_imdb = sorted(m["id"] for m in films if m["id"] in imdb)
    sample = set(random.Random(26).sample(with_imdb, SAMPLE))
    rated = {k["id"] for k in json.loads((SPIKE_DIR / "rating_key.json").read_text("utf-8"))}
    wanted = sorted(sample | {i for i in rated if i in imdb})
    done = {r["id"] for r in read_jsonl(OUT)} if OUT.exists() else set()
    todo = [i for i in wanted if i not in done]
    print(f"{len(wanted)} films ({len(sample)} random + rated), {len(todo)} to fetch", flush=True)
    api = Trakt()
    started = datetime.now(UTC)
    t0 = time.perf_counter()
    with OUT.open("a", encoding="utf-8") as f:
        for n, i in enumerate(todo, 1):
            movie = api.get(f"/movies/{imdb[i]}?extended=full")
            stats = api.get(f"/movies/{imdb[i]}/stats") if movie else None
            row: dict[str, Any] = {
                "id": i,
                "in_random_sample": i in sample,
                "rated": i in rated,
                "found": movie is not None,
            }
            if movie:
                row |= {"rating": movie.get("rating"), "votes": movie.get("votes")}
                row |= {k: (stats or {}).get(k) for k in STATS_KEYS}
            f.write(json.dumps(row) + "\n")
            f.flush()
            if n % 200 == 0:
                print(f"  {n}/{len(todo)} in {time.perf_counter() - t0:.0f}s", flush=True)
    rows = read_jsonl(OUT)
    stats_out = {
        "started_at": started.isoformat(),
        "finished_at": datetime.now(UTC).isoformat(),
        "films_wanted": len(wanted),
        "random_sample": SAMPLE,
        "rated_films_with_imdb": len(rated & set(imdb)),
        "rows": len(rows),
        "found": sum(1 for r in rows if r["found"]),
        "http_status_this_run": api.status,
        "seconds_this_run": round(time.perf_counter() - t0, 1),
    }
    (SPIKE_DIR / "trakt_stats.json").write_text(json.dumps(stats_out, indent=2), "utf-8")
    print(json.dumps(stats_out, indent=2))


if __name__ == "__main__":
    main()
