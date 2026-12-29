"""feat-021 evidence: `$vectorSearch` at K = 150, exact against approximate (read-only).

    uv run python scripts/measure_vector_search.py                  # local database
    uv run python scripts/measure_vector_search.py --allow-remote   # the cloud database (M0)

For 30 fixed mood descriptions and 3 filter sets (broad: US Netflix; strict: BO, one
service, `kids`; content limits), it runs the search the API runs (step 3, the same
pre-filter and the same stages) once exact and once each at `numCandidates` 1,500, 3,000 and
10,000, in an order that rotates per description. It reports latency p50 and p95 per mode,
also net of fetching the same films by `_id` (from a laptop the round trip and the transfer
dominate; the 500 ms budget is for the search itself), recall against exact search's results,
whether every exact result passes the pre-filter by value (the audience rule too), and first
whether `wait_until_searchable` (exact search with `limit` = the film count) works. It only
reads. It never prints the URI. Writes `.harness/vector_search_<local|cloud>.json`
(gitignored).
"""

import argparse
import asyncio
import json
import platform
import statistics
import sys
import time
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from pymongo.errors import OperationFailure, PyMongoError

from watch_tonight.application.search_movies import SEARCH_LIMIT
from watch_tonight.domain.limits import AppliedLimits, broken_limits, is_streamable
from watch_tonight.domain.ports import CandidateQuery
from watch_tonight.domain.providers import streamable_key
from watch_tonight.infra.embedder import FastEmbedEmbedder
from watch_tonight.infra.mongodb import (
    MOVIES,
    VECTOR_INDEX,
    Document,
    build_prefilter,
    connect,
    document_to_movie,
    wait_until_searchable,
)
from watch_tonight.infra.settings import Settings, is_local_mongodb

CANDIDATES: Final = (1_500, 3_000, 10_000)
TARGET_P95_MS: Final = 500
TARGET_RECALL: Final = 0.95

MOODS: Final = (
    "a cozy feel-good comedy for a rainy evening",
    "a tense thriller that keeps me guessing until the end",
    "a heartwarming family adventure with talking animals",
    "a slow, beautiful drama about grief and healing",
    "a big dumb action movie with explosions and car chases",
    "a romantic comedy set in a big city at Christmas",
    "a mind-bending science fiction story about time",
    "a scary haunted house horror film",
    "an inspiring sports underdog story",
    "a clever heist movie with a charming crew",
    "a courtroom drama about an unjust trial",
    "a documentary about nature and the ocean",
    "an animated musical for young children",
    "a gritty crime story about a mob family",
    "a quiet, thoughtful indie film about friendship",
    "an epic fantasy quest with dragons and magic",
    "a war film about soldiers' loyalty and sacrifice",
    "a light, silly comedy I don't have to think about",
    "a coming-of-age story about a teenager's first summer love",
    "a true story about survival against the odds",
    "a stylish spy movie with gadgets and travel",
    "a dark psychological film about obsession",
    "a road trip movie with mismatched companions",
    "a superhero movie with lots of humor",
    "a mystery whodunit in an old mansion",
    "a western about revenge on the frontier",
    "an uplifting music biopic",
    "a disaster movie where the world is ending",
    "a gentle film for a lazy Sunday afternoon with grandparents",
    "a bittersweet romance that makes me cry",
)


def filter_sets() -> dict[str, tuple[list[str], AppliedLimits]]:
    return {
        "broad: US, Netflix": ([streamable_key("US", 8)], AppliedLimits()),
        "strict: BO, Netflix, kids": ([streamable_key("BO", 8)], AppliedLimits(audience="kids")),
        "content limits: US, Netflix + Prime, comedy, no gore, under 2 h, since 1990": (
            [streamable_key("US", 8), streamable_key("US", 9)],
            AppliedLimits(
                genres_required=frozenset({"Comedy"}),
                avoid=frozenset({"gore"}),
                max_runtime=120,
                year_min=1990,
            ),
        ),
    }


