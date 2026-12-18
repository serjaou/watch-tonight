"""Call /_spike/stats and /_spike/bench-threads using the gitignored token file (never prints token)."""

from __future__ import annotations

import json
import sys
from datetime import UTC, datetime
from pathlib import Path

import httpx


def main() -> None:
    if len(sys.argv) < 3:
        raise SystemExit("Usage: run_spike_probe.py <base_url> <out_json> [threads]")
    base_url = sys.argv[1].rstrip("/")
    out_path = Path(sys.argv[2])
    threads = sys.argv[3] if len(sys.argv) > 3 else "default,1,2,4"
    token = Path("spikes/33-deploy/data/spike_token.txt").read_text(encoding="utf-8").strip()
    headers = {"X-Spike-Token": token}

    with httpx.Client(base_url=base_url, timeout=180.0) as client:
        stats_before = client.get("/_spike/stats", headers=headers)
        stats_before.raise_for_status()
        bench = client.post(
            "/_spike/bench-threads",
            params={"threads": threads, "rounds": 3},
            headers=headers,
        )
        bench.raise_for_status()
        stats_after = client.get("/_spike/stats", headers=headers)
        stats_after.raise_for_status()

    report = {
        "measured_at": datetime.now(UTC).isoformat(),
        "base_url": base_url,
        "stats_before": stats_before.json(),
        "bench_threads": bench.json(),
        "stats_after": stats_after.json(),
    }
    text = json.dumps(report, indent=2)
    out_path.write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
