"""Read models for the surfaces. Team level or coarser; no view names a person."""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import timedelta

from agents.auditor import agent as auditor
from core import approvals, controls, ledger, living, privacy, util

FLOOR = 5       # set from privacy.min_group_size when the app starts
from core.log import setting

OPEN = ("open", "enrich", "investigate", "verdict", "review", "act", "prove")


def _verdicts(store) -> dict[str, dict]:
    out = {}
    for v in store.select("verdicts", order="created_at asc"):
        if not v["superseded"]:
            out[v["case_id"]] = v
    return out


def _questions(store, turn_ids) -> dict[str, dict]:
    ids, out = list(turn_ids), {}
    for i in range(0, len(ids), 500):
        out.update({t["turn_id"]: t for t in store.select("turns_redacted", {"turn_id": ("in", ids[i:i + 500])})})
    # Arbiter's own nightly checks are not people's questions, so intake never stored them: redact on the way out.
    own = [i for i in ids if i not in out and str(i).startswith("sentinel_")]
    for t in store.select("turns", {"turn_id": ("in", own)}) if own else []:
        out[t["turn_id"]] = {"turn_id": t["turn_id"], "time": t["time"], "channel": t["channel"], "team": None, "person_hash": None, "question": privacy.redact(t["question"]),
                             "answer": privacy.redact(t["answer"]), "agent": t["agent"], "status": t["status"], "cited_assets": t["cited_assets"] or []}
    return out


def case_rows(store, cases: list[dict]) -> list[dict]:
    qs = _questions(store, {c["turn_id"] for c in cases})
    if len(cases) <= 250:       # a page: read only what the page shows
        ids = [c["case_id"] for c in cases]
        verdicts = {}
        for v in store.select("verdicts", {"case_id": ("in", ids)}, order="created_at asc"):
            if not v["superseded"]:
                verdicts[v["case_id"]] = v
        waiting = Counter(f["case_id"] for f in store.select("fixes", {"state": "awaiting_approval", "case_id": ("in", ids)}, columns=["case_id"]))
    else:
        verdicts = _verdicts(store)
        waiting = Counter(f["case_id"] for f in store.select("fixes", {"state": "awaiting_approval"}, columns=["case_id"]))
    out = []
    for c in cases:
        t = qs.get(c["turn_id"]) or {}
        v = verdicts.get(c["case_id"]) or {}
        out.append({**{k: c[k] for k in ("case_id", "trigger", "state", "domain", "cause", "sub_cause", "reach", "impact", "priority", "owner",
                                         "confidence", "planted", "reopened", "note", "opened_at", "updated_at", "closed_at")},
                    "question": t.get("question") or "(source turn past retention)", "team": privacy.safe_team(store, t.get("team"), FLOOR), "channel": t.get("channel"),
                    "members": len(c["turn_ids"] or []), "reviewed": bool(v.get("reviewer")), "awaiting_approval": waiting.get(c["case_id"], 0)})
    return out


