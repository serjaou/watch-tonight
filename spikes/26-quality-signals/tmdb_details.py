"""feat-026 spike Q2/Q5/Q7: one TMDB details call per usable film. THROWAWAY.

GET /movie/{id}?append_to_response=credits,keywords,release_dates (one call per film), reduced
to the fields the product would store (docs/architecture.md section 5) plus budget and revenue:
  - Q2/Q3: budget and revenue (box office) coverage and distinctness;
  - Q4: the admission data checks (runtime > 0, at least one genre);
  - Q5: realistic document sizes; Q7: directors, main cast and keywords.
Resumable: appends to data/tmdb_details.jsonl and skips IDs already there (a partial last line
from a stopped run is cut first). Each appended call takes about 1.2 s (about 87 KB with
credits), so throughput is set by the number of workers, not by TMDB's rate limit.

Run: uv run --no-project --python 3.13 python spikes/26-quality-signals/tmdb_details.py
       [--workers N]   (default 8; the 2026-12-15 run was restarted with 24)
Writes data/tmdb_details.jsonl (gitignored: TMDB data) and tmdb_details_stats.json (committed;
"this_run" figures cover the last run only).
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SPIKE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SPIKE_DIR))
sys.path.insert(0, str(SPIKE_DIR.parent / "16-recommendation"))

from common import DATA, load_usable, read_jsonl  # noqa: E402
from tmdb import Tmdb  # noqa: E402

OUT = DATA / "tmdb_details.jsonl"
CHUNK = 2_000


def cert(release_dates: dict[str, Any], country: str) -> str:
    """First non-empty, non-NR certification in that country (spike 16 followups.py)."""
    for r in release_dates.get("results", []):
        if r.get("iso_3166_1") == country:
            for d in r.get("release_dates", []):
                c = (d.get("certification") or "").strip()
                if c and c.upper() != "NR":
                    return c
    return ""


def reduce(movie_id: int, b: dict[str, Any]) -> dict[str, Any]:
    if "_http_error" in b:
        return {"id": movie_id, "error": b["_http_error"]}
    crew = b.get("credits", {}).get("crew", [])
    cast = sorted(b.get("credits", {}).get("cast", []), key=lambda c: c.get("order", 999))
    return {
        "id": movie_id,
        "imdb_id": b.get("imdb_id"),
        "title": b.get("title"),
        "original_title": b.get("original_title"),
        "original_language": b.get("original_language"),
        "release_date": b.get("release_date"),
        "status": b.get("status"),
        "runtime": b.get("runtime") or 0,
        "genres": [g["name"] for g in b.get("genres", [])],
        "budget": b.get("budget") or 0,
        "revenue": b.get("revenue") or 0,
        "vote_average": b.get("vote_average"),
        "vote_count": b.get("vote_count"),
        "popularity": b.get("popularity"),
        "origin_country": b.get("origin_country", []),
        "collection_id": (b.get("belongs_to_collection") or {}).get("id"),
        "tagline": b.get("tagline") or "",
        "overview": b.get("overview") or "",
        "poster_path": b.get("poster_path"),
        "directors": [c["name"] for c in crew if c.get("job") == "Director"],
        "cast": [c["name"] for c in cast[:5]],
        "keywords": [k["name"] for k in b.get("keywords", {}).get("keywords", [])],
        "cert_us": cert(b.get("release_dates", {}), "US"),
        "cert_es": cert(b.get("release_dates", {}), "ES"),
    }


def cut_partial_line(path: Path) -> None:
    if path.exists() and path.stat().st_size:
        raw = path.read_bytes()
        if not raw.endswith(b"\n"):
            path.write_bytes(raw[: raw.rfind(b"\n") + 1])
            print("cut a partial last line from a stopped run", flush=True)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=8)
    args = ap.parse_args()
    ids = [m["id"] for m in load_usable()]
    cut_partial_line(OUT)
    done = {r["id"] for r in read_jsonl(OUT) if "error" not in r} if OUT.exists() else set()
    todo = [i for i in ids if i not in done]
    print(f"{len(ids)} usable films, {len(done)} done, {len(todo)} to fetch", flush=True)
    api = Tmdb()
    started = datetime.now(UTC)
    t0 = time.perf_counter()
    with (
        OUT.open("a", encoding="utf-8") as f,
        ThreadPoolExecutor(max_workers=args.workers) as pool,
    ):
        for start in range(0, len(todo), CHUNK):
            chunk = todo[start : start + CHUNK]
            bundles = pool.map(
                lambda i: api.get(
                    f"/movie/{i}", {"append_to_response": "credits,keywords,release_dates"}
                ),
                chunk,
            )
            for i, b in zip(chunk, bundles, strict=True):
                f.write(json.dumps(reduce(i, b), ensure_ascii=False) + "\n")
            f.flush()
            el = time.perf_counter() - t0
            print(
                f"  {start + len(chunk)}/{len(todo)} in {el:.0f}s ({api.calls / el:.1f}/s)",
                flush=True,
            )
    rows = read_jsonl(OUT)
    stats = {
        "started_at": started.isoformat(),
        "finished_at": datetime.now(UTC).isoformat(),
        "usable_films": len(ids),
        "workers_this_run": args.workers,
        "rows": len(rows),
        "distinct_ids_ok": len({r["id"] for r in rows if "error" not in r}),
        "ids_with_errors_only": len(
            {r["id"] for r in rows if "error" in r} - {r["id"] for r in rows if "error" not in r}
        ),
        "tmdb_calls_this_run": api.calls,
        "tmdb_status_this_run": api.status,
        "seconds_this_run": round(time.perf_counter() - t0, 1),
    }
    (SPIKE_DIR / "tmdb_details_stats.json").write_text(json.dumps(stats, indent=2), "utf-8")
    print(json.dumps(stats, indent=2))


if __name__ == "__main__":
    main()
