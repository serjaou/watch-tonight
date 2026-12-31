"""MongoDB Atlas adapters: `MovieRepository`, `CandidateSearch`, `CatalogueStore`,
`ProfileStore` and `RunLog` (architecture §2, §5).

They run on `mongodb-atlas-local` and on Atlas M0. The pre-filter has the same meaning as
the step-4 checks in `domain/limits.py`; step 4 re-checks it anyway.
"""

import asyncio
import contextlib
import logging
from collections.abc import Collection, Mapping, Sequence
from datetime import datetime
from typing import Any, Final

from bson import ObjectId
from pymongo import AsyncMongoClient, ReplaceOne, UpdateOne
from pymongo.asynchronous.collection import AsyncCollection
from pymongo.asynchronous.database import AsyncDatabase
from pymongo.errors import CollectionInvalid
from pymongo.operations import SearchIndexModel

from watch_tonight.domain.admission import (
    ADMISSION_KIND,
    CRITIC_REFRESH_KIND,
    AdmissionCounts,
    CriticRefreshCounts,
    CriticUpdate,
    TmdbSignals,
)
from watch_tonight.domain.availability import (
    REFRESH_KIND,
    Availability,
    RefreshCounts,
    freshness_date,
)
from watch_tonight.domain.content import normalize_person_name
from watch_tonight.domain.enrichment import (
    ENRICHMENT_KIND,
    EnrichmentCounts,
    EnrichmentState,
    EnrichmentUpdate,
)
from watch_tonight.domain.limits import AUDIENCE_RULES
from watch_tonight.domain.movie import Candidate, CatalogueMovie, Movie, Profile
from watch_tonight.domain.ports import CandidateQuery
from watch_tonight.domain.runs import IngestionRun
from watch_tonight.domain.vocabulary import Audience

logger = logging.getLogger(__name__)

Document = dict[str, Any]

# The local image, pinned to a dated build of MongoDB 8.0 like Atlas M0. compose.yaml and
# the integration tests use it; a unit test checks compose.yaml matches.
ATLAS_LOCAL_IMAGE: Final[str] = "mongodb/mongodb-atlas-local:8.0.38-20261124T121746Z"
MOVIES: Final[str] = "movies"
INGESTION_RUNS: Final[str] = "ingestion_runs"
VECTOR_INDEX: Final[str] = "movies_vector"
AVAILABILITY_FIELDS: Final[tuple[str, ...]] = (
    "streamable",
    "availability_updated_at",
    "unstreamable_since",
)
SIGNAL_FIELDS: Final[tuple[str, ...]] = (
    "tmdb_vote_average",
    "tmdb_vote_count",
    "tmdb_popularity",
    "quality_score",
)
CRITIC_FIELDS: Final[tuple[str, ...]] = (
    "critic_score",
    "critic_source",
    "awards_count",
    "critic_checked_at",
)
WRITE_CHUNK: Final[int] = 500  # documents per bulk write
# The run type of each kind, to read a run record back with its own counts model.
RUN_TYPES: Final[Mapping[str, type[IngestionRun[Any]]]] = {
    REFRESH_KIND: IngestionRun[RefreshCounts],
    ADMISSION_KIND: IngestionRun[AdmissionCounts],
    CRITIC_REFRESH_KIND: IngestionRun[CriticRefreshCounts],
    ENRICHMENT_KIND: IngestionRun[EnrichmentCounts],
}
EMBEDDING_DIMENSIONS: Final[int] = 384  # BAAI/bge-small-en-v1.5 (ADR 0007)
# Every path the pre-filter uses must be declared, or Atlas raises OperationFailure (spike 09).
FILTER_PATHS: Final[tuple[str, ...]] = (
    "_id",
    "streamable",
    "runtime",
    "year",
    "original_language",
    "certification_us",
    "certification_es",
    "profile.intensity",
    "profile.content_warnings",
    "genres",
    "content_flags",
    "directors_normalized",
    "cast_normalized",
)
# Whether Atlas holds the audience rule (an $or with the no-rating case) as a pre-filter.
# Set from the feat-030 integration test; when False, step 4 alone applies the rule.
AUDIENCE_IN_PREFILTER: Final[bool] = True


