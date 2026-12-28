"""On-demand CLI runner for the profile-quality eval (feat-019).

    uv run poe eval-profile                         # run p1 on sample, save local details, diff
    uv run poe eval-profile --limit 5               # quick 5-film smoke run
    uv run poe eval-profile --prompt spike16        # A/B against spike 16's unanchored prompt
    uv run poe eval-profile --write-baseline        # overwrite evals/profile/baseline.json (p1)

Fetches/caches the ~30 TMDB bundles under gitignored `.cache/evals/profile_bundles.json`
(so raw TMDB text never enters git), calls `PydanticAIMovieProfiler.profile` on real
OpenAI `gpt-6-luna`, writes full details (including generated summaries for owner spot-check)
only to gitignored `.cache/evals/`, and writes only TMDB-terms-safe metrics to
`evals/profile/baseline.json`. Fails fast without `OPENAI_API_KEY` (and without `TMDB_API_KEY`
when any sample bundle is uncached).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

import httpx

REPO_ROOT: Final[Path] = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from evals.profile.runner import (  # noqa: E402
    SPIKE16_PROFILE_INSTRUCTIONS,
    compute_prompt_sha256,
    format_profile_comparison,
    format_profile_summary,
    load_profile_report,
    run_profile_eval,
    save_detailed_run,
    save_profile_report,
)
from evals.profile.schema import ProfileSample, load_profile_sample  # noqa: E402
from evals.profile.scorer import compare_profile_reports  # noqa: E402

from watch_tonight.domain.profiling import PROFILE_PROMPT_VERSION, ProfileInput  # noqa: E402
from watch_tonight.infra.llm import (  # noqa: E402
    PROFILE_INSTRUCTIONS,
    MissingApiKeyError,
    create_openai_movie_profiler,
)
from watch_tonight.infra.settings import Settings  # noqa: E402
from watch_tonight.infra.tmdb_mapping import profile_input_from_bundle  # noqa: E402

DEFAULT_SAMPLE_PATH: Final[Path] = REPO_ROOT / "evals" / "profile" / "sample.json"
DEFAULT_BASELINE_PATH: Final[Path] = REPO_ROOT / "evals" / "profile" / "baseline.json"
DEFAULT_CACHE_DIR: Final[Path] = REPO_ROOT / ".cache" / "evals"
DEFAULT_BUNDLE_CACHE: Final[Path] = DEFAULT_CACHE_DIR / "profile_bundles.json"
TMDB_MOVIE_URL: Final[str] = "https://api.themoviedb.org/3/movie/{id}"
TMDB_APPEND: Final[str] = "release_dates,keywords,credits"
TMDB_CONCURRENCY: Final[int] = 8


def _configure_utf8_streams() -> None:
    """Ensure non-ASCII titles print cleanly on Windows consoles (docs/conventions.md)."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run the offline profile-quality eval against OpenAI gpt-6-luna."
    )
    parser.add_argument(
        "--sample",
        type=Path,
        default=DEFAULT_SAMPLE_PATH,
        help="Path to owner-rated sample JSON (default: evals/profile/sample.json).",
    )
    parser.add_argument(
        "--bundle-cache",
        type=Path,
        default=DEFAULT_BUNDLE_CACHE,
        help="Local gitignored TMDB bundle cache (default: .cache/evals/profile_bundles.json).",
    )
    parser.add_argument(
        "--refresh-bundles",
        action="store_true",
        help="Re-fetch all sample TMDB bundles instead of reusing --bundle-cache.",
    )
    parser.add_argument(
        "--prompt",
        choices=("p1", "spike16"),
        default="p1",
        help="Prompt variant to run: production 'p1' or spike 16 unanchored 'spike16'.",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Path for local detailed run JSON (default: .cache/evals/profile_<prompt>_<ts>.json).",
    )
    parser.add_argument(
        "--compare",
        type=Path,
        default=DEFAULT_BASELINE_PATH,
        help="Committed baseline JSON to diff against when present.",
    )
    parser.add_argument(
        "--write-baseline",
        action="store_true",
        help="Overwrite evals/profile/baseline.json with TMDB-safe metrics (p1 full run only).",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Run only the first N sample movies (for quick smoke checks).",
    )
    parser.add_argument(
        "--concurrency",
        type=int,
        default=4,
        help="Maximum concurrent OpenAI profile() calls (default: 4).",
    )
    return parser


def _load_bundle_cache(path: Path) -> dict[int, dict[str, Any]]:
    if not path.exists():
        return {}
    raw: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return {int(k): v for k, v in raw.items() if isinstance(v, dict)}


