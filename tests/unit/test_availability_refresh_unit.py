"""Unit tests for feat-020's parts: the availability rule, the TMDB client (retries, rate,
auth), the MongoDB update shape, and the job's summary line."""

import json
from datetime import UTC, datetime, timedelta
from typing import Final

import httpx
import pytest
from pymongo import UpdateOne
from pymongo.errors import ServerSelectionTimeoutError
from tests.acceptance.walking_skeleton_fixtures import film

from watch_tonight.application.refresh_availability import RefreshAvailability
from watch_tonight.domain.availability import (
    REFRESH_KIND,
    Availability,
    RefreshCounts,
    freshness_date,
    next_availability,
)
from watch_tonight.domain.errors import MovieSourceAuthError, MovieSourceError
from watch_tonight.domain.providers import PROVIDERS, curated_service_keys
from watch_tonight.domain.runs import IngestionRun
from watch_tonight.infra.memory import InMemoryCatalogue
from watch_tonight.infra.mongodb import (
    AVAILABILITY_FIELDS,
    availability_fields,
    availability_update,
    document_to_run,
    run_to_document,
)
from watch_tonight.infra.tmdb import RateLimiter, TmdbClient
from watch_tonight.infra.tmdb_mapping import flat_rate_keys_from_results
from watch_tonight.jobs import refresh_availability as job
from watch_tonight.jobs.refresh_availability import exit_code, summary

T0: Final = datetime(2026, 12, 1, tzinfo=UTC)
T1: Final = datetime(2026, 12, 28, 3, 0, tzinfo=UTC)
KEY: Final = "v3-secret-key"
TOKEN: Final = "eyJhbGciOi.secret.token"
OK_BODY: Final = {"id": 1, "results": {"ES": {"flatrate": [{"provider_id": 8}]}}}


# --- The availability rule -----------------------------------------------------------------


def state(streamable: list[str], since: datetime | None = None) -> Availability:
    return Availability(
        id=1, streamable=streamable, availability_updated_at=T0, unstreamable_since=since
    )


def test_next_availability_sets_clears_and_keeps_unstreamable_since() -> None:
    assert next_availability(state(["ES:8"]), [], T1).unstreamable_since == T1
    assert next_availability(state(["ES:8"]), None, T1).unstreamable_since == T1  # 404
    assert next_availability(state([], T0), [], T1).unstreamable_since == T0
    assert next_availability(state([], None), [], T1).unstreamable_since == T1
    assert next_availability(state([], T0), ["ES:8"], T1).unstreamable_since is None
    # Inconsistent data (streaming, yet a date): the film stops now.
    assert next_availability(state(["ES:8"], T0), [], T1).unstreamable_since == T1


def test_next_availability_dedupes_keeps_order_and_dates_the_refresh() -> None:
    update = next_availability(state([]), ["US:9", "ES:8", "US:9"], T1)
    assert update.streamable == ["US:9", "ES:8"]
    assert update.availability_updated_at == T1
    assert update.id == 1


def test_flat_rate_keys_from_results_reads_flatrate_in_launch_countries_only() -> None:
    results = {
        "BO": {"flatrate": [{"provider_id": 8}], "rent": [{"provider_id": 2}]},
        "ES": {"flatrate": [{"provider_id": 8}, {"provider_id": 8}], "ads": [{"provider_id": 3}]},
        "FR": {"flatrate": [{"provider_id": 8}]},
        "US": {"buy": [{"provider_id": 10}]},
    }
    assert flat_rate_keys_from_results(results) == ["ES:8", "BO:8"]
    assert flat_rate_keys_from_results({}) == []


def test_curated_service_keys_cover_every_country_once() -> None:
    keys = curated_service_keys()
    assert len(keys) == len(set(keys)) == sum(len(s) for s in PROVIDERS.values())
    assert {"US:2303", "US:2616", "US:43", "ES:2241", "BO:350"} <= set(keys)
    assert "US:2528" not in keys  # YouTube TV, a live-TV bundle, is left out on purpose


# --- The TMDB client ------------------------------------------------------------------------


class Script:
    """Answers each request with the next scripted response or exception; records requests."""

    def __init__(self, *steps: httpx.Response | Exception) -> None:
        self.steps = list(steps)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        step = self.steps.pop(0)
        if isinstance(step, Exception):
            raise step
        return step


class Sleeps:
    def __init__(self) -> None:
        self.seconds: list[float] = []

    async def __call__(self, seconds: float) -> None:
        self.seconds.append(seconds)


def client(script: Script, sleeps: Sleeps, key: str = KEY) -> TmdbClient:
    return TmdbClient(
        key,
        transport=httpx.MockTransport(script),
        requests_per_second=1_000_000,
        sleep=sleeps,
    )


