"""The relevance judge of the ranking eval (feat-022, spec 22 "The judge").

`gpt-6-luna` rates how well each film fits a request: 0 doesn't fit, 1 OK, 2 great fit. It
sees the request text and a TMDB card per film (title, year, runtime, genres, tagline,
overview), not our LLM-written profile, so it judges the film and not our description of it.
The owner rates the same cards at checkpoint 2.

Spike 16's judge disagreed with itself on 26% of items, so every pair is rated 3 times, in
batches of 10 with the film order shuffled each time, and the label is the median vote.
"""

from __future__ import annotations

import asyncio
import hashlib
import random
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from statistics import mean
from typing import Final, Protocol

from openai import AsyncOpenAI
from pydantic import BaseModel, ConfigDict
from pydantic_ai import Agent, ModelRetry, NativeOutput, RunContext, RunUsage
from pydantic_ai.models import Model
from pydantic_ai.settings import ModelSettings

from evals.ranking.schema import JUDGE_REPETITIONS, JudgedPair, LabelSet, Relevance
from watch_tonight.domain.errors import LanguageModelError
from watch_tonight.domain.movie import Movie
from watch_tonight.domain.ports import Usage
from watch_tonight.infra.llm import (
    MODEL_PRICING,
    build_openai_model,
    to_domain_usage,
)
from watch_tonight.infra.settings import Settings

JUDGE_BATCH_SIZE: Final[int] = 10
CARD_OVERVIEW_CHARS: Final[int] = 450
CARD_FORMAT_VERSION: Final[str] = "card-v1"  # part of the prompt hash: a change re-labels
OUTPUT_TOKENS_PER_FILM: Final[int] = 15  # for the cost estimate only

JUDGE_INSTRUCTIONS: Final[str] = """\
You judge search results for a movie recommender. Someone described what they want to watch
tonight. Rate EVERY listed film on how well it fits that request:
- 2 = great fit: clearly matches the mood, tone and pace asked for, how much attention it
  asks of the viewer, and every explicit wish (genre, premise, era, language, audience);
- 1 = OK: fits in part, or fits but misses one wish;
- 0 = doesn't fit.
Judge fit to the request only. Don't judge how good the film is, unless the request asks for
acclaimed, popular or lesser-known films. Ignore where it streams. Use the card and your own
knowledge of the film. The request may be in any language.
Return one rating per film_id, each listed film_id exactly once."""


def judge_prompt_sha256() -> str:
    """Hash of everything that shapes a label; cached labels with another hash are dropped."""
    text = JUDGE_INSTRUCTIONS + "\n" + CARD_FORMAT_VERSION
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


class JudgeCard(BaseModel):
    """What the judge (and the owner, at checkpoint 2) sees of one film."""

    model_config = ConfigDict(frozen=True)

    film_id: int
    title: str
    year: int
    runtime: int
    genres: list[str]
    tagline: str | None
    overview: str | None

    @classmethod
    def from_movie(cls, movie: Movie) -> JudgeCard:
        overview = " ".join((movie.overview or "").split())[:CARD_OVERVIEW_CHARS] or None
        return cls(
            film_id=movie.id,
            title=movie.title,
            year=movie.year,
            runtime=movie.runtime,
            genres=list(movie.genres),
            tagline=movie.tagline or None,
            overview=overview,
        )


def format_card(card: JudgeCard) -> str:
    lines = [
        f"film_id={card.film_id} | {card.title} ({card.year}) | {card.runtime} min | "
        f"{', '.join(card.genres) or 'no genres'}"
    ]
    if card.tagline:
        lines.append(f"  Tagline: {card.tagline}")
    if card.overview:
        lines.append(f"  Overview: {card.overview}")
    return "\n".join(lines)


def format_judge_prompt(request_text: str, cards: Sequence[JudgeCard]) -> str:
    films = "\n".join(format_card(card) for card in cards)
    return f"Request: {request_text}\n\nFilms:\n{films}"


class JudgedFilm(BaseModel):
    film_id: int
    relevance: Relevance


class JudgeBatch(BaseModel):
    ratings: list[JudgedFilm]