def overview(store, cfg, platform) -> dict:
    now = util.now()
    since = util.iso(now - timedelta(days=30))
    turns = store.select("turns_redacted", {"time": (">=", since)}, columns=["turn_id", "time", "domain"])
    ids = {t["turn_id"] for t in turns}
    signals = {s["turn_id"]: s for s in store.select("signals", columns=["turn_id", "thumb"]) if s["turn_id"] in ids}
    scores = {s["turn_id"]: s["satisfaction"] for s in store.select("scores", columns=["turn_id", "satisfaction"]) if s["turn_id"] in ids}
    cases = store.select("cases")
    real = [c for c in cases if not c["planted"]]
    verdicts = _verdicts(store)

    days = [(now - timedelta(days=d)).strftime("%Y-%m-%d") for d in range(29, -1, -1)]
    per_day = {d: {"date": d, "turns": 0, "sum": 0.0, "scored": 0, "down": 0, "up": 0} for d in days}
    for t in turns:
        d = per_day.get(t["time"][:10])
        if not d:
            continue
        d["turns"] += 1
        if t["turn_id"] in scores:
            d["sum"] += scores[t["turn_id"]]
            d["scored"] += 1
        thumb = (signals.get(t["turn_id"]) or {}).get("thumb")
        d["down"] += thumb == "down"
        d["up"] += thumb == "up"
    trend = [{"date": d["date"], "turns": d["turns"], "satisfaction": round(d["sum"] / d["scored"], 3) if d["scored"] else None, "down": d["down"], "up": d["up"]} for d in per_day.values()]

    weeks: dict[str, Counter] = defaultdict(Counter)
    for c in real:
        v = verdicts.get(c["case_id"])
        if v:
            start = util.parse_ts(c["opened_at"])
            weeks[(start - timedelta(days=start.weekday())).strftime("%Y-%m-%d")][v["verdict"]] += 1
    mix = [{"week": w, **{k: weeks[w].get(k, 0) for k in ("ai_wrong", "data_wrong", "belief_wrong", "org_disagrees", "unresolved")}} for w in sorted(weeks)][-8:]

    scored = list(scores.values())
    totals = Counter(v["verdict"] for cid, v in verdicts.items() if cid in {c["case_id"] for c in real})
    recent = sorted(real, key=lambda c: c["updated_at"] or "", reverse=True)[:6]
    return {
        "kpis": {"turns": len(turns), "satisfaction": round(sum(scored) / len(scored), 3) if scored else None,
                 "thumbs_down": sum(1 for s in signals.values() if s["thumb"] == "down"), "thumbs_up": sum(1 for s in signals.values() if s["thumb"] == "up"),
                 "proposals_waiting": store.count("proposals", {"state": "proposed"}),
                 "open_cases": sum(1 for c in real if c["state"] in OPEN), "awaiting_review": sum(1 for c in real if c["state"] == "review"),
                 "awaiting_approval": store.count("fixes", {"state": "awaiting_approval"}), "closed": sum(1 for c in real if c["state"] == "learn"),
                 "recalls_pending": store.count("recalls", {"state": "awaiting_signoff"}), "silent_failures": sum(1 for c in real if c["trigger"] == "silent_failure")},
        "trend": trend, "verdict_mix": mix, "verdict_totals": dict(totals),
        "states": [{"state": s, "count": sum(1 for c in real if c["state"] == s)} for s in ("open", "enrich", "investigate", "verdict", "review", "act", "prove", "close", "learn")],
        "recent": case_rows(store, recent), "alerts": approvals.alerts(store, 8),
        "controls": {"stopped": controls.stopped(store), "safe_mode": controls.safe_mode(store), "reruns": cfg.flag("reruns"),
                     "outbound": cfg.flag("outbound"), "auto_mode": cfg.flag("auto_mode")},
        "value": living.value(store, cfg), "demand": ledger.demand_map(store, cfg)}


