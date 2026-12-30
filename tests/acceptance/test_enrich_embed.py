"""Acceptance tests for feat-021, enrich and embed the full corpus
(docs/specs/21-enrich-embed.md). Test names match the spec.

Tests 2 to 7 run offline with in-memory doubles: a fake profiler that writes one fixed
profile and a fake embedder that returns fixed vectors. Test 1 uses `mongodb-atlas-local`
(`integration`). No test calls OpenAI. Every film, id, score and cost here is made up.
"""

import asyncio
from collections.abc import Collection, Iterator, Sequence
from datetime import UTC, datetime, timedelta
from typing import Final

import httpx
import pytest
from bson import ObjectId
from pymongo.asynchronous.database import AsyncDatabase
from testcontainers.community.mongodb import MongoDBAtlasLocalContainer
from tests.acceptance.walking_skeleton_fixtures import (
    BASE_REQUEST,
    FixedEmbedder,
    ScriptedLanguageModel,
    film,
    vector_with_similarity,
)

from watch_tonight.api.app import create_app
from watch_tonight.application.admit_films import AdmitFilms
from watch_tonight.application.enrich_films import EnrichFilms, EnrichmentRun
from watch_tonight.application.refresh_availability import RefreshAvailability
from watch_tonight.application.search_movies import SearchMovies
from watch_tonight.domain.admission import (
    ADMISSION_KIND,
    Crawl,
    CrawledFilm,
    CriticSignals,
    FilmDetails,
)
from watch_tonight.domain.availability import REFRESH_KIND
from watch_tonight.domain.enrichment import (
    DEFAULT_MAX_COST_USD,
    ENRICHMENT_KIND,
    EnrichmentState,
    EnrichmentUpdate,
    Versions,
    needed_work,
)
from watch_tonight.domain.errors import (
    LanguageModelAccessError,
    LanguageModelError,
    MovieSourceAuthError,
)
from watch_tonight.domain.movie import CatalogueMovie, Credits, Movie, Profile
from watch_tonight.domain.ports import GeneratedProfile, Usage
from watch_tonight.domain.profiling import ProfileInput, compute_profile_source_hash
from watch_tonight.infra.memory import InMemoryCatalogue
from watch_tonight.infra.mongodb import (
    ATLAS_LOCAL_IMAGE,
    MOVIES,
    Document,
    MongoCatalogue,
    connect,
    document_to_run,
    ensure_catalogue,
    run_to_document,
    wait_until_searchable,
)
from watch_tonight.infra.settings import LOCAL_MONGODB_URI, Settings
from watch_tonight.jobs import daily as daily_job
from watch_tonight.jobs import enrich_films as enrich_job
from watch_tonight.jobs.common import exit_code
from watch_tonight.jobs.enrich_films import EnrichOptions, run_enrichment

RUN: Final = datetime(2026, 12, 30, 4, 0, tzinfo=UTC)
EMBEDDING_MODEL: Final = "made-up/embedder-384"
VERSIONS: Final = Versions(prompt_version="p1", model="gpt-6-luna", embedding_model=EMBEDDING_MODEL)
PROVENANCE_KEYS: Final = (
    "profile",
    "embedding",
    "embedding_model",
    "prompt_version",
    "model",
    "source_hash",
    "updated_at",
)
# The profile the fake LLM writes: gentle, so it passes the base request's limits.
PROFILE: Final = Profile(
    tone=["light"],
    pacing="medium",
    intensity=2,
    viewing_effort="easy",
    ending_feel="warm_resolved",
    humor_style="warm_gentle",
    content_warnings=[],
    themes=["friendship"],
    summary="A gentle made-up film about friendship, for tests.",
)
REMOTE_URI: Final = "mongodb+srv://enrich-user:s3cret-pass@cluster0.example.mongodb.net/?w=1"


# --- Builders and doubles --------------------------------------------------------------------


