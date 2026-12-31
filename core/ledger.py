"""The Trust Ledger: how much each asset can be trusted, and where demand meets low trust.

Two different things can go wrong, and they are reported apart. A subject area falls when its answers fail more often
than they did. A table falls when answers that use it fail more often than its area explains: that one points at the
table. Both count the answers people reacted to, and nothing is said until chance is ruled out.

The ledger proposes and never writes. A certification or deprecation is a
suggestion to the asset's owner. Everything here is team level or coarser.
"""
from __future__ import annotations

import math
from collections import Counter
from datetime import timedelta

from board.cases import domain_of
from core import approvals, effect, stats, util
from core.log import activity

PRIOR = 4.0             # an asset starts as trusted as its area, and an area as the workspace: worth this many answers
MIN_VOLUME = 5          # answers people reacted to, in each period, before a fall can be reported
FALSE_ALARMS = 0.02     # the share of reported falls that may be chance each time the ledger is computed. It is computed every day, so it is kept low


def _rows(store, start: str, end: str) -> list[dict]:
    """Every answer of a period with what it used, how satisfied people were, and whether it failed (None: nobody reacted)."""
    turns = [t for t in store.select("turns_redacted", {"time": (">=", start)}, columns=["turn_id", "time", "cited_assets", "agent", "domain", "person_hash", "conversation_id", "pattern_key"], order="time asc") if t["time"] < end]
    scores = {s["turn_id"]: s for s in store.select("scores", columns=["turn_id", "satisfaction", "basis"])}
    return [{"time": t["time"], "domain": t["domain"] or "unknown", "voice": (t["person_hash"] or t["conversation_id"] or t["turn_id"], t["pattern_key"]), "assets": sorted({*(t["cited_assets"] or []), *([t["agent"]] if t["agent"] else [])}),
             "satisfaction": scores[t["turn_id"]]["satisfaction"], "failed": effect.outcome(scores[t["turn_id"]]["basis"])}
            for t in turns if t["turn_id"] in scores and scores[t["turn_id"]]["satisfaction"] is not None]


def _trust(rows: list[dict]) -> dict:
    """How far each asset can be trusted: the satisfaction with answers that use it, shared between the assets of an answer
    and drawn towards the area while there are few. It is not corrected for the area: when all of an area fails, all of
    its tables show it. The range is as wide as the number of people's reactions makes it."""
    rows = [r for r in rows if r["assets"]]
    mean = sum(r["satisfaction"] for r in rows) / len(rows) if rows else 0.0
    area: dict[str, list[float]] = {}
    per_asset: dict[str, list[dict]] = {}
    for r in rows:
        area.setdefault(r["domain"], []).append(r["satisfaction"])
        for a in r["assets"]:
            per_asset.setdefault(a, []).append(r)
    level = {d: (sum(v) + mean * PRIOR) / (len(v) + PRIOR) for d, v in area.items()}
    out = {}
    for asset, used in per_asset.items():
        dom = Counter(r["domain"] for r in used).most_common(1)[0][0]
        w = sum(1 / len(r["assets"]) for r in used)
        trust = (sum(r["satisfaction"] / len(r["assets"]) for r in used) + level[dom] * PRIOR) / (w + PRIOR)
        heard = sum(r["failed"] is not None for r in used)
        low, high = stats.binom_interval(min(1.0, trust) * heard, heard, 0.1)
        out[asset] = {"trust": round(trust, 3), "low": round(low, 3), "high": round(high, 3), "volume": len(used), "domain": dom}
    return out


