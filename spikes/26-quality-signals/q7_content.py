"""feat-026 spike Q7: content requests in the search (mirror fields vs content in the vectors).

THROWAWAY. Two steps, each with a budget guard (gpt-6-luna, prices from spike 16: $0.10 / $0.50
per 1M input / output tokens, OpenAI price list re-fetched 2026-11-16):

  profile: pick up to 30 films per draft content request from candidate E's corpus (gate_d.py,
           "E + unknown runtime"), skipping spike 16's 300-film pool, and profile them with
           spike 16's base prompt (enrich.py), so the test pool has matches for every request
           (the owner approved this on 2026-12-17). Writes data/q7_profiles.jsonl.
  eval:    on the 300 + new films, for spike 16's 12 mood requests and the 10 content requests:
           1. intent with content fields (QueryIntentV2) from each request;
           2. retrieval by 7 methods (below), top 5 each, after spike 16's hard pre-filters;
           3. the blind judge (spike 16's prompt) rates the union, shuffled, TWICE (noise);
           Writes q7_report.json (aggregates) and data/q7_details.json (per request, gitignored).

Methods (movie vectors are bge-small-en-v1.5, the query vector is semantic_description):
  P     profile-only vectors (ADR 0007 today), no content fields
  PC    profile + "Genres: ... | Keywords: (first 10)" in the movie vector text
  PCO   PC + "Premise: (first sentence of the TMDB overview, <= 200 chars)"
  FN    P + directors, cast and content flags as hard filters; genres ignored
  FH    FN + every intent genre (required and preferred) as a hard filter
  FB    FN + required genres hard, preferred genres as a boost (+0.05 cosine each)
  FB_PC FB on the PC vectors
Content flags: a closed list mirrored from TMDB keywords (FLAG_KEYWORDS).

Run: uv run python spikes/26-quality-signals/q7_content.py profile
     uv run python spikes/26-quality-signals/q7_content.py eval
"""

from __future__ import annotations

import json
import random
import re
import statistics
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Literal

SPIKE_DIR = Path(__file__).resolve().parent
REPO = SPIKE_DIR.parents[1]
S16 = REPO / "spikes" / "16-recommendation"
sys.path.insert(0, str(SPIKE_DIR))
sys.path.insert(0, str(S16))
sys.path.insert(0, str(REPO / "spikes" / "11-llm"))

from common import DATA, SPIKE16_DATA, read_jsonl  # noqa: E402
from enrich import SYSTEM as PROFILE_SYSTEM  # noqa: E402
from providers import OpenAIBackend, StructuredCaller  # noqa: E402
from rank_eval import JUDGE, QUERIES, UNDERSTAND, Judgement  # noqa: E402
from schemas_v1 import Profile, QueryIntent, profile_text  # noqa: E402

PRICE_IN, PRICE_OUT = 0.10, 0.50  # USD per 1M tokens, gpt-6-luna
MAX_USD = {"profile": 0.15, "eval": 0.15}
PER_REQUEST = 30
BOOST = 0.05
CONTENT_REQUESTS = [
    "an action movie that critics liked",
    "a heist movie",
    "something based on a true story",
    "a Christopher Nolan film",
    "a movie with Meryl Streep",
    "a time-travel movie",
    "a courtroom drama",
    "a Christmas movie for the family",
    "a sports underdog story",
    "a horror comedy",
]
SPORTS = {"boxing", "baseball", "basketball", "american football", "soccer", "ice hockey",
          "underdog", "football (soccer)", "tennis", "wrestling"}  # fmt: skip
TmdbGenre = Literal[
    "Action", "Adventure", "Animation", "Comedy", "Crime", "Documentary", "Drama", "Family",
    "Fantasy", "History", "Horror", "Music", "Mystery", "Romance", "Science Fiction",
    "TV Movie", "Thriller", "War", "Western",
]  # fmt: skip
Flag = Literal["based_on_true_story", "christmas", "time_travel", "heist", "courtroom", "sports"]


def kw(f: dict[str, Any], *words: str) -> bool:
    return any(w in k.lower() for k in f["keywords"] for w in words)


