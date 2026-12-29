"""Unit tests for feat-035's parts: the gate's helpers, the TMDB crawl and bundle, the
Wikidata client, the MongoDB write shapes, the use case's failure paths, and the jobs.
Every film, person and score here is made up."""

from collections.abc import Iterator, Sequence
from datetime import UTC, date, datetime, timedelta
from itertools import pairwise
from typing import Any, Final
from urllib.parse import parse_qs

import httpx
import pytest
from pymongo import UpdateOne
from testcontainers.community.mongodb import MongoDBAtlasLocalContainer
from tests.unit.builders import movie

from watch_tonight.application.admit_films import AdmitFilms
from watch_tonight.application.daily_ingest import DailyRuns, daily_ingest
from watch_tonight.application.refresh_availability import RefreshAvailability
from watch_tonight.domain.admission import (
    ADMISSION_KIND,
    CRITIC_REFRESH_KIND,
    AdmissionCounts,
    Crawl,
    CrawledFilm,
    CriticRefreshCounts,
    CriticSignals,
    FilmDetails,
    TmdbSignals,
    critic_refresh_due,
    critic_update,
    star_power,
)
from watch_tonight.domain.availability import REFRESH_KIND, RefreshCounts
from watch_tonight.domain.errors import CriticSourceError, MovieSourceAuthError, MovieSourceError
from watch_tonight.domain.limits import AppliedLimits
from watch_tonight.domain.movie import CatalogueMovie
from watch_tonight.domain.ports import CandidateQuery
from watch_tonight.domain.runs import IngestionRun
from watch_tonight.infra.memory import InMemoryCatalogue
from watch_tonight.infra.mongodb import (
    ATLAS_LOCAL_IMAGE,
    CRITIC_FIELDS,
    SIGNAL_FIELDS,
    MongoCatalogue,
    admission_insert,
    connect,
    critic_fields_update,
    document_to_run,
    movie_to_document,
    run_to_document,
    signals_update,
)
from watch_tonight.infra.tmdb import TmdbClient, discover_params, release_windows
from watch_tonight.infra.tmdb_mapping import (
    catalogue_movie_from_bundle,
    crawled_film_from_row,
    top_cast_ids,
)
from watch_tonight.infra.wikidata import (
    USER_AGENT,
    WikidataClient,
    critic_signals_from_bindings,
    sparql_query,
)
from watch_tonight.jobs import admit_films as admit_job
from watch_tonight.jobs import daily as daily_job

T0: Final = datetime(2026, 12, 30, 4, 0, tzinfo=UTC)


async def no_sleep(seconds: float) -> None:
    return None


class Sleeps:
    def __init__(self) -> None:
        self.seconds: list[float] = []

    async def __call__(self, seconds: float) -> None:
        self.seconds.append(seconds)


def catalogue_film(movie_id: int, **fields: Any) -> CatalogueMovie:
    base: dict[str, Any] = {
        "id": movie_id,
        "title": f"Film {movie_id}",
        "year": 2010,
        "runtime": 100,
        "original_language": "en",
        "collection_id": None,
        "certification_us": None,
        "certification_es": None,
        "poster_path": "/p.jpg",
        "streamable": ["ES:8"],
        "availability_updated_at": T0,
    }
    return CatalogueMovie.model_validate(base | fields)


# --- Domain helpers --------------------------------------------------------------------------


def test_critic_refresh_is_due_by_calendar_day() -> None:
    assert critic_refresh_due(None, T0)
    last = datetime(2026, 11, 30, 23, 59, tzinfo=UTC)
    assert not critic_refresh_due(last, datetime(2026, 12, 29, 0, 1, tzinfo=UTC))  # 29 days
    assert critic_refresh_due(last, datetime(2026, 12, 30, 0, 1, tzinfo=UTC))  # 30 days


