"""System health: is Arbiter keeping up, and what is it costing?

Everything here is computed from tables Arbiter already writes (work, cases,
verdicts, turns, messages), so the numbers cannot drift from what happened.
`snapshot` is what the System health screen shows; `check` compares it with the
service targets in the configuration (`slo:`) and raises an alert on a breach.
"""
from __future__ import annotations

from collections import Counter
from datetime import timedelta

from core import approvals, util
from core.log import setting


def _pct(values: list[float], q: float) -> float | None:
    if not values:
        return None
    s = sorted(values)
    return round(s[min(len(s) - 1, int(q * (len(s) - 1) + 0.5))], 2)


def _minutes(a: str, b: str) -> float:
    return (util.parse_ts(b) - util.parse_ts(a)).total_seconds() / 60


def snapshot(store, cfg, hours: int = 24) -> dict:
    since, now = util.ago(hours=hours), util.now()
    hour = lambda ts: (ts or "")[:13]  # noqa: E731
    buckets = [util.iso(now - timedelta(hours=h))[:13] for h in range(hours - 1, -1, -1)]
    series = {b: {"hour": b, "responses": 0, "cases": 0, "worked": 0} for b in buckets}

    turns = store.select("turns_redacted", {"time": (">=", since)}, columns=["time"])      # by when the response was given
    for t in turns:
        if hour(t["time"]) in series:
            series[hour(t["time"])]["responses"] += 1
    cases = store.select("cases", columns=["case_id", "state", "opened_at", "turn_ids", "planted"])
    recent = [c for c in cases if (c["opened_at"] or "") >= since and not c["planted"]]
    for c in recent:
        if hour(c["opened_at"]) in series:
            series[hour(c["opened_at"])]["cases"] += 1

    work = store.select("work", columns=["state", "attempts", "duration_ms", "statements", "created_at", "updated_at", "not_before", "error", "subject", "work_id", "result"])
    states = Counter(w["state"] for w in work)
    done = [w for w in work if w["state"] == "done" and (w["updated_at"] or "") >= since]
    for w in done:
        if hour(w["updated_at"]) in series:
            series[hour(w["updated_at"])]["worked"] += 1
    queued = [w for w in work if w["state"] == "queued"]
    oldest = min((w["created_at"] for w in queued), default=None)
    moved = [w for w in done if w["statements"]]

    first: dict[str, str] = {}
    for v in store.select("verdicts", {"created_at": (">=", since)}, columns=["case_id", "created_at"], order="created_at asc"):
        first.setdefault(v["case_id"], v["created_at"])
    opened = {c["case_id"]: c["opened_at"] for c in cases}
    to_verdict = [_minutes(opened[cid], at) for cid, at in first.items() if cid in opened and opened[cid]]

    handoffs = store.select("messages", {"kind": "handoff", "time": (">=", since)}, columns=["payload"])
    held = sum(1 for m in handoffs if m["payload"].get("hold"))
    costs = [m["payload"].get("cost") or 0 for m in handoffs]
    members = sum(len(c["turn_ids"] or []) for c in recent)
    clusters = store.select("clusters", columns=["joined_by_similarity"])

    out = {
        "window_hours": hours,
        "intake": {"responses": len(turns), "per_hour_peak": max((s["responses"] for s in series.values()), default=0), "cases_opened": len(recent),
                   "complaints_grouped": members, "grouping_ratio": round(members / len(recent), 2) if recent else None,
                   "joined_by_similarity": sum(c["joined_by_similarity"] or 0 for c in clusters)},
        "queue": {"queued": states.get("queued", 0), "leased": states.get("leased", 0), "set_aside": states.get("dead", 0), "done": len(done),
                  "oldest_queued_minutes": round(_minutes(oldest, util.iso()), 1) if oldest else 0.0,
                  "retries": sum(max(0, (w["attempts"] or 1) - 1) for w in work if (w["updated_at"] or "") >= since),
                  "waiting_to_retry": sum(1 for w in queued if w["not_before"] and w["not_before"] > util.iso())},
        "latency": {"time_to_verdict_p50_minutes": _pct(to_verdict, 0.5), "time_to_verdict_p95_minutes": _pct(to_verdict, 0.95),
                    "work_p50_ms": _pct([w["duration_ms"] or 0 for w in moved], 0.5), "work_p95_ms": _pct([w["duration_ms"] or 0 for w in moved], 0.95)},
        "cost": {"investigations": len(handoffs), "per_investigation": round(sum(costs) / len(costs), 2) if costs else None, "total": round(sum(costs), 2),
                 "statements_p50": _pct([w["statements"] for w in moved], 0.5), "statements_p95": _pct([w["statements"] for w in moved], 0.95),
                 "held_for_person_share": round(held / len(handoffs), 3) if handoffs else None},
        "series": list(series.values()),
        "set_aside": [{"work_id": w["work_id"], "case_id": w["subject"], "attempts": w["attempts"], "error": w["error"], "since": w["updated_at"]} for w in work if w["state"] == "dead"][:50],
        "loadtest": setting(store, "loadtest.last", None),
    }
    out["targets"] = targets(cfg, out)
    return out


def targets(cfg, snap: dict) -> list[dict]:
    slo = cfg.get("slo") or {}
    rows = [
        ("Time to a verdict, 95th percentile", "minutes", slo.get("time_to_verdict_p95_minutes"), snap["latency"]["time_to_verdict_p95_minutes"], "max"),
        ("Oldest case waiting in the queue", "minutes", slo.get("oldest_queued_minutes"), snap["queue"]["oldest_queued_minutes"], "max"),
        ("Cases set aside after every retry failed", "cases", slo.get("set_aside_max"), snap["queue"]["set_aside"], "max"),
        ("Share of investigations held for a person", "share", slo.get("held_for_person_share_max"), snap["cost"]["held_for_person_share"], "max"),
        ("Peak responses in one hour, against the design rate", "per hour", slo.get("design_rate_per_hour"), snap["intake"]["per_hour_peak"], "max"),
    ]
    return [{"name": n, "unit": u, "target": t, "actual": a, "ok": None if a is None or t is None else a <= t} for n, u, t, a, _ in rows]


def check(store, cfg) -> dict:
    """Run by the hourly job: compare with the targets and alert once per breached target per day."""
    snap = snapshot(store, cfg)
    breached = [t for t in snap["targets"] if t["ok"] is False]
    told = setting(store, "health.alerted", {}) or {}
    today = util.iso()[:10]
    for t in breached:
        if told.get(t["name"]) != today:
            approvals.alert(store, "service_target", f"Service target missed: {t['name']} is {t['actual']} against a target of {t['target']} {t['unit']}.", "")
            told[t["name"]] = today
    if breached:
        store.upsert("settings", {"key": "health.alerted", "value": told, "updated_by": "health", "updated_at": util.iso()})
    return {"breached": [t["name"] for t in breached], "queue": snap["queue"], "latency": snap["latency"]}
