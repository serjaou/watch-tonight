"""The daily availability refresh job (feat-020): composition root and command line.

    uv run poe refresh                    # the database in WATCH_TONIGHT_MONGODB_URI (local)
    python -m watch_tonight.jobs.refresh_availability --allow-remote   # Cloud Run Job

It refuses a database that isn't on this machine unless given `--allow-remote` (the seed
script's rule, owner, 2026-11-25), and never prints the URI or the TMDB key. It prints one
JSON summary line. Exit code: 0 when the run completed, 1 when it failed (so the Cloud Run
execution fails and the alert fires), 2 when it refused to start.
"""

import argparse
import asyncio
import json
import logging
import sys
from collections.abc import Sequence
from datetime import UTC, datetime

from watch_tonight.application.refresh_availability import RefreshAvailability
from watch_tonight.domain.availability import IngestionRun
from watch_tonight.infra.mongodb import MongoCatalogue, connect, ensure_ingestion_runs
from watch_tonight.infra.settings import Settings, is_local_mongodb
from watch_tonight.infra.tmdb import TmdbClient

logger = logging.getLogger(__name__)

EXIT_COMPLETED = 0
EXIT_FAILED = 1
EXIT_REFUSED = 2


def exit_code(run: IngestionRun) -> int:
    return EXIT_COMPLETED if run.status == "completed" else EXIT_FAILED


def summary(run: IngestionRun) -> str:
    """One JSON line for the logs (Cloud Logging parses it): no URI, no key."""
    data = run.model_dump(mode="json")
    if run.finished_at is not None:
        data["duration_s"] = round((run.finished_at - run.started_at).total_seconds(), 1)
    return json.dumps(data, sort_keys=True)


def now() -> datetime:
    return datetime.now(UTC)


async def refresh(settings: Settings) -> int:
    assert settings.tmdb_api_key is not None
    client = connect(settings.mongodb_uri.get_secret_value())
    try:
        database = client[settings.mongodb_database]
        await ensure_ingestion_runs(database)
        catalogue = MongoCatalogue(database)
        async with TmdbClient(settings.tmdb_api_key.get_secret_value()) as tmdb:
            run = await RefreshAvailability(tmdb, catalogue, catalogue, clock=now).run()
    except Exception as error:  # the type only: a database error can name its hosts
        print(json.dumps({"status": "failed", "error": type(error).__name__}), file=sys.stderr)
        return EXIT_FAILED
    finally:
        await client.close()
    print(summary(run))
    return exit_code(run)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Refresh every stored film's availability.")
    parser.add_argument(
        "--allow-remote",
        action="store_true",
        help="allow a database that isn't on this machine (the cloud cluster)",
    )
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    settings = Settings()
    if not args.allow_remote and not is_local_mongodb(settings.mongodb_uri.get_secret_value()):
        print(
            "Refusing to refresh: WATCH_TONIGHT_MONGODB_URI isn't on this machine. "
            "Pass --allow-remote to refresh it.",
            file=sys.stderr,
        )
        return EXIT_REFUSED
    if settings.tmdb_api_key is None:
        print("Refusing to refresh: TMDB_API_KEY is not set.", file=sys.stderr)
        return EXIT_REFUSED
    return asyncio.run(refresh(settings))


if __name__ == "__main__":
    sys.exit(main())
