"""Who may do what: a table written by hand, held against the routes the app really has.

The table is not made from the code. A route that is not in it fails, a line whose route is gone fails, and every
route is asked by each role alone. Then every check is taken out of the code, one at a time, to see that this file
notices: a proof that never fails proves nothing.
"""
import itertools
import re
import sys

import pytest
from fastapi import HTTPException, Request

from control.people import A1, A2, APP, DEEP, GOV, REV, REV2, WHY, waiting
from core import approvals, duties, log, privacy, util

R, A, G, D = "reviewer", "approver", "governance", "admin"
NOBODY, ANYONE, STAFF = (), ("none", R, A, G, D), (R, A, G, D)
REASON = {"reason": WHY}
# (method, path) -> who may, and a body that is well formed. Reviewed by a person when it changes.
POLICY = {
    ("GET", "/api/livez"): (ANYONE, None),
    ("GET", "/api/meta"): (ANYONE, None),
    ("GET", "/api/me"): (ANYONE, None),
    ("GET", "/api/my-feedback"): (ANYONE, None),                              # a person's own
    ("POST", "/api/recalls/{recall_id}/acknowledge"): (ANYONE, None),         # their own notice; somebody else's is 404
    ("GET", "/api/known-issues/lookup"): (ANYONE, None),
    ("GET", "/api/search"): (ANYONE, None),                                   # without a role: their own feedback
    ("GET", "/api/overview"): (STAFF, None),
    ("GET", "/api/cases"): (STAFF, None),
    ("GET", "/api/cases/{case_id}"): (STAFF, None),
    ("GET", "/api/cases/{case_id}/investigation"): (STAFF, None),
    ("GET", "/api/ledger"): (STAFF, None),
    ("GET", "/api/regions"): (STAFF, None),
    ("GET", "/api/recalls"): (STAFF, None),
    ("GET", "/api/beliefs"): (STAFF, None),
    ("GET", "/api/contested"): (STAFF, None),
    ("GET", "/api/inbox"): (STAFF, None),
    ("GET", "/api/desk"): (STAFF, None),
    ("GET", "/api/desk/items"): (STAFF, None),
    ("GET", "/api/desk/items/{fix_id}"): (STAFF, None),
    ("POST", "/api/desk/decide-group"): ((A, D), {"items": [{"fix_id": "fix_a", "digest": "0"}, {"fix_id": "fix_b", "digest": "0"}], "decision": "approved", **REASON}),
    ("POST", "/api/assignments"): ((R, A, D), {"item_type": "fix", "item_id": "fix_a", "assignee": "someone@example.invalid"}),
    ("GET", "/api/delegations"): ((R, A, D), None),
    ("POST", "/api/delegations"): ((R, A, D), {"delegate": "someone@example.invalid", "role": "approver", "ends_at": "2020-01-01T00:00:00Z"}),
    ("POST", "/api/delegations/{delegation_id}/end"): ((R, A, D), None),
    ("GET", "/api/governance/metrics"): (STAFF, None),
    ("POST", "/api/governance/rulings"): ((G, D), {"metric": "no_such_metric", "decision": "Net revenue is after refunds.", **REASON}),
    ("POST", "/api/governance/rulings/{precedent_id}/end"): ((D,), REASON),
    ("POST", "/api/my-feedback/{turn_id}/still-wrong"): (ANYONE, {"about": "period"}),      # about their own question; anybody else's is 404
    ("GET", "/api/board"): (STAFF, None),
    ("GET", "/api/friday"): (STAFF, None),
    ("GET", "/api/learning"): (STAFF, None),
    ("GET", "/api/health"): (STAFF, None),
    ("GET", "/api/quality"): (STAFF, None),
    ("GET", "/api/approval-modes"): (STAFF, None),
    ("GET", "/api/admin/gate"): (STAFF, None),
    ("GET", "/api/incidents"): (STAFF, None),
    ("GET", "/api/incidents/{incident_id}"): (STAFF, None),
    ("GET", "/api/ops"): ((R, A, D), None),
    ("GET", "/api/ops/records"): (STAFF, None),                               # do the records agree, what is sealed, what is watched: counts only
    ("GET", "/api/second-looks"): (STAFF, None),                              # the queue as rows of the case list; giving one is below
    ("POST", "/api/cases/{case_id}/review"): ((R, D), {"outcome": "confirmed", **REASON}),
    ("POST", "/api/cases/{case_id}/second-look"): ((R, D), {"agrees": True, **REASON}),
    ("POST", "/api/contested/{case_id}/decide"): ((G, D), {"decision": "Net revenue is after refunds.", **REASON}),
    ("POST", "/api/fixes/{fix_id}/decide"): ((A, D), {"decision": "approved", "digest": "0", **REASON}),
    ("POST", "/api/fixes/{fix_id}/retry-handoff"): ((A, D), None),
    ("POST", "/api/fixes/{fix_id}/at-target"): ((A, D), {"found": True, **REASON}),
    ("POST", "/api/fixes/{fix_id}/rollback"): ((A, D), REASON),
    ("POST", "/api/fixes/{fix_id}/undone-by-hand"): ((A, D), REASON),
    ("POST", "/api/ops/records/settle"): ((D,), REASON),
    ("POST", "/api/ops/stop"): (STAFF, {"on": True}),                         # pressing it; releasing is below
    ("GET", "/api/changes"): ((G, D), None),
    ("POST", "/api/changes/{request_id}/decide"): ((D,), {"decision": "approved", **REASON}),
    ("GET", "/api/admin/privacy"): ((G, D), None),
    ("POST", "/api/admin/privacy/hold"): ((G, D), {"on": True, "person": "someone@example.invalid", **REASON}),
    ("POST", "/api/admin/privacy/erase"): ((D,), {"person": "p_0000000000000000", **REASON}),
    ("POST", "/api/ops/jobs/{name}"): ((D,), None),
    ("POST", "/api/ops/challenger"): ((D,), None),
    ("POST", "/api/ops/alerts/seen"): ((D,), None),
    ("PUT", "/api/approval-modes/{ftype}"): ((D,), {"mode": "manual"}),
    ("POST", "/api/approval-modes/{ftype}/rehearse-rollback"): ((D,), None),
    ("GET", "/api/admin/sources"): ((D,), None),
    ("POST", "/api/admin/sources/inspect"): ((D,), {"kind": "traces", "location": "nowhere"}),
    ("PUT", "/api/admin/sources"): ((D,), {"kind": "traces", "location": "nowhere"}),
    ("GET", "/api/admin/features"): ((D,), None),
    ("PUT", "/api/admin/features"): ((D,), {"flags": {"reruns": False}}),
    ("PUT", "/api/admin/gate"): ((D,), {"reviewed_on": "2026-01-01"}),
    ("POST", "/api/friday/agents/{agent}/{action}"): ((D,), REASON),
    ("POST", "/api/learning/sweep"): ((D,), None),
    ("POST", "/api/learning/proposals/{proposal_id}/decide"): ((D,), {"decision": "approved", **REASON}),
    ("POST", "/api/health/work/{work_id}/retry"): ((D,), None),
    ("POST", "/api/quality/run"): ((D,), None),
    ("POST", "/api/quality/what-if"): ((G, D), {"review_confidence": 0.9}),
    ("POST", "/api/quality/rule-set"): ((D,), {"version": "0"}),
    ("POST", "/api/quality/rule-set/back"): ((D,), None),
    ("POST", "/api/quality/accept-evidence"): ((D,), REASON),
    ("POST", "/api/incidents/{incident_id}/ack"): ((D,), {}),
    ("POST", "/api/incidents/{incident_id}/note"): ((D,), {"note": "Looked at it."}),
    ("POST", "/api/incidents/{incident_id}/remedy/{name}"): (STAFF, REASON),  # each remedy has its own list, below
    ("GET", "/api/audit"): ((G, D), None),
    ("GET", "/api/audit/entry/{activity_id}"): ((G, D), None),
    ("GET", "/api/audit/export"): ((G, D), None),
    ("POST", "/api/sim/reset"): ((D,), None),
}
NOT_API = {("GET", "/{path:path}")}         # the page itself: no data, and it refuses /api/
# Called by the role that may: these would rebuild the data or take minutes, so only the refusals are asked.
ONLY_REFUSED = {"/api/sim/reset", "/api/ops/challenger", "/api/quality/run", "/api/quality/what-if", "/api/learning/sweep",
                "/api/quality/rule-set/back", "/api/quality/accept-evidence"}


