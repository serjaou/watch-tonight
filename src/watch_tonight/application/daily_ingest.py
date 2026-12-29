"""The daily job (feat-035): admission, then the availability refresh (feat-020).

The refresh runs even when admission failed or crashed: yesterday's films still need
today's availability. Films admitted in the run are refreshed too.
"""

import logging
from dataclasses import dataclass

from watch_tonight.application.admit_films import AdmissionRun, AdmitFilms
from watch_tonight.application.refresh_availability import RefreshAvailability, RefreshRun

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class DailyRuns:
    """Each step's run record, or the type of the error that stopped it before it could
    return one (the type only: a database error can name its hosts)."""

    admission: AdmissionRun | None
    refresh: RefreshRun | None
    admission_error: str | None = None
    refresh_error: str | None = None

    @property
    def completed(self) -> bool:
        return (
            self.admission is not None
            and self.admission.status == "completed"
            and self.refresh is not None
            and self.refresh.status == "completed"
        )


async def daily_ingest(admit: AdmitFilms, refresh: RefreshAvailability) -> DailyRuns:
    admission = refreshed = None
    admission_error = refresh_error = None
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
    return DailyRuns(admission, refreshed, admission_error, refresh_error)