def falls(rows: list[dict], middle: str, least: float = 0.15) -> list[dict]:
    """The areas, and the tables within them, whose answers fail more often from `middle` on than before.

    An area is compared with itself. A table is compared with the rest of its area over the same time, by whichever rule
    explains the difference best, so an area-wide fall blames no table. A person counts once for a question and period.
    When two tables are used in the same answers, only the one that explains the fall without the other is named, and
    the other is listed `with` it."""
    def split(some):
        return tuple(effect.tally(r["failed"] for r in some if (r["time"] >= middle) == late) for late in (False, True))

    def rise(pair):
        return pair[1][0] / pair[1][1] - pair[0][0] / pair[0][1]

    heard = list({(r["time"] >= middle, tuple(r["assets"]), r.get("voice") or i): r for i, r in enumerate(rows) if r["failed"] is not None}.values())
    areas, tables = [], []
    for dom in sorted({r["domain"] for r in heard}):
        here = [r for r in heard if r["domain"] == dom]
        pair = split(here)
        if min(pair[0][1], pair[1][1]) >= MIN_VOLUME:
            areas.append({"kind": "area", "asset": dom, "domain": dom, "p": stats.rose(*pair), "rise": rise(pair), "volume": pair[1][1], "with": []})
        for asset in sorted({a for r in here for a in r["assets"]}):
            use = [r for r in here if asset in r["assets"]]
            one, rest = split(use), split([r for r in here if asset not in r["assets"]])
            if min(one[0][1], one[1][1], rest[0][1], rest[1][1]) >= MIN_VOLUME:
                tables.append({"kind": "table", "asset": asset, "domain": dom, "p": stats.rose_beyond(one, rest, FALSE_ALARMS), "rise": rise(one) - rise(rest), "volume": one[1][1], "with": [], "use": use, "rest": [r for r in here if asset not in r["assets"]]})
    found = [f for family in (areas, tables) for f, real in zip(family, stats.benjamini_hochberg([f["p"] for f in family], FALSE_ALARMS)) if real and f["rise"] >= least]
    out: list[dict] = []
    for f in sorted(found, key=lambda f: (f["kind"], f["p"], -f["rise"], f["asset"])):
        if f["kind"] == "table":
            for named in [o for o in out if o["kind"] == "table" and o["domain"] == f["domain"]]:
                alone, rest = split([r for r in f["use"] if named["asset"] not in r["assets"]]), split([r for r in f["rest"] if named["asset"] not in r["assets"]])
                if min(alone[0][1], alone[1][1], rest[0][1], rest[1][1]) < 1 or stats.rose_beyond(alone, rest, FALSE_ALARMS) > FALSE_ALARMS:
                    named["with"].append(f["asset"])
                    break
            else:
                out.append(f)
        else:
            out.append(f)
    return [{k: v for k, v in f.items() if k not in ("use", "rest")} for f in out]


def compute(store, cfg, platform=None, days: int = 14) -> dict:
    now = util.now()
    end, mid, start = util.iso(now), util.iso(now - timedelta(days=days)), util.iso(now - timedelta(days=2 * days))
    seen = _rows(store, start, end)
    current, previous = _trust([r for r in seen if r["time"] >= mid]), _trust([r for r in seen if r["time"] < mid])
    label = end[:10]
    store.delete("asset_trust", {"period": label})
    changes = {}
    if platform is not None:
        for c in platform.changes(start):
            changes.setdefault(c.get("asset"), []).append(c)
    trend = {a: round(v["trust"] - previous[a]["trust"], 3) if a in previous else 0.0 for a, v in current.items()}
    rows = [{"trust_id": util.new_id("tr"), "asset": asset, "asset_type": "agent" if asset.startswith("agent:") else "table", "domain": v["domain"], "period": label, "trust": v["trust"],
             "low": v["low"], "high": v["high"], "volume": v["volume"], "trend": trend[asset], "computed_at": end} for asset, v in current.items()]
    alerts = []
    for f in falls(seen, mid, cfg.threshold("trust_drop", 0.15)):
        near = sorted(changes.get(f["asset"], []), key=lambda c: str(c.get("time")), reverse=True)[:1]
        change = {"type": near[0].get("change_type"), "time": util.iso(near[0]["time"]) if near[0].get("time") else None} if near else None
        points = f"{f['rise'] * 100:.0f} points"
        message = f"Answers about {f['asset']} fail more often than in the period before, by {points}" if f["kind"] == "area" else \
            f"Answers that use {f['asset']} fail more often than in the period before, by {points} more than the rest of {f['domain']}"
        message += (f", used together with {', '.join(f['with'])}" if f["with"] else "") + (f", after a {change['type']}" if change else "")
        alerts.append({"kind": f["kind"], "asset": f["asset"], "domain": f["domain"], "trust": (current.get(f["asset"]) or {}).get("trust"), "trend": round(-f["rise"], 3),
                       "volume": f["volume"], "p_value": round(f["p"], 5), "with": f["with"], "change": change, "message": message + "."})
    store.insert("asset_trust", rows)
    known = {(a.get("kind"), a["asset"]) for a in (store.get("settings", "ledger.alerts") or {"value": []})["value"]}
    for a in alerts:
        if (a["kind"], a["asset"]) not in known:
            approvals.alert(store, "trust_drop", a["message"], a["asset"])
    store.update_setting("ledger.alerts", lambda _: alerts, "ledger")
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