FLAG_KEYWORDS = {
    "based_on_true_story": lambda f: kw(f, "based on true story") or "biography" in f["keywords"],
    "christmas": lambda f: kw(f, "christmas"),
    "time_travel": lambda f: kw(f, "time travel"),
    "heist": lambda f: kw(f, "heist"),
    "courtroom": lambda f: kw(f, "courtroom"),
    "sports": lambda f: kw(f, "sport") or bool(SPORTS & {k.lower() for k in f["keywords"]}),
}
SELECT = {  # films that match each request, to make sure the pool can answer it
    CONTENT_REQUESTS[0]: lambda f: (
        "Action" in f["genres"] and ((f["rt"] or 0) >= 75 or (f["mc"] or 0) >= 65)
    ),
    CONTENT_REQUESTS[1]: FLAG_KEYWORDS["heist"],
    CONTENT_REQUESTS[2]: FLAG_KEYWORDS["based_on_true_story"],
    CONTENT_REQUESTS[3]: lambda f: "Christopher Nolan" in f["directors"],
    CONTENT_REQUESTS[4]: lambda f: "Meryl Streep" in f["cast"],
    CONTENT_REQUESTS[5]: FLAG_KEYWORDS["time_travel"],
    CONTENT_REQUESTS[6]: FLAG_KEYWORDS["courtroom"],
    CONTENT_REQUESTS[7]: lambda f: kw(f, "christmas") and "Family" in f["genres"],
    CONTENT_REQUESTS[8]: FLAG_KEYWORDS["sports"],
    CONTENT_REQUESTS[9]: lambda f: {"Horror", "Comedy"} <= set(f["genres"]),
}


class QueryIntentV2(QueryIntent):
    """Spike 16's v1 intent plus content fields (question 7c)."""

    genres_required: list[TmdbGenre]
    genres_preferred: list[TmdbGenre]
    directors: list[str]
    cast: list[str]
    content_flags: list[Flag]


UNDERSTAND_V2 = (
    UNDERSTAND
    + """
Content fields (facts about the film, only when the text asks for them; otherwise empty):
- genres_required: genres the film MUST have, only when the text insists ("only horror",
  "it has to be a western"); genres_preferred: genres the text names or clearly implies
  ("an action movie" -> Action; "a rom-com" -> Romance, Comedy). Never both for one genre.
- directors / cast: people named as director or actor, full names as usually credited.
- content_flags: from the allowed list only, when the text asks for that kind of story
  ("based on a true story" -> based_on_true_story, "a heist" -> heist, "a courtroom drama"
  -> courtroom, "sports" or "underdog team" -> sports, "time travel" -> time_travel,
  "Christmas" -> christmas)."""
)

_lock = threading.Lock()
spent = {"usd": 0.0, "in": 0, "out": 0, "calls": 0}


def track(res: Any, step: str) -> Any:
    with _lock:
        for a in res.attempts:
            spent["in"] += a.input_tokens
            spent["out"] += a.output_tokens
            spent["usd"] += a.input_tokens * PRICE_IN / 1e6 + a.output_tokens * PRICE_OUT / 1e6
            spent["calls"] += 1
        if spent["usd"] > MAX_USD[step]:
            raise SystemExit(f"budget guard: ${spent['usd']:.4f} > ${MAX_USD[step]}")
    return res


def film_rows() -> dict[int, dict[str, Any]]:
    """TMDB details joined with critic scores (signals.jsonl), keyed by TMDB ID."""
    sig = {m["id"]: m for m in read_jsonl(DATA / "signals.jsonl")}
    rows = {}
    for d in read_jsonl(DATA / "tmdb_details.jsonl"):
        if "error" in d:
            continue
        s = sig.get(d["id"], {})
        d["keywords"] = [k for k in d["keywords"] if "stinger" not in k]
        d["year"] = int((d.get("release_date") or "0")[:4] or 0)
        rows[d["id"]] = d | {"rt": s.get("rt"), "mc": s.get("mc")}
    return rows