def unprofiled(
    movie_id: int, *, popularity: float = 10.0, streamable: Sequence[str] = ("ES:8",)
) -> CatalogueMovie:
    """A film as admission stores it: metadata, no profile and no vector."""
    day_before = RUN - timedelta(days=1)
    return CatalogueMovie(
        id=movie_id,
        title=f"Admitted film {movie_id}",
        year=2020,
        runtime=100,
        original_language="en",
        collection_id=None,
        certification_us=None,
        certification_es=None,
        poster_path=f"/admitted-{movie_id}.jpg",
        streamable=list(streamable),
        availability_updated_at=day_before,
        genres=["Comedy"],
        keywords=["friendship"],
        overview=f"Admitted film {movie_id} is a made-up comedy for tests.",
        credits=Credits(directors=["A Director"], cast=["Person One", "Person Two"]),
        cast_ids=[1, 2],
        tmdb_vote_average=7.1,
        tmdb_vote_count=300,
        tmdb_popularity=popularity,
        quality_score=6.9,
        admitted_at=day_before,
        admitted_by="votes",
        gate_version=1,
        metadata_fetched_at=day_before,
    )


def current(movie: Movie) -> Movie:
    """A profiled film whose profile and vector are up to date for `VERSIONS`."""
    return movie.model_copy(
        update={
            "prompt_version": VERSIONS.prompt_version,
            "model": VERSIONS.model,
            "embedding_model": EMBEDDING_MODEL,
            "source_hash": compute_profile_source_hash(ProfileInput.from_movie(movie)),
            "updated_at": RUN - timedelta(days=10),
        }
    )


def usage(cost: float, *, retries: int = 0, output: int = 150) -> Usage:
    return Usage(input_tokens=1000, output_tokens=output, cost_usd=cost, retries=retries)


class FakeProfiler:
    """`MovieProfiler`: writes `PROFILE` for every film and records the order of its calls.
    `fail` films (or every film) raise `error` after spending `cost`."""

    def __init__(
        self,
        *,
        cost: float = 0.0001,
        fail: Collection[int] = (),
        fail_all: bool = False,
        error: type[LanguageModelError] = LanguageModelError,
        retried: Collection[int] = (),
    ) -> None:
        self.calls: list[int] = []
        self._cost = cost
        self._fail = set(fail)
        self._fail_all = fail_all
        self._error = error
        self._retried = set(retried)

    async def profile(self, movie_input: ProfileInput) -> GeneratedProfile:
        self.calls.append(movie_input.tmdb_id)
        await asyncio.sleep(0)  # let other calls in flight interleave, as real ones do
        if self._fail_all or movie_input.tmdb_id in self._fail:
            raise self._error("made-up failure", usage=usage(self._cost, retries=1, output=0))
        return GeneratedProfile(
            profile=PROFILE,
            usage=usage(self._cost, retries=int(movie_input.tmdb_id in self._retried)),
            prompt_version=VERSIONS.prompt_version,
            model=VERSIONS.model,
            source_hash=compute_profile_source_hash(movie_input),
        )


class FakeEmbedder:
    """`DocumentEmbedder`: one fixed unit vector per text."""

    def __init__(self, *, similarity: float = 0.6, fail: bool = False) -> None:
        self.calls = 0
        self.texts: list[str] = []
        self._similarity = similarity
        self._fail = fail

    @property
    def model_name(self) -> str:
        return EMBEDDING_MODEL

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        self.calls += 1
        self.texts.extend(texts)
        if self._fail:
            raise RuntimeError("made-up embedding failure")
        return [vector_with_similarity(self._similarity) for _ in texts]


class RecordingCatalogue(InMemoryCatalogue):
    """The in-memory catalogue, recording every enrichment update it is given."""

    def __init__(self, movies: Sequence[CatalogueMovie]) -> None:
        super().__init__(movies)
        self.updates: list[EnrichmentUpdate] = []

    async def apply_enrichment(self, updates: Sequence[EnrichmentUpdate]) -> None:
        self.updates.extend(updates)
        await super().apply_enrichment(updates)


