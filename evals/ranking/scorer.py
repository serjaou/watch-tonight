"""Metrics, judge agreement and the ship rule of the ranking eval (feat-022). Pure functions.

Definitions (spec 22, "Acceptance tests" 5 and 6):
- **Relevance at k:** for each request, the mean judged label (0-2) of its top k films; then
  the mean over requests. Films without a label are left out and counted separately.
- **Fit rate at k:** the share of labelled top-k films the judge rated 1 or 2.
- **Quality at 5:** for each request, the mean `quality_score` of its top 5; then the mean.
- **Demanding in easy:** films with `viewing_effort: demanding` in the top 5 of requests
  tagged `easy`, summed.
- **Judge-owner agreement:** on pairs both rated, "fits (1 or 2) vs doesn't fit (0)" agrees;
  "opposite" means one said 0 and the other 2.
- **Ship rule:** against today's order, relevance at 5 no more than 0.05 lower, quality at 5
  higher, and no demanding film in an easy request's top 5.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from statistics import mean
from typing import Any, Final, Literal

from pydantic import BaseModel, ConfigDict

from evals.ranking.schema import LabelSet, OwnerCheck, RequestSet
from watch_tonight.domain.intent import QueryIntent
from watch_tonight.domain.movie import Movie

RANK_DEPTHS: Final[tuple[int, ...]] = (5, 10, 15, 25)
RELEVANCE_MARGIN: Final[float] = 0.05  # judge noise allowance on the 0-2 scale (owner, spec 22)
MIN_OWNER_PAIRS: Final[int] = 50
MIN_FIT_AGREEMENT: Final[float] = 0.80
MAX_OPPOSITE_RATE: Final[float] = 0.05

Labels = Mapping[tuple[str, int], int]  # (request ID, film ID) → label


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
    demanding_in_easy: int
    unlabelled_top5: int
    unlabelled_top25: int
    per_request: dict[str, RequestMetrics]


def _mean(values: Sequence[float]) -> float | None:
    return mean(values) if values else None


def score_setting(
    name: str,
    rankings: Mapping[str, Sequence[Movie]],
    labels: Labels,
    easy_ids: Collection[str],
) -> SettingMetrics:
    """Score one ranking setting: `rankings` maps a request ID to its ranked films."""
    relevance: dict[int, list[float]] = {k: [] for k in RANK_DEPTHS}
    fit: dict[int, list[float]] = {k: [] for k in RANK_DEPTHS}
    qualities: list[float] = []
    per_request: dict[str, RequestMetrics] = {}
    demanding_in_easy = unlabelled_top5 = unlabelled_top25 = 0
    for request_id, ranked in rankings.items():
        for k in RANK_DEPTHS:
            known = [labels[(request_id, m.id)] for m in ranked[:k] if (request_id, m.id) in labels]
            if known:
                relevance[k].append(mean(known))
                fit[k].append(mean(1.0 if label >= 1 else 0.0 for label in known))
        top5 = list(ranked[:5])
        top5_labels = [labels[(request_id, m.id)] for m in top5 if (request_id, m.id) in labels]
        top5_quality = [m.quality_score for m in top5 if m.quality_score is not None]
        demanding = sum(1 for m in top5 if m.profile.viewing_effort == "demanding")
        quality = _mean(top5_quality)
        if quality is not None:
            qualities.append(quality)
        if request_id in easy_ids:
            demanding_in_easy += demanding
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
        demanding_in_easy=demanding_in_easy,
        unlabelled_top5=unlabelled_top5,
        unlabelled_top25=unlabelled_top25,
        per_request=per_request,
    )


# --- The judge -----------------------------------------------------------------------------


class Agreement(BaseModel):
    model_config = ConfigDict(frozen=True)

    pairs: int
    fit_agreement: float | None
    exact_agreement: float | None
    opposite_rate: float | None
    opposite_pairs: list[str]  # "request/film", judge vs owner
    judge_only_says_fits: int  # judge 1-2, owner 0
    owner_only_says_fits: int  # owner 1-2, judge 0


def judge_owner_agreement(labels: LabelSet, owner: OwnerCheck) -> Agreement:
    judged = labels.by_pair()
    pairs = [
        (r, judged[(r.request_id, r.film_id)].label)
        for r in owner.ratings
        if (r.request_id, r.film_id) in judged
    ]
    if not pairs:
        return Agreement(
            pairs=0,
            fit_agreement=None,
            exact_agreement=None,
            opposite_rate=None,
            opposite_pairs=[],
            judge_only_says_fits=0,
            owner_only_says_fits=0,
        )
    opposite = [
        f"{r.request_id}/{r.film_id} judge {j} owner {r.owner_label}"
        for r, j in pairs
        if {j, r.owner_label} == {0, 2}
    ]
    return Agreement(
        pairs=len(pairs),
        fit_agreement=mean(1.0 if (j >= 1) == (r.owner_label >= 1) else 0.0 for r, j in pairs),
        exact_agreement=mean(1.0 if j == r.owner_label else 0.0 for r, j in pairs),
        opposite_rate=len(opposite) / len(pairs),
        opposite_pairs=opposite,
        judge_only_says_fits=sum(1 for r, j in pairs if j >= 1 and r.owner_label == 0),
        owner_only_says_fits=sum(1 for r, j in pairs if j == 0 and r.owner_label >= 1),
    )


def judge_trust_failures(agreement: Agreement) -> list[str]:
    """Why the judge's labels can't be trusted yet; empty when they can (spec 22, test 5)."""
    failures: list[str] = []
    if agreement.pairs < MIN_OWNER_PAIRS:
        failures.append(f"only {agreement.pairs} owner-checked pairs (need {MIN_OWNER_PAIRS})")
    if agreement.fit_agreement is None or agreement.fit_agreement < MIN_FIT_AGREEMENT:
        failures.append(f"fit agreement {agreement.fit_agreement} < {MIN_FIT_AGREEMENT}")
    if agreement.opposite_rate is None or agreement.opposite_rate > MAX_OPPOSITE_RATE:
        failures.append(f"opposite answers {agreement.opposite_rate} > {MAX_OPPOSITE_RATE}")
    return failures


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


# --- The ship rule -------------------------------------------------------------------------


class ShipVerdict(BaseModel):
    model_config = ConfigDict(frozen=True)

    candidate: str
    baseline: str
    relevance_at_5_delta: float | None
    quality_at_5_delta: float | None
    demanding_in_easy: int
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
    return ShipVerdict(
        candidate=candidate.name,
        baseline=baseline.name,
        relevance_at_5_delta=rel_delta,
        quality_at_5_delta=q_delta,
        demanding_in_easy=candidate.demanding_in_easy,
        passed=not failures,
        failures=failures,
    )


def choose_setting(
    settings: Sequence[SettingMetrics],
    baseline: SettingMetrics,
    distance_to_start: Mapping[str, float],
    *,
    margin: float = RELEVANCE_MARGIN,
) -> str | None:
    """Among the settings that pass the ship rule and are within `margin` of the best
    relevance at 5, the one closest to spike 16's starting weights (spec 22, "Tuning")."""
    passing = [s for s in settings if ship_verdict(s, baseline, margin=margin).passed]
    if not passing:
        return None
    best = max(s.relevance_at[5] or 0.0 for s in passing)
    near = [s for s in passing if (s.relevance_at[5] or 0.0) >= best - margin]
    return min(near, key=lambda s: (distance_to_start[s.name], s.name)).name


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

    schema_version: Literal[1] = 1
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
    agreement: Agreement
    self_agreement: SelfAgreement
    judge_trust_failures: list[str]
    ship: ShipVerdict
    hint_mismatches: list[HintMismatch]
    cost_usd: dict[str, float]
    end_to_end: EndToEnd | None = None
