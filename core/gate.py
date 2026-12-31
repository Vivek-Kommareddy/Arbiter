"""The gate before any build stage: compliance, access grants, retention.

Every dependency must be cleared for the workspace's cloud and region, or have
a fallback. The gate reads config/compliance.<cloud>.yaml, which the compliance
owner fills in. It never guesses a clearance.
"""
from __future__ import annotations

from core.config import effective


def check(store, cfg) -> dict:
    cfg = effective(cfg, store)
    sheet = cfg.compliance()
    over = (store.get("settings", "compliance") or {"value": {}})["value"] if store is not None else {}
    phi = sheet.get("handles_phi", True) is not False
    rows, blocked = [], []
    for name, dep in (sheet.get("dependencies") or {}).items():
        cleared = (over.get("dependencies") or {}).get(name, dep.get("cleared"))
        cleared = cleared if cleared is True or cleared is False else None      # anything but a plain yes or no is no answer
        flag = dep.get("feature_flag")
        on = cfg.flag(flag) if flag else True
        fallback = dep.get("fallback") if dep.get("fallback") not in (None, "none") else None
        if not phi or cleared is True:
            status = "cleared"
        elif flag and not on:
            status = "off"          # switched off: its fallback is in use
        else:
            status = "blocked"      # switched on (or always on) and not cleared for this cloud and region
        if status == "blocked":
            blocked.append(name)
        rows.append({"dependency": name, "cleared": cleared, "flag": flag, "flag_on": on, "fallback": fallback, "status": status, "note": dep.get("note")})
    others = []
    for name, done in (sheet.get("other_checks") or {}).items():
        done = (over.get("other_checks") or {}).get(name, done)
        others.append({"check": name, "done": done is True})
    return {"cloud": cfg.cloud, "region": cfg.get("deployment.region"), "handles_phi": phi, "dependencies": rows, "other_checks": others,
            "reviewed_by": over.get("reviewed_by") or sheet.get("reviewed_by") or None, "reviewed_on": over.get("reviewed_on") or sheet.get("reviewed_on") or None,
            "recorded_by": over.get("recorded_by"), "recorded_at": over.get("recorded_at"),
            "blocked": blocked, "passed": not blocked and all(o["done"] for o in others),
            "summary": "Every dependency is cleared or has a fallback." if not blocked and all(o["done"] for o in others)
            else "Not passed: " + ", ".join(blocked + [o["check"] for o in others if not o["done"]])}
