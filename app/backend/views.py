"""Read models for the surfaces. Team level or coarser; no view names a person."""
from __future__ import annotations

import heapq
from collections import Counter, defaultdict
from datetime import date, timedelta

from agents.auditor import agent as auditor
from board.schema import CASE_STATES
from core import approvals, controls, ledger, living, outcome, privacy, truth, util

FLOOR = 5       # set from privacy.min_group_size when the app starts
from core.log import activity, setting

OPEN = ("open", "enrich", "investigate", "verdict", "review", "act", "prove")


def _verdicts(store) -> dict[str, dict]:
    return {v["case_id"]: v for v in store.select("verdicts", {"superseded": False}, order="created_at asc")}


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


WINDOWS = {"turns": "last 30 days", "satisfaction": "last 30 days", "thumbs_down": "last 30 days", "thumbs_up": "last 30 days", "proposals_waiting": "now", "open_cases": "now", "awaiting_review": "now",
           "awaiting_approval": "now", "closed": "last 30 days", "closed_ever": "since the start", "recalls_pending": "now", "silent_failures": "last 30 days", "approved_by_person": "last 30 days",
           "approved_auto": "last 30 days", "trend": "last 30 days", "verdict_mix": "last 8 weeks", "verdict_totals": "since the start", "states": "now", "demand": "last 30 days",
           "trusted_answers": "last 30 days", "spend": "last 30 days", "cost_per_trusted_answer": "last 30 days", "recall_notices_sent": "last 30 days", "recall_notices_read": "last 30 days",
           "decisions_protected": "last 30 days", "settled_without_analyst": "last 30 days", "valued_answers": "last 30 days"}


def _week(at: str) -> str:
    day = date.fromisoformat(at[:10])
    return (day - timedelta(days=day.weekday())).isoformat()


def overview(store, cfg, platform) -> dict:
    """Figures, each over the time WINDOWS says. Only the columns that are counted are read: there may be tens of thousands of cases."""
    now = util.now()
    since = util.iso(now - timedelta(days=30))
    turns = store.select("turns_redacted", {"time": (">=", since)}, columns=["turn_id", "time"])
    ids = {t["turn_id"] for t in turns}
    thumbs = {x["turn_id"]: x["thumb"] for x in store.select("signals", {"thumb": ("in", ["up", "down"])}, columns=["turn_id", "thumb"]) if x["turn_id"] in ids}
    scores = {x["turn_id"]: x["satisfaction"] for x in store.select("scores", columns=["turn_id", "satisfaction"]) if x["turn_id"] in ids}
    real = store.select("cases", {"planted": False}, columns=["case_id", "state", "trigger", "opened_at", "updated_at", "closed_at", "priority", "metric", "cause", "sub_cause"])
    current: dict[str, str] = {}
    for v in store.select("verdicts", {"superseded": False}, order="created_at asc", columns=["case_id", "verdict"]):
        current[v["case_id"]] = v["verdict"]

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
        thumb = thumbs.get(t["turn_id"])
        d["down"] += thumb == "down"
        d["up"] += thumb == "up"
    trend = [{"date": d["date"], "turns": d["turns"], "satisfaction": util.share(d["sum"], d["scored"]), "down": d["down"], "up": d["up"]} for d in per_day.values()]

    this = date.fromisoformat(_week(util.iso(now)))
    weeks = {(this - timedelta(weeks=n)).isoformat(): Counter() for n in range(7, -1, -1)}
    totals, states = Counter(), Counter(c["state"] for c in real)
    for c in real:
        v = current.get(c["case_id"])
        if v:
            totals[v] += 1
            week = _week(c["opened_at"])
            if week in weeks:
                weeks[week][v] += 1
    mix = [{"week": w, **{k: n.get(k, 0) for k in ("ai_wrong", "data_wrong", "belief_wrong", "org_disagrees", "unresolved")}} for w, n in weeks.items()]

    recent = _rows(store, heapq.nlargest(6, real, key=lambda c: (c["updated_at"] or "", c["case_id"])))
    first = _first_in_line(store, [c for c in real if c["state"] in OPEN])
    approved = lambda mode: store.count("approvals", {"mode": mode, "decision": "approved", "time": (">=", since)})      # noqa: E731
    return {
        "kpis": {"turns": len(turns), "satisfaction": util.share(sum(scores.values()), len(scores)),
                 "thumbs_down": sum(1 for t in thumbs.values() if t == "down"), "thumbs_up": sum(1 for t in thumbs.values() if t == "up"),
                 "proposals_waiting": store.count("proposals", {"state": "proposed"}),
                 "open_cases": sum(states[x] for x in OPEN), "awaiting_review": states["review"],
                 "awaiting_approval": store.count("fixes", {"state": "awaiting_approval"}),
                 "closed": sum(1 for c in real if c["state"] in outcome.CLOSED and (c["closed_at"] or "") >= since), "closed_ever": sum(states[x] for x in outcome.CLOSED),
                 "recalls_pending": store.count("recalls", {"state": "awaiting_signoff"}), "silent_failures": sum(1 for c in real if c["trigger"] == "silent_failure" and (c["opened_at"] or "") >= since),
                 "approved_by_person": approved("manual"), "approved_auto": approved("auto")},
        "windows": WINDOWS, "trend": trend, "verdict_mix": mix, "verdict_totals": dict(totals),
        "states": [{"state": x, "count": states[x]} for x in CASE_STATES],
        "first": first, "recent": recent, "alerts": approvals.alerts(store, 8),
        "controls": {"stopped": controls.stopped(store), "safe_mode": controls.safe_mode(store), "reruns": cfg.flag("reruns"),
                     "outbound": cfg.flag("outbound"), "auto_mode": cfg.flag("auto_mode")},
        "value": living.value(store, cfg), "demand": ledger.demand_map(store, cfg)}