def movie_text(m: dict[str, Any]) -> str:
    """Spike 16's enrich.py movie_text, without reviews."""
    lines = [
        f"Title: {m['title']} ({m['year']})",
        f"Runtime: {m['runtime']} min. Genres: {', '.join(m['genres'])}. "
        f"US certification: {m['cert_us'] or 'unknown'}.",
        f"Director: {', '.join(m['directors'][:2])}. Cast: {', '.join(m['cast'])}.",
        f"Tagline: {m['tagline']}" if m["tagline"] else "",
        f"Overview: {m['overview']}",
        f"Keywords: {', '.join(m['keywords'][:15])}",
    ]
    return "\n".join(x for x in lines if x)


def step_profile() -> None:
    rows = film_rows()
    corpus = json.loads((DATA / "gate_members_e.json").read_text("utf-8"))
    pool = {m["id"] for m in read_jsonl(SPIKE16_DATA / "pool_b_movies.jsonl")}
    rng = random.Random(26)
    picked: dict[int, str] = {}
    available = {}
    for request, rule in SELECT.items():
        matches = sorted(i for i in corpus if i in rows and i not in pool and rule(rows[i]))
        available[request] = len(matches)
        for i in rng.sample(matches, min(PER_REQUEST, len(matches))):
            picked.setdefault(i, request)
    out_path = DATA / "q7_profiles.jsonl"
    done = {r["id"] for r in read_jsonl(out_path)} if out_path.exists() else set()
    todo = [i for i in sorted(picked) if i not in done]
    print(f"{len(picked)} films picked, {len(todo)} to profile; matches in E: {available}")
    luna = StructuredCaller(OpenAIBackend("gpt-6-luna", "none"))

    def run(i: int) -> dict[str, Any]:
        res = track(luna.call("profile", PROFILE_SYSTEM, movie_text(rows[i]), Profile), "profile")
        return {
            "id": i,
            "picked_for": picked[i],
            "profile": res.parsed.model_dump() if res.parsed else None,
            "error": "" if res.parsed else (res.attempts[-1].error if res.attempts else "none"),
        }

    with ThreadPoolExecutor(max_workers=6) as pool_ex, out_path.open("a", encoding="utf-8") as f:
        for r in pool_ex.map(run, todo):
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    stats = {
        "matches_in_corpus_E_outside_spike16_pool": available,
        "picked": len(picked),
        "profiled_this_run": len(todo),
        "errors": sum(1 for r in read_jsonl(out_path) if r["error"]),
        "llm": dict(spent),
    }
    (SPIKE_DIR / "q7_profile_stats.json").write_text(json.dumps(stats, indent=2), "utf-8")
    print(json.dumps(stats, indent=2))


def first_sentence(text: str) -> str:
    m = re.match(r"(.+?[.!?])(\s|$)", text.strip())
    return (m.group(1) if m else text.strip())[:200]


