"""Acceptance tests for feat-035, admission with the feat-026 gate, without the era rule
(docs/specs/35-admission.md). Test names match the spec.

Tests 1 and 4 to 10 run offline with in-memory doubles: TMDB's crawl and bundles come from a
fake `CatalogueSource` that maps bundles with the real mapping code; where the answer's
shape matters, the real `TmdbClient` (test 9) or `WikidataClient` (test 6) run over
`httpx.MockTransport`. Tests 2 and 3 use `mongodb-atlas-local` (`integration`); test 11
calls the real TMDB (`live_tmdb`, free). Every film, person, id and score here is made up.
"""

import asyncio
import math
import re
from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from datetime import UTC, date, datetime, timedelta
from typing import Any, Final
from urllib.parse import parse_qs

import httpx
import pytest
from pymongo.asynchronous.database import AsyncDatabase
from testcontainers.community.mongodb import MongoDBAtlasLocalContainer
from tests.acceptance.walking_skeleton_fixtures import (
    BASE_REQUEST,
    FixedEmbedder,
    ScriptedLanguageModel,
    film,
)

from watch_tonight.api.app import create_app
from watch_tonight.application.admit_films import AdmitFilms
from watch_tonight.application.refresh_availability import RefreshAvailability
from watch_tonight.application.search_movies import SearchMovies
from watch_tonight.domain.admission import (
    ADMISSION_KIND,
    CRITIC_REFRESH_KIND,
    GATE_VERSION,
    PRIOR_MEAN,
    PRIOR_VOTES,
    Crawl,
    CrawledFilm,
    CriticRefreshCounts,
    CriticSignals,
    FilmDetails,
    bundle_rejection,
    old_film_rule,
    screen,
    signals_from_crawl,
    weighted_rating,
)
from watch_tonight.domain.availability import REFRESH_KIND
from watch_tonight.domain.errors import CriticSourceError, MovieSourceAuthError, MovieSourceError
from watch_tonight.domain.movie import CatalogueMovie, Credits
from watch_tonight.domain.ports import RunLog
from watch_tonight.domain.runs import IngestionRun
from watch_tonight.infra.memory import InMemoryCatalogue
from watch_tonight.infra.mongodb import (
    ATLAS_LOCAL_IMAGE,
    CRITIC_FIELDS,
    MOVIES,
    SIGNAL_FIELDS,
    Document,
    MongoCatalogue,
    connect,
    document_to_run,
    ensure_catalogue,
    run_to_document,
    wait_until_searchable,
)
from watch_tonight.infra.settings import Settings
from watch_tonight.infra.tmdb import TmdbClient, release_windows
from watch_tonight.infra.tmdb_mapping import film_details_from_bundle
from watch_tonight.infra.wikidata import TOMATOMETER, WikidataClient
from watch_tonight.jobs import daily as daily_job
from watch_tonight.jobs.common import exit_code

RUN: Final = datetime(2026, 12, 30, 4, 0, tzinfo=UTC)
YEAR: Final = RUN.year
PROVENANCE_KEYS: Final = (
    "profile",
    "embedding",
    "embedding_model",
    "prompt_version",
    "model",
    "source_hash",
    "updated_at",
)

Bundle = dict[str, Any]
BundleAnswer = Bundle | int  # a bundle, or an HTTP status (404, 500, 401)


# --- Builders and doubles --------------------------------------------------------------------


def average_for(wr: float, votes: int) -> float:
    """The TMDB average that gives this weighted rating with this many votes."""
    average = (wr * (votes + PRIOR_VOTES) - PRIOR_VOTES * PRIOR_MEAN) / votes
    while weighted_rating(average, votes) < wr:  # never just under it by rounding
        average = math.nextafter(average, math.inf)
    return average


def crawled(
    movie_id: int,
    *,
    age: int = 5,
    votes: int = 500,
    wr: float = 7.0,
    genres: Sequence[int] = (18,),
    countries: Sequence[str] = ("ES",),
    overview: bool = True,
    poster: bool = True,
) -> CrawledFilm:
    """A `/discover/movie` row: released `age` years before the run, with this WR."""
    return CrawledFilm(
        id=movie_id,
        title=f"Made-up film {movie_id}",
        release_date=f"{YEAR - age}-06-15",
        vote_average=average_for(wr, votes),
        vote_count=votes,
        popularity=10.0 + movie_id % 7,
        genre_ids=list(genres),
        has_overview=overview,
        has_poster=poster,
        countries=list(countries),
    )


def old_film(movie_id: int) -> CrawledFilm:
    """Older than 25 years, WR below 6.3 and under 1,000 votes: the old-film rule needs a
    critic score of 70 or star power of 15 to admit it."""
    return crawled(movie_id, age=30, votes=500, wr=6.0)


def bundle(
    row: CrawledFilm,
    *,
    cast: Sequence[int] = (1, 2, 3, 4, 5),
    names: Mapping[int, str] | None = None,
    flat_rate: Sequence[tuple[str, int]] = (("ES", 8),),
    **overrides: Any,
) -> Bundle:
    """The TMDB bundle of a crawled film (`/movie/{id}?append_to_response=...`)."""
    providers: dict[str, Any] = {}
    for country, provider in flat_rate:
        providers.setdefault(country, {"flatrate": []})["flatrate"].append(
            {"provider_id": provider, "provider_name": f"Provider {provider}"}
        )
    body: Bundle = {
        "id": row.id,
        "title": row.title,
        "original_title": row.title,
        "original_language": "en",
        "release_date": row.release_date,
        "runtime": 101,
        "overview": f"{row.title} is a made-up film for tests.",
        "tagline": "",
        "poster_path": f"/poster-{row.id}.jpg",
        "genres": [{"id": 18, "name": "Drama"}],
        "belongs_to_collection": None,
        "vote_average": row.vote_average,
        "vote_count": row.vote_count,
        "popularity": row.popularity,
        "keywords": {"keywords": [{"id": 1, "name": "friendship"}]},
        "release_dates": {"results": []},
        "credits": {
            "cast": [
                {"id": person, "name": (names or {}).get(person, f"Person {person}"), "order": i}
                for i, person in enumerate(cast)
            ],
            "crew": [{"id": 900, "name": "A Director", "job": "Director"}],
        },
        "watch/providers": {"results": providers},
    }
    return body | overrides


