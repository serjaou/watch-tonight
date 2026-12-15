"""feat-026 spike Q1-Q3: English Wikipedia page views for one month, from the dump. THROWAWAY.

Source: https://dumps.wikimedia.org/other/pageview_complete/monthly/ ("All Analytics datasets
are available under the Creative Commons CC0 dedication", readme read 2026-12-15). The per-article
API would need one call per film at 200 requests a minute (Wikimedia APIs rate limits, read
2026-12-15), about 3 hours for our films, so the month's dump (user agents only, 3.86 GB) is
downloaded once and filtered locally instead.

  download: fetch the month's dump to data/ (resumable with an HTTP Range request);
  parse:    stream-decompress it, keep en.wikipedia rows whose title is an enwiki title from
            data/wikidata.json, and sum the month's views per title over access methods.

Only the exact article title is counted: views of redirects to it are missed (an undercount).

Run: uv run --no-project --python 3.13 python spikes/26-quality-signals/pageviews.py download
     uv run --no-project --python 3.13 python spikes/26-quality-signals/pageviews.py parse
Writes data/pageviews-<month>-user.bz2, data/pageviews_<month>.json (both gitignored) and
pageviews_stats_<month>.json.
"""

from __future__ import annotations

import bz2
import json
import sys
import time
import urllib.request
from datetime import UTC, datetime
from pathlib import Path

SPIKE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SPIKE_DIR))
from common import DATA  # noqa: E402

MONTH = "202611"
URL = (
    "https://dumps.wikimedia.org/other/pageview_complete/monthly/"
    f"{MONTH[:4]}/{MONTH[:4]}-{MONTH[4:]}/pageviews-{MONTH}-user.bz2"
)
UA = "watch-tonight-spike/0.2 (non-commercial portfolio project; python-urllib)"
DUMP = DATA / f"pageviews-{MONTH}-user.bz2"


def download() -> None:
    have = DUMP.stat().st_size if DUMP.exists() else 0
    headers = {"User-Agent": UA}
    if have:
        headers["Range"] = f"bytes={have}-"
    t0 = time.perf_counter()
    req = urllib.request.Request(URL, headers=headers)
    with urllib.request.urlopen(req, timeout=120) as r, DUMP.open("ab") as f:
        total = have + int(r.headers.get("Content-Length", 0))
        got, last = have, 0.0
        while chunk := r.read(1 << 20):
            f.write(chunk)
            got += len(chunk)
            if time.perf_counter() - last > 60:
                last = time.perf_counter()
                rate = (got - have) / (last - t0) / 1e6
                print(f"  {got / 1e9:.2f}/{total / 1e9:.2f} GB, {rate:.1f} MB/s", flush=True)
    print(f"done: {DUMP.stat().st_size} bytes in {time.perf_counter() - t0:.0f}s", flush=True)


def parse() -> None:
    wd = json.loads((DATA / "wikidata.json").read_text("utf-8"))
    wanted = {v["enwiki"].replace(" ", "_") for v in wd.values() if v.get("enwiki")}
    views: dict[str, int] = {}
    t0 = time.perf_counter()
    lines = en_rows = bad = 0
    with bz2.open(DUMP, "rt", encoding="utf-8", errors="replace") as f:
        for line in f:
            lines += 1
            if not line.startswith("en.wikipedia "):
                continue
            en_rows += 1
            parts = line.rstrip("\n").split(" ")
            if parts[1] not in wanted:
                continue
            try:
                n = int(parts[-2])  # monthly total; the last column holds the daily counts
            except ValueError:
                bad += 1
                continue
            views[parts[1]] = views.get(parts[1], 0) + n
    (DATA / f"pageviews_{MONTH}.json").write_text(json.dumps(views), encoding="utf-8")
    stats = {
        "month": MONTH,
        "source": URL,
        "parsed_at": datetime.now(UTC).isoformat(),
        "dump_bytes": DUMP.stat().st_size,
        "dump_lines": lines,
        "en_wikipedia_rows": en_rows,
        "unparsed_rows": bad,
        "enwiki_titles_wanted": len(wanted),
        "titles_with_views": len(views),
        "seconds": round(time.perf_counter() - t0, 1),
    }
    (SPIKE_DIR / f"pageviews_stats_{MONTH}.json").write_text(json.dumps(stats, indent=2), "utf-8")
    print(json.dumps(stats, indent=2))


if __name__ == "__main__":
    {"download": download, "parse": parse}[sys.argv[1]]()