def check_batch(batch: JudgeBatch, expected_ids: Sequence[int]) -> list[str]:
    """Every listed film rated exactly once, and nothing else."""
    rated = [r.film_id for r in batch.ratings]
    problems: list[str] = []
    missing = sorted(set(expected_ids) - set(rated))
    extra = sorted(set(rated) - set(expected_ids))
    repeated = sorted({i for i in rated if rated.count(i) > 1})
    if missing:
        problems.append(f"rate these film_ids too: {missing}")
    if extra:
        problems.append(f"these film_ids weren't listed: {extra}")
    if repeated:
        problems.append(f"rate each film_id once; repeated: {repeated}")
    return problems


@dataclass(frozen=True)
class JudgeResult:
    labels: dict[int, Relevance]
    usage: Usage


class RelevanceJudge(Protocol):
    """Like a C# `IRelevanceJudge`: the real adapter, or a fake in offline tests."""

    @property
    def model_name(self) -> str: ...

    async def rate(self, request_text: str, cards: Sequence[JudgeCard]) -> JudgeResult:
        """Raises `LanguageModelError` (with the spent usage) when it can't answer."""
        ...


class PydanticAIRelevanceJudge:
    def __init__(
        self,
        model: Model,
        *,
        model_name: str,
        model_settings: ModelSettings | None = None,
        openai_client: AsyncOpenAI | None = None,
    ) -> None:
        self._model = model
        self._model_name = model_name
        self._model_settings = model_settings
        self._openai_client = openai_client
        self._agent: Agent[list[int], JudgeBatch] = Agent(
            output_type=NativeOutput(JudgeBatch),
            instructions=JUDGE_INSTRUCTIONS,
            deps_type=list[int],
            retries=1,
        )

        @self._agent.output_validator
        def _validate(ctx: RunContext[list[int]], batch: JudgeBatch) -> JudgeBatch:
            problems = check_batch(batch, ctx.deps)
            if problems:
                raise ModelRetry("Fix these problems: " + "; ".join(problems))
            return batch

    @property
    def model_name(self) -> str:
        return self._model_name

    async def aclose(self) -> None:
        if self._openai_client is not None:
            await self._openai_client.close()

    async def rate(self, request_text: str, cards: Sequence[JudgeCard]) -> JudgeResult:
        run_usage = RunUsage()
        try:
            result = await self._agent.run(
                format_judge_prompt(request_text, cards),
                deps=[card.film_id for card in cards],
                model=self._model,
                model_settings=self._model_settings,
                usage=run_usage,
            )
        except Exception as error:
            raise LanguageModelError(
                f"The relevance judge failed on {self._model_name}: {type(error).__name__}",
                usage=to_domain_usage(run_usage, self._model_name),
            ) from error
        return JudgeResult(
            labels={r.film_id: r.relevance for r in result.output.ratings},
            usage=to_domain_usage(run_usage, self._model_name),
        )


def create_openai_relevance_judge(settings: Settings) -> PydanticAIRelevanceJudge:
    """The real judge on the configured model (`gpt-6-luna`); fails fast without the key."""
    model, model_settings, client = build_openai_model(settings)
    return PydanticAIRelevanceJudge(
        model, model_name=settings.llm_model, model_settings=model_settings, openai_client=client
    )


def estimate_call_usd(prompt: str, films: int, model_name: str) -> float:
    """A rough upper estimate (4 characters a token), for the cost guard before a call."""
    pricing = MODEL_PRICING.get(model_name)
    if pricing is None:
        return 0.0
    input_tokens = (len(JUDGE_INSTRUCTIONS) + len(prompt)) / 4
    output_tokens = OUTPUT_TOKENS_PER_FILM * films + 20
    return (
        input_tokens * pricing.input_per_million + output_tokens * pricing.output_per_million
    ) / 1_000_000


@dataclass
class LabelingOutcome:
    labels: LabelSet
    calls: int = 0
    failed_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0
    new_pairs: int = 0
    incomplete_pairs: int = 0  # missing a vote because a call failed; asked again next run
    stopped_by_cost_guard: bool = False
    estimated_usd: float = 0.0
    errors: list[str] = field(default_factory=list[str])


@dataclass(frozen=True)
class _Job:
    request_id: str
    cards: tuple[JudgeCard, ...]
    prompt: str


