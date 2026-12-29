"""A stored movie and its emotional profile (architecture §5).

`CatalogueMovie` is what admission stores (feat-035); `Movie` adds the profile and vector.
"""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from watch_tonight.domain.vocabulary import (
    ContentFlag,
    ContentWarning,
    EndingFeel,
    HumorStyle,
    Intensity,
    Pacing,
    Tone,
    ViewingEffort,
)


def _empty_content_flags() -> list[ContentFlag]:
    return []


class Profile(BaseModel):
    """How the movie feels to watch; written offline by the LLM from TMDB data."""

    model_config = ConfigDict(frozen=True)

    tone: list[Tone]
    pacing: Pacing
    intensity: Intensity
    viewing_effort: ViewingEffort
    ending_feel: EndingFeel
    humor_style: HumorStyle
    content_warnings: list[ContentWarning]
    themes: list[str]
    summary: str


def profile_text(profile: Profile) -> str:
    """The text a film's vector is built from: ADR 0007's `template(profile)`.

    Spike 16 measured retrieval with exactly this format (`template` in
    `spikes/16-recommendation/schemas_v1.py`): underscores become spaces, `Humor` is left
    out when it is `none`, empty parts are dropped. Changing it means re-embedding every film.
    """
    humor = profile.humor_style.replace("_", " ") if profile.humor_style != "none" else ""
    parts = [
        ("Tone", ", ".join(profile.tone)),
        ("Pacing", profile.pacing),
        ("Effort", profile.viewing_effort.replace("_", " ")),
        ("Ending", profile.ending_feel.replace("_", " ")),
        ("Humor", humor),
        ("Themes", ", ".join(profile.themes)),
        ("Summary", profile.summary),
    ]
    return " | ".join(f"{name}: {value}" for name, value in parts if value)


class Credits(BaseModel):
    model_config = ConfigDict(frozen=True)

    directors: list[str] = Field(default_factory=list[str])
    cast: list[str] = Field(default_factory=list[str])  # the top 5 billed


# Which gate rule admitted a film (feat-035, docs/specs/35-admission.md).
AdmissionRule = Literal["votes", "old_popular", "critic", "star_power"]
# Where `critic_score` came from (Wikidata; internal only, architecture Q15).
CriticSourceName = Literal["metacritic", "rotten_tomatoes"]


def _no_ids() -> list[int]:
    return []


class CatalogueMovie(BaseModel):
    """A stored film without a profile yet: what admission writes (feat-035). `id` is the
    TMDB id.

    `Movie` extends it with the profile, the vector and their provenance (feat-021 adds
    them). The search only ever sees `Movie`, so every result has a profile, which the pitch
    needs (P2). In C#: `record Movie : CatalogueMovie`.
    """

    model_config = ConfigDict(frozen=True)

    id: int
    title: str
    year: int
    runtime: int
    original_language: str
    collection_id: int | None
    certification_us: str | None
    certification_es: str | None
    poster_path: str
    streamable: list[str]  # "country:provider", flat-rate only (P1)
    availability_updated_at: datetime
    # TMDB metadata
    original_title: str | None = None
    genres: list[str] = Field(default_factory=list[str])
    keywords: list[str] = Field(default_factory=list[str])
    content_flags: list[ContentFlag] = Field(default_factory=_empty_content_flags)
    overview: str | None = None
    tagline: str | None = None
    credits: Credits = Field(default_factory=Credits)
    cast_ids: list[int] = Field(default_factory=_no_ids)  # TMDB person IDs of the top 5 billed
    tmdb_vote_average: float | None = None
    tmdb_vote_count: int | None = None
    tmdb_popularity: float | None = None
    # Quality signals and retention (feat-020, feat-035)
    quality_score: float | None = None
    critic_score: float | None = None
    critic_source: CriticSourceName | None = None
    awards_count: int | None = None
    critic_checked_at: datetime | None = None  # last Wikidata lookup; None: never looked up
    unstreamable_since: datetime | None = None
    # Admission (feat-035); None for the films seeded before it
    admitted_at: datetime | None = None
    admitted_by: AdmissionRule | None = None
    gate_version: int | None = None
    metadata_fetched_at: datetime | None = None  # when the TMDB bundle was fetched

    @field_validator("certification_us", "certification_es")
    @classmethod
    def _no_rating_is_none(cls, value: str | None) -> str | None:
        """An empty or `NR` rating counts as no rating (architecture Q16)."""
        if value is None or value.strip() in {"", "NR"}:
            return None
        return value.strip()


class Movie(CatalogueMovie):
    """One searchable catalogue movie (architecture §5): a stored film with its profile and
    vector. The provenance fields are optional: part 1's fixtures don't need them."""

    profile: Profile
    embedding: list[float] = Field(default_factory=list[float], repr=False)
    # Provenance: what built the profile and the vector
    embedding_model: str | None = None
    prompt_version: str | None = None
    model: str | None = None
    source_hash: str | None = None
    updated_at: datetime | None = None


class Candidate(BaseModel):
    """A movie returned by the vector search, with its similarity score.

    Higher is more similar. The scale depends on the adapter: cosine in the in-memory
    catalogue, `(1 + cosine) / 2` from Atlas. Only the order is used until the hybrid score
    (feat-022), which must put both on one fixed scale.
    """

    model_config = ConfigDict(frozen=True)

    movie: Movie
    score: float
