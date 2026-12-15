"""feat-026 spike Q5: corpus size with realistic documents, per candidate gate. THROWAWAY.

The documents are built by the product's own code (infra/tmdb_mapping.movie_from_bundle and
infra/mongodb.movie_to_document) from real TMDB fields (data/tmdb_details.jsonl), so their size
replaces spike 16's 7.2 KiB per film, which came from feat-009's synthetic documents. Parts that
are not real per film:
  - profile: one of spike 16's 300 real gpt-6-luna profiles, picked at random per film;
  - embedding: 384 random floats (a BSON double array has the same size for any values);
  - streamable: 2 offers per launch country the film streams in (an assumption: the details
    call doesn't include providers).
BSON sizes are computed for every film of every gate. The documents of the largest sampled
gate (C) are then inserted into local Atlas (scratch database `spike26_size`, dropped at the
end) to measure the size on disk; other gates are scaled by the same disk/BSON ratio. The
vector index is not measured: its size per film is spike 09's HNSW estimate.

Run (project environment, local Atlas started first):
  docker start watch-tonight-atlas-1   (or: uv run poe db-up)
  uv run python spikes/26-quality-signals/doc_size.py
Writes doc_size_report.json.
"""

from __future__ import annotations

import json
import random
import sys
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import bson
from pymongo import MongoClient

SPIKE_DIR = Path(__file__).resolve().parent
REPO = SPIKE_DIR.parents[1]
sys.path.insert(0, str(SPIKE_DIR))
from common import DATA, read_jsonl  # noqa: E402

from watch_tonight.domain.movie import Profile  # noqa: E402
from watch_tonight.infra.mongodb import movie_to_document  # noqa: E402
from watch_tonight.infra.tmdb_mapping import movie_from_bundle  # noqa: E402

PROFILES = REPO / "spikes" / "16-recommendation" / "pool_b_profiles.jsonl"
URI = "mongodb://127.0.0.1:27017/?directConnection=true"
SCRATCH_DB = "spike26_size"
MEASURED_GATE = "C (A_1000 + 2 of 3 era signals)"
HNSW_BYTES_PER_FILM = 32.35 * 2**20 / 20_000  # spike 09: ~32.35 MiB estimated for 20k at 384-d
M0_BYTES = 512 * 2**20
OFFERS_PER_COUNTRY = 2  # assumption, see docstring
PROVIDERS = {"ES": [8, 119], "US": [8, 9], "BO": [8, 337]}  # any ids: only the size matters


def bundle(d: dict[str, Any], regions: list[str]) -> dict[str, Any]:
    """Rebuild the parts of a TMDB bundle that movie_from_bundle reads."""
    return {
        "id": d["id"],
        "title": d["title"],
        "original_title": d["original_title"],
        "original_language": d["original_language"],
        "release_date": d["release_date"],
        "runtime": d["runtime"],
        "genres": [{"name": g} for g in d["genres"]],
        "overview": d["overview"],
        "tagline": d["tagline"],
        "poster_path": d["poster_path"],
        "vote_average": d["vote_average"],
        "vote_count": d["vote_count"],
        "popularity": d["popularity"],
        "belongs_to_collection": {"id": d["collection_id"]} if d["collection_id"] else None,
        "credits": {
            "cast": [{"name": n, "order": i} for i, n in enumerate(d["cast"])],
            "crew": [{"job": "Director", "name": n} for n in d["directors"]],
        },
        "keywords": {"keywords": [{"name": k} for k in d["keywords"]]},
        "release_dates": {
            "results": [
                {"iso_3166_1": c, "release_dates": [{"certification": d[f"cert_{c.lower()}"]}]}
                for c in ("US", "ES")
                if d[f"cert_{c.lower()}"]
            ]
        },
        "watch/providers": {
            "results": {
                r: {"flatrate": [{"provider_id": p} for p in PROVIDERS[r][:OFFERS_PER_COUNTRY]]}
                for r in regions
            }
        },
    }


