"""Unit tests for the step-2 and step-6 checks (domain/output_checks.py)."""

from tests.unit.builders import intent as make_intent

from watch_tonight.domain.output_checks import (
    Pick,
    check_intent,
    check_picks,
    normalize_intent,
)


def picks(*ids: int, pitch: str = "A warm, gentle film.") -> list[Pick]:
    return [Pick(movie_id=i, pitch=pitch) for i in ids]


def test_normalize_intent_truncates_and_deduplicates_cosmetic_fields() -> None:
    raw = make_intent(
        tone=["light", "funny", "light", "cozy", "romantic"],
        themes=[" Love ", "friendship", "love", " ", "family", "summer", "music", "travel"],
        avoid=["violence", "violence", "gore"],
        original_languages=["en", "en", "es"],
        semantic_description="  A warm comedy.  ",
        unmapped_constraints=[" no spiders ", "No Spiders", "", "set in Rome"],
    )

    cleaned = normalize_intent(raw)

    assert cleaned.tone == ["light", "funny", "cozy"]
    assert cleaned.themes == ["Love", "friendship", "family", "summer", "music"]
    assert cleaned.avoid == ["violence", "gore"]
    assert cleaned.original_languages == ["en", "es"]
    assert cleaned.semantic_description == "A warm comedy."
    assert cleaned.unmapped_constraints == ["no spiders", "set in Rome"]


def test_check_intent_rejects_blank_semantic_description() -> None:
    assert check_intent(make_intent(semantic_description="A light film.")) == []
    errors = check_intent(make_intent(semantic_description="   "))
    assert len(errors) == 1
    assert "semantic_description" in errors[0]


def test_valid_picks_have_no_errors() -> None:
    assert check_picks(picks(1, 2, 3, 4, 5), [1, 2, 3, 4, 5, 6]) == []
    assert check_picks(picks(2), [2]) == []  # fewer candidates: pick them all
    assert check_picks([], []) == []


def test_each_problem_is_reported_for_the_model_to_fix() -> None:
    errors = check_picks(
        [*picks(1, 2, 9), Pick(movie_id=1, pitch=" "), Pick(movie_id=3, pitch="x" * 351)],
        [1, 2, 3, 4, 5],
    )
    assert errors == [
        "Movie 9 is not one of the candidates.",
        "Movie 1 is picked more than once.",
        "The pitch for movie 1 is empty.",
        "The pitch for movie 3 has 351 characters; the limit is 350.",
    ]


def test_wrong_count_is_reported() -> None:
    assert check_picks(picks(1, 2), [1, 2, 3]) == ["Pick exactly 3 movies; you picked 2."]


def test_a_pitch_of_exactly_350_characters_is_valid() -> None:
    assert check_picks(picks(1, pitch="x" * 350), [1]) == []
