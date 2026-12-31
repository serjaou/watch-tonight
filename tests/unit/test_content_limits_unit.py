"""Unit tests for feat-031 content limits: normalization, flags, ranking, Mongo docs, schema."""

from __future__ import annotations

import pytest
from evals.extraction.schema import (
    ExpectedConstraints,
    GoldenCase,
    GoldenDataset,
    check_golden_coverage,
)
from evals.extraction.scorer import CaseExecution, score_cases
from pydantic import ValidationError
from tests.unit.builders import intent as make_intent
from tests.unit.builders import movie as make_movie

from watch_tonight.domain.content import derive_content_flags, normalize_person_name
from watch_tonight.domain.limits import AppliedLimits, check_and_rank, merge_limits
from watch_tonight.domain.movie import Candidate, Credits
from watch_tonight.domain.output_checks import normalize_intent
from watch_tonight.domain.search import SearchRequest
from watch_tonight.infra.llm import format_pick_and_pitch_prompt
from watch_tonight.infra.mongodb import document_to_movie, movie_to_document


def test_normalize_person_name_strips_accents_case_and_extra_spaces() -> None:
    assert normalize_person_name("  Alfonso   Cuarón ") == "alfonso cuaron"
    assert normalize_person_name("Zoë Kravitz") == "zoe kravitz"
    assert normalize_person_name("   ") == ""


def test_derive_content_flags_covers_all_six_rules_and_ignores_unrelated() -> None:
    assert derive_content_flags(["unrelated", "noir"]) == []
    assert derive_content_flags(["Based on True Story"]) == ["based_on_true_story"]
    assert derive_content_flags(["biography"]) == ["based_on_true_story"]
    assert derive_content_flags(["Christmas Eve", "bank heist"]) == ["christmas", "heist"]
    assert derive_content_flags(["courtroom drama", "time travel"]) == ["courtroom", "time_travel"]
    assert derive_content_flags(["underdog"]) == ["sports"]
    assert derive_content_flags(["college sports"]) == ["sports"]


def test_normalize_intent_deduplicates_people_by_normalized_name_and_strips_genre_overlap() -> None:
    raw = make_intent(
        genres_required=["Thriller", "Thriller"],
        genres_preferred=["Thriller", "Drama", "Drama"],
        directors=["Alfonso Cuarón", "alfonso cuaron", "  "],
        cast=["  Tom  Hanks ", "TOM HANKS"],
        content_flags=["heist", "heist"],
    )
    cleaned = normalize_intent(raw)
    assert cleaned.genres_required == ["Thriller"]
    assert cleaned.genres_preferred == ["Drama"]
    assert cleaned.directors == ["Alfonso Cuarón"]
    assert cleaned.cast == ["Tom Hanks"]
    assert cleaned.content_flags == ["heist"]


def test_merge_limits_normalizes_people_and_excludes_required_genres_from_preferred() -> None:
    req = SearchRequest(text="test", country="ES", providers=[8])
    limits = merge_limits(
        req,
        make_intent(
            genres_required=["Action"],
            genres_preferred=["Action", "Comedy"],
            directors=["Alfonso Cuarón"],
            cast=["Penélope Cruz"],
            content_flags=["heist"],
        ),
    )
    assert limits.genres_required == frozenset({"Action"})
    assert limits.genres_preferred == frozenset({"Comedy"})
    assert limits.directors == frozenset({"alfonso cuaron"})
    assert limits.cast == frozenset({"penelope cruz"})
    assert limits.content_flags == frozenset({"heist"})


def test_check_and_rank_applies_preferred_genre_boost_multiplicatively() -> None:
    m_none = make_movie(1).model_copy(update={"genres": ["Drama"]})
    m_one = make_movie(2).model_copy(update={"genres": ["Action"]})
    m_two = make_movie(3).model_copy(update={"genres": ["Action", "Comedy"]})
    candidates = [
        Candidate(movie=m_none, score=0.90),  # 0.90
        Candidate(movie=m_one, score=0.87),  # 0.87 + 0.05 = 0.92
        Candidate(movie=m_two, score=0.84),  # 0.84 + 0.10 = 0.94
    ]
    ranked = check_and_rank(
        candidates,
        streamable_keys=["ES:8"],
        exclude_ids=set(),
        limits=AppliedLimits(genres_preferred=frozenset({"Action", "Comedy"})),
        intent=make_intent(),
        current_year=2026,
        keep=5,
    )
    assert [c.movie.id for c in ranked] == [3, 2, 1]


def test_movie_to_document_writes_normalized_arrays_and_roundtrips_cleanly() -> None:
    m = make_movie(7).model_copy(
        update={
            "genres": ["Drama"],
            "content_flags": ["heist"],
            "credits": Credits(
                directors=["Alfonso Cuarón", "alfonso cuaron"],
                cast=["Penélope Cruz", "Javier Bardem"],
            ),
        }
    )
    doc = movie_to_document(m)
    assert doc["directors_normalized"] == ["alfonso cuaron"]
    assert doc["cast_normalized"] == ["penelope cruz", "javier bardem"]
    assert doc["content_flags"] == ["heist"]
    assert document_to_movie(doc) == m


