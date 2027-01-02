"""Whoever is refused has changed nothing. Every route that writes is asked by every role that may not, with a request that would
change something: the answer is 403 and the store is what it was. Then somebody who may asks for the same, and it is not."""
import re

import pytest

from app.backend import enterprise
from board.schema import TABLES
from core import approvals, controls, duties, erasure, util
from core.log import set_setting
from rules import engine
from tests.behaviour.desk import WHY
from tests.behaviour.test_over_http import a  # noqa: F401
from tests.behaviour.test_screens_data import case, turn
from tests.control.people import A1, A2, GOV
from tests.control.test_authorisation import ANYONE, NOT_API, POLICY, as_role, live

R, A, G, D = "reviewer", "approver", "governance", "admin"
STAFF = (R, A, G, D)
OTHER = "somebody@example.invalid"
REASON = {"reason": WHY}


def read(f):
    return {"fix_id": f["fix_id"], "digest": approvals.digest(f)}


# Route, who may, what is sent, and on what: each would change something in the world below. Written by hand, apart from the code.
# A third function makes the world such that the request means something.
ASKED = [
    ("POST /cases/{case_id}/review", (R, D), lambda w: {"outcome": "confirmed", **REASON}, lambda w: w.doubtful["case_id"]),
    ("POST /cases/{case_id}/second-look", (R, D), lambda w: {"agrees": True, **REASON}, lambda w: w.drawn["case_id"]),
    ("POST /contested/{case_id}/decide", (G, D), lambda w: {"decision": "Net revenue is after refunds.", **REASON}, lambda w: w.contested["case_id"]),
    ("POST /governance/rulings", (G, D), lambda w: {"metric": "margin", "decision": "Net revenue is after refunds.", **REASON}),
    ("POST /governance/rulings/{precedent_id}/end", (D,), lambda w: REASON, lambda w: w.ruling["precedent_id"]),
    ("POST /fixes/{fix_id}/decide", (A, D), lambda w: {"decision": "approved", "digest": approvals.digest(w.waits[0]), **REASON}, lambda w: w.waits[0]["fix_id"]),
    ("POST /desk/decide-group", (A, D), lambda w: {"items": list(map(read, w.waits)), "decision": "approved", **REASON}),
    ("POST /fixes/{fix_id}/retry-handoff", (A, D), None, lambda w: w.failed["fix_id"]),
    ("POST /fixes/{fix_id}/at-target", (A, D), lambda w: {"found": True, **REASON}, lambda w: w.unsure["fix_id"]),
    ("POST /fixes/{fix_id}/rollback", (A, D), lambda w: REASON, lambda w: w.sent["fix_id"]),
    ("POST /fixes/{fix_id}/undone-by-hand", (A, D), lambda w: REASON, lambda w: w.taken_back["fix_id"]),
    ("POST /assignments", (R, A, D), lambda w: {"item_type": "fix", "item_id": w.waits[0]["fix_id"], "assignee": OTHER}),
    ("POST /delegations", (D,), lambda w: {"person": A2, "delegate": OTHER, "role": "approver", "ends_at": util.ago(days=-2)}),
    ("POST /delegations/{delegation_id}/end", (D,), None, lambda w: w.lent["delegation_id"]),
    ("POST /ops/stop", STAFF, lambda w: {"on": True}),
    ("POST /ops/stop", (D,), lambda w: {"on": False, **REASON}, None, lambda w: controls.set_stop(w.store, True, OTHER, WHY)),
    ("POST /ops/records/settle", (D,), lambda w: {"check_id": "chk", **REASON}, None, lambda w: w.b.add("audit_checks", check_id="chk", ok=False, at=util.iso(), differences=1, found="f", rows_checked=1)),
    ("POST /ops/jobs/{name}", (D,), None, lambda w: "ledger"),
    ("POST /ops/challenger", (D,), None),
    ("POST /ops/alerts/seen", (D,), None),
    ("POST /changes/{request_id}/decide", (D,), lambda w: {"decision": "approved", **REASON}, lambda w: w.change),
    ("POST /admin/privacy/hold", (G, D), lambda w: {"on": True, **REASON}),
    ("POST /admin/privacy/hold", (G, D), lambda w: {"on": True, "person": OTHER, "confirm_none": True, **REASON}),
    ("POST /admin/privacy/hold", (G,), lambda w: {"on": False, **REASON}, None, lambda w: erasure.hold(w.store, w.b.cfg, GOV, True, WHY)),
    ("POST /admin/privacy/erase", (D,), lambda w: {"person": "p_0000000000000000", "confirm_none": True, **REASON}),
    ("PUT /approval-modes/{ftype}", (D,), lambda w: {"min_confidence": 0.99, **REASON}, lambda w: "data_incident"),
    ("PUT /approval-modes/{ftype}", (D,), lambda w: {"mode": "auto", **REASON}, lambda w: "data_incident"),
    ("POST /approval-modes/{ftype}/rehearse-rollback", (D,), None, lambda w: "data_incident"),
    ("PUT /admin/sources", (D,), lambda w: {"kind": "traces", "location": ""}),
    ("PUT /admin/features", (D,), lambda w: {"flags": {"reruns": True}, **REASON}),
    ("PUT /admin/features", (D,), lambda w: {"flags": {"outbound": True}, **REASON}),
    ("PUT /admin/gate", (D,), lambda w: {"reviewed_on": "2026-01-01", **REASON}),
    ("POST /friday/agents/{agent}/{action}", (D,), lambda w: REASON, lambda w: ("verifier", "suspend")),
    ("POST /learning/sweep", (D,), None),
    ("POST /learning/proposals/{proposal_id}/decide", (D,), lambda w: {"decision": "rejected", **REASON}, lambda w: w.proposal["proposal_id"]),
    ("POST /health/work/{work_id}/retry", (D,), None, lambda w: w.work["work_id"]),
    ("POST /quality/run", (D,), None),
    ("POST /quality/rule-set", (D,), lambda w: {"version": engine.load_rules()["version"]}, None, lambda w: w.other_rules()),
    ("POST /quality/rule-set/back", (D,), None, None, lambda w: w.other_rules()),
    ("POST /quality/accept-evidence", (D,), lambda w: REASON),
    ("POST /incidents/{incident_id}/ack", (D,), lambda w: {"owner": OTHER}, lambda w: "i1"),
    ("POST /incidents/{incident_id}/note", (D,), lambda w: {"note": "Looked at it."}, lambda w: "i1"),
    ("POST /incidents/{incident_id}/remedy/{name}", (D,), lambda w: REASON, lambda w: ("i1", "alerts_seen")),
    ("POST /sim/reset", (D,), None),
]
READS = {("POST", "/api/admin/sources/inspect"), ("POST", "/api/quality/what-if")}         # they answer a question and keep nothing


