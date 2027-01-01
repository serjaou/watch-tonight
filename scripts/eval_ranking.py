"""On-demand CLI for the ranking eval (feat-022, `docs/specs/22-ranking-evals.md`).

    uv run poe eval-ranking prepare        # step 2 once (intents.json), step 3 into the cache
    uv run poe eval-ranking label          # the judge labels every unlabelled top-25 film
    uv run poe eval-ranking sheet          # checkpoint 2: the shipped top 5 of 10 requests
    uv run poe eval-ranking import-sheet   # read the owner's verdicts into owner_check.json
    uv run poe eval-ranking report         # metrics, judge trust, ship rule, best grid
    uv run poe eval-ranking e2e            # step 5 on the shipped order, final 5 judged
    uv run poe eval-ranking report --write-report   # commit evals/ranking/report.json

`prepare` reads the database in `MONGODB_URI` (the cloud one: it's the only one with every
film embedded) and never writes to it. `prepare` (first run), `label` and `e2e` call OpenAI;
`label` stops before it would pass `--max-usd`. Never prints the URI or the key.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from collections.abc import Sequence
from dataclasses import asdict
from datetime import UTC, date, datetime
from pathlib import Path
from statistics import mean, quantiles
from typing import Final

REPO_ROOT: Final[Path] = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from evals.extraction.runner import compute_prompt_sha256  # noqa: E402
from evals.extraction.schema import load_golden_dataset  # noqa: E402
from evals.ranking.judge import (  # noqa: E402
    create_openai_relevance_judge,
    judge_prompt_sha256,
    label_pairs,
)
from evals.ranking.runner import (  # noqa: E402
    ALL_STREAMABLE_KEYS,
    TOP_N,
    Rankings,
    cached_candidates,
    grid_settings,
    rank_all,
    retrieve_all,
    standard_settings,
    understand_all,
    unlabelled_cards,
)
from evals.ranking.schema import (  # noqa: E402
    CandidateCache,
    IntentSet,
    LabelSet,
    OwnerCheck,
    OwnerPick,
    RequestSet,
    check_request_set,
    load_json,
    load_request_set,
    request_texts,
    save_json,
)
from evals.ranking.scorer import (  # noqa: E402
    EndToEnd,
    RankingEvalReport,
    SettingMetrics,
    choose_setting,
    hint_mismatches,
    judge_self_agreement,
    judge_trust_failures,
    no_era_wish,
    no_language_wish,
    owner_check_failures,
    owner_check_summary,
    score_setting,
    ship_verdict,
)
from evals.ranking.sheet import SheetError, parse_sheet, select_requests, write_sheet  # noqa: E402

from watch_tonight.domain.errors import LanguageModelError  # noqa: E402
from watch_tonight.domain.ranking import RANKING_WEIGHTS  # noqa: E402
from watch_tonight.infra.embedder import FastEmbedEmbedder  # noqa: E402
from watch_tonight.infra.llm import (  # noqa: E402
    UNDERSTAND_INSTRUCTIONS,
    MissingApiKeyError,
    create_openai_language_model,
)
from watch_tonight.infra.mongodb import MOVIES, MongoCatalogue, connect  # noqa: E402
from watch_tonight.infra.settings import Settings, is_local_mongodb  # noqa: E402

EVAL_DIR: Final[Path] = REPO_ROOT / "evals" / "ranking"
GOLDEN_PATH: Final[Path] = REPO_ROOT / "evals" / "extraction" / "golden.json"
REQUESTS_PATH: Final[Path] = EVAL_DIR / "requests.json"
INTENTS_PATH: Final[Path] = EVAL_DIR / "intents.json"
LABELS_PATH: Final[Path] = EVAL_DIR / "labels.json"
OWNER_CHECK_PATH: Final[Path] = EVAL_DIR / "owner_check.json"
REPORT_PATH: Final[Path] = EVAL_DIR / "report.json"
CACHE_DIR: Final[Path] = REPO_ROOT / ".cache" / "evals" / "ranking"
CANDIDATES_PATH: Final[Path] = CACHE_DIR / "candidates.json"
SHEET_PATH: Final[Path] = CACHE_DIR / "top5_sheet.md"
END_TO_END_PATH: Final[Path] = CACHE_DIR / "end_to_end.json"
MIN_FILMS_WITH_VECTOR: Final[int] = 10_000  # spec 22: stop on a partly embedded database


class EvalError(Exception):
    """A problem the owner must fix before the eval can run; printed without a traceback."""


def _configure_utf8_streams() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8")


def _current_year() -> int:
    return datetime.now(UTC).year


def _load_requests() -> tuple[RequestSet, dict[str, str]]:
    requests = load_request_set(REQUESTS_PATH)
    golden = load_golden_dataset(GOLDEN_PATH)
    problems = check_request_set(requests, golden)
    if problems:
        raise EvalError("requests.json: " + "; ".join(problems))
    return requests, request_texts(requests, golden)


def _require(path: Path, hint: str) -> None:
    if not path.exists():
        raise EvalError(f"{path.relative_to(REPO_ROOT)} is missing: {hint}")


def _labels() -> LabelSet | None:
    return load_json(LabelSet, LABELS_PATH) if LABELS_PATH.exists() else None


# --- prepare -------------------------------------------------------------------------------


async def _intents(texts: dict[str, str], settings: Settings, *, refresh: bool) -> IntentSet:
    prompt_sha = compute_prompt_sha256(UNDERSTAND_INSTRUCTIONS)
    current = load_json(IntentSet, INTENTS_PATH) if INTENTS_PATH.exists() else None
    if current and not refresh and current.prompt_sha256 == prompt_sha:
        missing = {r: t for r, t in texts.items() if r not in current.intents}
    else:
        current, missing = None, dict(texts)
    if not missing and current is not None:
        print(f"Step 2: reusing {len(current.intents)} intents from intents.json")
        return current
    llm = create_openai_language_model(settings)
    try:
        print(f"Step 2: understanding {len(missing)} requests on {llm.model_name}...")
        outcome = await understand_all(missing, llm)
    finally:
        await llm.aclose()
    if outcome.errors:
        raise EvalError(f"Step 2 failed for {sorted(outcome.errors)}: {outcome.errors}")
    intents = {**(current.intents if current else {}), **outcome.intents}
    result = IntentSet(
        model=llm.model_name,
        prompt_sha256=prompt_sha,
        created_at_utc=datetime.now(UTC).isoformat(timespec="seconds"),
        cost_usd=round((current.cost_usd if current else 0.0) + outcome.cost_usd, 8),
        intents={r: intents[r] for r in texts},
    )
    save_json(result, INTENTS_PATH)
    print(f"Step 2: saved {len(result.intents)} intents (spent ${outcome.cost_usd:.6f})")
    return result


def _percentiles(values: Sequence[float]) -> dict[str, float]:
    cuts = quantiles(values, n=100, method="inclusive")
    return {
        "p01": cuts[0],
        "p05": cuts[4],
        "p50": cuts[49],
        "p90": cuts[89],
        "p99": cuts[98],
        "max": max(values),
    }


async def prepare(args: argparse.Namespace) -> int:
    settings = Settings()
    _, texts = _load_requests()
    intents = await _intents(texts, settings, refresh=args.refresh_intents)

    uri = settings.mongodb_uri.get_secret_value()
    where = "local" if is_local_mongodb(uri) else "cloud"
    client = connect(uri, operation_timeout_ms=120_000)
    try:
        database = client[settings.mongodb_database]
        movies = database[MOVIES]
        films = await movies.count_documents({})
        with_vector = {"embedding.0": {"$exists": True}}
        films_with_vector = await movies.count_documents(with_vector)
        print(f"Database ({where}): {films} films, {films_with_vector} with a vector")
        if films_with_vector < MIN_FILMS_WITH_VECTOR:
            raise EvalError(
                f"only {films_with_vector} films have a vector (need {MIN_FILMS_WITH_VECTOR}): "
                "point MONGODB_URI at the cloud database"
            )
        catalogue = MongoCatalogue(database)
        embedder = FastEmbedEmbedder(
            settings.embedding_cache_dir, threads=settings.embedding_threads
        )
        models = await catalogue.embedding_models()
        if models != {embedder.model_name}:
            raise EvalError(f"film vectors come from {models}, queries from {embedder.model_name}")
        no_quality = await movies.count_documents({**with_vector, "quality_score": None})
        cursor = movies.find(
            {**with_vector, "tmdb_popularity": {"$ne": None}},
            {"tmdb_popularity": 1, "_id": 0},
        )
        popularity = [float(d["tmdb_popularity"]) async for d in cursor]

        print(f"Step 3: searching {len(intents.intents)} requests (K = 150, every service)...")
        found = await retrieve_all(
            intents.intents,
            embedder,
            catalogue,
            on_done=lambda r, n: print(f"  {r}: {n} candidates"),
        )
    finally:
        await client.close()

    cache = CandidateCache(
        created_at_utc=datetime.now(UTC).isoformat(timespec="seconds"),
        database=where,
        films=films,
        films_with_vector=films_with_vector,
        embedding_model=embedder.model_name,
        films_without_quality=no_quality,
        popularity_percentiles=_percentiles(popularity),
        streamable_keys=ALL_STREAMABLE_KEYS,
        movies={c.movie.id: c.movie for cands in found.values() for c in cands},
        candidates={r: [(c.movie.id, c.score) for c in cands] for r, cands in found.items()},
    )
    save_json(cache, CANDIDATES_PATH)
    _print_scale_evidence(cache)
    return 0


def _print_scale_evidence(cache: CandidateCache) -> None:
    every = [cos for cands in cache.candidates.values() for _, cos in cands]
    top1 = [cands[0][1] for cands in cache.candidates.values() if cands]
    print(f"Saved {len(cache.movies)} films to {CANDIDATES_PATH.relative_to(REPO_ROOT)}")
    print("Evidence for the fixed scales (spec 22, design notes):")
    print(f"  cosine, all candidates: {_fmt(_percentiles(every))}")
    print(f"  cosine, top-1 per request: min {min(top1):.4f}, max {max(top1):.4f}")
    print(f"  TMDB popularity (films with a vector): {_fmt(cache.popularity_percentiles)}")
    print(f"  films with a vector but no quality_score: {cache.films_without_quality}")


def _fmt(values: dict[str, float]) -> str:
    return ", ".join(f"{k} {v:.4f}" for k, v in values.items())


# --- label ---------------------------------------------------------------------------------


def _rankings(*, with_grid: bool) -> tuple[Rankings, CandidateCache, IntentSet]:
    _require(CANDIDATES_PATH, "run `uv run poe eval-ranking prepare` first")
    cache = load_json(CandidateCache, CANDIDATES_PATH)
    intents = load_json(IntentSet, INTENTS_PATH)
    settings = standard_settings()
    if with_grid:
        settings += grid_settings()[0]
    return rank_all(settings, intents.intents, cache, current_year=_current_year()), cache, intents


async def label(args: argparse.Namespace) -> int:
    _, texts = _load_requests()
    rankings, _, _ = _rankings(with_grid=not args.standard_only)
    existing = _labels()
    prompt_sha = judge_prompt_sha256()
    if existing and existing.judge_prompt_sha256 != prompt_sha:
        print("The judge prompt changed: the cached labels are dropped and asked again.")
    pending = unlabelled_cards(rankings, existing)
    pairs = sum(len(c) for c in pending.values())
    print(f"Unlabelled pairs in any top {TOP_N}: {pairs} over {len(pending)} requests")
    if not pairs:
        return 0
    judge = create_openai_relevance_judge(Settings())
    try:
        outcome = await label_pairs(
            judge,
            texts=texts,
            cards=pending,
            existing=existing,
            prompt_sha256=prompt_sha,
            max_usd=args.max_usd,
        )
    finally:
        await judge.aclose()
    save_json(outcome.labels, LABELS_PATH)
    print(
        f"Judge: {outcome.calls} calls ({outcome.failed_calls} failed), "
        f"{outcome.new_pairs} new pairs, {outcome.incomplete_pairs} incomplete, "
        f"spent ${outcome.cost_usd:.6f} (estimate ${outcome.estimated_usd:.6f}; "
        f"all runs ${outcome.labels.cost_usd:.6f})"
    )
    for error in outcome.errors[:5]:
        print(f"  error: {error}")
    if outcome.stopped_by_cost_guard:
        print(f"Stopped by the cost guard (--max-usd {args.max_usd}).", file=sys.stderr)
        return 1
    return 0


# --- sheet and import-sheet ----------------------------------------------------------------


def sheet(args: argparse.Namespace) -> int:
    requests, texts = _load_requests()
    rankings, _, _ = _rankings(with_grid=False)
    labels = _labels()
    by_pair = labels.by_pair() if labels else {}
    shipped = rankings["shipped"]
    chosen = select_requests(requests, count=args.requests, seed=args.seed)
    top5 = {r: list(shipped[r][:5]) for r in chosen}
    unlabelled = [
        f"{r}/{m.id}" for r, films in top5.items() for m in films if (r, m.id) not in by_pair
    ]
    if unlabelled:
        raise EvalError(
            f"{len(unlabelled)} of these films have no label: run `uv run poe eval-ranking label`"
        )
    SHEET_PATH.parent.mkdir(parents=True, exist_ok=True)
    SHEET_PATH.write_text(write_sheet(chosen, top5=top5, texts=texts), encoding="utf-8")
    print(f"Wrote the shipped top 5 of {len(chosen)} requests to {SHEET_PATH}: {chosen}")
    return 0


def import_sheet(_: argparse.Namespace) -> int:
    _require(SHEET_PATH, "run `uv run poe eval-ranking sheet` first")
    try:
        parsed = parse_sheet(SHEET_PATH.read_text(encoding="utf-8"))
    except SheetError as error:
        raise EvalError(str(error)) from error
    cache = load_json(CandidateCache, CANDIDATES_PATH)
    picks = [
        OwnerPick(
            request_id=p.request_id,
            film_id=p.film_id,
            title=cache.movies[p.film_id].title if p.film_id in cache.movies else "?",
            verdict=p.verdict,
            comment=p.comment,
        )
        for p in parsed
    ]
    check = OwnerCheck(rated_on=date.today().isoformat(), setting="shipped", picks=picks)
    save_json(check, OWNER_CHECK_PATH)
    summary = owner_check_summary(check)
    print(f"Saved {len(picks)} verdicts to {OWNER_CHECK_PATH.relative_to(REPO_ROOT)}")
    print(summary.model_dump_json(indent=2))
    failures = owner_check_failures(summary)
    print("Owner check passed." if not failures else f"Owner check NOT passed: {failures}")
    return 0


# --- report and e2e ------------------------------------------------------------------------


def _metrics(
    rankings: Rankings, labels: LabelSet | None, easy: set[str], intents: IntentSet
) -> list[SettingMetrics]:
    by_pair = {k: p.label for k, p in (labels.by_pair() if labels else {}).items()}
    era_ids, language_ids = no_era_wish(intents.intents), no_language_wish(intents.intents)
    return [
        score_setting(
            name,
            by_request,
            by_pair,
            easy,
            current_year=_current_year(),
            no_era_wish_ids=era_ids,
            no_language_ids=language_ids,
        )
        for name, by_request in rankings.items()
    ]


def _row(m: SettingMetrics) -> str:
    def f(value: float | None) -> str:
        return "  n/a" if value is None else f"{value:5.3f}"

    rel = " ".join(f(m.relevance_at[k]) for k in (5, 10, 15, 25))
    return (
        f"{m.name:<32} rel@5/10/15/25 {rel} | fit@5 {f(m.fit_rate_at[5])} | "
        f"quality@5 {f(m.quality_at_5)} | popularity@5 {f(m.popularity_at_5)} | "
        f"old {f(m.old_share)} | non-English {f(m.non_english_share)} | "
        f"demanding-in-easy {m.demanding_in_easy} | "
        f"unlabelled top5/25 {m.unlabelled_top5}/{m.unlabelled_top25}"
    )


def _owner_failures(owner: OwnerCheck | None, shipped: SettingMetrics) -> list[str]:
    if owner is None:
        return ["no owner_check.json: run `sheet`, then `import-sheet`"]
    failures = owner_check_failures(owner_check_summary(owner))
    checked = owner.top5_by_request()
    if any(shipped.per_request[r].top5 != films for r, films in checked.items()):
        failures.append("the owner checked another order: run `sheet` again")
    return failures


def report(args: argparse.Namespace) -> int:
    requests, _ = _load_requests()
    rankings, cache, intents = _rankings(with_grid=True)
    labels = _labels()
    metrics = _metrics(rankings, labels, requests.easy_ids(), intents)
    by_name = {m.name: m for m in metrics}
    standard = [m for m in metrics if not m.name.startswith("grid_")]
    grid = [m for m in metrics if m.name.startswith("grid_")]
    print("Settings:")
    for m in standard:
        print("  " + _row(m))
    grid_names, distance = grid_settings()
    best = choose_setting(grid, by_name["today"], distance)
    print(f"Grid: {len(grid)} settings; chosen by the tuning rule: {best}")
    top = sorted(grid, key=lambda m: -(m.relevance_at[5] or 0.0))[: args.top]
    for m in [*top, *([by_name[best]] if best and by_name[best] not in top else [])]:
        print("  " + _row(m))

    owner = load_json(OwnerCheck, OWNER_CHECK_PATH) if OWNER_CHECK_PATH.exists() else None
    self_agreement = judge_self_agreement(labels) if labels else None
    trust = judge_trust_failures(self_agreement) if self_agreement else ["no labels.json"]
    owner_failures = _owner_failures(owner, by_name["shipped"])
    verdict = ship_verdict(by_name["shipped"], by_name["today"])
    mismatches = hint_mismatches(requests, intents.intents)
    end_to_end = load_json(EndToEnd, END_TO_END_PATH) if END_TO_END_PATH.exists() else None
    print(f"Judge self-agreement: {self_agreement}")
    print("Judge trusted." if not trust else f"Judge NOT trusted: {trust}")
    print(f"Owner check: {owner_check_summary(owner) if owner else None}")
    print("Owner check passed." if not owner_failures else f"Owner check: {owner_failures}")
    print(f"Ship rule (shipped vs today): {verdict}")
    print(f"Hint mismatches ({len(mismatches)}): {[m.model_dump() for m in mismatches]}")
    print(f"End to end: {end_to_end}")

    if not args.write_report:
        return 0
    if labels is None or owner is None or self_agreement is None:
        raise EvalError("--write-report needs labels.json and owner_check.json")
    report_doc = RankingEvalReport(
        run_at_utc=datetime.now(UTC).isoformat(timespec="seconds"),
        database=cache.database,
        films=cache.films,
        films_with_vector=cache.films_with_vector,
        embedding_model=cache.embedding_model,
        current_year=_current_year(),
        requests=len(requests.requests),
        intents_model=intents.model,
        intents_prompt_sha256=intents.prompt_sha256,
        judge_model=labels.judge_model,
        judge_prompt_sha256=labels.judge_prompt_sha256,
        shipped_weights=asdict(RANKING_WEIGHTS),
        settings=[*standard, by_name[best]] if best else standard,
        chosen_setting=best,
        self_agreement=self_agreement,
        judge_trust_failures=trust,
        owner_check=owner_check_summary(owner),
        owner_check_failures=owner_failures,
        ship=verdict,
        hint_mismatches=mismatches,
        cost_usd={
            "step2": intents.cost_usd,
            "judge": labels.cost_usd,
            "end_to_end": end_to_end.cost_usd if end_to_end else 0.0,
        },
        end_to_end=end_to_end,
    )
    save_json(report_doc, REPORT_PATH)
    print(f"Wrote {REPORT_PATH.relative_to(REPO_ROOT)} ({len(grid_names)} grid settings tried)")
    return 0


async def e2e(_: argparse.Namespace) -> int:
    rankings, cache, intents = _rankings(with_grid=False)
    labels = _labels()
    by_pair = {k: p.label for k, p in (labels.by_pair() if labels else {}).items()}
    shipped = rankings["shipped"]
    llm = create_openai_language_model(Settings())
    final_scores: list[float] = []
    step4_scores: list[float] = []
    without: list[str] = []
    unlabelled = 0
    cost = 0.0
    try:
        for request_id, ranked in shipped.items():
            ids = {m.id for m in ranked}
            candidates = [c for c in cached_candidates(cache, request_id) if c.movie.id in ids]
            candidates.sort(key=lambda c: [m.id for m in ranked].index(c.movie.id))
            try:
                pitches = await llm.pick_and_pitch(intents.intents[request_id], candidates)
            except LanguageModelError as error:
                cost += error.usage.cost_usd
                without.append(request_id)
                continue
            cost += pitches.usage.cost_usd
            picks = [p.movie_id for p in pitches.picks]
            known = [by_pair[(request_id, i)] for i in picks if (request_id, i) in by_pair]
            unlabelled += len(picks) - len(known)
            step4 = [
                by_pair[(request_id, m.id)] for m in ranked[:5] if (request_id, m.id) in by_pair
            ]
            if known and step4:
                final_scores.append(mean(known))
                step4_scores.append(mean(step4))
            print(f"  {request_id}: final {known}, step-4 top 5 {step4}")
    finally:
        await llm.aclose()
    result = EndToEnd(
        requests=len(shipped),
        final5_relevance_at_5=mean(final_scores) if final_scores else None,
        step4_relevance_at_5=mean(step4_scores) if step4_scores else None,
        without_pitches=without,
        unlabelled=unlabelled,
        cost_usd=round(cost, 8),
    )
    save_json(result, END_TO_END_PATH)
    print(result.model_dump_json(indent=2))
    return 0


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="The ranking eval (feat-022).")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("prepare", help="step 2 once and step 3 into the cache")
    p.add_argument("--refresh-intents", action="store_true", help="ask step 2 again")
    p = sub.add_parser("label", help="label unlabelled top-25 films with the judge")
    p.add_argument("--max-usd", type=float, default=0.50, help="cost guard (default 0.50)")
    p.add_argument("--standard-only", action="store_true", help="skip the grid settings")
    p = sub.add_parser("sheet", help="write the shipped top 5 of 10 requests for the owner")
    p.add_argument("--requests", type=int, default=10)
    p.add_argument("--seed", type=int, default=0)
    sub.add_parser("import-sheet", help="read the owner's verdicts into owner_check.json")
    p = sub.add_parser("report", help="metrics, judge trust, owner check, ship rule")
    p.add_argument("--write-report", action="store_true", help="write evals/ranking/report.json")
    p.add_argument("--top", type=int, default=8, help="grid rows to print")
    sub.add_parser("e2e", help="step 5 on the shipped order, final 5 judged")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    _configure_utf8_streams()
    args = _parser().parse_args(argv)
    commands = {
        "prepare": lambda: asyncio.run(prepare(args)),
        "label": lambda: asyncio.run(label(args)),
        "sheet": lambda: sheet(args),
        "import-sheet": lambda: import_sheet(args),
        "report": lambda: report(args),
        "e2e": lambda: asyncio.run(e2e(args)),
    }
    try:
        return commands[args.command]()
    except (EvalError, MissingApiKeyError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