def test_pick_and_pitch_prompt_includes_directors_and_cast() -> None:
    m = make_movie(9).model_copy(
        update={
            "credits": Credits(directors=["Christopher Nolan"], cast=["Cillian Murphy"]),
        }
    )
    prompt = format_pick_and_pitch_prompt(make_intent(), [Candidate(movie=m, score=0.9)])
    assert "Directors: Christopher Nolan" in prompt
    assert "Cast: Cillian Murphy" in prompt


def test_extraction_schema_rejects_genre_overlap_and_duplicate_normalized_people() -> None:
    with pytest.raises(ValidationError, match="both required and preferred"):
        ExpectedConstraints(genres_required=["Horror"], genres_preferred=["Horror"])

    with pytest.raises(ValidationError, match="directors"):
        ExpectedConstraints(directors=["Alfonso Cuarón", "alfonso cuaron"])

    with pytest.raises(ValidationError, match="cast"):
        ExpectedConstraints(cast=["Tom Hanks", "tom hanks"])


def test_scorer_grades_content_mismatches_and_soft_vs_hard_separation() -> None:
    cases = [
        # Unconstrained hard limits, expected preferred genre Action; model adds extra Drama FP.
        # Stays hard_limits_exact=True and unconstrained_zero_fp=True, with all_fields_exact=False.
        GoldenCase(
            id="soft-pref-mismatch",
            language="en",
            tags=["content"],
            text="An action movie",
            expected=ExpectedConstraints(genres_preferred=["Action"]),
        ),
        # Unconstrained hard limits, but model hallucinates required genre -> breaks hard + zero-FP.
        GoldenCase(
            id="hard-req-fp",
            language="en",
            tags=["content"],
            text="Anything light",
            expected=ExpectedConstraints(),
        ),
        # Partial director/cast/content_flags match + accent normalization + extra FP/FN.
        GoldenCase(
            id="people-and-flags-partial",
            language="en",
            tags=["content"],
            text="Cuaron or Nolan, Hanks and Ryan, christmas heist",
            expected=ExpectedConstraints(
                directors=["Alfonso Cuarón", "Christopher Nolan"],
                cast=["Tom Hanks", "Meg Ryan"],
                content_flags=["christmas", "heist"],
            ),
        ),
    ]
    report = score_cases(
        cases,
        [
            CaseExecution(
                case_id="soft-pref-mismatch",
                intent=make_intent(genres_preferred=["Action", "Drama"]),
            ),
            CaseExecution(
                case_id="hard-req-fp",
                intent=make_intent(genres_required=["Comedy"]),
            ),
            CaseExecution(
                case_id="people-and-flags-partial",
                intent=make_intent(
                    directors=["alfonso cuaron", "Denis Villeneuve"],  # 1 TP, 1 FP, 1 FN
                    cast=["tom hanks"],  # 1 TP, 0 FP, 1 FN
                    content_flags=["heist", "sports"],  # 1 TP, 1 FP, 1 FN
                ),
            ),
        ],
        model_name="gpt-6-luna",
        prompt_sha256="a" * 64,
        run_at_utc="2026-12-28T00:00:00+00:00",
    )

    by_id = {c.id: c for c in report.cases}
    assert by_id["soft-pref-mismatch"].hard_limits_exact is True
    assert by_id["soft-pref-mismatch"].all_fields_exact is False
    assert by_id["hard-req-fp"].hard_limits_exact is False
    assert by_id["people-and-flags-partial"].hard_limits_exact is False

    # 1 of 3 hard exact; 0 of 3 all exact; 1 of 2 unconstrained hard-limit cases clean.
    assert report.hard_limits_exact_rate == pytest.approx(1 / 3, abs=1e-6)
    assert report.all_fields_exact_rate == 0.0
    assert report.unconstrained_cases == 2
    assert report.unconstrained_zero_fp_rate == 0.5

    assert (
        report.fields["genres_preferred"].tp,
        report.fields["genres_preferred"].fp,
        report.fields["genres_preferred"].fn,
    ) == (1, 1, 0)
    assert (
        report.fields["genres_required"].tp,
        report.fields["genres_required"].fp,
        report.fields["genres_required"].fn,
    ) == (0, 1, 0)
    assert (
        report.fields["directors"].tp,
        report.fields["directors"].fp,
        report.fields["directors"].fn,
    ) == (1, 1, 1)
    assert (
        report.fields["cast"].tp,
        report.fields["cast"].fp,
        report.fields["cast"].fn,
    ) == (1, 0, 1)
    assert (
        report.fields["content_flags"].tp,
        report.fields["content_flags"].fp,
        report.fields["content_flags"].fn,
    ) == (1, 1, 1)


def test_coverage_check_reports_missing_content_fields() -> None:
    small = GoldenDataset(
        cases=[
            GoldenCase(
                id="plain",
                language="en",
                tags=["unit"],
                text="Something light",
                expected=ExpectedConstraints(),
            )
        ]
    )
    violations = check_golden_coverage(small)
    for field_name in ("genres_required", "genres_preferred", "directors", "cast", "content_flags"):
        assert any(field_name in v for v in violations), f"missing violation for {field_name}"
