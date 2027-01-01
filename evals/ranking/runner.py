"""The ranking eval's steps (feat-022): step 2 once, step 3 once, then any number of rankings.

Step 2 (`understand`) and step 3 (embed + vector search) run once per request and are saved
(`intents.json`, and the candidate cache). Every ranking setting then re-orders the cached
candidates offline in milliseconds, through the same `check_and_rank` the API uses, so many
weight settings cost nothing. Like a memoized repository in C#: the expensive calls happen
once.

The search setup is the same for every request: every curated service in ES, US and BO,
so the pool is as large and as stable as it can be (spec 22).
"""

from __future__ import annotations

import asyncio
import itertools
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Final, Literal

from evals.ranking.judge import JudgeCard
from evals.ranking.schema import CandidateCache, LabelSet
from watch_tonight.domain.content import normalize_person_name
from watch_tonight.domain.errors import LanguageModelError
from watch_tonight.domain.intent import QueryIntent
from watch_tonight.domain.limits import (
    AppliedLimits,
    check_and_rank,
    merge_limits,
    one_per_collection,
    passes_checks,
)
from watch_tonight.domain.movie import Candidate, Movie
from watch_tonight.domain.ports import CandidateQuery, CandidateSearch, Embedder, LanguageModel
from watch_tonight.domain.providers import PROVIDERS, streamable_key
from watch_tonight.domain.ranking import RANKING_WEIGHTS, RankingWeights, TermWeights
from watch_tonight.domain.search import SearchRequest

SEARCH_LIMIT: Final[int] = 150  # K, as in the API (ADR 0008)
TOP_N: Final[int] = 25  # what step 5 sees, and the depth that gets labelled
TODAY_GENRE_BOOST: Final[float] = 0.05

ALL_STREAMABLE_KEYS: Final[list[str]] = sorted(
    streamable_key(country, provider)
    for country, providers in PROVIDERS.items()
    for provider in providers
)
# No limit comes from the UI in the eval; only the request text sets them.
_NO_UI_LIMITS: Final[SearchRequest] = SearchRequest(
    text="ranking eval", country="ES", providers=[8]
)


def limits_for(intent: QueryIntent) -> AppliedLimits:
    return merge_limits(_NO_UI_LIMITS, intent)


# --- Ranking settings ----------------------------------------------------------------------

SettingKind = Literal["hybrid", "today", "similarity"]


@dataclass(frozen=True)
class RankingSetting:
    name: str
    kind: SettingKind
    weights: RankingWeights = RANKING_WEIGHTS


TODAY: Final[RankingSetting] = RankingSetting("today", "today")
SIMILARITY_ONLY: Final[RankingSetting] = RankingSetting("similarity_only", "similarity")


def spike16_weights(base: RankingWeights = RANKING_WEIGHTS) -> RankingWeights:
    """Spike 16 §5 Q4's hand-set weights, without the effort term, on `base`'s fixed scale."""
    return replace(
        base,
        broad=TermWeights(similarity=0.45, quality=0.30, era=0.10, popularity=0.15, effort=0.0),
        medium=TermWeights(similarity=0.60, quality=0.20, era=0.10, popularity=0.10, effort=0.0),
        specific=TermWeights(similarity=0.80, quality=0.10, era=0.05, popularity=0.05, effort=0.0),
    )


def standard_settings(shipped: RankingWeights = RANKING_WEIGHTS) -> list[RankingSetting]:
    return [
        TODAY,
        SIMILARITY_ONLY,
        RankingSetting("spike16_start", "hybrid", spike16_weights(shipped)),
        RankingSetting("shipped", "hybrid", shipped),
    ]


# The tuning grid (spec 22, "Tuning"): factors on spike 16's quality, popularity and era
# weights, and the effort weight, all keeping ADR 0008's structure. Popularity also goes up
# to x2: the owner asked for more popular, better-rated films at checkpoint 2 (2027-01-01).
QUALITY_FACTORS: Final[tuple[float, ...]] = (0.5, 1.0, 1.5)
POPULARITY_FACTORS: Final[tuple[float, ...]] = (0.5, 1.0, 1.5, 2.0)
ERA_FACTORS: Final[tuple[float, ...]] = (1.0, 2.0)
EFFORT_WEIGHTS: Final[tuple[float, ...]] = (0.1, 0.2, 0.3, 0.4)


def _scaled(
    w: TermWeights, quality: float, popularity: float, era: float, effort: float
) -> TermWeights:
    return TermWeights(
        similarity=w.similarity,
        quality=round(w.quality * quality, 4),
        era=round(w.era * era, 4),
        popularity=round(w.popularity * popularity, 4),
        effort=effort,
    )


def grid_settings(
    base: RankingWeights = RANKING_WEIGHTS,
) -> tuple[list[RankingSetting], dict[str, float]]:
    """The grid, and each setting's distance to spike 16's starting weights."""
    start = spike16_weights(base)
    settings: list[RankingSetting] = []
    distance: dict[str, float] = {}
    for q, p, e, eff in itertools.product(
        QUALITY_FACTORS, POPULARITY_FACTORS, ERA_FACTORS, EFFORT_WEIGHTS
    ):
        name = f"grid_q{q}_p{p}_e{e}_eff{eff}"
        weights = replace(
            start,
            broad=_scaled(start.broad, q, p, e, eff),
            medium=_scaled(start.medium, q, p, e, eff),
            # Specific requests are mostly about similarity: half the effort weight.
            specific=_scaled(start.specific, q, p, e, round(eff / 2, 4)),
        )
        settings.append(RankingSetting(name, "hybrid", weights))
        # Spike 16 has no effort term, so effort only breaks ties between equal distances.
        distance[name] = abs(q - 1) + abs(p - 1) + abs(e - 1) + eff / 100
    return settings, distance


