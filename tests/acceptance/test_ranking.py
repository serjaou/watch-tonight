"""Acceptance tests for feat-022: hybrid ranking and the ranking eval
(`docs/specs/22-ranking-evals.md`). Test names match the spec.

Tests 1-8 run offline in `uv run poe check` (no network, no Docker). Test 9 is `integration`
(local Atlas, `uv run poe test-all`). Test 10 is `live_llm` (real `gpt-6-luna`, under $0.01;
`uv run poe test-live-llm`). Every film, id and score here is made up.

Test 5 checks the committed `evals/ranking/report.json`. It is skipped until that report
exists (it is written after the owner checks the final top 5, checkpoint 2), so the skip
reason says what is missing.
"""

import asyncio
import math
from collections.abc import AsyncIterator, Iterator, Sequence
from dataclasses import asdict, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Final

import pytest
import pytest_asyncio
from evals.extraction.schema import GoldenDataset, load_golden_dataset
from evals.ranking.judge import (
    JudgeCard,
    JudgeResult,
    create_openai_relevance_judge,
    judge_prompt_sha256,
    label_pairs,
)
from evals.ranking.schema import (
    JudgedPair,
    LabelSet,
    OwnerCheck,
    OwnerPick,
    RankingHints,
    RankingRequest,
    Relevance,
    RequestSet,
    check_request_set,
    load_json,
    load_request_set,
)
from evals.ranking.scorer import (
    RankingEvalReport,
    choose_setting,
    judge_self_agreement,
    judge_trust_failures,
    owner_check_failures,
    owner_check_summary,
    score_setting,
    ship_verdict,
)
from pymongo.asynchronous.database import AsyncDatabase
from testcontainers.community.mongodb import MongoDBAtlasLocalContainer
from tests.acceptance.walking_skeleton_fixtures import (
    FILMS,
    QUERY_VECTOR,
    make_intent,
)

from watch_tonight.domain.errors import LanguageModelError
from watch_tonight.domain.intent import QueryIntent
from watch_tonight.domain.limits import AppliedLimits, check_and_rank, merge_limits
from watch_tonight.domain.movie import Candidate, Credits, Movie, Profile
from watch_tonight.domain.ports import CandidateQuery, Usage
from watch_tonight.domain.ranking import (
    RANKING_WEIGHTS,
    RankingWeights,
    TermWeights,
    hybrid_score,
    quality_term,
    score_terms,
    similarity_term,
)
from watch_tonight.domain.search import SearchRequest
from watch_tonight.domain.vocabulary import ViewingEffort
from watch_tonight.infra.memory import InMemoryCatalogue
from watch_tonight.infra.mongodb import (
    ATLAS_LOCAL_IMAGE,
    Document,
    MongoCatalogue,
    connect,
    ensure_catalogue,
    wait_until_searchable,
)
from watch_tonight.infra.settings import Settings

REPO_ROOT: Final = Path(__file__).resolve().parents[2]
RANKING_DIR: Final = REPO_ROOT / "evals" / "ranking"
GOLDEN_PATH: Final = REPO_ROOT / "evals" / "extraction" / "golden.json"
YEAR: Final = 2026
KEYS: Final = ["ES:8"]
live_llm = pytest.mark.live_llm


def film(
    movie_id: int,
    *,
    year: int = 2020,
    runtime: int = 100,
    quality: float | None = 7.0,
    critic: float | None = None,
    popularity: float | None = 20.0,
    effort: ViewingEffort = "engaging",
    genres: Sequence[str] = ("Drama",),
    cast: Sequence[str] = (),
    collection: int | None = None,
    streamable: Sequence[str] = ("ES:8",),
    language: str = "en",
) -> Movie:
    return Movie(
        id=movie_id,
        title=f"Film {movie_id}",
        year=year,
        runtime=runtime,
        original_language=language,
        collection_id=collection,
        certification_us=None,
        certification_es=None,
        poster_path="/p.jpg",
        streamable=list(streamable),
        availability_updated_at=datetime(2026, 12, 31, tzinfo=UTC),
        genres=list(genres),
        credits=Credits(cast=list(cast)),
        tmdb_popularity=popularity,
        quality_score=quality,
        critic_score=critic,
        overview=f"A fictional film number {movie_id}.",
        profile=Profile(
            tone=["light"],
            pacing="medium",
            intensity=2,
            viewing_effort=effort,
            ending_feel="warm_resolved",
            humor_style="none",
            content_warnings=[],
            themes=[],
            summary="",
        ),
    )


