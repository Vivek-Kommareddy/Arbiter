"""The desk: every waiting fix can be reached, the counts are the store's, and one decision covers several fixes only when they are alike."""
import os
import random
from collections import Counter
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from app.backend import desk, main
from control.people import APP, REV, WHY, Api
from core import approvals, util
from core.config import Config
from core.log import set_setting
from product import stores

DEEP = os.environ.get("ARBITER_DEEP") == "1"
CFG = Config.load()
USER = {"email": APP, "roles": ["approver"], "name": "x"}


def _queue(s, rng, n):
    """A desk of n waiting fixes, written straight: many share a priority and a time, so the order has ties to settle."""
    now = util.now()
    cases = [{"case_id": f"c{i}", "state": rng.choice(["prove", "prove", "learn"]), "turn_id": f"t{i}", "turn_ids": [f"t{i}"], "cause": rng.choice(["ai_wrong", "data_wrong"]), "sub_cause": rng.choice([None, "wrong_source"]),
              "priority": rng.choice([None, 1.0, 2.0, 2.0, 5.5]), "assets": rng.choice([["a"], ["b"], ["a", "b"], []]), "confidence": 0.9, "planted": False, "opened_at": util.iso(now)} for i in range(max(1, n // 2))]
    times = [util.iso(now - timedelta(hours=h)) for h in (1, 30, 49, 100)]
    fixes = [{"fix_id": f"f{i:05d}", "case_id": rng.choice(cases)["case_id"], "type": rng.choice(["ontology_page", "data_incident", "reply", "recall_notice", "explanation"]), "state": "awaiting_approval", "draft": f"d{i}",
              "title": "t", "target": rng.choice(["x", "x", "y"]), "created_at": rng.choice(times), "cause": None, "proof": rng.choice([None, {"status": "passed"}, {"status": "failed"}])} for i in range(n)]
    s.insert("cases", cases)
    if fixes:
        s.insert("fixes", rng.sample(fixes, len(fixes)))        # the store hands ties back in no order one may lean on
    return {c["case_id"]: c for c in cases}, fixes


def _alike(a, b, cases):
    """Written from the plan: the same type, verdict (with its cause), assets, target and proof. Proof is only made for changes. Assets nobody knows are not the same."""
    x, y, proof = cases[a["case_id"]], cases[b["case_id"]], lambda f: (f["proof"] or {}).get("status") if f["type"] == "ontology_page" else None
    return a["type"] == b["type"] and a["type"] not in ("recall_notice", "explanation") and all(x[k] == y[k] for k in ("cause",)) and (x["sub_cause"] or x["cause"]) == (y["sub_cause"] or y["cause"]) \
        and sorted(x["assets"]) == sorted(y["assets"]) != [] and a["target"] == b["target"] and proof(a) == proof(b)


def test_nothing_on_a_desk_is_out_of_reach():
    """Generated desks of 0 to 60 fixes, now and then hundreds. Paging shows each waiting fix once, and stepping through one by one does too."""
    n, longest, sizes = 10_000 if DEEP else 150, 0, set()
    s = stores.empty()
    for seed in range(n):
        rng = random.Random(seed)
        for t in ("cases", "fixes"):
            s._run(f"DELETE FROM {t}", [])
        cases, fixes = _queue(s, rng, 600 if seed % 500 == 7 else rng.randrange(61))
        size, order = rng.choice([1, 3, 10, 25, 200]) if len(fixes) < 100 else 50, rng.choice(["priority", "due"])
        seen, page = [], 1
        while True:
            got = desk.items(s, s, CFG, USER, "waiting", page, size, order)
            seen += [r["fix_id"] for r in got["items"]]
            assert got["total"] == len(fixes) == got["counts"]["waiting"] and len(got["items"]) <= size
            if page >= got["pages"]:
                break
            page += 1
        assert sorted(seen) == [f["fix_id"] for f in fixes], seed
        rows = desk.short(s, CFG, "waiting")
        key = lambda f: (-(cases[f["case_id"]]["priority"] or 0), f["created_at"], f["fix_id"])     # noqa: E731
        assert [r["fix_id"] for r in rows] == [f["fix_id"] for f in sorted(fixes, key=key)]
        if len(fixes) <= 60:
            by_id = {f["fix_id"]: f for f in fixes}
            for r in rows:
                same = [f for f in fixes if _alike(by_id[r["fix_id"]], f, cases)]
                assert r["group_size"] == max(1, len(same)) and (r["group"] is None) == (len(same) < 2)
        longest, sizes = max(longest, len(fixes)), sizes | {len(fixes)}
    print(f"\n{n} desks, {len(sizes)} different lengths, longest {longest}")


def test_the_next_fix_leads_through_the_whole_desk():
    s = stores.empty()
    _, fixes = _queue(s, random.Random(3), 40)
    at, seen = desk.short(s, CFG, "waiting")[0]["fix_id"], []
    while at:
        one = desk.item(s, s, CFG, USER, at)
        assert one["before_id"] == (seen[-1] if seen else None)
        seen.append(at)
        at = one["next_id"]
    assert sorted(seen) == [f["fix_id"] for f in fixes]


@pytest.mark.parametrize("seed", range(30 if DEEP else 4))
def test_lists_filters_and_counts_are_the_stores(seed):
    s, rng = stores.empty(), random.Random(seed)
    rows = stores.fill(s, 120, rng)
    cases, fixes = {c["case_id"]: c for c in rows["cases"]}, rows["fixes"]
    want = {"waiting": [f for f in fixes if f["state"] == "awaiting_approval"], "held": [f for f in fixes if f["state"] == "approved"], "check_at_target": [f for f in fixes if f["state"] == "check_at_target"],
            "decided": [f for f in fixes if f["decided_at"] and f["state"] != "approved"]}
    said = Counter((a["decision"], a["mode"]) for a in rows["approvals"])
    for name, there in want.items():
        got = desk.items(s, s, CFG, USER, name, 1, 1000)
        assert {r["fix_id"] for r in got["items"]} == {f["fix_id"] for f in there} and {k: got["counts"][k] for k in want} == {k: len(v) for k, v in want.items()}
        assert (got["counts"]["approved_by_person"], got["counts"]["approved_auto"]) == (said["approved", "manual"], said["approved", "auto"])
        assert got["counts"]["rejected"] == said["rejected", "manual"] + said["rejected", "auto"] and got["counts"]["sent_back"] == said["sent_back", "manual"] + said["sent_back", "auto"]
        for key, real in {"type": lambda f: f["type"], "verdict": lambda f: cases[f["case_id"]]["cause"], "cause": lambda f: f["cause"] or cases[f["case_id"]]["sub_cause"] or cases[f["case_id"]]["cause"],
                          "proof": lambda f: (f["proof"] or {}).get("status", "none") if f["type"] in approvals.PROVABLE else "none"}.items():
            assert got["choices"][key] == sorted({real(f) for f in there if real(f)})
            for value in got["choices"][key]:
                some = desk.items(s, s, CFG, USER, name, 1, 1000, **{key: value})
                assert some["total"] == sum(real(f) == value for f in there) and some["choices"] == got["choices"]
        asset = "main.claims.t1"
        assert desk.items(s, s, CFG, USER, name, asset=asset)["total"] == sum(asset in cases[f["case_id"]]["assets"] for f in there)


def test_due_times_assignment_and_delegation():
    s = stores.empty()
    _, fixes = _queue(s, random.Random(5), 30)
    old = {f["fix_id"] for f in fixes if f["created_at"] < util.ago(hours=48)}
    got = desk.items(s, s, CFG, USER, overdue=True, page_size=100)
    assert {r["fix_id"] for r in got["items"]} == old and got["counts"]["overdue"] == len(old)
    late = sorted(old)[0]
    s.insert("activity_log", {"activity_id": "x", "time": util.iso(), "actor": "prover", "action": "fix.submitted", "subject": late})       # it came to the desk only now: the time runs from here
    assert desk.items(s, s, CFG, USER)["counts"]["overdue"] == len(old) - 1
    s.insert("assignments", [{"assignment_id": "1", "item_type": "fix", "item_id": "f00001", "assignee": APP.upper(), "state": "open", "due_at": util.ago(hours=1)},
                             {"assignment_id": "2", "item_type": "fix", "item_id": "f00002", "assignee": "away@example.invalid", "state": "open", "due_at": None},
                             {"assignment_id": "3", "item_type": "fix", "item_id": "f00003", "assignee": APP, "state": "released", "due_at": None}])
    ids = lambda **k: {r["fix_id"]: r["assigned_for"] for r in desk.items(s, s, CFG, USER, page_size=100, **k)["items"]}      # noqa: E731
    assert ids(assignee="me") == {"f00001": None} and len(ids(assignee="nobody")) == 28
    dates = {"starts_at": util.ago(days=1), "ends_at": util.iso(util.now() + timedelta(days=1))}
    for i, more in enumerate(({"role": "approver", "delegate": APP}, {"role": "reviewer", "delegate": APP}, {"role": "approver", "delegate": REV}, {"role": "approver", "delegate": APP, "ends_at": util.ago(minutes=1)},
                              {"role": "approver", "delegate": APP, "state": "ended"})):
        s.insert("delegations", {"delegation_id": str(i), "person": "away@example.invalid" if i == 0 else f"other{i}@example.invalid", "state": "open", **dates, **more})
    assert ids(assignee="me") == {"f00001": None, "f00002": "away@example.invalid"} and list(desk.standing_in(s, APP)) == ["away@example.invalid"]


# ---- through the app ------------------------------------------------------------------------------------------------------
@pytest.fixture()
def api():
    s, now = stores.empty(), util.iso()       # one moment for all: a case opened a millisecond before its fifth person asked is withheld
    s.insert("cases", [{"case_id": f"c{i}", "state": "prove", "turn_id": f"t{i}_0", "turn_ids": [f"t{i}_{k}" for k in range(6)], "cause": "data_wrong", "priority": 1.0, "assets": ["a"], "opened_at": now, "planted": False} for i in range(6)])
    s.insert("turns_redacted", [{"turn_id": f"t{i}_{k}", "time": now, "person_hash": f"p_{k}", "team": "a", "question": "What was it?", "answer": "5."} for i in range(6) for k in range(6)])      # enough people that nothing is withheld
    s.insert("verdicts", [{"verdict_id": f"v{i}", "case_id": f"c{i}", "verdict": "data_wrong", "confidence": 0.9, "superseded": False, "created_at": now} for i in range(6)])
    s.insert("fixes", [{"fix_id": f"f{i}", "case_id": f"c{i}", "type": "data_incident" if i < 5 else "recall_notice", "state": "awaiting_approval", "draft": f"Table {i}.", "title": "t", "target": "owner", "created_at": now} for i in range(6)])
    s.insert("fixes", {"fix_id": "f6", "case_id": "c5", "type": "recall_notice", "state": "awaiting_approval", "draft": "Table 6.", "title": "t", "target": "owner", "created_at": now})
    a = Api(s)
    from app.backend import guard
    guard.RATES.buckets.clear()
    yield a
    a.close()


def _pick(api, *ids, **more):
    rows = {r["fix_id"]: r["digest"] for r in api("GET", "/desk/items", "approver", APP).json()["items"]}
    return {"items": [{"fix_id": i, "digest": rows.get(i, "0")} for i in ids], "decision": "approved", "reason": WHY, **more}


def test_by_due_time_what_has_none_comes_last():
    s = stores.empty()
    _, fixes = _queue(s, random.Random(9), 12)
    for f in fixes[:3]:
        s.update("fixes", {"fix_id": f["fix_id"]}, {"created_at": None})
    due = [r["due_at"] for r in desk.items(s, s, CFG, USER, order="due", page_size=100)["items"]]
    assert due[-3:] == [None] * 3 and None not in due[:-3] and due[:-3] == sorted(due[:-3])


def test_a_group_is_decided_with_one_row_each(api):
    out = api("POST", "/desk/decide-group", "approver", APP, _pick(api, "f0", "f1", "f2")).json()
    assert (out["decided"], out["refused"]) == (3, 0) and all(r["ok"] for r in out["results"])
    rows = api.store.select("approvals")
    assert Counter(r["fix_id"] for r in rows) == {"f0": 1, "f1": 1, "f2": 1} and {r["approver"] for r in rows} == {APP}
    assert all(r["digest"] == approvals.digest(api.store.get("fixes", r["fix_id"])) and r["opened"][0].startswith("group:") for r in rows)
    assert {f["fix_id"] for f in api.store.select("fixes", {"state": "awaiting_approval"})} == {"f3", "f4", "f5", "f6"}


@pytest.mark.parametrize("ids", [("f0", "f5"), ("f0",), ("f0", "f0"), ("f0", "missing"), ("f5", "f6")])
def test_what_is_not_alike_is_never_decided_together(api, ids):
    assert api("POST", "/desk/decide-group", "approver", APP, _pick(api, *ids)).status_code == 400
    assert api.store.select("approvals") == [] and api.store.count("fixes", {"state": "awaiting_approval"}) == 7


def test_a_draft_that_changed_is_refused_and_the_rest_goes_on(api):
    body = _pick(api, "f0", "f1")
    api.store.update("fixes", {"fix_id": "f1"}, {"draft": "Another table."})
    out = api("POST", "/desk/decide-group", "approver", APP, body).json()
    assert [(r["fix_id"], r["ok"]) for r in out["results"]] == [("f0", True), ("f1", False)] and "changed" in out["results"][1]["detail"]
    assert api("POST", "/desk/decide-group", "approver", APP, {**_pick(api, "f1", "f2"), "reason": "ok"}).status_code == 400


def test_who_is_looking_changes_what_may_be_done_and_nothing_else(api):
    one = api("GET", "/desk/items/f0", "approver", APP).json()
    assert one["may_decide"] and one["why_not"] is None and one["item"]["draft"] == "Table 0." and one["next_id"] == "f1"
    two = api("GET", "/desk/items/f0", "reviewer", REV)
    assert two.status_code == 200, two.text
    two = two.json()
    assert not two["may_decide"] and two["why_not"].endswith(".") and {k: v for k, v in one.items() if k not in ("may_decide", "why_not")} == {k: v for k, v in two.items() if k not in ("may_decide", "why_not")}
    log = api.store.count("activity_log")
    api("GET", "/desk/items/f0", "approver", APP)
    assert api.store.count("activity_log") == log           # looking leaves no exception in the record
    assert api("GET", "/desk/items/none", "approver", APP).status_code == 404
    assert api("GET", "/desk/items?list=all", "approver", APP).status_code == 400


@pytest.mark.parametrize("two", [True, False])
def test_looking_at_ones_own_complaint_writes_no_exception(two, monkeypatch):
    """With two people needed it says why not. With that switched off it may be decided, and only deciding is recorded as an exception."""
    from core import duties, privacy
    s = stores.empty()
    _queue(s, random.Random(1), 4)
    f = s.get("fixes", "f00001")
    s.insert("turns_redacted", {"turn_id": s.get("cases", f["case_id"])["turn_id"], "person_hash": privacy.hash_person(APP, CFG), "time": util.iso()})
    monkeypatch.setattr(duties, "two_person", lambda cfg: two)
    one = desk.item(s, s, CFG, USER, "f00001")
    assert one["may_decide"] is (not two) and (one["why_not"] is None) is (not two) and s.count("activity_log") == 0


def test_assigning_and_delegating_move_work_and_no_right(api):
    said = api("POST", "/assignments", "reviewer", REV, {"item_type": "fix", "item_id": "f0", "assignee": REV, "due_at": "2027-01-05"})
    assert said.status_code == 200 and said.json()["assignment"]["due_at"].startswith("2027-01-05")
    assert api("GET", "/desk/items/f0", "reviewer", REV).json()["may_decide"] is False
    assert api("POST", "/assignments", "reviewer", REV, {"item_type": "fix", "item_id": "f0", "assignee": APP}).json()["assignment"]["assignee"] == APP
    assert len(api.store.select("assignments")) == 1 and api("GET", "/desk/items?assignee=me", "approver", APP).json()["total"] == 1
    assert api("POST", "/assignments", "reviewer", REV, {"item_type": "fix", "item_id": "f0", "assignee": None}).json()["assignment"]["state"] == "released"
    assert api("GET", "/desk/items?assignee=me", "approver", APP).json()["total"] == 0
    for bad, code in (({"item_id": "none"}, 404), ({"assignee": "nobody"}, 400), ({"due_at": "soon"}, 400), ({"item_type": "table"}, 422)):
        assert api("POST", "/assignments", "reviewer", REV, {"item_type": "fix", "item_id": "f0", "assignee": APP, **bad}).status_code == code, bad
    end = util.iso(util.now() + timedelta(days=5))
    give = lambda role, email, **k: api("POST", "/delegations", role, email, {"delegate": REV, "role": "approver", "ends_at": end, **k})      # noqa: E731
    made = give("approver", APP).json()["delegation"]
    assert made["now"] and made["yours"] and made["person"] == APP
    assert give("reviewer", "third@example.invalid").status_code == 400 and give("reviewer", "third@example.invalid", person=APP).status_code == 403
    assert give("approver", APP, delegate=APP.upper()).status_code == 400 and give("approver", APP, ends_at=util.iso(util.now() + timedelta(days=90))).status_code == 400
    assert give("admin", "admin@example.invalid", person="someone.else@example.invalid").status_code == 200
    api("POST", "/assignments", "approver", APP, {"item_type": "fix", "item_id": "f1", "assignee": APP})
    row = api("GET", "/desk/items?assignee=me", "reviewer", REV).json()["items"]
    assert [(r["fix_id"], r["assigned_for"]) for r in row] == [("f1", APP)]
    assert api("POST", "/fixes/f1/decide", "reviewer", REV, {"decision": "approved", "digest": row[0]["digest"], "reason": WHY}).status_code == 403
    assert api("POST", f"/delegations/{made['delegation_id']}/end", "reviewer", REV).status_code == 403
    assert api("POST", f"/delegations/{made['delegation_id']}/end", "approver", APP).json()["delegation"]["state"] == "ended"
    assert api("GET", "/desk/items?assignee=me", "reviewer", REV).json()["total"] == 0
    assert [a["action"] for a in api.store.select("activity_log", {"action": ("like", "delegation.%")}, order="time asc")] == ["delegation.made", "delegation.made", "delegation.ended"]


def test_requests_about_different_tables_are_never_decided_together(make_world):
    """Refused questions name no table on their case. Two requests for two tables stay two decisions, and so does a second
    fix of a case that is about another table than the case itself."""
    w = make_world(investigate=True)
    s = w.store
    asked = s.select("fixes", {"type": "access_request", "state": "awaiting_approval"}, order="fix_id asc")
    assert len(asked) >= 2
    s.update("fixes", {"fix_id": asked[1]["fix_id"]}, {"target": "Owner of main.hr.salaries (hr)", "title": "Request access to the asset: salaries"})
    api = Api(s)
    try:
        for assets in ([], ["main.pharmacy.rx_fills"]):
            for f in asked[:2]:
                s.update("cases", {"case_id": f["case_id"]}, {"assets": assets})
            rows = [r for r in api("GET", "/desk/items?page_size=200", "approver").json()["items"] if r["fix_id"] in {f["fix_id"] for f in asked[:2]}]
            assert len(rows) == 2 and (rows[0]["group"] is None or rows[0]["group"] != rows[1]["group"])
            got = api("POST", "/desk/decide-group", "approver", None, {"items": [{"fix_id": r["fix_id"], "digest": r["digest"]} for r in rows], "decision": "approved", "reason": WHY})
            assert got.status_code == 400 and all(s.get("fixes", f["fix_id"])["state"] == "awaiting_approval" for f in asked[:2])
    finally:
        api.close()


@pytest.mark.parametrize("seed", range(20 if DEEP else 5))
def test_the_next_fix_is_the_next_one_of_the_list_on_the_screen(seed):
    """Every list, filter and order: walking from fix to fix gives the pages of the list, in their order, and nothing else."""
    rng, s, n = random.Random(seed), stores.empty(), 0
    _queue(s, rng, 60)
    rows = desk.short(s, CFG, "waiting")
    picks = [{}, {"order": "due"}, {"overdue": True}, {"name": "held"}, {"name": "decided"}, {"type": rng.choice(rows)["type"]}, {"verdict": rng.choice(rows)["verdict"], "order": "due"}, {"cause": rng.choice(rows)["cause"]}]
    for view in picks:
        view = {"name": "waiting", **view}
        want = [x["fix_id"] for p in (1, 2, 3, 4) for x in desk.items(s, s, CFG, USER, page=p, **view)["items"]]
        at, seen = want[0] if want else None, []
        while at:
            one = desk.item(s, s, CFG, USER, at, **view)
            assert one["before_id"] == (seen[-1] if seen else None) and (one["place"]["at"], one["place"]["of"]) == (len(seen) + 1, len(want))
            seen.append(at)
            at = one["next_id"]
        assert seen == want, view
        n += len(want)
    other = next((r["fix_id"] for r in rows if r["type"] != picks[5]["type"]), None)
    if other:           # a fix that the filter leaves out has no neighbours in it, and is not given those of another list
        out = desk.item(s, s, CFG, USER, other, name="waiting", type=picks[5]["type"])
        assert (out["before_id"], out["next_id"], out["place"]["at"]) == (None, None, None)
    print(f"\n{n} steps")


def test_an_open_fix_says_what_its_policy_allows(stage3):
    s = stage3.store
    for f in s.select("fixes", {"state": "awaiting_approval"})[:12]:
        out = desk.item(s, s, stage3.cfg, USER, f["fix_id"])["item"]
        assert out["policy"] == {"mode": stage3.cfg.get(f"approval.types.{f['type']}.mode") or "manual", "undoable": bool(stage3.cfg.get(f"approval.types.{f['type']}.undoable"))}
        assert [c["name"] for c in out["auto_checks"]] == ["policy", "proof_passed", "confidence_met", "undo_exists", "first_attempt", "logged_like_a_person"]


def test_the_second_looks_are_read_by_governance_and_opened_by_nobody(make_world, monkeypatch):
    """Governance answers for the figure, so it may read the queue. Reading it puts nobody down as having read a case."""
    w = make_world(investigate=True)
    s = w.store
    monkeypatch.setattr(main, "STORE", s)
    ids = [c["case_id"] for c in s.select("cases")][:13]
    set_setting(s, "audit.queue", [*ids, "case_gone"], "test")
    c, before, seen = TestClient(main.app), s.count("activity_log") + 1, []          # one line: the refusal below
    for role, code in (("governance", 200), ("reviewer", 200), ("approver", 200), ("admin", 200), ("none", 403)):
        r = c.get("/api/second-looks?page_size=5", headers={"x-arbiter-dev-role": role})
        assert r.status_code == code
        if code == 200:
            assert r.json()["total"] == 13 and r.json()["pages"] == 3 and r.json()["may_look"] == (role in ("reviewer", "admin")) and "sentence" in r.json()["escapes"]
    for page in (1, 2, 3):
        seen += [x["case_id"] for x in c.get(f"/api/second-looks?page_size=5&page={page}", headers={"x-arbiter-dev-role": "governance"}).json()["cases"]]
    listed = {x["case_id"]: x for x in c.get("/api/cases?page_size=100", headers={"x-arbiter-dev-role": "governance"}).json()["cases"]}
    row = c.get("/api/second-looks?page_size=1", headers={"x-arbiter-dev-role": "governance"}).json()["cases"][0]
    assert row == listed[ids[0]]          # a row of the list, and nothing more of the case
    assert seen == ids and s.count("activity_log", {"action": "restricted.viewed"}) == 0 and s.count("activity_log") == before


def test_a_change_that_waits_shows_the_proposal_it_would_carry_out(make_world, monkeypatch):
    s = make_world().store
    monkeypatch.setattr(main, "STORE", s)
    s.insert("proposals", {"proposal_id": "prp_1", "kind": "threshold", "target": "review_confidence", "change": {"from": 0.8, "to": 0.7}, "state": "proposed", "created_at": "2026-12-01T00:00:00Z", "replay": {}, "evidence": {}})
    for i, (action, subject) in enumerate([("proposal", "prp_1"), ("proposal", "prp_gone"), ("features", "features")]):
        s.insert("change_requests", {"request_id": f"r{i}", "action": action, "subject": subject, "change": {}, "state": "waiting", "requested_by": "a@example.invalid", "created_at": f"2026-12-0{i + 1}T00:00:00Z", "expires_at": "2999-01-01T00:00:00Z", "reason": "-"})
    rows = {r["request_id"]: r for r in TestClient(main.app).get("/api/changes", headers={"x-arbiter-dev-role": "governance"}).json()["requests"]}
    assert rows["r0"]["proposal"]["sentence"].startswith("Send a verdict to a person when") and rows["r1"]["proposal"] is None and "proposal" not in rows["r2"]


@pytest.mark.parametrize("unsettled, said", [(0, None), (1, "For 1 of them the answers vary so much that the runs did not settle whether it got worse."),
                                             (3, "For 3 of them the answers vary so much that the runs did not settle whether they got worse.")])
def test_the_desk_says_how_much_of_the_benchmark_stayed_unsettled(unsettled, said):
    bench = {"total": 12, "before_pass": 12, "after_pass": 12, "regressions": 0, "unclear": 0, **({"unsettled": unsettled} if unsettled else {})}       # a proof from before has no such count
    out = desk.proof({"status": "passed", "benchmark": bench})
    assert out["benchmark"]["unsettled"] == unsettled and (said in out["sentence"] if said else "settle whether" not in out["sentence"])


def test_a_fix_that_was_taken_back_says_whether_it_may_still_be_live_until_somebody_undid_it(make_world, monkeypatch):
    """The desk, its list and the case say the same. Only who decides on fixes may say that it was undone by hand."""
    w = make_world(investigate=True)
    f = w.store.select("fixes", {"type": "ontology_page"}, order="fix_id asc", limit=1)[0]
    w.store.update("fixes", {"fix_id": f["fix_id"]}, {"state": "reverted", "handed_off_at": util.iso(), "decided_at": util.iso(), "approver": APP, "undo": {"undone_at_target": None}})
    approvals.alert(w.store, "undo_by_hand", approvals.LIVE_PERHAPS, f["fix_id"])
    monkeypatch.setattr(main, "STORE", w.store)
    api = TestClient(main.app)
    call = lambda verb, path, role, **k: getattr(api, verb)("/api" + path, headers={"x-arbiter-dev-role": role}, **k)  # noqa: E731

    def seen():
        item = call("get", f"/desk/items/{f['fix_id']}", "approver").json()
        row = next(r for r in call("get", "/desk/items?list=decided&page_size=200", "approver").json()["items"] if r["fix_id"] == f["fix_id"])
        case = call("get", f"/cases/{f['case_id']}", "approver").json()
        there = next(x for x in case["fixes"] if x["fix_id"] == f["fix_id"])
        assert item["item"]["taken_back"] == row["taken_back"] == there["taken_back"]
        return there["taken_back"], item["after"], case["evidence"]["next"]["sentence"]
    back, after, what_next = seen()
    assert back["live"] is None and back["sentence"] == approvals.LIVE_PERHAPS == after and "may still be live" in what_next
    path, why = f"/fixes/{f['fix_id']}/undone-by-hand", {"reason": "I put the page back as it was."}
    assert [call("post", path, r, json=why).status_code for r in ("none", "reviewer", "governance")] == [403] * 3
    assert call("post", path, "approver", json={"reason": "ok"}).status_code == 400 and call("post", path, "approver", json=why).status_code == 200
    back, _, what_next = seen()
    assert back["live"] is False and back["by"] and "undone at its target by hand" in back["sentence"] and "may still be live" not in what_next
    assert call("post", path, "approver", json=why).status_code == 409 and not w.store.count("alerts", {"kind": "undo_by_hand", "seen": False})
