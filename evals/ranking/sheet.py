"""The owner's sheet for checkpoint 2 (feat-022, spec 22; changed by the owner on 2027-01-01).

The final top 5 of about 10 requests, in the shipped order. Each film shows the card the
judge saw plus its TMDB rating and a TMDB link. The owner marks each film good pick, fine or
wrong pick, with an optional comment, and the sheet is read back into `owner_check.json`.
The sheet lives in the gitignored cache because it holds TMDB text.

The first sheet (about 50 blind pairs, rated 0-2 for fit) showed that rating fit needs
knowing the films; the owner's 22 ratings from it are kept as notes in the handoff.
"""

from __future__ import annotations

import random
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Final, get_args

from evals.ranking.judge import JudgeCard
from evals.ranking.schema import RankingRequest, RequestSet, Verdict
from watch_tonight.domain.movie import Movie
from watch_tonight.domain.vocabulary import AcclaimPreference, Specificity

TMDB_MOVIE_URL: Final[str] = "https://www.themoviedb.org/movie/"
_PICK = re.compile(
    r"<!-- pick (?P<request>[a-z0-9-]+) (?P<film>\d+) -->[ \t]*\n"
    r"Verdict[^:\n]*:[ \t]*(?P<verdict>[^\n]*)"
    r"(?:\nComment:[ \t]*(?P<comment>[^\n]*))?"
)
_VERDICTS: Final[dict[str, Verdict]] = {
    "good": "good",
    "g": "good",
    "fine": "fine",
    "f": "fine",
    "wrong": "wrong",
    "w": "wrong",
}


def _hint(field: str, value: str) -> Callable[[RankingRequest], bool]:
    return lambda request: getattr(request.hints, field) == value


def select_requests(request_set: RequestSet, *, count: int = 10, seed: int = 0) -> list[str]:
    """`count` requests that cover each expected `specificity` and `acclaim_preference`, a
    classic request and an easy one, filled up with random others; in `requests.json` order.
    The hints are the owner's expected ones, so a hint step 2 never sets is still covered."""
    rng = random.Random(seed)
    requests = list(request_set.requests)
    needs: list[Callable[[RankingRequest], bool]] = [
        *(_hint("specificity", v) for v in get_args(Specificity)),
        *(_hint("acclaim_preference", v) for v in get_args(AcclaimPreference)),
        _hint("era_mode", "classic_or_any_era"),
        lambda request: "easy" in request.tags,
    ]
    chosen: list[str] = []
    for need in needs:
        if any(need(r) for r in requests if r.id in chosen):
            continue
        options = [r.id for r in requests if need(r) and r.id not in chosen]
        if options:
            chosen.append(rng.choice(options))
    rest = [r.id for r in requests if r.id not in chosen]
    rng.shuffle(rest)
    chosen += rest[: max(0, count - len(chosen))]
    position = {r.id: i for i, r in enumerate(requests)}
    return sorted(chosen, key=position.__getitem__)


def _rating(movie: Movie) -> str:
    if movie.tmdb_vote_average is None or not movie.tmdb_vote_count:
        return "no TMDB rating"
    return f"TMDB {movie.tmdb_vote_average:.1f} ({movie.tmdb_vote_count:,} votes)"


def write_sheet(
    request_ids: Sequence[str],
    *,
    top5: Mapping[str, Sequence[Movie]],
    texts: Mapping[str, str],
) -> str:
    lines = [
        "# Checkpoint 2: the final top 5",
        "",
        "These are the real top 5 of the new order for 10 requests. For each film, type "
        "**good** (a good pick: you would be glad to get it), **fine** (OK) or **wrong** (a "
        'wrong pick) after "Verdict:". Judge it as a user would: fit, age, how well known '
        'and how well rated it is all count. A comment after "Comment:" is optional. Ignore '
        "where it streams. Save the file, then tell the agent.",
        "",
    ]
    for number, request_id in enumerate(request_ids, start=1):
        lines += [f"## {number}. {request_id}", "", f"**Request:** {texts[request_id]}", ""]
        for rank, movie in enumerate(top5[request_id], start=1):
            card = JudgeCard.from_movie(movie)
            genres = ", ".join(card.genres) or "no genres"
            lines += [
                f"### {number}.{rank} {card.title} ({card.year})",
                "",
                f"{card.runtime} min · {genres} · {_rating(movie)} · "
                f"[TMDB]({TMDB_MOVIE_URL}{card.film_id})",
                "",
            ]
            if card.tagline:
                lines += [f"*{card.tagline}*", ""]
            if card.overview:
                lines += [card.overview, ""]
            lines += [
                f"<!-- pick {request_id} {movie.id} -->",
                "Verdict (good, fine or wrong): ",
                "Comment: ",
                "",
            ]
    return "\n".join(lines)


class SheetError(ValueError):
    """A verdict is missing or isn't good, fine or wrong."""


@dataclass(frozen=True)
class ParsedPick:
    request_id: str
    film_id: int
    verdict: Verdict
    comment: str | None


def parse_sheet(text: str) -> list[ParsedPick]:
    picks: list[ParsedPick] = []
    problems: list[str] = []
    for match in _PICK.finditer(text):
        raw = match.group("verdict").strip()
        pick = f"{match.group('request')}/{match.group('film')}"
        verdict = _VERDICTS.get(raw.lower())
        if verdict is None:
            problems.append(f"{pick}: {raw!r}" if raw else f"{pick}: no verdict")
            continue
        comment = (match.group("comment") or "").strip() or None
        picks.append(
            ParsedPick(
                request_id=match.group("request"),
                film_id=int(match.group("film")),
                verdict=verdict,
                comment=comment,
            )
        )
    if problems:
        raise SheetError("Missing or invalid verdicts: " + "; ".join(problems))
    return picks
