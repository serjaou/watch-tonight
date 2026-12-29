"""The daily availability refresh job (feat-020): composition root and command line.

    uv run poe refresh                    # the database in WATCH_TONIGHT_MONGODB_URI (local)
    python -m watch_tonight.jobs.refresh_availability --allow-remote   # the cloud cluster

The Cloud Run Job runs `watch_tonight.jobs.daily`, which runs admission and then this
refresh (feat-035). It refuses a database that isn't on this machine unless given
`--allow-remote` (the seed script's rule, owner, 2026-11-25), and never prints the URI or the
TMDB key. It prints one JSON summary line. Exit code: 0 when the run completed, 1 when it
failed (so the Cloud Run execution fails and the alert fires), 2 when it refused to start.
"""

import asyncio
import json
import logging
import sys
from collections.abc import Sequence

from watch_tonight.application.refresh_availability import RefreshAvailability
from watch_tonight.infra.mongodb import MongoCatalogue, connect, ensure_ingestion_runs
from watch_tonight.infra.settings import Settings
from watch_tonight.infra.tmdb import TmdbClient
from watch_tonight.jobs.common import (
    EXIT_COMPLETED,
    EXIT_FAILED,
    EXIT_REFUSED,
    exit_code,
    now,
    parse_allow_remote,
    refusal,
    refuse,
    summary,
)

__all__ = ["EXIT_COMPLETED", "EXIT_FAILED", "EXIT_REFUSED", "exit_code", "main", "summary"]

logger = logging.getLogger(__name__)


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
    allow_remote = parse_allow_remote("Refresh every stored film's availability.", argv)
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    settings = Settings()
    if (reason := refusal(settings, allow_remote=allow_remote, action="refresh")) is not None:
        return refuse(reason)
    return asyncio.run(refresh(settings))


if __name__ == "__main__":
    sys.exit(main())