def case_detail(store, cfg, case_id: str, restricted_store=None, can_see_findings: bool = True) -> dict | None:
    case = store.get("cases", case_id)
    if not case:
        return None
    row = case_rows(store, [case])[0]
    members = _questions(store, case["turn_ids"] or [])
    signals = {s["turn_id"]: s for s in store.select("signals", {"turn_id": ("in", case["turn_ids"] or [])})}
    scores = {s["turn_id"]: s for s in store.select("scores", {"turn_id": ("in", case["turn_ids"] or [])})}
    turns = [{**members[t], "signals": signals.get(t), "score": scores.get(t)} for t in (case["turn_ids"] or []) if t in members]
    for t in turns:
        t.pop("person_hash", None)
        t["team"] = privacy.safe_team(store, t.get("team"), FLOOR)
    verdicts = store.select("verdicts", {"case_id": case_id}, order="created_at asc")
    fixes = store.select("fixes", {"case_id": case_id}, order="created_at asc")
    findings = store.select("findings", {"case_id": case_id}, order="created_at asc") if can_see_findings else []
    findings = [f for f in findings if (f["value"] or {}).get("reason") != "not_built"]      # a seat with no work yet found nothing to show
    fix_ids = [f["fix_id"] for f in fixes]
    log = [a for a in store.select("activity_log", {"subject": ("in", [case_id] + fix_ids)}, order="time asc")]
    reruns = Counter((r["purpose"], r["judge"]) for r in store.select("reruns", {"case_id": case_id}, columns=["purpose", "judge"]))
    out = {"case": row | {"assets": case["assets"], "related_cases": case["related_cases"], "pattern_key": case["pattern_key"]},
           "turns": turns, "verdicts": verdicts, "fixes": fixes, "findings": findings, "timeline": log,
           "reruns": [{"purpose": p, "judge": j, "count": n} for (p, j), n in sorted(reruns.items())],
           "recalls": [{k: r[k] for k in ("recall_id", "impact_tier", "state", "wrong_value", "corrected_value", "notified_at", "acknowledged_at")}
                       for r in store.select("recalls", {"case_id": case_id})],
           "precedents": [p for p in store.select("precedents", {"pattern_key": case["pattern_key"]})] if case["pattern_key"] else [],
           "restricted": None}
    if can_see_findings:
        from core import dossier
        out["evidence"] = dossier.build(store, cfg, case, findings, verdicts)
    if restricted_store is not None:
        raw = restricted_store.get("turns", case["turn_id"])
        if raw:
            out["restricted"] = {k: raw[k] for k in ("question", "answer", "sql", "error", "status", "cited_assets", "tools", "agent", "time")}
    return out


def desk(store, cfg) -> dict:
    # Three bounded reads, not the whole table: what waits, what is held, and the latest decisions.
    fixes = (store.select("fixes", {"state": "awaiting_approval"}, order="created_at desc", limit=500)
             + store.select("fixes", {"state": "approved"}, order="created_at desc", limit=500)
             + store.select("fixes", {"decided_at": (">", "1970-01-01T00:00:00Z"), "state": ("!=", "approved")}, order="decided_at desc", limit=40))
    cases = {c["case_id"]: c for c in case_rows(store, store.select("cases", {"case_id": ("in", list({f["case_id"] for f in fixes}))}))}
    verdicts = _verdicts(store)
    def shape(f):
        v = verdicts.get(f["case_id"]) or {}
        return {**f, "case": cases.get(f["case_id"]), "verdict": {k: v.get(k) for k in ("verdict", "sub_cause", "confidence", "rule", "reviewer", "review_outcome")},
                "policy": approvals.type_policy(cfg, f["type"])}
    waiting = [shape(f) for f in fixes if f["state"] == "awaiting_approval"]
    waiting.sort(key=lambda f: -((f["case"] or {}).get("priority") or 0))
    held = [shape(f) for f in fixes if f["state"] == "approved"]
    decided = [shape(f) for f in sorted(fixes, key=lambda f: f["decided_at"] or "", reverse=True) if f["decided_at"] and f["state"] != "approved"][:40]
    return {"waiting": waiting, "held": held, "decided": decided, "outbound": cfg.flag("outbound"), "auto_mode": cfg.flag("auto_mode"),
            "halted": controls.halted(store),
            "counts": {"waiting": len(waiting), "held": len(held), "auto_passed": store.count("approvals", {"mode": "auto"}), "manual": store.count("approvals", {"mode": "manual"})}}


