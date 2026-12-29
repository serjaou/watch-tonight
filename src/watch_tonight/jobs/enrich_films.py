"""The enrichment job (feat-021): composition root and command line.

    uv run poe enrich                                              # the local database
    uv run poe enrich --limit 50                                   # a small trial
    python -m watch_tonight.jobs.enrich_films --allow-remote --max-cost 2.50  # first full pass

The Cloud Run Job runs `watch_tonight.jobs.daily`, whose last step is this one with the
default spending limit; this command runs enrichment alone. It refuses a database that isn't
on this machine unless given `--allow-remote`, stops before any write or LLM call without
`OPENAI_API_KEY`, never prints the URI or a key, and prints one JSON summary line (plus a
progress line per chunk on stderr). Exit code: 0 when the run completed, 1 when it failed,
2 when it refused to start.
"""

import argparse
import asyncio
import logging
import math
import sys
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final

from watch_tonight.application.enrich_films import CONCURRENCY, EnrichFilms, EnrichmentRun
from watch_tonight.domain.enrichment import DEFAULT_MAX_COST_USD, ENRICHMENT_KIND, Versions
from watch_tonight.domain.errors import MissingSettingError
from watch_tonight.domain.ports import ProfileStore, RunLog
from watch_tonight.infra.embedder import FastEmbedEmbedder
from watch_tonight.infra.llm import MODEL_PRICING, create_openai_movie_profiler
from watch_tonight.infra.mongodb import MongoCatalogue, connect, ensure_ingestion_runs
from watch_tonight.infra.settings import Settings, is_local_mongodb
from watch_tonight.jobs.common import (
    EXIT_FAILED,
    error_line,
    exit_code,
    now,
    refuse,
    summary,
)

# A long run meets OpenAI's rate limits: let the client retry a 429 or 5xx a few more times
# (it waits as the answer asks) before a film counts as an error.
HTTP_RETRIES: Final[int] = 5


@dataclass(frozen=True)
class EnrichOptions:
    allow_remote: bool = False
    max_cost_usd: float = DEFAULT_MAX_COST_USD
    limit: int | None = None
    concurrency: int = CONCURRENCY


def _positive_int(text: str) -> int:
    value = int(text)
    if value < 1:
        raise argparse.ArgumentTypeError("must be 1 or more")
    return value


def _cost(text: str) -> float:
    value = float(text)
    if not math.isfinite(value) or value < 0:  # NaN compares False with everything
        raise argparse.ArgumentTypeError("must be a number, 0 or more")
    return value


def parse_args(argv: Sequence[str] | None) -> EnrichOptions:
    parser = argparse.ArgumentParser(
        description="Write a profile and a vector for every stored film that needs one."
    )
    parser.add_argument(
        "--allow-remote",
        action="store_true",
        help="allow a database that isn't on this machine (the cloud cluster)",
    )
    parser.add_argument(
        "--max-cost",
        type=_cost,
        default=DEFAULT_MAX_COST_USD,
        help=f"stop starting LLM calls at this estimated spend in USD (default "
        f"{DEFAULT_MAX_COST_USD:.2f})",
    )
    parser.add_argument("--limit", type=_positive_int, help="work on at most N films")
    parser.add_argument(
        "--concurrency",
        type=_positive_int,
        default=CONCURRENCY,
        help=f"LLM calls in flight (default {CONCURRENCY})",
    )
    args = parser.parse_args(argv)
    return EnrichOptions(
        allow_remote=bool(args.allow_remote),
        max_cost_usd=float(args.max_cost),
        limit=args.limit,
        concurrency=int(args.concurrency),
    )


def missing_openai_key(settings: Settings) -> bool:
    key = settings.openai_api_key
    return key is None or not key.get_secret_value().strip()


def missing_price(settings: Settings) -> str | None:
    """Why the spending limit can't work, or `None`. Without a price row the cost estimate
    is 0, so the limit would never stop a run, and a model change re-profiles every film."""
    if settings.llm_model in MODEL_PRICING:
        return None
    return (
        f"no price for model {settings.llm_model!r} in MODEL_PRICING (infra/llm.py): "
        "enrichment's spending limit needs it."
    )


def refusal(settings: Settings, *, allow_remote: bool) -> str | None:
    """Why the job must not start, or `None`. Never names the URI or a secret value."""
    if not allow_remote and not is_local_mongodb(settings.mongodb_uri.get_secret_value()):
        return (
            "Refusing to enrich films: WATCH_TONIGHT_MONGODB_URI isn't on this machine. "
            "Pass --allow-remote to use it."
        )
    if missing_openai_key(settings):
        return "Refusing to enrich films: OPENAI_API_KEY is not set."
    if (reason := missing_price(settings)) is not None:
        return f"Refusing to enrich films: {reason}"
    return None


async def run_enrichment(
    settings: Settings,
    store: ProfileStore,
    runs: RunLog,
    *,
    max_cost_usd: float = DEFAULT_MAX_COST_USD,
    limit: int | None = None,
    concurrency: int = CONCURRENCY,
) -> EnrichmentRun:
    """Build the real profiler and embedder, and run one enrichment. The daily job calls it
    as its last step, so the embedding model loads only then."""
    if missing_openai_key(settings):
        raise MissingSettingError("OPENAI_API_KEY is not set: enrichment needs it.")
    if (reason := missing_price(settings)) is not None:
        raise MissingSettingError(reason[0].upper() + reason[1:])
    profiler = create_openai_movie_profiler(
        settings.model_copy(update={"llm_http_max_retries": HTTP_RETRIES})
    )
    try:
        embedder = FastEmbedEmbedder(
            settings.embedding_cache_dir, threads=settings.embedding_threads
        )
        versions = Versions(
            prompt_version=profiler.prompt_version,
            model=profiler.model_name,
            embedding_model=embedder.model_name,
        )
        enrich = EnrichFilms(
            profiler,
            embedder,
            store,
            runs,
            versions=versions,
            clock=now,
            max_cost_usd=max_cost_usd,
            limit=limit,
            concurrency=concurrency,
        )
        return await enrich.run()
    finally:
        await profiler.aclose()


async def enrich(settings: Settings, options: EnrichOptions) -> int:
    client = connect(settings.mongodb_uri.get_secret_value())
    try:
        database = client[settings.mongodb_database]
        await ensure_ingestion_runs(database)
        catalogue = MongoCatalogue(database)
        run = await run_enrichment(
            settings,
            catalogue,
            catalogue,
            max_cost_usd=options.max_cost_usd,
            limit=options.limit,
            concurrency=options.concurrency,
        )
    except Exception as error:  # the type only: a database error can name its hosts
        print(error_line(ENRICHMENT_KIND, type(error).__name__), file=sys.stderr)
        return EXIT_FAILED
    finally:
        await client.close()
    print(summary(run))
    return exit_code(run)


def main(argv: Sequence[str] | None = None) -> int:
    options = parse_args(argv)
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    # One progress line per chunk: the first full pass takes hours.
    logging.getLogger("watch_tonight.application.enrich_films").setLevel(logging.INFO)
    settings = Settings()
    if (reason := refusal(settings, allow_remote=options.allow_remote)) is not None:
        return refuse(reason)
    return asyncio.run(enrich(settings, options))


if __name__ == "__main__":
    sys.exit(main())
