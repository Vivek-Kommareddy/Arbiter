"""Auditor — are our verdicts right?

Samples closed cases for a second human look, plants known-bad test cases and
tracks how often people overturn verdicts. Read-only; it reports to the
operations console. A planted case the system misses is an alarm about the system.
"""
from __future__ import annotations

from board.cases import open_case
from core import approvals, util
from core.config import effective
from core.log import activity, setting

NAME, VERSION = "auditor", "1"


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


def sample(store, cfg, share: float = 0.1, minimum: int = 3) -> list[str]:
    """Closed cases chosen for a second human look."""
    queue = setting(store, "audit.queue", []) or []
    seen = set(queue) | {v["case_id"] for v in store.select("verdicts") if v["reviewer"]}
    closed = [c for c in store.select("cases", {"state": "learn"}, order="closed_at desc") if not c["planted"] and c["case_id"] not in seen]
    want = max(minimum, int(len(closed) * share)) - len(queue)
    picked = [c["case_id"] for i, c in enumerate(closed) if i % max(1, len(closed) // max(want, 1)) == 0][:max(want, 0)]
    queue = queue + picked
    store.upsert("settings", {"key": "audit.queue", "value": queue, "updated_by": NAME, "updated_at": util.iso()})
    return picked


def report(store, cfg) -> dict:
    cfg = effective(cfg, store)
    since = util.ago(days=30)
    reviewed = [v for v in store.select("verdicts") if v["reviewer"] and v["review_outcome"] and (v["reviewed_at"] or "") >= since and v["rule"] != "human_review"]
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
    out = {"reviewed": len(reviewed), "overturned": len(overturned), "overturn_rate": round(rate, 3),
           "alarm": bool(reviewed) and len(reviewed) >= 5 and rate > cfg.threshold("overturn_alarm", 0.2),
           "planted": len(planted), "planted_done": len(done), "planted_caught": len(caught), "planted_missed": len(done) - len(caught),
           "by_rule": sorted(by_rule.values(), key=lambda r: -r["reviewed"]), "second_look_queue": setting(store, "audit.queue", []) or []}
    return out


def run(store, cfg, platform=None) -> dict:
    sample(store, cfg)
    out = report(store, cfg)
    if out["alarm"]:
        approvals.alert(store, "overturn_rate", f"People overturned {out['overturn_rate']:.0%} of reviewed verdicts in 30 days. The rules need tuning.")
    activity(store, NAME, "auditor.run", "", {k: out[k] for k in ("reviewed", "overturned", "overturn_rate", "planted_caught", "planted_missed")})
    return out