async def test_tmdb_client_retries_429_after_retry_after_and_5xx_with_backoff() -> None:
    script = Script(
        httpx.Response(429, headers={"Retry-After": "2"}),
        httpx.Response(503),
        httpx.Response(200, json=OK_BODY),
    )
    sleeps = Sleeps()
    async with client(script, sleeps) as tmdb:
        assert await tmdb.flat_rate_availability(1) == ["ES:8"]
    assert len(script.requests) == 3
    assert [s for s in sleeps.seconds if s > 0.001] == [2.0, 2.0]  # Retry-After, then 1 s doubled


async def test_tmdb_client_gives_up_after_three_attempts_without_leaking_the_key() -> None:
    timeout = httpx.ReadTimeout("timed out")
    script = Script(timeout, timeout, timeout)
    async with client(script, Sleeps()) as tmdb:
        with pytest.raises(MovieSourceError) as raised:
            await tmdb.flat_rate_availability(1)
    assert len(script.requests) == 3
    assert KEY not in str(raised.value)
    assert "/movie/1/watch/providers" in str(raised.value)


async def test_tmdb_client_does_not_retry_401_or_other_client_errors() -> None:
    script = Script(httpx.Response(401))
    async with client(script, Sleeps()) as tmdb:
        with pytest.raises(MovieSourceAuthError):
            await tmdb.flat_rate_availability(1)
    assert len(script.requests) == 1

    script = Script(httpx.Response(400))
    async with client(script, Sleeps()) as tmdb:
        with pytest.raises(MovieSourceError) as raised:
            await tmdb.flat_rate_availability(1)
    assert not isinstance(raised.value, MovieSourceAuthError)
    assert len(script.requests) == 1


async def test_tmdb_client_returns_none_on_404() -> None:
    async with client(Script(httpx.Response(404)), Sleeps()) as tmdb:
        assert await tmdb.flat_rate_availability(1) is None


async def test_tmdb_client_sends_a_v3_key_as_parameter_and_a_v4_token_as_bearer() -> None:
    script = Script(httpx.Response(200, json=OK_BODY))
    async with client(script, Sleeps(), key=KEY) as tmdb:
        await tmdb.flat_rate_availability(1)
    request = script.requests[0]
    assert request.url.params["api_key"] == KEY
    assert "Authorization" not in request.headers
    assert request.url.path == "/3/movie/1/watch/providers"

    script = Script(httpx.Response(200, json=OK_BODY))
    async with client(script, Sleeps(), key=TOKEN) as tmdb:
        await tmdb.flat_rate_availability(1)
    request = script.requests[0]
    assert "api_key" not in request.url.params
    assert request.headers["Authorization"] == f"Bearer {TOKEN}"


async def test_rate_limiter_spaces_request_starts() -> None:
    sleeps = Sleeps()
    limiter = RateLimiter(20, sleep=sleeps, monotonic=lambda: 100.0)
    for _ in range(3):
        await limiter.wait()
    assert sleeps.seconds == pytest.approx([0.05, 0.10])  # the first starts at once


# --- MongoDB shapes and the job's output ----------------------------------------------------


def test_availability_update_sets_only_availability_fields() -> None:
    update = Availability(id=7, streamable=[], availability_updated_at=T1, unstreamable_since=T1)
    assert availability_fields(update) == {
        "streamable": [],
        "availability_updated_at": T1,
        "unstreamable_since": T1,
    }
    assert set(availability_fields(update)) == set(AVAILABILITY_FIELDS)
    assert isinstance(availability_update(update), UpdateOne)


def finished_run() -> IngestionRun[RefreshCounts]:
    return IngestionRun[RefreshCounts](
        id="65f0c0ffee0000000000abcd",
        kind=REFRESH_KIND,
        status="completed",
        started_at=T1,
        finished_at=T1 + timedelta(seconds=15),
        tmdb_calls=300,
        counts=RefreshCounts(stored=300, refreshed=300),
        streamable_per_service={"ES:8": 120},
    )


def test_run_documents_round_trip_and_the_summary_is_one_json_line() -> None:
    run = finished_run()
    document = run_to_document(run)
    assert "id" not in document
    assert document_to_run({"_id": run.id, **document}) == run

    line = summary(run)
    assert "\n" not in line
    parsed = json.loads(line)
    assert parsed["duration_s"] == 15.0
    assert parsed["counts"]["stored"] == 300
    assert exit_code(run) == 0
    assert exit_code(run.model_copy(update={"status": "failed"})) == 1


