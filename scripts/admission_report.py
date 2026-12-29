"""feat-035 evidence: run the daily job on the local database, timed, and report on the corpus.

    uv run poe db-up && uv run poe seed                 # local Atlas with the 300 seeded films
    uv run python scripts/admission_report.py --run     # admission + refresh, then the report
    uv run python scripts/admission_report.py           # the report only

The report (docs/specs/35-admission.md, Evidence): each step's time and the process's peak
memory (with `--run`), the run records, the films admitted by rule, the admitted films on no
curated service, the provider aliasing table, storage, and spot checks (20 random admitted
films re-fetched from TMDB, 10 random rejected candidates with their reason; with `--run`,
which keeps the crawl in memory). Local database only; it never prints the URI or the key.
TMDB and Wikidata are free. Writes `.harness/admission_report.json` (gitignored).
"""

import argparse
import asyncio
import contextlib
import csv
import json
import os
import random
import re
import subprocess
import sys
import time
from collections import Counter
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from watch_tonight.application.admit_films import AdmitFilms
from watch_tonight.application.daily_ingest import daily_ingest
from watch_tonight.application.refresh_availability import RefreshAvailability
from watch_tonight.domain.admission import (
    ADMISSION_KIND,
    CRITIC_REFRESH_KIND,
    Crawl,
    CrawledFilm,
    CriticSignals,
    FilmDetails,
    bundle_rejection,
    screen,
)
from watch_tonight.domain.availability import REFRESH_KIND
from watch_tonight.domain.providers import PROVIDERS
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

REPORT: Final = Path(".harness/admission_report.json")
ALIAS_MIN_FILMS: Final = 50
SEED: Final = 35


def memory_mib() -> float:
    """This process's working set (Windows) or resident set (macOS, Linux), in MiB."""
    if sys.platform == "win32":
        out = subprocess.run(
            ["tasklist", "/FI", f"PID eq {os.getpid()}", "/FO", "CSV", "/NH"],
            capture_output=True, text=True, check=True,
        ).stdout  # fmt: skip
        kilobytes = int(re.sub(r"\D", "", next(csv.reader([out.strip()]))[4]))
    else:
        out = subprocess.run(
            ["ps", "-o", "rss=", "-p", str(os.getpid())], capture_output=True, text=True, check=True
        ).stdout
        kilobytes = int(out.strip())
    return round(kilobytes / 1024, 1)


class Timed:
    """Wall-clock spans of each kind of call, from the first call's start to the last end."""

    def __init__(self) -> None:
        self.spans: dict[str, list[float]] = {}

    def mark(self, name: str, start: float, end: float) -> None:
        span = self.spans.setdefault(name, [start, end])
        span[0], span[1] = min(span[0], start), max(span[1], end)

    def seconds(self) -> dict[str, float]:
        return {name: round(end - start, 1) for name, (start, end) in self.spans.items()}


class TimedSource:
    """The TMDB adapter, timed; keeps the crawl for the spot check of rejected candidates."""

    def __init__(self, tmdb: TmdbClient, timed: Timed) -> None:
        self.tmdb = tmdb
        self.timed = timed
        self.crawled: list[CrawledFilm] = []

    async def crawl(self, *, until_year: int) -> Crawl:
        start = time.perf_counter()
        crawl = await self.tmdb.crawl(until_year=until_year)
        self.timed.mark("1 crawl", start, time.perf_counter())
        self.crawled = crawl.films
        return crawl

    async def film_details(self, movie_id: int, *, fetched_at: datetime) -> FilmDetails:
        start = time.perf_counter()
        try:
            return await self.tmdb.film_details(movie_id, fetched_at=fetched_at)
        finally:
            self.timed.mark("4-5 bundles", start, time.perf_counter())


class TimedCritics:
    def __init__(self, wikidata: WikidataClient, timed: Timed) -> None:
        self.wikidata = wikidata
        self.timed = timed
        self.seconds = 0.0

    async def critic_signals(self, movie_ids: Sequence[int]) -> dict[int, CriticSignals]:
        start = time.perf_counter()
        try:
            return await self.wikidata.critic_signals(movie_ids)
        finally:
            self.seconds += time.perf_counter() - start