def _median(votes: Sequence[Relevance]) -> Relevance:
    return sorted(votes)[len(votes) // 2]


async def label_pairs(
    judge: RelevanceJudge,
    *,
    texts: Mapping[str, str],
    cards: Mapping[str, Sequence[JudgeCard]],
    existing: LabelSet | None,
    prompt_sha256: str,
    max_usd: float,
    repetitions: int = JUDGE_REPETITIONS,
    batch_size: int = JUDGE_BATCH_SIZE,
    concurrency: int = 4,
    seed: int = 0,
) -> LabelingOutcome:
    """Label every (request, film) pair in `cards` that isn't labelled yet.

    Cached labels made with another prompt hash are dropped. Each repetition shuffles the
    films of a request before cutting them into batches. A failed call keeps its spent usage
    and leaves its pairs incomplete (not stored, so the next run asks again). The run stops
    before it would pass `max_usd`: up front on the estimate, then before each wave of calls
    on the larger of the estimate and the mean cost so far.
    """
    kept = (
        list(existing.labels) if existing and existing.judge_prompt_sha256 == prompt_sha256 else []
    )
    known = {(p.request_id, p.film_id) for p in kept}
    rng = random.Random(seed)
    pending: dict[str, list[JudgeCard]] = {}
    for request_id in sorted(cards):
        unique = {c.film_id: c for c in cards[request_id] if (request_id, c.film_id) not in known}
        if unique:
            pending[request_id] = list(unique.values())

    jobs: list[_Job] = []
    for _ in range(repetitions):
        for request_id, request_cards in pending.items():
            order = list(request_cards)
            rng.shuffle(order)
            for start in range(0, len(order), batch_size):
                chunk = tuple(order[start : start + batch_size])
                prompt = format_judge_prompt(texts[request_id], chunk)
                jobs.append(_Job(request_id, chunk, prompt))

    spent_before = existing.cost_usd if existing else 0.0
    outcome = LabelingOutcome(
        labels=LabelSet(
            judge_model=judge.model_name,
            judge_prompt_sha256=prompt_sha256,
            cost_usd=spent_before,
            labels=kept,
        )
    )
    estimates = [estimate_call_usd(j.prompt, len(j.cards), judge.model_name) for j in jobs]
    outcome.estimated_usd = sum(estimates)
    if outcome.estimated_usd > max_usd:
        outcome.stopped_by_cost_guard = True
        outcome.incomplete_pairs = sum(len(c) for c in pending.values())
        return outcome

    votes: dict[tuple[str, int], list[Relevance]] = {}
    costs: list[float] = []

    async def run(job: _Job) -> None:
        try:
            result = await judge.rate(texts[job.request_id], job.cards)
        except LanguageModelError as error:
            outcome.failed_calls += 1
            outcome.errors.append(f"{job.request_id}: {error}")
            usage = error.usage
        else:
            usage = result.usage
            for card in job.cards:
                votes.setdefault((job.request_id, card.film_id), []).append(
                    result.labels[card.film_id]
                )
        outcome.calls += 1
        outcome.input_tokens += usage.input_tokens
        outcome.output_tokens += usage.output_tokens
        outcome.cost_usd += usage.cost_usd
        costs.append(usage.cost_usd)

    for start in range(0, len(jobs), concurrency):
        wave = jobs[start : start + concurrency]
        per_call = max(mean(costs) if costs else 0.0, max(estimates[start : start + concurrency]))
        if outcome.cost_usd + per_call * len(wave) > max_usd:
            outcome.stopped_by_cost_guard = True
            break
        await asyncio.gather(*(run(job) for job in wave))

    titles = {(r, c.film_id): c.title for r, cs in pending.items() for c in cs}
    new: list[JudgedPair] = []
    for pair, title in titles.items():
        pair_votes = votes.get(pair, [])
        if len(pair_votes) == repetitions:
            new.append(
                JudgedPair(
                    request_id=pair[0],
                    film_id=pair[1],
                    title=title,
                    votes=pair_votes,
                    label=_median(pair_votes),
                )
            )
    outcome.new_pairs = len(new)
    outcome.incomplete_pairs = len(titles) - len(new)
    outcome.labels = outcome.labels.model_copy(
        update={
            "labels": sorted(kept + new, key=lambda p: (p.request_id, p.film_id)),
            "cost_usd": round(spent_before + outcome.cost_usd, 8),
        }
    )
    return outcome