def _first_in_line(store, waiting: list[dict], most: int = 6) -> list[dict]:
    """What is first in line, one row for each thing that goes wrong: the same metric with the same cause is one problem, however many
    people ran into it. The row is its weightiest case, and `alike` says how many more there are."""
    groups: dict = defaultdict(list)
    for c in sorted(waiting, key=lambda c: (c["priority"] is not None, c["priority"] or 0, c["opened_at"] or "", c["case_id"]), reverse=True):
        groups[(c["metric"], c["cause"], c["sub_cause"]) if c["metric"] and c["cause"] else c["case_id"]].append(c)
    some = list(groups.values())[:most]
    return [{**row, "metric": g[0]["metric"], "alike": len(g) - 1} for row, g in zip(_rows(store, [g[0] for g in some]), some)]


def _rows(store, some: list[dict]) -> list[dict]:
    """The rows of /api/cases for these cases, in this order."""
    place = {c["case_id"]: i for i, c in enumerate(some)}
    return case_rows(store, sorted(store.select("cases", {"case_id": ("in", list(place))}), key=lambda c: place[c["case_id"]])) if place else []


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
    from core import dossier
    told = dossier.told(store, fixes)
    fixes = [{**f, "claims": told.get(f["fix_id"], []), "unmet": dossier.unmet(told.get(f["fix_id"], [])), "taken_back": approvals.taken_back(f)} for f in fixes]
    fix_ids = [f["fix_id"] for f in fixes]
    log = [a for a in store.select("activity_log", {"subject": ("in", [case_id] + fix_ids)}, order="time asc")]
    reruns = Counter((r["purpose"], r["judge"]) for r in store.select("reruns", {"case_id": case_id}, columns=["purpose", "judge"]))
    out = {"case": row | {"assets": case["assets"], "related_cases": case["related_cases"], "pattern_key": case["pattern_key"]},
           "turns": turns, "verdicts": verdicts, "fixes": fixes, "findings": findings, "timeline": log,
           "reruns": [{"purpose": p, "judge": j, "count": n} for (p, j), n in sorted(reruns.items())],
           "recalls": [{**{k: r[k] for k in ("recall_id", "impact_tier", "state", "reason", "wrong_value", "notified_at", "acknowledged_at")}, "corrected_value": value}
                       for r, value, _ in _recalled(store, store.select("recalls", {"case_id": case_id}))],
           "precedents": [p for p in store.select("precedents", {"pattern_key": case["pattern_key"]})] if case["pattern_key"] else [],
           "restricted": None}
    if can_see_findings:
        out["evidence"] = dossier.build(store, cfg, case, findings, verdicts, fixes)
    if restricted_store is not None:
        try:
            raw = restricted_store.get("turns", case["turn_id"])
        except Exception as exc:            # the reviewer's own rights are used here: without them the case is still theirs to read
            raw, out["restricted_missing"] = None, no_right(exc)
        if raw:
            out["restricted"] = {k: raw[k] for k in ("question", "answer", "sql", "error", "status", "cited_assets", "tools", "agent", "time")}
    return out