async def sample_memory(peak: list[float], stop: asyncio.Event) -> None:
    while not stop.is_set():
        peak[0] = max(peak[0], await asyncio.to_thread(memory_mib))
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(stop.wait(), timeout=5)


async def run_daily(settings: Settings, key: str) -> dict[str, Any]:
    client = connect(settings.mongodb_uri.get_secret_value())
    timed = Timed()
    peak = [memory_mib()]
    stop = asyncio.Event()
    sampler = asyncio.create_task(sample_memory(peak, stop))
    try:
        database = client[settings.mongodb_database]
        await ensure_ingestion_runs(database)
        catalogue = MongoCatalogue(database)
        async with TmdbClient(key) as tmdb, WikidataClient() as wikidata:
            source, critics = TimedSource(tmdb, timed), TimedCritics(wikidata, timed)

            def now() -> datetime:
                return datetime.now(UTC)

            started = time.perf_counter()
            runs = await daily_ingest(
                AdmitFilms(source, critics, catalogue, catalogue, clock=now),
                RefreshAvailability(tmdb, catalogue, catalogue, clock=now),
            )
            total = round(time.perf_counter() - started, 1)
            rejected = await rejected_sample(source.crawled, catalogue, tmdb)
    finally:
        stop.set()
        await sampler
        await client.close()
    steps = timed.seconds() | {"wikidata (sum of queries)": round(critics.seconds, 1)}
    for run in (runs.admission, runs.refresh):
        if run is not None and run.finished_at is not None:
            steps[f"run record: {run.kind}"] = round(
                (run.finished_at - run.started_at).total_seconds(), 1
            )
    return {
        "completed": runs.completed,
        "errors": [runs.admission_error, runs.refresh_error],
        "total_seconds": total,
        "steps_seconds": steps,
        "peak_memory_mib": peak[0],
        "rejected_sample": rejected,
    }


async def rejected_sample(
    crawled: Sequence[CrawledFilm], catalogue: MongoCatalogue, tmdb: TmdbClient
) -> list[str]:
    """10 random crawled films that weren't stored, with the reason. The screen's reason
    comes from the crawl row; a later one from the bundle, fetched again here."""
    stored = await catalogue.stored_ids()
    year = datetime.now(UTC).year
    out: list[str] = []
    pool = [f for f in crawled if f.id not in stored]
    for film in random.Random(SEED).sample(pool, min(10, len(pool))):
        verdict = screen(film, run_year=year)
        reason = verdict.rejected_for
        if reason is None:
            details = await tmdb.film_details(film.id, fetched_at=datetime.now(UTC))
            reason = bundle_rejection(details) or "old_film (or a failed call)"
        out.append(
            f"{film.id} {film.title!r} ({film.release_date[:4]}), {film.vote_count} votes, "
            f"average {film.vote_average:.2f}: {reason}"
        )
    return out


async def report(settings: Settings, key: str) -> dict[str, Any]:
    client = connect(settings.mongodb_uri.get_secret_value())
    try:
        database = client[settings.mongodb_database]
        movies = database[MOVIES]
        catalogue = MongoCatalogue(database)
        projection = {
            "streamable": 1,
            "admitted_by": 1,
            "gate_version": 1,
            "profile": 1,
            "cast_ids": 1,
            "critic_score": 1,
            "critic_source": 1,
            "title": 1,
            "year": 1,
        }
        films: list[Document] = await movies.find({}, projection=projection).to_list()
        runs = {
            kind: await catalogue.last_completed_run(kind)
            for kind in (ADMISSION_KIND, CRITIC_REFRESH_KIND, REFRESH_KIND)
        }
        last_runs: dict[str, Any] = {}
        for kind in (ADMISSION_KIND, CRITIC_REFRESH_KIND, REFRESH_KIND):
            latest = await database["ingestion_runs"].find_one(
                {"kind": kind}, sort=[("started_at", -1)]
            )
            last_runs[kind] = json.loads(summary(document_to_run(latest))) if latest else None
        stats: Document = await database.command({"collStats": MOVIES})
        async with TmdbClient(key) as tmdb:
            spot = await admitted_sample(films, tmdb)
    finally:
        await client.close()

    admitted = [f for f in films if f.get("gate_version")]
    curated = {f"{c}:{p}" for c, services in PROVIDERS.items() for p in services}
    off_list = [f for f in admitted if not set(f.get("streamable") or []) & curated]
    return {
        "stored": len(films),
        "profiled": sum("profile" in f for f in films),
        "unprofiled": sum("profile" not in f for f in films),
        "admitted_by": dict(Counter(f.get("admitted_by") or "seeded" for f in films)),
        "with_critic_score": dict(Counter(f.get("critic_source") or "none" for f in films)),
        "admitted_on_no_curated_service": {
            "films": len(off_list),
            "share_of_admitted": f"{len(off_list) / max(len(admitted), 1):.1%}",
        },
        "provider_aliasing": aliasing(films),
        "storage": {
            "count": stats.get("count"),
            "size_mib": round(stats.get("size", 0) / 2**20, 1),
            "avg_document_bytes": stats.get("avgObjSize"),
            "storage_mib": round(stats.get("storageSize", 0) / 2**20, 1),
            "indexes_mib": round(stats.get("totalIndexSize", 0) / 2**20, 1),
        },
        "last_completed_runs": {
            k: v.started_at.isoformat() if v else None for k, v in runs.items()
        },
        "last_runs": last_runs,
        "admitted_sample": spot,
    }


