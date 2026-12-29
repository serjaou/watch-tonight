"""What the offline jobs share: exit codes, the one-line JSON summary, the clock, and the
refusal of a remote database without `--allow-remote` (owner, 2026-11-25)."""

import argparse
import json
import sys
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

from watch_tonight.domain.runs import IngestionRun
from watch_tonight.infra.settings import Settings, is_local_mongodb

EXIT_COMPLETED = 0
EXIT_FAILED = 1
EXIT_REFUSED = 2


def exit_code(run: IngestionRun[Any]) -> int:
    return EXIT_COMPLETED if run.status == "completed" else EXIT_FAILED


def summary(run: IngestionRun[Any]) -> str:
    """One JSON line for the logs (Cloud Logging parses it): no URI, no key."""
    data = run.model_dump(mode="json")
    if run.finished_at is not None:
        data["duration_s"] = round((run.finished_at - run.started_at).total_seconds(), 1)
    return json.dumps(data, sort_keys=True)


def error_line(kind: str, error: str) -> str:
    """A step that stopped on an error: its type only (a database error can name hosts)."""
    return json.dumps({"kind": kind, "status": "failed", "error": error}, sort_keys=True)


def now() -> datetime:
    return datetime.now(UTC)


def parse_allow_remote(description: str, argv: Sequence[str] | None) -> bool:
    parser = argparse.ArgumentParser(description=description)
    parser.add_argument(
        "--allow-remote",
        action="store_true",
        help="allow a database that isn't on this machine (the cloud cluster)",
    )
    return bool(parser.parse_args(argv).allow_remote)


def refusal(settings: Settings, *, allow_remote: bool, action: str) -> str | None:
    """Why the job must not start, or `None`. Never names the URI."""
    if not allow_remote and not is_local_mongodb(settings.mongodb_uri.get_secret_value()):
        return (
            f"Refusing to {action}: WATCH_TONIGHT_MONGODB_URI isn't on this machine. "
            "Pass --allow-remote to use it."
        )
    if settings.tmdb_api_key is None:
        return f"Refusing to {action}: TMDB_API_KEY is not set."
    return None


def refuse(message: str) -> int:
    print(message, file=sys.stderr)
    return EXIT_REFUSED