def stored_film(
    movie_id: int,
    *,
    cast_ids: Sequence[int] = (),
    names: Sequence[str] = (),
    streamable: Sequence[str] = ("ES:8",),
    checked_at: datetime | None = RUN - timedelta(days=3),
) -> CatalogueMovie:
    """A film already stored, critic-checked unless `checked_at` is None."""
    return CatalogueMovie(
        id=movie_id,
        title=f"Stored film {movie_id}",
        year=2010,
        runtime=100,
        original_language="en",
        collection_id=None,
        certification_us=None,
        certification_es=None,
        poster_path=f"/stored-{movie_id}.jpg",
        streamable=list(streamable),
        availability_updated_at=RUN - timedelta(days=1),
        genres=["Drama"],
        overview="A stored made-up film.",
        credits=Credits(directors=["A Director"], cast=list(names)),
        cast_ids=list(cast_ids),
        critic_checked_at=checked_at,
    )


class FakeCatalogueSource:
    """The `CatalogueSource` port: a fixed crawl, and bundles mapped by the real mapping.
    A film without a bundle is unknown to TMDB (404); 500 fails after retries; 401 is a
    rejected key. Records every bundle request."""

    def __init__(
        self,
        films: Sequence[CrawledFilm],
        bundles: Mapping[int, BundleAnswer] | None = None,
        *,
        pages: int = 100,
        pages_failed: int = 0,
        windows_lost: int = 0,
        crawl_error: Exception | None = None,
    ) -> None:
        self.films = list(films)
        self.bundles: dict[int, BundleAnswer] = dict(bundles or {})
        self.pages = pages
        self.pages_failed = pages_failed
        self.windows_lost = windows_lost
        self.crawl_error = crawl_error
        self.details_calls: list[int] = []

    async def crawl(self, *, until_year: int) -> Crawl:
        if self.crawl_error is not None:
            raise self.crawl_error
        return Crawl(
            films=self.films,
            pages=self.pages,
            pages_failed=self.pages_failed,
            windows_lost=self.windows_lost,
        )

    async def film_details(self, movie_id: int, *, fetched_at: datetime) -> FilmDetails:
        self.details_calls.append(movie_id)
        answer = self.bundles.get(movie_id, 404)
        if answer == 401:
            raise MovieSourceAuthError("TMDB rejected the API key (HTTP 401)")
        if answer == 404:
            return FilmDetails(movie=None, problems=["TMDB doesn't know the film (HTTP 404)"])
        if isinstance(answer, int):
            raise MovieSourceError(f"TMDB /movie/{movie_id}: HTTP {answer}")
        return film_details_from_bundle(answer, fetched_at=fetched_at)


class FakeCritics:
    """The `CriticSource` port: signals by id; a batch holding a `failing` id fails."""

    def __init__(
        self, signals: Mapping[int, CriticSignals] | None = None, *, failing: Collection[int] = ()
    ) -> None:
        self.signals = dict(signals or {})
        self.failing = set(failing)
        self.batches: list[list[int]] = []

    @property
    def queried(self) -> list[int]:
        return [movie_id for batch in self.batches for movie_id in batch]

    async def critic_signals(self, movie_ids: Sequence[int]) -> dict[int, CriticSignals]:
        self.batches.append(list(movie_ids))
        if self.failing & set(movie_ids):
            raise CriticSourceError("Wikidata: HTTP 503")
        return {i: self.signals[i] for i in movie_ids if i in self.signals}


class FakeMovieSource:
    """The refresh's `MovieSource` port: every film streams on these keys."""

    def __init__(self, keys: Sequence[str] = ("ES:8",)) -> None:
        self.keys = list(keys)

    async def flat_rate_availability(self, movie_id: int) -> list[str] | None:
        return list(self.keys)


def fixed_clock(at: datetime) -> Callable[[], datetime]:
    return lambda: at


def admit(
    source: FakeCatalogueSource,
    critics: Any,
    catalogue: Any,
    *,
    at: datetime | Callable[[], datetime] = RUN,
    **options: Any,
) -> AdmitFilms:
    clock = fixed_clock(at) if isinstance(at, datetime) else at
    return AdmitFilms(source, critics, catalogue, catalogue, clock=clock, **options)


async def recent_critic_refresh(runs: RunLog, at: datetime) -> None:
    """A completed monthly critic refresh at `at`, so the run checks only new films."""
    started = IngestionRun[CriticRefreshCounts](
        kind=CRITIC_REFRESH_KIND, status="running", started_at=at, counts=CriticRefreshCounts()
    )
    run_id = await runs.start_run(started)
    await runs.finish_run(
        started.model_copy(update={"id": run_id, "status": "completed", "finished_at": at})
    )


def by_kind(catalogue: InMemoryCatalogue, kind: str) -> list[IngestionRun[Any]]:
    return [run for run in catalogue.runs if run.kind == kind]