def enrich(
    profiler: FakeProfiler,
    embedder: FakeEmbedder,
    catalogue: InMemoryCatalogue | MongoCatalogue,
    *,
    max_cost_usd: float = 1.0,
    limit: int | None = None,
    concurrency: int = 8,
    at: datetime = RUN,
) -> EnrichFilms:
    return EnrichFilms(
        profiler,
        embedder,
        catalogue,
        catalogue,
        versions=VERSIONS,
        clock=lambda: at,
        max_cost_usd=max_cost_usd,
        limit=limit,
        concurrency=concurrency,
    )


def profiled_ids(catalogue: InMemoryCatalogue) -> set[int]:
    return {m.id for m in catalogue.films() if isinstance(m, Movie)}


# --- 1. Admitted films become searchable (integration) ---------------------------------------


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
async def test_enrichment_makes_admitted_films_searchable_and_touches_nothing_else(
    atlas_uri: str,
) -> None:
    profiled = [
        current(film(9501, "Current One", similarity=0.9, streamable=["ES:8"])),
        current(film(9502, "Current Two", similarity=0.8, streamable=["ES:8"])),
        current(film(9503, "Current Three", similarity=0.7, streamable=["ES:8"])),
    ]
    admitted = [unprofiled(9504, popularity=30.0), unprofiled(9505, popularity=20.0)]
    database = connect(atlas_uri, timeout_ms=10_000)["enrich_search"]
    try:
        await ensure_catalogue(database)
        catalogue = MongoCatalogue(database)
        await catalogue.upsert_many(profiled)
        assert await catalogue.admit(admitted) == {9504, 9505}
        assert await wait_until_searchable(database) == 3
        before = await documents(database)

        profiler, embedder = FakeProfiler(), FakeEmbedder(similarity=0.6)
        run = await enrich(profiler, embedder, catalogue).run()
        after = await documents(database)

        assert run.status == "completed"
        assert profiler.calls == [9504, 9505]  # never the 3 current films; popular first
        assert (run.counts.profiled, run.counts.embedded) == (2, 2)
        for movie in admitted:
            doc = after[movie.id]
            assert Profile.model_validate(doc["profile"]) == PROFILE
            assert doc["embedding"] == vector_with_similarity(0.6)
            assert doc["embedding_model"] == EMBEDDING_MODEL
            assert (doc["prompt_version"], doc["model"]) == ("p1", "gpt-6-luna")
            assert doc["source_hash"] == compute_profile_source_hash(ProfileInput.from_movie(movie))
            assert doc["updated_at"] == RUN
            # Availability, today's TMDB numbers, critic and admission fields: identical.
            assert without(doc, PROVENANCE_KEYS) == without(before[movie.id], PROVENANCE_KEYS)
        for movie in profiled:
            assert after[movie.id] == before[movie.id]

        # Searchable once the index has caught up: the new films come back for ES + Netflix.
        assert await wait_until_searchable(database) == 5
        llm = ScriptedLanguageModel()
        app = create_app(SearchMovies(llm, FixedEmbedder(), catalogue, catalogue))
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.post("/search", json=BASE_REQUEST | {"providers": [8]})
        assert response.status_code == 200
        returned = {result["id"] for result in response.json()["results"]}
        assert {9504, 9505} <= returned

        # A second run finds nothing to do and changes nothing.
        again = await enrich(profiler, embedder, catalogue, at=RUN + timedelta(days=1)).run()
        assert again.status == "completed"
        assert (again.counts.needed_profile, again.counts.needed_vector_only) == (0, 0)
        assert profiler.calls == [9504, 9505]
        assert embedder.calls == 1
        assert await documents(database) == after
    finally:
        await database.client.close()


# --- 2. Only what changed is redone -----------------------------------------------------------