def connect(
    uri: str, *, timeout_ms: int = 3_000, operation_timeout_ms: int = 10_000
) -> AsyncMongoClient[Document]:
    """A client with time-zone-aware dates and bounded waits (Q8: a database that is down
    or stalls is a 503, never a hang): `timeout_ms` to find the server, and
    `operation_timeout_ms` for a reply on an open connection (`socketTimeoutMS`).

    Not pymongo's `timeoutMS`: when set, it replaces the short server-selection timeout,
    so a database that is down took 10 s instead of 3 s to fail (feat-030 test).
    """
    return AsyncMongoClient(
        uri,
        tz_aware=True,
        serverSelectionTimeoutMS=timeout_ms,
        socketTimeoutMS=operation_timeout_ms,
    )


# --- Documents ---------------------------------------------------------------------------


def _unique_normalized(names: Sequence[str]) -> list[str]:
    return list(dict.fromkeys(norm for raw in names if (norm := normalize_person_name(raw))))


def movie_to_document(movie: CatalogueMovie) -> Document:
    """A film as stored. An unprofiled `CatalogueMovie` has no `profile`, `embedding` or
    provenance keys at all, so the vector index skips it (feat-035)."""
    document = movie.model_dump(exclude={"id"})
    document["_id"] = movie.id
    # Indexed mirror arrays for case-/accent-insensitive Atlas $vectorSearch pre-filters (feat-031).
    document["directors_normalized"] = _unique_normalized(movie.credits.directors)
    document["cast_normalized"] = _unique_normalized(movie.credits.cast)
    return document


def document_to_movie(document: Mapping[str, Any]) -> Movie:
    ignored = {"_id", "score", "directors_normalized", "cast_normalized"}
    data = {k: v for k, v in document.items() if k not in ignored}
    return Movie.model_validate({"id": document["_id"], **data})


def availability_fields(update: Availability) -> Document:
    """The fields a refresh `$set`s: availability only, so the profile, the vector and the
    metadata stay as they are."""
    return update.model_dump(include=set(AVAILABILITY_FIELDS))


def availability_update(update: Availability) -> UpdateOne:
    """A `$set`, never a replace; no upsert, so a refresh never creates a film."""
    return UpdateOne({"_id": update.id}, {"$set": availability_fields(update)})


def signals_update(update: TmdbSignals) -> UpdateOne:
    """A `$set` of today's TMDB numbers only; no upsert."""
    return UpdateOne({"_id": update.id}, {"$set": update.model_dump(include=set(SIGNAL_FIELDS))})


def critic_fields_update(update: CriticUpdate) -> UpdateOne:
    """A `$set` of the critic fields only; no upsert."""
    return UpdateOne({"_id": update.id}, {"$set": update.model_dump(include=set(CRITIC_FIELDS))})


def admission_insert(movie: CatalogueMovie) -> UpdateOne:
    """Insert-only: `$setOnInsert` with an upsert writes the film when it isn't stored and
    leaves a stored one untouched (never a replace, which would drop its profile)."""
    document = movie_to_document(movie)
    del document["_id"]
    return UpdateOne({"_id": movie.id}, {"$setOnInsert": document}, upsert=True)


def enrichment_fields(update: EnrichmentUpdate) -> Document:
    """The fields enrichment `$set`s: the vector, and the new profile with its provenance
    when there is one. Nothing else."""
    fields: Document = {
        "embedding": update.embedding,
        "embedding_model": update.embedding_model,
        "updated_at": update.updated_at,
    }
    if update.generated is not None:
        fields |= update.generated.model_dump()
    return fields


def enrichment_update(update: EnrichmentUpdate) -> UpdateOne:
    """One `$set` per film, so a film never has a profile without its vector; no upsert."""
    return UpdateOne({"_id": update.id}, {"$set": enrichment_fields(update)})


def document_to_enrichment_state(document: Mapping[str, Any]) -> EnrichmentState:
    """A film as enrichment reads it (`has_vector` is computed by the query; the vector
    itself is never read). A stored profile that no longer validates counts as none, so the
    film is profiled again."""
    raw_profile = document.get("profile")
    profile: Profile | None = None
    if raw_profile is not None:
        try:
            profile = Profile.model_validate(raw_profile)
        except ValueError:  # pydantic's ValidationError is a ValueError
            logger.warning("Film %s has a stored profile that doesn't validate", document["_id"])
    ignored = {"_id", "has_vector", "directors_normalized", "cast_normalized"}
    film = CatalogueMovie.model_validate(
        {"id": document["_id"], **{k: v for k, v in document.items() if k not in ignored}}
    )
    return EnrichmentState(
        film=film,
        profile=profile,
        has_vector=bool(document.get("has_vector")),
        embedding_model=document.get("embedding_model"),
        prompt_version=document.get("prompt_version"),
        model=document.get("model"),
        source_hash=document.get("source_hash"),
    )


