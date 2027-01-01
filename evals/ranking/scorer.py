"""Metrics, judge trust, the owner's check and the ship rule of the ranking eval (feat-022).
Pure functions.

Definitions (spec 22, "Acceptance tests" 5 and 6):
- **Relevance at k:** for each request, the mean judged label (0-2) of its top k films; then
  the mean over requests. Films without a label are left out and counted separately.
- **Fit rate at k:** the share of labelled top-k films the judge rated 1 or 2.
- **Quality at 5:** for each request, the mean `quality_score` of its top 5; then the mean.
- **Demanding in easy:** films with `viewing_effort: demanding` in the top 5 of requests
  tagged `easy`, summed.
- **Old share:** films over 30 years old, as a share of the top-5 places of requests with
  `modern_default` and no year limit (the owner found the top 5 "too old", 2027-01-01).
- **Judge trust:** the judge gives the same "fits (1 or 2) vs doesn't fit (0)" answer in all
  3 repetitions for at least 80% of its pairs.
- **The owner's check:** at least 10 requests' final top 5, and at least 80% of those films
  marked good pick or fine.
- **Ship rule:** against today's order, relevance at 5 no more than 0.05 lower, quality at 5
  higher, no demanding film in an easy request's top 5, no unlabelled film in any top 5, and
  an old share of at most 10%.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from statistics import mean, median
from typing import Any, Final, Literal

from pydantic import BaseModel, ConfigDict

from evals.ranking.schema import LabelSet, OwnerCheck, RequestSet
from watch_tonight.domain.intent import QueryIntent
from watch_tonight.domain.movie import Movie

RANK_DEPTHS: Final[tuple[int, ...]] = (5, 10, 15, 25)
RELEVANCE_MARGIN: Final[float] = 0.05  # judge noise allowance on the 0-2 scale (owner, spec 22)
QUALITY_MARGIN: Final[float] = 0.05  # top-5 rating differences this small don't count
MIN_FIT_SELF_AGREEMENT: Final[float] = 0.80
MIN_OWNER_REQUESTS: Final[int] = 10
MIN_GOOD_OR_FINE: Final[float] = 0.80
OLD_FILM_YEARS: Final[int] = 30
MAX_OLD_SHARE: Final[float] = 0.10

Labels = Mapping[tuple[str, int], int]  # (request ID, film ID) → label


def no_era_wish(intents: Mapping[str, QueryIntent]) -> set[str]:
    """Requests where an old film wasn't asked for: `modern_default` and no year limit."""
    return {
        request_id
        for request_id, intent in intents.items()
        if intent.era_mode == "modern_default" and intent.year_max is None
    }


def no_language_wish(intents: Mapping[str, QueryIntent]) -> set[str]:
    return {request_id for request_id, intent in intents.items() if not intent.original_languages}


class RequestMetrics(BaseModel):
    model_config = ConfigDict(frozen=True)

    top5: list[int]
    relevance_at_5: float | None
    quality_at_5: float | None
    demanding_in_top5: int


class SettingMetrics(BaseModel):
    model_config = ConfigDict(frozen=True)

    name: str
    relevance_at: dict[int, float | None]
    fit_rate_at: dict[int, float | None]
    quality_at_5: float | None
    popularity_at_5: float | None  # the median TMDB popularity of every top-5 film
    demanding_in_easy: int
    old_share: float | None  # over the top-5 places of `no_era_wish` requests
    non_english_share: float | None  # over the top-5 places of `no_language_wish` requests
    unlabelled_top5: int
    unlabelled_top25: int
    per_request: dict[str, RequestMetrics]


def _mean(values: Sequence[float]) -> float | None:
    return mean(values) if values else None


def _share(hits: int, places: int) -> float | None:
    return hits / places if places else None


