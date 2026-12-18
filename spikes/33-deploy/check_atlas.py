"""Inspect the cloud Atlas M0 cluster from `MONGODB_URI` in `.env` without printing secrets.

Prints only safe metadata: URI scheme, hostname, MongoDB server version, Atlas provider/region
tags (from the `hello` command), ping latency (10 pings), and database/collection counts.
"""

from __future__ import annotations

import asyncio
import json
import os
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from pymongo import AsyncMongoClient


def _read_mongodb_uri() -> str:
    env_val = os.environ.get("MONGODB_URI")
    if env_val:
        return env_val.strip()
    env_path = Path(".env")
    if not env_path.exists():
        raise SystemExit(".env not found and MONGODB_URI is not set.")
    for line in env_path.read_text(encoding="utf-8").split("\n"):
        stripped = line.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.startswith("MONGODB_URI="):
            return stripped.split("=", 1)[1].strip().strip('"').strip("'")
    raise SystemExit("MONGODB_URI not found in .env.")


async def main() -> None:
    uri = _read_mongodb_uri()
    parts = urlsplit(uri)
    safe_host = parts.netloc.rsplit("@", 1)[-1]
    info: dict[str, Any] = {
        "scheme": parts.scheme,
        "host": safe_host,
        "path": parts.path,
    }
    client: AsyncMongoClient[Any] = AsyncMongoClient(uri, serverSelectionTimeoutMS=10_000)
    try:
        t0 = time.perf_counter()
        hello = await client.admin.command("hello")
        connect_ms = round((time.perf_counter() - t0) * 1000, 2)
        info["connect_plus_hello_ms"] = connect_ms
        info["set_name"] = hello.get("setName")
        info["me"] = hello.get("me")
        info["primary"] = hello.get("primary")
        info["tags"] = hello.get("tags")
        info["max_wire_version"] = hello.get("maxWireVersion")

        build = await client.admin.command("buildInfo")
        info["server_version"] = build.get("version")

        pings: list[float] = []
        for _ in range(10):
            p0 = time.perf_counter()
            await client.admin.command("ping")
            pings.append(round((time.perf_counter() - p0) * 1000, 2))
        pings_sorted = sorted(pings)
        # Note: atlas_info.json was recorded with `pings_sorted[len // 2]` (226.46 ms, index 5);
        # nearest-rank p50 is `pings_sorted[4]` (225.70 ms).
        info["ping_ms"] = {
            "all": pings,
            "min": pings_sorted[0],
            "p50": pings_sorted[max(0, (len(pings_sorted) + 1) // 2 - 1)],
            "p95": pings_sorted[-1],
        }

        dbs = await client.list_database_names()
        info["databases"] = dbs
        if "watch_tonight" in dbs:
            db = client["watch_tonight"]
            cols = await db.list_collection_names()
            counts = {c: await db[c].count_documents({}) for c in cols}
            info["watch_tonight_collections"] = counts
    finally:
        await client.close()

    print(json.dumps(info, indent=2, default=str))


if __name__ == "__main__":
    asyncio.run(main())