def ledger_view(store, cfg, platform) -> dict:
    latest: dict[str, dict] = {}
    history: dict[str, list] = defaultdict(list)
    for r in store.select("asset_trust", order="computed_at asc"):
        latest[r["asset"]] = r
        history[r["asset"]].append({"period": r["period"], "trust": r["trust"]})
    owners = {}
    assets = []
    for r in sorted(latest.values(), key=lambda r: r["trust"]):
        h = platform.asset_health(r["asset"], None)
        owners[r["asset"]] = h.owner
        assets.append({**r, "owner": h.owner, "fresh": h.fresh, "age_hours": h.age_hours, "history": history[r["asset"]][-8:]})
    return {"assets": assets, "demand": ledger.demand_map(store, cfg), "alerts": setting(store, "ledger.alerts", []) or [],
            "forecast": living.forecast(store, cfg, platform), "floor": cfg.get("privacy.min_group_size", 5)}


def regions(store) -> list[dict]:
    cases = {c["case_id"]: c for c in store.select("cases")}
    verdicts = _verdicts(store)
    qs = _questions(store, {c["turn_id"] for c in cases.values()})
    out = []
    for f in store.select("findings", {"claim": "failure_region"}):
        c = cases.get(f["case_id"])
        if not c or c["planted"]:
            continue
        v = f["value"]
        out.append({"case_id": c["case_id"], "domain": c["domain"], "state": c["state"], "sub_cause": (verdicts.get(c["case_id"]) or {}).get("sub_cause"),
                    "question": (qs.get(c["turn_id"]) or {}).get("question"), "tested": v.get("tested", 0), "failed": v.get("failed", 0),
                    "kinds": v.get("failing_kinds") or [], "assets": v.get("assets") or [], "failing": v.get("failing_keys") or [],
                    "passing": v.get("passing_keys") or [], "impact": c["impact"]})
    return sorted(out, key=lambda r: -r["failed"])