def pipeline(vector: list[float], prefilter: Document, candidates: int | None) -> list[Document]:
    """The API's step 3 pipeline (`MongoCatalogue.search`), exact when `candidates` is None."""
    search: Document = {
        "index": VECTOR_INDEX,
        "path": "embedding",
        "queryVector": vector,
        "limit": SEARCH_LIMIT,
        "filter": prefilter,
    }
    if candidates is None:
        search["exact"] = True
    else:
        search["numCandidates"] = candidates
    return [
        {"$vectorSearch": search},
        {"$set": {"score": {"$meta": "vectorSearchScore"}}},
        {"$unset": "embedding"},
    ]


def percentile(values: Sequence[float], share: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, round(share * (len(ordered) - 1)))]


def mode_name(candidates: int | None) -> str:
    return "exact" if candidates is None else f"approximate {candidates}"


def error_text(error: Exception) -> str:
    """A server's answer to a bad query (e.g. an undeclared filter path) is kept; any other
    error only by type, because a connection error can name the cluster's hosts."""
    if isinstance(error, OperationFailure):
        return f"OperationFailure: {error.details.get('errmsg') if error.details else ''}"[:300]
    if isinstance(error, TimeoutError):  # ours: "Vector index sees X of Y movies"
        return f"TimeoutError: {error}"
    return type(error).__name__


def stats(values: Sequence[float]) -> dict[str, float]:
    return {
        "p50": round(statistics.median(values), 1),
        "p95": round(percentile(values, 0.95), 1),
        "max": round(max(values), 1),
    }


async def measure(settings: Settings) -> dict[str, Any]:
    embedder = FastEmbedEmbedder(settings.embedding_cache_dir, threads=settings.embedding_threads)
    vectors = [await embedder.embed_query(mood) for mood in MOODS]
    modes: list[int | None] = [None, *CANDIDATES]
    client = connect(settings.mongodb_uri.get_secret_value(), operation_timeout_ms=120_000)
    try:
        database = client[settings.mongodb_database]
        movies = database[MOVIES]
        with_vector = await movies.count_documents({"embedding.0": {"$exists": True}})

        # First, so the measurements below run on an index that has caught up. It also shows
        # whether exact search accepts a `limit` above 10,000.
        started = time.perf_counter()
        try:
            seen = await wait_until_searchable(database, timeout_s=600)
            searchable: Document = {
                "works": True,
                "found": seen,
                "seconds": round(time.perf_counter() - started, 1),
            }
        except (PyMongoError, TimeoutError) as error:
            searchable = {"works": False, "error": error_text(error)}

        async def run(pipe: list[Document]) -> tuple[float, list[Document]]:
            start = time.perf_counter()
            cursor = await movies.aggregate(pipe)
            rows = await cursor.to_list()
            return (time.perf_counter() - start) * 1000, rows

        async def fetch(ids: list[int]) -> float:
            """The same films by `_id`: the round trip and the transfer, without the search."""
            start = time.perf_counter()
            await movies.find({"_id": {"$in": ids}}, projection={"embedding": 0}).to_list()
            return (time.perf_counter() - start) * 1000

        sets: dict[str, Any] = {}
        for name, (keys, limits) in filter_sets().items():
            query = CandidateQuery(
                vector=vectors[0], streamable_any=keys, exclude_ids=[], limits=limits, limit=150
            )
            prefilter = build_prefilter(query, audience_in_prefilter=True)
            try:
                for mode in modes:  # warm-up, not counted
                    await run(pipeline(vectors[0], prefilter, mode))
            except PyMongoError as error:
                sets[name] = {"works": False, "error": error_text(error)}
                continue
            latency: dict[str, list[float]] = {mode_name(m): [] for m in modes}
            net: dict[str, list[float]] = {mode_name(m): [] for m in modes}
            baseline: list[float] = []
            recall: dict[str, list[float]] = {mode_name(m): [] for m in CANDIDATES}
            found: list[int] = []
            breaking: list[str] = []
            for index, vector in enumerate(vectors):
                # The order rotates per query, so no mode always pays the first touch.
                order = modes[index % len(modes) :] + modes[: index % len(modes)]
                results: dict[int | None, list[int]] = {}
                times: dict[int | None, float] = {}
                for mode in order:
                    ms, rows = await run(pipeline(vector, prefilter, mode))
                    times[mode] = ms
                    results[mode] = [int(r["_id"]) for r in rows]
                    if mode is None:
                        # The pre-filter (the audience rule too) checked by value, as step 4.
                        for row in rows:
                            film = document_to_movie(row)
                            if not is_streamable(film, keys) or broken_limits(film, limits):
                                breaking.append(f"{film.id}: {broken_limits(film, limits)}")
                exact = results[None]
                found.append(len(exact))
                base = await fetch(exact) if exact else 0.0
                baseline.append(base)
                for mode in modes:
                    latency[mode_name(mode)].append(times[mode])
                    net[mode_name(mode)].append(times[mode] - base)
                    if mode is not None and exact:
                        hits = len(set(results[mode]) & set(exact))
                        recall[mode_name(mode)].append(hits / len(exact))
            sets[name] = {
                "works": True,
                "exact_results_per_query": {"min": min(found), "max": max(found)},
                "results_breaking_the_prefilter_by_value": {
                    "count": len(breaking),
                    "first_20": breaking[:20],
                },
                "latency_ms": {mode: stats(values) for mode, values in latency.items()},
                "fetch_same_films_ms": stats(baseline),
                "net_latency_ms": {mode: stats(values) for mode, values in net.items()},
                "recall": {
                    mode: {
                        "mean": round(statistics.mean(values), 4),
                        "min": round(min(values), 4),
                    }
                    for mode, values in recall.items()
                    if values
                },
            }
    finally:
        await client.close()
    return {
        "films_with_vector": with_vector,
        "wait_until_searchable": searchable,
        "filter_sets": sets,
    }