def step_eval() -> None:
    import numpy as np
    from fastembed import TextEmbedding

    rows = film_rows()
    profiles: dict[int, Profile] = {}
    for r in read_jsonl(S16 / "pool_b_profiles.jsonl"):
        if r["variant"] == "base" and r["profile"]:
            profiles[r["id"]] = Profile(**r["profile"])
    n_old = len(profiles)
    for r in read_jsonl(DATA / "q7_profiles.jsonl"):
        if r["profile"]:
            profiles[r["id"]] = Profile(**r["profile"])
    ids = sorted(i for i in profiles if i in rows)
    films = [rows[i] | {"profile": profiles[i]} for i in ids]
    for f in films:
        f["flags"] = {name for name, rule in FLAG_KEYWORDS.items() if rule(f)}

    emb = TextEmbedding("BAAI/bge-small-en-v1.5", cache_dir=str(REPO / ".cache" / "fastembed"))

    def vecs(texts: list[str]) -> Any:
        v = np.array(list(emb.embed(texts, batch_size=64)), dtype=np.float32)
        return v / np.linalg.norm(v, axis=1, keepdims=True)

    def qvec(text: str) -> Any:
        v = np.array(next(iter(emb.query_embed(text))), dtype=np.float32)
        return v / np.linalg.norm(v)

    def content(f: dict[str, Any], premise: bool) -> str:
        parts = [profile_text(f["profile"]), f"Genres: {', '.join(f['genres'])}"]
        if f["keywords"]:
            parts.append(f"Keywords: {', '.join(f['keywords'][:10])}")
        if premise and f["overview"]:
            parts.append(f"Premise: {first_sentence(f['overview'])}")
        return " | ".join(parts)

    V = {
        "P": vecs([profile_text(f["profile"]) for f in films]),
        "PC": vecs([content(f, False) for f in films]),
        "PCO": vecs([content(f, True) for f in films]),
    }
    luna = StructuredCaller(OpenAIBackend("gpt-6-luna", "none"))
    requests = [("mood", q) for q in QUERIES] + [("content", q) for q in CONTENT_REQUESTS]
    rng = random.Random(26)
    details: list[dict[str, Any]] = []
    kids, teens = {"G", "PG"}, {"G", "PG", "PG-13"}

    for kind, q in requests:
        res = track(
            luna.call("understand", UNDERSTAND_V2, f"Text:\n<<<\n{q}\n>>>", QueryIntentV2), "eval"
        )
        it: QueryIntentV2 = res.parsed
        if it is None:
            raise SystemExit(f"intent failed for {q!r}")

        def base_ok(f: dict[str, Any], it: QueryIntentV2 = it) -> bool:
            p = f["profile"]
            return not (
                (it.max_runtime_minutes and (f["runtime"] or 999) > it.max_runtime_minutes)
                or (it.max_intensity and p.intensity > it.max_intensity)
                or (set(it.avoid) & set(p.content_warnings))
                or (it.year_min and f["year"] < it.year_min)
                or (it.year_max and f["year"] > it.year_max)
                or (it.audience == "kids" and f["cert_us"] not in kids)
                or (it.audience == "teens" and f["cert_us"] not in teens)
                or (it.original_languages and f["original_language"] not in it.original_languages)
            )

        def fields_ok(f: dict[str, Any], genres: str, it: QueryIntentV2 = it) -> bool:
            if not all(d in f["directors"] for d in it.directors):
                return False
            if not all(c in f["cast"] for c in it.cast):
                return False
            if not set(it.content_flags) <= f["flags"]:
                return False
            need = set(it.genres_required)
            if genres == "hard":
                need |= set(it.genres_preferred)
            return need <= set(f["genres"]) if genres != "none" else True

        qv = qvec(it.semantic_description)

        def top(
            vkey: str, keep: list[int], boost: bool = False, it: QueryIntentV2 = it, qv: Any = qv
        ) -> list[int]:
            if not keep:
                return []
            sims = V[vkey][keep] @ qv
            if boost:
                pref = set(it.genres_preferred)
                sims = sims + BOOST * np.array(
                    [len(pref & set(films[i]["genres"])) for i in keep], dtype=np.float32
                )
            order = np.argsort(-sims)[:5]
            return [films[keep[int(j)]]["id"] for j in order]

        base = [i for i, f in enumerate(films) if base_ok(f)]
        keep_n = [i for i in base if fields_ok(films[i], "none")]
        keep_h = [i for i in base if fields_ok(films[i], "hard")]
        keep_b = [i for i in base if fields_ok(films[i], "boost")]
        methods = {
            "P": top("P", base),
            "PC": top("PC", base),
            "PCO": top("PCO", base),
            "FN": top("P", keep_n),
            "FH": top("P", keep_h),
            "FB": top("P", keep_b, boost=True),
            "FB_PC": top("PC", keep_b, boost=True),
        }
        shown_ids = sorted({i for lst in methods.values() for i in lst})
        by_id = {f["id"]: f for f in films}
        judged: list[dict[int, int]] = []
        for _ in range(2):  # two blind passes with different shuffles: judge noise
            shown = [by_id[i] for i in shown_ids]
            rng.shuffle(shown)
            lines = []
            for m in shown:  # the same movie line as spike 16's judge()
                overview = re.sub(r"\s+", " ", m["overview"])[:300]
                lines.append(
                    f"- tmdb_id={m['id']} | {m['title']} ({m['year']}) | "
                    f"lang {m['original_language']} | {overview}"
                )
            jr = track(
                luna.call("judge", JUDGE, f"Request: {q}\n\nMovies:\n" + "\n".join(lines),
                          Judgement),
                "eval",
            )  # fmt: skip
            judged.append({j.tmdb_id: j.relevance for j in jr.parsed.ratings} if jr.parsed else {})
        rel = {
            i: statistics.mean(r[i] for r in judged if i in r)
            for i in shown_ids
            if any(i in r for r in judged)
        }
        both = [i for i in shown_ids if all(i in r for r in judged)]
        flips = sum(1 for i in both if judged[0][i] != judged[1][i])
        genre_named = set(it.genres_required) | set(it.genres_preferred)
        removed_by_hard_genre = [
            i
            for i in shown_ids
            if genre_named and rel.get(i, 0) >= 1 and not genre_named <= set(by_id[i]["genres"])
        ]
        details.append({
            "kind": kind,
            "request": q,
            "intent_content": {k: getattr(it, k) for k in (
                "genres_required", "genres_preferred", "directors", "cast", "content_flags")},
            "semantic_description": it.semantic_description,
            "pool_after_prefilter": len(base),
            "pool_sizes": {"FN": len(keep_n), "FH": len(keep_h), "FB": len(keep_b)},
            "methods": methods,
            "relevance": {
                k: [rel.get(i) for i in v] for k, v in methods.items()
            },
            "judged_items": len(shown_ids),
            "judge_disagreements": flips,
            "relevant_lacking_named_genre": len(removed_by_hard_genre),
            "titles": {k: [f"{by_id[i]['title']} ({by_id[i]['year']})" for i in v]
                       for k, v in methods.items()},
        })  # fmt: skip
        print(f"[{kind}] {q[:50]:50} pool {len(base)} judged {len(shown_ids)} ${spent['usd']:.4f}")

    def mean_at5(kind: str, method: str) -> float | None:
        vals = []
        for d in details:
            if d["kind"] != kind:
                continue
            rels = d["relevance"][method]
            vals += [r if r is not None else 0.0 for r in rels] + [0.0] * (5 - len(rels))
        return round(statistics.mean(vals), 3) if vals else None

    names = ["P", "PC", "PCO", "FN", "FH", "FB", "FB_PC"]
    report: dict[str, Any] = {
        "pool": {"films": len(films), "spike16_pool": n_old, "new": len(films) - n_old},
        "requests": {"mood": len(QUERIES), "content": len(CONTENT_REQUESTS)},
        "relevance_at5": {k: {m: mean_at5(k, m) for m in names} for k in ("mood", "content")},
        "relevance_at5_note": "mean of two blind judge passes per item; a missing slot (fewer "
        "than 5 films left after filters) counts 0",
        "judge_disagreements": f"{sum(d['judge_disagreements'] for d in details)}/"
        f"{sum(d['judged_items'] for d in details)} items",
        "per_request": [
            {
                "kind": d["kind"],
                "request": d["request"],
                "intent_content": d["intent_content"],
                "pool_sizes": d["pool_sizes"],
                "relevance_sum_at5": {
                    m: round(sum(r or 0 for r in d["relevance"][m]), 1) for m in names
                },
                "relevant_lacking_named_genre": d["relevant_lacking_named_genre"],
                "top3_titles": {m: d["titles"][m][:3] for m in ("P", "PC", "FB")},
            }
            for d in details
        ],
        "llm": dict(spent),
    }
    details_json = json.dumps(details, indent=1, ensure_ascii=False)
    (DATA / "q7_details.json").write_text(details_json, encoding="utf-8")
    (SPIKE_DIR / "q7_report.json").write_text(
        json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    print(json.dumps({k: report[k] for k in ("pool", "relevance_at5", "judge_disagreements",
                                             "llm")}, indent=2))  # fmt: skip


if __name__ == "__main__":
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    {"profile": step_profile, "eval": step_eval}[sys.argv[1]]()
