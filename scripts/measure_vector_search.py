"""feat-021 evidence: `$vectorSearch` at K = 150, exact against approximate (read-only).

    uv run python scripts/measure_vector_search.py                  # local database
    uv run python scripts/measure_vector_search.py --allow-remote   # the cloud database (M0)

For 30 fixed mood descriptions and 3 filter sets (broad: US Netflix; strict: BO, one
service, `kids`; content limits), it runs the search the API runs (step 3, the same
pre-filter and the same stages) once exact and once each at `numCandidates` 1,500, 3,000 and
10,000. It reports latency p50 and p95 per mode, recall against exact search's results,
whether the audience pre-filter works, and whether `wait_until_searchable` (exact search
with `limit` = the film count) works. It only reads. It never prints the URI. Writes
`.harness/vector_search_<local|cloud>.json` (gitignored).
"""

import argparse
import asyncio
import json
import statistics
import sys
import time
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

from pymongo.errors import PyMongoError

from watch_tonight.application.search_movies import SEARCH_LIMIT
from watch_tonight.domain.limits import AppliedLimits
from watch_tonight.domain.ports import CandidateQuery
from watch_tonight.domain.providers import streamable_key
from watch_tonight.infra.embedder import FastEmbedEmbedder
from watch_tonight.infra.mongodb import (
    MOVIES,
    VECTOR_INDEX,
    Document,
    build_prefilter,
    connect,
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


async def measure(settings: Settings) -> dict[str, Any]:
    embedder = FastEmbedEmbedder(settings.embedding_cache_dir, threads=settings.embedding_threads)
    vectors = [await embedder.embed_query(mood) for mood in MOODS]
    modes: list[int | None] = [None, *CANDIDATES]
    client = connect(settings.mongodb_uri.get_secret_value(), operation_timeout_ms=120_000)
    try:
        database = client[settings.mongodb_database]
        movies = database[MOVIES]
        with_vector = await movies.count_documents({"embedding.0": {"$exists": True}})

        async def run(pipe: list[Document]) -> tuple[float, list[int]]:
            start = time.perf_counter()
            cursor = await movies.aggregate(pipe)
            rows = await cursor.to_list()
            return (time.perf_counter() - start) * 1000, [int(r["_id"]) for r in rows]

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
                sets[name] = {"works": False, "error": f"{type(error).__name__}: {error}"[:300]}
                continue
            latency: dict[str, list[float]] = {mode_name(m): [] for m in modes}
            recall: dict[str, list[float]] = {mode_name(m): [] for m in CANDIDATES}
            found: list[int] = []
            for vector in vectors:
                exact: list[int] = []
                for mode in modes:  # interleaved, so drift hits every mode alike
                    ms, ids = await run(pipeline(vector, prefilter, mode))
                    latency[mode_name(mode)].append(ms)
                    if mode is None:
                        exact = ids
                        found.append(len(ids))
                    elif exact:
                        recall[mode_name(mode)].append(len(set(ids) & set(exact)) / len(exact))
            sets[name] = {
                "works": True,
                "exact_results_per_query": {"min": min(found), "max": max(found)},
                "latency_ms": {
                    mode: {
                        "p50": round(statistics.median(values), 1),
                        "p95": round(percentile(values, 0.95), 1),
                        "max": round(max(values), 1),
                    }
                    for mode, values in latency.items()
                },
                "recall": {
                    mode: {
                        "mean": round(statistics.mean(values), 4),
                        "min": round(min(values), 4),
                    }
                    for mode, values in recall.items()
                    if values
                },
            }

        started = time.perf_counter()
        try:
            seen = await wait_until_searchable(database, timeout_s=120)
            searchable: Document = {
                "works": True,
                "films_with_vector": with_vector,
                "found": seen,
                "seconds": round(time.perf_counter() - started, 1),
            }
        except (PyMongoError, TimeoutError) as error:
            searchable = {"works": False, "error": f"{type(error).__name__}: {error}"[:300]}
    finally:
        await client.close()
    return {
        "films_with_vector": with_vector,
        "filter_sets": sets,
        "wait_until_searchable": searchable,
    }


def decision(sets: dict[str, Any]) -> str:
    """The spec's rule: exact if its p95 is at most 500 ms for every set; otherwise the
    smallest `numCandidates` whose recall is at least 95% for every set."""
    measured = [s for s in sets.values() if s.get("works")]
    if not measured:
        return "no filter set worked"
    if all(s["latency_ms"]["exact"]["p95"] <= TARGET_P95_MS for s in measured):
        return "exact"
    for candidates in CANDIDATES:
        mode = mode_name(candidates)
        if all(s["recall"].get(mode, {}).get("mean", 0) >= TARGET_RECALL for s in measured):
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
    out: dict[str, Any] = {
        "checked_at": datetime.now(UTC).isoformat(),
        "database": target,
        "k": SEARCH_LIMIT,
        "moods": len(MOODS),
        **result,
        "search_mode_by_the_spec_rule": decision(result["filter_sets"]),
    }
    path = Path(f".harness/vector_search_{target}.json")
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(out, indent=2), encoding="utf-8")
    print(json.dumps(out, indent=2))
    print(f"Wrote {path}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