def run_to_document(run: IngestionRun[Any]) -> Document:
    return run.model_dump(exclude={"id"})


def document_to_run(document: Mapping[str, Any]) -> IngestionRun[Any]:
    """The run with its kind's counts model."""
    data = {k: v for k, v in document.items() if k != "_id"}
    run_type = RUN_TYPES[str(data["kind"])]
    return run_type.model_validate({"id": str(document["_id"]), **data})


def _chunks[T](items: Sequence[T], size: int = WRITE_CHUNK) -> list[Sequence[T]]:
    return [items[start : start + size] for start in range(0, len(items), size)]


# --- The pre-filter -----------------------------------------------------------------------


def audience_clause(audience: Audience) -> Document:
    """Architecture Q16 as a filter: the US rating, else the Spanish one, else the profile."""
    rule = AUDIENCE_RULES[audience]
    no_us = {"certification_us": {"$eq": None}}
    no_es = {"certification_es": {"$eq": None}}
    return {
        "$or": [
            {"certification_us": {"$in": sorted(rule.us_ratings)}},
            {"$and": [no_us, {"certification_es": {"$in": sorted(rule.es_ratings)}}]},
            {
                "$and": [
                    no_us,
                    no_es,
                    {"profile.intensity": {"$lte": rule.max_intensity}},
                    {"profile.content_warnings": {"$nin": sorted(rule.excluded_warnings)}},
                ]
            },
        ]
    }


def build_prefilter(query: CandidateQuery, *, audience_in_prefilter: bool) -> Document:
    """Step 3's pre-filter: availability (P1), exclusions (US3) and every hard limit (P3)."""
    limits = query.limits
    clauses: list[Document] = [{"streamable": {"$in": list(query.streamable_any)}}]
    if query.exclude_ids:
        clauses.append({"_id": {"$nin": list(query.exclude_ids)}})
    if limits.max_runtime is not None:
        clauses.append({"runtime": {"$lte": limits.max_runtime}})
    if limits.max_intensity is not None:
        clauses.append({"profile.intensity": {"$lte": limits.max_intensity}})
    if limits.avoid:
        clauses.append({"profile.content_warnings": {"$nin": sorted(limits.avoid)}})
    if limits.year_min is not None:
        clauses.append({"year": {"$gte": limits.year_min}})
    if limits.year_max is not None:
        clauses.append({"year": {"$lte": limits.year_max}})
    if limits.original_languages:
        clauses.append({"original_language": {"$in": sorted(limits.original_languages)}})
    if limits.audience is not None and audience_in_prefilter:
        clauses.append(audience_clause(limits.audience))
    # Content limits (feat-031): AND for required genres and content flags (Atlas $vectorSearch
    # does not support $all, so each required value is an $eq clause in $and); OR for people.
    for genre in sorted(limits.genres_required):
        clauses.append({"genres": {"$eq": genre}})
    for flag in sorted(limits.content_flags):
        clauses.append({"content_flags": {"$eq": flag}})
    if limits.directors:
        clauses.append({"directors_normalized": {"$in": sorted(limits.directors)}})
    if limits.cast:
        clauses.append({"cast_normalized": {"$in": sorted(limits.cast)}})
    return {"$and": clauses}


def cosine_from_search_score(score: float) -> float:
    """Atlas reports cosine similarity as `(1 + cosine) / 2`; step 4 works on cosine itself,
    like the in-memory adapter, so the hybrid score has one fixed scale (feat-022)."""
    return 2.0 * score - 1.0


def search_pipeline(query: CandidateQuery, *, audience_in_prefilter: bool) -> list[Document]:
    """Step 3's aggregation: the filtered vector search, its score, and no vector back."""
    return [
        {
            "$vectorSearch": {
                "index": VECTOR_INDEX,
                "path": "embedding",
                "queryVector": list(query.vector),
                # Exact search: every film that passes the pre-filter is scored, so none is
                # missed. Chosen in feat-021 on M0 with the full corpus (15,274 films,
                # K = 150): the search stage took p95 23-63 ms against a 500 ms budget, and
                # approximate search at 3,000 was no faster (architecture §3, step 3).
                # Revisit when the corpus grows well past that.
                "exact": True,
                "limit": query.limit,
                "filter": build_prefilter(query, audience_in_prefilter=audience_in_prefilter),
            }
        },
        {"$set": {"score": {"$meta": "vectorSearchScore"}}},
        {"$unset": "embedding"},
    ]


