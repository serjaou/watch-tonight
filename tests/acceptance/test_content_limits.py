"""Acceptance tests for spec 31: content limits in the search.

Tests 1-6 run offline in `uv run poe check` ($0, no Docker/network).
Test 7 is marked `@pytest.mark.integration` (`uv run poe test-all` and CI, `mongodb-atlas-local`).
Test 8 is marked `@pytest.mark.live_llm` (`uv run poe test-live-llm`, spends < $0.005).
Test names match `docs/specs/31-content-limits.md`.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator, Sequence
from datetime import UTC, datetime
from typing import Any

import pytest
import pytest_asyncio
from evals.deterministic.checks import EvalCase, run_checks
from evals.extraction.runner import compute_prompt_sha256, load_report
from evals.extraction.schema import (
    ExpectedConstraints,
    GoldenCase,
    check_golden_coverage,
    load_golden_dataset,
)
from evals.extraction.scorer import ALL_SCORED_FIELDS, CaseExecution, score_cases
from pymongo import AsyncMongoClient
from scripts.eval_extraction import DEFAULT_BASELINE_PATH, DEFAULT_GOLDEN_PATH
from testcontainers.community.mongodb import MongoDBAtlasLocalContainer
from tests.acceptance.walking_skeleton_fixtures import (
    AVAILABLE_AT,
    BASE_REQUEST,
    QUERY_VECTOR,
    ApiClient,
    FixedEmbedder,
    ScriptedLanguageModel,
    make_intent,
    vector_with_similarity,
)

from watch_tonight.api.app import create_app
from watch_tonight.application.search_movies import SearchMovies
from watch_tonight.domain.intent import QueryIntent
from watch_tonight.domain.limits import AppliedLimits
from watch_tonight.domain.movie import Credits, Movie, Profile, profile_text
from watch_tonight.domain.output_checks import normalize_intent
from watch_tonight.domain.ports import CandidateQuery
from watch_tonight.domain.vocabulary import ContentFlag, Intensity
from watch_tonight.infra.llm import create_openai_language_model
from watch_tonight.infra.memory import InMemoryCatalogue
from watch_tonight.infra.mongodb import (
    ATLAS_LOCAL_IMAGE,
    Document,
    MongoCatalogue,
    connect,
    ensure_catalogue,
    wait_until_searchable,
)
from watch_tonight.infra.settings import Settings
from watch_tonight.infra.tmdb_mapping import movie_from_bundle

integration = pytest.mark.integration
live_llm = pytest.mark.live_llm
on_module_loop = pytest.mark.asyncio(loop_scope="module")


def _movie(
    movie_id: int,
    title: str,
    *,
    similarity: float = 0.90,
    genres: Sequence[str] = (),
    directors: Sequence[str] = (),
    cast: Sequence[str] = (),
    content_flags: Sequence[ContentFlag] = (),
    runtime: int = 100,
    year: int = 2018,
    us: str | None = "PG",
    intensity: Intensity = 2,
    streamable: Sequence[str] = ("ES:8",),
) -> Movie:
    return Movie(
        id=movie_id,
        title=title,
        year=year,
        runtime=runtime,
        original_language="en",
        collection_id=None,
        certification_us=us,
        certification_es=None,
        poster_path=f"/m-{movie_id}.jpg",
        streamable=list(streamable),
        availability_updated_at=AVAILABLE_AT,
        genres=list(genres),
        content_flags=list(content_flags),
        credits=Credits(directors=list(directors), cast=list(cast)),
        profile=Profile(
            tone=["light"],
            pacing="medium",
            intensity=intensity,
            viewing_effort="easy",
            ending_feel="warm_resolved",
            humor_style="warm_gentle",
            content_warnings=[],
            themes=["story"],
            summary=f"{title} is a fictional film for content-limit tests.",
        ),
        embedding=vector_with_similarity(similarity),
    )


def _search(movies: Sequence[Movie], intent: QueryIntent, text: str) -> tuple[int, dict[str, Any]]:
    catalogue = InMemoryCatalogue(movies)
    use_case = SearchMovies(ScriptedLanguageModel(intent), FixedEmbedder(), catalogue, catalogue)
    resp = ApiClient(create_app(use_case)).post("/search", {**BASE_REQUEST, "text": text})
    body: dict[str, Any] = resp.json()
    return resp.status_code, body


# --- Test 1 -------------------------------------------------------------------------


def test_required_genres_filter_and_preferred_genres_boost() -> None:
    movies = [
        _movie(1, "Horror Comedy Match", similarity=0.80, genres=["Horror", "Comedy"]),
        _movie(2, "Pure Horror", similarity=0.95, genres=["Horror"]),
        _movie(3, "Pure Comedy", similarity=0.94, genres=["Comedy"]),
        _movie(4, "High Drama", similarity=0.92, genres=["Drama"]),
        # 0.89 + 0.05 = 0.94 > 0.92
        _movie(5, "Boosted Action", similarity=0.89, genres=["Action"]),
    ]

    # (a) Required genres use AND: only Horror + Comedy survives.
    status, body = _search(
        movies, make_intent(genres_required=["Horror", "Comedy"]), "Only horror comedy"
    )
    assert status == 200
    assert [r["id"] for r in body["results"]] == [1]

    # (b) Preferred genres boost (+0.05) without dropping non-matching films.
    status, body = _search(movies, make_intent(genres_preferred=["Action"]), "An action movie")
    assert status == 200
    ids: list[int] = [r["id"] for r in body["results"]]
    assert len(ids) == 5  # non-Action films are NOT filtered out
    assert ids.index(5) < ids.index(4)  # 0.89 + 0.05 = 0.94 beats 0.92

    # (c) normalize_intent removes overlap from genres_preferred when in genres_required.
    normalized = normalize_intent(
        make_intent(
            genres_required=["Horror", "Horror"],
            genres_preferred=["Horror", "Comedy", "Comedy"],
        )
    )
    assert normalized.genres_required == ["Horror"]
    assert normalized.genres_preferred == ["Comedy"]


# --- Test 2 -------------------------------------------------------------------------


def test_directors_and_cast_match_normalized_with_co_star_priority() -> None:
    movies = [
        _movie(10, "Cuaron Film", similarity=0.88, directors=["Alfonso Cuarón"]),
        _movie(11, "Nolan Film", similarity=0.86, directors=["Christopher Nolan"]),
        _movie(12, "Other Director", similarity=0.99, directors=["Jane Campion"]),
        _movie(20, "Hanks Solo", similarity=0.97, cast=["Tom Hanks", "Other Actor"]),
        _movie(21, "Ryan Solo", similarity=0.96, cast=["Meg Ryan"]),
        _movie(22, "Hanks And Ryan Together", similarity=0.70, cast=["Tom Hanks", "Meg Ryan"]),
    ]

    # (a) Directors OR + case/accent insensitive.
    status, body = _search(
        movies,
        make_intent(directors=["alfonso cuaron", "Christopher Nolan"]),
        "Cuaron or Nolan",
    )
    assert status == 200
    assert [r["id"] for r in body["results"]] == [10, 11]

    # (b) Cast OR + co-star match ranked ahead of higher-similarity solo films.
    status, body = _search(
        movies, make_intent(cast=["tom hanks", "meg ryan"]), "Tom Hanks and Meg Ryan"
    )
    assert status == 200
    assert [r["id"] for r in body["results"]] == [22, 20, 21]


# --- Test 3 -------------------------------------------------------------------------


def test_content_flags_derive_from_keywords_and_filter_with_and() -> None:
    profile = _movie(1, "Template").profile

    def _bundle(movie_id: int, title: str, keywords: Sequence[str]) -> Movie:
        raw: dict[str, Any] = {
            "id": movie_id,
            "title": title,
            "original_language": "en",
            "release_date": "2020-05-01",
            "runtime": 100,
            "overview": "Fictional overview.",
            "poster_path": f"/b-{movie_id}.jpg",
            "genres": [{"name": "Drama"}],
            "keywords": {"keywords": [{"name": kw} for kw in keywords]},
            "credits": {"crew": [], "cast": []},
            "release_dates": {"results": []},
            "watch/providers": {"results": {"ES": {"flatrate": [{"provider_id": 8}]}}},
        }
        return movie_from_bundle(
            raw,
            profile=profile,
            embedding=vector_with_similarity(0.9),
            refreshed_at=datetime(2026, 12, 27, tzinfo=UTC),
            embedding_model="test",
        )

    m_true = _bundle(101, "Bio Film", ["biography"])
    m_sports = _bundle(102, "Boxing Film", ["boxing"])
    m_time = _bundle(103, "Time Film", ["time travel"])
    m_court = _bundle(104, "Court Film", ["courtroom drama"])
    m_xmas_only = _bundle(105, "Christmas Only", ["christmas eve"])
    m_xmas_heist = _bundle(106, "Christmas Heist", ["christmas", "bank heist"])

    assert "based_on_true_story" in m_true.content_flags
    assert "sports" in m_sports.content_flags
    assert "time_travel" in m_time.content_flags
    assert "courtroom" in m_court.content_flags
    assert "christmas" in m_xmas_only.content_flags
    assert set(m_xmas_heist.content_flags) == {"christmas", "heist"}

    status, body = _search(
        [m_true, m_sports, m_time, m_court, m_xmas_only, m_xmas_heist],
        make_intent(content_flags=["christmas", "heist"]),
        "A Christmas heist movie",
    )
    assert status == 200
    assert [r["id"] for r in body["results"]] == [106]


# --- Test 4 -------------------------------------------------------------------------


def test_deterministic_eval_enforces_new_content_hard_limits() -> None:
    film = _movie(
        301,
        "Single Genre Film",
        genres=["Horror"],
        directors=["Alfonso Cuarón"],
        cast=["Tom Hanks"],
        content_flags=["heist"],
    )
    response_body: dict[str, Any] = {
        "state": "partial",
        "results": [
            {
                "id": 301,
                "title": "Single Genre Film",
                "year": 2018,
                "runtime": 100,
                "poster_url": "https://image.tmdb.org/t/p/w342/m-301.jpg",
                "services": [{"id": 8, "name": "Netflix"}],
                "pitch": "A tense fictional film.",
                "tmdb_url": "https://www.themoviedb.org/movie/301",
                "availability_updated_at": AVAILABLE_AT.isoformat(),
            }
        ],
        "availability_updated_at": AVAILABLE_AT.isoformat(),
        "notes": [{"code": "partial", "message": "Fewer than 5."}],
        "attribution": {
            "tmdb": (
                "This product uses TMDB and the TMDB APIs but is not endorsed, certified, "
                "or otherwise approved by TMDB."
            ),
            "availability": "Streaming availability by JustWatch",
        },
        "trace": {
            "timings_ms": {"understand": 1.0},
            "tokens": {"input": 10, "output": 5},
            "cost_usd": 0.0,
            "retries": {"understand": 0},
        },
    }

    bad_cases = [
        ("missing_required_genre", make_intent(genres_required=["Horror", "Comedy"])),
        ("wrong_director", make_intent(directors=["Christopher Nolan"])),
        ("wrong_cast", make_intent(cast=["Meryl Streep"])),
        ("missing_content_flag", make_intent(content_flags=["heist", "christmas"])),
    ]
    for name, bad_intent in bad_cases:
        eval_case = EvalCase(name, BASE_REQUEST, 200, response_body, {301: film}, bad_intent)
        checks = run_checks(eval_case)
        assert checks["limits_as_applied"], f"expected violation for {name}"

    # Preferred genre mismatch is NOT a hard-limit violation; accent-stripped director passes.
    ok_intent = make_intent(
        genres_required=["Horror"],
        genres_preferred=["Action"],
        directors=["alfonso cuaron"],
        cast=["tom hanks"],
        content_flags=["heist"],
    )
    ok_checks = run_checks(EvalCase("ok", BASE_REQUEST, 200, response_body, {301: film}, ok_intent))
    assert all(not v for v in ok_checks.values()), ok_checks


# --- Test 5 -------------------------------------------------------------------------


def test_vector_text_remains_profile_only() -> None:
    m1 = _movie(
        401,
        "Film A",
        genres=["Action", "Science Fiction"],
        directors=["Christopher Nolan"],
        cast=["Cillian Murphy"],
        content_flags=["time_travel", "heist"],
    )
    m2 = _movie(
        402,
        "Film B",
        genres=["Romance", "Comedy"],
        directors=["Nora Ephron"],
        cast=["Meg Ryan", "Tom Hanks"],
        content_flags=["christmas"],
    ).model_copy(update={"profile": m1.profile})
    assert m1.profile == m2.profile
    assert profile_text(m1.profile) == profile_text(m2.profile)


# --- Test 6 -------------------------------------------------------------------------


def test_extraction_eval_covers_and_scores_content_limits() -> None:
    dataset = load_golden_dataset(DEFAULT_GOLDEN_PATH)
    assert check_golden_coverage(dataset) == []

    baseline = load_report(DEFAULT_BASELINE_PATH)
    assert baseline.total_cases == len(dataset.cases)
    assert set(baseline.fields.keys()) == set(ALL_SCORED_FIELDS)

    # Verify scorer grades all 5 new fields including accent-insensitive person matching.
    case = GoldenCase(
        id="content-score-check",
        language="en",
        tags=["content"],
        text="Only horror comedy by Alfonso Cuarón with Meryl Streep, heist and action vibe",
        expected=ExpectedConstraints(
            genres_required=["Horror", "Comedy"],
            genres_preferred=["Action"],
            directors=["Alfonso Cuarón"],
            cast=["Meryl Streep"],
            content_flags=["heist"],
        ),
    )
    report = score_cases(
        [case],
        [
            CaseExecution(
                case_id="content-score-check",
                intent=make_intent(
                    genres_required=["Comedy", "Horror"],
                    genres_preferred=["Action"],
                    directors=["alfonso cuaron"],  # accent-stripped matches
                    cast=["Meryl Streep"],
                    content_flags=["heist"],
                ),
            )
        ],
        model_name="gpt-6-luna",
        prompt_sha256=compute_prompt_sha256("test"),
        run_at_utc="2026-12-27T00:00:00+00:00",
    )
    assert report.hard_limits_exact_rate == 1.0
    assert report.all_fields_exact_rate == 1.0
    for field_name in ("genres_required", "genres_preferred", "directors", "cast", "content_flags"):
        assert report.fields[field_name].f1 == 1.0


# --- Test 7 (integration: mongodb-atlas-local) --------------------------------------


@pytest.fixture(scope="module")
def _atlas_uri() -> Iterator[str]:
    with MongoDBAtlasLocalContainer(ATLAS_LOCAL_IMAGE) as container:
        yield container.get_connection_url()


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def _atlas_catalogue(_atlas_uri: str) -> AsyncIterator[MongoCatalogue]:
    client: AsyncMongoClient[Document] = connect(_atlas_uri)
    try:
        db = client["watch_tonight_content_limits_test"]
        await ensure_catalogue(db)
        catalogue = MongoCatalogue(db)
        movies = [
            _movie(
                501,
                "Christmas Horror Comedy Heist",
                similarity=0.95,
                genres=["Horror", "Comedy"],
                directors=["Alfonso Cuarón"],
                cast=["Tom Hanks", "Meg Ryan"],
                content_flags=["christmas", "heist"],
                runtime=95,
                us="PG",
            ),
            _movie(
                502,
                "Nolan Action Solo Hanks",
                similarity=0.92,
                genres=["Action", "Horror"],
                directors=["Christopher Nolan"],
                cast=["Tom Hanks"],
                content_flags=["heist"],
                runtime=100,
                us="PG",
            ),
            _movie(
                503,
                "Excluded By Runtime",
                similarity=0.99,
                genres=["Horror", "Comedy"],
                directors=["Alfonso Cuarón"],
                cast=["Meg Ryan"],
                content_flags=["christmas", "heist"],
                runtime=140,
                us="PG",
            ),
            _movie(
                504,
                "Excluded By Audience",
                similarity=0.98,
                genres=["Horror", "Comedy"],
                directors=["Alfonso Cuarón"],
                cast=["Tom Hanks"],
                content_flags=["christmas", "heist"],
                runtime=90,
                us="R",
            ),
            # Distractors passing runtime<=110 and audience="kids" to isolate each new filter:
            _movie(
                505,
                "Missing Second Required Genre And Other People",
                similarity=0.97,
                genres=["Horror"],  # lacks Comedy (isolates genres_required AND + people OR)
                directors=["Jane Campion"],
                cast=["Cate Blanchett"],
                content_flags=["christmas", "heist"],
                runtime=95,
                us="PG",
            ),
            _movie(
                506,
                "Missing Second Content Flag And Other People",
                similarity=0.96,
                genres=["Horror", "Comedy"],
                directors=["Jane Campion"],
                cast=["Cate Blanchett"],
                content_flags=["heist"],  # lacks christmas (isolates content_flags AND)
                runtime=95,
                us="PG",
            ),
            _movie(
                507,
                "Matching Film Excluded By ID",
                similarity=0.99,
                genres=["Horror", "Comedy"],
                directors=["Alfonso Cuarón"],
                cast=["Tom Hanks", "Meg Ryan"],
                content_flags=["christmas", "heist"],
                runtime=95,
                us="PG",
            ),
        ]
        await catalogue.upsert_many(movies)
        await wait_until_searchable(db)
        yield catalogue
    finally:
        await client.close()


@integration
@on_module_loop
async def test_atlas_prefilters_combine_content_and_v1_limits(
    _atlas_catalogue: MongoCatalogue,
) -> None:
    # (a) genres_required (AND) + content_flags (AND) + runtime + exclude_ids + audience.
    # 505 lacks Comedy, 506 lacks christmas, 507 is excluded, 503 fails runtime, 504 fails kids.
    res_a = await _atlas_catalogue.search(
        CandidateQuery(
            vector=QUERY_VECTOR,
            streamable_any=["ES:8"],
            exclude_ids=[507],
            limits=AppliedLimits(
                max_runtime=110,
                audience="kids",
                genres_required=frozenset({"Horror", "Comedy"}),
                content_flags=frozenset({"christmas", "heist"}),
            ),
            limit=20,
        )
    )
    assert [c.movie.id for c in res_a] == [501]

    # (b) directors (OR, case/accent insensitive) + audience + runtime; 505/506 have other director.
    res_b = await _atlas_catalogue.search(
        CandidateQuery(
            vector=QUERY_VECTOR,
            streamable_any=["ES:8"],
            exclude_ids=[],
            limits=AppliedLimits(
                max_runtime=110,
                audience="kids",
                directors=frozenset({"alfonso cuaron", "christopher nolan"}),
            ),
            limit=20,
        )
    )
    assert {c.movie.id for c in res_b} == {501, 502, 507}

    # (c) cast (OR across 2 actors) + exclude_ids; 505/506 have other cast.
    res_c = await _atlas_catalogue.search(
        CandidateQuery(
            vector=QUERY_VECTOR,
            streamable_any=["ES:8"],
            exclude_ids=[502, 507],
            limits=AppliedLimits(
                max_runtime=150,
                audience="kids",
                cast=frozenset({"tom hanks", "meg ryan"}),
            ),
            limit=20,
        )
    )
    assert {c.movie.id for c in res_c} == {501, 503}


# --- Test 8 (live_llm) --------------------------------------------------------------


@live_llm
async def test_live_gpt_6_luna_extracts_content_limits_and_non_empty_description() -> None:
    llm = create_openai_language_model(Settings())
    try:
        only_horror = await llm.understand("only horror, nothing else")
        action = await llm.understand("an action movie")
        streep = await llm.understand("a movie with Meryl Streep")
        heist_true = await llm.understand("a heist movie based on a true story")
    finally:
        await llm.aclose()

    assert "Horror" in only_horror.intent.genres_required
    assert "Action" in action.intent.genres_preferred
    assert action.intent.genres_required == []
    assert any("meryl streep" in c.casefold() for c in streep.intent.cast)
    assert streep.intent.semantic_description.strip() != ""
    assert streep.usage.retries == 0
    assert {"heist", "based_on_true_story"}.issubset(heist_true.intent.content_flags)