@pytest.fixture()
def world(a, monkeypatch):  # noqa: F811
    """A board on which every one of these requests has something to change."""
    b = a.b
    for k in range(20):         # enough people ask about the subject for everybody to see what became of it
        b.add("turns_redacted", turn_id=f"x{k}", domain="sales", person_hash=f"p{k}", team="alpha", time=util.ago(days=40))
    made = lambda tid, state="act", **kw: (turn(b, tid, person=tid, domain="sales"), case(b, tid, state, **kw))[1]  # noqa: E731
    a.doubtful, a.drawn, a.contested, c = made("t1", "review"), made("t2", "learn"), made("t3", "review", cause="org_disagrees", metric="margin"), made("t4", cause="ai_wrong", assets=["main.gold.sales"])
    for x in (a.doubtful, a.drawn, c):
        b.verdict(x)
    b.verdict(a.contested, "org_disagrees", None), set_setting(b.store, "audit.queue", [a.drawn["case_id"]], "auditor")
    a.ruling = b.add("precedents", pattern_key="a ruled question", state="active", scope="pattern", binding=True, verdict="org_disagrees")
    a.waits = [b.fix(c, state="awaiting_approval") for _ in range(2)]
    a.failed, a.unsure, a.sent, a.taken_back = (b.fix(c, state=s, handoff_ref=r) for s, r in (("failed", None), ("check_at_target", None), ("watching", "ref-1"), ("reverted", "ref-2")))
    a.lent = b.add("delegations", person=A2, delegate=OTHER, role="approver", starts_at=util.ago(days=1), ends_at=util.ago(days=-1), granted_by=A2, state="open")
    a.work, a.proposal = b.add("work", kind="investigate", subject=c["case_id"], state="dead", attempts=3), b.add("proposals", kind="threshold", target="review_confidence", change={"from": 0.7, "to": 0.8}, state="proposed", replay={}, proposed_by="auditor")
    b.add("alerts", kind="k", message="m", subject="s", seen=False)
    a.change = duties.request(b.store, "features", "", {"flags": {"auto_mode": True}}, OTHER, WHY, b.cfg)["request_id"]
    a.other_rules = lambda: set_setting(b.store, "rules.active", {"version": "other", "rules": {**engine.load_rules(), "version": "other"}}, OTHER)
    offer = {"name": "alerts_seen", "label": "l", "calls": "c", "roles": [D], "available": True, "why_not": None, "needs_reason": False, "target_kind": None, "targets": []}
    found = {"id": "i1", "kind": "k", "active": True, "status": "open", "severity": "warn", "cause": "c", "title": "t", "owner": None}
    monkeypatch.setattr(enterprise.incidents, "get", lambda store, cfg, i: {**found, "remedies": [dict(offer)]} if i == "i1" else None)
    monkeypatch.setattr(a.main, "demo_seed", lambda: None)
    yield a
    a.main.app.dependency_overrides.clear()