def decision(sets: dict[str, Any]) -> str:
    """The spec's rule: exact if its p95 is at most 500 ms for every set; otherwise the
    smallest `numCandidates` whose recall is at least 95% for every set. Latency is the net
    p95 (the search minus fetching the same films, so the laptop's round trip and transfer
    don't count against a budget meant for the deployed path); recall is the mean over the
    30 descriptions. Every set must have worked."""
    failed = [name for name, s in sets.items() if not s.get("works")]
    if failed:
        return f"undecided: {', '.join(failed)} failed"
    if all(s["net_latency_ms"]["exact"]["p95"] <= TARGET_P95_MS for s in sets.values()):
        return "exact"
    for candidates in CANDIDATES:
        mode = mode_name(candidates)
        if all(s["recall"].get(mode, {}).get("mean", 0) >= TARGET_RECALL for s in sets.values()):
            return mode
    return "none reaches the recall target"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0] if __doc__ else None)
    parser.add_argument("--allow-remote", action="store_true", help="allow the cloud database")
    args = parser.parse_args(argv)
    settings = Settings()
    local = is_local_mongodb(settings.mongodb_uri.get_secret_value())
    if not local and not args.allow_remote:
        print("Refusing: the database isn't on this machine (--allow-remote).", file=sys.stderr)
        return 2
    target = "local" if local else "cloud"
    result = asyncio.run(measure(settings))
    mode = decision(result["filter_sets"])
    out: dict[str, Any] = {
        "checked_at": datetime.now(UTC).isoformat(),
        "database": target,
        "measured_from": f"this machine ({platform.system()}), not the deployed path",
        "k": SEARCH_LIMIT,
        "moods": len(MOODS),
        **result,
        "search_mode_by_the_spec_rule": mode
        if result["wait_until_searchable"]["works"]
        else f"provisional, the index wasn't confirmed caught up: {mode}",
    }
    path = Path(f".harness/vector_search_{target}.json")
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(out, indent=2), encoding="utf-8")
    print(json.dumps(out, indent=2))
    print(f"Wrote {path}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
