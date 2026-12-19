"""Measure warm latency/cost (30 searches) and post-idle cold start on the deployed HTTPS API.

    WATCH_TONIGHT_API_URL=https://... uv run poe measure-deployed
    WATCH_TONIGHT_API_URL=https://... uv run poe measure-deployed --cold-start

Reuses feat-029's 10 diverse queries across `--rounds` (default 3 → 30 warm searches, ~$0.02).
Does NOT write movie titles, overviews, or pitches to stdout or output JSON, so aggregate
measurements can be safely recorded in handoffs (docs/conventions.md).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import platform
import sys
import time
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final, cast

import httpx

QUERIES: Final[list[tuple[str, dict[str, Any]]]] = [
    (
        "q01_en_light_romcom",
        {
            "text": (
                "I feel tired and want something light and funny, maybe a rom-com, not too dramatic"
            ),
            "country": "ES",
            "providers": [8, 337],
        },
    ),
    (
        "q02_en_tense_no_gore",
        {
            "text": "A tense thriller or heist movie under 2 hours, no gore please",
            "country": "ES",
            "providers": [8, 337],
        },
    ),
    (
        "q03_en_kids_night",
        {
            "text": "Movie night with my kids, something cozy and uplifting under 95 minutes",
            "country": "ES",
            "providers": [8, 337],
        },
    ),
    (
        "q04_en_vague",
        {"text": "Anything good for tonight", "country": "US", "providers": [8, 337]},
    ),
    (
        "q05_en_unmapped",
        {
            "text": "An exciting adventure or mystery movie, no spiders please",
            "country": "BO",
            "providers": [8],
        },
    ),
    (
        "q06_en_classic_slow",
        {
            "text": "A quiet, thoughtful classic film from before 1995 with strong drama",
            "country": "US",
            "providers": [8, 337],
        },
    ),
    (
        "q07_es_family",
        {
            "text": "Una película cálida y divertida para ver en familia, nada de miedo",
            "country": "ES",
            "providers": [8, 337],
        },
    ),
    (
        "q08_es_thriller",
        {
            "text": "Un thriller oscuro e intenso, menos de dos horas, sin gore",
            "country": "ES",
            "providers": [8],
        },
    ),
    (
        "q09_ja_heartwarming",
        {
            "text": "今夜は心温まる優しい映画が見たいです。怖くないものをお願いします。",
            "country": "ES",
            "providers": [8, 337],
        },
    ),
    (
        "q10_en_ui_constraints",
        {
            "text": "A smart sci-fi or mystery that makes me think",
            "country": "US",
            "providers": [8, 337],
            "max_runtime": 130,
            "max_intensity": 3,
            "avoid": ["gore", "horror_scares"],
        },
    ),
]


def percentile(values: Sequence[float], pct: float) -> float:
    """Nearest-rank percentile matching feat-029 and feat-033 reports."""
    ordered = sorted(values)
    index = max(0, min(len(ordered) - 1, math.ceil((pct / 100.0) * len(ordered)) - 1))
    return round(ordered[index], 2)


def summarize_samples(values: Sequence[float]) -> dict[str, float]:
    return {
        "p50_ms": percentile(values, 50),
        "p95_ms": percentile(values, 95),
        "min_ms": round(min(values), 2),
        "max_ms": round(max(values), 2),
        "mean_ms": round(sum(values) / len(values), 2),
    }


async def run_one(client: httpx.AsyncClient, name: str, payload: dict[str, Any]) -> dict[str, Any]:
    started = time.perf_counter()
    resp = await client.post("/search", json=payload)
    http_ms = round((time.perf_counter() - started) * 1000.0, 2)
    body: dict[str, Any] = {}
    try:
        parsed = resp.json()
        if isinstance(parsed, dict):
            body = cast(dict[str, Any], parsed)
    except ValueError:
        pass
    trace: dict[str, Any] = body.get("trace", {}) if isinstance(body.get("trace"), dict) else {}
    return {
        "name": name,
        "status_code": resp.status_code,
        "http_ms": http_ms,
        "state": body.get("state"),
        "result_count": len(body.get("results", [])),
        "timings_ms": trace.get("timings_ms", {}),
        "tokens": trace.get("tokens", {}),
        "cost_usd": float(trace.get("cost_usd", 0.0)),
        "retries": trace.get("retries", {}),
    }


async def run_benchmark(base_url: str, *, rounds: int, cold_start: bool) -> dict[str, Any]:
    async with httpx.AsyncClient(base_url=base_url, timeout=90.0) as client:
        if cold_start:
            name, payload = QUERIES[0]
            result = await run_one(client, name, payload)
            return {
                "mode": "cold_start",
                "measured_at": datetime.now(UTC).isoformat(),
                "machine": f"{platform.system()} {platform.machine()}",
                "url": base_url,
                "result": result,
            }

        # Warm the container first via $0 GET /health so warm runs exclude scale-from-zero boot.
        health_start = time.perf_counter()
        health = await client.get("/health")
        health_ms = round((time.perf_counter() - health_start) * 1000.0, 2)
        if health.status_code != 200:
            raise RuntimeError(f"GET /health failed before benchmark: HTTP {health.status_code}")

        rows: list[dict[str, Any]] = []
        for round_idx in range(1, rounds + 1):
            for name, payload in QUERIES:
                row = await run_one(client, f"r{round_idx}_{name}", payload)
                rows.append(row)
                print(
                    f"  [{len(rows):2d}/{rounds * len(QUERIES)}] {row['name']}: "
                    f"HTTP {row['status_code']} {row['state']} {row['http_ms']:.0f} ms "
                    f"(${row['cost_usd']:.6f})",
                    file=sys.stderr,
                )

    stage_names = ("understand", "embed", "retrieve", "freshness", "check", "pick_and_pitch")
    stages: dict[str, dict[str, float]] = {}
    for stage in stage_names:
        vals = [float(r["timings_ms"][stage]) for r in rows if stage in r["timings_ms"]]
        if vals:
            stages[stage] = summarize_samples(vals)

    total_cost = round(sum(float(r["cost_usd"]) for r in rows), 6)
    total_in = sum(int(r["tokens"].get("input", 0)) for r in rows)
    total_out = sum(int(r["tokens"].get("output", 0)) for r in rows)
    total_retries = 0
    for r in rows:
        retries = r.get("retries")
        if isinstance(retries, dict):
            for count in cast(dict[str, Any], retries).values():
                if isinstance(count, int):
                    total_retries += count
    states: dict[str, int] = {}
    for r in rows:
        state = str(r["state"])
        states[state] = states.get(state, 0) + 1

    return {
        "mode": "warm",
        "measured_at": datetime.now(UTC).isoformat(),
        "machine": f"{platform.system()} {platform.machine()}",
        "url": base_url,
        "health_warmup_ms": health_ms,
        "query_count": len(rows),
        "rounds": rounds,
        "http_200_count": sum(1 for r in rows if r["status_code"] == 200),
        "states": states,
        "http_latency": summarize_samples([float(r["http_ms"]) for r in rows]),
        "stages": stages,
        "tokens": {
            "input_total": total_in,
            "output_total": total_out,
            "input_mean": round(total_in / len(rows), 2),
            "output_mean": round(total_out / len(rows), 2),
        },
        "cost_usd": {
            "total": total_cost,
            "mean_per_query": round(total_cost / len(rows), 6),
        },
        "retries_total": total_retries,
        "queries": rows,
    }


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Measure latency and cost on the deployed API.")
    parser.add_argument(
        "--url",
        default=os.environ.get("WATCH_TONIGHT_API_URL", "").strip(),
        help="Deployed HTTPS API URL (defaults to WATCH_TONIGHT_API_URL).",
    )
    parser.add_argument(
        "--rounds",
        type=int,
        default=3,
        help="Number of 10-query warm rounds (default: 3 -> 30 searches).",
    )
    parser.add_argument(
        "--cold-start",
        action="store_true",
        help="Run a single POST /search without /health warmup (after >15 min idle).",
    )
    parser.add_argument("--out", type=Path, default=None, help="Optional JSON output path.")
    args = parser.parse_args(argv)

    base_url = str(args.url).rstrip("/")
    if not base_url:
        print("Error: set WATCH_TONIGHT_API_URL or pass --url.", file=sys.stderr)
        return 2
    if not args.cold_start and args.rounds < 1:
        print("Error: --rounds must be at least 1.", file=sys.stderr)
        return 2

    report = asyncio.run(
        run_benchmark(base_url, rounds=args.rounds, cold_start=bool(args.cold_start))
    )
    rendered = json.dumps(report, indent=2)
    if args.out is not None:
        args.out.write_text(rendered + "\n", encoding="utf-8")
    print(rendered)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
