"""The living benchmark: thumbs-up answers and expert-verified corrections.

Each item is re-verified on a schedule and retired when the data moves.
"""
from __future__ import annotations

import re

from core import controls, util
from core.log import activity
from core.platform import asked

RELATIVE = re.compile(r"\b(last|this|current|previous|past|year to date|ytd|today|yesterday|recent)\b", re.I)


def add(store, question: str, value: float, source: str, assets=None) -> str | None:
    from core import privacy
    key = privacy.key(question)
    if not key or value is None:
        return None
    existing = store.select("benchmark", {"pattern_key": key}, limit=1)
    if existing:
        store.update("benchmark", {"benchmark_id": existing[0]["benchmark_id"]}, {"verified_value": value, "last_verified": util.iso(), "state": "active", "source": source})
        return existing[0]["benchmark_id"]
    bid = util.new_id("bm")
    store.insert("benchmark", {"benchmark_id": bid, "question": question, "pattern_key": key, "verified_value": value,
                               "verified_answer": None, "source": source, "assets": assets or [], "last_verified": util.iso(),
                               "time_sensitive": bool(RELATIVE.search(question)), "state": "active", "created_at": util.iso()})
    return bid


def harvest(store, cfg, platform, limit: int = 150) -> dict:
    """Thumbs-up answers that an independent check agrees with become benchmark items."""
    stats = {"considered": 0, "added": 0, "disagreed": 0}
    if not cfg.sim and not (cfg.flag("genie_code_task") or cfg.flag("metric_view_verifier")):
        stats["skipped"] = "no verifier route is switched on"
        return stats
    have = {b["pattern_key"] for b in store.select("benchmark", columns=["pattern_key"])}
    ups = [s["turn_id"] for s in store.select("signals", {"thumb": "up"})]
    tol = cfg.threshold("judge_tolerance", 0.02)
    cost = 0.0
    for turn in store.select("turns", {"turn_id": ("in", ups)}, order="time desc"):
        if stats["considered"] >= limit:
            break
        if turn["pattern_key"] in have or privacy_risk(turn["question"]):
            continue
        answer = util.extract_number(turn["answer"])
        if answer is None:
            continue
        stats["considered"] += 1
        have.add(turn["pattern_key"])
        question = asked(store, platform, turn)         # a follow-up is stored as the full question it stood for
        v = platform.verify(question.question, turn["time"], question)
        cost += v.cost
        if util.same_number(v.value, answer, tol) and not privacy_risk(question.question):
            add(store, question.question, v.value, "thumbs_up", turn["cited_assets"])
            stats["added"] += 1
        elif v.value is not None:
            stats["disagreed"] += 1
    activity(store, "benchmark", "benchmark.harvest", "", stats, cost)
    return stats


def privacy_risk(question: str) -> bool:
    from core import privacy
    return any(label != "NAME?" for _, _, label in privacy._spans(question or ""))


def reverify(store, cfg, platform, max_age_days: int = 7) -> dict:
    """Re-verify items on a schedule. An item whose figure moved is updated; one that cannot be verified is retired."""
    stats = {"checked": 0, "moved": 0, "retired": 0}
    cutoff = util.ago(days=max_age_days)
    tol = cfg.threshold("judge_tolerance", 0.02)
    for item in store.select("benchmark", {"state": "active"}):
        if (item["last_verified"] or "") > cutoff and not item["time_sensitive"]:
            continue
        if controls.stopped(store):
            break
        v = platform.verify(item["question"], None)
        stats["checked"] += 1
        if v.value is None:
            store.update("benchmark", {"benchmark_id": item["benchmark_id"]}, {"state": "retired"})
            stats["retired"] += 1
        else:
            if not util.same_number(v.value, item["verified_value"], tol):
                stats["moved"] += 1
            store.update("benchmark", {"benchmark_id": item["benchmark_id"]}, {"verified_value": v.value, "last_verified": util.iso()})
    activity(store, "benchmark", "benchmark.reverify", "", stats)
    return stats