# --- Review fixes: batching, malformed answers, first-run freshness, database down ----------


class ScriptedSource:
    """`MovieSource` answering by id: offer keys, or an exception to raise."""

    def __init__(self, failing: set[int], error: Exception | None = None) -> None:
        self.failing = failing
        self.error = error or MovieSourceError("HTTP 500")
        self.asked: list[int] = []

    async def flat_rate_availability(self, movie_id: int) -> list[str] | None:
        self.asked.append(movie_id)
        if movie_id in self.failing:
            raise self.error
        return ["ES:337"]


def catalogue_of(count: int) -> InMemoryCatalogue:
    films = [
        film(20_000 + i, f"Film {i}", similarity=0.5, streamable=["ES:8"], available_at=T0)
        for i in range(count)
    ]
    return InMemoryCatalogue(films)


async def test_refresh_keeps_going_after_the_error_limit_and_fails_at_the_end() -> None:
    catalogue = catalogue_of(30)
    failing = {20_000, 20_001}  # 2 of 30 > 1%, crossed in the first batch of 10
    source = ScriptedSource(failing)
    use_case = RefreshAvailability(source, catalogue, catalogue, clock=lambda: T1, batch_size=10)
    run = await use_case.run()
    assert run.status == "failed"
    assert run.counts.errors == 2
    assert len(source.asked) == 30  # every batch was still refreshed
    assert sum(catalogue.movie(20_000 + i).availability_updated_at == T1 for i in range(30)) == 28


async def test_refresh_stops_when_a_whole_batch_fails() -> None:
    catalogue = catalogue_of(30)
    source = ScriptedSource({20_000 + i for i in range(30)})
    use_case = RefreshAvailability(source, catalogue, catalogue, clock=lambda: T1, batch_size=10)
    run = await use_case.run()
    assert run.status == "failed"
    assert run.failure_reason is not None and "looks down" in run.failure_reason
    assert len(source.asked) == 10  # stopped after the first batch


async def test_tmdb_client_turns_a_malformed_answer_into_one_films_error() -> None:
    script = Script(httpx.Response(200, text="<html>not json</html>"))
    async with client(script, Sleeps()) as tmdb:
        with pytest.raises(MovieSourceError):
            await tmdb.flat_rate_availability(1)

    script = Script(httpx.Response(200, json={"results": {"ES": {"flatrate": [{"id": 8}]}}}))
    async with client(script, Sleeps()) as tmdb:
        with pytest.raises(MovieSourceError):
            await tmdb.flat_rate_availability(1)


def test_freshness_date_never_advances_before_a_refresh_completes() -> None:
    newest, oldest = T1, T0
    seeded = freshness_date(
        last_completed_start=None, refresh_has_run=False, newest_film=newest, oldest_film=oldest
    )
    failed_first = freshness_date(
        last_completed_start=None, refresh_has_run=True, newest_film=newest, oldest_film=oldest
    )
    completed = freshness_date(
        last_completed_start=T1 + timedelta(days=1),
        refresh_has_run=True,
        newest_film=newest,
        oldest_film=oldest,
    )
    assert (seeded, failed_first, completed) == (T1, T0, T1 + timedelta(days=1))


async def test_a_failed_first_refresh_does_not_advance_the_catalogue_date() -> None:
    catalogue = catalogue_of(200)
    failing = {20_000, 20_001, 20_002}  # 1.5%: the run fails, 197 films are refreshed
    run = await RefreshAvailability(
        ScriptedSource(failing), catalogue, catalogue, clock=lambda: T1
    ).run()
    assert run.status == "failed"
    assert await catalogue.latest_availability_update() == T0


async def test_job_exits_non_zero_without_hosts_when_the_database_is_down(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    host = "cluster0.example.mongodb.net"
    monkeypatch.setenv("WATCH_TONIGHT_MONGODB_URI", f"mongodb+srv://user:pw@{host}/")
    monkeypatch.setenv("TMDB_API_KEY", KEY)

    class DownClient:
        def __getitem__(self, name: str) -> object:
            return object()

        async def close(self) -> None:
            return None

    async def down(database: object) -> None:
        raise ServerSelectionTimeoutError(f"{host}:27017: timed out")

    def connect_down(*args: object, **kwargs: object) -> DownClient:
        return DownClient()

    monkeypatch.setattr(job, "connect", connect_down)
    monkeypatch.setattr(job, "ensure_ingestion_runs", down)

    assert await job.refresh(job.Settings()) == job.EXIT_FAILED
    output = capsys.readouterr()
    printed = output.out + output.err
    assert "ServerSelectionTimeoutError" in printed
    assert host not in printed and "pw@" not in printed
