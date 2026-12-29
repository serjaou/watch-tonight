"""The daily job: admission (feat-035), the availability refresh (feat-020), then enrichment
(feat-021). The Cloud Run Job `watch-tonight-refresh` runs it every day.

    uv run poe daily                                   # the local database
    python -m watch_tonight.jobs.daily --allow-remote  # the Cloud Run Job

Each step runs even when an earlier one failed. Enrichment uses the default spending limit
($0.10 a run) and needs `OPENAI_API_KEY`; without it, admission and the refresh still run
and the job fails. It refuses a database that isn't on this machine unless given
`--allow-remote`, never prints the URI or a key, and prints one JSON line per step. Exit
code: 0 when every step completed, 1 otherwise (so the Cloud Run execution fails and the
alert fires), 2 when it refused to start.
"""

import asyncio
import logging
import sys
from collections.abc import Sequence

from watch_tonight.application.admit_films import AdmitFilms
from watch_tonight.application.daily_ingest import DailyRuns, daily_ingest
from watch_tonight.application.enrich_films import EnrichmentRun, EnrichStep
from watch_tonight.application.refresh_availability import RefreshAvailability
from watch_tonight.domain.admission import ADMISSION_KIND
from watch_tonight.domain.availability import REFRESH_KIND
from watch_tonight.domain.enrichment import ENRICHMENT_KIND
from watch_tonight.infra.mongodb import MongoCatalogue, connect, ensure_ingestion_runs
from watch_tonight.infra.settings import Settings
from watch_tonight.infra.tmdb import TmdbClient
from watch_tonight.infra.wikidata import WikidataClient
from watch_tonight.jobs.common import (
    EXIT_COMPLETED,
    EXIT_FAILED,
    error_line,
    now,
    parse_allow_remote,
    refusal,
    refuse,
    summary,
)
from watch_tonight.jobs.enrich_films import run_enrichment


def report(runs: DailyRuns) -> int:
    """Print one line per step and return the exit code."""
    if runs.admission is not None:
        print(summary(runs.admission))
    else:
        print(error_line(ADMISSION_KIND, runs.admission_error or "unknown"), file=sys.stderr)
    if runs.refresh is not None:
        print(summary(runs.refresh))
    else:
        print(error_line(REFRESH_KIND, runs.refresh_error or "unknown"), file=sys.stderr)
    if runs.enrichment_expected:
        if runs.enrichment is not None:
            print(summary(runs.enrichment))
        else:
            error = runs.enrichment_error or "unknown"
            print(error_line(ENRICHMENT_KIND, error), file=sys.stderr)
    return EXIT_COMPLETED if runs.completed else EXIT_FAILED


async def run_daily(
    admit: AdmitFilms, refresh: RefreshAvailability, enrich: EnrichStep | None = None
) -> int:
    return report(await daily_ingest(admit, refresh, enrich))


async def daily(settings: Settings) -> int:
    assert settings.tmdb_api_key is not None
    client = connect(settings.mongodb_uri.get_secret_value())
    try:
        database = client[settings.mongodb_database]
        await ensure_ingestion_runs(database)
        catalogue = MongoCatalogue(database)

        async def enrich() -> EnrichmentRun:
            return await run_enrichment(settings, catalogue, catalogue)

        async with (
            TmdbClient(settings.tmdb_api_key.get_secret_value()) as tmdb,
            WikidataClient() as wikidata,
        ):
            return await run_daily(
                AdmitFilms(tmdb, wikidata, catalogue, catalogue, clock=now),
                RefreshAvailability(tmdb, catalogue, catalogue, clock=now),
                enrich,
            )
    except Exception as error:  # the type only: a database error can name its hosts
        print(error_line("daily", type(error).__name__), file=sys.stderr)
        return EXIT_FAILED
    finally:
        await client.close()


def main(argv: Sequence[str] | None = None) -> int:
    allow_remote = parse_allow_remote(
        "Admit today's films, refresh availability, then enrich what needs it.", argv
    )
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    settings = Settings()
    reason = refusal(settings, allow_remote=allow_remote, action="run the daily job")
    if reason is not None:
        return refuse(reason)
    return asyncio.run(daily(settings))


if __name__ == "__main__":
    sys.exit(main())
