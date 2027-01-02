"""System health: is Arbiter keeping up, and what is it costing?

Everything here is computed from tables Arbiter already writes (work, cases,
verdicts, turns, messages), so the numbers cannot drift from what happened.
`snapshot` is what the System health screen shows; `check` compares it with the
service targets in the configuration (`slo:`) and raises an alert on a breach.
"""
from __future__ import annotations

from collections import Counter
from datetime import timedelta

from core import approvals, breaker, controls, queue, reconcile, util
from core.log import setting

NO_CHECKER = "no_checker"       # reruns may run and no checker may: somebody has to put that right
INVESTIGATED = 50                # statements: a queue item that sent more was an investigation, not a look at a case that waits
MOVING = ("open", "enrich", "investigate", "verdict", "act", "close")     # states a worker moves on without a person

def _amount(v, unit: str) -> str:
    return f"{v:.1%}".replace(".0%", "%") if unit == "share" else f"{v} {unit}"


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
    recent = [c for c in store.select("cases", {"opened_at": (">=", since)}, columns=["case_id", "opened_at", "turn_ids", "planted"]) if not c["planted"]]
    for c in recent:
        if hour(c["opened_at"]) in series:
            series[hour(c["opened_at"])]["cases"] += 1

    # Every attempt is one row in work_runs; the queue itself is one row per case.
    runs = store.select("work_runs", {"finished_at": (">=", since)}, columns=["subject", "result", "duration_ms", "statements", "finished_at"])
    done = [r for r in runs if r["result"] not in ("failed", "postponed")]
    postponed = sum(1 for r in runs if r["result"] == "postponed")
    for r in done:
        if hour(r["finished_at"]) in series:
            series[hour(r["finished_at"])]["worked"] += 1
    rows = store.group("work", ["kind", "state"])
    states = {s: sum(r["n"] for r in rows if r["state"] == s) for s in ("queued", "leased", "dead")}
    aside = {r["kind"]: r["n"] for r in rows if r["state"] == "dead"}
    queued = store.select("work", {"state": "queued"}, columns=["work_id", "kind", "subject", "not_before", "waiting_on", "created_at"])
    away = breaker.status(store)
    held_up = {w["subject"]: w for w in queued if w["waiting_on"] and w["kind"] == "advance"}          # cases waiting for something outside Arbiter, by name
    dead = store.select("work", {"state": "dead"}, order="updated_at desc", limit=50)

    # The oldest case that should be moving and is not. Measured on the cases, not on the queue, so cases that
    # were never queued (the workers are not running) and cases held by a dead worker both count.
    moving = store.select("cases", {"state": ("in", list(MOVING))}, columns=["case_id", "updated_at", "planted"])
    rows = {w["subject"]: "waits" if w["subject"] in held_up else w["state"] for w in store.select("work", {"subject": ("in", [c["case_id"] for c in moving])}, columns=["subject", "state"])} if moving else {}
    waiting = [c["updated_at"] for c in moving if rows.get(c["case_id"]) in (None, "queued", "leased") and c["updated_at"]]
    # A case parked for a person that has changed since it was parked (a fix was sent, a review landed) and has
    # not been picked up again is waiting too.
    parked = store.select("cases", {"state": ("in", ["review", "prove"])}, columns=["case_id", "state", "updated_at"])
    seen = {w["subject"]: w for w in store.select("work", {"subject": ("in", [c["case_id"] for c in parked])}, columns=["subject", "state", "seen"])} if parked else {}
    waiting += [c["updated_at"] for c in parked if c["updated_at"] and c["case_id"] not in held_up and (seen.get(c["case_id"]) is None or seen[c["case_id"]]["state"] in ("queued", "leased") or
                # Only a person moves a case on from review, so another complaint joining it there leaves nothing to pick up.
                (c["state"] == "prove" and seen[c["case_id"]]["state"] == "done" and seen[c["case_id"]]["seen"] != f"{c['state']}@{c['updated_at']}"))]
    # A case at the proof step with nothing left for anyone to decide or send, and still not closed, is stuck.
    proving = [c for c in parked if c["state"] == "prove"]
    pending = {f["case_id"] for f in store.select("fixes", {"case_id": ("in", [c["case_id"] for c in proving]), "state": ("in", ["drafted", "proving", "awaiting_approval", "approved", "sending", "failed", "check_at_target"])}, columns=["case_id"])} if proving else set()
    waiting += [c["updated_at"] for c in proving if c["case_id"] not in pending and c["updated_at"] and c["updated_at"] < util.ago(minutes=30)]
    oldest = min(waiting, default=None)
    longest = min((w["created_at"] for w in held_up.values() if w["created_at"]), default=None)
    last = setting(store, "reconcile.last", {}) or {}
    last_intake = next((a["time"] for a in store.select("activity_log", {"action": "intake.run"}, columns=["time", "detail"], order="time desc", limit=5)
                        if not (a["detail"] or {}).get("skipped")), None)

    first: dict[str, str] = {}
    for v in store.select("verdicts", {"created_at": (">=", since)}, columns=["case_id", "created_at"], order="created_at asc"):
        first.setdefault(v["case_id"], v["created_at"])
    earlier = {v["case_id"] for v in store.select("verdicts", {"case_id": ("in", list(first)), "created_at": ("<", since)}, columns=["case_id"])} if first else set()
    opened = {c["case_id"]: c["opened_at"] for c in store.select("cases", {"case_id": ("in", list(first))}, columns=["case_id", "opened_at"])} if first else {}
    took = {cid: _minutes(opened[cid], at) for cid, at in first.items() if cid not in earlier and opened.get(cid)}
    to_verdict = list(took.values())
    # An outage has its own alert. The cases it delayed count in the figure, but do not miss the target a second time.
    delayed = {r["subject"] for r in runs if r["result"] == "postponed"}

    handoffs = store.select("messages", {"kind": "handoff", "time": (">=", since)}, columns=["payload"])
    held = sum(1 for m in handoffs if m["payload"].get("hold"))
    costs = [m["payload"].get("cost") or 0 for m in handoffs]
    members = sum(len(c["turn_ids"] or []) for c in recent)
    clusters = store.select("clusters", {"updated_at": (">=", since)}, columns=["joined_by_similarity"])

    watching = store.select("fixes", {"state": "watching", "watch_until": ("<", util.iso())}, columns=["fix_id", "case_id", "watch_until"], order="watch_until asc")
    late = _minutes(watching[0]["watch_until"], util.iso()) / 60 if watching else 0.0
    worked = [w for w in done if (w["statements"] or 0) > INVESTIGATED]

    out = {
        "window_hours": hours,
        "intake": {"responses": len(turns), "per_hour_peak": max((s["responses"] for s in series.values()), default=0), "cases_opened": len(recent),
                   "complaints_grouped": members, "grouping_ratio": round(members / len(recent), 2) if recent else None,
                   "joined_by_similarity": sum(c["joined_by_similarity"] or 0 for c in clusters),
                   "minutes_since_last_run": round(_minutes(last_intake, util.iso()), 1) if last_intake else None, "ever_ran": bool(last_intake)},
        "queue": {"queued": states["queued"], "leased": states["leased"], "set_aside": states["dead"], "cases_set_aside": aside.get("advance", 0), "done": len(done), "waiting_cases": len(waiting),
                  "oldest_queued_minutes": round(_minutes(oldest, util.iso()), 1) if oldest else 0.0,
                  "retries": len(runs) - len(done) - postponed, "postponed": postponed, "waiting_on_a_dependency": len(held_up),
                  "longest_on_a_dependency_hours": round(_minutes(longest, util.iso()) / 60, 1) if longest else 0.0,
                  "waiting_to_retry": sum(1 for w in queued if w["not_before"] and w["not_before"] > util.iso())},
        "latency": {"time_to_verdict_p50_minutes": _pct(to_verdict, 0.5), "time_to_verdict_p95_minutes": _pct(to_verdict, 0.95),
                    "held_up_by_an_outage": len(delayed & set(took)), "time_to_verdict_p95_minutes_not_held_up": _pct([m for cid, m in took.items() if cid not in delayed], 0.95),
                    "work_p50_ms": _pct([w["duration_ms"] or 0 for w in worked], 0.5), "work_p95_ms": _pct([w["duration_ms"] or 0 for w in worked], 0.95)},
        "cost": {"investigations": len(handoffs), "per_investigation": round(sum(costs) / len(costs), 2) if costs else None, "total": round(sum(costs), 2),
                 "statements_p50": _pct([w["statements"] for w in worked], 0.5), "statements_p95": _pct([w["statements"] for w in worked], 0.95),
                 "held_for_person_share": util.share(held, len(handoffs))},
        "series": list(series.values()),
        "checks": _checks(store, cfg, sum(n for k, n in aside.items() if k != "advance")),
        "watches": {"ended_not_read": len(watching), "longest_hours": round(late, 1), "fixes": [f["fix_id"] for f in watching[:20]]},
        "waiting_for": [{"case_id": c, "on": w["waiting_on"], "label": breaker.DEPENDENCIES.get(w["waiting_on"], w["waiting_on"]), "since": w["created_at"]}
                        for c, w in sorted(held_up.items(), key=lambda x: x[1]["created_at"] or "")[:50]],
        "set_aside": [{"work_id": w["work_id"], "kind": w["kind"], "label": w["subject"], "case_id": w["subject"] if w["kind"] == "advance" else "", "attempts": w["attempts"], "error": w["error"], "error_ref": w["error_ref"], "since": w["updated_at"]} for w in dead],
        "dependencies": [{"name": d, "label": breaker.DEPENDENCIES.get(d, d), **b, "cases_waiting": sum(1 for w in held_up.values() if w["waiting_on"] == d)} for d, b in away.items()],
        "reconciler": {"last_run": last.get("at"), "repaired": last.get("repaired") or {}, "broken": last.get("broken") or {}, "overdue": reconcile.overdue(store)},
        "check_at_target": store.count("fixes", {"state": "check_at_target"}),
        "loadtest": setting(store, "loadtest.last", None),
    }
    out["targets"] = targets(cfg, out)
    return out


