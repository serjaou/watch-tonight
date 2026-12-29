"""feat-029's measurements: end-to-end latency (Q7), tokens, cost, retries and evals on gpt-6-luna.

    uv run poe measure-e2e --fictional     # uses testcontainers local Atlas + 26 fictional films
    uv run poe measure-e2e                 # uses already-seeded local Atlas (e.g. 300 real films)

Runs 10 diverse queries (English + non-English, explicit constraints, vague mood, unmapped
constraint) through `POST /search` with the real `gpt-6-luna` adapter and real `FastEmbedEmbedder`,
checks all 6 deterministic evals on each response, and prints a JSON report for the handoff.
Spends roughly $0.005-$0.015 of OpenAI credit.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import platform
import subprocess
import sys
import time
from collections.abc import Sequence
from datetime import UTC, datetime
from importlib.metadata import version
from pathlib import Path
from typing import Any, Final

REPO_ROOT: Final = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

import httpx  # noqa: E402
from evals.deterministic.checks import EvalCase, run_checks  # noqa: E402
from scripts.serve_atlas import create_atlas_app  # noqa: E402
from testcontainers.community.mongodb import MongoDBAtlasLocalContainer  # noqa: E402
from tests.acceptance.real_llm_fixtures import fictional_catalogue  # noqa: E402

from watch_tonight.domain.intent import QueryIntent  # noqa: E402
from watch_tonight.domain.movie import Candidate, Movie, profile_text  # noqa: E402
from watch_tonight.domain.ports import Pitches, Understanding  # noqa: E402
from watch_tonight.infra.embedder import FastEmbedEmbedder  # noqa: E402
from watch_tonight.infra.llm import PydanticAILanguageModel, create_openai_language_model  # noqa: E402
from watch_tonight.infra.mongodb import (  # noqa: E402
    ATLAS_LOCAL_IMAGE,
    MOVIES,
    MongoCatalogue,
    connect,
    ensure_catalogue,
    wait_until_searchable,
)
from watch_tonight.infra.settings import Settings  # noqa: E402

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
        {
            "text": "Anything good for tonight",
            "country": "US",
            "providers": [8, 337],
        },
    ),
    (
        "q05_en_unmapped",
        {
            "text": "An exciting sci-fi or adventure film, no spiders",
            "country": "BO",
            "providers": [8],
        },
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

SAMPLE_BY_EYE_IDS: Final = {"q01_en_light_romcom", "q02_en_tense_no_gore", "q06_es_light_short"}


def percentile(values: Sequence[float], p: float) -> float:
    """Nearest-rank percentile."""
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


def cpu_name() -> str:
    commands = {
        "darwin": ["sysctl", "-n", "machdep.cpu.brand_string"],
        "win32": ["powershell", "-NoProfile", "-Command", "(Get-CimInstance Win32_Processor).Name"],
    }
    command = commands.get(sys.platform)
    if command:
        try:
            out = subprocess.check_output(command, text=True, stderr=subprocess.DEVNULL).strip()
            if out:
                return out
        except (OSError, subprocess.SubprocessError):
            pass
    return platform.processor() or platform.machine()


class _IntentRecorder:
    def __init__(self, inner: PydanticAILanguageModel) -> None:
        self._inner = inner
        self.last_intent: QueryIntent | None = None

    async def understand(self, text: str) -> Understanding:
        res = await self._inner.understand(text)
        self.last_intent = res.intent
        return res

    async def pick_and_pitch(self, intent: QueryIntent, candidates: Sequence[Candidate]) -> Pitches:
        return await self._inner.pick_and_pitch(intent, candidates)


async def _load_catalogue(uri: str, database: str) -> dict[int, Movie]:
    client = connect(uri)
    try:
        # Only profiled films: admission (feat-035) stores films without a profile.
        docs = (
            await client[database][MOVIES].find({"profile": {"$exists": True}}).to_list(length=None)
        )
        movies: dict[int, Movie] = {}
        for doc in docs:
            doc = dict(doc)
            doc["id"] = doc.pop("_id")
            movie = Movie.model_validate(doc)
            movies[movie.id] = movie
        return movies
    finally:
        await client.close()


async def _run_benchmark(uri: str, database: str, catalogue_label: str) -> dict[str, Any]:
    catalogue_map = await _load_catalogue(uri, database)
    if not catalogue_map:
        raise SystemExit(
            f"Database {database!r} has no seeded movies. Run `uv run poe seed` first, "
            "or pass `--fictional` to measure on the 26 fictional films."
        )
    settings = Settings()
    llm = create_openai_language_model(settings)
    rows: list[dict[str, Any]] = []
    samples_by_eye: list[dict[str, Any]] = []
    stage_timings: dict[str, list[float]] = {}
    http_timings: list[float] = []
    total_input = 0
    total_output = 0
    total_cost = 0.0
    total_retries: dict[str, int] = {"understand": 0, "pick_and_pitch": 0}
    eval_failures: dict[str, dict[str, list[str]]] = {}

    try:
        recorder = _IntentRecorder(llm)
        embedder = FastEmbedEmbedder(settings.embedding_cache_dir)
        app = create_atlas_app(uri, database, embedder, language_model=recorder)
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://measure") as client:
                for query_id, req in QUERIES:
                    recorder.last_intent = None
                    t0 = time.perf_counter()
                    response = await client.post("/search", json=req)
                    elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
                    body: dict[str, Any] = response.json()

                    http_timings.append(elapsed_ms)
                    trace = body.get("trace", {})
                    for stage, ms in trace.get("timings_ms", {}).items():
                        stage_timings.setdefault(stage, []).append(float(ms))
                    tokens = trace.get("tokens", {})
                    total_input += int(tokens.get("input", 0))
                    total_output += int(tokens.get("output", 0))
                    total_cost += float(trace.get("cost_usd", 0.0))
                    for stage, count in trace.get("retries", {}).items():
                        total_retries[stage] = total_retries.get(stage, 0) + int(count)

                    case = EvalCase(
                        name=query_id,
                        request=req,
                        status_code=response.status_code,
                        response=body,
                        catalogue=catalogue_map,
                        intent=recorder.last_intent,
                    )
                    violations = {k: v for k, v in run_checks(case).items() if v}
                    if violations:
                        eval_failures[query_id] = violations

                    rows.append(
                        {
                            "query_id": query_id,
                            "status": response.status_code,
                            "state": body.get("state"),
                            "results_count": len(body.get("results", [])),
                            "http_ms": elapsed_ms,
                            "timings_ms": trace.get("timings_ms", {}),
                            "tokens": tokens,
                            "cost_usd": trace.get("cost_usd", 0.0),
                            "retries": trace.get("retries", {}),
                            "notes": body.get("notes", []),
                            "eval_violations": violations,
                        }
                    )
                    if query_id in SAMPLE_BY_EYE_IDS:
                        samples_by_eye.append(
                            {
                                "query_id": query_id,
                                "text": req["text"],
                                "results": [
                                    {"id": r["id"], "title": r["title"], "pitch": r["pitch"]}
                                    for r in body.get("results", [])
                                ],
                            }
                        )
    finally:
        await llm.aclose()

    return {
        "measured_at": datetime.now(UTC).isoformat(),
        "machine": {
            "platform": platform.platform(),
            "python": platform.python_version(),
            "cpu": cpu_name(),
            "pydantic_ai_slim": version("pydantic-ai-slim"),
            "openai": version("openai"),
        },
        "model": settings.llm_model,
        "catalogue": {"label": catalogue_label, "count": len(catalogue_map)},
        "queries_run": len(QUERIES),
        "http_ms": summarize_ms(http_timings),
        "stages_ms": {stage: summarize_ms(vals) for stage, vals in stage_timings.items()},
        "tokens": {
            "total_input": total_input,
            "total_output": total_output,
            "mean_input": round(total_input / len(QUERIES), 1),
            "mean_output": round(total_output / len(QUERIES), 1),
        },
        "cost_usd": {
            "total": round(total_cost, 6),
            "mean_per_query": round(total_cost / len(QUERIES), 6),
        },
        "retries_total": total_retries,
        "deterministic_evals": {
            "passed": len(QUERIES) - len(eval_failures),
            "total": len(QUERIES),
            "failures": eval_failures,
        },
        "samples_by_eye": samples_by_eye,
        "per_query": rows,
    }


async def _seed_fictional(uri: str, database: str) -> None:
    settings = Settings()
    embedder = FastEmbedEmbedder(settings.embedding_cache_dir)
    base = fictional_catalogue()
    vectors = embedder.embed_documents([profile_text(m.profile) for m in base])
    movies = [
        m.model_copy(update={"embedding": vec, "embedding_model": embedder.model_name})
        for m, vec in zip(base, vectors, strict=True)
    ]
    client = connect(uri)
    try:
        db = client[database]
        await ensure_catalogue(db)
        await MongoCatalogue(db).upsert_many(movies)
        await wait_until_searchable(db)
    finally:
        await client.close()


def main() -> None:
    # Windows defaults stdout to cp1252; reconfigure to UTF-8 for non-ASCII queries/pitches.
    reconfigure: Any = getattr(sys.stdout, "reconfigure", None)
    if callable(reconfigure):
        reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(
        description="Measure Q7 end-to-end latency on real gpt-6-luna."
    )
    parser.add_argument(
        "--fictional",
        action="store_true",
        help="Start a temporary local Atlas container seeded with the 26 fictional films.",
    )
    parser.add_argument("--out", type=Path, help="Optional JSON file path to write the report.")
    args = parser.parse_args()

    if args.fictional:
        with MongoDBAtlasLocalContainer(ATLAS_LOCAL_IMAGE) as container:
            uri = container.get_connection_url()
            database = "measure_e2e_fictional"
            asyncio.run(_seed_fictional(uri, database))
            report = asyncio.run(_run_benchmark(uri, database, "fictional_26"))
    else:
        settings = Settings()
        report = asyncio.run(
            _run_benchmark(
                settings.mongodb_uri.get_secret_value(),
                settings.mongodb_database,
                "local_atlas_seeded",
            )
        )

    text = json.dumps(report, indent=2, ensure_ascii=False)
    if args.out:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(text, encoding="utf-8")
    print(text)


if __name__ == "__main__":
    main()