# --- Index lifecycle (spike 09 never verified update and drop) -----------------------------


def vector_index_definition(filter_paths: Sequence[str] = FILTER_PATHS) -> Document:
    return {
        "fields": [
            {
                "type": "vector",
                "path": "embedding",
                "numDimensions": EMBEDDING_DIMENSIONS,
                "similarity": "cosine",
            },
            *({"type": "filter", "path": path} for path in filter_paths),
        ]
    }


def _paths(definition: Mapping[str, Any]) -> set[str]:
    """What makes two vector index definitions the same for us: every field's path, type,
    and for the vector field its dimensions and similarity."""
    return {
        "|".join(str(field.get(key, "")) for key in ("path", "type", "numDimensions", "similarity"))
        for field in definition.get("fields", [])
    }


async def search_index_info(collection: AsyncCollection[Document], name: str) -> Document | None:
    cursor = await collection.list_search_indexes(name)
    async for info in cursor:
        return dict(info)
    return None


async def wait_until_queryable(
    collection: AsyncCollection[Document],
    name: str,
    definition: Mapping[str, Any],
    *,
    timeout_s: float = 120,
) -> None:
    """Indexes build asynchronously: wait until this definition is READY and queryable."""
    deadline = asyncio.get_running_loop().time() + timeout_s
    while True:
        info = await search_index_info(collection, name)
        if info is not None:
            if info.get("status") == "FAILED":
                raise RuntimeError(f"Search index {name!r} failed to build: {info}")
            latest = info.get("latestDefinition", {})
            if (
                info.get("queryable")
                and info.get("status") == "READY"
                and _paths(latest) == _paths(definition)
            ):
                return
        if asyncio.get_running_loop().time() > deadline:
            raise TimeoutError(f"Search index {name!r} not queryable after {timeout_s}s: {info}")
        await asyncio.sleep(0.5)


async def create_vector_index(
    collection: AsyncCollection[Document],
    definition: Mapping[str, Any],
    *,
    name: str = VECTOR_INDEX,
    timeout_s: float = 120,
) -> None:
    model = SearchIndexModel(definition=dict(definition), name=name, type="vectorSearch")
    await collection.create_search_index(model)
    await wait_until_queryable(collection, name, definition, timeout_s=timeout_s)


async def update_vector_index(
    collection: AsyncCollection[Document],
    definition: Mapping[str, Any],
    *,
    name: str = VECTOR_INDEX,
    timeout_s: float = 120,
) -> None:
    """Replace the definition by dropping and re-creating the index.

    `mongodb-atlas-local` 8.0.38 rejects `updateSearchIndex` for vector indexes: without a
    type it reads the definition as a text index (`"mappings" is required`), and it has no
    `type` field (feat-030, verified 2026-11-25). So searches fail (503) until the new index
    is queryable (an empty result on a missing index is turned into an error in
    `MongoCatalogue.search`). Atlas documents an in-place update, still unverified on M0:
    feat-021 didn't need it, because it doesn't change the index definition.
    """
    await drop_vector_index(collection, name=name, timeout_s=timeout_s)
    await create_vector_index(collection, definition, name=name, timeout_s=timeout_s)


async def drop_vector_index(
    collection: AsyncCollection[Document], *, name: str = VECTOR_INDEX, timeout_s: float = 120
) -> None:
    await collection.drop_search_index(name)
    deadline = asyncio.get_running_loop().time() + timeout_s
    while await search_index_info(collection, name) is not None:
        if asyncio.get_running_loop().time() > deadline:
            raise TimeoutError(f"Search index {name!r} still present after {timeout_s}s")
        await asyncio.sleep(0.5)


async def ensure_catalogue(database: AsyncDatabase[Document]) -> None:
    """Make the movies collection ready: the collection, the freshness index, and a vector
    index with today's filter paths (created, replaced if its paths changed, or waited for
    if a previous run left it building)."""
    with contextlib.suppress(CollectionInvalid):  # it already exists
        await database.create_collection(MOVIES)
    movies = database[MOVIES]
    await movies.create_index("availability_updated_at")
    await ensure_ingestion_runs(database)
    wanted = vector_index_definition()
    info = await search_index_info(movies, VECTOR_INDEX)
    if info is None:
        await create_vector_index(movies, wanted)
    elif _paths(info.get("latestDefinition", {})) != _paths(wanted):
        await update_vector_index(movies, wanted)
    else:
        await wait_until_queryable(movies, VECTOR_INDEX, wanted)