async def test_only_films_with_changed_inputs_or_versions_are_redone() -> None:
    base = current(film(9601, "Current", similarity=0.9, streamable=["ES:8"]))

    def state_of(
        movie: Movie,
        *,
        prompt_version: str | None = None,
        model: str | None = None,
        embedding_model: str | None = None,
    ) -> EnrichmentState:
        """The film's state as stored, with any provenance field replaced."""
        return EnrichmentState(
            film=movie,
            profile=movie.profile,
            has_vector=bool(movie.embedding),
            embedding_model=embedding_model or movie.embedding_model,
            prompt_version=prompt_version or movie.prompt_version,
            model=model or movie.model,
            source_hash=movie.source_hash,
        )

    assert needed_work(EnrichmentState(film=unprofiled(9602)), VERSIONS) == "profile"
    assert needed_work(state_of(base), VERSIONS) is None
    # The 300 seeded films carry spike 16's profiles.
    assert needed_work(state_of(base, prompt_version="spike16-base"), VERSIONS) == "profile"
    assert needed_work(state_of(base, model="another-llm"), VERSIONS) == "profile"
    # A changed profile input changes the hash of the inputs, so the stored one is stale.
    for change in (
        {"overview": "A different overview."},
        {"keywords": ["betrayal"]},
        {"certification_us": "R"},
        {"credits": Credits(directors=["Someone Else"], cast=base.credits.cast)},
    ):
        changed = base.model_copy(update=change)
        assert needed_work(state_of(changed), VERSIONS) == "profile", change
    # Only the embedding model differs (or the vector is missing): a new vector, no LLM.
    assert needed_work(state_of(base, embedding_model="older-model"), VERSIONS) == "vector"
    no_vector = EnrichmentState(
        film=base,
        profile=base.profile,
        has_vector=False,
        embedding_model=EMBEDDING_MODEL,
        prompt_version="p1",
        model="gpt-6-luna",
        source_hash=base.source_hash,
    )
    assert needed_work(no_vector, VERSIONS) == "vector"
    # Fields outside the profile inputs never trigger anything.
    for change in (
        {"streamable": ["US:9"]},
        {"tmdb_vote_count": 99_999, "tmdb_vote_average": 3.0, "quality_score": 4.0},
        {"tmdb_popularity": 999.0},
        {"critic_score": 91.0, "critic_source": "metacritic", "awards_count": 7},
    ):
        assert needed_work(state_of(base.model_copy(update=change)), VERSIONS) is None, change

    # End to end on the in-memory catalogue: a vector-only film costs no LLM call.
    old_vector = base.model_copy(update={"embedding_model": "older-model"})
    fine = current(film(9603, "Fine", similarity=0.5, streamable=["ES:8"]))
    catalogue = InMemoryCatalogue([old_vector, fine])
    profiler, embedder = FakeProfiler(), FakeEmbedder(similarity=0.4)
    run = await enrich(profiler, embedder, catalogue).run()
    assert run.status == "completed"
    assert profiler.calls == []
    assert (run.counts.needed_vector_only, run.counts.embedded, run.counts.profiled) == (1, 1, 0)
    redone = catalogue.movie(9601)
    assert isinstance(redone, Movie)
    assert redone.embedding_model == EMBEDDING_MODEL
    assert redone.embedding == vector_with_similarity(0.4)
    assert redone.profile == base.profile  # the stored profile, embedded again
    assert (redone.prompt_version, redone.source_hash) == ("p1", base.source_hash)
    assert catalogue.movie(9603) == fine


# --- 3. The spending limit stops a run cleanly ------------------------------------------------