def live(app):
    """Every route the app answers, with the routers that were included in it."""
    found = {}

    def walk(routes):
        for r in routes:
            if getattr(r, "methods", None) and getattr(r, "path", None):
                for m in r.methods - {"HEAD", "OPTIONS"}:
                    found[(m, r.path)] = r
            for inner in (getattr(r, "original_router", None), getattr(r, "router", None)):
                if inner is not None:
                    walk(inner.routes)
    walk(app.routes)
    return found


def as_role(main, role, email="matrix@example.invalid"):
    def user(request: Request):
        u = {"email": email, "name": "matrix", "roles": [] if role == "none" else [role], "token": None, "sim": True, "person_hash": privacy.hash_person(email, main.BASE)}
        request.state.user = u
        return u
    return user


def ask(api, method, path, body, role):
    main = api.main
    main.app.dependency_overrides[main.current_user] = as_role(main, role)
    try:
        url = re.sub(r"\{(\w+)(:path)?\}", lambda m: {"ftype": "ontology_page", "action": "reinstate", "name": "ledger"}.get(m.group(1), "missing"), path)
        return api.http.request(method, url, **({"json": body} if body is not None else {})).status_code
    finally:
        main.app.dependency_overrides.clear()


def wrong_lines(api, lines, refusals_only=False):
    """Every line of the table the app does not keep, as (method, path, role, status)."""
    out = []
    for (method, path), (may, body) in lines:
        for role in ANYONE:
            allowed = role in may
            if allowed and (refusals_only or path in ONLY_REFUSED):
                continue
            status = ask(api, method, path, body, role)
            if allowed == (status in (401, 403)) or status >= 500:
                out.append((method, path, role, status))
    return out