def stored_ids(catalogue: InMemoryCatalogue) -> set[int]:
    return {m.id for m in catalogue.films()}


# --- 1. The gate ------------------------------------------------------------------------------


def outcome(row: CrawledFilm) -> tuple[str, str | None]:
    verdict = screen(row, run_year=YEAR)
    if verdict.admitted_by is not None:
        return ("admitted", verdict.admitted_by)
    if verdict.rejected_for is not None:
        return ("rejected", verdict.rejected_for)
    return ("open", None)


def test_gate_admits_and_rejects_at_each_threshold() -> None:
    # The floor: WR >= 5.0 and at least one genre.
    assert outcome(crawled(1, wr=4.99)) == ("rejected", "floor")
    assert outcome(crawled(2, wr=5.0)) == ("admitted", "votes")
    assert outcome(crawled(3, genres=())) == ("rejected", "floor")

    # The vote rule (G7): 20 votes if age <= 1, 60 if <= 3, 120 if <= 10, else 200.
    for age, need in [(1, 20), (3, 60), (10, 120), (11, 200)]:
        assert outcome(crawled(10 + age, age=age, votes=need - 1)) == ("rejected", "votes")
        assert outcome(crawled(20 + age, age=age, votes=need)) == ("admitted", "votes")

    # The old-film rule: age > 25 with WR < 6.3 needs 1,000 votes, critic 70 or star power 15.
    assert outcome(crawled(30, age=26, votes=999, wr=6.0)) == ("open", None)
    assert old_film_rule(critic_score=69, star_power=14) is None  # rejected: old_film
    assert old_film_rule(critic_score=None, star_power=None) is None
    assert outcome(crawled(31, age=26, votes=1_000, wr=6.0)) == ("admitted", "old_popular")
    assert old_film_rule(critic_score=70, star_power=14) == "critic"
    assert old_film_rule(critic_score=69, star_power=15) == "star_power"
    assert outcome(crawled(32, age=26, votes=999, wr=6.3)) == ("admitted", "votes")
    assert outcome(crawled(33, age=25, votes=999, wr=5.5)) == ("admitted", "votes")

    # The data checks: on the crawl row where it shows them, and on the bundle.
    assert outcome(crawled(40, overview=False)) == ("rejected", "data")
    assert outcome(crawled(41, poster=False)) == ("rejected", "data")
    assert outcome(crawled(42, age=-1)) == ("rejected", "data")  # a future release
    good = crawled(43)
    assert bundle_rejection(film_details_from_bundle(bundle(good), fetched_at=RUN)) is None
    broken_bundles: list[dict[str, Any]] = [{"overview": ""}, {"poster_path": None}, {"runtime": 0}]
    for broken in broken_bundles:
        details = film_details_from_bundle(bundle(good, **broken), fetched_at=RUN)
        assert details.movie is None
        assert bundle_rejection(details) == "data", broken


# --- 2. Unprofiled films stored, stored films intact (integration) -----------------------------


@pytest.fixture(scope="module")
def atlas_uri() -> Iterator[str]:
    with MongoDBAtlasLocalContainer(ATLAS_LOCAL_IMAGE) as container:
        yield container.get_connection_url()


async def documents(database: AsyncDatabase[Document]) -> dict[int, Document]:
    return {int(d["_id"]): d async for d in database[MOVIES].find({}, sort=[("_id", 1)])}


def without(document: Document, fields: Collection[str]) -> Document:
    return {k: v for k, v in document.items() if k not in fields}


@pytest.mark.integration
@pytest.mark.asyncio(loop_scope="module")
async def test_admission_stores_unprofiled_films_and_keeps_stored_films_intact(
    atlas_uri: str,
) -> None:
    checked = RUN - timedelta(days=3)
    profiled = [
        film(9201, "Stored One", similarity=0.9, streamable=["ES:8"]),
        film(9202, "Stored Two", similarity=0.8, streamable=["ES:337"]),
        film(9203, "Stored Three", similarity=0.7, streamable=["US:8"]),
    ]
    profiled = [m.model_copy(update={"critic_checked_at": checked}) for m in profiled]
    database = connect(atlas_uri, timeout_ms=10_000)["admission_store"]
    try:
        await ensure_catalogue(database)
        catalogue = MongoCatalogue(database)
        await catalogue.upsert_many(profiled)
        await recent_critic_refresh(catalogue, checked)

        new = crawled(9204, age=3, votes=300, wr=7.2)
        listed = [new] + [
            crawled(m.id, age=11, votes=900 + i, wr=6.9) for i, m in enumerate(profiled)
        ]
        source = FakeCatalogueSource(listed, {9204: bundle(new, cast=(11, 12, 13, 14, 15, 16))})
        critics = FakeCritics({9204: CriticSignals(metacritic=81, awards=2)})

        seed = await documents(database)
        run = await admit(source, critics, catalogue).run()
        first = await documents(database)

        assert run.status == "completed"
        assert run.counts.admitted.votes == 1
        doc = first[9204]
        for key in PROVENANCE_KEYS:
            assert key not in doc, key
        assert doc["title"] == new.title
        assert doc["year"] == YEAR - 3
        assert doc["runtime"] == 101
        assert doc["genres"] == ["Drama"]
        assert doc["keywords"] == ["friendship"]
        assert doc["credits"]["cast"] == [f"Person {p}" for p in (11, 12, 13, 14, 15)]
        assert doc["credits"]["directors"] == ["A Director"]
        assert doc["cast_ids"] == [11, 12, 13, 14, 15]
        assert doc["streamable"] == ["ES:8"]
        assert doc["unstreamable_since"] is None
        assert doc["availability_updated_at"] == RUN
        assert doc["quality_score"] == signals_from_crawl(new).quality_score
        assert doc["tmdb_vote_count"] == 300
        assert (doc["admitted_at"], doc["admitted_by"], doc["gate_version"]) == (
            RUN,
            "votes",
            GATE_VERSION,
        )
        assert doc["metadata_fetched_at"] == RUN
        assert (doc["critic_score"], doc["critic_source"], doc["awards_count"]) == (
            81,
            "metacritic",
            2,
        )

        for movie, row in zip(profiled, listed[1:], strict=True):
            before, after = seed[movie.id], first[movie.id]
            # Only today's TMDB numbers change: profile, vector, availability, provenance stay.
            assert without(after, SIGNAL_FIELDS) == without(before, SIGNAL_FIELDS)
            signals = signals_from_crawl(row)
            assert after["tmdb_vote_count"] == signals.tmdb_vote_count
            assert after["tmdb_vote_average"] == signals.tmdb_vote_average
            assert after["tmdb_popularity"] == signals.tmdb_popularity
            assert after["quality_score"] == signals.quality_score

        # The same answers the next day: nothing admitted, every document identical.
        again = await admit(source, critics, catalogue, at=RUN + timedelta(days=1)).run()
        assert again.status == "completed"
        assert (again.counts.candidates, again.counts.admitted.votes) == (0, 0)
        assert await documents(database) == first
    finally:
        await database.client.close()