def main() -> None:
    rng = random.Random(26)
    profiles = [
        Profile.model_validate(r["profile"])
        for r in read_jsonl(PROFILES)
        if r["variant"] == "base" and not r["error"]
    ]
    details = {r["id"]: r for r in read_jsonl(DATA / "tmdb_details.jsonl") if "error" not in r}
    regions = {m["id"]: m["regions"] for m in read_jsonl(DATA / "signals.jsonl")}
    members: dict[str, list[int]] = json.loads((DATA / "gate_members.json").read_text("utf-8"))
    now = datetime.now(UTC)
    docs: dict[int, dict[str, Any]] = {}
    skipped: dict[str, int] = {}
    for i in sorted({i for ids in members.values() for i in ids}):
        if i not in details:
            skipped["no TMDB details"] = skipped.get("no TMDB details", 0) + 1
            continue
        try:
            movie = movie_from_bundle(
                bundle(details[i], regions[i]),
                profile=rng.choice(profiles),
                embedding=[rng.uniform(-0.15, 0.15) for _ in range(384)],
                refreshed_at=now,
                embedding_model="BAAI/bge-small-en-v1.5",
                prompt_version="v1",
                model="gpt-6-luna",
            )
        except ValueError as problem:  # details of 2026-12-15 may fail a check the crawl passed
            reason = str(problem).split(": ", 1)[1]
            skipped[reason] = skipped.get(reason, 0) + 1
            continue
        docs[i] = movie_to_document(movie)
    sizes = {i: len(bson.encode(d)) for i, d in docs.items()}
    no_vec = {
        i: len(bson.encode({k: v for k, v in d.items() if k != "embedding"}))
        for i, d in docs.items()
    }

    # Measured on disk: the largest sampled gate, in a scratch database on local Atlas.
    c_ids = [i for i in members[MEASURED_GATE] if i in docs]
    client: MongoClient[dict[str, Any]] = MongoClient(URI, serverSelectionTimeoutMS=10_000)
    try:
        db = client[SCRATCH_DB]
        db.drop_collection("movies")
        t0 = time.perf_counter()
        for start in range(0, len(c_ids), 1000):
            db["movies"].insert_many([docs[i] for i in c_ids[start : start + 1000]])
        client.admin.command("fsync")  # flush to disk so storageSize is current
        stats = db.command("collStats", "movies")
        measured = {
            "gate": MEASURED_GATE,
            "count": stats["count"],
            "bson_bytes": stats["size"],
            "avg_obj_size": stats["avgObjSize"],
            "storage_bytes": stats["storageSize"],
            "index_bytes": stats["totalIndexSize"],
            "disk_to_bson_ratio": round(
                (stats["storageSize"] + stats["totalIndexSize"]) / stats["size"], 3
            ),
            "insert_seconds": round(time.perf_counter() - t0, 1),
            "mongodb_version": client.server_info()["version"],
        }
    finally:
        client.drop_database(SCRATCH_DB)
        client.close()

    ratio = measured["disk_to_bson_ratio"]
    out: dict[str, Any] = {
        "built_at": now.isoformat(),
        "documents_built": len(docs),
        "skipped": skipped,
        "mean_bson_bytes_all_built": round(sum(sizes.values()) / len(sizes)),
        "mean_bson_bytes_without_embedding": round(sum(no_vec.values()) / len(no_vec)),
        "spike09_synthetic_doc_bytes_for_comparison": 6335,
        "hnsw_bytes_per_film_estimate_spike09": round(HNSW_BYTES_PER_FILM),
        "measured_on_local_atlas": measured,
        "gates": {},
    }
    for name, ids in members.items():
        have = [i for i in ids if i in sizes]
        bson_total = sum(sizes[i] for i in have)
        disk = bson_total * ratio + len(have) * HNSW_BYTES_PER_FILM
        out["gates"][name] = {
            "films": len(ids),
            "documents": len(have),
            "mean_bson_bytes": round(bson_total / len(have)),
            "bson_mib": round(bson_total / 2**20, 1),
            "estimated_total_mib": round(disk / 2**20, 1),
            "estimated_share_of_m0": f"{disk / M0_BYTES:.1%}",
            "estimated_kib_per_film": round(disk / len(have) / 1024, 2),
        }
    (SPIKE_DIR / "doc_size_report.json").write_text(json.dumps(out, indent=2), encoding="utf-8")
    print(json.dumps(out, indent=2))


if __name__ == "__main__":
    main()
