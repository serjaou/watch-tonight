"""The owner's rating sheet for checkpoint 2 (feat-022, spec 22).

About 50 (request, film) pairs, spread over the judge's 0/1/2 labels and over the requests,
each shown with the same card the judge saw plus a TMDB link, and never the judge's label.
The owner types 0, 1 or 2 after each "Rating:" and the sheet is read back into
`owner_check.json`. The sheet lives in the gitignored cache because it holds TMDB text.
"""

from __future__ import annotations

import random
import re
from collections import Counter
from collections.abc import Collection, Mapping, Sequence
from typing import Final

from evals.ranking.judge import JudgeCard
from evals.ranking.schema import LabelSet, Relevance

TMDB_MOVIE_URL: Final[str] = "https://www.themoviedb.org/movie/"
_PAIR = re.compile(
    r"<!-- pair (?P<request>[a-z0-9-]+) (?P<film>\d+) -->\s*\nRating[^:\n]*:[ \t]*(?P<rating>\S*)"
)

Pair = tuple[str, int]


def select_pairs(
    labels: LabelSet,
    *,
    count: int,
    exclude: Collection[Pair] = (),
    seed: int = 0,
) -> list[Pair]:
    """About `count / 3` pairs per judge label (fewer when a label is rare, the rest from
    the others), spread over the requests, in a shuffled order."""
    rng = random.Random(seed)
    buckets: dict[int, list[Pair]] = {0: [], 1: [], 2: []}
    for pair in labels.labels:
        key = (pair.request_id, pair.film_id)
        if key not in exclude:
            buckets[pair.label].append(key)
    for bucket in buckets.values():
        rng.shuffle(bucket)
    chosen: list[Pair] = []
    per_request: Counter[str] = Counter()
    # Fill evenly across labels; within a label, prefer the least-used request.
    while len(chosen) < count and any(buckets.values()):
        for label in (0, 1, 2):
            bucket = buckets[label]
            if not bucket or len(chosen) >= count:
                continue
            best = min(range(len(bucket)), key=lambda i: per_request[bucket[i][0]])
            pair = bucket.pop(best)
            per_request[pair[0]] += 1
            chosen.append(pair)
    rng.shuffle(chosen)
    return chosen


def write_sheet(
    pairs: Sequence[Pair],
    *,
    texts: Mapping[str, str],
    cards: Mapping[Pair, JudgeCard],
) -> str:
    lines = [
        "# Rating sheet: does this film fit the request?",
        "",
        "For each pair, type **0** (doesn't fit), **1** (OK) or **2** (great fit) after "
        '"Rating:". Judge fit to the request only (mood, tone, pace, how much attention it '
        "asks, and any explicit wish), not how good the film is, unless the request asks for "
        "acclaimed, popular or lesser-known films. Ignore where it streams. The judge's "
        "label is hidden on purpose. Save the file, then tell the agent.",
        "",
    ]
    for number, (request_id, film_id) in enumerate(pairs, start=1):
        card = cards[(request_id, film_id)]
        genres = ", ".join(card.genres) or "no genres"
        lines += [
            f"## {number}. {request_id}",
            "",
            f"**Request:** {texts[request_id]}",
            "",
            f"**Film:** {card.title} ({card.year}) · {card.runtime} min · {genres} · "
            f"[TMDB]({TMDB_MOVIE_URL}{card.film_id})",
            "",
        ]
        if card.tagline:
            lines += [f"*{card.tagline}*", ""]
        if card.overview:
            lines += [card.overview, ""]
        lines += [f"<!-- pair {request_id} {film_id} -->", "Rating (0, 1 or 2): ", ""]
    return "\n".join(lines)


class SheetError(ValueError):
    """A rating is missing or isn't 0, 1 or 2."""


def parse_sheet(text: str) -> list[tuple[str, int, Relevance]]:
    ratings: list[tuple[str, int, Relevance]] = []
    problems: list[str] = []
    for match in _PAIR.finditer(text):
        raw = match.group("rating")
        pair = f"{match.group('request')}/{match.group('film')}"
        if raw not in {"0", "1", "2"}:
            problems.append(f"{pair}: {raw!r}" if raw else f"{pair}: no rating")
            continue
        rating: Relevance = 0 if raw == "0" else 1 if raw == "1" else 2
        ratings.append((match.group("request"), int(match.group("film")), rating))
    if problems:
        raise SheetError("Missing or invalid ratings: " + "; ".join(problems))
    return ratings
