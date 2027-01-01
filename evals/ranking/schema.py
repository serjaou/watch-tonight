"""File formats of the ranking eval (feat-022), validated on load.

Committed (no TMDB text in any of them):
- `requests.json`: the requests, each a golden request ID or its own text, with the ranking
  hints the owner expects step 2 to give it, and tags (`easy`: the "no demanding film in
  the top 5" check).
- `intents.json`: step 2's answer for each request, so every run ranks the same intents.
- `labels.json`: the judge's votes and median label per (request, film).
- `owner_check.json`: the owner's blind ratings of about 50 of those pairs.
- `report.json`: the committed run (`scorer.RankingEvalReport`).

Gitignored, in `.cache/evals/ranking/`: step 3's candidates, which hold TMDB data.
"""

from __future__ import annotations

from collections import Counter
from pathlib import Path
from typing import Annotated, Final, Literal, Self, get_args

from pydantic import BaseModel, ConfigDict, Field, model_validator

from evals.extraction.schema import PROMPT_MAX_CHARS, GoldenDataset
from watch_tonight.domain.intent import QueryIntent
from watch_tonight.domain.movie import Movie
from watch_tonight.domain.vocabulary import AcclaimPreference, EraMode, Specificity

Relevance = Literal[0, 1, 2]  # 0 doesn't fit, 1 OK, 2 great fit
EASY_TAG: Final[str] = "easy"
MIN_EASY_REQUESTS: Final[int] = 3
JUDGE_REPETITIONS: Final[int] = 3

_ID_PATTERN: Final[str] = r"^[a-z0-9][a-z0-9-]*$"


class RankingHints(BaseModel):
    """The ranking hints the owner expects step 2 to set for a request."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    specificity: Specificity
    era_mode: EraMode
    acclaim_preference: AcclaimPreference


class RankingRequest(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    id: Annotated[str, Field(pattern=_ID_PATTERN)]
    golden_id: str | None = None
    text: str | None = None
    tags: list[str] = Field(default_factory=list[str])
    hints: RankingHints
    notes: str | None = None

    @model_validator(mode="after")
    def _one_source_of_text(self) -> Self:
        if (self.golden_id is None) == (self.text is None):
            raise ValueError(f"{self.id}: give exactly one of `golden_id` and `text`")
        if self.golden_id is not None and self.golden_id != self.id:
            raise ValueError(f"{self.id}: a golden request keeps its golden ID as its `id`")
        if self.text is not None and not 1 <= len(self.text.strip()) <= PROMPT_MAX_CHARS:
            raise ValueError(f"{self.id}: text must be 1-{PROMPT_MAX_CHARS} characters (P4)")
        return self


class RequestSet(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    schema_version: Literal[1]
    requests: list[RankingRequest]

    @model_validator(mode="after")
    def _unique_ids(self) -> Self:
        repeated = [i for i, n in Counter(r.id for r in self.requests).items() if n > 1]
        if repeated:
            raise ValueError(f"Repeated request IDs: {repeated}")
        return self

    def easy_ids(self) -> set[str]:
        return {r.id for r in self.requests if EASY_TAG in r.tags}


def load_request_set(path: Path) -> RequestSet:
    return RequestSet.model_validate_json(path.read_text(encoding="utf-8"))


def check_request_set(request_set: RequestSet, golden: GoldenDataset) -> list[str]:
    """Problems that schema validation alone can't see; empty when the set is usable."""
    problems: list[str] = []
    golden_ids = {case.id for case in golden.cases}
    for request in request_set.requests:
        if request.golden_id is not None and request.golden_id not in golden_ids:
            problems.append(f"{request.id}: no golden request with that ID")
    hints = [r.hints for r in request_set.requests]
    for value in get_args(Specificity):
        if value not in {h.specificity for h in hints}:
            problems.append(f"no request with specificity {value!r}")
    for value in get_args(AcclaimPreference):
        if value not in {h.acclaim_preference for h in hints}:
            problems.append(f"no request with acclaim_preference {value!r}")
    if "classic_or_any_era" not in {h.era_mode for h in hints}:
        problems.append("no request with era_mode 'classic_or_any_era'")
    if len(request_set.easy_ids()) < MIN_EASY_REQUESTS:
        problems.append(f"fewer than {MIN_EASY_REQUESTS} requests tagged {EASY_TAG!r}")
    return problems


def request_texts(request_set: RequestSet, golden: GoldenDataset) -> dict[str, str]:
    """Each request's text: its own, or its golden request's."""
    golden_texts = {case.id: case.text for case in golden.cases}
    return {
        r.id: r.text if r.text is not None else golden_texts[r.golden_id or r.id]
        for r in request_set.requests
    }


class IntentSet(BaseModel):
    """Step 2's answers, committed so every run ranks the same intents."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    schema_version: Literal[1] = 1
    model: str
    prompt_sha256: str
    created_at_utc: str
    cost_usd: float
    intents: dict[str, QueryIntent]


class JudgedPair(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    request_id: str
    film_id: int
    title: str
    votes: Annotated[list[Relevance], Field(min_length=JUDGE_REPETITIONS)]
    label: Relevance

    @model_validator(mode="after")
    def _label_is_the_median(self) -> Self:
        if self.label != sorted(self.votes)[len(self.votes) // 2]:
            raise ValueError(f"{self.request_id}/{self.film_id}: label isn't the median vote")
        return self


class LabelSet(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    schema_version: Literal[1] = 1
    judge_model: str
    judge_prompt_sha256: str
    cost_usd: float = 0.0  # every labelling run so far, including dropped labels
    labels: list[JudgedPair] = Field(default_factory=list[JudgedPair])

    def by_pair(self) -> dict[tuple[str, int], JudgedPair]:
        return {(p.request_id, p.film_id): p for p in self.labels}


Verdict = Literal["good", "fine", "wrong"]


class OwnerPick(BaseModel):
    """One film of a final top 5, as the owner marked it."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    request_id: str
    film_id: int
    title: str
    verdict: Verdict
    comment: str | None = None


class OwnerCheck(BaseModel):
    """The owner's check of the final top 5 (checkpoint 2, changed 2027-01-01): every film of
    the `setting`'s top 5 for about 10 requests, marked good pick, fine or wrong pick."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    schema_version: Literal[2] = 2
    rated_on: str
    setting: str
    picks: list[OwnerPick]

    def top5_by_request(self) -> dict[str, list[int]]:
        """The checked films of each request, in the sheet's order (the ranking's order)."""
        top5: dict[str, list[int]] = {}
        for pick in self.picks:
            top5.setdefault(pick.request_id, []).append(pick.film_id)
        return top5


class CandidateCache(BaseModel):
    """Step 3's 150 candidates per request (gitignored: the films hold TMDB data)."""

    model_config = ConfigDict(extra="forbid")

    schema_version: Literal[1] = 1
    created_at_utc: str
    database: str
    films: int
    films_with_vector: int
    embedding_model: str
    films_without_quality: int  # among films with a vector; the gate should make it 0
    popularity_percentiles: dict[str, float]  # TMDB popularity over films with a vector
    streamable_keys: list[str]
    movies: dict[int, Movie]  # without vectors
    candidates: dict[str, list[tuple[int, float]]]  # request ID → (film ID, cosine)


def load_json[T: BaseModel](model: type[T], path: Path) -> T:
    return model.model_validate_json(path.read_text(encoding="utf-8"))


def save_json(document: BaseModel, path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(document.model_dump_json(indent=2) + "\n", encoding="utf-8")
