"""feat-021 evidence: run enrichment (or the whole daily job), timed, and report on the profiles.

    uv run python scripts/enrichment_report.py --daily --max-cost 0.04   # local daily job
    uv run python scripts/enrichment_report.py --run --allow-remote --max-cost 2.50  # cloud
    uv run python scripts/enrichment_report.py [--allow-remote]          # the report only

With `--run` it runs enrichment alone; with `--daily` the whole daily job (admission, the
refresh, then enrichment; local database only), as the Cloud Run Job does. Either way it
records each LLM call's time, the OpenAI client's own retries (`429` or `5xx`), each
embedding call, the process's peak memory and the run records. The report adds storage,
the spread of the `p1` profiles' values, and 10 random profiles in a separate file
(docs/specs/21-enrich-embed.md, Evidence). It never prints the URI or a key. Writes
`.harness/enrichment_report_<local|cloud>.json` and `.harness/enrichment_profiles_<...>.txt`
(both gitignored: the summaries are derived from TMDB data).
"""

import argparse
import asyncio
import json
import logging
import math
import random
import statistics
import sys
import time
from collections import Counter
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from watch_tonight.application.admit_films import AdmitFilms
from watch_tonight.application.daily_ingest import DailyRuns, daily_ingest
from watch_tonight.application.enrich_films import EnrichFilms, EnrichmentRun
from watch_tonight.application.refresh_availability import RefreshAvailability
from watch_tonight.domain.enrichment import ENRICHMENT_KIND, Versions
from watch_tonight.domain.ports import GeneratedProfile
from watch_tonight.domain.profiling import PROFILE_PROMPT_VERSION, ProfileInput
from watch_tonight.infra.embedder import FastEmbedEmbedder
from watch_tonight.infra.llm import PydanticAIMovieProfiler, create_openai_movie_profiler
from watch_tonight.infra.mongodb import (
    MOVIES,
    Document,
    MongoCatalogue,
    connect,
    document_to_run,
    ensure_ingestion_runs,
)
from watch_tonight.infra.settings import Settings, is_local_mongodb
from watch_tonight.infra.tmdb import TmdbClient
from watch_tonight.infra.wikidata import WikidataClient
from watch_tonight.jobs.common import summary
from watch_tonight.jobs.enrich_films import HTTP_RETRIES, missing_openai_key, missing_price

REPO_ROOT: Final = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.admission_report import memory_mib, sample_memory  # noqa: E402

M0_STORAGE_MIB: Final = 512
SEED: Final = 21


class RetryCounter(logging.Handler):
    """Counts the OpenAI client's own retries. Each one logs "Retrying request in … seconds"
    at INFO. Before it, at DEBUG: "Retrying due to status code N", or "Retrying as header
    `x-should-retry` is set to `true`" (OpenAI's own signal, with no code); a timeout or a
    lost connection logs neither. So the buckets add up to at most `retries`."""

    def __init__(self) -> None:
        super().__init__(level=logging.DEBUG)
        self.retries = 0
        self.by_status: Counter[str] = Counter()

    def emit(self, record: logging.LogRecord) -> None:
        message = record.getMessage()
        if message.startswith("Retrying request"):
            self.retries += 1
        elif message.startswith("Retrying due to status code"):
            self.by_status[message.rsplit(" ", 1)[-1]] += 1
        elif message.startswith("Retrying as header `x-should-retry`"):
            self.by_status["x-should-retry"] += 1


