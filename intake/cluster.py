"""Grouping at volume: three hundred complaints about one problem are one case.

Exact rewordings already share a case (same word set). This module catches the
rest: the same question asked with different filler, word forms or order.

A new complaint joins an open case only when all three hold:

1. **Same hard slots.** The time window and every number in the two questions
   are identical. "Last month" never merges with "last quarter".
2. **No distinctive word differs.** Every word one question has and the other
   lacks must be filler: common, and used across most domains. "Net revenue"
   never merges with "gross revenue": "net" may be frequent, but it lives in
   finance questions only. This is learned from the questions seen so far.
3. **Close in meaning.** Cosine similarity of the two question vectors is at
   least `thresholds.cluster_similarity`.

Vectors come from a Databricks-hosted embedding endpoint when `models.embedding`
is set, and otherwise from a local hashed bag of words and character trigrams.
Rules 1 and 2 hold either way, because embedding models rate "net revenue" and
"gross revenue" as near-identical and must not be trusted on that alone.

Only redacted text is read. Vectors and word counts hold no person.
"""
from __future__ import annotations

import hashlib
import math
import re

from core import util
from core.log import setting

DIM = 256
_TIME = set("today yesterday tomorrow week weekly month monthly quarter quarterly year yearly annual ytd mtd qtd last this next previous prior current past "
            "daily day q1 q2 q3 q4 h1 h2 fy january february march april may june july august september october november december "
            "jan feb mar apr jun jul aug sep sept oct nov dec monday tuesday wednesday thursday friday saturday sunday rolling trailing".split())
MIN_CORPUS = 40          # below this many questions, commonness cannot be judged and nothing is merged by similarity
COMMON_SHARE = 0.02      # a filler word appears in at least this share of questions ...
DOMAIN_SPREAD = 0.6      # ... and in at least this share of the domains seen


def slots(text: str) -> str:
    """The parts of a question that must match exactly: time words and numbers."""
    low = (text or "").lower()
    words = sorted(w for w in re.findall(r"[a-z][a-z0-9]*", low) if w in _TIME)
    numbers = sorted(re.findall(r"\d+(?:\.\d+)?", low))
    return " ".join(words + numbers)


def _h(token: str) -> tuple[int, float]:
    d = hashlib.blake2b(token.encode(), digest_size=4).digest()
    return int.from_bytes(d[:3], "big") % DIM, 1.0 if d[3] & 1 else -1.0


def local_vector(text: str, df: dict | None = None) -> list[float]:
    """A deterministic stand-in for an embedding: hashed words (weight 1) and character trigrams (weight 0.4).
    Words known to be filler in this workspace count for little, so "hi ... please" does not dilute a match."""
    v = [0.0] * DIM
    toks = [t for t in util.tokens(text) if t not in _TIME]
    heavy = distinctive(set(toks), df) if df else set(toks)
    for t in toks:
        weight = 1.0 if t in heavy else 0.15
        i, sign = _h("w:" + t)
        v[i] += sign * weight
        padded = f"^{t}$"
        for k in range(len(padded) - 2):
            i, sign = _h("c:" + padded[k:k + 3])
            v[i] += weight * 0.4 * sign / max(1, len(padded) - 2)
    norm = math.sqrt(sum(x * x for x in v)) or 1.0
    return [round(x / norm, 4) for x in v]


def vector(text: str, cfg=None, platform=None, df: dict | None = None) -> list[float]:
    endpoint = (cfg.get("models.embedding") if cfg else None) or ""
    if endpoint and platform is not None and cfg.flag("hosted_models") and hasattr(platform, "embed"):
        try:
            got = platform.embed([text], endpoint)
            if got and got[0]:
                norm = math.sqrt(sum(x * x for x in got[0])) or 1.0
                return [round(x / norm, 5) for x in got[0]]
        except Exception:
            pass                      # the local vector is always available
    return local_vector(text, df)


def cosine(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b)) if len(a) == len(b) else 0.0


def learn_words(store, questions: list[tuple[str, str]]) -> None:
    """Keep, per word, how many questions and which domains it appears in. One row, updated once per intake run."""
    if not questions:
        return
    df = setting(store, "cluster.words", None) or {"_n": 0, "_domains": []}
    domains = set(df.get("_domains") or [])
    for q, domain in questions:
        df["_n"] += 1
        domains.add(domain or "")
        for t in set(util.tokens(q)):
            entry = df.get(t) or [0, []]
            entry[0] += 1
            if (domain or "") not in entry[1]:
                entry[1].append(domain or "")
            df[t] = entry
    df["_domains"] = sorted(domains)
    if len(df) > 6000:                 # keep the row bounded: drop words seen once
        df = {k: v for k, v in df.items() if k.startswith("_") or v[0] > 1}
    store.upsert("settings", {"key": "cluster.words", "value": df, "updated_by": "intake", "updated_at": util.iso()})


def distinctive(tokens: set[str], df: dict) -> set[str]:
    """Words that carry meaning. A word is filler only if it is common AND turns up across most domains:
    "net" may be frequent, but it lives in finance questions only, so it stays distinctive."""
    n, domains = df.get("_n", 0), max(1, len(df.get("_domains") or []))
    out = set()
    for t in tokens:
        if t in _TIME:
            continue
        count, where = df.get(t) or [0, []]
        if count / max(n, 1) < COMMON_SHARE or len(where) / domains < DOMAIN_SPREAD:
            out.add(t)
    return out


def find(store, cfg, question: str, domain: str | None, platform=None) -> tuple[dict, float] | None:
    """The open cluster this question belongs to, with the similarity, or None."""
    df = setting(store, "cluster.words", None) or {}
    if df.get("_n", 0) < MIN_CORPUS or len(df.get("_domains") or []) < 3:
        return None
    mine, my_slots = set(util.tokens(question)), slots(question)
    v, best = None, None
    for c in store.select("clusters", {"open": True, "slots": my_slots}):
        if (c["domain"] or "") != (domain or ""):
            continue
        theirs = set(c["tokens"] or [])
        if distinctive(mine ^ theirs, df):
            continue
        v = v or vector(question, cfg, platform, df)
        sim = cosine(v, c["centroid"] or [])
        if sim >= cfg.threshold("cluster_similarity", 0.8) and (best is None or sim > best[1]):
            best = (c, round(sim, 3))
    return best


def start(store, cfg, case_id: str, question: str, domain: str | None, platform=None) -> None:
    store.insert("clusters", {"cluster_id": util.new_id("clu"), "case_id": case_id, "domain": domain or "", "slots": slots(question), "tokens": sorted(set(util.tokens(question))),
                              "centroid": vector(question, cfg, platform, setting(store, "cluster.words", None)), "members": 1, "joined_by_similarity": 0, "open": True, "updated_at": util.iso()})


def absorb(store, cluster: dict, question_vector: list[float] | None = None) -> None:
    """A complaint joined: move the centroid toward it (running mean), so the cluster follows its members."""
    n, c = cluster["members"] or 1, cluster["centroid"] or []
    if question_vector and len(question_vector) == len(c):
        mixed = [(x * n + y) / (n + 1) for x, y in zip(c, question_vector)]
        norm = math.sqrt(sum(x * x for x in mixed)) or 1.0
        c = [round(x / norm, 5) for x in mixed]
    store.update("clusters", {"cluster_id": cluster["cluster_id"]}, {"members": n + 1, "joined_by_similarity": (cluster["joined_by_similarity"] or 0) + 1, "centroid": c, "updated_at": util.iso()})


def close(store, case_id: str) -> None:
    store.update("clusters", {"case_id": case_id}, {"open": False, "updated_at": util.iso()})
