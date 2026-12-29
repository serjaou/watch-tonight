"""TMDB answers as domain types (architecture §5). No network: the caller fetches.

A bundle is `/movie/{id}?append_to_response=release_dates,watch/providers,keywords,credits`:
admission stores it as a `CatalogueMovie` (feat-035), and the seed adds a profile and a
vector to make a `Movie`. A `/discover/movie` row becomes a `CrawledFilm`.
"""

from collections.abc import Mapping
from datetime import datetime
from typing import Any, Final

from watch_tonight.domain.admission import (
    CAST_IDS_SIZE,
    CrawledFilm,
    FilmDetails,
    weighted_rating,
)
from watch_tonight.domain.content import derive_content_flags
from watch_tonight.domain.movie import CatalogueMovie, Credits, Movie, Profile
from watch_tonight.domain.profiling import ProfileInput, canonical_profile_input

LAUNCH_COUNTRIES: Final[tuple[str, ...]] = ("ES", "US", "BO")
CAST_SIZE: Final[int] = 5
BUNDLE_PARTS: Final[str] = "release_dates,watch/providers,keywords,credits"

Bundle = Mapping[str, Any]


def first_certification(bundle: Bundle, country: str) -> str | None:
    """The first non-empty, non-`NR` rating for a country (architecture Q16), or None."""
    for result in bundle.get("release_dates", {}).get("results", []):
        if result.get("iso_3166_1") != country:
            continue
        for release in result.get("release_dates", []):
            rating = str(release.get("certification") or "").strip()
            if rating and rating != "NR":
                return rating
    return None


def flat_rate_keys(bundle: Bundle) -> list[str]:
    """`"country:provider"` for flat-rate offers only, in the launch countries (P1)."""
    return flat_rate_keys_from_results(bundle.get("watch/providers", {}).get("results", {}))


def flat_rate_keys_from_results(by_country: Mapping[str, Any]) -> list[str]:
    """The same from the `results` of `/movie/{id}/watch/providers`, which has the bundle's
    shape: offers per country, split by type (`flatrate`, `rent`, `buy`, `free`, `ads`).
    Only `flatrate` counts (P1); other countries are ignored (spike 08 Q4)."""
    keys: list[str] = []
    for country in LAUNCH_COUNTRIES:
        offers: Mapping[str, Any] = by_country.get(country) or {}
        flat_rate: list[Mapping[str, Any]] = offers.get("flatrate") or []
        keys += [f"{country}:{offer['provider_id']}" for offer in flat_rate]
    return list(dict.fromkeys(keys))


def admission_problems(bundle: Bundle) -> list[str]:
    """The admission data checks (architecture §4) this bundle fails."""
    problems: list[str] = []
    if len(str(bundle.get("release_date") or "")) < 4:
        problems.append("no release year")
    if not bundle.get("overview"):
        problems.append("no overview")
    if not bundle.get("poster_path"):
        problems.append("no poster")
    if not (bundle.get("runtime") or 0) > 0:
        problems.append("runtime is 0 or missing")
    if not bundle.get("genres"):
        problems.append("no genre")
    return problems


def profile_input_from_bundle(bundle: Bundle) -> ProfileInput:
    """Build a canonical `ProfileInput` from a TMDB movie bundle (no reviews, Q15)."""
    credits: Mapping[str, Any] = bundle.get("credits", {})
    cast = sorted(credits.get("cast", []), key=lambda person: person.get("order", 0))
    keywords = [str(k["name"]) for k in bundle.get("keywords", {}).get("keywords", [])]
    release_date = str(bundle.get("release_date") or "")
    year = int(release_date[:4]) if len(release_date) >= 4 and release_date[:4].isdigit() else 0
    return canonical_profile_input(
        ProfileInput(
            tmdb_id=int(bundle["id"]),
            title=str(bundle.get("title") or ""),
            year=year,
            runtime=int(bundle.get("runtime") or 0),
            original_language=str(bundle.get("original_language") or ""),
            genres=[str(g["name"]) for g in bundle.get("genres", [])],
            tagline=bundle.get("tagline") or None,
            overview=str(bundle.get("overview") or ""),
            keywords=keywords,
            directors=[
                str(c["name"]) for c in credits.get("crew", []) if c.get("job") == "Director"
            ],
            cast=[str(c["name"]) for c in cast[:CAST_SIZE]],
            certification_us=first_certification(bundle, "US"),
            certification_es=first_certification(bundle, "ES"),
        )
    )


def billed_cast(bundle: Bundle) -> list[Mapping[str, Any]]:
    """The cast in billing order (TMDB's credit `order`)."""
    credits: Mapping[str, Any] = bundle.get("credits", {})
    return sorted(credits.get("cast", []), key=lambda person: person.get("order", 0))