# --- 3. Search never returns a film without a profile (integration) ---------------------------


@pytest.mark.integration
@pytest.mark.asyncio(loop_scope="module")
async def test_search_ignores_films_without_a_profile(atlas_uri: str) -> None:
    profiled = [
        film(9301, "Profiled One", similarity=0.9, streamable=["ES:8"]),
        film(9302, "Profiled Two", similarity=0.8, streamable=["ES:8"]),
        film(9303, "Profiled Three", similarity=0.7, streamable=["ES:8"]),
    ]
    database = connect(atlas_uri, timeout_ms=10_000)["admission_search"]
    try:
        await ensure_catalogue(database)
        catalogue = MongoCatalogue(database)
        await catalogue.upsert_many(profiled)
        assert await wait_until_searchable(database) == 3
        await recent_critic_refresh(catalogue, RUN - timedelta(days=1))

        newcomer = crawled(9304, age=11, votes=800, wr=7.5)
        source = FakeCatalogueSource(
            [newcomer, *(crawled(m.id) for m in profiled)], {9304: bundle(newcomer)}
        )
        run = await admit(source, FakeCritics(), catalogue).run()
        assert run.counts.admitted.votes == 1
        assert await database[MOVIES].count_documents({"_id": 9304}) == 1

        # Search straight after the write, without waiting for the search index.
        llm = ScriptedLanguageModel()
        app = create_app(SearchMovies(llm, FixedEmbedder(), catalogue, catalogue))
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.post("/search", json=BASE_REQUEST | {"providers": [8]})

        assert response.status_code == 200
        returned = {result["id"] for result in response.json()["results"]}
        assert returned == {9301, 9302, 9303}
        assert 9304 not in llm.received_ids
        assert await wait_until_searchable(database) == 3  # films with a vector only
    finally:
        await database.client.close()


# --- 4. Star power counts TMDB person ids ------------------------------------------------------


async def test_star_power_counts_person_ids_over_stored_films() -> None:
    # Person 101 tops 15 stored films; person 202 has the same name and tops 14.
    films = [stored_film(1000 + i, cast_ids=(101, 1, 2), names=["Sam Lee"]) for i in range(15)]
    films += [stored_film(1100 + i, cast_ids=(202, 1, 2), names=["Sam Lee"]) for i in range(14)]
    # Persons 303 and 404 top 14 stored films each.
    films += [stored_film(1200 + i, cast_ids=(303,)) for i in range(14)]
    films += [stored_film(1300 + i, cast_ids=(404,)) for i in range(14)]
    catalogue = InMemoryCatalogue(films)
    await recent_critic_refresh(catalogue, RUN - timedelta(days=1))

    rows = {
        9401: (old_film(9401), (101, 7, 8)),  # 101 among the top 3 -> star power
        9402: (old_film(9402), (202, 7, 8)),  # same name, other person -> 14
        9403: (old_film(9403), (7, 8, 9, 101, 6)),  # 101 billed 4th
        9404: (crawled(9404, age=5), (303, 7)),  # admitted by votes: 303 reaches 15
        9405: (old_film(9405), (303, 7)),
        9406: (old_film(9406), (404, 7)),  # 404 stays at 14 ...
        9407: (old_film(9407), (101, 404)),  # ... though 9407 is admitted by star power
    }
    names = {101: "Sam Lee", 202: "Sam Lee"}
    source = FakeCatalogueSource(
        [row for row, _ in rows.values()],
        {i: bundle(row, cast=cast, names=names) for i, (row, cast) in rows.items()},
    )
    run = await admit(source, FakeCritics(), catalogue).run()

    assert run.status == "completed"
    admitted = {m.id: m.admitted_by for m in catalogue.films() if m.admitted_by}
    assert admitted == {9401: "star_power", 9404: "votes", 9405: "star_power", 9407: "star_power"}
    assert run.counts.rejected.old_film == 3  # 9402, 9403, 9406
    assert run.counts.star_power_checked == 6
    assert catalogue.movie(9401).cast_ids == [101, 7, 8]


# --- 5. Failures --------------------------------------------------------------------------------