def test_critic_update_prefers_metacritic_then_rotten_tomatoes() -> None:
    both = critic_update(1, CriticSignals(metacritic=65, rotten_tomatoes=80, awards=3), T0)
    assert (both.critic_score, both.critic_source, both.awards_count) == (65, "metacritic", 3)
    rt = critic_update(1, CriticSignals(rotten_tomatoes=80), T0)
    assert (rt.critic_score, rt.critic_source, rt.awards_count) == (80, "rotten_tomatoes", 0)
    none = critic_update(1, CriticSignals(), T0)
    assert (none.critic_score, none.critic_source, none.awards_count) == (None, None, 0)
    no_item = critic_update(1, None, T0)
    assert (no_item.critic_score, no_item.awards_count, no_item.critic_checked_at) == (
        None,
        None,
        T0,
    )


def test_star_power_takes_the_best_of_the_three_top_billed() -> None:
    counts = {1: 3, 2: 20, 4: 99}
    assert star_power([1, 2, 3, 4], counts) == 20  # 4 is billed 4th
    assert star_power([], counts) == 0
    assert star_power([5], counts) == 0


# --- TMDB mapping ----------------------------------------------------------------------------


def test_top_cast_ids_follow_billing_once_each() -> None:
    bundle = {
        "credits": {
            "cast": [
                {"id": 7, "order": 2},
                {"id": 5, "order": 0},
                {"id": 7, "order": 1},  # one actor, two roles
                {"name": "no id", "order": 3},
                {"id": 9, "order": 4},
                {"id": 3, "order": 5},
                {"id": 2, "order": 6},
                {"id": 1, "order": 7},
            ]
        }
    }
    assert top_cast_ids(bundle) == [5, 7, 9, 3, 2]


def test_catalogue_movie_from_bundle_has_admission_fields_and_no_profile() -> None:
    bundle: dict[str, Any] = {
        "id": 5,
        "title": "Five",
        "original_language": "en",
        "release_date": "2001-02-03",
        "runtime": 90,
        "overview": "A film.",
        "poster_path": "/five.jpg",
        "genres": [{"name": "Drama"}],
        "vote_average": 7.0,
        "vote_count": 950,
        "credits": {"cast": [{"id": 10 + n, "name": f"C{n}", "order": n} for n in range(6)]},
        "watch/providers": {"results": {"ES": {"flatrate": [{"provider_id": 8}]}}},
    }
    movie = catalogue_movie_from_bundle(bundle, fetched_at=T0)
    assert type(movie) is CatalogueMovie
    assert movie.cast_ids == [10, 11, 12, 13, 14]
    assert movie.metadata_fetched_at == movie.availability_updated_at == T0
    assert movie.quality_score == round((950 * 7.0 + 50 * 6.08) / 1000, 4)
    assert movie.admitted_by is None  # the use case sets the admission fields
    without_votes = catalogue_movie_from_bundle(bundle | {"vote_count": None}, fetched_at=T0)
    assert without_votes.quality_score is None


def test_crawled_film_from_row_skips_adult_rows_and_reads_the_fields() -> None:
    assert crawled_film_from_row({"id": 1, "adult": True}, "ES") is None
    assert crawled_film_from_row({"id": 1, "softcore": True}, "ES") is None
    row = crawled_film_from_row(
        {"id": 2, "title": "Two", "release_date": "", "genre_ids": [18], "overview": " "}, "US"
    )
    assert row is not None
    assert (row.year, row.has_overview, row.has_poster, row.vote_count) == (None, False, False, 0)
    assert row.countries == ["US"]


# --- TMDB crawl and bundle -------------------------------------------------------------------


def test_release_windows_cover_every_day_once() -> None:
    windows = release_windows(2026)
    assert windows[0][0] == date(1900, 1, 1)
    assert windows[-1][1] == date(2026, 12, 31)
    for (_, end), (start, _) in pairwise(windows):
        assert start == end + timedelta(days=1)
    assert release_windows(2015)[-1] == (date(2014, 1, 1), date(2015, 12, 31))


def test_discover_params_ask_for_flat_rate_with_votes_and_no_adult_films() -> None:
    params = discover_params("BO", date(2026, 1, 1), date(2026, 12, 31))
    assert params["watch_region"] == "BO"
    assert params["with_watch_monetization_types"] == "flatrate"
    assert params["vote_count.gte"] == "10"
    assert params["include_adult"] == "false"
    assert params["primary_release_date.gte"] == "2026-01-01"