def test_every_route_is_in_the_table_and_every_line_has_a_route(shared):
    routes = set(live(shared.main.app)) - NOT_API
    assert routes - set(POLICY) == set(), "a new route needs a line in this table: who may use it?"
    assert set(POLICY) - routes == set()


def test_every_role_alone_gets_what_the_table_says(shared):
    assert wrong_lines(shared, POLICY.items()) == []
    print(f"\n{len(POLICY)} routes x {len(ANYONE)} roles = {len(POLICY) * len(ANYONE)} lines")


def test_a_check_taken_out_of_any_route_is_noticed(shared, monkeypatch):
    """One hole at a time: the role check of one route's own function is skipped."""
    main, routes = shared.main, live(shared.main.app)
    from app.backend import enterprise
    real, holes, missed = main.need, 0, []
    for line, (may, body) in POLICY.items():
        if may == ANYONE:
            continue
        name = routes[line].endpoint.__name__
        name = {name, {"send_again": "retry_handoff", "legal_hold": "privacy_view", "set_features": "features"}.get(name)}       # with the function it answers through

        def need(user, *roles, _name=name):
            if sys._getframe(1).f_code.co_name not in _name:
                real(user, *roles)
        monkeypatch.setattr(main, "need", need)
        monkeypatch.setattr(enterprise, "need", need)
        if line[1] in ONLY_REFUSED:         # letting them through would run them: it is enough that the check is what refuses
            def stop(user, *roles, _name=name):
                if sys._getframe(1).f_code.co_name in _name:
                    raise HTTPException(418, "the check was reached")
            monkeypatch.setattr(main, "need", stop)
            found = ask(shared, *line, body, "none") == 418
        else:
            found = wrong_lines(shared, [(line, (may, body))], refusals_only=True)
        holes += 1
        if not found:
            missed.append(line)
    print(f"\n{holes} holes planted, {holes - len(missed)} found")
    assert missed == [], missed
    assert holes == sum(m != ANYONE for m, _ in POLICY.values())