async def ensure_ingestion_runs(database: AsyncDatabase[Document]) -> None:
    """The index behind "the last completed run of a kind" (the freshness date, P6)."""
    await database[INGESTION_RUNS].create_index([("kind", 1), ("status", 1), ("started_at", -1)])


async def wait_until_searchable(
    database: AsyncDatabase[Document], *, timeout_s: float = 120
) -> int:
    """After first-time inserts, wait until the vector index sees every stored movie with a
    vector. The search index syncs from the collection asynchronously (like an eventually
    consistent read model). It counts documents, so after replacing existing ones it can
    return before their new values are indexed. Returns the number of movies found.
    """
    movies = database[MOVIES]
    expected = await movies.count_documents({"embedding.0": {"$exists": True}})
    deadline = asyncio.get_running_loop().time() + timeout_s
    while True:
        probe = [0.0] * EMBEDDING_DIMENSIONS
        probe[0] = 1.0
        pipeline: list[Document] = [
            {
                "$vectorSearch": {
                    "index": VECTOR_INDEX,
                    "path": "embedding",
                    "queryVector": probe,
                    "exact": True,  # exact search: no numCandidates cap
                    "limit": max(expected, 1),
                }
            },
            {"$count": "found"},
        ]
        cursor = await movies.aggregate(pipeline)
        rows = await cursor.to_list()
        found = int(rows[0]["found"]) if rows else 0
        if found >= expected:
            return found
        if asyncio.get_running_loop().time() > deadline:
            raise TimeoutError(f"Vector index sees {found} of {expected} movies")
        await asyncio.sleep(0.5)


# --- The adapter ---------------------------------------------------------------------------


