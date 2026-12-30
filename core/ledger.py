"""The Trust Ledger: how much each asset can be trusted, and where demand meets low trust.

The ledger proposes and never writes. A certification or deprecation is a
suggestion to the asset's owner. Everything here is team level or coarser.
"""
from __future__ import annotations

import math
from datetime import timedelta

from board.cases import domain_of
from core import approvals, util
from core.log import activity

PRIOR = 4.0


def _period(store, start: str, end: str) -> dict:
    turns = store.select("turns_redacted", {"time": (">=", start)}, columns=["turn_id", "time", "cited_assets", "agent", "domain"])
    turns = [t for t in turns if t["time"] < end]
    scores = {s["turn_id"]: s["satisfaction"] for s in store.select("scores", columns=["turn_id", "satisfaction"])}
    per_asset: dict[str, list[tuple[float, float, str]]] = {}
    by_domain: dict[str, list[float]] = {}
    everything = []
    for t in turns:
        s = scores.get(t["turn_id"])
        assets = list(t["cited_assets"] or []) + ([t["agent"]] if t["agent"] else [])
        if s is None or not assets:
            continue
        everything.append(s)
        by_domain.setdefault(t["domain"] or "unknown", []).append(s)
        for a in assets:     # blame is spread evenly across everything the answer used
            per_asset.setdefault(a, []).append((s, 1 / len(assets), t["domain"] or "unknown"))
    g = sum(everything) / len(everything) if everything else 0.72
    out = {}
    for asset, rows in per_asset.items():
        w = sum(r[1] for r in rows)
        raw = sum(r[0] * r[1] for r in rows) / w
        dom = max({r[2] for r in rows}, key=lambda d: sum(1 for r in rows if r[2] == d))
        hard = sum(by_domain[dom]) / len(by_domain[dom])            # how hard the topic is
        adjusted = min(1.0, max(0.0, raw - hard + g))
        trust = (adjusted * w + g * PRIOR) / (w + PRIOR)
        half = 1.64 * math.sqrt(max(trust * (1 - trust), 1e-6) / (w + PRIOR))
        out[asset] = {"trust": round(trust, 3), "low": round(max(0.0, trust - half), 3), "high": round(min(1.0, trust + half), 3),
                      "volume": len(rows), "domain": dom}
    return out


def compute(store, cfg, platform=None, days: int = 14) -> dict:
    now = util.now()
    end, mid, start = util.iso(now), util.iso(now - timedelta(days=days)), util.iso(now - timedelta(days=2 * days))
    current, previous = _period(store, mid, end), _period(store, start, mid)
    label = end[:10]
    store.delete("asset_trust", {"period": label})
    rows, alerts = [], []
    drop = cfg.threshold("trust_drop", 0.15)
    changes = {}
    if platform is not None:
        for c in platform.changes(start):
            changes.setdefault(c.get("asset"), []).append(c)
    for asset, v in current.items():
        prev = previous.get(asset)
        trend = round(v["trust"] - prev["trust"], 3) if prev else 0.0
        kind = "agent" if asset.startswith("agent:") else "table"
        rows.append({"trust_id": util.new_id("tr"), "asset": asset, "asset_type": kind, "domain": v["domain"] if kind == "table" else v["domain"],
                     "period": label, "trust": v["trust"], "low": v["low"], "high": v["high"], "volume": v["volume"], "trend": trend, "computed_at": end})
        if trend <= -drop and v["volume"] >= 5:
            near = sorted(changes.get(asset, []), key=lambda c: str(c.get("time")), reverse=True)[:1]
            alerts.append({"asset": asset, "trust": v["trust"], "trend": trend, "volume": v["volume"],
                           "change": {"type": near[0].get("change_type"), "time": util.iso(near[0]["time"]) if near[0].get("time") else None} if near else None})
    store.insert("asset_trust", rows)
    known = {a["asset"] for a in (store.get("settings", "ledger.alerts") or {"value": []})["value"]}
    for a in alerts:
        if a["asset"] not in known:
            approvals.alert(store, "trust_drop", f"Trust in {a['asset']} fell by {abs(a['trend']):.2f}" + (f", after a {a['change']['type']}" if a["change"] else ""), a["asset"])
    store.upsert("settings", {"key": "ledger.alerts", "value": alerts, "updated_by": "ledger", "updated_at": end})
    activity(store, "ledger", "ledger.computed", label, {"assets": len(rows), "alerts": len(alerts)})
    return {"assets": len(rows), "alerts": alerts, "period": label}


def demand_map(store, cfg, days: int = 30) -> list[dict]:
    """Domains by demand and trust: busy domains with low trust, and questions nothing answers."""
    floor = int(cfg.get("privacy.min_group_size", 5))
    turns = store.select("turns_redacted", {"time": (">=", util.ago(days=days))}, columns=["turn_id", "domain", "person_hash", "status", "cited_assets"])
    scores = {s["turn_id"]: s for s in store.select("scores", columns=["turn_id", "satisfaction", "low", "high"])}
    open_cases: dict[str, int] = {}
    for c in store.select("cases", columns=["domain", "state"]):
        if c["state"] not in ("close", "learn"):
            open_cases[c["domain"] or "unknown"] = open_cases.get(c["domain"] or "unknown", 0) + 1
    groups: dict[str, dict] = {}
    for t in turns:
        d = t["domain"] or domain_of(t["cited_assets"])
        g = groups.setdefault(d, {"domain": d, "demand": 0, "sum": 0.0, "scored": 0, "unanswered": 0, "people": set()})
        g["demand"] += 1
        g["people"].add(t["person_hash"])
        if t["status"] != "ok" or not t["cited_assets"]:
            g["unanswered"] += 1
        s = scores.get(t["turn_id"])
        if s:
            g["sum"] += s["satisfaction"]
            g["scored"] += 1
    out = []
    for g in groups.values():
        if len(g["people"]) < floor:
            continue    # small groups are hidden
        n = g["scored"] or 1
        trust = g["sum"] / n
        half = 1.64 * math.sqrt(max(trust * (1 - trust), 1e-6) / n)
        out.append({"domain": g["domain"], "demand": g["demand"], "trust": round(trust, 3), "low": round(max(0, trust - half), 3),
                    "high": round(min(1, trust + half), 3), "unanswered": g["unanswered"], "people": len(g["people"]), "open_cases": open_cases.get(g["domain"], 0)})
    return sorted(out, key=lambda r: -r["demand"])