def ranked_ids(
    candidates: Sequence[Candidate],
    intent: QueryIntent,
    *,
    limits: AppliedLimits | None = None,
    exclude: Sequence[int] = (),
    keep: int = 25,
) -> list[int]:
    ranked = check_and_rank(
        candidates,
        streamable_keys=KEYS,
        exclude_ids=set(exclude),
        limits=limits if limits is not None else merge_limits(_request(), intent),
        intent=intent,
        current_year=YEAR,
        keep=keep,
    )
    return [c.movie.id for c in ranked]


def _request(**fields: Any) -> SearchRequest:
    return SearchRequest.model_validate({"text": "x", "country": "ES", "providers": [8], **fields})


# --- Test 1 --------------------------------------------------------------------------------


def test_hybrid_keeps_hard_rules_cast_priority_and_one_per_collection() -> None:
    intent = make_intent(cast=["Tom Hanks", "Meg Ryan"])
    limits = merge_limits(_request(max_runtime=120), intent)
    both = ["Tom Hanks", "Meg Ryan"]
    candidates = [
        # Rule-breakers, each with the best similarity and quality on offer.
        Candidate(movie=film(1, cast=both, streamable=["US:8"], quality=8.5), score=0.89),  # P1
        Candidate(movie=film(2, cast=both, quality=8.5), score=0.89),  # already shown (US3)
        Candidate(movie=film(3, cast=both, runtime=200, quality=8.5), score=0.89),  # runtime
        Candidate(movie=film(4, cast=["Someone Else"], quality=8.5), score=0.89),  # cast (OR)
        # Two requested actors, but the weakest film: still first.
        Candidate(movie=film(10, cast=both, quality=5.2, popularity=1.0), score=0.60),
        # One requested actor each; 20 and 21 share collection 7, 21 ranks higher.
        Candidate(movie=film(20, cast=["Tom Hanks"], collection=7, quality=6.0), score=0.70),
        Candidate(movie=film(21, cast=["Meg Ryan"], collection=7, quality=8.0), score=0.85),
        Candidate(movie=film(22, cast=["Tom Hanks"], quality=7.0), score=0.80),
    ]

    order = ranked_ids(candidates, intent, limits=limits, exclude=[2])

    assert order == [10, 21, 22]


# --- Test 2 --------------------------------------------------------------------------------


def test_easy_request_does_not_rank_demanding_classic_on_top() -> None:
    intent = make_intent(viewing_effort="easy", era_mode="modern_default", specificity="broad")
    classic = film(1, year=1962, effort="demanding", quality=8.2, runtime=187)
    easy = [film(100 + i, year=2015 + i, effort="easy", quality=7.2) for i in range(5)]
    candidates = [
        Candidate(movie=classic, score=0.80),
        *(Candidate(movie=m, score=0.79 - 0.005 * i) for i, m in enumerate(easy)),
    ]

    top5 = ranked_ids(candidates, intent, keep=5)

    assert 1 not in top5
    assert top5 == [100, 101, 102, 103, 104]
    # The failure is real in this fixture: without the effort term and without the age fade
    # (an intent that allows any era), the classic comes first, as in spike 16.
    no_effort = replace(RANKING_WEIGHTS, broad=replace(RANKING_WEIGHTS.broad, effort=0.0))
    any_era = make_intent(viewing_effort="easy", era_mode="classic_or_any_era", specificity="broad")
    old_order = check_and_rank(
        candidates,
        streamable_keys=KEYS,
        exclude_ids=set(),
        limits=AppliedLimits(),
        intent=any_era,
        current_year=YEAR,
        keep=5,
        weights=no_effort,
    )
    assert old_order[0].movie.id == 1


# --- Test 3 --------------------------------------------------------------------------------

FIXED: Final = RankingWeights(
    broad=TermWeights(similarity=0.4, quality=0.2, era=0.1, popularity=0.1, effort=0.2),
    medium=TermWeights(similarity=0.6, quality=0.1, era=0.1, popularity=0.1, effort=0.1),
    specific=TermWeights(similarity=0.8, quality=0.1, era=0.0, popularity=0.0, effort=0.1),
    similarity_low=0.5,
    similarity_high=0.9,
    popularity_scale=math.log1p(99.0),  # so popularity 9 scores exactly 0.5
    preferred_genre_boost=0.05,
)


