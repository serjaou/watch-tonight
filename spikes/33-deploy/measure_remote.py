"""Run feat-029's 10 queries against a live HTTP/HTTPS API URL (cold + warm measurements).

Does NOT store movie pitches, overviews, or raw TMDB text in the output JSON, so the aggregate
report can be safely committed (docs/conventions.md).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import platform
import sys
import time
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

# Reuse the exact 10 queries from scripts/measure_e2e.py without importing testcontainers.
QUERIES: list[tuple[str, dict[str, Any]]] = [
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
        {"text": "An exciting sci-fi or adventure film, no spiders", "country": "BO", "providers": [8]},
    ),
    (
        "q06_es_light_short",
        {
            "text": "Algo ligero y entrañable de menos de 100 minutos, sin violencia",
            "country": "ES",
            "providers": [8, 337],
        },
    ),
    (
        "q07_es_misterio",
        {
            "text": "Un misterio atrapante y algo oscuro pero sin terror ni gore",
            "country": "ES",
            "providers": [8, 337],
        },
    ),
    (
        "q08_fr_slow_drama",
        {
            "text": "Un film calme, poétique et réfléchi, sans scènes choquantes",
            "country": "ES",
            "providers": [8, 337],
        },
    ),
    (
        "q09_ja_cozy",
        {
            "text": "今夜は怖くない、心温まる映画が見たいです。2時間以内でお願いします。",
            "country": "ES",
            "providers": [8, 337],
        },
    ),
    (
        "q10_en_ui_constraints",
        {
            "text": "A clever mystery or drama that keeps me hooked",
            "country": "US",
            "providers": [8, 337],
            "max_runtime": 120,
            "max_intensity": 3,
            "avoid": ["gore", "horror_scares"],
        },
    ),
]


def percentile(values: Sequence[float], p: float) -> float:
    ordered = sorted(values)
    return ordered[max(0, math.ceil(p / 100 * len(ordered)) - 1)]


def summarize_ms(values: Sequence[float]) -> dict[str, float]:
    return {
        "n": len(values),
        "p50_ms": round(percentile(values, 50), 2),
        "p95_ms": round(percentile(values, 95), 2),
        "min_ms": round(min(values), 2),
        "max_ms": round(max(values), 2),
    }


def _safe_headers(headers: httpx.Headers) -> dict[str, str]:
    keep = ("server", "cf-ray", "x-cloud-trace-context", "content-type", "content-length")
    return {k: headers[k] for k in keep if k in headers}


async def _post_search(client: httpx.AsyncClient, query_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    t0 = time.perf_counter()
    resp = await client.post("/search", json=payload)
    elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
    try:
        body: dict[str, Any] = resp.json()
    except Exception:
        body = {"raw_error": resp.text[:300]}
    trace = body.get("trace", {}) if isinstance(body, dict) else {}
    return {
        "query_id": query_id,
        "status": resp.status_code,
        "state": body.get("state") if isinstance(body, dict) else None,
        "results_count": len(body.get("results", [])) if isinstance(body, dict) else 0,
        "http_ms": elapsed_ms,
        "timings_ms": trace.get("timings_ms", {}),
        "tokens": trace.get("tokens", {}),
        "cost_usd": trace.get("cost_usd", 0.0),
        "retries": trace.get("retries", {}),
        "headers": _safe_headers(resp.headers),
    }


async def run(args: argparse.Namespace) -> dict[str, Any]:
    report: dict[str, Any] = {
        "measured_at": datetime.now(UTC).isoformat(),
        "label": args.label,
        "base_url": args.url.rstrip("/"),
        "client_platform": platform.platform(),
    }
    headers: dict[str, str] = {}
    if args.spike_token:
        headers["X-Spike-Token"] = args.spike_token

    async with httpx.AsyncClient(base_url=args.url.rstrip("/"), timeout=120.0) as client:
        if args.cold_probe == "openapi":
            t0 = time.perf_counter()
            r = await client.get("/openapi.json")
            report["cold_start_openapi"] = {
                "status": r.status_code,
                "http_ms": round((time.perf_counter() - t0) * 1000, 2),
                "headers": _safe_headers(r.headers),
            }
        elif args.cold_probe == "search":
            qid, payload = QUERIES[0]
            report["cold_start_search"] = await _post_search(client, f"cold_{qid}", payload)

        if args.spike_token:
            r = await client.get("/_spike/stats", headers=headers)
            if r.status_code == 200:
                report["stats_before"] = r.json()

        if not args.skip_warm:
            rows: list[dict[str, Any]] = []
            http_ms: list[float] = []
            stages: dict[str, list[float]] = {}
            total_in = 0
            total_out = 0
            total_cost = 0.0
            for qid, payload in QUERIES:
                row = await _post_search(client, qid, payload)
                rows.append(row)
                http_ms.append(float(row["http_ms"]))
                for k, v in row["timings_ms"].items():
                    stages.setdefault(k, []).append(float(v))
                toks = row["tokens"]
                total_in += int(toks.get("input", 0))
                total_out += int(toks.get("output", 0))
                total_cost += float(row.get("cost_usd", 0.0))

            report["warm"] = {
                "queries_run": len(rows),
                "http_ms": summarize_ms(http_ms),
                "stages_ms": {k: summarize_ms(v) for k, v in stages.items()},
                "tokens": {"total_input": total_in, "total_output": total_out},
                "cost_usd_total": round(total_cost, 6),
                "per_query": rows,
            }

        if args.spike_token:
            r = await client.get("/_spike/stats", headers=headers)
            if r.status_code == 200:
                report["stats_after"] = r.json()

        if args.bench_threads and args.spike_token:
            r = await client.post(
                "/_spike/bench-threads",
                params={"threads": args.bench_threads, "rounds": 3},
                headers=headers,
            )
            report["bench_threads"] = r.json() if r.status_code == 200 else {"status": r.status_code}

    return report


def main() -> None:
    parser = argparse.ArgumentParser(description="Measure deployed watch-tonight API.")
    parser.add_argument("--url", required=True, help="Base URL of the API.")
    parser.add_argument("--label", required=True, help="Human label for the target host/config.")
    parser.add_argument(
        "--cold-probe",
        choices=["none", "openapi", "search"],
        default="search",
        help="First request to record as cold start.",
    )
    parser.add_argument("--skip-warm", action="store_true", help="Only run the cold probe.")
    parser.add_argument("--spike-token", default="", help="Optional X-Spike-Token header.")
    parser.add_argument(
        "--bench-threads",
        default="",
        help="Optional comma-separated thread counts to run via /_spike/bench-threads.",
    )
    parser.add_argument("--out", type=Path, help="Optional JSON output path.")
    args = parser.parse_args()
    report = asyncio.run(run(args))
    text = json.dumps(report, indent=2)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
