"""Auditor — are our verdicts right?

Draws closed cases at random for a second human look, plants known-bad test cases and
tracks how often people overturn verdicts. Read-only; it reports to the
operations console. A planted case the system misses is an alarm about the system.
"""
from __future__ import annotations

import math
import random

from board.cases import open_case
from core import approvals, learning, stats, util
from core.config import effective
from core.log import activity, setting

NAME, VERSION = "auditor", "2"
NEAR = 0.1          # a confidence this close above the review threshold only just skipped review


def plant(store, cfg, platform=None) -> str | None:
    """Inject a known-bad case: a benchmark question with a deliberately wrong answer."""
    items = store.select("benchmark", {"state": "active"}, order="last_verified desc")
    planted_keys = {c["pattern_key"] for c in store.select("cases", {"planted": True})}
    item = next((i for i in items if i["pattern_key"] not in planted_keys and i["verified_value"]), None)
    if item is None:
        return None
    wrong = item["verified_value"] * 1.27
    shown = f"{wrong:,.1f}" if abs(wrong) < 1000 else f"{wrong:,.0f}"
    turn = {"turn_id": util.new_id("planted"), "time": util.iso(), "conversation_id": util.new_id("planted-conv"), "channel": "arbiter",
            "person_hash": None, "team": "arbiter", "question": item["question"], "answer": f"The figure was {shown}.",
            "cited_assets": item["assets"] or [], "tools": [], "agent": None, "sql": None, "status": "ok", "error": None,
            "duration_ms": None, "pattern_key": item["pattern_key"], "ingested_at": util.iso()}
    store.insert("turns", turn)
    store.insert("signals", {"turn_id": turn["turn_id"], "thumb": "down", "thumb_time": util.iso(), "impact_tier": 0, "follow_ups": 0})
    case_id, _ = open_case(store, turn, "planted", planted=True, expected="not_correct", actor=NAME)
    return case_id