def test_hybrid_score_is_fixed_scale_and_independent_of_the_pool() -> None:
    intent = make_intent(viewing_effort="engaging", genres_preferred=["Drama"])
    target = Candidate(
        movie=film(7, year=2020, quality=6.5, popularity=9.0, effort="easy", genres=["Drama"]),
        score=0.70,
    )
    small_pool = [target, Candidate(movie=film(8), score=0.95)]
    large_pool = [
        Candidate(movie=film(9), score=0.52),
        target,
        Candidate(movie=film(10), score=0.88),
        Candidate(movie=film(11), score=0.61),
    ]
    genres = frozenset({"Drama"})

    def scores(pool: Sequence[Candidate]) -> dict[int, tuple[float, float]]:
        return {
            c.movie.id: (
                score_terms(
                    c, intent, genres_preferred=genres, current_year=YEAR, weights=FIXED
                ).similarity,
                hybrid_score(c, intent, genres_preferred=genres, current_year=YEAR, weights=FIXED),
            )
            for c in pool
        }

    in_small, in_large = scores(small_pool)[7], scores(large_pool)[7]

    assert in_small == in_large
    # sim (0.70 - 0.5) / 0.4 = 0.5; quality (6.5 - 5) / 3 = 0.5; era 1 (6 years old);
    # popularity ln(10) / ln(100) = 0.5; effort: easy is one step from engaging, 1 - 1/3;
    # one preferred genre.
    expected = 0.4 * 0.5 + 0.2 * 0.5 + 0.1 * 1.0 + 0.1 * 0.5 + 0.2 * (2 / 3) + 0.05
    assert in_small[0] == pytest.approx(0.5)
    assert in_small[1] == pytest.approx(expected)
    # The scale is fixed: below `low` is 0 and above `high` is 1, whatever else was found.
    assert similarity_term(0.40, FIXED) == 0.0
    assert similarity_term(0.95, FIXED) == 1.0


# --- Test 4 --------------------------------------------------------------------------------


def test_ranking_hints_change_the_order_as_documented() -> None:
    # Specificity: A is more similar, B is better rated.
    a = Candidate(movie=film(1, quality=5.6), score=0.85)
    b = Candidate(movie=film(2, quality=8.0), score=0.75)
    assert ranked_ids([a, b], make_intent(specificity="broad")) == [2, 1]
    assert ranked_ids([a, b], make_intent(specificity="specific")) == [1, 2]

    # Era: under `modern_default`, a film loses era credit the older it is past 20 years,
    # down to none at 50, whatever its rating (owner, 2027-01-01); `classic_or_any_era`
    # doesn't care about age.
    old = Candidate(movie=film(3, year=1975, quality=6.0), score=0.80)
    recent = Candidate(movie=film(4, year=2020, quality=6.0), score=0.79)
    assert ranked_ids([old, recent], make_intent(era_mode="modern_default")) == [4, 3]
    assert ranked_ids([old, recent], make_intent(era_mode="classic_or_any_era")) == [3, 4]

    def era(year: int, quality: float, era_mode: str = "modern_default") -> float:
        candidate = Candidate(movie=film(5, year=year, quality=quality), score=0.8)
        intent = make_intent(era_mode=era_mode)
        return score_terms(
            candidate, intent, genres_preferred=frozenset(), current_year=YEAR,
            weights=RANKING_WEIGHTS,
        ).era  # fmt: skip

    assert era(2006, 6.0) == 1.0  # 20 years old
    assert era(1996, 6.0) == pytest.approx(2 / 3)  # 30 years old
    assert era(1996, 8.5) == pytest.approx(2 / 3)  # a high rating doesn't help
    assert era(1976, 8.5) == 0.0  # 50 years old
    assert era(1950, 6.0) == 0.0
    assert era(1950, 6.0, "classic_or_any_era") == 1.0

    # Critically acclaimed: the critic score counts half; without one, TMDB alone.
    with_critic = film(6, quality=6.5, critic=95.0)
    without_critic = film(7, quality=6.5, critic=None)
    assert quality_term(with_critic, "critically_acclaimed") == pytest.approx(0.725)
    assert quality_term(without_critic, "critically_acclaimed") == pytest.approx(0.5)
    assert quality_term(with_critic, "any") == pytest.approx(0.5)
    acclaimed = make_intent(acclaim_preference="critically_acclaimed")
    pair = [Candidate(movie=without_critic, score=0.8), Candidate(movie=with_critic, score=0.8)]
    assert ranked_ids(pair, acclaimed) == [6, 7]

    # Popularity: hidden gems favour the less known film, crowd-pleasers the popular one.
    popular = Candidate(movie=film(8, popularity=500.0), score=0.8)
    obscure = Candidate(movie=film(9, popularity=2.0), score=0.8)
    assert ranked_ids([popular, obscure], make_intent(acclaim_preference="hidden_gem")) == [9, 8]
    assert ranked_ids([obscure, popular], make_intent(acclaim_preference="crowd_pleaser")) == [8, 9]

    # A preferred genre still lifts a slightly less similar film.
    comedy = Candidate(movie=film(10, genres=["Comedy"]), score=0.79)
    drama = Candidate(movie=film(11, genres=["Drama"]), score=0.80)
    assert ranked_ids([drama, comedy], make_intent(genres_preferred=["Comedy"])) == [10, 11]