def aliasing(films: Sequence[Document]) -> list[str]:
    """For each provider outside the curated list with 50 stored films or more in a launch
    country: how many of its films also list each curated service there (P7: the owner
    decides any aliasing from this)."""
    lines: list[str] = []
    for country, services in PROVIDERS.items():
        keyed = [set(f.get("streamable") or []) for f in films]
        counts = Counter(k for keys in keyed for k in keys if k.startswith(f"{country}:"))
        for key, n in counts.most_common():
            provider = int(key.split(":")[1])
            if n < ALIAS_MIN_FILMS or provider in services:
                continue
            theirs = [keys for keys in keyed if key in keys]
            overlaps = sorted(
                (
                    (sum(f"{country}:{p}" in k for k in theirs) / n, name)
                    for p, name in services.items()
                ),
                reverse=True,
            )
            any_curated = sum(bool(k & {f"{country}:{p}" for p in services}) for k in theirs) / n
            top = ", ".join(f"{name} {share:.0%}" for share, name in overlaps[:3] if share > 0)
            lines.append(
                f"{key}: {n} films; on any curated service {any_curated:.0%}; top: {top or 'none'}"
            )
    return lines


async def admitted_sample(films: Sequence[Document], tmdb: TmdbClient) -> list[str]:
    """20 random admitted films, re-fetched: does TMDB still give the stored metadata?"""
    admitted = [f for f in films if f.get("gate_version")]
    out: list[str] = []
    for film in random.Random(SEED).sample(admitted, min(20, len(admitted))):
        details = await tmdb.film_details(int(film["_id"]), fetched_at=datetime.now(UTC))
        fresh = details.movie
        same = (
            fresh is not None
            and fresh.title == film.get("title")
            and fresh.year == film.get("year")
            and fresh.cast_ids == film.get("cast_ids")
        )
        out.append(
            f"{film['_id']} {film.get('title')!r} ({film.get('year')}), {film.get('admitted_by')}, "
            f"cast ids {film.get('cast_ids')}: {'matches TMDB' if same else 'DIFFERS'}"
        )
    return out


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0] if __doc__ else None)
    parser.add_argument("--run", action="store_true", help="run the daily job first, timed")
    args = parser.parse_args(argv)
    settings = Settings()
    if not is_local_mongodb(settings.mongodb_uri.get_secret_value()):
        print("Refusing: WATCH_TONIGHT_MONGODB_URI isn't on this machine.", file=sys.stderr)
        return 2
    if settings.tmdb_api_key is None:
        print("Refusing: TMDB_API_KEY is not set.", file=sys.stderr)
        return 2
    key = settings.tmdb_api_key.get_secret_value()
    out: dict[str, Any] = {"checked_at": datetime.now(UTC).isoformat()}
    if args.run:
        out["run"] = asyncio.run(run_daily(settings, key))
    out["corpus"] = asyncio.run(report(settings, key))
    REPORT.parent.mkdir(exist_ok=True)
    REPORT.write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(out, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
