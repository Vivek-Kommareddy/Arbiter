"""Sentinel — what changed in the world?

Watches table changes, pipeline runs, published ontology pages and edited agent
instructions. When something changes it reruns the benchmark questions that
touch it, before anyone asks. Read-only; it only triggers checks.
"""
from __future__ import annotations

from agents.base import Ctx, rerun
from board.cases import open_case
from core import controls, privacy, util
from core.config import effective
from core.log import activity, setting

NAME, VERSION = "sentinel", "1"


def run(store, cfg, platform) -> dict:
    cfg = effective(cfg, store)
    mark = setting(store, "sentinel.watermark")
    changes = platform.changes(mark)
    stats = {"changes": len(changes), "checked": 0, "failed": 0, "cases": 0, "pending": 0}
    if not changes:
        activity(store, NAME, "sentinel.run", "", stats)
        return stats
    items = store.select("benchmark", {"state": "active"})
    blocked = controls.reruns_allowed(store, cfg)
    cost = 0.0
    for change in changes:
        touching = [i for i in items if change["asset"] in (i["assets"] or [])]
        activity(store, NAME, "sentinel.change", change["asset"], {"type": change.get("change_type"), "benchmark_items": len(touching), "time": change["time"]})
        if blocked:
            stats["pending"] += len(touching)
            continue
        for item in touching[:10]:
            shell = {"case_id": f"sentinel:{change['asset']}", "turn_id": "", "pattern_key": item["pattern_key"]}
            ctx = Ctx(store, cfg, platform, shell)
            r = rerun(ctx, item["question"], item["verified_value"], "sentinel", "original")
            cost += r["cost"]
            stats["checked"] += 1
            if r["judge"] != "fail":
                continue
            stats["failed"] += 1
            # A benchmark answer broke after a change: open a case before a person finds it.
            a = r["answer"]
            turn = {"turn_id": util.new_id("sentinel"), "time": util.iso(), "conversation_id": util.new_id("sentinel-conv"), "channel": "arbiter",
                    "person_hash": None, "team": "arbiter", "question": item["question"], "answer": a.text or "", "cited_assets": a.cited_assets or item["assets"],
                    "tools": [], "agent": a.agent, "sql": None, "status": a.status, "error": a.error, "duration_ms": None,
                    "pattern_key": item["pattern_key"], "ingested_at": util.iso()}
            store.insert("turns", turn)
            store.insert("signals", {"turn_id": turn["turn_id"], "impact_tier": 0, "follow_ups": 0})
            _, what = open_case(store, turn, "sentinel", actor=NAME)
            stats["cases"] += what == "opened"
    store.upsert("settings", {"key": "sentinel.watermark", "value": changes[-1]["time"], "updated_by": NAME, "updated_at": util.iso()})
    activity(store, NAME, "sentinel.run", "", stats, cost)
    return stats