async def test_spend_limit_stops_the_run_and_the_next_run_continues() -> None:
    # 20 films; film 9700 + i has popularity 100 - i, so the order is 9700, 9701, ...
    films = [unprofiled(9700 + i, popularity=100.0 - i) for i in range(20)]
    catalogue = InMemoryCatalogue(reversed(films))
    profiler = FakeProfiler(cost=0.001)

    run = await enrich(profiler, FakeEmbedder(), catalogue, max_cost_usd=0.005, concurrency=1).run()

    assert run.status == "completed"
    assert profiler.calls == [9700, 9701, 9702, 9703, 9704]
    assert profiled_ids(catalogue) == {9700, 9701, 9702, 9703, 9704}
    assert (run.counts.profiled, run.counts.embedded) == (5, 5)
    assert run.counts.left_for_next_run == 15
    assert run.counts.cost_usd == pytest.approx(0.005)  # pyright: ignore[reportUnknownMemberType]
    assert run.counts.max_cost_usd == 0.005

    # The next run starts with the 6th most popular film.
    profiler.calls.clear()
    nxt = await enrich(profiler, FakeEmbedder(), catalogue, max_cost_usd=0.005, concurrency=1).run()
    assert profiler.calls[0] == 9705
    assert nxt.counts.left_for_next_run == 10

    # Several calls at a time: no call starts once the estimate reaches the limit; calls
    # already sent finish and are stored.
    fresh = InMemoryCatalogue([unprofiled(9750 + i, popularity=50.0 - i) for i in range(20)])
    parallel = FakeProfiler(cost=0.001)
    wide = await enrich(parallel, FakeEmbedder(), fresh, max_cost_usd=0.005, concurrency=4).run()
    assert wide.status == "completed"
    assert 5 <= len(parallel.calls) <= 5 + 4 - 1
    assert profiled_ids(fresh) == set(parallel.calls)
    assert wide.counts.profiled == len(parallel.calls)
    assert wide.counts.left_for_next_run == 20 - len(parallel.calls)


# --- 4. Failures never leave a film half done ------------------------------------------------


async def test_enrichment_failures_skip_films_and_fail_the_run() -> None:
    def two_hundred() -> list[CatalogueMovie]:
        return [unprofiled(10_000 + i, popularity=500.0 - i) for i in range(200)]

    # One profile still invalid after the retry: that film only is skipped, run completed.
    catalogue = RecordingCatalogue(two_hundred())
    run = await enrich(FakeProfiler(cost=0.0001, fail={10_042}), FakeEmbedder(), catalogue).run()
    assert run.status == "completed"
    assert (run.counts.errors, run.counts.profiled) == (1, 199)
    assert not isinstance(catalogue.movie(10_042), Movie)  # no profile, no vector
    assert len(profiled_ids(catalogue)) == 199
    assert run.counts.cost_usd == pytest.approx(200 * 0.0001)  # pyright: ignore[reportUnknownMemberType]
    assert exit_code(run) == 0
    # Each film is written once, with its profile and its vector in the same update.
    written = [update.id for update in catalogue.updates]
    assert sorted(written) == sorted(set(written)) and len(written) == 199
    for update in catalogue.updates:
        assert update.generated is not None and len(update.embedding) == 384
    # The next run tries it again.
    retry = FakeProfiler()
    await enrich(retry, FakeEmbedder(), catalogue, at=RUN + timedelta(days=1)).run()
    assert retry.calls == [10_042]
    assert isinstance(catalogue.movie(10_042), Movie)

    # Five films fail: more than 1%, but not more than 5 (the floor, owner 2026-12-30, so a
    # small daily run isn't failed by one stubborn film): the run completes with 5 errors.
    catalogue = InMemoryCatalogue(two_hundred())
    five = {10_001, 10_050, 10_100, 10_150, 10_199}
    run = await enrich(FakeProfiler(fail=five), FakeEmbedder(), catalogue).run()
    assert run.status == "completed"
    assert exit_code(run) == 0
    assert run.counts.errors == 5

    # Six films fail (more than 1% and more than 5): the run fails; the stored profiles stay.
    catalogue = InMemoryCatalogue(two_hundred())
    run = await enrich(FakeProfiler(fail=five | {10_120}), FakeEmbedder(), catalogue).run()
    assert run.status == "failed"
    assert exit_code(run) != 0
    assert run.counts.errors == 6
    assert run.failure_reason is not None and "6 of 200" in run.failure_reason
    assert len(profiled_ids(catalogue)) == 194

    # A rejected key or a used-up quota: failed at once, nothing written.
    catalogue = InMemoryCatalogue(two_hundred())
    rejected = FakeProfiler(fail_all=True, error=LanguageModelAccessError)
    run = await enrich(rejected, FakeEmbedder(), catalogue).run()
    assert run.status == "failed"
    assert run.failure_reason is not None and "key" in run.failure_reason
    assert len(rejected.calls) <= 8  # only the calls already in flight
    assert profiled_ids(catalogue) == set()
    assert catalogue.films() == two_hundred()

    # Every call fails: OpenAI looks down, so the run stops early.
    catalogue = InMemoryCatalogue(two_hundred())
    down = FakeProfiler(fail_all=True)
    run = await enrich(down, FakeEmbedder(), catalogue).run()
    assert run.status == "failed"
    assert run.failure_reason is not None and "looks down" in run.failure_reason
    assert 20 <= len(down.calls) < 20 + 8
    assert run.counts.left_for_next_run == 200 - len(down.calls)

    # The embedding fails after the profiles were paid for: no film gets a profile alone.
    catalogue = InMemoryCatalogue(two_hundred())
    with pytest.raises(RuntimeError, match="embedding"):
        await enrich(FakeProfiler(), FakeEmbedder(fail=True), catalogue).run()
    assert profiled_ids(catalogue) == set()
    (record,) = catalogue.runs
    assert record.status == "failed" and record.failure_reason == "unexpected error: RuntimeError"


