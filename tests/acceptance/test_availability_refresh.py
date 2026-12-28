"""Acceptance tests for feat-020, the daily availability refresh
(docs/specs/20-availability-refresh.md). Test names match the spec.

Tests 1, 3 to 7, 9 and 11 run offline with in-memory doubles. Where TMDB's answer shape matters,
the real `TmdbClient` runs over `httpx.MockTransport` (a fake TMDB, no network). Tests 2 and
8 use `mongodb-atlas-local` (`integration`); test 10 calls the real TMDB (`live_tmdb`, free).
Every film, id and offer here is made up.
"""

import asyncio
import re
import unicodedata
from collections.abc import Iterator, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any, Final

import httpx
import pytest
from pymongo.asynchronous.database import AsyncDatabase
from testcontainers.community.mongodb import MongoDBAtlasLocalContainer
from tests.acceptance.walking_skeleton_fixtures import (
    AVAILABLE_AT,
    BASE_REQUEST,
    FILMS,
    FixedEmbedder,
    ScriptedLanguageModel,
    client_for,
    film,
)

from watch_tonight.api.app import create_app
from watch_tonight.application.refresh_availability import RefreshAvailability
from watch_tonight.application.search_movies import SearchMovies
from watch_tonight.domain.availability import REFRESH_KIND
from watch_tonight.domain.errors import MovieSourceAuthError
from watch_tonight.domain.movie import Movie
from watch_tonight.domain.providers import PROVIDERS
from watch_tonight.infra.memory import InMemoryCatalogue
from watch_tonight.infra.mongodb import (
    ATLAS_LOCAL_IMAGE,
    AVAILABILITY_FIELDS,
    MOVIES,
    Document,
    MongoCatalogue,
    connect,
    ensure_catalogue,
    wait_until_searchable,
)
from watch_tonight.infra.settings import Settings
from watch_tonight.infra.tmdb import TmdbClient
from watch_tonight.jobs import refresh_availability as job

T1: Final = datetime(2026, 12, 28, 3, 0, tzinfo=UTC)
T2: Final = T1 + timedelta(days=1)
T3: Final = T2 + timedelta(days=1)

TmdbAnswer = Mapping[str, Any] | int  # a `results` object, or an HTTP status


def offers(**by_type: Sequence[int]) -> dict[str, Any]:
    """One country's entry in TMDB's `/watch/providers` `results`, e.g. flatrate=[8]."""
    entry: dict[str, Any] = {"link": "https://www.themoviedb.org/movie/0/watch"}
    for offer_type, provider_ids in by_type.items():
        entry[offer_type] = [
            {"provider_id": p, "provider_name": f"Provider {p}", "logo_path": f"/{p}.jpg"}
            for p in provider_ids
        ]
    return entry


async def no_sleep(seconds: float) -> None:
    return None


class FakeTmdb:
    """TMDB's `/movie/{id}/watch/providers` over `httpx.MockTransport`. A film without an
    answer is unknown to TMDB (404). Records every request path."""

    PATH: Final = re.compile(r"/3/movie/(\d+)/watch/providers$")

    def __init__(self, answers: Mapping[int, TmdbAnswer]) -> None:
        self.answers = dict(answers)
        self.paths: list[str] = []

    def _handle(self, request: httpx.Request) -> httpx.Response:
        self.paths.append(request.url.path)
        match = self.PATH.search(request.url.path)
        assert match is not None, request.url.path
        movie_id = int(match.group(1))
        answer = self.answers.get(movie_id, 404)
        if isinstance(answer, int):
            return httpx.Response(answer, json={"success": False})
        return httpx.Response(200, json={"id": movie_id, "results": dict(answer)})

    def client(self) -> TmdbClient:
        return TmdbClient(
            "test-key",
            transport=httpx.MockTransport(self._handle),
            requests_per_second=1_000_000,
            sleep=no_sleep,
        )