class DiscoverStub:
    """`/discover/movie`: 3 pages for ES 2026 with one film each; `fail` maps a
    (country, first day, page) to an HTTP status that every attempt returns."""

    def __init__(self, fail: dict[tuple[str, str, int], int]) -> None:
        self.fail = fail
        self.requests = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests += 1
        params = request.url.params
        page = int(params["page"])
        key = (params["watch_region"], params["primary_release_date.gte"], page)
        if key in self.fail:
            return httpx.Response(self.fail[key])
        if key[:2] != ("ES", "2026-01-01"):
            return httpx.Response(200, json={"total_results": 0, "total_pages": 0, "results": []})
        row = {"id": 100 + page, "title": "x", "release_date": "2026-03-01", "vote_count": 30}
        return httpx.Response(200, json={"total_results": 45, "total_pages": 3, "results": [row]})


def stub_client(stub: DiscoverStub) -> TmdbClient:
    return TmdbClient(
        "key",
        transport=httpx.MockTransport(stub),
        requests_per_second=1_000_000,
        max_attempts=1,
        sleep=no_sleep,
    )


async def test_crawl_counts_failed_pages_and_lost_windows() -> None:
    stub = DiscoverStub({("ES", "2026-01-01", 2): 500, ("US", "2025-01-01", 1): 503})
    async with stub_client(stub) as tmdb:
        crawl = await tmdb.crawl(until_year=2026)
    assert {f.id for f in crawl.films} == {101, 103}  # page 2 failed
    assert (crawl.pages_failed, crawl.windows_lost) == (2, 1)
    assert crawl.pages == stub.requests


async def test_crawl_raises_a_rejected_key() -> None:
    stub = DiscoverStub({("ES", "2026-01-01", 3): 401})
    async with stub_client(stub) as tmdb:
        with pytest.raises(MovieSourceAuthError):
            await tmdb.crawl(until_year=2026)


async def test_film_details_maps_404_and_shape_errors() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.params["append_to_response"] == (
            "release_dates,watch/providers,keywords,credits"
        )
        if request.url.path.endswith("/1"):
            return httpx.Response(404)
        return httpx.Response(200, json={"id": 2, "genres": "not a list", "overview": "x"})

    transport = httpx.MockTransport(handler)
    async with TmdbClient("key", transport=transport, sleep=no_sleep) as tmdb:
        missing = await tmdb.film_details(1, fetched_at=T0)
        assert missing.movie is None and missing.problems
        details = await tmdb.film_details(2, fetched_at=T0)  # fails the data checks
        assert details.movie is None
        assert "no release year" in details.problems


# --- Wikidata -------------------------------------------------------------------------------


def binding(movie_id: int, kind: str, value: str | None = None, method: str = "") -> Any:
    row: dict[str, Any] = {
        "tmdb": {"type": "literal", "value": str(movie_id)},
        "kind": {"type": "literal", "value": kind},
    }
    if value is not None:
        row["val"] = {"type": "literal", "value": value}
    if method:
        row["method"] = {"type": "uri", "value": f"http://www.wikidata.org/entity/{method}"}
    return row


def test_critic_signals_take_the_highest_valid_value() -> None:
    rows = [
        binding(1, "item"),
        binding(1, "mc", "61/100"),
        binding(1, "mc", "74/100"),
        binding(1, "mc", "great"),  # not a score
        binding(1, "rt", "91%", "Q108403540"),  # another method than the Tomatometer
        binding(1, "rt", "88%", "Q108403393"),
        binding(1, "award", "http://www.wikidata.org/entity/Q1"),
        binding(1, "award", "http://www.wikidata.org/entity/Q1"),
        binding(2, "item"),
    ]
    signals = critic_signals_from_bindings(rows)
    assert signals[1] == CriticSignals(metacritic=74, rotten_tomatoes=88, awards=1)
    assert signals[2] == CriticSignals()
    assert 3 not in signals


def test_sparql_query_lists_the_ids_as_strings() -> None:
    query = sparql_query([603, 13])
    assert 'VALUES ?tmdb { "603" "13" }' in query
    assert "wdt:P4947" in query and "Q150248" in query and "Q105584" in query