def os_peak_mib() -> float | None:
    """The process's peak memory as the operating system counts it (not a sample)."""
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        class Counters(ctypes.Structure):
            _fields_ = [
                ("cb", wintypes.DWORD),
                ("PageFaultCount", wintypes.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t),
                ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t),
                ("PeakPagefileUsage", ctypes.c_size_t),
            ]

        counters = Counters()
        counters.cb = ctypes.sizeof(counters)
        # Declared types: by default ctypes passes an int as 32 bits, which truncates the
        # 64-bit process handle (like a missing [MarshalAs] in C# P/Invoke).
        current_process = ctypes.windll.kernel32.GetCurrentProcess
        current_process.restype = wintypes.HANDLE
        memory_info = ctypes.windll.psapi.GetProcessMemoryInfo
        memory_info.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD]
        memory_info.restype = wintypes.BOOL
        if not memory_info(current_process(), ctypes.byref(counters), counters.cb):
            return None
        return round(counters.PeakWorkingSetSize / 2**20, 1)
    import resource

    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss  # KiB on Linux, bytes on macOS
    return round(peak / (2**20 if sys.platform == "darwin" else 2**10), 1)


class TimedProfiler:
    """The real profiler, with the time of each call (success or failure)."""

    def __init__(self, profiler: PydanticAIMovieProfiler) -> None:
        self.profiler = profiler
        self.seconds: list[float] = []

    async def profile(self, movie_input: ProfileInput) -> GeneratedProfile:
        start = time.perf_counter()
        try:
            return await self.profiler.profile(movie_input)
        finally:
            self.seconds.append(time.perf_counter() - start)


class TimedEmbedder:
    """The real embedder, with the time and size of each call."""

    def __init__(self, embedder: FastEmbedEmbedder) -> None:
        self.embedder = embedder
        self.calls: list[tuple[int, float]] = []

    @property
    def model_name(self) -> str:
        return self.embedder.model_name

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        start = time.perf_counter()
        vectors = self.embedder.embed_documents(texts)
        self.calls.append((len(texts), time.perf_counter() - start))
        return vectors


def percentile(values: Sequence[float], share: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, round(share * (len(ordered) - 1)))]


def now() -> datetime:
    return datetime.now(UTC)


async def run(settings: Settings, args: argparse.Namespace) -> dict[str, Any]:
    retries = RetryCounter()
    client_log = logging.getLogger("openai._base_client")
    client_log.setLevel(logging.DEBUG)  # the status code of a retry is logged at DEBUG
    client_log.addHandler(retries)
    client_log.propagate = False
    logging.getLogger("watch_tonight.application.enrich_films").setLevel(logging.INFO)

    peak = [memory_mib()]
    stop = asyncio.Event()
    sampler = asyncio.create_task(sample_memory(peak, stop))
    client = connect(settings.mongodb_uri.get_secret_value())
    profiler = create_openai_movie_profiler(
        settings.model_copy(update={"llm_http_max_retries": HTTP_RETRIES})
    )
    timed = TimedProfiler(profiler)
    embedder: TimedEmbedder | None = None
    started = time.perf_counter()
    try:
        database = client[settings.mongodb_database]
        await ensure_ingestion_runs(database)
        catalogue = MongoCatalogue(database)

        async def enrich() -> EnrichmentRun:
            nonlocal embedder
            loaded = time.perf_counter()
            embedder = TimedEmbedder(
                FastEmbedEmbedder(settings.embedding_cache_dir, threads=settings.embedding_threads)
            )
            print(
                f"Embedding model loaded in {time.perf_counter() - loaded:.1f} s", file=sys.stderr
            )
            versions = Versions(
                prompt_version=profiler.prompt_version,
                model=profiler.model_name,
                embedding_model=embedder.model_name,
            )
            return await EnrichFilms(
                timed,
                embedder,
                catalogue,
                catalogue,
                versions=versions,
                clock=now,
                max_cost_usd=args.max_cost,
                limit=args.limit,
                concurrency=args.concurrency,
            ).run()

        daily: DailyRuns | None = None
        if args.daily:
            assert settings.tmdb_api_key is not None
            async with (
                TmdbClient(settings.tmdb_api_key.get_secret_value()) as tmdb,
                WikidataClient() as wikidata,
            ):
                daily = await daily_ingest(
                    AdmitFilms(tmdb, wikidata, catalogue, catalogue, clock=now),
                    RefreshAvailability(tmdb, catalogue, catalogue, clock=now),
                    enrich,
                )
            enrichment = daily.enrichment
        else:
            enrichment = await enrich()
    finally:
        total = round(time.perf_counter() - started, 1)
        stop.set()
        await sampler
        await profiler.aclose()
        await client.close()

    out: dict[str, Any] = {
        "mode": "daily job" if args.daily else "enrichment",
        "options": {
            "max_cost_usd": args.max_cost,
            "limit": args.limit,
            "concurrency": args.concurrency,
        },
        "total_seconds": total,
        "peak_memory_mib_sampled_every_5_s": peak[0],
        "peak_memory_mib_os": os_peak_mib(),
        "openai_client_retries": retries.retries,
        "openai_client_retries_by_status": dict(retries.by_status),
    }
    if daily is not None:
        out["daily"] = {
            "completed": daily.completed,
            "errors": [daily.admission_error, daily.refresh_error, daily.enrichment_error],
            "runs": [
                json.loads(summary(r))
                for r in (daily.admission, daily.refresh, daily.enrichment)
                if r is not None
            ],
        }
    if enrichment is not None:
        out["enrichment_run"] = json.loads(summary(enrichment))
        run_seconds = (enrichment.finished_at or enrichment.started_at) - enrichment.started_at
        done = enrichment.counts.profiled + enrichment.counts.errors
        if run_seconds.total_seconds() > 0:
            out["films_per_second"] = round(done / run_seconds.total_seconds(), 2)
        if done:
            out["cost_per_film_usd"] = round(enrichment.counts.cost_usd / done, 8)
    if timed.seconds:
        out["llm_call_seconds"] = {
            "calls": len(timed.seconds),
            "p50": round(statistics.median(timed.seconds), 3),
            "p95": round(percentile(timed.seconds, 0.95), 3),
            "max": round(max(timed.seconds), 3),
        }
    if embedder is not None and embedder.calls:
        texts = sum(n for n, _ in embedder.calls)
        seconds = sum(s for _, s in embedder.calls)
        out["embedding"] = {
            "calls": len(embedder.calls),
            "texts": texts,
            "seconds": round(seconds, 1),
            "texts_per_second": round(texts / seconds, 1) if seconds else None,
        }
    return out