def top_cast_ids(bundle: Bundle) -> list[int]:
    """The TMDB person ids of the 5 top-billed actors, each once (an actor can play two
    roles). Star power counts people by id, never by name (feat-035)."""
    ids = [int(person["id"]) for person in billed_cast(bundle) if person.get("id") is not None]
    return list(dict.fromkeys(ids))[:CAST_IDS_SIZE]


def quality_score(bundle: Bundle) -> float | None:
    """The weighted rating (WR) from the bundle's votes, or `None` when it has none."""
    average, count = bundle.get("vote_average"), bundle.get("vote_count")
    if average is None or count is None:
        return None
    return round(weighted_rating(float(average), int(count)), 4)


def catalogue_movie_from_bundle(bundle: Bundle, *, fetched_at: datetime) -> CatalogueMovie:
    """The film as admission stores it, without a profile (feat-035). Raises `ValueError`
    when the bundle fails an admission data check.

    `unstreamable_since` is the fetch time when the film streams nowhere. That is right
    for a first insert; a daily refresh (feat-020) must keep the earliest date, or eviction
    by age (Q17) never triggers.
    """
    problems = admission_problems(bundle)
    if problems:
        raise ValueError(f"TMDB movie {bundle.get('id')}: {', '.join(problems)}")
    credits: Mapping[str, Any] = bundle.get("credits", {})
    cast = billed_cast(bundle)
    collection: Mapping[str, Any] = bundle.get("belongs_to_collection") or {}
    streamable = flat_rate_keys(bundle)
    keywords = [
        str(k["name"])
        for k in bundle.get("keywords", {}).get("keywords", [])
        if not str(k["name"]).endswith("stinger")  # credit-scene tags, not content
    ]
    return CatalogueMovie(
        id=int(bundle["id"]),
        title=str(bundle["title"]),
        original_title=bundle.get("original_title"),
        original_language=str(bundle["original_language"]),
        year=int(str(bundle["release_date"])[:4]),
        runtime=int(bundle["runtime"]),
        genres=[str(g["name"]) for g in bundle.get("genres", [])],
        keywords=keywords,
        content_flags=derive_content_flags(keywords),
        overview=bundle.get("overview"),
        tagline=bundle.get("tagline") or None,
        credits=Credits(
            directors=[
                str(c["name"]) for c in credits.get("crew", []) if c.get("job") == "Director"
            ],
            cast=[str(c["name"]) for c in cast[:CAST_SIZE]],
        ),
        cast_ids=top_cast_ids(bundle),
        collection_id=collection.get("id"),
        certification_us=first_certification(bundle, "US"),
        certification_es=first_certification(bundle, "ES"),
        poster_path=str(bundle["poster_path"]),
        tmdb_vote_average=bundle.get("vote_average"),
        tmdb_vote_count=bundle.get("vote_count"),
        tmdb_popularity=bundle.get("popularity"),
        quality_score=quality_score(bundle),
        streamable=streamable,
        availability_updated_at=fetched_at,
        unstreamable_since=None if streamable else fetched_at,  # Q17
        metadata_fetched_at=fetched_at,
    )


def film_details_from_bundle(bundle: Bundle, *, fetched_at: datetime) -> FilmDetails:
    """The bundle as admission's `FilmDetails`: the film, or the data checks it fails."""
    problems = admission_problems(bundle)
    if problems:
        return FilmDetails(movie=None, problems=problems)
    return FilmDetails(movie=catalogue_movie_from_bundle(bundle, fetched_at=fetched_at))


def movie_from_bundle(
    bundle: Bundle,
    *,
    profile: Profile,
    embedding: list[float],
    refreshed_at: datetime,
    embedding_model: str,
    prompt_version: str | None = None,
    model: str | None = None,
) -> Movie:
    """A searchable film: the bundle with a profile and a vector (the seed). Raises
    `ValueError` when the bundle fails an admission data check."""
    stored = catalogue_movie_from_bundle(bundle, fetched_at=refreshed_at)
    return Movie(
        **dict(stored),  # the fields as they are (no dump, so nested models stay models)
        profile=profile,
        embedding=embedding,
        embedding_model=embedding_model,
        prompt_version=prompt_version,
        model=model,
        updated_at=refreshed_at,
    )


def crawled_film_from_row(row: Mapping[str, Any], country: str) -> CrawledFilm | None:
    """One `/discover/movie` result, or `None` for an adult or softcore row (spike 16)."""
    if row.get("adult") or row.get("softcore"):
        return None
    genre_ids: list[Any] = row.get("genre_ids") or []
    return CrawledFilm(
        id=int(row["id"]),
        title=str(row.get("title") or ""),
        release_date=str(row.get("release_date") or ""),
        vote_average=float(row.get("vote_average") or 0.0),
        vote_count=int(row.get("vote_count") or 0),
        popularity=float(row.get("popularity") or 0.0),
        genre_ids=[int(g) for g in genre_ids],
        has_overview=bool(str(row.get("overview") or "").strip()),
        has_poster=bool(row.get("poster_path")),
        countries=[country],
    )