def kept(store) -> dict:
    """Every row of every table, but for the note that somebody was refused."""
    return {t: sorted(repr(r) for r in store.select(t) if r.get("action") != "auth.refused") for t in TABLES}


def ask(w, line, role):
    """(the answer, whether the store is another one now). The person has this one role and no other."""
    (method, path), body, ids, main = line[0].split(" "), line[2], line[3] if len(line) > 3 and line[3] else lambda w: (), w.main
    given = ids(w)
    names = iter([given] if isinstance(given, str) else given)
    body, before = body(w) if body else None, kept(w.store)
    main.app.dependency_overrides[main.current_user] = as_role(main, role, A1)
    r = w.http.request(method, "/api" + re.sub(r"\{\w+\}", lambda m: next(names), path), **({"json": body} if body is not None else {}))
    return r, kept(w.store) != before


@pytest.mark.parametrize("line", ASKED, ids=[f"{n} {x[0]}" for n, x in enumerate(ASKED)])
def test_who_is_refused_has_changed_nothing(world, line):
    if tuple(line[0].replace(" ", " /api").split(" ")) not in live(world.main.app):
        pytest.skip("this route is not there yet")
    if len(line) > 4:
        line[4](world)
    for role in ("none", *STAFF):
        if role not in line[1]:
            r, changed = ask(world, line, role)
            assert r.status_code == 403 and not changed, (role, r.status_code, changed)
    r, changed = ask(world, line, line[1][-1])
    assert r.status_code in (200, 202) and changed, (r.status_code, r.text)        # so there was something to change


def test_every_route_that_writes_is_asked():
    from app.backend import main
    asked = {tuple(x[0].replace(" ", " /api").split(" ")) for x in ASKED}
    closed = {x for x in live(main.app) if x[0] != "GET" and x not in NOT_API and POLICY[x][0] != ANYONE}
    assert closed - asked - READS == set(), "a new route that writes needs a line above: who may, and what would it change?"