# --- Test 5 --------------------------------------------------------------------------------


def test_committed_report_shows_trusted_judge_and_ship_rule_met() -> None:
    report_path = RANKING_DIR / "report.json"
    if not report_path.exists():
        pytest.skip("evals/ranking/report.json isn't committed yet (after checkpoint 2)")
    report = load_json(RankingEvalReport, report_path)
    labels = load_json(LabelSet, RANKING_DIR / "labels.json")
    owner = load_json(OwnerCheck, RANKING_DIR / "owner_check.json")

    # The judge, trusted on its own consistency: recomputed from the committed labels.
    self_agreement = judge_self_agreement(labels)
    assert self_agreement == report.self_agreement
    assert self_agreement.fit_unanimous_rate is not None
    assert self_agreement.fit_unanimous_rate >= 0.80
    assert report.judge_trust_failures == []
    assert report.judge_prompt_sha256 == labels.judge_prompt_sha256 == judge_prompt_sha256()

    # Your check of the final top 5: recomputed from owner_check.json, and made on the
    # shipped order's real top 5.
    summary = owner_check_summary(owner)
    assert summary == report.owner_check
    assert summary.requests >= 10
    assert summary.good_or_fine_rate is not None and summary.good_or_fine_rate >= 0.80
    assert report.owner_check_failures == []
    shipped = next(s for s in report.settings if s.name == "shipped")
    for request_id, film_ids in owner.top5_by_request().items():
        assert shipped.per_request[request_id].top5 == film_ids, request_id

    # The ship rule, for the weights that are in the code now.
    assert report.shipped_weights == asdict(RANKING_WEIGHTS)
    ship = report.ship
    assert (ship.candidate, ship.baseline) == ("shipped", "today")
    assert ship.relevance_at_5_delta is not None and ship.relevance_at_5_delta >= -0.05
    assert ship.quality_at_5_delta is not None and ship.quality_at_5_delta > 0
    assert ship.demanding_in_easy == 0
    assert ship.unlabelled_top5 == 0
    assert ship.old_share is not None and ship.old_share <= 0.10
    assert ship.passed and ship.failures == []
    assert report.films_with_vector >= 10_000


# --- Test 6 --------------------------------------------------------------------------------


def _pair(request_id: str, film_id: int, votes: list[Relevance]) -> JudgedPair:
    return JudgedPair(
        request_id=request_id,
        film_id=film_id,
        title=f"Film {film_id}",
        votes=votes,
        label=sorted(votes)[1],
    )


