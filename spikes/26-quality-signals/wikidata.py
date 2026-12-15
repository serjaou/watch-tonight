"""feat-026 spike Q1-Q3: Wikidata signals for every usable film, keyed by TMDB ID. THROWAWAY.

Wikidata structured data is CC0 (https://www.wikidata.org/wiki/Wikidata:Licensing, read
2026-12-15). One SPARQL query per batch of TMDB IDs (property P4947), in "long" format: one
UNION branch per signal, so awards x nominations x scores never multiply into a cross product.
  - links:  number of Wikimedia sitelinks (wikibase:sitelinks; mostly Wikipedia languages);
  - wiki:   number of Wikipedia language editions (sitelinks whose site is *.wikipedia.org);
  - enwiki: English Wikipedia article title (for the page views);
  - rt:     Rotten Tomatoes review score (P444 with P447 = Q105584), with method P459 if any;
  - mc:     Metacritic score (P444 with P447 = Q150248);
  - award / nom: awards received (P166) and nominations (P1411), counted distinct;
  - box:    box office (P2142) amount, unit and place (P3005) if any.
Sequential, one query at a time (WDQS allows 5 parallel queries per IP and 60 s of processing
per minute; spike doc Q1). Resumable: TMDB IDs already in the output are skipped.

Run: uv run --no-project --python 3.13 python spikes/26-quality-signals/wikidata.py
Writes data/wikidata.json (gitignored: keyed by catalogue IDs) and wikidata_stats.json.
"""

from __future__ import annotations

import json
import sys
import time
import urllib.parse
import urllib.request
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

SPIKE_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SPIKE_DIR))
from common import DATA, load_usable  # noqa: E402

ENDPOINT = "https://query.wikidata.org/sparql"
UA = "watch-tonight-spike/0.2 (non-commercial portfolio project; python-urllib)"
BATCH = 400
OUT = DATA / "wikidata.json"

QUERY = """
SELECT ?tmdb ?item ?kind ?val ?unit ?extra WHERE {
  VALUES ?tmdb { %s }
  ?item wdt:P4947 ?tmdb .
  {
    ?item wikibase:sitelinks ?val . BIND("links" AS ?kind)
  } UNION {
    ?art schema:about ?item ; schema:isPartOf ?site .
    FILTER(STRENDS(STR(?site), ".wikipedia.org/"))
    BIND(STR(?site) AS ?val) BIND("wiki" AS ?kind)
  } UNION {
    ?art schema:about ?item ; schema:isPartOf <https://en.wikipedia.org/> ; schema:name ?val .
    BIND("enwiki" AS ?kind)
  } UNION {
    ?item p:P444 ?s . ?s ps:P444 ?val ; pq:P447 wd:Q105584 .
    OPTIONAL { ?s pq:P459 ?extra . }
    BIND("rt" AS ?kind)
  } UNION {
    ?item p:P444 ?s . ?s ps:P444 ?val ; pq:P447 wd:Q150248 . BIND("mc" AS ?kind)
  } UNION {
    ?item wdt:P166 ?val . BIND("award" AS ?kind)
  } UNION {
    ?item wdt:P1411 ?val . BIND("nom" AS ?kind)
  } UNION {
    ?item p:P2142 ?s . ?s psv:P2142 ?q . ?q wikibase:quantityAmount ?val .
    OPTIONAL { ?q wikibase:quantityUnit ?unit . }
    OPTIONAL { ?s pq:P3005 ?extra . }
    BIND("box" AS ?kind)
  }
}
"""


def run(ids: list[int]) -> list[dict[str, Any]] | None:
    values = " ".join(f'"{i}"' for i in ids)
    body = urllib.parse.urlencode({"query": QUERY % values}).encode()
    for attempt in range(5):
        req = urllib.request.Request(
            ENDPOINT,
            data=body,
            headers={"Accept": "application/sparql-results+json", "User-Agent": UA},
        )
        try:
            with urllib.request.urlopen(req, timeout=90) as r:
                return json.loads(r.read().decode("utf-8"))["results"]["bindings"]
        except Exception as exc:  # 429 / timeouts: back off and retry
            print(f"  retry {attempt + 1}: {type(exc).__name__}: {str(exc)[:120]}", flush=True)
            time.sleep(15 * (attempt + 1))
    return None


def short(uri: str) -> str:
    return uri.rsplit("/", 1)[-1]


def main() -> None:
    ids = [m["id"] for m in load_usable()]
    out: dict[str, Any] = json.loads(OUT.read_text("utf-8")) if OUT.exists() else {}
    todo = [i for i in ids if str(i) not in out]
    print(f"{len(ids)} usable films, {len(todo)} to query in {-(-len(todo) // BATCH)} batches")
    started = datetime.now(UTC)
    t0 = time.perf_counter()
    failed = 0
    for start in range(0, len(todo), BATCH):
        batch = todo[start : start + BATCH]
        rows = run(batch)
        if rows is None:
            failed += len(batch)
            continue
        acc: dict[str, dict[str, Any]] = {}
        for b in rows:
            t = b["tmdb"]["value"]
            a = acc.setdefault(
                t,
                {"items": set(), "links": 0, "wiki": set(), "enwiki": None, "rt": set(),
                 "mc": set(), "award": set(), "nom": set(), "box": set()},
            )  # fmt: skip
            a["items"].add(short(b["item"]["value"]))
            kind, val = b["kind"]["value"], b["val"]["value"]
            extra = short(b["extra"]["value"]) if "extra" in b else ""
            if kind == "links":
                a["links"] = max(a["links"], int(val))
            elif kind == "enwiki":
                a["enwiki"] = val
            elif kind == "rt":
                a["rt"].add((val, extra))
            elif kind == "box":
                unit = short(b["unit"]["value"]) if "unit" in b else ""
                a["box"].add((val, unit, extra))
            else:
                a[kind].add(val)
        for t in batch:  # films with no Wikidata item get an explicit empty row
            a = acc.get(str(t))
            out[str(t)] = (
                {
                    "items": sorted(a["items"]),
                    "links": a["links"],
                    "wiki": len(a["wiki"]),
                    "enwiki": a["enwiki"],
                    "rt": sorted(a["rt"]),
                    "mc": sorted(a["mc"]),
                    "awards": len(a["award"]),
                    "noms": len(a["nom"]),
                    "box": sorted(a["box"]),
                }
                if a
                else {"items": []}
            )
        if (start // BATCH) % 10 == 0:
            OUT.write_text(json.dumps(out), encoding="utf-8")
            print(f"  batch {start // BATCH + 1}: {len(out)} rows, {time.perf_counter() - t0:.0f}s")
        time.sleep(1.0)
    OUT.write_text(json.dumps(out), encoding="utf-8")
    stats = {
        "started_at": started.isoformat(),
        "finished_at": datetime.now(UTC).isoformat(),
        "usable_films": len(ids),
        "rows": len(out),
        "with_wikidata_item": sum(1 for v in out.values() if v["items"]),
        "failed_this_run": failed,
        "seconds_this_run": round(time.perf_counter() - t0, 1),
    }
    (SPIKE_DIR / "wikidata_stats.json").write_text(json.dumps(stats, indent=2), "utf-8")
    print(json.dumps(stats, indent=2))


if __name__ == "__main__":
    main()