# --- 5. Every run is recorded -----------------------------------------------------------------


async def test_enrichment_run_is_recorded_with_counts_and_spend() -> None:
    stale_vector = current(film(9801, "Old vector", similarity=0.9, streamable=["ES:8"]))
    stale_vector = stale_vector.model_copy(update={"embedding_model": "older-model"})
    catalogue = InMemoryCatalogue(
        [
            unprofiled(9802, popularity=30.0),
            unprofiled(9803, popularity=20.0),
            unprofiled(9804, popularity=10.0),
            stale_vector,
            current(film(9805, "Current", similarity=0.5, streamable=["ES:8"])),
        ]
    )
    profiler = FakeProfiler(cost=0.0001, retried={9803})

    run = await enrich(profiler, FakeEmbedder(), catalogue, max_cost_usd=0.25).run()

    (record,) = catalogue.runs
    assert record == run
    assert record.id is not None
    assert (record.kind, record.status, record.failure_reason) == (
        ENRICHMENT_KIND,
        "completed",
        None,
    )
    assert (record.started_at, record.finished_at) == (RUN, RUN)
    counts = record.counts
    assert (counts.stored, counts.needed_profile, counts.needed_vector_only) == (5, 3, 1)
    assert (counts.profiled, counts.embedded, counts.errors, counts.left_for_next_run) == (
        3,
        4,
        0,
        0,
    )
    assert counts.max_cost_usd == 0.25
    assert (counts.input_tokens, counts.output_tokens, counts.retries) == (3000, 450, 1)
    assert counts.cost_usd == pytest.approx(0.0003)  # pyright: ignore[reportUnknownMemberType]
    assert EnrichOptions().max_cost_usd == DEFAULT_MAX_COST_USD == 0.10

    # Stored in ingestion_runs and read back with its own counts model.
    document: Document = {**run_to_document(record), "_id": ObjectId()}
    assert document["kind"] == "enrichment"
    assert set(document["counts"]) >= {
        "stored",
        "needed_profile",
        "needed_vector_only",
        "profiled",
        "embedded",
        "errors",
        "left_for_next_run",
        "max_cost_usd",
        "input_tokens",
        "output_tokens",
        "cost_usd",
        "retries",
    }
    restored = document_to_run(document)
    assert restored.counts == record.counts
    assert (restored.kind, restored.status) == (record.kind, record.status)


# --- 6. The daily job enriches after admission and the refresh --------------------------------


