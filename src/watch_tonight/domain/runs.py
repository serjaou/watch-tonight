"""The `ingestion_runs` record of an offline job run (architecture §4, §6).

Each kind of run has its own counts model: the availability refresh (feat-020), admission
and the monthly critic refresh (feat-035). `IngestionRun` is generic over it, like a C#
`IngestionRun<TCounts>`, so `run.counts.errors` is type-checked for the kind at hand.
"""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, SerializeAsAny

RunStatus = Literal["running", "completed", "failed"]


class IngestionRun[CountsT: BaseModel](BaseModel):
    """One job run, as stored in `ingestion_runs`. Build it parametrized, e.g.
    `IngestionRun[RefreshCounts](...)`, so pydantic knows which counts model it holds.

    `[CountsT: BaseModel]` declares a type parameter with a bound, like C#'s
    `class IngestionRun<TCounts> where TCounts : BaseModel`."""

    model_config = ConfigDict(frozen=True)

    id: str | None = None  # set by the run log when the run starts
    kind: str
    status: RunStatus
    started_at: datetime
    finished_at: datetime | None = None
    tmdb_calls: int = 0  # requests made; the client's retries aren't counted
    wikidata_queries: int = 0
    # SerializeAsAny: dump the counts model's own fields, whatever the parameter.
    counts: SerializeAsAny[CountsT]
    # Stored films streamable on each curated service, e.g. {"ES:8": 120} (refresh only).
    streamable_per_service: dict[str, int] = Field(default_factory=dict[str, int])
    failure_reason: str | None = None