def two_hundred() -> list[CrawledFilm]:
    return [crawled(20_000 + i) for i in range(200)]


async def test_admission_failures_skip_films_and_fail_the_run() -> None:
    rows = two_hundred()

    # 1 bundle call of 200 still fails: the other 199 are stored; the next run admits it.
    catalogue = InMemoryCatalogue()
    await recent_critic_refresh(catalogue, RUN - timedelta(days=1))
    bundles: dict[int, BundleAnswer] = {r.id: bundle(r) for r in rows}
    source = FakeCatalogueSource(rows, bundles | {20_007: 500})
    run = await admit(source, FakeCritics(), catalogue).run()
    assert run.status == "completed"
    assert (run.counts.errors, run.counts.admitted.votes) == (1, 199)
    assert 20_007 not in stored_ids(catalogue)
    assert exit_code(run) == 0
    source.bundles[20_007] = bundles[20_007]
    later = await admit(source, FakeCritics(), catalogue, at=RUN + timedelta(days=1)).run()
    assert later.status == "completed"
    assert later.counts.candidates == 1
    assert 20_007 in stored_ids(catalogue)

    # 3 of 200 (more than 1%): the run fails, and the 197 admitted films stay.
    catalogue = InMemoryCatalogue()
    failing = {20_001: 500, 20_002: 500, 20_003: 500}
    run = await admit(FakeCatalogueSource(rows, bundles | failing), FakeCritics(), catalogue).run()
    assert run.status == "failed"
    assert run.failure_reason is not None and "bundle calls" in run.failure_reason
    assert exit_code(run) == 1
    assert len(stored_ids(catalogue)) == 197

    # More than 1% of crawl pages fail: the run fails (what was crawled is still admitted).
    catalogue = InMemoryCatalogue()
    source = FakeCatalogueSource(rows[:3], bundles, pages=200, pages_failed=3)
    run = await admit(source, FakeCritics(), catalogue).run()
    assert run.status == "failed"
    assert run.failure_reason is not None and "crawl pages" in run.failure_reason
    assert run.counts.crawl_pages_failed == 3

    # TMDB answers 401: the run fails before any write.
    before = [stored_film(30_001)]
    catalogue = InMemoryCatalogue(before)
    rejected_key = MovieSourceAuthError("TMDB rejected the API key (HTTP 401)")
    source = FakeCatalogueSource(rows, bundles, crawl_error=rejected_key)
    run = await admit(source, FakeCritics(), catalogue).run()
    assert run.status == "failed"
    assert run.failure_reason == "TMDB rejected the API key (HTTP 401)"
    assert catalogue.films() == before
    assert source.details_calls == []

    # A Wikidata batch fails: its films skip the critic check but can pass star power.
    star = [stored_film(31_000 + i, cast_ids=(555,)) for i in range(15)]
    catalogue = InMemoryCatalogue(star)
    await recent_critic_refresh(catalogue, RUN - timedelta(days=1))
    old_star, old_plain = crawled(31_101, age=30, wr=6.0), crawled(31_102, age=30, wr=6.0)
    source = FakeCatalogueSource(
        [old_star, old_plain],
        {31_101: bundle(old_star, cast=(555, 1)), 31_102: bundle(old_plain, cast=(1, 2))},
    )
    critics = FakeCritics({31_102: CriticSignals(metacritic=90)}, failing={31_101, 31_102})
    run = await admit(source, critics, catalogue).run()
    assert run.status == "failed"
    assert run.failure_reason is not None and "Wikidata" in run.failure_reason
    assert catalogue.movie(31_101).admitted_by == "star_power"
    assert 31_102 not in stored_ids(catalogue)  # its 90 was never read

    # No flat-rate offer in a launch country: not stored, and a candidate again next day.
    catalogue = InMemoryCatalogue()
    await recent_critic_refresh(catalogue, RUN - timedelta(days=1))
    elsewhere = crawled(32_001)
    source = FakeCatalogueSource([elsewhere], {32_001: bundle(elsewhere, flat_rate=(("FR", 8),))})
    run = await admit(source, FakeCritics(), catalogue).run()
    assert run.status == "completed"
    assert run.counts.rejected.no_flat_rate == 1
    assert stored_ids(catalogue) == set()
    await admit(source, FakeCritics(), catalogue, at=RUN + timedelta(days=1)).run()
    assert source.details_calls == [32_001, 32_001]


# --- 6. Critic score from Wikidata ---------------------------------------------------------------


async def no_sleep(seconds: float) -> None:
    return None


