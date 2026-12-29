"""feat-028's measurements: what the real embedder costs on this machine (spec 28, Evidence).

    uv run poe db-up && uv run poe seed     # local Atlas with spike 16's 300 films, real vectors
    uv run poe measure-embedder             # a minute or two; prints a JSON report

1. Cold start: 5 fresh processes with the model already downloaded, each timing
   `import fastembed`, the model load, and the first embedding.
2. First-ever download: one fresh process with an empty, temporary cache folder.
3. Warm, in process: `embed_query` p50/p95 over 200 calls (and the bare model call, to show
   what the worker thread adds); then the bare call with ONNX Runtime's default thread pool
   and with 2, 4 and 6 threads, in 3 rounds of 20 calls per setting, the order rotated each
   round so no setting always runs first.
4. End to end: the catalogue's film count and embedding models, then `serve-atlas` started
   as a real server process: its startup time, its memory after warm-up, the first
   request, then 100 `POST /search` calls (the trace's `embed` stage and the full HTTP time
   seen from this process), its memory after them, and the top 5 titles for 3 moods. The
   LLM is part 1's fake, so the HTTP time has no LLM call in it.

Memory is the server process's working set (Windows `tasklist`) or RSS (`ps` elsewhere), in
MiB: a bare process, not a container. Only the standard library, httpx and the project are
used.
"""

import argparse
import asyncio
import csv
import json
import math
import os
import platform
import queue
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Sequence
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path
from typing import Any, Final

import httpx

COLD_RUNS: Final = 5
WARM_CALLS: Final = 200
HTTP_CALLS: Final = 100
THREAD_ROUNDS: Final = 3
THREAD_CALLS_PER_ROUND: Final = 20
PORT: Final = 8765
STARTUP_TIMEOUT_S: Final = 120
# Mood descriptions in the style step 2's LLM writes `semantic_description` (made up here).
MOODS: Final[list[str]] = [
    "A light, funny romantic comedy about two people who fall for each other, with a warm, "
    "happy ending.",
    "A tense, gritty crime thriller about a detective chasing a killer through a rainy city.",
    "A cozy, gentle animated adventure for the whole family, sweet and uplifting.",
    "A slow, thoughtful drama about grief and family that ends on a bittersweet note.",
    "A scary horror film where a group is trapped somewhere isolated as dread builds.",
    "An epic, exciting science fiction adventure across space with big battles.",
    "A whimsical, quirky comedy with absurd humor and an oddball hero.",
    "A dark, demanding war film about the cost of violence.",
    "An uplifting sports drama about an underdog team that never gives up.",
    "A weird, mind-bending mystery that keeps you guessing until the end.",
]


def percentile(values: Sequence[float], p: float) -> float:
    """Nearest-rank percentile."""
    ordered = sorted(values)
    return ordered[max(0, math.ceil(p / 100 * len(ordered)) - 1)]


def summary_ms(seconds: Sequence[float]) -> dict[str, float]:
    ms = [s * 1000 for s in seconds]
    return {
        "n": len(ms),
        "p50_ms": round(percentile(ms, 50), 2),
        "p95_ms": round(percentile(ms, 95), 2),
        "min_ms": round(min(ms), 2),
        "max_ms": round(max(ms), 2),
    }


def cpu_name() -> str:
    """The CPU's marketing name (`platform.processor()` only gives family and model)."""
    commands = {
        "win32": ["powershell", "-NoProfile", "-Command", "(Get-CimInstance Win32_Processor).Name"],
        "darwin": ["sysctl", "-n", "machdep.cpu.brand_string"],
    }
    if sys.platform in commands:
        out = subprocess.run(commands[sys.platform], capture_output=True, text=True, check=False)
        return out.stdout.strip() or platform.processor()
    for line in Path("/proc/cpuinfo").read_text(encoding="utf-8").split("\n"):
        if line.startswith("model name"):
            return line.split(":", 1)[1].strip()
    return platform.processor()


def memory_mib(pid: int) -> float:
    """Working set (Windows) or resident set (macOS, Linux) of a process, in MiB."""
    if sys.platform == "win32":
        out = subprocess.run(
            ["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"],
            capture_output=True, text=True, check=True,
        ).stdout  # fmt: skip
        # "python.exe","1234","Console","1","312,456 K" (separators depend on the locale)
        kilobytes = int(re.sub(r"\D", "", next(csv.reader([out.strip()]))[4]))
    else:
        out = subprocess.run(
            ["ps", "-o", "rss=", "-p", str(pid)], capture_output=True, text=True, check=True
        ).stdout
        kilobytes = int(out.strip())
    return round(kilobytes / 1024, 1)


def folder_bytes(path: Path) -> int:
    """Bytes on disk: Hugging Face's cache links snapshot files to blobs, so links are skipped
    (counting them counted the model three times)."""
    files = [f for f in path.rglob("*") if f.is_file() and not f.is_symlink()]
    return sum(f.stat().st_size for f in files)


