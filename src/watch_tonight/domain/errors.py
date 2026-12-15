"""Domain exceptions that map to response states (architecture §6)."""

from watch_tonight.domain.ports import Usage


class ServiceUnavailableError(Exception):
    """The *Service unavailable* state: step 2 or the search failed (Q8).

    `stage` names the step that failed, for logs; it is never shown to the user.
    """

    def __init__(self, stage: str) -> None:
        super().__init__(f"Search failed at stage: {stage}")
        self.stage = stage


class LanguageModelError(Exception):
    """An LLM call failed (outage, quota, or invalid output after a retry).

    Carries the `Usage` spent before failing (including retries), like a C# custom
    exception exposing a read-only `Usage` property, so `SearchMovies` still records
    spent tokens and cost in the trace (step 5) or logs (step 2).
    """

    def __init__(self, message: str, *, usage: Usage | None = None) -> None:
        super().__init__(message)
        self.usage = usage or Usage()
