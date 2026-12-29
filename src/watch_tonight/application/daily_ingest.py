"""The daily job: admission (feat-035), the availability refresh (feat-020), then enrichment
(feat-021).

Each step runs even when an earlier one failed or crashed: yesterday's films still need
today's availability, and films admitted on any day still need a profile. Films admitted in
the run are refreshed and enriched in the same run.
"""

import logging
from dataclasses import dataclass

from watch_tonight.application.admit_films import AdmissionRun, AdmitFilms
from watch_tonight.application.enrich_films import EnrichmentRun, EnrichStep
from watch_tonight.application.refresh_availability import RefreshAvailability, RefreshRun
from watch_tonight.domain.errors import MissingSettingError

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class DailyRuns:
    """Each step's run record, or the type of the error that stopped it before it could
    return one (the type only: a database error can name its hosts). A missing setting is
    the exception: its message names the variable, never a value."""

    admission: AdmissionRun | None
    refresh: RefreshRun | None
    admission_error: str | None = None
    refresh_error: str | None = None
    # feat-021: whether the run had an enrichment step, and how it ended.
    enrichment_expected: bool = False
    enrichment: EnrichmentRun | None = None
    enrichment_error: str | None = None

    @property
    def completed(self) -> bool:
        steps_done = (
            self.admission is not None
            and self.admission.status == "completed"
            and self.refresh is not None
            and self.refresh.status == "completed"
        )
        if not self.enrichment_expected:
            return steps_done
        return steps_done and self.enrichment is not None and self.enrichment.status == "completed"


async def daily_ingest(
    admit: AdmitFilms, refresh: RefreshAvailability, enrich: EnrichStep | None = None
) -> DailyRuns:
    admission = refreshed = enriched = None
    admission_error = refresh_error = enrichment_error = None
    try:
        admission = await admit.run()
    except Exception as error:
        admission_error = type(error).__name__
        logger.error("Admission stopped: %s", admission_error)
    try:
        refreshed = await refresh.run()
    except Exception as error:
        refresh_error = type(error).__name__
        logger.error("The availability refresh stopped: %s", refresh_error)
    if enrich is not None:
        try:
            enriched = await enrich()
        except MissingSettingError as error:
            enrichment_error = str(error)
            logger.error("Enrichment didn't start: %s", enrichment_error)
        except Exception as error:
            enrichment_error = type(error).__name__
            logger.error("Enrichment stopped: %s", enrichment_error)
    return DailyRuns(
        admission,
        refreshed,
        admission_error,
        refresh_error,
        enrichment_expected=enrich is not None,
        enrichment=enriched,
        enrichment_error=enrichment_error,
    )