class WikidataScript:
    def __init__(self, *responses: httpx.Response) -> None:
        self.responses = list(responses)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return self.responses.pop(0)


def ok(rows: Sequence[Any]) -> httpx.Response:
    return httpx.Response(200, json={"results": {"bindings": list(rows)}})


async def test_wikidata_client_posts_the_query_and_retries() -> None:
    script = WikidataScript(
        httpx.Response(429, headers={"Retry-After": "7"}),
        httpx.Response(502),
        ok([binding(5, "item"), binding(5, "mc", "80/100")]),
    )
    sleeps = Sleeps()
    async with WikidataClient(transport=httpx.MockTransport(script), sleep=sleeps) as wikidata:
        assert await wikidata.critic_signals([5, 6]) == {5: CriticSignals(metacritic=80)}
        assert await wikidata.critic_signals([]) == {}  # no query
    assert len(script.requests) == 3
    assert sleeps.seconds == [7.0, 30.0]  # Retry-After, then 15 s x attempt 2
    request = script.requests[0]
    assert request.method == "POST"
    assert request.headers["Accept"] == "application/sparql-results+json"
    assert request.headers["User-Agent"] == USER_AGENT
    assert "@" not in USER_AGENT  # the app only, no contact details
    assert '"5" "6"' in parse_qs(request.content.decode())["query"][0]


async def test_wikidata_client_gives_up_and_does_not_retry_client_errors() -> None:
    script = WikidataScript(httpx.Response(500), httpx.Response(500), httpx.Response(500))
    async with WikidataClient(transport=httpx.MockTransport(script), sleep=no_sleep) as wikidata:
        with pytest.raises(CriticSourceError):
            await wikidata.critic_signals([1])
    assert len(script.requests) == 3

    script = WikidataScript(httpx.Response(400))
    async with WikidataClient(transport=httpx.MockTransport(script), sleep=no_sleep) as wikidata:
        with pytest.raises(CriticSourceError):
            await wikidata.critic_signals([1])
    assert len(script.requests) == 1


# --- MongoDB shapes -------------------------------------------------------------------------


def test_admission_writes_insert_only_and_set_their_own_fields() -> None:
    film = catalogue_film(7)
    document = movie_to_document(film)
    del document["_id"]
    for key in ("profile", "embedding", "embedding_model", "updated_at"):
        assert key not in document
    # pymongo's write models compare by filter, update and options.
    assert admission_insert(film) == UpdateOne({"_id": 7}, {"$setOnInsert": document}, upsert=True)

    signals = TmdbSignals(
        id=7, tmdb_vote_average=7.1, tmdb_vote_count=300, tmdb_popularity=4.2, quality_score=6.9
    )
    expected = {field: getattr(signals, field) for field in SIGNAL_FIELDS}
    assert signals_update(signals) == UpdateOne({"_id": 7}, {"$set": expected})
    update = critic_update(7, CriticSignals(metacritic=70), T0)
    expected = {field: getattr(update, field) for field in CRITIC_FIELDS}
    assert critic_fields_update(update) == UpdateOne({"_id": 7}, {"$set": expected})


def test_run_documents_read_back_with_their_kind_counts() -> None:
    common: dict[str, Any] = {"id": "65f0c0ffee0000000000abcd", "status": "completed"}
    runs: list[IngestionRun[Any]] = [
        IngestionRun[AdmissionCounts](
            kind=ADMISSION_KIND, started_at=T0, counts=AdmissionCounts(crawled=5), **common
        ),
        IngestionRun[CriticRefreshCounts](
            kind=CRITIC_REFRESH_KIND, started_at=T0, counts=CriticRefreshCounts(stored=3), **common
        ),
        IngestionRun[RefreshCounts](
            kind=REFRESH_KIND, started_at=T0, counts=RefreshCounts(stored=2), **common
        ),
    ]
    for run in runs:
        back = document_to_run({"_id": run.id, **run_to_document(run)})
        assert back == run
        assert type(back.counts) is type(run.counts)


# --- The use case's failure paths -----------------------------------------------------------