def score_setting(
    name: str,
    rankings: Mapping[str, Sequence[Movie]],
    labels: Labels,
    easy_ids: Collection[str],
    *,
    current_year: int,
    no_era_wish_ids: Collection[str] = (),
    no_language_ids: Collection[str] = (),
) -> SettingMetrics:
    """Score one ranking setting: `rankings` maps a request ID to its ranked films."""
    relevance: dict[int, list[float]] = {k: [] for k in RANK_DEPTHS}
    fit: dict[int, list[float]] = {k: [] for k in RANK_DEPTHS}
    qualities: list[float] = []
    popularities: list[float] = []
    per_request: dict[str, RequestMetrics] = {}
    demanding_in_easy = unlabelled_top5 = unlabelled_top25 = 0
    old = era_places = non_english = language_places = 0
    for request_id, ranked in rankings.items():
        for k in RANK_DEPTHS:
            known = [labels[(request_id, m.id)] for m in ranked[:k] if (request_id, m.id) in labels]
            if known:
                relevance[k].append(mean(known))
                fit[k].append(mean(1.0 if label >= 1 else 0.0 for label in known))
        top5 = list(ranked[:5])
        top5_labels = [labels[(request_id, m.id)] for m in top5 if (request_id, m.id) in labels]
        top5_quality = [m.quality_score for m in top5 if m.quality_score is not None]
        popularities.extend(m.tmdb_popularity for m in top5 if m.tmdb_popularity is not None)
        demanding = sum(1 for m in top5 if m.profile.viewing_effort == "demanding")
        quality = _mean(top5_quality)
        if quality is not None:
            qualities.append(quality)
        if request_id in easy_ids:
            demanding_in_easy += demanding
        if request_id in no_era_wish_ids:
            era_places += len(top5)
            old += sum(1 for m in top5 if current_year - m.year > OLD_FILM_YEARS)
        if request_id in no_language_ids:
            language_places += len(top5)
            non_english += sum(1 for m in top5 if m.original_language != "en")
        unlabelled_top5 += len(top5) - len(top5_labels)
        unlabelled_top25 += sum(1 for m in ranked[:25] if (request_id, m.id) not in labels)
        per_request[request_id] = RequestMetrics(
            top5=[m.id for m in top5],
            relevance_at_5=_mean(top5_labels),
            quality_at_5=quality,
            demanding_in_top5=demanding,
        )
    return SettingMetrics(
        name=name,
        relevance_at={k: _mean(v) for k, v in relevance.items()},
        fit_rate_at={k: _mean(v) for k, v in fit.items()},
        quality_at_5=_mean(qualities),
        popularity_at_5=median(popularities) if popularities else None,
        demanding_in_easy=demanding_in_easy,
        old_share=_share(old, era_places),
        non_english_share=_share(non_english, language_places),
        unlabelled_top5=unlabelled_top5,
        unlabelled_top25=unlabelled_top25,
        per_request=per_request,
    )


# --- The judge -----------------------------------------------------------------------------


class SelfAgreement(BaseModel):
    """How often the judge's 3 votes on a pair agree: its run-to-run noise."""

    model_config = ConfigDict(frozen=True)

    pairs: int
    unanimous_rate: float | None
    fit_unanimous_rate: float | None  # all 3 votes on the same side of fits/doesn't fit
    vote_pair_agreement: float | None  # share of vote pairs that match, like spike 16's 74%


def judge_self_agreement(labels: LabelSet) -> SelfAgreement:
    votes = [p.votes for p in labels.labels]
    if not votes:
        return SelfAgreement(
            pairs=0, unanimous_rate=None, fit_unanimous_rate=None, vote_pair_agreement=None
        )
    matches: list[float] = []
    for v in votes:
        matches.extend(
            1.0 if v[i] == v[j] else 0.0 for i in range(len(v)) for j in range(i + 1, len(v))
        )
    return SelfAgreement(
        pairs=len(votes),
        unanimous_rate=mean(1.0 if len(set(v)) == 1 else 0.0 for v in votes),
        fit_unanimous_rate=mean(1.0 if len({x >= 1 for x in v}) == 1 else 0.0 for v in votes),
        vote_pair_agreement=mean(matches),
    )


def judge_trust_failures(self_agreement: SelfAgreement) -> list[str]:
    """Why the judge's labels can't be trusted yet; empty when they can (spec 22, test 5)."""
    rate = self_agreement.fit_unanimous_rate
    if rate is None or rate < MIN_FIT_SELF_AGREEMENT:
        return [f"fit self-agreement {rate} (min {MIN_FIT_SELF_AGREEMENT})"]
    return []


# --- The owner's check ---------------------------------------------------------------------


class OwnerCheckSummary(BaseModel):
    model_config = ConfigDict(frozen=True)

    setting: str
    requests: int
    films: int
    good: int
    fine: int
    wrong: int
    good_or_fine_rate: float | None
    wrong_picks: list[str]  # "request/film title: comment"


def owner_check_summary(check: OwnerCheck) -> OwnerCheckSummary:
    picks = check.picks
    counts = {v: sum(1 for p in picks if p.verdict == v) for v in ("good", "fine", "wrong")}
    return OwnerCheckSummary(
        setting=check.setting,
        requests=len(check.top5_by_request()),
        films=len(picks),
        good=counts["good"],
        fine=counts["fine"],
        wrong=counts["wrong"],
        good_or_fine_rate=_share(counts["good"] + counts["fine"], len(picks)),
        wrong_picks=[
            f"{p.request_id}/{p.title}" + (f": {p.comment}" if p.comment else "")
            for p in picks
            if p.verdict == "wrong"
        ],
    )


def owner_check_failures(summary: OwnerCheckSummary) -> list[str]:
    failures: list[str] = []
    if summary.requests < MIN_OWNER_REQUESTS:
        failures.append(
            f"the owner checked {summary.requests} requests (need {MIN_OWNER_REQUESTS})"
        )
    rate = summary.good_or_fine_rate
    if rate is None or rate < MIN_GOOD_OR_FINE:
        failures.append(f"good or fine {rate} (min {MIN_GOOD_OR_FINE})")
    return failures


# --- The ship rule -------------------------------------------------------------------------


class ShipVerdict(BaseModel):
    model_config = ConfigDict(frozen=True)

    candidate: str
    baseline: str
    relevance_at_5_delta: float | None
    quality_at_5_delta: float | None
    demanding_in_easy: int
    unlabelled_top5: int
    old_share: float | None
    passed: bool
    failures: list[str]