# --- 1 and 2: fresh processes ---------------------------------------------------------------


def cold_worker(cache_dir: str) -> None:
    """Runs in a fresh process: time `import fastembed`, the model load and the first
    embedding (the calls `FastEmbedEmbedder.__init__` makes)."""
    from watch_tonight.infra.embedder import MODEL_NAME  # light: fastembed loads lazily

    started = time.perf_counter()
    from fastembed import TextEmbedding

    imported = time.perf_counter()
    model = TextEmbedding(MODEL_NAME, cache_dir=cache_dir)
    loaded = time.perf_counter()
    list(model.embed(["A first sentence, embedded once."]))
    embedded = time.perf_counter()
    print(json.dumps({
        "import_fastembed_s": round(imported - started, 3),
        "load_s": round(loaded - imported, 3),
        "first_embed_s": round(embedded - loaded, 3),
    }))  # fmt: skip


def fresh_process(cache_dir: Path) -> dict[str, float]:
    started = time.perf_counter()
    out = subprocess.run(
        [sys.executable, __file__, "--cold-worker", str(cache_dir)],
        capture_output=True, text=True, check=True,
    ).stdout  # fmt: skip
    timings: dict[str, float] = json.loads(out.strip().splitlines()[-1])
    timings["process_total_s"] = round(time.perf_counter() - started, 3)
    return timings