class Source:
    def __init__(self, films: Sequence[CrawledFilm], error: Exception | None = None) -> None:
        self.films = list(films)
        self.error = error
        self.calls = 0

    async def crawl(self, *, until_year: int) -> Crawl:
        return Crawl(films=self.films, pages=10, windows_lost=0)

    async def film_details(self, movie_id: int, *, fetched_at: datetime) -> FilmDetails:
        self.calls += 1
        if self.error is not None:
            raise self.error
        return FilmDetails(movie=None, problems=["no overview"])


class NoCritics:
    async def critic_signals(self, movie_ids: Sequence[int]) -> dict[int, CriticSignals]:
        return {}


def good_row(movie_id: int) -> CrawledFilm:
    return CrawledFilm(
        id=movie_id,
        title="x",
        release_date="2020-01-01",
        vote_average=7.5,
        vote_count=900,
        popularity=1.0,
        genre_ids=[18],
        has_overview=True,
        has_poster=True,
        countries=["ES"],
    )


async def test_admission_stops_when_a_whole_batch_of_bundles_fails() -> None:
    catalogue = InMemoryCatalogue()
    source = Source([good_row(i) for i in range(60)], MovieSourceError("HTTP 503"))
    run = await AdmitFilms(
        source, NoCritics(), catalogue, catalogue, clock=lambda: T0, bundle_batch=25
    ).run()
    assert run.status == "failed"
    assert run.failure_reason is not None and run.failure_reason.startswith("TMDB looks down")
    assert source.calls == 25  # it stopped after the first batch


async def test_admission_rejected_key_on_a_bundle_fails_the_run() -> None:
    catalogue = InMemoryCatalogue()
    source = Source([good_row(1)], MovieSourceAuthError("HTTP 401"))
    run = await AdmitFilms(source, NoCritics(), catalogue, catalogue, clock=lambda: T0).run()
    assert (run.status, run.failure_reason) == ("failed", "TMDB rejected the API key (HTTP 401)")


async def test_admission_records_an_unexpected_error_and_raises_it() -> None:
    class BrokenStore(InMemoryCatalogue):
        async def stored_ids(self) -> set[int]:
            raise ConnectionError("database unreachable")

    catalogue = BrokenStore()
    with pytest.raises(ConnectionError):
        await AdmitFilms(Source([]), NoCritics(), catalogue, catalogue, clock=lambda: T0).run()
    assert catalogue.runs[-1].status == "failed"
    assert catalogue.runs[-1].failure_reason == "unexpected error: ConnectionError"


async def test_a_lost_crawl_window_fails_the_run() -> None:
    class LosingSource(Source):
        async def crawl(self, *, until_year: int) -> Crawl:
            return Crawl(films=[], pages=1000, pages_failed=1, windows_lost=1)

    catalogue = InMemoryCatalogue()
    run = await AdmitFilms(
        LosingSource([]), NoCritics(), catalogue, catalogue, clock=lambda: T0
    ).run()
    assert run.status == "failed"
    assert run.failure_reason == "1 crawl windows lost: their first page failed"


async def test_admission_counts_only_the_films_it_stored() -> None:
    class RacingStore(InMemoryCatalogue):
        async def stored_ids(self) -> set[int]:  # film 1 is stored by another run meanwhile
            return set()

    class Bundles(Source):
        async def film_details(self, movie_id: int, *, fetched_at: datetime) -> FilmDetails:
            return FilmDetails(movie=catalogue_film(movie_id, streamable=["BO:999"]))

    catalogue = RacingStore([catalogue_film(1, title="Stored first")])
    run = await AdmitFilms(
        Bundles([good_row(1), good_row(2)]), NoCritics(), catalogue, catalogue, clock=lambda: T0
    ).run()
    assert run.counts.admitted.votes == 1
    assert run.counts.not_on_curated_service == 1  # film 2 only
    assert catalogue.movie(1).title == "Stored first"


async def test_in_memory_search_ignores_films_without_a_profile() -> None:
    profiled = movie(1).model_copy(update={"embedding": [1.0, 0.0]})
    catalogue = InMemoryCatalogue([profiled, catalogue_film(2)])
    query = CandidateQuery(
        vector=[1.0, 0.0], streamable_any=["ES:8"], exclude_ids=[], limits=AppliedLimits(), limit=10
    )
    assert [c.movie.id for c in await catalogue.search(query)] == [1]
    assert await catalogue.stored_ids() == {1, 2}