def test_scorer_computes_relevance_quality_agreement_and_ship_rule() -> None:
    films = {i: film(i, quality=5.0 + i / 10) for i in range(1, 31)}  # quality 5.1 ... 8.0
    films[3] = film(3, quality=5.3, effort="demanding")
    films[4] = film(4, quality=5.4, year=1990)  # 36 years old
    films[7] = film(7, quality=5.7, language="fr")
    films[22] = film(22, quality=7.2, effort="demanding")
    # "e" is an easy request, "x" is not; neither asks for an era, and only "x" names no
    # language. Baseline ranks 1..25; candidate ranks 6..30.
    baseline = {"e": [films[i] for i in range(1, 26)], "x": [films[i] for i in range(1, 26)]}
    candidate = {"e": [films[i] for i in range(6, 31)], "x": [films[i] for i in range(6, 31)]}
    labels: dict[tuple[str, int], int] = {}
    for request_id in ("e", "x"):
        for i in range(1, 31):
            if i != 30:  # film 30 is never labelled
                labels[(request_id, i)] = 2 if i % 3 == 0 else 1 if i % 3 == 1 else 0

    def score(name: str, rankings: dict[str, list[Movie]]) -> Any:
        return score_setting(
            name, rankings, labels, easy_ids={"e"}, current_year=YEAR,
            no_era_wish_ids={"e", "x"}, no_language_ids={"x"},
        )  # fmt: skip

    base = score("today", baseline)
    cand = score("shipped", candidate)

    # Baseline top 5 labels: 1→1, 2→0, 3→2, 4→1, 5→0: mean 0.8, fits 3/5.
    assert base.relevance_at[5] == pytest.approx(0.8)
    assert base.fit_rate_at[5] == pytest.approx(0.6)
    # Top 10 adds 6→2, 7→1, 8→0, 9→2, 10→1: (4 + 6) / 10.
    assert base.relevance_at[10] == pytest.approx(1.0)
    # Top 25 of 1..25: 8 twos, 9 ones, 8 zeros → 25 / 25.
    assert base.relevance_at[25] == pytest.approx(1.0)
    assert base.fit_rate_at[25] == pytest.approx(17 / 25)
    assert base.quality_at_5 == pytest.approx(5.3)  # 5.1 ... 5.5
    assert base.popularity_at_5 == pytest.approx(20.0)
    assert base.demanding_in_easy == 1  # film 3, in "e" only (x isn't easy)
    assert base.old_share == pytest.approx(0.2)  # film 4, in both: 2 of 10 places
    assert base.non_english_share == pytest.approx(0.0)
    assert base.unlabelled_top25 == 0
    # Candidate top 5 is 6..10: labels 2,1,0,2,1 → 1.2; quality 5.6 ... 6.0 → 5.8.
    assert cand.relevance_at[5] == pytest.approx(1.2)
    assert cand.quality_at_5 == pytest.approx(5.8)
    assert cand.demanding_in_easy == 0  # film 22 is outside the top 5
    assert cand.old_share == pytest.approx(0.0)
    assert cand.non_english_share == pytest.approx(0.2)  # film 7, counted in "x" only
    assert cand.unlabelled_top25 == 2  # film 30, in both requests
    assert cand.per_request["e"].top5 == [6, 7, 8, 9, 10]

    verdict = ship_verdict(cand, base)
    assert verdict.passed and verdict.failures == []
    assert verdict.relevance_at_5_delta == pytest.approx(0.4)
    assert verdict.quality_at_5_delta == pytest.approx(0.5)
    # Reversed, the baseline fails four conditions: relevance, quality, demanding, old films.
    reversed_verdict = ship_verdict(base, cand)
    assert not reversed_verdict.passed and len(reversed_verdict.failures) == 4
    assert reversed_verdict.old_share == pytest.approx(0.2)
    # An unlabelled film in a top 5 fails the rule too.
    with_unlabelled = score("u", {"e": [films[30], *candidate["e"][:4]], "x": candidate["x"]})
    assert with_unlabelled.unlabelled_top5 == 1
    assert not ship_verdict(with_unlabelled, base).passed

    # The tuning pick: within 0.05 of the best relevance, then within 0.05 of the best
    # rating, the most popular setting; a tie goes to the smallest distance.
    all_twos = score("b", {r: [films[i] for i in (9, 12, 15, 18, 21)] for r in ("e", "x")})
    rated = score("c", {r: [films[i] for i in (24, 27, 12, 15, 18)] for r in ("e", "x")})
    best_rated = score("d", {r: [films[i] for i in (24, 27, 29, 28, 26)] for r in ("e", "x")})
    assert all_twos.relevance_at[5] == rated.relevance_at[5] == pytest.approx(2.0)
    assert rated.quality_at_5 == pytest.approx(6.92)  # higher than b's 6.5
    assert best_rated.relevance_at[5] == pytest.approx(1.0)  # best rating, but too far behind
    distance = {"shipped": 0.0, "b": 0.0, "c": 1.0, "d": 0.0, "p": 2.0}
    assert choose_setting([cand, all_twos, rated, best_rated], base, distance) == "c"
    # The same films as "c", more popular: same fit and rating, so "p" wins over distance.
    famous = {i: films[i].model_copy(update={"tmdb_popularity": 50.0}) for i in range(1, 31)}
    popular = score("p", {r: [famous[i] for i in (24, 27, 12, 15, 18)] for r in ("e", "x")})
    assert popular.popularity_at_5 == pytest.approx(50.0)
    assert choose_setting([cand, all_twos, rated, best_rated, popular], base, distance) == "p"
    # ...but not when its rating is more than 0.05 below the best one within reach.
    weaker = score("p", {r: [famous[i] for i in (24, 27, 12, 15, 9)] for r in ("e", "x")})
    assert weaker.relevance_at[5] == pytest.approx(2.0) and weaker.quality_at_5 < 6.87
    assert choose_setting([cand, all_twos, rated, best_rated, weaker], base, distance) == "c"

    # Judge trust, on its own consistency. Self-agreement: only film 2's votes are
    # unanimous; fit-unanimous: films 1, 2 and 3; matching vote pairs: 1 + 3 + 1 + 0 = 5/12.
    label_set = LabelSet(
        judge_model="fake",
        judge_prompt_sha256="h",
        labels=[
            _pair("e", 1, [1, 1, 2]),  # label 1
            _pair("e", 2, [0, 0, 0]),  # label 0
            _pair("e", 3, [2, 2, 1]),  # label 2
            _pair("e", 4, [0, 1, 2]),  # label 1
        ],
    )
    self_agreement = judge_self_agreement(label_set)
    assert self_agreement.unanimous_rate == pytest.approx(0.25)
    assert self_agreement.fit_unanimous_rate == pytest.approx(0.75)
    assert self_agreement.vote_pair_agreement == pytest.approx(5 / 12)
    assert len(judge_trust_failures(self_agreement)) == 1  # 0.75 < 0.80
    steady = LabelSet(
        judge_model="fake",
        judge_prompt_sha256="h",
        labels=[_pair("e", i, [1, 1, 2]) for i in range(1, 6)],
    )
    assert judge_trust_failures(judge_self_agreement(steady)) == []

    # Your check of the final top 5: 10 requests x 5 films, 8 of 10 good or fine passes.
    def picks(request_id: str, verdicts: str) -> list[OwnerPick]:
        names = {"g": "good", "f": "fine", "w": "wrong"}
        return [
            OwnerPick.model_validate(
                {
                    "request_id": request_id,
                    "film_id": i,
                    "title": f"Film {i}",
                    "verdict": names[v],
                    "comment": "too old" if v == "w" else None,
                }
            )
            for i, v in enumerate(verdicts, start=1)
        ]

    check = OwnerCheck(
        rated_on="2027-01-01",
        setting="shipped",
        picks=[p for r in range(10) for p in picks(f"r{r}", "ggfww" if r < 2 else "ggfgf")],
    )
    summary = owner_check_summary(check)
    assert (summary.requests, summary.films) == (10, 50)
    assert (summary.good, summary.fine, summary.wrong) == (28, 18, 4)  # 2x(2,1,2) + 8x(3,2,0)
    assert summary.good_or_fine_rate == pytest.approx(0.92)
    assert summary.wrong_picks[0] == "r0/Film 4: too old"
    assert owner_check_failures(summary) == []
    assert check.top5_by_request()["r3"] == [1, 2, 3, 4, 5]
    too_few = OwnerCheck(rated_on="2027-01-01", setting="shipped", picks=picks("r0", "gwwww"))
    assert len(owner_check_failures(owner_check_summary(too_few))) == 2