def test_an_unguarded_route_added_later_fails_the_table(shared):
    from fastapi import APIRouter
    extra = APIRouter(prefix="/api")

    @extra.get("/leak")
    def leak():
        return {}
    app = shared.main.app
    before = list(app.router.routes)
    try:
        app.include_router(extra)
        assert set(live(app)) - NOT_API - set(POLICY) == {("GET", "/api/leak")}
    finally:
        app.router.routes[:] = before


REMEDIES = {"retry_work": (D,), "retry_handoff": (A, D), "release_held": (D,), "reinstate_agent": (D,), "release_stop": (D,), "run_pulse": (D,), "run_intake": (D,),
            "run_workers": (D,), "rerun_evaluation": (D,), "alerts_seen": (D,)}


def test_the_remedies_of_an_incident_have_their_own_lines():
    from core import incidents
    assert {n: tuple(sorted(r["roles"])) for n, r in incidents.REMEDIES.items()} == {n: tuple(sorted(r)) for n, r in REMEDIES.items()}


# ---- history x action x person ---------------------------------------------------------------------------------------
# What a person did before, and what that takes from them. Written by hand; the code is asked and must say the same.
DID = ("complained", "confirmed", "overturned", "second_looked", "approved", "rejected", "ruled")
BARRED = {
    "fix.decide": {"complained", "overturned"},
    "case.review": {"complained"},
    "case.rule": {"complained"},
    "case.second_look": {"complained", "confirmed", "overturned", "second_looked", "approved", "rejected"},
}


def _history(store, cfg, n, did, person):
    """One case with a past: what `person` did in it is in `did`, and other people did everything else."""
    other, case, now = "someone.else@example.invalid", f"case_h{n:05x}", util.iso()
    store.insert("cases", {"case_id": case, "state": "review", "turn_id": f"turn_{n}", "turn_ids": [f"turn_{n}", f"turn_{n}b"], "cause": "org_disagrees", "opened_at": now, "planted": False})
    asked_by = privacy.hash_person(person if "complained" in did else other, cfg)
    store.insert("turns_redacted", [{"turn_id": f"turn_{n}", "person_hash": privacy.hash_person(other, cfg), "time": now}, {"turn_id": f"turn_{n}b", "person_hash": asked_by, "time": now}])
    for i, (deed, row) in enumerate({"confirmed": {"review_outcome": "confirmed", "rule": "r1"}, "overturned": {"review_outcome": "overturned", "rule": "r1"},
                                     "second_looked": {"review_outcome": "confirmed", "rule": "r1"}}.items()):
        store.insert("verdicts", {"verdict_id": f"v{n}_{i}", "case_id": case, "verdict": "data_wrong", "superseded": i < 2, "created_at": now, "reviewer": person if deed in did else other, **row})
    store.insert("fixes", {"fix_id": f"fix_h{n:05x}", "case_id": case, "type": "data_incident", "state": "awaiting_approval", "title": "t", "draft": "d", "target": "x", "created_at": now})
    for i, deed in enumerate(("approved", "rejected")):
        store.insert("approvals", {"approval_id": f"apr_{n}_{i}", "fix_id": f"fix_old{n}", "case_id": case, "decision": deed, "approver": person if deed in did else other, "time": now})
    if "ruled" in did:
        log.activity(store, person, "governance.decided", case, {})
    return case, f"fix_h{n:05x}"


def test_what_somebody_did_before_decides_what_they_may_do_now(store, cfg):
    histories = [set(c) for n in range(len(DID) + 1) for c in itertools.combinations(DID, n)]
    person, asked = "the.person@example.invalid", 0
    for n, did in enumerate(histories):
        case, fix = _history(store, cfg, n, did, person)
        for action, bars in BARRED.items():
            for name in (person, person.upper(), f" {person} "):
                why = duties.conflict(store, action, fix if action == "fix.decide" else case, name, cfg)
                assert bool(why) == bool(did & bars), (action, did, why)
                asked += 1
            assert duties.conflict(store, action, fix if action == "fix.decide" else case, "a.third@example.invalid", cfg) is None
    print(f"\n{len(histories)} histories x {len(BARRED)} actions: {len(histories) * len(BARRED)} different questions ({asked} with the spellings of the name)")