class FakeSource:
    """The `MovieSource` port with fixed answers: offer keys, `None` (404), or an error."""

    def __init__(self, answers: Mapping[int, list[str] | Exception | None]) -> None:
        self.answers = dict(answers)

    async def flat_rate_availability(self, movie_id: int) -> list[str] | None:
        answer = self.answers[movie_id]
        if isinstance(answer, Exception):
            raise answer
        return answer


def stored(
    movie_id: int,
    streamable: list[str],
    *,
    available_at: datetime = AVAILABLE_AT,
    unstreamable_since: datetime | None = None,
) -> Movie:
    movie = film(
        movie_id,
        f"Fixture film {movie_id}",
        similarity=0.9,
        streamable=streamable,
        available_at=available_at,
    )
    return movie.model_copy(update={"unstreamable_since": unstreamable_since})


def refresh(source: Any, catalogue: Any, at: datetime) -> RefreshAvailability:
    return RefreshAvailability(source, catalogue, catalogue, clock=lambda: at)


# --- 1. Only flat-rate offers in launch countries ----------------------------------------


async def test_refresh_keeps_only_flat_rate_offers_in_launch_countries() -> None:
    catalogue = InMemoryCatalogue([stored(9001, ["ES:337"])])
    tmdb = FakeTmdb(
        {
            9001: {
                "ES": offers(flatrate=[8], rent=[2]),
                "US": offers(flatrate=[9], buy=[10], free=[73], ads=[300]),
                "FR": offers(flatrate=[8]),
            }
        }
    )
    async with tmdb.client() as source:
        run = await refresh(source, catalogue, T1).run()

    movie = catalogue.movie(9001)
    assert movie.streamable == ["ES:8", "US:9"]
    assert movie.availability_updated_at == T1
    assert movie.unstreamable_since is None
    assert run.status == "completed"
    assert tmdb.paths == ["/3/movie/9001/watch/providers"]  # one call answers every country


# --- 2. A film that left a service stops appearing for it (integration) ------------------


@pytest.fixture(scope="module")
def atlas_uri() -> Iterator[str]:
    with MongoDBAtlasLocalContainer(ATLAS_LOCAL_IMAGE) as container:
        yield container.get_connection_url()


async def seeded(atlas_uri: str, name: str, films: Sequence[Movie]) -> AsyncDatabase[Document]:
    database = connect(atlas_uri, timeout_ms=10_000)[name]
    await ensure_catalogue(database)
    await MongoCatalogue(database).upsert_many(films)
    assert await wait_until_searchable(database) == len(films)
    return database


@pytest.mark.integration
@pytest.mark.asyncio(loop_scope="module")
async def test_film_that_left_a_service_is_not_returned_after_refresh(atlas_uri: str) -> None:
    films = [
        film(9101, "Gone Everywhere", similarity=0.99, streamable=["ES:8"]),
        film(9102, "Moved To Disney", similarity=0.98, streamable=["ES:8"]),
        film(9103, "Still On Netflix", similarity=0.97, streamable=["ES:8"]),
    ]
    database = await seeded(atlas_uri, "refresh_p1", films)
    try:
        catalogue = MongoCatalogue(database)
        source = FakeSource({9101: [], 9102: ["ES:337"], 9103: ["ES:8"]})
        run = await refresh(source, catalogue, T1).run()
        assert run.status == "completed"

        # Search straight after the refresh, without waiting for the search index.
        llm = ScriptedLanguageModel()
        app = create_app(SearchMovies(llm, FixedEmbedder(), catalogue, catalogue))
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.post("/search", json=BASE_REQUEST | {"providers": [8]})

        assert response.status_code == 200
        body = response.json()
        returned = {result["id"] for result in body["results"]}
        assert returned == {9103}
        assert set(llm.received_ids) <= {9103}  # step 4 dropped the others by value
        assert datetime.fromisoformat(body["availability_updated_at"]) == T1  # P6

        gone = await database[MOVIES].find_one({"_id": 9101})
        assert gone is not None
        assert gone["streamable"] == []
        assert gone["unstreamable_since"] == T1
    finally:
        await database.client.close()


# --- 3. `unstreamable_since` keeps the earliest date --------------------------------------