def _save_bundle_cache(path: Path, bundles: dict[int, dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    serialized = {str(k): bundles[k] for k in sorted(bundles)}
    path.write_text(json.dumps(serialized, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


async def _fetch_tmdb_bundles(movie_ids: Sequence[int], api_key: str) -> dict[int, dict[str, Any]]:
    is_token = api_key.startswith("eyJ")
    headers = {"Authorization": f"Bearer {api_key}"} if is_token else {}
    params: dict[str, str] = {"append_to_response": TMDB_APPEND, "language": "en-US"}
    if not is_token:
        params["api_key"] = api_key

    gate = asyncio.Semaphore(TMDB_CONCURRENCY)
    fetched: dict[int, dict[str, Any]] = {}
    errors: list[str] = []

    async with httpx.AsyncClient(headers=headers, timeout=20.0) as client:

        async def _fetch_one(movie_id: int) -> None:
            async with gate:
                try:
                    response = await client.get(
                        TMDB_MOVIE_URL.format(id=movie_id),
                        params=params,
                    )
                except httpx.HTTPError as exc:
                    errors.append(f"TMDB {movie_id}: {type(exc).__name__}")
                    return
            if response.status_code == 200:
                fetched[movie_id] = response.json()
            else:
                errors.append(f"TMDB {movie_id}: HTTP {response.status_code}")

        await asyncio.gather(*(_fetch_one(mid) for mid in movie_ids))

    if errors:
        raise RuntimeError("Failed fetching TMDB bundles: " + "; ".join(errors[:5]))
    return fetched


async def _load_profile_inputs(
    sample: ProfileSample,
    *,
    cache_path: Path,
    refresh: bool,
    settings: Settings,
) -> dict[int, ProfileInput]:
    bundles = _load_bundle_cache(cache_path)
    missing_ids = (
        [m.id for m in sample.movies]
        if refresh
        else [m.id for m in sample.movies if m.id not in bundles]
    )
    if missing_ids:
        raw_tmdb_key = (
            settings.tmdb_api_key.get_secret_value().strip() if settings.tmdb_api_key else ""
        )
        if not raw_tmdb_key:
            raise RuntimeError(
                "TMDB_API_KEY is not set and "
                f"{len(missing_ids)} sample movie(s) are not cached in {cache_path}."
            )
        fetched = await _fetch_tmdb_bundles(missing_ids, raw_tmdb_key)
        bundles.update(fetched)
        _save_bundle_cache(cache_path, bundles)
    return {m.id: profile_input_from_bundle(bundles[m.id]) for m in sample.movies}


async def _run_async(args: argparse.Namespace) -> int:
    if args.limit is not None and args.limit < 1:
        print("Error: --limit must be >= 1.", file=sys.stderr)
        return 2
    if args.concurrency < 1:
        print("Error: --concurrency must be >= 1.", file=sys.stderr)
        return 2
    if args.write_baseline and args.limit is not None:
        print("Error: --write-baseline cannot be combined with --limit.", file=sys.stderr)
        return 2
    if args.write_baseline and args.prompt != "p1":
        print("Error: --write-baseline requires --prompt p1.", file=sys.stderr)
        return 2

    instructions = PROFILE_INSTRUCTIONS if args.prompt == "p1" else SPIKE16_PROFILE_INSTRUCTIONS
    prompt_version = PROFILE_PROMPT_VERSION if args.prompt == "p1" else "spike16-unanchored"

    settings = Settings()
    try:
        profiler = create_openai_movie_profiler(
            settings,
            instructions=instructions,
            prompt_version=prompt_version,
        )
    except MissingApiKeyError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    try:
        sample = load_profile_sample(args.sample)
        if args.limit is not None:
            sample = ProfileSample(
                schema_version=sample.schema_version,
                movies=sample.movies[: args.limit],
            )
        try:
            inputs_by_id = await _load_profile_inputs(
                sample,
                cache_path=args.bundle_cache,
                refresh=args.refresh_bundles,
                settings=settings,
            )
        except RuntimeError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1

        report, details = await run_profile_eval(
            sample,
            inputs_by_id,
            profiler,
            model_name=profiler.model_name,
            prompt_version=profiler.prompt_version,
            prompt_sha256=compute_prompt_sha256(instructions),
            concurrency=args.concurrency,
        )
    finally:
        await profiler.aclose()

    timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    detailed_path = args.output or (DEFAULT_CACHE_DIR / f"profile_{args.prompt}_{timestamp}.json")
    save_detailed_run(report, details, detailed_path)
    print(f"Wrote local detailed run (with summaries for spot-check) to {detailed_path}")

    if args.write_baseline:
        if report.error_movies > 0:
            print(
                f"Error: refusing to write baseline with {report.error_movies}/"
                f"{report.total_movies} errored movies.",
                file=sys.stderr,
            )
            return 1
        save_profile_report(report, DEFAULT_BASELINE_PATH)
        print(f"Wrote TMDB-safe baseline report to {DEFAULT_BASELINE_PATH}")

    print()
    print(format_profile_summary(report))

    if not args.write_baseline and args.compare is not None and args.compare.exists():
        baseline = load_profile_report(args.compare)
        comparison = compare_profile_reports(baseline, report)
        print()
        print(format_profile_comparison(comparison))

    return 0


def main(argv: Sequence[str] | None = None) -> int:
    _configure_utf8_streams()
    args = _build_parser().parse_args(argv)
    return asyncio.run(_run_async(args))


if __name__ == "__main__":
    raise SystemExit(main())