# --- Test 7 --------------------------------------------------------------------------------


class FakeJudge:
    """Rates film `i` as `i % 3`; costs $0.01 a call; can fail on chosen calls."""

    def __init__(self, *, fail_calls: Sequence[int] = (), cost: float = 0.01) -> None:
        self.calls: list[tuple[str, list[int]]] = []
        self._fail_calls = set(fail_calls)
        self._cost = cost

    @property
    def model_name(self) -> str:
        return "fake-judge"

    async def rate(self, request_text: str, cards: Sequence[JudgeCard]) -> JudgeResult:
        self.calls.append((request_text, [c.film_id for c in cards]))
        usage = Usage(input_tokens=100, output_tokens=10, cost_usd=self._cost)
        if len(self.calls) in self._fail_calls:
            raise LanguageModelError("judge down", usage=usage)
        labels: dict[int, Relevance] = {}
        for card in cards:
            labels[card.film_id] = 0 if card.film_id % 3 == 0 else 1 if card.film_id % 3 == 1 else 2
        return JudgeResult(labels=labels, usage=usage)


def _cards(ids: Sequence[int]) -> list[JudgeCard]:
    return [JudgeCard.from_movie(film(i)) for i in ids]


async def test_judge_labels_only_new_pairs_median_of_three_with_cost_guard() -> None:
    texts = {"r1": "Something light", "r2": "A tense thriller"}
    cached = LabelSet(
        judge_model="fake-judge", judge_prompt_sha256="h1", labels=[_pair("r1", 1, [1, 1, 1])]
    )
    cards = {"r1": _cards(range(1, 13)), "r2": _cards([50, 51])}  # r1: film 1 is cached

    judge = FakeJudge()
    outcome = await label_pairs(
        judge,
        texts=texts,
        cards=cards,
        existing=cached,
        prompt_sha256="h1",
        max_usd=1.0,
        concurrency=1,
        seed=7,
    )

    asked = [i for _, ids in judge.calls for i in ids]
    assert 1 not in asked  # cached
    assert sorted(set(asked)) == [*range(2, 13), 50, 51]
    assert all(len(ids) <= 10 for _, ids in judge.calls)
    # 3 repetitions: r1's 11 films in batches of 10 + 1, r2's 2 films in one batch.
    assert len(judge.calls) == 3 * (2 + 1)
    r1_orders = [ids for text, ids in judge.calls if text == texts["r1"] and len(ids) == 10]
    assert len({tuple(o) for o in r1_orders}) > 1  # shuffled between repetitions
    by_pair = outcome.labels.by_pair()
    assert by_pair[("r1", 1)].votes == [1, 1, 1]  # the cached pair is kept as it was
    assert by_pair[("r1", 5)].votes == [2, 2, 2] and by_pair[("r1", 5)].label == 2
    assert outcome.new_pairs == 13 and outcome.incomplete_pairs == 0
    assert outcome.cost_usd == pytest.approx(0.09)
    assert outcome.labels.cost_usd == pytest.approx(0.09)

    # A new judge prompt drops the cache: film 1 is asked again.
    judge = FakeJudge()
    outcome = await label_pairs(
        judge, texts=texts, cards={"r1": _cards([1])}, existing=cached, prompt_sha256="h2",
        max_usd=1.0,
    )  # fmt: skip
    assert [ids for _, ids in judge.calls] == [[1], [1], [1]]
    assert outcome.labels.judge_prompt_sha256 == "h2"

    # A failed call keeps its spent usage; its pairs stay incomplete (asked next run).
    judge = FakeJudge(fail_calls=[2])
    outcome = await label_pairs(
        judge, texts=texts, cards={"r2": _cards([50, 51])}, existing=None, prompt_sha256="h1",
        max_usd=1.0, concurrency=1,
    )  # fmt: skip
    assert outcome.failed_calls == 1 and outcome.calls == 3
    assert outcome.cost_usd == pytest.approx(0.03)
    assert outcome.incomplete_pairs == 2 and outcome.labels.labels == []

    # The cost guard: $0.10 a call and $0.25 allowed → 2 calls, then it stops.
    judge = FakeJudge(cost=0.10)
    outcome = await label_pairs(
        judge, texts=texts, cards={"r2": _cards([50, 51])}, existing=None, prompt_sha256="h1",
        max_usd=0.25, concurrency=1,
    )  # fmt: skip
    assert len(judge.calls) == 2
    assert outcome.stopped_by_cost_guard
    assert outcome.cost_usd <= 0.25