async def test_unstreamable_since_keeps_earliest_date_and_clears_on_return() -> None:
    catalogue = InMemoryCatalogue([stored(9001, ["ES:8"])])

    await refresh(FakeSource({9001: []}), catalogue, T1).run()
    assert catalogue.movie(9001).unstreamable_since == T1

    await refresh(FakeSource({9001: []}), catalogue, T2).run()
    assert catalogue.movie(9001).unstreamable_since == T1
    assert catalogue.movie(9001).availability_updated_at == T2

    await refresh(FakeSource({9001: ["ES:8"]}), catalogue, T3).run()
    assert catalogue.movie(9001).streamable == ["ES:8"]
    assert catalogue.movie(9001).unstreamable_since is None


# --- 4. A film TMDB doesn't know any more -------------------------------------------------


async def test_film_unknown_to_tmdb_becomes_unstreamable() -> None:
    catalogue = InMemoryCatalogue([stored(9001, ["ES:8"]), stored(9002, ["ES:8"])])
    tmdb = FakeTmdb({9002: {"ES": offers(flatrate=[8])}})  # 9001 answers 404
    async with tmdb.client() as source:
        run = await refresh(source, catalogue, T1).run()

    assert catalogue.movie(9001).streamable == []
    assert catalogue.movie(9001).unstreamable_since == T1
    assert run.status == "completed"
    assert run.counts.not_found == 1
    assert run.counts.errors == 0
    assert run.counts.left_everywhere == 1


# --- 5. TMDB failures ----------------------------------------------------------------------

OLD: Final = AVAILABLE_AT


def two_hundred_films() -> list[Movie]:
    return [stored(10_000 + i, ["ES:8"], available_at=OLD) for i in range(200)]


def answers_with_failures(failing: set[int], status: int = 500) -> dict[int, TmdbAnswer]:
    return {
        movie.id: status if movie.id in failing else {"ES": offers(flatrate=[337])}
        for movie in two_hundred_films()
    }


async def test_tmdb_failures_keep_last_known_availability_and_fail_the_run_past_one_percent() -> (
    None
):
    # One failure in 200 (0.5%): that film keeps its old values; the run completes.
    catalogue = InMemoryCatalogue(two_hundred_films())
    async with FakeTmdb(answers_with_failures({10_007})).client() as source:
        run = await refresh(source, catalogue, T1).run()
    assert run.status == "completed"
    assert run.counts.errors == 1
    assert job.exit_code(run) == 0
    assert catalogue.movie(10_007).streamable == ["ES:8"]
    assert catalogue.movie(10_007).availability_updated_at == OLD
    refreshed = [m for m in two_hundred_films() if m.id != 10_007]
    assert all(catalogue.movie(m.id).streamable == ["ES:337"] for m in refreshed)
    assert all(catalogue.movie(m.id).availability_updated_at == T1 for m in refreshed)

    # Three failures in 200 (1.5%, over 1%): the run fails; the 197 refreshed films keep
    # their new values. (Test 6 shows a failed run doesn't advance the freshness date.)
    catalogue = InMemoryCatalogue(two_hundred_films())
    failing = {10_001, 10_050, 10_199}
    async with FakeTmdb(answers_with_failures(failing)).client() as source:
        run = await refresh(source, catalogue, T1).run()
    assert run.status == "failed"
    assert run.failure_reason is not None
    assert job.exit_code(run) == 1
    assert run.counts.errors == 3
    films = two_hundred_films()
    assert sum(catalogue.movie(m.id).availability_updated_at == T1 for m in films) == 197
    assert all(catalogue.movie(m).availability_updated_at == OLD for m in failing)

    # A rejected key (401): the run fails before any film is written.
    catalogue = InMemoryCatalogue(two_hundred_films())
    before = await catalogue.availability_states()
    tmdb = FakeTmdb(answers_with_failures({m.id for m in two_hundred_films()}, status=401))
    async with tmdb.client() as source:
        run = await refresh(source, catalogue, T1).run()
    assert run.status == "failed"
    assert run.failure_reason is not None and "401" in run.failure_reason
    assert job.exit_code(run) == 1
    assert await catalogue.availability_states() == before