def measure_cold(cache_dir: Path) -> dict[str, Any]:
    runs = [fresh_process(cache_dir) for _ in range(COLD_RUNS)]
    medians = {key: round(sorted(run[key] for run in runs)[len(runs) // 2], 3) for key in runs[0]}
    return {"runs": runs, "median": medians}


def measure_download() -> dict[str, Any]:
    empty = Path(tempfile.mkdtemp(prefix="fastembed-download-"))
    try:
        timings = fresh_process(empty)
        size = folder_bytes(empty)
        return {
            **timings,
            "downloaded_mb": round(size / 1000**2, 1),
            "downloaded_mib": round(size / 1024**2, 1),
        }
    finally:
        shutil.rmtree(empty, ignore_errors=True)


# --- 3: warm, in process --------------------------------------------------------------------


def measure_warm(cache_dir: Path) -> dict[str, Any]:
    from watch_tonight.infra.embedder import FastEmbedEmbedder

    embedder = FastEmbedEmbedder(cache_dir)

    async def through_port() -> list[float]:
        durations: list[float] = []
        for i in range(WARM_CALLS):
            started = time.perf_counter()
            await embedder.embed_query(MOODS[i % len(MOODS)])
            durations.append(time.perf_counter() - started)
        return durations

    port = asyncio.run(through_port())
    bare: list[float] = []
    for i in range(WARM_CALLS):
        started = time.perf_counter()
        embedder.embed_documents([MOODS[i % len(MOODS)]])
        bare.append(time.perf_counter() - started)
    return {"embed_query": summary_ms(port), "bare_model_call": summary_ms(bare)}


def measure_threads(cache_dir: Path) -> dict[str, Any]:
    """The bare model call with ONNX Runtime's default thread pool and with fixed sizes. The
    adapter keeps the default; this shows how much the setting matters on this CPU."""
    from fastembed import TextEmbedding

    from watch_tonight.infra.embedder import MODEL_NAME

    settings: list[int | None] = [None, 2, 4, 6]
    models = {t: TextEmbedding(MODEL_NAME, cache_dir=str(cache_dir), threads=t) for t in settings}
    for model in models.values():  # warm-up
        for mood in MOODS[:5]:
            list(model.embed([mood]))
    durations: dict[int | None, list[float]] = {t: [] for t in settings}
    for round_ in range(THREAD_ROUNDS):
        order = settings[round_:] + settings[:round_]  # rotate, so no setting is always first
        for threads in order:
            for i in range(THREAD_CALLS_PER_ROUND):
                started = time.perf_counter()
                list(models[threads].embed([MOODS[i % len(MOODS)]]))
                durations[threads].append(time.perf_counter() - started)
    return {f"threads={t or 'default'}": summary_ms(durations[t]) for t in settings}


# --- 4: end to end ----------------------------------------------------------------------------


def start_server() -> tuple[subprocess.Popen[str], int, float]:
    """Start `serve-atlas`; return it, the server's own PID and its startup time.

    On Windows the venv's python.exe is a launcher that starts the real interpreter as a
    child, so the PID is read from uvicorn's "Started server process [PID]" line.
    """
    started = time.perf_counter()
    server = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "--factory", "scripts.serve_atlas:create",
         # Without --no-use-colors, uvicorn wraps the PID in ANSI colour codes on Windows.
         "--port", str(PORT), "--no-access-log", "--no-use-colors"],
        stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, encoding="utf-8",
    )  # fmt: skip
    lines: queue.Queue[str] = queue.Queue()

    def drain() -> None:  # keep reading, or a full pipe would block the server
        assert server.stderr is not None
        for line in server.stderr:
            lines.put(line)

    threading.Thread(target=drain, daemon=True).start()
    pid: int | None = None
    deadline = time.monotonic() + STARTUP_TIMEOUT_S
    while time.monotonic() < deadline:
        try:
            line = lines.get(timeout=1)
        except queue.Empty:
            if server.poll() is not None:
                break
            continue
        if match := re.search(r"Started server process \[(\d+)\]", line):
            pid = int(match.group(1))
        if "Application startup complete" in line and pid is not None:
            return server, pid, time.perf_counter() - started
        if "startup failed" in line.lower() or "Error" in line:
            print(line, end="", file=sys.stderr)
    server.kill()
    raise SystemExit("serve-atlas did not start; is local Atlas up and seeded?")


def search(client: httpx.Client, mood: str) -> tuple[float, dict[str, Any]]:
    body = {"text": mood, "country": "ES", "providers": [8, 119, 337, 149, 1899, 1773, 63, 350]}
    started = time.perf_counter()
    response = client.post("/search", json=body)
    elapsed = time.perf_counter() - started
    response.raise_for_status()
    payload: dict[str, Any] = response.json()
    return elapsed, payload


async def catalogue_contents(mongodb_uri: str, database: str) -> dict[str, Any]:
    """What the end-to-end numbers ran on: the searchable (embedded) film count and the stored
    embedding models. Films admitted without a profile (feat-035) aren't searchable."""
    from watch_tonight.infra.mongodb import MOVIES, MongoCatalogue, connect

    client = connect(mongodb_uri)
    try:
        films = await client[database][MOVIES].count_documents({"embedding.0": {"$exists": True}})
        models = await MongoCatalogue(client[database]).embedding_models()
        return {"films": films, "embedding_models": sorted(str(m) for m in models)}
    finally:
        await client.close()


def measure_end_to_end(mongodb_uri: str, database: str) -> dict[str, Any]:
    catalogue = asyncio.run(catalogue_contents(mongodb_uri, database))
    server, pid, startup_s = start_server()
    try:
        after_warm_up = memory_mib(pid)
        with httpx.Client(base_url=f"http://127.0.0.1:{PORT}", timeout=30) as client:
            first_s, first = search(client, MOODS[0])
            http: list[float] = []
            embed: list[float] = []
            top5: dict[str, list[str]] = {}
            for i in range(HTTP_CALLS):
                mood = MOODS[i % len(MOODS)]
                elapsed, payload = search(client, mood)
                http.append(elapsed)
                embed.append(payload["trace"]["timings_ms"]["embed"] / 1000)
                if i < 3:
                    top5[mood] = [f"{r['title']} ({r['year']})" for r in payload["results"]]
        return {
            "catalogue": catalogue,
            "startup_s": round(startup_s, 2),
            "memory_mib_after_warm_up": after_warm_up,
            "first_request": {
                "http_ms": round(first_s * 1000, 2),
                "embed_stage_ms": first["trace"]["timings_ms"]["embed"],
            },
            "trace_embed_stage": summary_ms(embed),
            "http_total": summary_ms(http),
            "memory_mib_after_requests": memory_mib(pid),
            "top5_for_3_moods": top5,
        }
    finally:
        server.terminate()
        server.wait(timeout=30)


def main() -> None:
    parser = argparse.ArgumentParser(description="Measure the real embedder (feat-028).")
    parser.add_argument("--cold-worker", metavar="CACHE_DIR", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.cold_worker:
        cold_worker(args.cold_worker)
        return

    from watch_tonight.infra.settings import Settings

    settings = Settings()
    cache_dir = settings.embedding_cache_dir
    report: dict[str, Any] = {
        "measured_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "machine": {
            "platform": platform.platform(),
            "cpu": cpu_name(),
            "processor": platform.processor(),
            "logical_cpus": os.cpu_count(),
            "python": platform.python_version(),
            "fastembed": version("fastembed"),
            "onnxruntime": version("onnxruntime"),
        },
        "cold_start_cached_model": measure_cold(cache_dir),
        "first_ever_download": measure_download(),
        "warm_in_process": measure_warm(cache_dir),
        "onnx_threads_bare_call": measure_threads(cache_dir),
        "end_to_end_serve_atlas": measure_end_to_end(
            settings.mongodb_uri.get_secret_value(), settings.mongodb_database
        ),
    }
    # As UTF-8 bytes: film titles aren't all ASCII, and Windows consoles default to cp1252.
    sys.stdout.buffer.write(json.dumps(report, indent=2, ensure_ascii=False).encode() + b"\n")


if __name__ == "__main__":
    main()
