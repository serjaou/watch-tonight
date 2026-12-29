"""Domain exceptions that map to response states (architecture §6)."""

from watch_tonight.domain.ports import Usage


class ServiceUnavailableError(Exception):
    """The *Service unavailable* state: step 2 or the search failed (Q8).

    `stage` names the step that failed, for logs; it is never shown to the user.
    """

    def __init__(self, stage: str) -> None:
        super().__init__(f"Search failed at stage: {stage}")
        self.stage = stage


class MissingSettingError(RuntimeError):
    """A required setting is missing: an API key, or the price of the configured LLM model
    (enrichment's spending limit needs it). Its message names what is missing and never holds
    a secret value, so a job may print it."""


class MovieSourceError(Exception):
    """A movie-source (TMDB) call still failed after its retries: 429, 5xx or a timeout.

    The refresh keeps that film's last known availability and counts an error.
    """


class MovieSourceAuthError(MovieSourceError):
    """The movie source rejected the credentials (HTTP 401). Retrying can't help, so the
    run stops and fails."""


class CriticSourceError(Exception):
    """A critic-score (Wikidata) query still failed after its retries. Its films skip the
    critic check, and the admission run fails (feat-035)."""


class LanguageModelError(Exception):
    """An LLM call failed (outage, quota, or invalid output after a retry).

    Carries the `Usage` spent before failing (including retries), like a C# custom
    exception exposing a read-only `Usage` property, so `SearchMovies` still records
    spent tokens and cost in the trace (step 5) or logs (step 2).
    """

    def __init__(self, message: str, *, usage: Usage | None = None) -> None:
        super().__init__(message)
        self.usage = usage or Usage()


class LanguageModelAccessError(LanguageModelError):
    """The LLM provider rejected the key, or the account's quota or credit is used up.
    Retrying can't help, so an offline run stops at once (feat-021)."""