# --- 6. The response's freshness date (P6) -------------------------------------------------


def test_response_freshness_is_last_completed_refresh() -> None:
    catalogue = InMemoryCatalogue(FILMS)
    answers: dict[int, list[str] | Exception | None] = {m.id: m.streamable for m in FILMS}
    completed = asyncio.run(refresh(FakeSource(answers), catalogue, T1).run())
    rejected = {m.id: MovieSourceAuthError("HTTP 401") for m in FILMS}
    failed = asyncio.run(refresh(FakeSource(rejected), catalogue, T2).run())
    assert (completed.status, failed.status) == ("completed", "failed")

    response = client_for(ScriptedLanguageModel(), repository=catalogue).post(
        "/search", json=BASE_REQUEST
    )
    assert response.status_code == 200
    assert datetime.fromisoformat(response.json()["availability_updated_at"]) == T1

    # No completed refresh (a seeded catalogue): the newest film date, as before.
    response = client_for(ScriptedLanguageModel(), repository=InMemoryCatalogue(FILMS)).post(
        "/search", json=BASE_REQUEST
    )
    assert datetime.fromisoformat(response.json()["availability_updated_at"]) == AVAILABLE_AT


# --- 7. Every run is recorded --------------------------------------------------------------


class StallingSource:
    """Never answers: stands in for a run that is killed (e.g. by a task timeout)."""

    async def flat_rate_availability(self, movie_id: int) -> list[str] | None:
        await asyncio.Event().wait()
        raise AssertionError("unreachable")


async def test_each_run_is_recorded_with_counts_and_status() -> None:
    catalogue = InMemoryCatalogue(
        [
            stored(9001, ["ES:8"]),  # unchanged
            stored(9002, ["ES:8"]),  # leaves everywhere
            stored(9003, [], unstreamable_since=AVAILABLE_AT),  # returns, on US:9
            stored(9004, ["ES:8"]),  # unknown to TMDB
            stored(9005, ["ES:8", "US:9"]),  # loses US:9
        ]
    )
    source = FakeSource({9001: ["ES:8"], 9002: [], 9003: ["US:9"], 9004: None, 9005: ["ES:8"]})
    clock = iter([T1, T1, T1, T1, T1, T1, T1 + timedelta(seconds=42)])
    run = await RefreshAvailability(source, catalogue, catalogue, clock=lambda: next(clock)).run()

    assert catalogue.runs == [run]
    assert run.id is not None
    assert run.kind == REFRESH_KIND
    assert run.status == "completed"
    assert run.started_at == T1
    assert run.finished_at == T1 + timedelta(seconds=42)
    assert run.tmdb_calls == 5
    counts = run.counts
    assert (counts.stored, counts.refreshed, counts.changed) == (5, 5, 4)
    assert (counts.left_everywhere, counts.returned) == (2, 1)
    assert (counts.not_found, counts.errors) == (1, 0)
    curated = {f"{country}:{p}" for country, services in PROVIDERS.items() for p in services}
    assert set(run.streamable_per_service) == curated
    assert run.streamable_per_service["ES:8"] == 2
    assert run.streamable_per_service["US:9"] == 1
    assert run.streamable_per_service["ES:337"] == 0

    # A run that is killed stays `running` and never counts as completed.
    task = asyncio.create_task(refresh(StallingSource(), catalogue, T2).run())
    await asyncio.sleep(0.05)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert catalogue.runs[-1].status == "running"
    assert await catalogue.latest_availability_update() == T1


# --- 8. Idempotent, availability fields only (integration) --------------------------------