# --- Ranking -------------------------------------------------------------------------------


def _cast_matches(movie: Movie, limits: AppliedLimits) -> int:
    if not limits.cast:
        return 0
    names = {n for raw in movie.credits.cast if (n := normalize_person_name(raw))}
    return len(limits.cast & names)


def _valid(candidates: Iterable[Candidate], limits: AppliedLimits) -> list[Candidate]:
    return [
        c
        for c in candidates
        if passes_checks(
            c.movie, streamable_keys=ALL_STREAMABLE_KEYS, exclude_ids=(), limits=limits
        )
    ]


def rank_today(candidates: Sequence[Candidate], limits: AppliedLimits) -> list[Candidate]:
    """The order before feat-022, restated here: cast co-match count, then Atlas's score
    `(1 + cosine) / 2` plus 0.05 per matched preferred genre, then id."""

    def key(c: Candidate) -> tuple[int, float, int]:
        boost = TODAY_GENRE_BOOST * len(limits.genres_preferred & set(c.movie.genres))
        return (-_cast_matches(c.movie, limits), -((1 + c.score) / 2 + boost), c.movie.id)

    return one_per_collection(sorted(_valid(candidates, limits), key=key))[:TOP_N]


def rank_similarity(candidates: Sequence[Candidate], limits: AppliedLimits) -> list[Candidate]:
    """Pure vector order, after the same checks and one film per collection."""
    ordered = sorted(_valid(candidates, limits), key=lambda c: (-c.score, c.movie.id))
    return one_per_collection(ordered)[:TOP_N]


def rank(
    setting: RankingSetting,
    intent: QueryIntent,
    candidates: Sequence[Candidate],
    *,
    current_year: int,
) -> list[Movie]:
    limits = limits_for(intent)
    if setting.kind == "today":
        ranked = rank_today(candidates, limits)
    elif setting.kind == "similarity":
        ranked = rank_similarity(candidates, limits)
    else:
        ranked = check_and_rank(
            candidates,
            streamable_keys=ALL_STREAMABLE_KEYS,
            exclude_ids=(),
            limits=limits,
            intent=intent,
            current_year=current_year,
            keep=TOP_N,
            weights=setting.weights,
        )
    return [c.movie for c in ranked]


def cached_candidates(cache: CandidateCache, request_id: str) -> list[Candidate]:
    return [
        Candidate(movie=cache.movies[film_id], score=cosine)
        for film_id, cosine in cache.candidates[request_id]
    ]


Rankings = dict[str, dict[str, list[Movie]]]  # setting → request → ranked films


def rank_all(
    settings: Sequence[RankingSetting],
    intents: Mapping[str, QueryIntent],
    cache: CandidateCache,
    *,
    current_year: int,
) -> Rankings:
    candidates = {r: cached_candidates(cache, r) for r in intents if r in cache.candidates}
    return {
        s.name: {
            r: rank(s, intents[r], cands, current_year=current_year)
            for r, cands in candidates.items()
        }
        for s in settings
    }


def unlabelled_cards(
    rankings: Rankings, labels: LabelSet | None, *, depth: int = TOP_N
) -> dict[str, list[JudgeCard]]:
    """The films any setting ranks in a top `depth` that have no label yet, per request."""
    known: set[tuple[str, int]] = set(labels.by_pair()) if labels else set()
    pending: dict[str, dict[int, JudgeCard]] = {}
    for by_request in rankings.values():
        for request_id, ranked in by_request.items():
            for movie in ranked[:depth]:
                if (request_id, movie.id) not in known:
                    pending.setdefault(request_id, {})[movie.id] = JudgeCard.from_movie(movie)
    return {r: list(cards.values()) for r, cards in pending.items()}


# --- Steps 2 and 3, run once ---------------------------------------------------------------


@dataclass
class UnderstandOutcome:
    intents: dict[str, QueryIntent]
    cost_usd: float
    errors: dict[str, str]


async def understand_all(
    texts: Mapping[str, str], language_model: LanguageModel, *, concurrency: int = 4
) -> UnderstandOutcome:
    semaphore = asyncio.Semaphore(concurrency)
    outcome = UnderstandOutcome(intents={}, cost_usd=0.0, errors={})

    async def one(request_id: str, text: str) -> None:
        async with semaphore:
            try:
                understanding = await language_model.understand(text)
            except LanguageModelError as error:
                outcome.errors[request_id] = str(error)
                outcome.cost_usd += error.usage.cost_usd
                return
            outcome.intents[request_id] = understanding.intent
            outcome.cost_usd += understanding.usage.cost_usd

    await asyncio.gather(*(one(r, t) for r, t in texts.items()))
    outcome.intents = dict(sorted(outcome.intents.items()))
    return outcome


async def retrieve_all(
    intents: Mapping[str, QueryIntent],
    embedder: Embedder,
    search: CandidateSearch,
    *,
    on_done: Callable[[str, int], None] | None = None,
) -> dict[str, list[Candidate]]:
    """Step 3 for every request, one at a time (M0 is a small shared cluster)."""
    found: dict[str, list[Candidate]] = {}
    for request_id, intent in intents.items():
        vector = await embedder.embed_query(intent.semantic_description)
        found[request_id] = await search.search(
            CandidateQuery(
                vector=vector,
                streamable_any=ALL_STREAMABLE_KEYS,
                exclude_ids=[],
                limits=limits_for(intent),
                limit=SEARCH_LIMIT,
            )
        )
        if on_done is not None:
            on_done(request_id, len(found[request_id]))
    return found
