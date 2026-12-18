"""Optional throwaway ASGI wrapper for feat-033 host measurements.

Wraps `scripts.serve_atlas:create` without modifying `POST /search` or any file in `src/`.
Adds two measurement endpoints gated behind `SPIKE_METRICS_TOKEN` (if set, requires matching
`X-Spike-Token` header; if unset, returns 404 for the benchmark endpoint to avoid public abuse):
  - GET /_spike/stats: container platform, CPU count, cgroup limits, /proc/self/status RSS/HWM,
    and startup duration measured in this process.
  - POST /_spike/bench-threads: runs ONNX Runtime thread sweep in-process (CPU-bound, sequential).
"""

from __future__ import annotations

import os
import platform
import time
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Header, HTTPException

from scripts.serve_atlas import create as create_base_app

_PROCESS_START = time.perf_counter()
_READY_MS: float | None = None


def _read_text_or_none(path: str) -> str | None:
    p = Path(path)
    try:
        return p.read_text(encoding="utf-8").strip()
    except OSError:
        return None


def _proc_memory_mib() -> dict[str, float]:
    out: dict[str, float] = {}
    text = _read_text_or_none("/proc/self/status")
    if not text:
        return out
    for line in text.splitlines():
        for key in ("VmRSS", "VmHWM", "VmSize", "Threads"):
            if line.startswith(f"{key}:"):
                parts = line.split()
                if key == "Threads":
                    out[key] = float(int(parts[1]))
                else:
                    out[key] = round(int(parts[1]) / 1024, 2)
    return out


def _cgroup_info() -> dict[str, Any]:
    return {
        "cgroup_v2_cpu_max": _read_text_or_none("/sys/fs/cgroup/cpu.max"),
        "cgroup_v2_memory_max": _read_text_or_none("/sys/fs/cgroup/memory.max"),
        "cgroup_v2_memory_current": _read_text_or_none("/sys/fs/cgroup/memory.current"),
        "cgroup_v2_memory_peak": _read_text_or_none("/sys/fs/cgroup/memory.peak"),
    }


def _check_token(x_spike_token: str | None) -> None:
    expected = os.environ.get("SPIKE_METRICS_TOKEN", "")
    if not expected:
        raise HTTPException(status_code=404, detail="SPIKE_METRICS_TOKEN not configured")
    if x_spike_token != expected:
        raise HTTPException(status_code=403, detail="Forbidden")


def create() -> FastAPI:
    global _READY_MS
    t0 = time.perf_counter()
    app = create_base_app()
    _READY_MS = round((time.perf_counter() - t0) * 1000, 2)

    @app.get("/_spike/stats")
    async def spike_stats(x_spike_token: str | None = Header(default=None)) -> dict[str, Any]:
        _check_token(x_spike_token)
        return {
            "platform": platform.platform(),
            "machine": platform.machine(),
            "python": platform.python_version(),
            "cpu_count": os.cpu_count(),
            "factory_init_ms": _READY_MS,
            "uptime_s": round(time.perf_counter() - _PROCESS_START, 2),
            "memory": _proc_memory_mib(),
            "cgroup": _cgroup_info(),
            "model_cache_exists": Path(".cache/fastembed").exists(),
        }

    @app.post("/_spike/bench-threads")
    async def spike_bench_threads(
        threads: str = "default,1,2,4",
        rounds: int = 3,
        x_spike_token: str | None = Header(default=None),
    ) -> dict[str, Any]:
        _check_token(x_spike_token)
        import sys

        here = str(Path(__file__).resolve().parent)
        if here not in sys.path:
            sys.path.insert(0, here)
        from bench_threads import bench  # type: ignore[import-not-found]

        parsed: list[int | None] = [
            None if item.strip() == "default" else int(item.strip())
            for item in threads.split(",")
            if item.strip()
        ]
        return bench(parsed, rounds=rounds, cache_dir=".cache/fastembed")

    return app