class FakeCatalogueSource:
    """TMDB for admission: the crawl lists one new film, and its bundle maps to `movie`."""

    def __init__(self, movie: CatalogueMovie, *, crawl_error: Exception | None = None) -> None:
        self._movie = movie
        self._crawl_error = crawl_error

    async def crawl(self, *, until_year: int) -> Crawl:
        if self._crawl_error is not None:
            raise self._crawl_error
        row = CrawledFilm(
            id=self._movie.id,
            title=self._movie.title,
            release_date=f"{until_year - 3}-06-15",
            vote_average=7.5,
            vote_count=300,
            popularity=40.0,
            genre_ids=[35],
            has_overview=True,
            has_poster=True,
            countries=["ES"],
        )
        return Crawl(films=[row], pages=1)

    async def film_details(self, movie_id: int, *, fetched_at: datetime) -> FilmDetails:
        return FilmDetails(movie=self._movie.model_copy(update={"year": RUN.year - 3}))


class NoCritics:
    async def critic_signals(self, movie_ids: Sequence[int]) -> dict[int, CriticSignals]:
        return {}


class FakeAvailability:
    """TMDB for the refresh: every film streams on Netflix in Spain, or the key is rejected."""

    def __init__(self, *, rejected: bool = False) -> None:
        self._rejected = rejected

    async def flat_rate_availability(self, movie_id: int) -> list[str] | None:
        if self._rejected:
            raise MovieSourceAuthError("made-up 401")
        return ["ES:8"]


def admit(
    source: FakeCatalogueSource, catalogue: InMemoryCatalogue, *, at: datetime = RUN
) -> AdmitFilms:
    return AdmitFilms(source, NoCritics(), catalogue, catalogue, clock=lambda: at)


def refresh(
    source: FakeAvailability, catalogue: InMemoryCatalogue, *, at: datetime = RUN
) -> RefreshAvailability:
    return RefreshAvailability(source, catalogue, catalogue, clock=lambda: at)


