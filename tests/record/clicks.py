"""Every button, pressed rightly and wrongly, by people who may and people who may not. What it answers and what it leaves is kept; nothing is judged here."""
from tests.control.people import A1, A2, APP, GOV, REV, REV2, WHY
from core import approvals, privacy
from core.log import set_setting, setting
from rules import engine

BAD = ({"reason": ""}, {"reason": "too short"}, {"reason": 7}, {})


def _first(store, table, **where):
    return store.select(table, where or None, order=f"{table[:-2] if table == 'fixes' else table[:-1]}_id asc")


def clicks(store, cfg):
    """(who, method, path, body), the next one drawn up after the last was answered."""
    for path, body in (("cases/{}/review", {"outcome": "confirmed"}), ("cases/{}/second-look", {"agrees": True}), ("contested/{}/decide", {"decision": "Net revenue is after refunds."}), ("fixes/{}/at-target", {"found": True}), ("fixes/{}/rollback", {}), ("changes/{}/decide", {"decision": "approved"}), ("learning/proposals/{}/decide", {"decision": "approved"})):
        yield A1, "admin", "POST", f"/{path.format('missing')}", {**body, "reason": WHY}
        for bad in BAD:
            yield A1, "admin", "POST", f"/{path.format('missing')}", {**body, **bad}
    waits = _first(store, "cases", state="review")
    set_setting(store, "audit.queue", [c["case_id"] for c in waits[3:14]], "auditor")
    for n, case in enumerate(waits[:14]):
        cid, url = case["case_id"], f"/cases/{case['case_id']}/review"
        if n == 0:
            for who, role in ((APP, "approver"), (GOV, "governance")):
                yield who, role, "POST", url, {"outcome": "confirmed", "reason": WHY}
            for said in ({"outcome": "maybe"}, {"outcome": "overturned"}, {"outcome": "overturned", "verdict": "nothing"}, {"outcome": "overturned", "verdict": "ai_wrong", "sub_cause": "no_such"}, {"outcome": "overturned", "verdict": "data_wrong", "sub_cause": "wrong_time_window"}):
                yield REV, "reviewer", "POST", url, {**said, "reason": WHY}
        yield REV, "reviewer", "POST", url, {"reason": WHY, **(({"outcome": "confirmed"}, {"outcome": "closed_no_action"}, {"outcome": "overturned", "verdict": "belief_wrong"}, {"outcome": "overturned", "verdict": "ai_wrong", "sub_cause": "wrong_time_window"}, {"outcome": "overturned", "verdict": "data_wrong"}, {"outcome": "overturned", "verdict": "org_disagrees"})[n % 6])}
        yield REV, "reviewer", "POST", url, {"outcome": "confirmed", "reason": WHY}
        yield (REV if n % 3 == 0 else REV2), "reviewer", "POST", f"/cases/{cid}/second-look", {"reason": WHY, **(({"agrees": True}, {"agrees": False}, {"agrees": False, "verdict": "data_wrong"})[n % 3])}
    disputed = sorted({m["metric"] for m in store.select("cases") if m["cause"] == "org_disagrees" and m.get("metric")})
    for metric in ("no_such_metric", *disputed[:2]):
        for when in ({}, {"domain": "finance"}, {"effective_from": "2026-12-01"}, {"effective_from": "2027-01-10", "expires_at": "2027-06-01"}, {"expires_at": "2020-01-01"}, {"effective_from": "soon"}):
            yield GOV, "governance", "POST", "/governance/rulings", {"metric": metric, "decision": "Net revenue is after refunds.", "reason": WHY, **when}
    for case in [c for c in _first(store, "cases") if c["cause"] == "org_disagrees"][:3]:
        for said in ("no", "Net revenue is after refunds and before tax."):
            yield GOV, "governance", "POST", f"/contested/{case['case_id']}/decide", {"decision": said, "reason": WHY}
    drafts = _first(store, "fixes", state="awaiting_approval")
    if drafts:
        f = drafts[0]
        one = f"/fixes/{f['fix_id']}"
        yield REV, "reviewer", "POST", f"{one}/decide", {"decision": "approved", "reason": WHY, "digest": approvals.digest(f)}
        for said in ({"decision": "approved"}, {"decision": "approved", "digest": "0"}, {"decision": "maybe", "digest": approvals.digest(f)}, {"decision": "sent_back"}, {"decision": "sent_back", "sent_back": "odd"}, {"decision": "approved", "digest": approvals.digest(f), "sent_back": "other"}):
            yield APP, "approver", "POST", f"{one}/decide", {**said, "reason": WHY}
        for assignee in (APP, REV, "", None, "nobody"):
            yield A1, "admin", "POST", "/assignments", {"item_type": "fix", "item_id": f["fix_id"], "assignee": assignee, "due_at": "2026-12-20T00:00:00Z" if assignee else None}
        yield APP, "approver", "POST", "/assignments", {"item_type": "case", "item_id": "missing", "assignee": APP}
    for n, f in enumerate(drafts[:12]):
        said = ({"decision": "approved"}, {"decision": "rejected"}, {"decision": "sent_back", "sent_back": approvals.SENT_BACK[n % len(approvals.SENT_BACK)]}, {"decision": "approved", "opened": ["proof", "case"]})[n % 4]
        now = store.get("fixes", f["fix_id"])
        for _ in range(2):
            yield APP, "approver", "POST", f"/fixes/{f['fix_id']}/decide", {**said, "reason": WHY, "digest": approvals.digest(now)}
        for path, body in (("retry-handoff", None), ("at-target", {"found": n % 2 == 0, "reason": WHY}), ("rollback", {"reason": WHY}), ("rollback", {"reason": WHY})):
            yield A1, "admin", "POST", f"/fixes/{f['fix_id']}/{path}", body
    rest = _first(store, "fixes", state="awaiting_approval")[:8]
    for decision, some in (("approved", rest[:3]), ("approved", rest[:3]), ("rejected", rest[3:6]), ("approved", [])):
        yield APP, "approver", "POST", "/desk/decide-group", {"items": [{"fix_id": f["fix_id"], "digest": approvals.digest(f)} for f in some], "decision": decision, "reason": WHY}
    for role, ends in (("approver", "2026-12-20T00:00:00Z"), ("approver", "2020-01-01T00:00:00Z"), ("reviewer", "2026-12-20T00:00:00Z"), ("approver", "2028-01-01T00:00:00Z"), ("approver", "soon")):
        yield APP, "approver", "POST", "/delegations", {"delegate": REV2, "role": role, "ends_at": ends}
    yield APP, "approver", "POST", "/delegations", {"delegate": APP, "role": "approver", "ends_at": "2026-12-20T00:00:00Z"}
    yield A1, "admin", "POST", "/delegations", {"delegate": REV2, "role": "approver", "person": APP, "starts_at": "2026-12-16T00:00:00Z", "ends_at": "2026-12-20T00:00:00Z"}
    for d in store.select("delegations", order="delegation_id asc")[:2]:
        for who, role in ((REV2, "reviewer"), (APP, "approver"), (APP, "approver")):
            yield who, role, "POST", f"/delegations/{d['delegation_id']}/end", None
    turns = [t for t in store.select("turns", order="turn_id asc") if t.get("person_hash")][:3]
    for t in turns:
        store.update("turns", {"turn_id": t["turn_id"]}, {"person_hash": privacy.hash_person(REV, cfg)})
        yield REV, "none", "POST", f"/my-feedback/{t['turn_id']}/still-wrong", {"about": "period", "direction": "higher", "expected_value": 5.0}
    for r in store.select("recalls", order="recall_id asc")[:2]:
        yield REV, "none", "POST", f"/recalls/{r['recall_id']}/acknowledge", None
    # What an admin sets: half by one person, the rest waits for a second.
    for flags in ({"outbound": True}, {"auto_mode": True}, {"reruns": False}, {"reruns": True}, {"nonsense": True}, {"outbound": "yes"}, {}):
        yield A1, "admin", "PUT", "/admin/features", {"flags": flags, "reason": WHY}
    for body in ({"mode": "auto"}, {"mode": "auto", "min_confidence": 0.9, "unlocked": True}, {"min_confidence": 1.5}, {"min_confidence": 0.95}, {"unlocked": True}, {"mode": "manual"}, {"mode": "odd"}, {}):
        for ftype in ("ontology_page", "reply", "odd_type"):
            yield A1, "admin", "PUT", f"/approval-modes/{ftype}", {**body, "reason": WHY}
    for ftype in ("ontology_page", "reply"):
        yield A1, "admin", "POST", f"/approval-modes/{ftype}/rehearse-rollback", None
    for body in ({"reviewed_on": "2026-12-01", "reviewed_by": "The owner"}, {"reviewed_on": "2030-01-01"}, {"dependencies": {"B1": True}}, {"other_checks": {"privacy": "yes"}}, {}):
        yield A1, "admin", "PUT", "/admin/gate", {**body, "reason": WHY}
    for kind, location in (("traces", "nowhere"), ("traces", "a; DROP TABLE x"), ("payroll", "nowhere"), ("annotations", ""), *((k, v["location"]) for k, v in sorted((setting(store, "sources", {}) or {}).items()) if v.get("location"))):
        known = ((setting(store, "sources", {}) or {}).get(kind) or {}).get("mapping") or {}
        for mapping in ({}, known, {**known, "turn_id": "no_such_column"}, dict(list(known.items())[:2])):
            for method, path in (("POST", "/admin/sources/inspect"), ("PUT", "/admin/sources")):
                yield A1, "admin", method, path, {"kind": kind, "location": location, "mapping": mapping}
    for person in ("someone@example.invalid", "p_0000000000000000", ""):
        yield A1, "admin", "POST", "/admin/privacy/hold", {"on": True, "person": person, "reason": WHY}
        yield A1, "admin", "POST", "/admin/privacy/erase", {"person": person, "reason": WHY}
    for on in (True, False):
        yield A1, "admin", "POST", "/admin/privacy/hold", {"on": on, "reason": WHY}
    for c in store.select("change_requests", order="request_id asc"):
        yield A1, "admin", "POST", f"/changes/{c['request_id']}/decide", {"decision": "approved", "reason": WHY}
        yield A2, "admin", "POST", f"/changes/{c['request_id']}/decide", {"decision": "approved" if c["request_id"][-1] in "02468ace" else "rejected", "reason": WHY}
    for agent, action in (("tracer", "suspend"), ("tracer", "suspend"), ("tracer", "reinstate"), ("tracer", "promote"), ("nobody", "suspend"), ("friday", "suspend")):
        for reason in (WHY, "no"):
            yield A1, "admin", "POST", f"/friday/agents/{agent}/{action}", {"reason": reason}
    for on, reason in ((True, ""), (True, WHY), (False, "no"), (False, WHY)):
        yield REV, "reviewer", "POST", "/ops/stop", {"on": on, "reason": reason}
        yield A1, "admin", "POST", "/ops/stop", {"on": on, "reason": reason}
    for value in (0.9, 0.5, 2.0):
        yield GOV, "governance", "POST", "/quality/what-if", {"review_confidence": value}
    for path, body in (("quality/run", None), ("quality/rule-set", {"version": "0"}), ("quality/rule-set/back", None), ("quality/accept-evidence", {"reason": WHY}), ("learning/sweep", None), ("ops/challenger", None), ("ops/alerts/seen", None), ("ops/alerts/seen", None), ("health/work/missing/retry", None), ("ops/jobs/nothing", None), ("ops/jobs/health", None), ("ops/jobs/ledger", None)):
        yield A1, "admin", "POST", f"/{path}", body
    yield A1, "admin", "POST", "/quality/rule-set", {"version": engine.load_rules(engine.RULES_PATH.with_name("challenger.yaml"))["version"]}
    for p in store.select("proposals", order="proposal_id asc")[:4]:
        for decision in ("maybe", "rejected", "approved"):
            yield A2, "admin", "POST", f"/learning/proposals/{p['proposal_id']}/decide", {"decision": decision, "reason": WHY}