# --- Jobs -----------------------------------------------------------------------------------

REMOTE_URI: Final = "mongodb+srv://job-user:s3cret-pass@cluster0.example.mongodb.net/"


def test_admit_job_refuses_remote_database_without_flag(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("WATCH_TONIGHT_MONGODB_URI", REMOTE_URI)

    def must_not_connect(*args: object, **kwargs: object) -> None:
        raise AssertionError("connected to the database")

    monkeypatch.setattr(admit_job, "connect", must_not_connect)
    assert admit_job.main([]) == 2
    output = capsys.readouterr()
    assert "--allow-remote" in output.err
    assert "s3cret-pass" not in output.out + output.err


def test_daily_report_names_a_crashed_step_by_type_only(capsys: pytest.CaptureFixture[str]) -> None:
    refresh = IngestionRun[RefreshCounts](
        kind=REFRESH_KIND, status="completed", started_at=T0, counts=RefreshCounts()
    )
    runs = DailyRuns(admission=None, refresh=refresh, admission_error="ServerSelectionTimeoutError")
    assert daily_job.report(runs) == 1
    output = capsys.readouterr()
    assert '"error": "ServerSelectionTimeoutError"' in output.err
    assert '"kind": "availability_refresh"' in output.out


async def test_daily_ingest_refreshes_after_admission_crashed() -> None:
    class BrokenStore(InMemoryCatalogue):
        async def stored_ids(self) -> set[int]:
            raise ConnectionError("database unreachable")

    catalogue = BrokenStore()

    class Offers:
        async def flat_rate_availability(self, movie_id: int) -> list[str] | None:
            return ["ES:8"]

    runs = await daily_ingest(
        AdmitFilms(Source([]), NoCritics(), catalogue, catalogue, clock=lambda: T0),
        RefreshAvailability(Offers(), catalogue, catalogue, clock=lambda: T0),
    )
    assert runs.admission is None and runs.admission_error == "ConnectionError"
    assert runs.refresh is not None and runs.refresh.status == "completed"
    assert not runs.completed


# --- The MongoDB store (integration) --------------------------------------------------------


@pytest.fixture(scope="module")
def atlas_uri() -> Iterator[str]:
    with MongoDBAtlasLocalContainer(ATLAS_LOCAL_IMAGE) as container:
        yield container.get_connection_url()


@pytest.mark.integration
@pytest.mark.asyncio(loop_scope="module")
async def test_mongo_store_counts_cast_and_never_replaces_a_film(atlas_uri: str) -> None:
    database = connect(atlas_uri, timeout_ms=10_000)["admission_store_unit"]
    try:
        store = MongoCatalogue(database)
        films = [
            catalogue_film(1, cast_ids=[10, 11, 10], critic_checked_at=T0),
            catalogue_film(2, cast_ids=[10, 12]),
            catalogue_film(3, cast_ids=[]),
        ]
        assert await store.admit(films) == {1, 2, 3}
        assert await store.admit([catalogue_film(1, title="Replaced?"), catalogue_film(4)]) == {4}
        await database["movies"].delete_one({"_id": 4})
        stored = await database["movies"].find_one({"_id": 1})
        assert stored is not None and stored["title"] == "Film 1"
        assert await store.stored_ids() == {1, 2, 3}
        assert await store.cast_counts([10, 11, 99]) == {10: 2, 11: 1}  # once per film
        assert await store.cast_counts([]) == {}
        assert await store.critic_check_ids(every_film=False) == [2, 3]
        assert await store.critic_check_ids(every_film=True) == [1, 2, 3]

        signals = TmdbSignals(
            id=42, tmdb_vote_average=1, tmdb_vote_count=1, tmdb_popularity=1, quality_score=1
        )
        await store.apply_signals([signals])  # an update never creates a film
        await store.apply_critic([critic_update(42, None, T0)])
        assert await store.stored_ids() == {1, 2, 3}
    finally:
        await database.client.close()