def no_right(exc: Exception) -> str:
    """Why a raw text is not shown, for the reviewer whose own rights it is read with. The error itself can quote a statement and is not repeated."""
    import logging
    logging.getLogger("arbiter").warning("a raw text could not be read with the reviewer's own rights: %s", type(exc).__name__)
    return ("The raw question could not be read with your own rights in the workspace. You need the right to use the SQL warehouse (CAN USE), and USE CATALOG, USE SCHEMA and SELECT "
            "on the tables turns and deliberations of Arbiter. docs/setup.md says who grants them.")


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


def _fresh(h) -> bool | None:
    """Fresh or not, and nothing where no age is known: a table nobody can date is not called fresh."""
    return h.fresh if h.age_hours is not None or h.fresh is False else None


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
        assets.append({**r, "owner": h.owner, "fresh": _fresh(h), "age_hours": h.age_hours, "history": history[r["asset"]][-8:]})
    return {"assets": assets, "demand": ledger.demand_map(store, cfg), "alerts": setting(store, "ledger.alerts", []) or [],
            "forecast": living.forecast(store, cfg, platform), "floor": cfg.setting("privacy.min_group_size")}


def regions(store) -> list[dict]:
    found = store.select("findings", {"claim": "failure_region"}, columns=["case_id", "value"])
    ids = sorted({f["case_id"] for f in found})
    cases = {c["case_id"]: c for c in store.select("cases", {"case_id": ("in", ids)}, columns=["case_id", "turn_id", "domain", "state", "impact", "planted"])} if ids else {}
    verdicts = {v["case_id"]: v for v in store.select("verdicts", {"case_id": ("in", ids), "superseded": False}, order="created_at asc", columns=["case_id", "sub_cause"])} if ids else {}
    qs = _questions(store, {c["turn_id"] for c in cases.values()})
    out = []
    for f in found:
        c = cases.get(f["case_id"])
        if not c or c["planted"]:
            continue
        v = f["value"]
        out.append({"case_id": c["case_id"], "domain": c["domain"], "state": c["state"], "sub_cause": (verdicts.get(c["case_id"]) or {}).get("sub_cause"),
                    "question": (qs.get(c["turn_id"]) or {}).get("question"), "tested": v.get("tested", 0), "failed": v.get("failed", 0),
                    "kinds": v.get("failing_kinds") or [], "assets": v.get("assets") or [], "failing": v.get("failing_keys") or [],
                    "passing": v.get("passing_keys") or [], "impact": c["impact"]})
    return sorted(out, key=lambda r: -r["failed"])


def _recalled(store, rows: list[dict]) -> list[tuple[dict, float | None, str]]:
    """(the recall, the corrected figure, the sentence beside it) for people on staff. They may see the figure whoever else may not, but it
    is no more the certified one for them than for anybody while it is in doubt."""
    found: dict[str, list] = defaultdict(list)
    for some in _some({r["case_id"] for r in rows if r["corrected_value"] is not None}):
        for f in store.select("findings", {"case_id": ("in", some), "claim": ("in", list(truth.DOUBTS))}, columns=["case_id", "claim", "value"]):
            found[f["case_id"]].append(f)
    return [(r, *outcome.recalled(r, [{"claim": "visibility_full", "value": {}}, *found[r["case_id"]]])) for r in rows]