async def test_daily_job_admits_refreshes_then_enriches(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    newcomer = unprofiled(9901, popularity=40.0)
    catalogue = InMemoryCatalogue([current(film(9900, "Stored", similarity=0.9, streamable=[]))])
    profiler = FakeProfiler()

    async def enrich_step() -> EnrichmentRun:
        return await enrich(profiler, FakeEmbedder(), catalogue).run()

    code = await daily_job.run_daily(
        admit(FakeCatalogueSource(newcomer), catalogue),
        refresh(FakeAvailability(), catalogue),
        enrich_step,
    )
    out = capsys.readouterr().out

    assert code == 0
    # The film admitted in this execution is enriched in it too.
    assert profiler.calls == [9901]
    assert isinstance(catalogue.movie(9901), Movie)
    kinds = [run.kind for run in catalogue.runs]
    assert kinds.index(ADMISSION_KIND) < kinds.index(REFRESH_KIND) < kinds.index(ENRICHMENT_KIND)
    assert all(run.status == "completed" for run in catalogue.runs)
    assert ENRICHMENT_KIND in out and ADMISSION_KIND in out and REFRESH_KIND in out

    # Admission and the refresh fail: enrichment still runs; the job fails.
    later = RUN + timedelta(days=1)
    stored = InMemoryCatalogue([unprofiled(9902)])
    profiler = FakeProfiler()

    async def enrich_later() -> EnrichmentRun:
        return await enrich(profiler, FakeEmbedder(), stored, at=later).run()

    failing_crawl = FakeCatalogueSource(newcomer, crawl_error=MovieSourceAuthError("made-up 401"))
    code = await daily_job.run_daily(
        admit(failing_crawl, stored, at=later),
        refresh(FakeAvailability(rejected=True), stored, at=later),
        enrich_later,
    )
    assert code != 0
    statuses = {run.kind: run.status for run in stored.runs}
    assert (statuses[ADMISSION_KIND], statuses[REFRESH_KIND]) == ("failed", "failed")
    assert statuses[ENRICHMENT_KIND] == "completed"
    assert profiler.calls == [9902]

    # Without OPENAI_API_KEY: admission and the refresh run, enrichment fails, the job fails.
    capsys.readouterr()
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    monkeypatch.setenv("TMDB_API_KEY", "made-up-tmdb-key")
    keyless = Settings(_env_file=None)  # type: ignore[call-arg]
    assert keyless.openai_api_key is None
    no_key = InMemoryCatalogue([])

    async def enrich_without_key() -> EnrichmentRun:
        return await run_enrichment(keyless, no_key, no_key)

    code = await daily_job.run_daily(
        admit(FakeCatalogueSource(newcomer), no_key),
        refresh(FakeAvailability(), no_key),
        enrich_without_key,
    )
    captured = capsys.readouterr()
    assert code != 0
    statuses = {run.kind: run.status for run in no_key.runs}
    assert (statuses[ADMISSION_KIND], statuses[REFRESH_KIND]) == ("completed", "completed")
    assert ENRICHMENT_KIND not in statuses
    assert "OPENAI_API_KEY" in captured.err
    assert "made-up-tmdb-key" not in captured.out + captured.err


# --- 7. `uv run poe enrich` is safe to run by hand --------------------------------------------


def test_enrich_command_guards_and_options(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    def must_not_connect(*args: object, **kwargs: object) -> None:
        raise AssertionError("connected to the database")

    def must_not_build(*args: object, **kwargs: object) -> None:
        raise AssertionError("built the LLM client")

    monkeypatch.setattr(enrich_job, "connect", must_not_connect)
    monkeypatch.setattr(enrich_job, "create_openai_movie_profiler", must_not_build)
    monkeypatch.setattr(Settings, "model_config", {**Settings.model_config, "env_file": None})

    # A database that isn't on this machine, without --allow-remote: refused, URI not shown.
    monkeypatch.setenv("WATCH_TONIGHT_MONGODB_URI", REMOTE_URI)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-made-up-key")
    assert enrich_job.main([]) == 2
    captured = capsys.readouterr()
    assert "--allow-remote" in captured.err
    assert "s3cret-pass" not in captured.out + captured.err
    assert "sk-made-up-key" not in captured.out + captured.err

    # Without OPENAI_API_KEY: refused, naming the variable, before any write or LLM call.
    monkeypatch.setenv("WATCH_TONIGHT_MONGODB_URI", LOCAL_MONGODB_URI)
    monkeypatch.delenv("OPENAI_API_KEY")
    assert enrich_job.main([]) == 2
    assert "OPENAI_API_KEY" in capsys.readouterr().err
    monkeypatch.setenv("OPENAI_API_KEY", "  ")
    assert enrich_job.main(["--allow-remote"]) == 2

    # The options reach the run: the spending limit (default $0.10) and --limit.
    seen: list[EnrichOptions] = []

    async def fake_enrich(settings: Settings, options: EnrichOptions) -> int:
        seen.append(options)
        return 0

    monkeypatch.setattr(enrich_job, "enrich", fake_enrich)
    monkeypatch.setenv("OPENAI_API_KEY", "sk-made-up-key")
    assert enrich_job.main([]) == 0
    assert enrich_job.main(["--max-cost", "2.50", "--limit", "50", "--concurrency", "4"]) == 0
    assert seen == [
        EnrichOptions(max_cost_usd=0.10),
        EnrichOptions(max_cost_usd=2.50, limit=50, concurrency=4),
    ]
    for bad in (["--limit", "0"], ["--max-cost", "-1"], ["--concurrency", "0"]):
        with pytest.raises(SystemExit):
            enrich_job.parse_args(bad)

    # --limit N works on at most N films; the rest wait for the next run.
    catalogue = InMemoryCatalogue([unprofiled(9950 + i, popularity=20.0 - i) for i in range(10)])
    profiler = FakeProfiler()
    run = asyncio.run(enrich(profiler, FakeEmbedder(), catalogue, limit=3).run())
    assert profiler.calls == [9950, 9951, 9952]
    assert (run.counts.profiled, run.counts.left_for_next_run) == (3, 7)