def recall_register(store, page: int = 1, page_size: int = 50, state: str | None = None) -> dict:
    """One page of the register, newest first, notices ahead of quiet corrections. The counts cover everything."""
    counts = Counter(r["state"] for r in store.select("recalls", columns=["state"]))
    where = {"state": state} if state else {}
    total = store.count("recalls", where)
    rows = store.select("recalls", where, order="impact_tier desc, created_at desc", limit=page_size, offset=(page - 1) * page_size)
    wanted = {r["case_id"] for r in rows}
    cases = {c["case_id"]: c for c in store.select("cases", {"case_id": ("in", list(wanted))}, columns=["case_id", "cause"])} if wanted else {}
    qs = _questions(store, {r["turn_id"] for r in rows})
    out = [{**{k: r[k] for k in ("recall_id", "case_id", "impact_tier", "state", "wrong_value", "corrected_value", "signed_off_by", "notified_at", "acknowledged_at", "created_at")},
            "question": (qs.get(r["turn_id"]) or {}).get("question"), "team": privacy.safe_team(store, (qs.get(r["turn_id"]) or {}).get("team"), FLOOR),
            "answered_at": (qs.get(r["turn_id"]) or {}).get("time"), "cause": (cases.get(r["case_id"]) or {}).get("cause")} for r in rows]
    return {"recalls": out, "counts": dict(counts), "total": total, "page": page, "page_size": page_size, "pages": max(1, -(-total // page_size))}


def _team_sizes(store) -> dict[str, int]:
    return privacy.team_sizes(store)


def beliefs(store, cfg) -> dict:
    """Where expectations contradict verified data, by team and topic. Never per person."""
    floor = int(cfg.get("privacy.min_group_size", 5))
    sizes = _team_sizes(store)
    verdicts = _verdicts(store)
    cases = [c for c in store.select("cases") if (verdicts.get(c["case_id"]) or {}).get("verdict") == "belief_wrong" and not c["planted"]]
    qs = _questions(store, {t for c in cases for t in (c["turn_ids"] or [])})
    cells: dict[tuple, dict] = {}
    hidden = 0
    for c in cases:
        v = verdicts[c["case_id"]]
        for tid in c["turn_ids"] or []:
            t = qs.get(tid)
            if not t:
                continue
            if sizes.get(t["team"], 0) < floor:
                hidden += 1
                continue
            cell = cells.setdefault((t["team"], c["domain"]), {"team": t["team"], "topic": c["domain"], "count": 0, "confirmed": 0, "cases": [], "_people": set()})
            cell["count"] += 1
            cell["confirmed"] += v.get("review_outcome") == "confirmed"
            cell["_people"].add(t.get("person_hash"))
            if c["case_id"] not in cell["cases"]:
                cell["cases"].append(c["case_id"])
    # The floor applies to the cell, not to the team: five different people must hold the belief before it is shown.
    for key in [k for k, cell in cells.items() if len(cell["_people"]) < floor]:
        hidden += cells.pop(key)["count"]
    for cell in cells.values():
        cell["people"] = len(cell.pop("_people"))
        cell.pop("cases")               # a cell is a count; it does not lead back to anyone's case
    return {"cells": sorted(cells.values(), key=lambda x: -x["count"]), "hidden_small_groups": hidden, "floor": floor,
            "teams": sorted({c["team"] for c in cells.values()}), "topics": sorted({c["topic"] for c in cells.values()}),
            "note": "A belief verdict describes a gap in shared knowledge. It must never be used to assess an employee."}


def contested(store, cfg) -> dict:
    floor = int(cfg.get("privacy.min_group_size", 5))
    sizes = _team_sizes(store)
    verdicts = _verdicts(store)
    out = []
    for c in case_rows(store, [c for c in store.select("cases") if (verdicts.get(c["case_id"]) or {}).get("verdict") == "org_disagrees"]):
        board = {f["claim"]: f["value"] for f in store.select("findings", {"case_id": c["case_id"]})}
        split, dual = board.get("rating_split") or {}, board.get("dual_definition") or {}
        ok = lambda teams: [t for t in teams or [] if sizes.get(t, 0) >= floor]  # noqa: E731
        brief = next((f for f in store.select("fixes", {"case_id": c["case_id"], "type": "decision_brief"})), None)
        full = store.get("cases", c["case_id"])
        binding = next((p for p in store.select("precedents", {"pattern_key": full["pattern_key"]}) if p["binding"] and p["state"] == "active"), None)
        out.append({**c, "metric": dual.get("metric") or c["domain"], "definitions": dual.get("definitions", 1), "teams_accept": ok(split.get("teams_up")),
                    "teams_reject": ok(split.get("teams_down")), "ratings": split.get("ratings", 0),
                    "brief": {k: brief[k] for k in ("fix_id", "title", "draft", "state")} if brief else None,
                    "decision": {k: binding[k] for k in ("precedent_id", "decision", "decided_at")} if binding else None})
    return {"items": out, "floor": floor}


def inbox(store, cfg, platform) -> dict:
    cases = case_rows(store, [c for c in store.select("cases") if not c["planted"]])
    full = {c["case_id"]: c for c in store.select("cases")}
    trust: dict[str, dict] = {}
    for r in store.select("asset_trust", order="computed_at asc"):
        trust[r["asset"]] = r
    owners: dict[str, dict] = {}
    for asset, r in trust.items():
        h = platform.asset_health(asset, None)
        o = owners.setdefault(h.owner or "unassigned", {"owner": h.owner or "unassigned", "assets": [], "cases": [], "incidents": []})
        o["assets"].append({"asset": asset, "type": r["asset_type"], "trust": r["trust"], "low": r["low"], "high": r["high"], "trend": r["trend"],
                            "volume": r["volume"], "fresh": h.fresh, "age_hours": h.age_hours})
    asset_owner = {a["asset"]: o["owner"] for o in owners.values() for a in o["assets"]}
    for c in cases:
        if c["state"] not in OPEN:
            continue
        for owner in {asset_owner.get(a) for a in full[c["case_id"]]["assets"] or []} - {None}:
            owners[owner]["cases"].append(c)
    for f in store.select("fixes", {"type": "data_incident"}, order="created_at desc"):
        c = full.get(f["case_id"])
        for owner in {asset_owner.get(a) for a in (c["assets"] if c else [])} - {None}:
            owners[owner]["incidents"].append({k: f[k] for k in ("fix_id", "case_id", "title", "state", "created_at")})
    return {"owners": sorted(owners.values(), key=lambda o: -len(o["cases"])), "digest": setting(store, "digest.latest")}


def my_feedback(store, person_hash: str) -> list[dict]:
    mine = {t["turn_id"]: t for t in store.select("turns_redacted", {"person_hash": person_hash})}
    signals = {s["turn_id"]: s for s in store.select("signals", {"turn_id": ("in", list(mine))}) if s["thumb"]}
    cases = store.select("cases")
    verdicts = _verdicts(store)
    out = []
    for tid, s in signals.items():
        c = next((c for c in cases if tid in (c["turn_ids"] or [])), None)
        reply = None
        if c:
            sent = [f for f in store.select("fixes", {"case_id": c["case_id"]}) if f["type"] in ("reply", "explanation") and f["state"] in approvals.DONE]
            reply = sent[-1]["draft"] if sent else None
            if reply and c["turn_id"] != tid:
                # The reply was written about the first question in the group, and quotes it and its figures.
                # This person asked something the system judged to be the same problem; they get the outcome only.
                reply = "A problem covering your question was found and handled. Open the question again in Genie One for the corrected answer."
        v = verdicts.get(c["case_id"]) if c else None
        out.append({"turn_id": tid, "time": mine[tid]["time"], "question": mine[tid]["question"], "thumb": s["thumb"],
                    "case_id": c["case_id"] if c else None, "state": c["state"] if c else None,
                    "verdict": v["verdict"] if v and c["state"] in ("close", "learn") else None, "reply": reply})
    recalls = [{k: r[k] for k in ("recall_id", "state", "wrong_value", "corrected_value", "notified_at")}
               for r in store.select("recalls", {"person_hash": person_hash}) if r["state"] in ("notified", "acknowledged")]
    return {"feedback": sorted(out, key=lambda r: r["time"], reverse=True), "recalls": recalls}


def ops(store, cfg, platform) -> dict:
    since = util.ago(days=14)
    log = store.select("activity_log", {"time": (">=", since)}, order="time desc")
    runs: dict[str, dict] = {}
    cost_by_day: dict[str, float] = defaultdict(float)
    for a in log:
        cost_by_day[a["time"][:10]] += a["cost"] or 0
        if a["action"] == "agent.run" or a["action"].endswith(".run"):
            r = runs.setdefault(a["actor"], {"agent": a["actor"], "runs": 0, "cost": 0.0, "last": a["time"]})
            r["runs"] += 1
            r["cost"] = round(r["cost"] + (a["cost"] or 0), 3)
    days = [(util.now() - timedelta(days=d)).strftime("%Y-%m-%d") for d in range(13, -1, -1)]
    return {"pulse": living.pulse(store, cfg, platform), "audit": auditor.report(store, cfg),
            "agents": sorted(runs.values(), key=lambda r: -r["runs"]), "cost": [{"date": d, "cost": round(cost_by_day.get(d, 0.0), 2)} for d in days],
            "alerts": approvals.alerts(store, 100), "activity": log[:80], "value": living.value(store, cfg),
            "patterns": setting(store, "memory.patterns", []) or [], "benchmark": {"active": store.count("benchmark", {"state": "active"}), "retired": store.count("benchmark", {"state": "retired"})},
            "stop_switch": setting(store, "stop_switch", {"on": False}), "safe_mode": setting(store, "safe_mode", {"on": False}),
            "jobs": ["intake", "benchmark", "investigate", "sentinel", "ledger", "watch", "librarian", "auditor", "retention"]}