def sample(store, cfg, share: float = 0.1, minimum: int = 3, rng: random.Random | None = None) -> list[str]:
    """Draw closed cases for a second human look, at random, from the verdicts no person has read.

    Each run draws once from the cases closed since the last one. Half of the places go to verdicts that only just
    cleared the review threshold, where mistakes are likelier. The chance each one had is kept, so that the sample can
    speak for all of them. A case has one draw: passing over it today does not give it a second chance tomorrow."""
    rng, now = rng or random.SystemRandom(), util.iso()
    since = setting(store, "audit.until", None) or ""
    # A case still being closed belongs to a later draw. One that has been stuck for two days does not hold up the rest.
    closing = [c["closed_at"] for c in store.select("cases", {"state": "close"}) if c["closed_at"] and not c["planted"] and c["closed_at"] > util.ago(days=2)]
    until = min([now, *closing])
    drawn = {s["verdict_id"] for s in store.select("audit_samples", columns=["verdict_id"])}
    current = {v["case_id"]: v for v in store.select("verdicts", {"superseded": False}) if v["skipped_review"] and not v["reviewer"] and v["verdict_id"] not in drawn}
    edge = cfg.threshold("review_confidence", 0.7) + NEAR
    bands: dict[str, list[dict]] = {"near": [], "clear": []}
    for c in store.select("cases", {"state": "learn"}, order="closed_at asc,case_id asc"):
        if not c["planted"] and c["case_id"] in current and since < (c["closed_at"] or "") <= until:
            bands["near" if current[c["case_id"]]["confidence"] < edge else "clear"].append(current[c["case_id"]])
    total = sum(map(len, bands.values()))
    want, picked = min(total, max(minimum, math.ceil(total * share))), []       # a band that holds anything has at least one place
    for name, places in (("near", want - want // 2), ("clear", want // 2)):
        other = len(bands["clear" if name == "near" else "near"])
        rows = bands[name]
        take = min(len(rows), max(places, want - other, 1))
        for v in rng.sample(rows, take):
            picked.append({"sample_id": "smp_" + v["verdict_id"], "verdict_id": v["verdict_id"], "case_id": v["case_id"], "stratum": name,
                           "probability": take / len(rows), "drawn_at": now, "outcome": None, "decided_at": None})
    store.insert("audit_samples", picked)
    store.update_setting("audit.until", lambda _: until, NAME)
    waiting = [r["case_id"] for r in _outcomes(store) if not r["outcome"]]
    store.update_setting("audit.queue", lambda q: list(dict.fromkeys((q or []) + waiting)), NAME)
    return [r["case_id"] for r in picked]


def _outcomes(store, days: int = 90) -> list[dict]:
    """The samples of the last months with what the second look said: confirmed, overturned, or None while nobody has decided."""
    rows = store.select("audit_samples", {"drawn_at": (">=", util.ago(days=days))})
    seen = {v["verdict_id"]: v for v in store.select("verdicts", {"verdict_id": ("in", [r["verdict_id"] for r in rows])})} if rows else {}
    out = []
    for r in rows:
        v = seen.get(r["verdict_id"]) or {}
        said = v.get("review_outcome") if v.get("review_outcome") in ("confirmed", "overturned") else None
        out.append({**r, "outcome": r["outcome"] or said, "decided_at": r["decided_at"] or (v.get("reviewed_at") if said else None), "new": bool(said and not r["outcome"])})
    return out


def escapes(store, cfg) -> dict:
    """How many of the verdicts that skipped review are wrong, estimated from the random second looks alone."""
    rows, target = _outcomes(store), cfg.threshold("escape_target", learning.ESCAPE_TARGET)
    decided = [r for r in rows if r["outcome"]]
    e = learning.weighted_rate([(r["outcome"] == "overturned", 1 / r["probability"]) for r in decided])
    return {"sampled": len(rows), "decided": len(decided), "wrong": e["wrong"], "rate": e["rate"] if decided else None, "low": e["lower"], "high": e["upper"], "target": target,
            "needs": max(0, stats.needed(target, e["wrong"]) - len(decided)) if e["upper"] > target else 0}


def report(store, cfg) -> dict:
    """`overturn_rate` is about every verdict a person read, and most of those were picked because they looked doubtful.
    `escapes` is about the verdicts nobody was going to read, and is the one that says how good the rules are."""
    cfg = effective(cfg, store)
    since = util.ago(days=30)
    reviewed = [v for v in store.select("verdicts") if v["reviewer"] and v["review_outcome"] in ("confirmed", "overturned") and (v["reviewed_at"] or "") >= since and v["rule"] != "human_review"]
    overturned = [v for v in reviewed if v["review_outcome"] == "overturned"]
    rate = len(overturned) / len(reviewed) if reviewed else 0.0
    planted = store.select("cases", {"planted": True})
    done = [c for c in planted if c["state"] in ("close", "learn")]
    caught = [c for c in done if "caught" in (c["note"] or "")]
    by_rule: dict[str, dict] = {}
    for v in reviewed:
        r = by_rule.setdefault(v["rule"], {"rule": v["rule"], "reviewed": 0, "overturned": 0})
        r["reviewed"] += 1
        r["overturned"] += v["review_outcome"] == "overturned"
    missed = escapes(store, cfg)
    out = {"reviewed": len(reviewed), "overturned": len(overturned), "overturn_rate": round(rate, 3), "overturn_low": round(stats.lower(len(overturned), len(reviewed)), 3),
           "overturn_alarm": len(reviewed) >= 5 and stats.lower(len(overturned), len(reviewed)) > cfg.threshold("overturn_alarm", 0.2),
           "escape_alarm": missed["decided"] >= 5 and missed["low"] > missed["target"], "escapes": missed,
           "planted": len(planted), "planted_done": len(done), "planted_caught": len(caught), "planted_missed": len(done) - len(caught),
           "by_rule": sorted(by_rule.values(), key=lambda r: -r["reviewed"]), "second_look_queue": setting(store, "audit.queue", []) or []}
    out["alarm"] = out["overturn_alarm"] or out["escape_alarm"]
    return out


def run(store, cfg, platform=None) -> dict:
    sample(store, effective(cfg, store))
    for r in _outcomes(store):
        if r["new"]:
            store.update("audit_samples", {"sample_id": r["sample_id"]}, {"outcome": r["outcome"], "decided_at": r["decided_at"]})
    out = report(store, cfg)
    if out["overturn_alarm"]:
        approvals.alert(store, "overturn_rate", f"People overturned {out['overturn_rate']:.0%} of reviewed verdicts in 30 days. The rules need tuning.")
    if out["escape_alarm"]:
        e = out["escapes"]
        approvals.alert(store, "overturn_rate", f"At least {e['low']:.1%} of the verdicts that skip review are wrong, and the target is {e['target']:.0%}: {e['wrong']} of {e['decided']} random second looks overturned one.")
    activity(store, NAME, "auditor.run", "", {k: out[k] for k in ("reviewed", "overturned", "overturn_rate", "planted_caught", "planted_missed")} | {"escapes": out["escapes"]})
    return out
