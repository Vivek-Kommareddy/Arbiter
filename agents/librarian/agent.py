"""Librarian — what have we learned?

Each night it merges the day's cases into patterns, retires patterns that no
longer hold, and writes a morning digest for owners. Patterns hold no raw
data: a pattern is a question signature, a verdict and a count.
"""
from __future__ import annotations

from core import util
from core.config import effective
from core.log import activity
from rules import precedents

NAME, VERSION = "librarian", "1"


def run(store, cfg, platform=None) -> dict:
    cfg = effective(cfg, store)
    retired = precedents.retire_stale(store)
    active = [p for p in store.select("precedents", {"state": "active"}) if p["scope"] != "metric" and not p["binding"]]      # a ruling is no settled case, and one on a metric no question signature

    # Merge similar settled cases into patterns: same domain, verdict and sub-cause.
    groups: dict[tuple, dict] = {}
    for p in active:
        k = (p["domain"] or "unknown", p["verdict"], p["sub_cause"] or "")
        g = groups.setdefault(k, {"domain": k[0], "verdict": k[1], "sub_cause": k[2] or None, "signatures": [], "cases": 0, "last_seen": ""})
        g["signatures"].append(p["pattern_key"])
        g["cases"] += p["case_count"] or 1
        g["last_seen"] = max(g["last_seen"], p["last_seen"] or "")
    patterns = sorted(groups.values(), key=lambda g: -g["cases"])
    for g in patterns:
        g["signatures"] = sorted(set(g["signatures"]))[:12]
    store.update_setting("memory.patterns", lambda _: patterns, NAME)

    # The morning digest, by owner. Counts only.
    since = util.ago(hours=24)
    cases = store.select("cases")
    digest: dict[str, dict] = {}
    for c in cases:
        owner = c["owner"] or c["domain"] or "unassigned"
        d = digest.setdefault(owner, {"owner": owner, "opened": 0, "closed": 0, "waiting_review": 0, "open": 0, "top": []})
        d["opened"] += (c["opened_at"] or "") >= since
        d["closed"] += (c["closed_at"] or "") >= since
        d["waiting_review"] += c["state"] == "review"
        if c["state"] not in ("close", "learn"):
            d["open"] += 1
            d["top"].append((c["priority"] or 0, c["case_id"], c["cause"] or "under investigation", c["domain"]))
    for d in digest.values():
        d["top"] = [{"case_id": cid, "cause": cause, "domain": dom, "priority": pr} for pr, cid, cause, dom in sorted(d["top"], reverse=True)[:3]]
    waiting = store.count("fixes", {"state": "awaiting_approval"})
    out = {"date": util.iso()[:10], "owners": sorted(digest.values(), key=lambda d: -d["open"]), "patterns": len(patterns),
           "retired": retired, "awaiting_approval": waiting}
    store.update_setting("digest.latest", lambda _: out, NAME)
    activity(store, NAME, "librarian.run", "", {"patterns": len(patterns), "retired": retired, "owners": len(digest)})
    return out
