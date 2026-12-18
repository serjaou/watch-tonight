"""Measure ONNX Runtime / fastembed query embedding latency across thread counts.

Runs inside the target container (or locally) so the measurement matches the host's vCPU count.
Does not touch `src/` or call any external API.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import platform
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from fastembed import TextEmbedding

MODEL_NAME = "BAAI/bge-small-en-v1.5"
SAMPLE_QUERIES = [
    "light funny rom-com not too dramatic cozy evening",
    "tense heist thriller under two hours no gore",
    "family friendly uplifting animated adventure",
    "slow poetic reflective drama calm pacing",
    "exciting sci-fi space exploration mystery",
    "warm nostalgic coming of age comedy",
    "dark psychological mystery gripping suspense no horror",
    "clever courtroom drama sharp dialogue",
    "uplifting sports underdog story inspiring",
    "witty british period romance gentle humor",
]


def _percentile(values: Sequence[float], p: float) -> float:
    ordered = sorted(values)
    return ordered[max(0, math.ceil(p / 100 * len(ordered)) - 1)]


def _proc_memory_mib() -> dict[str, float] | None:
    status = Path("/proc/self/status")
    if not status.exists():
        return None
    out: dict[str, float] = {}
    for line in status.read_text(encoding="utf-8").splitlines():
        for key in ("VmRSS", "VmHWM"):
            if line.startswith(f"{key}:"):
                kb = int(line.split()[1])
                out[key] = round(kb / 1024, 2)
    return out


def bench(
    thread_counts: list[int | None],
    rounds: int = 3,
    cache_dir: str = ".cache/fastembed",
) -> dict[str, Any]:
    import gc

    import onnxruntime as ort

    labels = ["default" if t is None else str(t) for t in thread_counts]
    label_to_t = dict(zip(labels, thread_counts, strict=True))
    load_ms: dict[str, list[float]] = {label: [] for label in labels}
    timings: dict[str, list[float]] = {label: [] for label in labels}

    # Rotate order each round and keep only one benchmark model instance at a time (note: when
    # invoked via spike_server alongside the live API's loaded model, total RAM is two models
    # simultaneously and exceeded 512 MiB on Cloud Run — use 1 GiB when probing a live server).
    for r in range(rounds):
        order = labels[r % len(labels) :] + labels[: r % len(labels)]
        for label in order:
            t0 = time.perf_counter()
            model = TextEmbedding(MODEL_NAME, cache_dir=cache_dir, threads=label_to_t[label])
            list(model.embed(["warmup query"]))
            load_ms[label].append((time.perf_counter() - t0) * 1000)
            for q in SAMPLE_QUERIES:
                q0 = time.perf_counter()
                list(model.embed([q]))
                timings[label].append((time.perf_counter() - q0) * 1000)
            del model
            gc.collect()

    results: dict[str, Any] = {}
    for label in labels:
        vals = timings[label]
        results[label] = {
            "n": len(vals),
            "load_plus_warmup_p50_ms": round(_percentile(load_ms[label], 50), 2),
            "p50_ms": round(_percentile(vals, 50), 2),
            "p95_ms": round(_percentile(vals, 95), 2),
            "min_ms": round(min(vals), 2),
            "max_ms": round(max(vals), 2),
        }

    return {
        "platform": platform.platform(),
        "machine": platform.machine(),
        "python": platform.python_version(),
        "onnxruntime": ort.__version__,
        "cpu_count": os.cpu_count(),
        "cache_dir": cache_dir,
        "rounds": rounds,
        "queries_per_round": len(SAMPLE_QUERIES),
        "memory_mib_after_all": _proc_memory_mib(),
        "results": results,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Benchmark ONNX Runtime thread counts.")
    parser.add_argument(
        "--threads",
        default="default,1,2,4",
        help="Comma-separated thread counts (use 'default' for None).",
    )
    parser.add_argument("--rounds", type=int, default=3, help="Number of rotated rounds.")
    parser.add_argument("--cache-dir", default=".cache/fastembed", help="fastembed cache dir.")
    args = parser.parse_args()
    parsed: list[int | None] = [
        None if item.strip() == "default" else int(item.strip())
        for item in args.threads.split(",")
        if item.strip()
    ]
    print(json.dumps(bench(parsed, rounds=args.rounds, cache_dir=args.cache_dir), indent=2))


if __name__ == "__main__":
    main()