class MongoCatalogue:
    """`MovieRepository`, `CandidateSearch`, `CatalogueStore` and `RunLog` on one MongoDB
    database (one class implementing several ports, like a C# class implementing several
    interfaces)."""

    def __init__(
        self,
        database: AsyncDatabase[Document],
        *,
        audience_in_prefilter: bool = AUDIENCE_IN_PREFILTER,
    ) -> None:
        self._database: AsyncDatabase[Document] = database
        self._movies: AsyncCollection[Document] = database[MOVIES]
        self._runs: AsyncCollection[Document] = database[INGESTION_RUNS]
        self.audience_in_prefilter = audience_in_prefilter

    async def ping(self) -> bool:
        """Check database reachability on the app database (no `admin` privileges required)."""
        reply: Document = await self._database.command("ping")
        return bool(reply.get("ok"))

    async def upsert_many(self, movies: Sequence[Movie]) -> None:
        if movies:
            await self._movies.bulk_write(
                [ReplaceOne({"_id": m.id}, movie_to_document(m), upsert=True) for m in movies]
            )

    async def latest_availability_update(self) -> datetime | None:
        last_refresh = await self.last_completed_run(REFRESH_KIND)
        if last_refresh is not None:  # the usual case: one indexed read
            return last_refresh.started_at
        any_refresh = await self._runs.find_one({"kind": REFRESH_KIND}, projection={"_id": 1})
        return freshness_date(
            last_completed_start=None,
            refresh_has_run=any_refresh is not None,
            newest_film=await self._film_date(newest=True),
            oldest_film=await self._film_date(newest=False),
        )

    async def _film_date(self, *, newest: bool) -> datetime | None:
        document = await self._movies.find_one(
            {},
            projection={"availability_updated_at": 1},
            sort=[("availability_updated_at", -1 if newest else 1)],
        )
        if document is None:
            return None
        date: datetime = document["availability_updated_at"]
        return date

    async def availability_states(self) -> list[Availability]:
        projection = dict.fromkeys(AVAILABILITY_FIELDS, 1)
        cursor = self._movies.find({}, projection=projection, sort=[("_id", 1)])
        return [
            Availability.model_validate({"id": document["_id"], **document})
            async for document in cursor
        ]

    async def apply_availability(self, updates: Sequence[Availability]) -> None:
        if updates:
            await self._movies.bulk_write([availability_update(u) for u in updates], ordered=False)

    # --- CatalogueStore (feat-035) ---

    async def stored_ids(self) -> set[int]:
        cursor = self._movies.find({}, projection={"_id": 1})
        return {int(document["_id"]) async for document in cursor}

    async def apply_signals(self, updates: Sequence[TmdbSignals]) -> None:
        for chunk in _chunks(updates):
            await self._movies.bulk_write([signals_update(u) for u in chunk], ordered=False)

    async def admit(self, movies: Sequence[CatalogueMovie]) -> set[int]:
        inserted: set[int] = set()
        for chunk in _chunks(movies):
            result = await self._movies.bulk_write(
                [admission_insert(m) for m in chunk], ordered=False
            )
            # Only the upserts that created a document; a film already stored isn't one.
            inserted |= {int(i) for i in (result.upserted_ids or {}).values()}
        return inserted

    async def cast_counts(self, person_ids: Collection[int]) -> dict[int, int]:
        if not person_ids:
            return {}
        wanted = sorted(set(person_ids))
        cursor = await self._movies.aggregate(
            [
                {"$match": {"cast_ids": {"$in": wanted}}},
                {"$project": {"cast_ids": {"$setUnion": ["$cast_ids", []]}}},  # once per film
                {"$unwind": "$cast_ids"},
                {"$match": {"cast_ids": {"$in": wanted}}},
                {"$group": {"_id": "$cast_ids", "films": {"$sum": 1}}},
            ]
        )
        return {int(row["_id"]): int(row["films"]) for row in await cursor.to_list()}

    async def critic_check_ids(self, *, every_film: bool) -> list[int]:
        query: Document = {} if every_film else {"critic_checked_at": None}
        cursor = self._movies.find(query, projection={"_id": 1}, sort=[("_id", 1)])
        return [int(document["_id"]) async for document in cursor]

    async def apply_critic(self, updates: Sequence[CriticUpdate]) -> None:
        for chunk in _chunks(updates):
            await self._movies.bulk_write([critic_fields_update(u) for u in chunk], ordered=False)

    # --- ProfileStore (feat-021) ---

    async def enrichment_states(self) -> list[EnrichmentState]:
        cursor = await self._movies.aggregate(
            [
                {"$sort": {"_id": 1}},
                # Whether the film has a vector, without reading its 384 numbers.
                {"$set": {"has_vector": {"$gt": [{"$size": {"$ifNull": ["$embedding", []]}}, 0]}}},
                {"$unset": ["embedding", "directors_normalized", "cast_normalized"]},
            ]
        )
        return [document_to_enrichment_state(document) async for document in cursor]

    async def apply_enrichment(self, updates: Sequence[EnrichmentUpdate]) -> None:
        for chunk in _chunks(updates):
            await self._movies.bulk_write([enrichment_update(u) for u in chunk], ordered=False)

    # --- RunLog ---

    async def start_run(self, run: IngestionRun[Any]) -> str:
        result = await self._runs.insert_one(run_to_document(run))
        return str(result.inserted_id)

    async def finish_run(self, run: IngestionRun[Any]) -> None:
        if run.id is None:
            raise ValueError("A run must be started before it is finished")
        result = await self._runs.replace_one({"_id": ObjectId(run.id)}, run_to_document(run))
        if result.matched_count != 1:
            raise KeyError(f"No started run {run.id!r}")

    async def last_completed_run(self, kind: str) -> IngestionRun[Any] | None:
        document = await self._runs.find_one(
            {"kind": kind, "status": "completed"}, sort=[("started_at", -1)]
        )
        return None if document is None else document_to_run(document)

    async def embedding_models(self) -> set[str | None]:
        """Every `embedding_model` among films that have a vector; `None` where it's missing.

        More than one value means mixed vectors: a query vector from one model scored against
        film vectors from another gives meaningless similarities (spike 10, §5).
        """
        cursor = await self._movies.aggregate(
            [
                {"$match": {"embedding.0": {"$exists": True}}},
                {"$group": {"_id": "$embedding_model"}},
            ]
        )
        return {row["_id"] for row in await cursor.to_list()}

    async def search(self, query: CandidateQuery) -> list[Candidate]:
        pipeline = search_pipeline(query, audience_in_prefilter=self.audience_in_prefilter)
        cursor = await self._movies.aggregate(pipeline)
        candidates = [
            Candidate(
                movie=document_to_movie(document),
                score=cosine_from_search_score(float(document["score"])),
            )
            async for document in cursor
        ]
        if not candidates:
            # $vectorSearch on a missing index returns nothing instead of an error. An empty
            # answer is only honest if the index exists and is queryable; otherwise raise,
            # so the search is a 503, not an empty *Partial* (Q8).
            info = await search_index_info(self._movies, VECTOR_INDEX)
            if info is None or not info.get("queryable"):
                raise RuntimeError(f"Vector index {VECTOR_INDEX!r} is missing or not queryable")
        return candidates
