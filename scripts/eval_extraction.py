"""On-demand CLI runner for the constraint-extraction eval (feat-032).

    uv run poe eval-extraction                      # run golden set, save to .cache/evals/, diff
    uv run poe eval-extraction --limit 5            # quick 5-case smoke run
    uv run poe eval-extraction --write-baseline     # overwrite evals/extraction/baseline.json

Calls step 2 (`PydanticAILanguageModel.understand`) directly against OpenAI `gpt-6-luna`
with no database or embedder. Fails fast if `OPENAI_API_KEY` is unset. Report-only: exits 0
when the run finishes cleanly, regardless of accuracy score.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Final

REPO_ROOT: Final[Path] = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from evals.extraction.runner import (  # noqa: E402
    compute_prompt_sha256,
    format_comparison,
    format_report_summary,
    load_report,
    run_extraction_eval,
    save_report,
)
from evals.extraction.schema import GoldenDataset, load_golden_dataset  # noqa: E402
from evals.extraction.scorer import compare_reports  # noqa: E402

from watch_tonight.infra.llm import (  # noqa: E402
    UNDERSTAND_INSTRUCTIONS,
    MissingApiKeyError,
    create_openai_language_model,
)
from watch_tonight.infra.settings import Settings  # noqa: E402

DEFAULT_GOLDEN_PATH: Final[Path] = REPO_ROOT / "evals" / "extraction" / "golden.json"
DEFAULT_BASELINE_PATH: Final[Path] = REPO_ROOT / "evals" / "extraction" / "baseline.json"
DEFAULT_CACHE_DIR: Final[Path] = REPO_ROOT / ".cache" / "evals"


def _configure_utf8_streams() -> None:
    """Ensure non-ASCII prompts print cleanly on Windows consoles (docs/conventions.md)."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8")


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Run the step-2 constraint-extraction eval against OpenAI gpt-6-luna."
    )
    parser.add_argument(
        "--golden",
        type=Path,
        default=DEFAULT_GOLDEN_PATH,
        help="Path to golden dataset JSON (default: evals/extraction/golden.json).",
    )
    parser.add_argument(
        "--output",
        type=Path,
        default=None,
        help="Path to write the JSON run report (default: .cache/evals/extraction_<ts>.json).",
    )
    parser.add_argument(
        "--compare",
        type=Path,
        default=DEFAULT_BASELINE_PATH,
        help=(
            "Baseline JSON to compare against when present "
            "(default: evals/extraction/baseline.json)."
        ),
    )
    parser.add_argument(
        "--write-baseline",
        action="store_true",
        help="Overwrite evals/extraction/baseline.json with this run (disallowed with --limit).",
    )
    parser.add_argument(
        "--limit",
        type=int,
        default=None,
        help="Run only the first N cases (for quick smoke checks).",
    )
    parser.add_argument(
        "--concurrency",
        type=int,
        default=4,
        help="Maximum concurrent OpenAI understand() calls (default: 4).",
    )
    return parser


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

    settings = Settings()
    try:
        llm = create_openai_language_model(settings)
    except MissingApiKeyError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    try:
        dataset = load_golden_dataset(args.golden)
        if args.limit is not None:
            dataset = GoldenDataset(
                schema_version=dataset.schema_version,
                cases=dataset.cases[: args.limit],
            )
        report = await run_extraction_eval(
            dataset,
            llm,
            model_name=llm.model_name,
            prompt_sha256=compute_prompt_sha256(UNDERSTAND_INSTRUCTIONS),
            concurrency=args.concurrency,
        )
    finally:
        await llm.aclose()

    if args.write_baseline:
        if report.error_cases > 0:
            print(
                f"Error: refusing to write baseline with {report.error_cases}/"
                f"{report.total_cases} errored cases.",
                file=sys.stderr,
            )
            return 1
        baseline_target = args.output or DEFAULT_BASELINE_PATH
        save_report(report, baseline_target)
        print(f"Wrote baseline report to {baseline_target}")
    else:
        timestamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        output_path = args.output or (DEFAULT_CACHE_DIR / f"extraction_{timestamp}.json")
        save_report(report, output_path)
        print(f"Wrote run report to {output_path}")

    print()
    print(format_report_summary(report))

    if not args.write_baseline and args.compare is not None and args.compare.exists():
        baseline = load_report(args.compare)
        comparison = compare_reports(baseline, report)
        print()
        print(format_comparison(comparison))

    return 0


def main(argv: Sequence[str] | None = None) -> int:
    _configure_utf8_streams()
    args = _build_parser().parse_args(argv)
    return asyncio.run(_run_async(args))


if __name__ == "__main__":
    raise SystemExit(main())