QUERIES = ["/desk/items?list=" + x for x in ("waiting", "held", "check_at_target", "odd", "")] + ["/desk/items?" + x for x in ("type=reply", "type=odd", "verdict=ai_wrong", "cause=wrong_time_window", "proof=passed", "proof=none", "assignee=me", "assignee=none", "overdue=true", "order=due", "order=due&overdue=true", "order=odd", "page=2&page_size=3", "page=0", "page_size=9999", "asset=main.finance.revenue")] + [
    "/incidents?" + x for x in ("status=active", "severity=critical", "severity=critical,major&page_size=1", "days=1", "days=900", "status=odd", "page=9")] + ["/audit?" + x for x in ("subject=net", "since=2026-12-15", "until=2026-12-15", "since=soon", "q=approved", "q=%25", "page=2&page_size=2", "action=fix.approved", "actor=nobody")] + [
    "/audit/export?format=" + x for x in ("jsonl", "jsonl&q=approved", "csv&action=verdict.issued", "csv&since=2026-12-15T10:00:00Z", "odd")] + ["/search?q=" + x for x in ("revenue&limit=2", "case", "fix", "a", "%25", "north%20west", "agent", "incident", "verdict.issued")] + [
    "/cases?" + x for x in ("domain=finance", "planted=true", "q=%25", "q=_", "state=open", "cause=odd", "page=99", "page_size=0")] + ["/recalls?state=" + x for x in ("open", "odd")] + ["/changes?state=" + x for x in ("waiting", "approved", "odd")] + ["/health?hours=" + x for x in ("1", "720", "0")] + ["/board?case_id=missing", "/known-issues/lookup?q=zzz"]