# --- Test 8 --------------------------------------------------------------------------------


def _hints(**changes: str) -> RankingHints:
    base = {"specificity": "broad", "era_mode": "modern_default", "acclaim_preference": "any"}
    return RankingHints.model_validate({**base, **changes})


def test_request_set_is_valid_and_covers_the_ranking_hints() -> None:
    golden = load_golden_dataset(GOLDEN_PATH)
    committed = load_request_set(RANKING_DIR / "requests.json")
    assert check_request_set(committed, golden) == []

    # Each rule, broken on purpose.
    with pytest.raises(ValueError, match="exactly one"):
        RankingRequest(id="a", golden_id="a", text="both", hints=_hints())
    with pytest.raises(ValueError, match="1-500"):
        RankingRequest(id="a", text="x" * 501, hints=_hints())
    with pytest.raises(ValueError, match="Repeated"):
        RequestSet(
            schema_version=1,
            requests=[RankingRequest(id="a", text="x", hints=_hints())] * 2,
        )
    thin = RequestSet(
        schema_version=1,
        requests=[
            RankingRequest(id="no-such-golden-id", golden_id="no-such-golden-id", hints=_hints()),
            RankingRequest(id="b", text="Something easy", tags=["easy"], hints=_hints()),
        ],
    )
    problems = check_request_set(thin, golden)
    assert "no-such-golden-id: no golden request with that ID" in problems
    assert "no request with specificity 'specific'" in problems
    assert "no request with acclaim_preference 'hidden_gem'" in problems
    assert "no request with era_mode 'classic_or_any_era'" in problems
    assert "fewer than 3 requests tagged 'easy'" in problems
    assert isinstance(golden, GoldenDataset)