def _checks(store, cfg, aside: int) -> dict:
    """The benchmark questions the Sentinel still has to ask again, and why they wait."""
    from agents.sentinel import agent as sentinel
    left = sentinel.backlog(store)
    why = controls.reruns_allowed(store, cfg) if left["owed"] else None
    if left["owed"] and not why and store.count("work", {"kind": sentinel.KIND, "state": "queued", "waiting_on": queue.CHECKER}):
        why = NO_CHECKER
    return {**left, "waiting_on": why, "set_aside": aside}


ENOUGH = 20             # investigations in the window from which on their share says anything: of four, two held is no finding


def targets(cfg, snap: dict) -> list[dict]:
    slo, done = cfg.get("slo") or {}, snap["cost"].get("investigations")
    few = done is not None and done < ENOUGH
    # No reading is a miss, not a pass: intake that never ran, or is switched off, must not look healthy.
    age = snap["intake"]["minutes_since_last_run"] if snap["intake"]["ever_ran"] else 10 ** 6
    rows = [
        ("Minutes since intake last read the sources", "minutes", None if cfg.sim else slo.get("intake_age_minutes"), age),
        ("Time to a verdict, 95th percentile", "minutes", slo.get("time_to_verdict_p95_minutes"), snap["latency"]["time_to_verdict_p95_minutes_not_held_up"]),
        ("Oldest case waiting to be worked", "minutes", slo.get("oldest_queued_minutes"), snap["queue"]["oldest_queued_minutes"]),
        ("Longest a case has waited for something outside Arbiter", "hours", cfg.get("queue.max_wait_hours"), snap["queue"]["longest_on_a_dependency_hours"]),
        # While reruns are off, or spent for the day, checks wait as they should. With reruns on they must be run, and a missing checker is a fault.
        ("Longest a check of a benchmark question has waited", "hours", cfg.get("queue.max_wait_hours"), 0.0 if snap["checks"]["waiting_on"] not in (None, NO_CHECKER) else snap["checks"]["oldest_hours"]),
        ("Longest a fix has waited for its result after its watch ended", "hours", slo.get("watch_overdue_hours", 24), snap["watches"]["longest_hours"]),
        ("Records that do not agree and could not be repaired", "rules", 0, len(snap["reconciler"]["broken"])),
        ("Cases set aside after every retry failed", "cases", slo.get("set_aside_max"), snap["queue"]["cases_set_aside"]),
        ("Checks of benchmark questions set aside after every retry failed", "checks", slo.get("set_aside_max"), snap["checks"]["set_aside"]),
        ("Share of investigations held for a person", "share", slo.get("held_for_person_share_max"), None if few else snap["cost"]["held_for_person_share"]),
        ("Peak responses in one hour, against the design rate", "per hour", slo.get("design_rate_per_hour"), snap["intake"]["per_hour_peak"]),
    ]
    return [{"name": n, "unit": u, "target": t, "actual": a, "ok": None if a is None else a <= t,
             "note": f"Too few to say: {done} of the {ENOUGH} investigations it takes" if u == "share" and few and done else None} for n, u, t, a in rows if t is not None]


def check(store, cfg) -> dict:
    """Run by the hourly job: compare with the targets and alert once per breached target per day."""
    snap = snapshot(store, cfg)
    breached = [t for t in snap["targets"] if t["ok"] is False]
    told = setting(store, "health.alerted", {}) or {}
    today = util.iso()[:10]
    for t in breached:
        if told.get(t["name"]) != today:
            approvals.alert(store, "service_target", f"Service target missed: {t['name']} is {_amount(t['actual'], t['unit'])}, against a target of {_amount(t['target'], t['unit'])}.", "")
            told[t["name"]] = today
    if breached:
        store.update_setting("health.alerted", lambda _: told, "health")
    at = util.iso()
    numbers = {f"{part}.{k}": v for part in ("intake", "queue", "latency", "cost") for k, v in snap[part].items() if isinstance(v, (int, float)) and not isinstance(v, bool)}
    store.insert("metrics", [{"metric_id": util.new_id("met"), "name": k, "value": float(v), "at": at} for k, v in numbers.items()])
    return {"breached": [t["name"] for t in breached], "queue": snap["queue"], "latency": snap["latency"]}