def recall_register(store, page: int = 1, page_size: int = 50, state: str | None = None) -> dict:
    """One page of the register, newest first, notices ahead of quiet corrections. The counts cover everything."""
    counts = Counter(r["state"] for r in store.select("recalls", columns=["state"]))
    where = {"state": state} if state else {}
    total = store.count("recalls", where)
    rows = store.select("recalls", where, order="impact_tier desc, created_at desc", limit=page_size, offset=(page - 1) * page_size)
    wanted = {r["case_id"] for r in rows}
    cases = {c["case_id"]: c for c in store.select("cases", {"case_id": ("in", list(wanted))}, columns=["case_id", "cause"])} if wanted else {}
    qs = _questions(store, {r["turn_id"] for r in rows})
    out = [{**{k: r[k] for k in ("recall_id", "case_id", "impact_tier", "state", "wrong_value", "reason", "signed_off_by", "notified_at", "acknowledged_at", "created_at")},
            "corrected_value": value, "sentence": sentence,
            "question": (qs.get(r["turn_id"]) or {}).get("question"), "team": privacy.safe_team(store, (qs.get(r["turn_id"]) or {}).get("team"), FLOOR),
            "answered_at": (qs.get(r["turn_id"]) or {}).get("time"), "cause": (cases.get(r["case_id"]) or {}).get("cause")} for r, value, sentence in _recalled(store, rows)]
    return {"recalls": out, "counts": dict(counts), "total": total, "page": page, "page_size": page_size, "pages": max(1, -(-total // page_size))}


def _team_sizes(store) -> dict[str, int]:
    return privacy.team_sizes(store)


def beliefs(store, cfg) -> dict:
    """Where expectations contradict verified data, by team and topic. Never per person."""
    floor = int(cfg.setting("privacy.min_group_size"))
    sizes = _team_sizes(store)
    verdicts = {v["case_id"]: v for v in store.select("verdicts", {"superseded": False, "verdict": "belief_wrong"}, order="created_at asc", columns=["case_id", "verdict", "review_outcome"])}
    cases = store.select("cases", {"case_id": ("in", sorted(verdicts)), "planted": False}, columns=["case_id", "turn_ids", "domain"]) if verdicts else []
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


LONG = 200             # rows of a list that has no pages; what is over it is counted, and the case list reaches it


def contested(store, cfg) -> dict:
    """Cases about a contested definition, the open ones first. The governance page groups them: GET /api/governance/metrics."""
    floor, sizes = int(cfg.setting("privacy.min_group_size")), _team_sizes(store)
    ids = sorted({v["case_id"] for v in store.select("verdicts", {"superseded": False, "verdict": "org_disagrees"}, columns=["case_id"])})
    every = store.select("cases", {"case_id": ("in", ids)}) if ids else []
    every.sort(key=lambda c: (c["state"] not in OPEN, -util.parse_ts(c["opened_at"]).timestamp() if c["opened_at"] else 0, c["case_id"]))
    some = every[:LONG]
    keys, there = {c["case_id"]: c["pattern_key"] for c in some}, [c["case_id"] for c in some]
    board, briefs, ruled = defaultdict(dict), {}, {}
    if some:
        for f in store.select("findings", {"case_id": ("in", there), "claim": ("in", ["rating_split", "dual_definition"])}, order="created_at asc", columns=["case_id", "claim", "value"]):
            board[f["case_id"]][f["claim"]] = f["value"]
        briefs = {f["case_id"]: f for f in store.select("fixes", {"case_id": ("in", there), "type": "decision_brief"}, order="created_at asc")}
        ruled = {p["pattern_key"]: p for p in store.select("precedents", {"pattern_key": ("in", sorted({k for k in keys.values() if k})), "state": "active"}) if p["binding"]} if any(keys.values()) else {}
    out, ok = [], lambda teams: [t for t in teams or [] if sizes.get(t, 0) >= floor]     # noqa: E731
    for c in case_rows(store, some):
        split, dual = board[c["case_id"]].get("rating_split") or {}, board[c["case_id"]].get("dual_definition") or {}
        brief, binding = briefs.get(c["case_id"]), ruled.get(keys[c["case_id"]])
        out.append({**c, "metric": dual.get("metric") or c["domain"], "definitions": dual.get("definitions", 1), "teams_accept": ok(split.get("teams_up")),
                    "teams_reject": ok(split.get("teams_down")), "ratings": split.get("ratings", 0),
                    "brief": {k: brief[k] for k in ("fix_id", "title", "draft", "state")} if brief else None,
                    "decision": {k: binding[k] for k in ("precedent_id", "decision", "decided_at")} if binding else None})
    return {"items": out, "total": len(every), "floor": floor}


def inbox(store, cfg, platform) -> dict:
    """What each owner of a table has to look at, the weightiest first. Every count is over everything; the lists stop at LONG."""
    trust: dict[str, dict] = {}
    for r in store.select("asset_trust", order="computed_at asc"):
        trust[r["asset"]] = r
    owners: dict[str, dict] = {}
    for asset, r in trust.items():
        h = platform.asset_health(asset, None)
        o = owners.setdefault(h.owner or "unassigned", {"owner": h.owner or "unassigned", "assets": [], "cases": [], "incidents": [], "case_count": 0, "incident_count": 0})
        o["assets"].append({"asset": asset, "type": r["asset_type"], "trust": r["trust"], "low": r["low"], "high": r["high"], "trend": r["trend"],
                            "volume": r["volume"], "fresh": _fresh(h), "age_hours": h.age_hours})
    owns = {a["asset"]: o["owner"] for o in owners.values() for a in o["assets"]}
    of = lambda c: {owns.get(a) for a in (c or {}).get("assets") or []} - {None}      # noqa: E731
    mine: dict[str, list] = defaultdict(list)
    for c in sorted(store.select("cases", {"state": ("in", list(OPEN)), "planted": False}, columns=["case_id", "assets", "priority", "opened_at"]) if owns else [],
                    key=lambda c: (-(c["priority"] or 0), c["opened_at"] or "", c["case_id"])):
        for owner in of(c):
            owners[owner]["case_count"] += 1
            if len(mine[owner]) < LONG:
                mine[owner].append(c["case_id"])
    wanted = sorted({i for ids in mine.values() for i in ids})
    rows = {c["case_id"]: c for c in case_rows(store, store.select("cases", {"case_id": ("in", wanted)}))} if wanted else {}
    for owner, ids in mine.items():
        owners[owner]["cases"] = [rows[i] for i in ids if i in rows]
    incidents = store.select("fixes", {"type": "data_incident"}, order="created_at desc", columns=["fix_id", "case_id", "title", "state", "created_at"]) if owns else []
    about = {c["case_id"]: c for c in store.select("cases", {"case_id": ("in", sorted({f["case_id"] for f in incidents}))}, columns=["case_id", "assets"])} if incidents else {}
    for f in incidents:
        for owner in of(about.get(f["case_id"])):
            owners[owner]["incident_count"] += 1
            if len(owners[owner]["incidents"]) < LONG:
                owners[owner]["incidents"].append(f)
    return {"owners": sorted(owners.values(), key=lambda o: -o["case_count"]), "digest": setting(store, "digest.latest")}


def _cases_of(store, mine: dict[str, dict], person_hash: str) -> dict[str, dict]:
    """The case that took in each of one person's questions: {turn_id: case}. The latest one where there were several."""
    ids, keys = set(mine), {t["pattern_key"] for t in mine.values() if t["pattern_key"]}
    named = {x["subject"] for x in privacy.asked_in(store, person_hash)}
    rows: dict[str, dict] = {}
    for column, wanted in (("case_id", named), ("turn_id", ids), ("pattern_key", keys)):
        for some in _some(wanted):
            rows.update({c["case_id"]: c for c in store.select("cases", {column: ("in", some)})})
    place = lambda cases: {t: c["case_id"] for c in sorted(cases, key=lambda c: c["opened_at"] or "") if not c["planted"] for t in c["turn_ids"] or [] if t in ids}      # noqa: E731
    found = place(rows.values())
    if ids - set(found):        # a question that joined a case by what it means, not by its words: look through the short columns only
        near = place(store.select("cases", {"planted": False}, columns=["case_id", "turn_ids", "opened_at", "planted"]))
        found = {**near, **found}
        for some in _some(set(found.values()) - set(rows)):
            rows.update({c["case_id"]: c for c in store.select("cases", {"case_id": ("in", some)})})
    return {t: rows[c] for t, c in found.items() if c in rows}


def _some(ids, n: int = 500):
    ids = sorted(ids)
    return (ids[i:i + n] for i in range(0, len(ids), n))


def my_feedback(store, person_hash: str, only: str | None = None) -> dict:
    """What one person told Genie One and what became of it. It shows them their own words, the outcome and nothing about
    anybody else: a reply quotes the question it was written about, so it is given only to who asked that one."""
    mine = {t["turn_id"]: t for t in store.select("turns_redacted", {"person_hash": person_hash, **({"turn_id": only} if only else {})})} if person_hash else {}
    signals = {x["turn_id"]: x for some in _some(mine) for x in store.select("signals", {"turn_id": ("in", some)}) if x["thumb"]}
    held = _cases_of(store, {t: mine[t] for t in signals}, person_hash) if signals else {}
    ids = {c["case_id"] for c in held.values()}
    earlier = {c["case_id"]: c["related_cases"][0] for c in held.values() if (c["note"] or "").startswith("known pattern") and c["related_cases"]}
    verdicts, fixes, log = {}, defaultdict(list), defaultdict(list)
    for some in _some(ids):
        verdicts.update({v["case_id"]: v for v in store.select("verdicts", {"case_id": ("in", some)}, order="created_at asc") if not v["superseded"]})
        for a in store.select("activity_log", {"action": ("in", ["case.opened", "case.reopened", "feedback.still_wrong"]), "subject": ("in", some)}, order="time asc"):
            log[a["subject"], a["action"] == "feedback.still_wrong"].append(a)
    for some in _some(ids | set(earlier.values())):
        for f in store.select("fixes", {"case_id": ("in", some)}, order="created_at asc"):
            fixes[f["case_id"]].append(f)
    out = []
    for tid, s in signals.items():
        c = held.get(tid)
        row = {"turn_id": tid, "time": mine[tid]["time"], "question": mine[tid]["question"], "thumb": s["thumb"], "reply": None, "reply_at": None, "case_id": None, "state": None, "verdict": None,
               "may_say_still_wrong": False, "still_wrong": None, "note": None}
        own, asked = [], False
        if c:
            own = [f for f in fixes[c["case_id"]] if (f["handed_off_at"] or f["created_at"] or "") >= (mine[tid]["time"] or "")] + [f for f in fixes.get(earlier.get(c["case_id"]), []) if f["type"] not in approvals.TELLING]
            mine_too = [f for f in fixes[c["case_id"]] if f["type"] in ("reply", "explanation", "follow_up") and f["state"] in approvals.DONE and truth.about(c, log[c["case_id"], False], f["created_at"]) == tid]
            told = [f for f in mine_too if f["type"] != "follow_up"]
            said = [a for a in log[c["case_id"], True] if (a["detail"] or {}).get("turn_id") == tid]
            last = said[-1] if said else None
            since = c["reopened_at"] or ""
            asked = any(f["type"] == "follow_up" and f["created_at"] >= since for f in mine_too) and not (last and last["time"] >= since)
            closed = c["state"] in outcome.CLOSED
            row |= {"case_id": c["case_id"], "state": c["state"], "verdict": (verdicts.get(c["case_id"]) or {}).get("verdict") if closed else None,
                    "reply": told[-1]["draft"] if told else None, "reply_at": told[-1]["handed_off_at"] if told else None,
                    "still_wrong": {"time": last["time"], **{k: last["detail"].get(k) for k in ("about", "direction", "expected_value")}} if last else None}
            if told and since and (told[-1]["handed_off_at"] or "") < since:
                row["note"] = outcome.OLDER
            elif not told and any(f["type"] in ("reply", "explanation") and f["state"] == "rejected" and str(f["reason"] or "").startswith("withdrawn:") and truth.about(c, log[c["case_id"], False], f["created_at"]) == tid for f in fixes[c["case_id"]]):
                row["note"] = outcome.HELD_BACK
        row["status"] = outcome.status(s["thumb"], c, verdicts.get(c["case_id"]) if c else None, own, asked,
                                       outcome.left_before([f for f in fixes[c["case_id"]] if f not in own]) if c else None)
        row["may_say_still_wrong"] = bool(c) and (row["status"] == "question_for_you" or (c["state"] in outcome.CLOSED and not (row["still_wrong"] and row["still_wrong"]["time"] > (c["closed_at"] or ""))))
        row["sentence"], row["next"] = outcome.say(row["status"], own)
        out.append(row)
    back = [] if only else [r for r in store.select("recalls", {"person_hash": person_hash}, order="notified_at desc") if r["state"] in ("notified", "acknowledged")] if person_hash else []
    asked_then = {**mine, **{t: q for t, q in _questions(store, {r["turn_id"] for r in back} - set(mine)).items()}}
    sees = {}
    for some in _some({r["case_id"] for r in back if r["corrected_value"] is not None}):
        for f in store.select("findings", {"case_id": ("in", some), "claim": ("in", ["visibility_full", "visibility_scoped", "visibility_unknown", *truth.DOUBTS])}):
            sees.setdefault(f["case_id"], []).append(f)
    recalls = []
    for r in back:
        value, sentence = outcome.recalled(r, sees.get(r["case_id"], []))
        recalls.append({**{k: r[k] for k in ("recall_id", "turn_id", "state", "reason", "wrong_value", "notified_at")}, "question": (asked_then.get(r["turn_id"]) or {}).get("question"),
                        "corrected_value": value, "sentence": sentence})
    return {"feedback": sorted(out, key=lambda r: (r["time"] or "", r["turn_id"]), reverse=True), "recalls": recalls, "about": list(ABOUT)}


ABOUT = ("period", "filter", "source", "definition", "figure", "unanswered")


MOST = 1e15          # nobody expects a larger figure, and up to here every whole number is kept exactly


class NoFigure(ValueError):
    """What was given as a figure is none."""


def still_wrong(store, person_hash: str, turn_id: str, about: str, direction: str | None, expected: float | None) -> dict | None:
    """Somebody says an outcome does not settle it. A closed case opens again, once for each time it was closed; an open one
    keeps what they said for whoever reads it. None when the question is not theirs."""
    from board import cases
    if expected is not None and not abs(expected) <= MOST:       # not a number, or endless: the log would keep it for good, and no page that shows the entry could be read again
        raise NoFigure("Give the figure you expected as a plain number.")
    now = next(iter(my_feedback(store, person_hash, turn_id)["feedback"]), None)
    if now is None:
        return None
    if not now["may_say_still_wrong"]:
        raise ValueError("You have said this already, or the case is still open: you will find the outcome here.")
    detail = {"turn_id": turn_id, "about": about, "direction": direction, "expected_value": expected}
    activity(store, "my_feedback", "feedback.still_wrong", now["case_id"], detail)        # the log can never be erased from: it does not say who
    case = store.get("cases", now["case_id"])
    if case["state"] in outcome.CLOSED:         # their own question is the one that is looked into now
        cases.reopen(store, {**case, "turn_ids": [t for t in case["turn_ids"] or [] if t != turn_id]}, "somebody who asked says it is still wrong", "my_feedback", {"turn_id": turn_id, "about": about}, turn_id=turn_id)
    return next(iter(my_feedback(store, person_hash, turn_id)["feedback"]))


FEW_LOOKS = 20        # with fewer second looks than this the best estimate would say more than is known


def _escapes(e: dict) -> dict:
    """How many verdicts nobody read are wrong, in words. Without a second look it says that it is not known."""
    if not e["decided"]:
        said = f"Not known: none of the {e['sampled']} verdicts drawn for a second look has been read yet." if e["sampled"] else "Not known: no verdict has been drawn for a second look yet."
    else:
        looked = f"{e['decided']} random second look{'' if e['decided'] == 1 else 's'}, {e['wrong']} of them overturned. "
        said = f"Too few to say how many of the verdicts nobody read are wrong, anything from {e['low']:.1%} to {e['high']:.1%}: {looked}" if e["decided"] < FEW_LOOKS else \
            f"Of the verdicts nobody read, about {e['rate']:.1%} are wrong ({e['low']:.1%} to {e['high']:.1%}), from {looked}"
        said += f"The target is at most {e['target']:.0%}: " + (f"{e['needs']} more without another mistake would show it is met." if e["needs"] else "it is met.")
    return {**e, "sentence": said}


JOBS = ("intake", "benchmark", "investigate", "sentinel", "ledger", "watch", "librarian", "auditor", "reconcile", "seal", "verify_audit", "retention")


def ops(store, cfg, platform) -> dict:
    audit = auditor.report(store, cfg)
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
    return {"pulse": living.pulse(store, cfg, platform), "audit": {**audit, "escapes": _escapes(audit["escapes"])},
            "agents": sorted(runs.values(), key=lambda r: -r["runs"]), "cost": [{"date": d, "cost": round(cost_by_day.get(d, 0.0), 2)} for d in days],
            "alerts": approvals.alerts(store, 100), "activity": log[:80], "value": living.value(store, cfg),
            "patterns": setting(store, "memory.patterns", []) or [], "benchmark": {"active": store.count("benchmark", {"state": "active"}), "retired": store.count("benchmark", {"state": "retired"})},
            "stop_switch": setting(store, "stop_switch", {"on": False}), "safe_mode": setting(store, "safe_mode", {"on": False}),
            "jobs": list(JOBS)}