# --- Test 9 (integration) ------------------------------------------------------------------


@pytest.fixture(scope="module")
def atlas_uri() -> Iterator[str]:
    with MongoDBAtlasLocalContainer(ATLAS_LOCAL_IMAGE) as container:
        yield container.get_connection_url()


@pytest_asyncio.fixture(loop_scope="module", scope="module")
async def seeded_database(atlas_uri: str) -> AsyncIterator[AsyncDatabase[Document]]:
    database = connect(atlas_uri, timeout_ms=10_000)["ranking_scale"]
    await ensure_catalogue(database)
    await MongoCatalogue(database).upsert_many(FILMS)
    assert await wait_until_searchable(database) == len(FILMS)
    yield database


@pytest.mark.integration
@pytest.mark.asyncio(loop_scope="module")
async def test_atlas_and_memory_scores_share_one_scale(
    seeded_database: AsyncDatabase[Document],
) -> None:
    keys = sorted({key for m in FILMS for key in m.streamable})
    query = CandidateQuery(
        vector=QUERY_VECTOR, streamable_any=keys, exclude_ids=[], limits=AppliedLimits(), limit=150
    )

    in_atlas = await MongoCatalogue(seeded_database).search(query)
    in_memory = await InMemoryCatalogue(FILMS).search(query)

    atlas_scores = {c.movie.id: c.score for c in in_atlas}
    memory_scores = {c.movie.id: c.score for c in in_memory}
    assert atlas_scores.keys() == memory_scores.keys() and len(atlas_scores) == len(FILMS)
    for film_id, cosine in memory_scores.items():
        assert atlas_scores[film_id] == pytest.approx(cosine, abs=1e-6), film_id


# --- Test 10 (live_llm) --------------------------------------------------------------------


@live_llm
async def test_live_relevance_judge_smoke() -> None:
    judge = create_openai_relevance_judge(Settings())
    cards = [
        JudgeCard(
            film_id=1,
            title="The Quiet Lighthouse",
            year=2019,
            runtime=94,
            genres=["Comedy", "Romance"],
            tagline="Love finds a way, even at the end of the pier.",
            overview="A gentle, funny romance between two lighthouse keepers on a calm island.",
        ),
        JudgeCard(
            film_id=2,
            title="Blood Ledger",
            year=2021,
            runtime=131,
            genres=["Horror", "Thriller"],
            tagline=None,
            overview="A brutal, gory slasher in which a killer hunts accountants at night.",
        ),
        JudgeCard(
            film_id=3,
            title="Saturday Biscuits",
            year=2017,
            runtime=88,
            genres=["Comedy", "Family"],
            tagline=None,
            overview="Three grandmothers enter a baking contest in a cheerful small-town comedy.",
        ),
    ]
    try:
        result = await asyncio.wait_for(
            judge.rate("I'm tired, I want something light, warm and funny", cards), 60
        )
    finally:
        await judge.aclose()

    assert set(result.labels) == {1, 2, 3}
    assert all(label in (0, 1, 2) for label in result.labels.values())
    assert result.usage.input_tokens > 0 and result.usage.output_tokens > 0
    assert 0 < result.usage.cost_usd < 0.01
