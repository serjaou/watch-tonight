"""The admission job (feat-035): composition root and command line.

    uv run poe admit                                        # the local database
    python -m watch_tonight.jobs.admit_films --allow-remote  # the cloud cluster

The Cloud Run Job runs `watch_tonight.jobs.daily` (admission, then the availability
refresh); this command runs admission alone. It refuses a database that isn't on this
machine unless given `--allow-remote`, never prints the URI or the TMDB key, and prints one
JSON summary line. Exit code: 0 when the run completed, 1 when it failed, 2 when it refused
to start.
"""

import asyncio
import logging
import sys
from collections.abc import Sequence

from watch_tonight.application.admit_films import AdmitFilms
from watch_tonight.domain.admission import ADMISSION_KIND
from watch_tonight.infra.mongodb import MongoCatalogue, connect, ensure_ingestion_runs
from watch_tonight.infra.settings import Settings
from watch_tonight.infra.tmdb import TmdbClient
from watch_tonight.infra.wikidata import WikidataClient
from watch_tonight.jobs.common import (
    EXIT_FAILED,
    error_line,
    exit_code,
    now,
    parse_allow_remote,
    refusal,
    refuse,
    summary,
)


async def admit(settings: Settings) -> int:
    assert settings.tmdb_api_key is not None
    client = connect(settings.mongodb_uri.get_secret_value())
    try:
        database = client[settings.mongodb_database]
        await ensure_ingestion_runs(database)
        catalogue = MongoCatalogue(database)
        async with (
            TmdbClient(settings.tmdb_api_key.get_secret_value()) as tmdb,
            WikidataClient() as wikidata,
        ):
            run = await AdmitFilms(tmdb, wikidata, catalogue, catalogue, clock=now).run()
    except Exception as error:  # the type only: a database error can name its hosts
        print(error_line(ADMISSION_KIND, type(error).__name__), file=sys.stderr)
        return EXIT_FAILED
    finally:
        await client.close()
    print(summary(run))
    return exit_code(run)


def main(argv: Sequence[str] | None = None) -> int:
    allow_remote = parse_allow_remote("Admit today's films into the catalogue.", argv)
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    settings = Settings()
    if (reason := refusal(settings, allow_remote=allow_remote, action="admit films")) is not None:
        return refuse(reason)
    return asyncio.run(admit(settings))


if __name__ == "__main__":
    sys.exit(main())