class FakeWikidata:
    """The SPARQL endpoint over `httpx.MockTransport`: per TMDB id, the statements the
    query asks for, as `(kind, value, method)`. An id without an entry has no item."""

    def __init__(self, items: Mapping[int, Sequence[tuple[str, str, str]]]) -> None:
        self.items = dict(items)
        self.batches: list[list[int]] = []

    def _handle(self, request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        query = parse_qs(request.content.decode())["query"][0]
        values = query.split("VALUES ?tmdb {", 1)[1].split("}", 1)[0]
        ids = [int(i) for i in re.findall(r'"(\d+)"', values)]
        self.batches.append(ids)

        def literal(value: str) -> dict[str, str]:
            return {"type": "literal", "value": value}

        rows: list[dict[str, Any]] = []
        for movie_id in ids:
            if movie_id not in self.items:
                continue
            rows.append({"tmdb": literal(str(movie_id)), "kind": literal("item")})
            for kind, value, method in self.items[movie_id]:
                row = {"tmdb": literal(str(movie_id)), "kind": literal(kind), "val": literal(value)}
                if method:
                    uri = f"http://www.wikidata.org/entity/{method}"
                    row["method"] = {"type": "uri", "value": uri}
                rows.append(row)
        body = {"head": {"vars": ["tmdb", "kind", "val", "method"]}, "results": {"bindings": rows}}
        return httpx.Response(200, json=body)

    def client(self) -> WikidataClient:
        return WikidataClient(transport=httpx.MockTransport(self._handle), sleep=no_sleep)


async def test_critic_score_from_wikidata_admits_old_films_and_is_stored() -> None:
    catalogue = InMemoryCatalogue()
    await recent_critic_refresh(catalogue, RUN - timedelta(days=1))
    rows = [
        old_film(9601),  # Metacritic 70/100
        old_film(9602),  # only a Rotten Tomatoes Tomatometer of 70%
        old_film(9603),  # Metacritic 65/100 wins over Rotten Tomatoes 80%
        old_film(9604),  # 90%, but by another method than the Tomatometer
        crawled(9605),  # admitted by votes; Metacritic 55
        crawled(9606),  # admitted by votes; no Wikidata item
    ]
    wikidata = FakeWikidata(
        {
            9601: [
                ("mc", "70/100", ""),
                ("award", "Q1", ""),
                ("award", "Q2", ""),
                ("award", "Q2", ""),
            ],
            9602: [("rt", "70%", "")],
            9603: [("mc", "65/100", ""), ("rt", "80%", TOMATOMETER)],
            9604: [("rt", "90%", "Q108403540")],
            9605: [("mc", "55/100", "")],
        }
    )
    source = FakeCatalogueSource(rows, {r.id: bundle(r) for r in rows})
    async with wikidata.client() as critics:
        run = await admit(source, critics, catalogue).run()

    assert run.status == "completed"
    admitted = {m.id: m.admitted_by for m in catalogue.films()}
    assert admitted == {9601: "critic", 9602: "critic", 9605: "votes", 9606: "votes"}
    assert run.counts.rejected.old_film == 2  # 9603, 9604

    def critic_fields(movie_id: int) -> tuple[Any, ...]:
        m = catalogue.movie(movie_id)
        return (m.critic_score, m.critic_source, m.awards_count, m.critic_checked_at)

    assert critic_fields(9601) == (70.0, "metacritic", 2, RUN)
    assert critic_fields(9602) == (70.0, "rotten_tomatoes", 0, RUN)
    assert critic_fields(9605) == (55.0, "metacritic", 0, RUN)
    assert critic_fields(9606) == (None, None, None, RUN)
    # Old films are checked before their bundles; films admitted by votes after.
    assert wikidata.batches == [[9601, 9602, 9603, 9604], [9605, 9606]]
    assert run.wikidata_queries == 2


# --- 7. The daily job ---------------------------------------------------------------------------

REMOTE_URI: Final = "mongodb+srv://daily-user:s3cret-pass@cluster0.example.mongodb.net/?w=1"


def test_daily_job_admits_then_refreshes(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    catalogue = InMemoryCatalogue(
        [
            film(9701, "Stored One", similarity=0.9, streamable=["ES:8"]),
            film(9702, "Stored Two", similarity=0.8, streamable=["ES:8"]),
        ]
    )
    asyncio.run(recent_critic_refresh(catalogue, RUN - timedelta(days=1)))
    new = crawled(9703)
    source = FakeCatalogueSource([new, crawled(9701), crawled(9702)], {9703: bundle(new)})

    def refresh(at: datetime) -> RefreshAvailability:
        return RefreshAvailability(FakeMovieSource(), catalogue, catalogue, clock=lambda: at)

    code = asyncio.run(daily_job.run_daily(admit(source, FakeCritics(), catalogue), refresh(RUN)))
    assert code == 0
    [admission] = by_kind(catalogue, ADMISSION_KIND)
    [refreshed] = by_kind(catalogue, REFRESH_KIND)
    assert (admission.status, refreshed.status) == ("completed", "completed")
    assert refreshed.counts.stored == 3  # today's admission included
    assert admission.started_at <= refreshed.started_at
    lines = capsys.readouterr().out.strip().split("\n")
    assert [line.split('"kind": ')[1].split('"')[1] for line in lines] == [
        ADMISSION_KIND,
        REFRESH_KIND,
    ]

    # Admission fails: the refresh still runs, and the exit code is not 0.
    rejected_key = MovieSourceAuthError("TMDB rejected the API key (HTTP 401)")
    failing = FakeCatalogueSource([], crawl_error=rejected_key)
    day_2 = RUN + timedelta(days=1)
    code = asyncio.run(
        daily_job.run_daily(admit(failing, FakeCritics(), catalogue, at=day_2), refresh(day_2))
    )
    assert code == 1
    assert by_kind(catalogue, ADMISSION_KIND)[-1].status == "failed"
    assert by_kind(catalogue, REFRESH_KIND)[-1].status == "completed"
    assert by_kind(catalogue, REFRESH_KIND)[-1].started_at == day_2

    # Without --allow-remote, a remote database is refused before any connection.
    capsys.readouterr()
    monkeypatch.setenv("WATCH_TONIGHT_MONGODB_URI", REMOTE_URI)

    def must_not_connect(*args: object, **kwargs: object) -> None:
        raise AssertionError("connected to the database")

    monkeypatch.setattr(daily_job, "connect", must_not_connect)
    assert daily_job.main([]) != 0
    output = capsys.readouterr()
    printed = output.out + output.err
    assert "--allow-remote" in printed
    for secret in (REMOTE_URI, "s3cret-pass", "cluster0.example.mongodb.net"):
        assert secret not in printed


# --- 8. Every admission run is recorded -----------------------------------------------------------


async def test_admission_run_is_recorded_with_counts() -> None:
    stars = [stored_film(9850 + i, cast_ids=(55,)) for i in range(15)]
    catalogue = InMemoryCatalogue([stored_film(9801), stored_film(9899), *stars])
    await recent_critic_refresh(catalogue, RUN - timedelta(days=1))
    rows = {
        9801: crawled(9801),  # stored: its numbers are refreshed
        9811: crawled(9811),  # votes
        9812: crawled(9812, age=30, votes=1_500, wr=6.0),  # old_popular
        9813: old_film(9813),  # critic
        9814: old_film(9814),  # star_power (person 55)
        9815: crawled(9815),  # votes, on a service outside the curated list
        9821: crawled(9821, wr=4.5),  # floor
        9822: crawled(9822, votes=50),  # votes
        9823: old_film(9823),  # old_film
        9824: crawled(9824),  # data: runtime 0 in the bundle
        9825: crawled(9825),  # no_flat_rate
    }
    bundles: dict[int, BundleAnswer] = {i: bundle(r) for i, r in rows.items()}
    bundles[9814] = bundle(rows[9814], cast=(55, 1, 2))
    bundles[9815] = bundle(rows[9815], flat_rate=(("ES", 9999),))
    bundles[9824] = bundle(rows[9824], runtime=0)
    bundles[9825] = bundle(rows[9825], flat_rate=())
    source = FakeCatalogueSource(list(rows.values()), bundles, pages=40)
    critics = FakeCritics({9813: CriticSignals(metacritic=75)})
    times = iter([RUN, RUN + timedelta(seconds=42)])
    run = await admit(source, critics, catalogue, at=lambda: next(times)).run()

    assert catalogue.runs[-1] == run
    assert run.id is not None
    assert (run.kind, run.status) == (ADMISSION_KIND, "completed")
    assert (run.started_at, run.finished_at) == (RUN, RUN + timedelta(seconds=42))
    assert run.tmdb_calls == 40 + 8  # crawl pages + bundles (6 after the screen, 2 old films)
    assert run.wikidata_queries == 2  # the old films, then the films admitted by votes
    counts = run.counts
    assert (counts.crawled, counts.crawl_pages_failed) == (11, 0)
    assert (counts.stored_before, counts.signals_refreshed, counts.candidates) == (17, 1, 10)
    assert counts.admitted.model_dump() == {
        "votes": 2,
        "old_popular": 1,
        "critic": 1,
        "star_power": 1,
    }
    assert counts.rejected.model_dump() == {
        "floor": 1,
        "votes": 1,
        "old_film": 1,
        "data": 1,
        "no_flat_rate": 1,
    }
    assert (counts.errors, counts.star_power_checked, counts.not_on_curated_service) == (0, 2, 1)

    # What `ingestion_runs` holds reads back as the same record, counts included.
    document = run_to_document(run)
    for field in ("kind", "status", "started_at", "finished_at", "tmdb_calls", "wikidata_queries"):
        assert field in document
    assert document["counts"]["admitted"]["star_power"] == 1
    assert document_to_run({"_id": run.id, **document}) == run


# --- 9. The crawl ---------------------------------------------------------------------------------

WindowKey = tuple[str, str, str]  # country, first day, last day


class FakeDiscover:
    """`/discover/movie` over `httpx.MockTransport`: per window, a total and the rows of
    each page. Records every request's query parameters."""

    def __init__(
        self, totals: Mapping[WindowKey, int], rows: Mapping[tuple[str, str, str, int], list[Any]]
    ) -> None:
        self.totals = dict(totals)
        self.rows = dict(rows)
        self.requests: list[dict[str, str]] = []

    def _handle(self, request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/3/discover/movie"
        params = dict(request.url.params)
        self.requests.append(params)
        key = (
            params["watch_region"],
            params["primary_release_date.gte"],
            params["primary_release_date.lte"],
        )
        total = self.totals.get(key, 0)
        page = int(params["page"])
        body = {
            "page": page,
            "total_results": total,
            "total_pages": -(-total // 20),
            "results": self.rows.get((*key, page), []),
        }
        return httpx.Response(200, json=body)

    def client(self) -> TmdbClient:
        return TmdbClient(
            "test-key",
            transport=httpx.MockTransport(self._handle),
            requests_per_second=1_000_000,
            sleep=no_sleep,
        )

    def pages(self, key: WindowKey) -> set[int]:
        return {
            int(p["page"])
            for p in self.requests
            if (p["watch_region"], p["primary_release_date.gte"], p["primary_release_date.lte"])
            == key
        }


def discover_row(movie_id: int, **extra: Any) -> dict[str, Any]:
    return {
        "id": movie_id,
        "title": f"Made-up film {movie_id}",
        "release_date": "2020-03-01",
        "vote_average": 7.0,
        "vote_count": 300,
        "popularity": 12.5,
        "genre_ids": [18],
        "overview": "A made-up film.",
        "poster_path": f"/{movie_id}.jpg",
        "adult": False,
    } | extra


async def test_crawl_slices_windows_and_dedupes() -> None:
    es_2020 = ("ES", "2020-01-01", "2020-12-31")
    es_first_half = ("ES", "2020-01-01", "2020-07-01")  # 182 days after Jan 1
    es_q1 = ("ES", "2020-01-01", "2020-04-01")
    es_q2 = ("ES", "2020-04-02", "2020-07-01")
    es_second_half = ("ES", "2020-07-02", "2020-12-31")
    us_2020 = ("US", "2020-01-01", "2020-12-31")
    bo_2026 = ("BO", "2026-01-01", "2026-12-31")
    tmdb = FakeDiscover(
        totals={
            es_2020: 12_000,  # over the cap: split
            es_first_half: 10_000,  # still not under it: split again
            es_q1: 45,
            es_q2: 20,
            es_second_half: 9_999,  # under the cap: 500 pages
            us_2020: 30,
            bo_2026: 2,
        },
        rows={
            (*es_q1, 1): [discover_row(5001), discover_row(5003)],
            (*es_q1, 3): [discover_row(5004)],
            (*es_second_half, 500): [discover_row(5005)],
            (*us_2020, 2): [discover_row(5001)],  # also listed in ES
            (*bo_2026, 1): [discover_row(5002, adult=True), discover_row(5006)],
        },
    )
    async with tmdb.client() as client:
        crawl = await client.crawl(until_year=2026)

    films = {f.id: f for f in crawl.films}
    assert set(films) == {5001, 5003, 5004, 5005, 5006}  # the adult row is skipped
    assert films[5001].countries == ["ES", "US"]  # one candidate
    assert (crawl.pages, crawl.pages_failed, crawl.windows_lost) == (len(tmdb.requests), 0, 0)

    for params in tmdb.requests:
        assert params["watch_region"] in {"ES", "US", "BO"}
        assert params["with_watch_monetization_types"] == "flatrate"
        assert params["vote_count.gte"] == "10"
        assert params["include_adult"] == "false"
    keys = [
        (p["watch_region"], p["primary_release_date.gte"], p["primary_release_date.lte"], p["page"])
        for p in tmdb.requests
    ]
    assert len(keys) == len(set(keys))  # every page once

    assert tmdb.pages(es_2020) == {1}  # planning only
    assert tmdb.pages(es_first_half) == {1}
    assert tmdb.pages(es_q1) == {1, 2, 3}
    assert tmdb.pages(es_q2) == {1}
    assert tmdb.pages(es_second_half) == set(range(1, 501))
    assert tmdb.pages(us_2020) == {1, 2}
    for country in ("ES", "US", "BO"):  # every release window of every country
        for start, end in release_windows(2026):
            assert 1 in tmdb.pages((country, start.isoformat(), end.isoformat()))
    assert release_windows(2026)[0] == (date(1900, 1, 1), date(1959, 12, 31))
    assert release_windows(2026)[-1] == (date(2026, 1, 1), date(2026, 12, 31))


# --- 10. Critic scores refresh monthly ----------------------------------------------------------


async def test_critic_scores_refresh_monthly() -> None:
    checked = [stored_film(9901 + i, checked_at=RUN - timedelta(days=40)) for i in range(3)]
    never = [stored_film(9911 + i, checked_at=None) for i in range(2)]
    catalogue = InMemoryCatalogue([*checked, *never])
    last = RUN - timedelta(days=29)
    await recent_critic_refresh(catalogue, last)
    signals = {i: CriticSignals(metacritic=60 + i % 10, awards=1) for i in range(9901, 9913)}

    # 29 days after the last completed critic refresh: only films never checked.
    critics = FakeCritics(signals)
    run = await admit(FakeCatalogueSource([]), critics, catalogue).run()
    assert run.status == "completed"
    assert critics.queried == [9911, 9912]
    assert catalogue.movie(9911).critic_checked_at == RUN
    assert catalogue.movie(9901).critic_checked_at == RUN - timedelta(days=40)
    assert len(by_kind(catalogue, CRITIC_REFRESH_KIND)) == 1

    # At 30 days: every stored film, only the critic fields, and a completed record.
    day_30 = last + timedelta(days=30)
    before = {m.id: m for m in catalogue.films()}
    critics = FakeCritics(signals)
    run = await admit(FakeCatalogueSource([]), critics, catalogue, at=day_30).run()
    assert run.status == "completed"
    assert sorted(critics.queried) == sorted(before)
    for movie in catalogue.films():
        assert movie.model_dump(exclude=set(CRITIC_FIELDS)) == before[movie.id].model_dump(
            exclude=set(CRITIC_FIELDS)
        )
        assert movie.critic_checked_at == day_30
        assert movie.critic_score == 60 + movie.id % 10
    refresh = by_kind(catalogue, CRITIC_REFRESH_KIND)[-1]
    assert (refresh.status, refresh.started_at) == ("completed", day_30)
    assert refresh.counts == CriticRefreshCounts(stored=5, checked=5, with_score=5, errors=0)
    assert refresh.wikidata_queries == 1


# --- 11. Real TMDB answers (live_tmdb) ----------------------------------------------------------


@pytest.mark.live_tmdb
async def test_real_tmdb_answers_map_for_admission() -> None:
    key = Settings().tmdb_api_key
    if key is None:
        pytest.fail("TMDB_API_KEY is not set")
    year = datetime.now(UTC).year
    async with TmdbClient(key.get_secret_value()) as tmdb:
        films, total = await tmdb.discover_page("BO", date(year, 1, 1), date(year, 12, 31))
        assert total > 0
        assert films, "page 1 of BO this year lists films"
        assert all(f.countries == ["BO"] and f.vote_count >= 10 for f in films)
        assert any(f.year == year for f in films)

        details = await tmdb.film_details(603, fetched_at=datetime.now(UTC))  # The Matrix
    assert details.problems == []
    assert details.movie is not None
    assert len(details.movie.cast_ids) == 5
    assert details.movie.genres
    assert details.movie.quality_score is not None