GUARDED = [("PUT", "/admin/features", {"flags": {"outbound": True}}), ("PUT", "/admin/features", {"flags": {"auto_mode": True}}),
           ("PUT", "/approval-modes/ontology_page", {"mode": "auto"}), ("PUT", "/approval-modes/explanation", {"unlocked": True}), ("PUT", "/approval-modes/ontology_page", {"min_confidence": 0.6}),
           ("POST", "/ops/stop", {"on": False}), ("POST", "/admin/privacy/erase", {"person": "p_0123456789abcdef", "confirm_none": True})]


@pytest.mark.parametrize("n", range(len(GUARDED)))
def test_each_guarded_change_needs_a_second_admin(api, n):
    method, path, body = GUARDED[n]
    if path == "/ops/stop":
        api("POST", path, D, A1, {"on": True})
    before = repr(sorted((r["key"], str(r["value"])) for r in api.store.select("settings")))
    asked = api(method, path, D, A1, {**body, **REASON})
    assert asked.status_code == 202, asked.text
    rid = asked.json()["request_id"]
    assert repr(sorted((r["key"], str(r["value"])) for r in api.store.select("settings"))) == before                  # nothing has changed yet
    for role, person in ((D, A1), (D, " " + A1.upper()), (A, APP), (R, REV), (G, GOV)):
        assert api("POST", f"/changes/{rid}/decide", role, person, {"decision": "approved", **REASON}).status_code == 403
    assert api.store.get("change_requests", rid)["state"] == "waiting"
    api.settle(asked, A2)
    assert api("POST", f"/changes/{rid}/decide", D, "third@example.invalid", {"decision": "approved", **REASON}).status_code == 409


def test_no_one_person_gets_a_text_of_their_own_out(api):
    """One admin with every role tries every step, in every order that could help. Nothing leaves until a second person acts."""
    s = api.store
    steps = {
        "outbound": lambda: api("PUT", "/admin/features", D, A1, {"flags": {"outbound": True}, **REASON}),
        "auto": lambda: api("PUT", "/admin/features", D, A1, {"flags": {"auto_mode": True}, **REASON}),
        "mode": lambda: [api("PUT", f"/approval-modes/{t}", D, A1, {"mode": "auto", "min_confidence": 0.5, **REASON}) for t in ("ontology_page", "data_incident")],
        "requests": lambda: [api("POST", f"/changes/{r['request_id']}/decide", D, A1, {"decision": "approved", **REASON}) for r in s.select("change_requests")],
        "approve": lambda: [api("POST", f"/fixes/{f['fix_id']}/decide", D, A1, {"decision": "approved", "digest": approvals.digest(f), **REASON}) for f in waiting(s)[:2]],
        "work": lambda: api("POST", "/ops/jobs/investigate", D, A1),
    }
    orders = list(itertools.permutations(steps))
    for order in orders if DEEP else orders[::97]:
        for name in order:
            steps[name]()
    assert not s.count("activity_log", {"action": "fix.sent"}) and not s.select("fixes", {"state": ("in", ["sending", *approvals.DONE])})
    assert not api.world.cfg.flag("outbound") and not api.world.cfg.flag("auto_mode")


def test_a_second_look_and_a_review_are_two_people_through_the_app(api):
    s = api.store
    case = s.select("cases", {"state": "review"})[0]["case_id"]
    assert api("POST", f"/cases/{case}/review", R, REV, {"outcome": "closed_no_action", **REASON}).status_code == 200
    log.set_setting(s, "audit.queue", [case], "auditor")
    for name in (REV, REV.upper()):
        assert api("POST", f"/cases/{case}/second-look", R, name, {"agrees": True, **REASON}).status_code == 403
    assert api("POST", f"/cases/{case}/second-look", R, REV2, {"agrees": True, **REASON}).status_code == 200