async def report(settings: Settings) -> tuple[dict[str, Any], list[str]]:
    client = connect(settings.mongodb_uri.get_secret_value(), operation_timeout_ms=60_000)
    try:
        database = client[settings.mongodb_database]
        movies = database[MOVIES]
        projection = {"title": 1, "year": 1, "profile": 1, "prompt_version": 1, "model": 1}
        films: list[Document] = await movies.find({}, projection=projection).to_list()
        with_vector = await movies.count_documents({"embedding.0": {"$exists": True}})
        models = await movies.distinct("embedding_model")
        latest = await database["ingestion_runs"].find_one(
            {"kind": ENRICHMENT_KIND}, sort=[("started_at", -1)]
        )
        coll: Document = await database.command({"collStats": MOVIES})
        db: Document = await database.command({"dbStats": 1})
    finally:
        await client.close()

    p1 = [f for f in films if f.get("prompt_version") == PROFILE_PROMPT_VERSION]
    profiles: list[Document] = [f["profile"] for f in p1]

    def spread(field: str) -> dict[str, int]:
        return dict(Counter(str(p[field]) for p in profiles).most_common())

    def spread_many(field: str) -> dict[str, int]:
        return dict(Counter(v for p in profiles for v in p[field]).most_common())

    data_mib = db.get("dataSize", 0) / 2**20
    index_mib = db.get("indexSize", 0) / 2**20
    corpus: dict[str, Any] = {
        "stored": len(films),
        "with_profile": sum("profile" in f for f in films),
        "with_vector": with_vector,
        "profiles_by_prompt_version": dict(
            Counter(str(f.get("prompt_version")) for f in films).most_common()
        ),
        "embedding_models": models,
        "latest_enrichment_run": json.loads(summary(document_to_run(latest))) if latest else None,
        "storage": {
            "movies_count": coll.get("count"),
            "movies_size_mib": round(coll.get("size", 0) / 2**20, 1),
            "movies_avg_document_bytes": coll.get("avgObjSize"),
            "movies_storage_mib": round(coll.get("storageSize", 0) / 2**20, 1),
            "database_data_mib": round(data_mib, 1),
            "database_index_mib": round(index_mib, 1),
            "share_of_m0_512_mb": f"{(data_mib + index_mib) / M0_STORAGE_MIB:.1%}",
        },
        "p1_profile_spread": {
            "films": len(profiles),
            "viewing_effort": spread("viewing_effort"),
            "intensity": spread("intensity"),
            "pacing": spread("pacing"),
            "ending_feel": spread("ending_feel"),
            "humor_style": spread("humor_style"),
            "tone": spread_many("tone"),
            "content_warnings": spread_many("content_warnings"),
            "with_no_content_warning": sum(not p["content_warnings"] for p in profiles),
        },
    }
    sample_lines: list[str] = []
    for film in random.Random(SEED).sample(p1, min(10, len(p1))):
        p = film["profile"]
        sample_lines += [
            f"{film['_id']} {film.get('title')} ({film.get('year')})",
            f"  tone {', '.join(p['tone'])} | pacing {p['pacing']} | intensity {p['intensity']}",
            f"  effort {p['viewing_effort']} | ending {p['ending_feel']}",
            f"  humor {p['humor_style']}",
            f"  warnings: {', '.join(p['content_warnings']) or 'none'} | themes: "
            f"{', '.join(p['themes'])}",
            f"  {p['summary']}",
            "",
        ]
    return corpus, sample_lines


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0] if __doc__ else None)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--run", action="store_true", help="run enrichment first, timed")
    mode.add_argument("--daily", action="store_true", help="run the daily job first, timed")
    parser.add_argument("--allow-remote", action="store_true", help="allow the cloud database")
    parser.add_argument("--max-cost", type=float, default=0.10)
    parser.add_argument("--limit", type=int)
    parser.add_argument("--concurrency", type=int, default=8)
    args = parser.parse_args(argv)
    if not math.isfinite(args.max_cost) or args.max_cost < 0:
        parser.error("--max-cost must be a number, 0 or more")
    if args.concurrency < 1 or (args.limit is not None and args.limit < 1):
        parser.error("--concurrency and --limit must be 1 or more")

    settings = Settings()
    local = is_local_mongodb(settings.mongodb_uri.get_secret_value())
    if not local and not args.allow_remote:
        print("Refusing: the database isn't on this machine (--allow-remote).", file=sys.stderr)
        return 2
    if args.daily and not local:
        print("Refusing: --daily runs on the local database only.", file=sys.stderr)
        return 2
    if (args.run or args.daily) and missing_openai_key(settings):
        print("Refusing: OPENAI_API_KEY is not set.", file=sys.stderr)
        return 2
    if (args.run or args.daily) and (reason := missing_price(settings)) is not None:
        print(f"Refusing: {reason}", file=sys.stderr)
        return 2
    if args.daily and settings.tmdb_api_key is None:
        print("Refusing: TMDB_API_KEY is not set.", file=sys.stderr)
        return 2
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")

    target = "local" if local else "cloud"
    out: dict[str, Any] = {"checked_at": now().isoformat(), "database": target}
    if args.run or args.daily:
        out["run"] = asyncio.run(run(settings, args))
    out["corpus"], sample = asyncio.run(report(settings))
    report_path = Path(f".harness/enrichment_report_{target}.json")
    sample_path = Path(f".harness/enrichment_profiles_{target}.txt")
    report_path.parent.mkdir(exist_ok=True)
    report_path.write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")
    sample_path.write_text("\n".join(sample), encoding="utf-8")
    print(json.dumps(out, indent=2, ensure_ascii=False))
    print(f"Wrote {report_path} and {sample_path}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