@pytest.mark.integration
@pytest.mark.asyncio(loop_scope="module")
async def test_refresh_is_idempotent_and_changes_only_availability_fields(
    atlas_uri: str,
) -> None:
    films = [
        film(9201, "Stays", similarity=0.9, streamable=["ES:8"]),
        film(9202, "Moves", similarity=0.8, streamable=["ES:8"]),
        film(9203, "Leaves", similarity=0.7, streamable=["ES:8", "US:8"]),
    ]
    database = await seeded(atlas_uri, "refresh_idempotent", films)
    try:
        movies = database[MOVIES]

        async def documents() -> dict[int, Document]:
            return {int(d["_id"]): d async for d in movies.find({}, sort=[("_id", 1)])}

        def without(document: Document, fields: Sequence[str]) -> Document:
            return {k: v for k, v in document.items() if k not in fields}

        catalogue = MongoCatalogue(database)
        source = FakeSource({9201: ["ES:8"], 9202: ["ES:337"], 9203: []})
        seed = await documents()
        await refresh(source, catalogue, T1).run()
        first = await documents()
        await refresh(source, catalogue, T2).run()
        second = await documents()

        for movie_id in seed:
            # Neither run touches anything but availability: profile, vector, metadata.
            assert without(first[movie_id], AVAILABILITY_FIELDS) == without(
                seed[movie_id], AVAILABILITY_FIELDS
            )
            # The same answers again change only the refresh date.
            assert without(second[movie_id], ["availability_updated_at"]) == without(
                first[movie_id], ["availability_updated_at"]
            )
            assert second[movie_id]["availability_updated_at"] == T2
        assert first[9203]["unstreamable_since"] == T1
    finally:
        await database.client.close()


# --- 9. The curated services ---------------------------------------------------------------


def test_api_accepts_curated_services_and_rejects_others() -> None:
    client = client_for(ScriptedLanguageModel())
    for country, provider in [("US", 2303), ("ES", 2241), ("BO", 350)]:
        body = BASE_REQUEST | {"country": country, "providers": [provider]}
        assert client.post("/search", json=body).status_code == 200, (country, provider)

    rejected = client.post("/search", json=BASE_REQUEST | {"country": "US", "providers": [2528]})
    assert rejected.status_code == 422
    assert rejected.json()["state"] == "invalid_input"


# --- 10. Every curated service exists in TMDB (live_tmdb) ---------------------------------


@pytest.mark.live_tmdb
async def test_curated_service_ids_exist_in_tmdb() -> None:
    key = Settings().tmdb_api_key
    if key is None:
        pytest.fail("TMDB_API_KEY is not set")
    async with TmdbClient(key.get_secret_value()) as tmdb:
        for country, services in PROVIDERS.items():
            known = await tmdb.provider_names(country)
            missing = sorted(set(services) - set(known))
            assert not missing, f"{country}: curated IDs unknown to TMDB: {missing}"
            for provider_id, ours in services.items():
                theirs = known[provider_id]
                assert same_service(ours, theirs), f"{country}:{provider_id} {ours!r} {theirs!r}"


def simplified(name: str) -> str:
    """Lowercase letters and digits only, accents dropped: "FlixOlé" → "flixole"."""
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]", "", plain.lower())


def same_service(ours: str, theirs: str) -> bool:
    """A loose name match that still catches an ID of a channel or an ad tier sold through
    another service (e.g. "Starz Apple TV channel" for "Starz")."""
    ours_s, theirs_s = simplified(ours), simplified(theirs)
    first_word = simplified(ours.split()[0])
    resold = any(m in theirs_s and m not in ours_s for m in ("channel", "withads", "amazon"))
    return first_word in theirs_s and not resold


# --- 11. The job refuses a remote database unless told -----------------------------------

REMOTE_URI: Final = "mongodb+srv://refresh-user:s3cret-pass@cluster0.example.mongodb.net/?w=1"


def test_job_refuses_remote_database_without_flag(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("WATCH_TONIGHT_MONGODB_URI", REMOTE_URI)

    def must_not_connect(*args: object, **kwargs: object) -> None:
        raise AssertionError("connected to the database")

    monkeypatch.setattr(job, "connect", must_not_connect)

    assert job.main([]) != 0
    output = capsys.readouterr()
    printed = output.out + output.err
    assert "--allow-remote" in printed
    for secret in (REMOTE_URI, "s3cret-pass", "cluster0.example.mongodb.net"):
        assert secret not in printed