def ship_verdict(
    candidate: SettingMetrics, baseline: SettingMetrics, *, margin: float = RELEVANCE_MARGIN
) -> ShipVerdict:
    failures: list[str] = []
    cand_rel, base_rel = candidate.relevance_at[5], baseline.relevance_at[5]
    rel_delta = None if cand_rel is None or base_rel is None else cand_rel - base_rel
    if rel_delta is None or rel_delta < -margin:
        failures.append(f"relevance at 5 is {rel_delta} against {baseline.name} (min -{margin})")
    cand_q, base_q = candidate.quality_at_5, baseline.quality_at_5
    q_delta = None if cand_q is None or base_q is None else cand_q - base_q
    if q_delta is None or q_delta <= 0:
        failures.append(f"quality at 5 is {q_delta} against {baseline.name} (must be higher)")
    if candidate.demanding_in_easy:
        failures.append(f"{candidate.demanding_in_easy} demanding films in easy requests' top 5")
    if candidate.unlabelled_top5:
        failures.append(f"{candidate.unlabelled_top5} unlabelled films in the top 5")
    # No request without an era wish means nothing to check (share None).
    if candidate.old_share is not None and candidate.old_share > MAX_OLD_SHARE:
        failures.append(
            f"old films fill {candidate.old_share:.3f} of the top 5 (max {MAX_OLD_SHARE})"
        )
    return ShipVerdict(
        candidate=candidate.name,
        baseline=baseline.name,
        relevance_at_5_delta=rel_delta,
        quality_at_5_delta=q_delta,
        demanding_in_easy=candidate.demanding_in_easy,
        unlabelled_top5=candidate.unlabelled_top5,
        old_share=candidate.old_share,
        passed=not failures,
        failures=failures,
    )


def choose_setting(
    settings: Sequence[SettingMetrics],
    baseline: SettingMetrics,
    distance_to_start: Mapping[str, float],
    *,
    margin: float = RELEVANCE_MARGIN,
    quality_margin: float = QUALITY_MARGIN,
) -> str | None:
    """The tuning rule (spec 22, "Tuning"; owner, 2027-01-01): among the settings that pass
    the ship rule, keep those within `margin` of the best relevance at 5, then those within
    `quality_margin` of the best quality at 5 among them, and pick the most popular (median
    top-5 popularity). A tie goes to the one closest to spike 16's starting weights."""
    passing = [s for s in settings if ship_verdict(s, baseline, margin=margin).passed]
    if not passing:
        return None
    best = max(s.relevance_at[5] or 0.0 for s in passing)
    near = [s for s in passing if (s.relevance_at[5] or 0.0) >= best - margin]
    best_quality = max(s.quality_at_5 or 0.0 for s in near)
    rated = [s for s in near if (s.quality_at_5 or 0.0) >= best_quality - quality_margin]
    return min(
        rated, key=lambda s: (-(s.popularity_at_5 or 0.0), distance_to_start[s.name], s.name)
    ).name


# --- The report ----------------------------------------------------------------------------

HintField = Literal["specificity", "era_mode", "acclaim_preference"]


class HintMismatch(BaseModel):
    model_config = ConfigDict(frozen=True)

    request_id: str
    field: HintField
    expected: str
    actual: str


def hint_mismatches(
    request_set: RequestSet, intents: Mapping[str, QueryIntent]
) -> list[HintMismatch]:
    """Where step 2's ranking hints differ from what the owner expects (shown, not scored)."""
    fields: tuple[HintField, ...] = ("specificity", "era_mode", "acclaim_preference")
    mismatches: list[HintMismatch] = []
    for request in request_set.requests:
        intent = intents.get(request.id)
        if intent is None:
            continue
        for field in fields:
            expected, actual = getattr(request.hints, field), getattr(intent, field)
            if expected != actual:
                mismatches.append(
                    HintMismatch(
                        request_id=request.id, field=field, expected=expected, actual=actual
                    )
                )
    return mismatches


class EndToEnd(BaseModel):
    """The final 5 of a full step 5 run on the shipped order (reported, not part of the rule)."""

    model_config = ConfigDict(frozen=True)

    requests: int
    final5_relevance_at_5: float | None
    step4_relevance_at_5: float | None
    without_pitches: list[str]
    unlabelled: int
    cost_usd: float


class RankingEvalReport(BaseModel):
    model_config = ConfigDict(frozen=True)

    schema_version: Literal[2] = 2
    run_at_utc: str
    database: str
    films: int
    films_with_vector: int
    embedding_model: str
    current_year: int
    requests: int
    intents_model: str
    intents_prompt_sha256: str
    judge_model: str
    judge_prompt_sha256: str
    shipped_weights: dict[str, Any]
    settings: list[SettingMetrics]
    chosen_setting: str | None  # the tuning rule's pick among the grid settings
    self_agreement: SelfAgreement
    judge_trust_failures: list[str]
    owner_check: OwnerCheckSummary
    owner_check_failures: list[str]
    ship: ShipVerdict
    hint_mismatches: list[HintMismatch]
    cost_usd: dict[str, float]
    end_to_end: EndToEnd | None = None
