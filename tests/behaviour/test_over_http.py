"""The app, asked over HTTP as a person in a role: pages and filters, what each refusal says with its number, what a sign-in is
worth, and the sources an admin attaches."""
import time
import urllib.error

import pytest
from fastapi import HTTPException

from app.backend import auth, governance, guard, main
from core import approvals, controls, duties, erasure, privacy, util
from core.log import set_setting, setting
from tests.behaviour.desk import WHY, Board
from tests.behaviour.test_screens_data import case, crowd, ids, turn
from tests.control.people import A1, A2, Api, who


@pytest.fixture()
def a(monkeypatch):
    """The app over a store that a test fills."""
    b = Board()
    guard.RATES.buckets.clear()
    monkeypatch.setattr(main, "BASE", b.cfg)
    api = Api(b.store)
    api.b = b
    yield api
    api.close()


def told(r, status, *words):
    assert r.status_code == status and all(w in r.json()["detail"] for w in words), (r.status_code, r.text)
    return True


# ---- lists --------------------------------------------------------------------------------------------------------------------
def test_pages_and_filters_of_the_case_list(a):
    for k in range(20):         # enough people ask about both areas for everybody to see what became of it
        a.b.add("turns_redacted", turn_id=f"x{k}", domain="ab"[k % 2], person_hash=f"p{k}", team="alpha", time=util.ago(days=40))
    made = [case(a.b, f"t{k}", ("act", "learn", "review")[k % 3], priority=k / 10, domain="ab"[k % 2], cause="data_wrong" if k > 4 else "ai_wrong", planted=k == 6, search=f"net revenue {k}") for k in range(7)]
    order = ids(made[:6])[::-1]
    get = lambda q="": a("GET", "/cases" + q).json()  # noqa: E731
    assert ids(get()["cases"]) == order and (get()["total"], get()["page"], get()["page_size"], get()["pages"], get()["domains"]) == (6, 1, 50, 1, ["a", "b"])
    assert ids(get("?page=2&page_size=4")["cases"]) == order[4:] and get("?page=2&page_size=4")["pages"] == 2 and get("?page_size=3")["pages"] == 2 and ids(get("?planted=true")["cases"]) == [made[6]["case_id"]]
    assert (get("?page=0&page_size=0")["page"], get("?page_size=0")["page_size"], get("?page_size=201")["page_size"], get("?page=10001")["page"], get("?state=nothing")["pages"]) == (1, 1, 200, 10000, 1)
    assert ids(get("?state=open")["cases"]) == [c["case_id"] for c in made[5::-1] if c["state"] != "learn"] and ids(get("?state=learn")["cases"]) == [made[4]["case_id"], made[1]["case_id"]] and ids(get("?cause=data_wrong")["cases"]) == [made[5]["case_id"]] and ids(get("?domain=a")["cases"]) == ids([made[4], made[2], made[0]])
    assert ids(get("?q=%20REVENUE%203")["cases"]) == [made[3]["case_id"]] and ids(get("?q=100%25")["cases"]) == [] and ids(get("?q=" + made[2]["case_id"][:-2])["cases"]) and made[2]["case_id"] in ids(get("?q=" + made[2]["case_id"].upper())["cases"])


def test_one_case_over_http(a):
    turn(a.b, "t1"), a.b.add("turns", turn_id="t1", question="Raw words", answer="5")
    c = case(a.b, "t1", "review")
    f = a.b.fix(c)
    got = a("GET", f"/cases/{c['case_id']}", "reviewer").json()
    assert got["restricted"]["question"] == "Raw words" and got["fixes"][0]["digest"] == approvals.digest(f) and [x["detail"] for x in a.b.log("restricted.viewed", c["case_id"])] == [{}]
    assert a("GET", f"/cases/{c['case_id']}", "approver").json()["restricted"] is None and len(a.b.log("restricted.viewed")) == 1 and told(a("GET", "/cases/none"), 404)


def test_reading_far_more_raw_text_than_the_work_asks_for(a):
    me = {"email": "rev@example.invalid"}
    for k in range(main.RAW_READS_PER_DAY):
        main._raw_read(me, f"c{k}"), main._raw_read(me, f"c{k}")
    assert a.b.alerts("restricted_read_volume") == []
    main._raw_read(me, "one more"), main._raw_read(me, "two more"), main._raw_read({"email": "other@example.invalid"}, "x")
    assert len(a.b.alerts("restricted_read_volume")) == 1 and a.b.alerts("restricted_read_volume")[0]["subject"] == me["email"]
    a.b.later(days=1), main._raw_read(me, "c0")
    assert len(a.b.alerts("restricted_read_volume")) == 1, "a new day counts from nothing"


def test_first_screen_and_who_it_is(a):
    me = a("GET", "/me", "reviewer", "rev.one@example.invalid").json()
    assert (me["email"], me["name"], me["roles"], me["sim"], me["stopped"], me["safe_mode"], me["sources_attached"]) == ("rev.one@example.invalid", "rev.one", ["reviewer"], True, False, False, False)
    set_setting(a.b.store, "sources", {"traces": {"location": "a.b.c"}}, "x")
    assert a("GET", "/me", "nobody").json()["roles"] == [] and a("GET", "/me").json()["sources_attached"] is True and a.http.get("/api/me").json()["roles"] == list(auth.ROLES)
    out = a("GET", "/overview").json()
    assert out["controls"]["shipped"] == {f: a.b.cfg.flag(f) for f in ("reruns", "outbound", "auto_mode")} and out["controls"]["demo"] is True
    assert main._at_least([{"domain": "a", "people": n} for n in (4, 5, 6, 90)]) == [{"domain": "a", "people": n} for n in (4, 5, 5, 5)] and a("GET", "/livez").json() == {"ok": True}


def test_a_definition_teams_see_differently(a):
    """Five people of a team must have said it. Five in the team is not enough."""
    b = a.b
    crowd(b, "alpha", 6), crowd(b, "beta", 6)
    for team, n, thumb in (("alpha", 5, "up"), ("beta", 4, "down")):
        for k in range(n):
            tid = f"r-{team}{k}"
            turn(b, tid, team=team, person=f"{team}{k}", pattern_key="p"), b.add("signals", turn_id=tid, thumb=thumb)
    c = case(b, "r-alpha0", "review", pattern_key="p", cause="org_disagrees")
    b.verdict(c, "org_disagrees", None), b.add("findings", case_id=c["case_id"], claim="rating_split", value={"teams_up": ["alpha"], "teams_down": ["beta"], "ratings": 9})
    item, = a("GET", "/contested").json()["items"]
    assert (item["teams_accept"], item["teams_reject"]) == (["alpha"], [])
    assert {k: len(v) for k, v in governance.raters_of(b.store, [c["case_id"]])[c["case_id"]].items()} == {("alpha", "up"): 5, ("beta", "down"): 4} and governance.raters_of(b.store, ["none"]) == {"none": {}} and governance.raters_of(b.store, []) == {}


def test_beliefs_are_rounded_down(a):
    b = a.b
    crowd(b, "alpha", 9)
    tids = [f"q{k}" for k in range(9)]
    for k, t in enumerate(tids):
        turn(b, t, person=f"alpha{k}")
    c = case(b, "q0", "learn", turn_ids=tids)
    b.verdict(c, "belief_wrong", None, review_outcome="confirmed")
    out = a("GET", "/beliefs").json()
    assert [(x["count"], x["confirmed"], x["people"]) for x in out["cells"]] == [(5, 5, 5)] and out["hidden_small_groups"] is None and out["rounded_down_to"] == 5


@pytest.mark.parametrize("others", [0, 2, 19, 20, 40])
def test_what_was_learned_from_a_subject_few_ask_about(a, others):
    """A lesson holds the verdict of every case behind it, and a count gives one away by what is missing. Each is withheld where a case
    of fewer than five people is in it, and shown where none is."""
    b = a.b
    many, one = [f"case_a{k:02}" for k in range(others + 2)], "case_z"
    for k, c in enumerate(many):
        turn(b, f"t{k}", person=f"p{k % 9}", domain="sales", days=5), turn(b, f"u{k}", person=f"q{k % 9}", domain="sales", days=9)
        case(b, f"t{k}", "learn", case_id=c, cause="ai_wrong", opened_at=util.ago(days=3))
    for k in range(9):
        turn(b, f"early{k}", person=f"early{k}", domain="sales", days=20)
    turn(b, "lone", person="lone", domain="rare"), case(b, "lone", "learn", case_id=one, cause="belief_wrong", domain="rare")
    lesson = lambda name, *ids: b.add("memory", kind="lesson", scope=name, weight=1.0, value={"rule": "r", "said": "ai_wrong", "truth": "data_wrong", "cases": sorted(ids)[:20], "by_case": {c: ["r", "ai_wrong", "data_wrong"] for c in ids}})  # noqa: E731
    lesson("ordinary", *many[:2]), lesson("with the one", *many[:others], one)
    for domain in ("sales", "rare", "*"):
        b.add("memory", kind="prior", scope=domain, weight=4.0, value={"ai_wrong": 4}), b.add("memory", kind="playbook", scope=f"{domain}|thumbs_down|ok", weight=3.0, value={"n": 3, "decisive": {"lineage": 3}, "truth": {"ai_wrong": 3}})
    for c in (many[0], one):
        b.add("memory", kind="absorbed", scope=c, weight=1.0, value={"truth": "ai_wrong", "ruled": ["v", util.iso()]})
    for role in ("governance", "approver", "reviewer", "admin"):
        got = a("GET", "/learning", role).json()
        assert {p["key"].split("|")[0]: p["truth"] for p in got["playbooks"]} == {"sales": "ai_wrong", "rare": None, "*": None}
        assert {p["domain"]: (p["counts"], bool(p["shift"]), bool(p["sentence"])) for p in got["priors"]} == {"sales": ({"ai_wrong": 4}, True, True), "rare": (None, False, False), "*": (None, False, False)}
        assert [x["case_id"] for x in got["learned"]["from"]] == [many[0]] and got["withheld"] == privacy.SMALL
        assert [x["signature"] for x in got["lessons"]] == ["ordinary"] and not any(one in x["by_case"] for x in got["lessons"])


def test_what_was_learned_is_shown_whole_where_enough_people_ask(a):
    for k in range(6):
        turn(a.b, f"t{k}", person=f"p{k}", domain="sales", days=9)
    c = case(a.b, "t5", "learn", cause="ai_wrong")
    a.b.add("memory", kind="lesson", scope="s", weight=1.0, value={"cases": [c["case_id"]], "by_case": {c["case_id"]: ["r", "ai_wrong", "data_wrong"]}}), a.b.add("memory", kind="prior", scope="*", weight=4.0, value={"ai_wrong": 4})
    got = a("GET", "/learning", "governance").json()
    assert "withheld" not in got and len(got["lessons"]) == 1 and got["priors"][0]["counts"] == {"ai_wrong": 4}


def test_who_rated_a_question(a):
    """A case counts the people of its own questions, and of every other question of the same pattern where it has one."""
    for tid, team, thumb, pattern in (("t1", "alpha", "up", "k"), ("t2", "alpha", "up", "k"), ("t3", "beta", "down", "other")):
        turn(a.b, tid, team=team, person=tid, pattern_key=pattern), a.b.add("signals", turn_id=tid, thumb=thumb)
    told_by = lambda c: {k: len(v) for k, v in governance.raters_of(a.b.store, [c["case_id"]])[c["case_id"]].items()}  # noqa: E731
    assert told_by(case(a.b, "t1", pattern_key="k", turn_ids=["t1", "t3"])) == {("alpha", "up"): 2, ("beta", "down"): 1}
    assert told_by(case(a.b, "t1", pattern_key=None, turn_ids=["t1", "t3"])) == {("alpha", "up"): 1, ("beta", "down"): 1} and told_by(case(a.b, "t1", pattern_key=None, turn_ids=None)) == {}


# ---- changes, each refused with a reason ---------------------------------------------------------------------------------------------
def test_deciding_over_http(a):
    b = a.b
    c = case(b, "t1")
    f = b.fix(c, state="awaiting_approval")
    url = f"/fixes/{f['fix_id']}"
    assert told(a("POST", url + "/decide", body={"decision": "approved", "reason": WHY}), 400, "digest") and told(a("POST", url + "/decide", body={"decision": "approved", "reason": WHY, "digest": "other"}), 409) and b.get(f)["state"] == "awaiting_approval"
    assert a("POST", url + "/decide", body={"decision": "approved", "reason": "no", "digest": approvals.digest(f)}).status_code == 400
    r = a("POST", url + "/decide", "approver", body={"decision": "approved", "reason": WHY, "digest": approvals.digest(f)})
    assert r.status_code == 200 and r.json()["fix"]["state"] in ("approved", "watching", "handed_off") and r.json()["case_state"] == b.get(c, "cases")["state"]
    for state, ref in (("check_at_target", None), ("approved", "interrupted")):
        g = b.fix(c, state=state, handoff_ref=ref)
        assert told(a("POST", f"/fixes/{g['fix_id']}/retry-handoff"), 409)
    assert a("POST", "/fixes/none/retry-handoff").status_code == 409 and a("POST", url + "/rollback", body={"reason": "short"}).status_code == 400
    desk = a("GET", "/desk").json()
    assert [x["state"] for x in desk["check_at_target"]] == ["check_at_target"] and desk["counts"]["check_at_target"] == 1 and desk["sent_back_reasons"] == list(approvals.SENT_BACK) and desk["some_withheld"] is False and all(x["digest"] for x in desk["held"])


def test_a_second_look_only_at_what_was_drawn(a):
    c, other = case(a.b, "t1", "learn"), case(a.b, "t2", "learn")
    for x in (c, other):
        a.b.verdict(x)
    look = lambda x, **kw: a("POST", f"/cases/{x}/second-look", "reviewer", body={"agrees": True, "reason": WHY, **kw})  # noqa: E731
    set_setting(a.b.store, "audit.queue", [c["case_id"], "another"], "auditor")
    assert told(look("none"), 404) and told(look(other["case_id"]), 409) and look(c["case_id"]).json() == {"ok": True} and setting(a.b.store, "audit.queue") == ["another"] and told(look(c["case_id"]), 409)


def test_ruling_on_what_is_not_contested(a):
    hidden = case(a.b, "t0", "review", cause="org_disagrees", metric="revenue")
    a.b.verdict(hidden, "org_disagrees", None)
    refused = a("POST", f"/contested/{hidden['case_id']}/decide", "governance", body={"decision": "Net revenue is after refunds.", "reason": WHY})
    assert refused.status_code == 404 and refused.json() == a("POST", "/contested/none/decide", "governance", body={"decision": "Net revenue is after refunds.", "reason": WHY}).json()       # fewer than five people asked: the refusal must not tell the verdict
    for k in range(6):
        a.b.add("turns_redacted", turn_id=f"x{k}", domain=hidden["domain"] or "unknown", person_hash=f"p{k}", team="alpha", time=util.ago(days=40))
    c, d = case(a.b, "t1", "act", cause="ai_wrong"), case(a.b, "t2", "review", cause="org_disagrees", metric="revenue")
    a.b.verdict(d, "org_disagrees", None)
    rule = lambda x, **kw: a("POST", f"/contested/{x}/decide", "governance", body={"decision": "Net revenue is after refunds.", "reason": WHY, **kw})  # noqa: E731
    assert told(rule(c["case_id"]), 404) and told(rule("none"), 404) and rule(d["case_id"], decision="Net").status_code == 400 and rule(d["case_id"], reason="So.").status_code == 400 and a.b.store.count("precedents") == 0
    made, held = rule(d["case_id"]).json(), a.b.store.select("precedents")[0]
    assert (made["precedent_id"], made["state"], held["state"]) == (held["precedent_id"], "waiting", "proposed") and "approve" in made["sentence"] and rule(d["case_id"]).status_code == 400, "one is waiting already"


def test_ending_a_ruling_takes_an_admin(a):
    a.b.add("precedents", precedent_id="p1", pattern_key="revenue", state="active", scope="pattern", binding=True, verdict="org_disagrees")
    end = lambda role="admin", pid="p1", **body: a("POST", f"/governance/rulings/{pid}/end", role, body={"reason": WHY, **body}).status_code  # noqa: E731
    assert end("governance") == 403 and end(reason="So.") == 400 and end(pid="none") == 400 and a.b.store.get("precedents", "p1")["state"] == "active"
    assert end() == 200 and a.b.store.get("precedents", "p1")["state"] == "withdrawn" and end() == 400


def test_stopping_is_for_everybody_and_starting_takes_two(a):
    s = a.b.store
    assert a("POST", "/ops/stop", body={"on": False, "reason": WHY}).json() == {"stopped": False, "state": "applied", "request_id": None}
    assert a("POST", "/ops/stop", "reviewer", body={"on": True}).json()["stopped"] is True and controls.stopped(s) and a("POST", "/ops/stop", "reviewer", body={"on": False, "reason": WHY}).status_code == 403
    r = a("POST", "/ops/stop", email=A1, body={"on": False, "reason": WHY})
    assert r.status_code == 202 and r.json()["stopped"] is True and set(r.json()) == {"stopped", "state", "request_id", "applied", "waiting", "why"}
    assert a("POST", f"/changes/{r.json()['request_id']}/decide", email=A1, body={"decision": "approved", "reason": WHY}).status_code == 403 and a.settle(r)["state"] == "applied" and not controls.stopped(s)


def test_the_list_of_changes(a):
    r = a("PUT", "/admin/features", email=A1, body={"flags": {"outbound": True}, "reason": WHY})
    assert r.status_code == 202 and told(a("GET", "/changes?state=nothing"), 400)
    mine, theirs = (a("GET", "/changes", email=e).json() for e in (A1, A2))
    assert (mine["requests"][0]["yours"], theirs["requests"][0]["yours"], mine["waiting"]) == (True, False, 1) and "proposal" not in mine["requests"][0] and a("GET", "/changes?state=applied").json()["requests"] == []
    url = f"/changes/{r.json()['request_id']}/decide"
    assert told(a("POST", url, email=A2, body={"decision": "maybe", "reason": WHY}), 400) and told(a("POST", "/changes/none/decide", email=A2, body={"decision": "approved", "reason": WHY}), 404)
    a.b.later(days=90)
    assert a("GET", "/changes").json()["waiting"] == 0
    p = a.b.add("proposals", state="proposed", kind="weight", target="verifier|answer_incorrect", evidence={}, change={})
    a.b.add("change_requests", action="proposal", subject=p["proposal_id"], state=duties.WAITING, requested_by=A1, change={}, expires_at=util.iso())
    assert next(x for x in a("GET", "/changes").json()["requests"] if x["action"] == "proposal")["proposal"]["proposal_id"] == p["proposal_id"]


def test_switches_and_modes(a):
    assert told(a("PUT", "/admin/features", body={"flags": {}, "reason": WHY}), 400) and told(a("PUT", "/approval-modes/reply", body={"reason": WHY}), 400) and told(a("PUT", "/admin/gate", body={"reason": WHY}), 400)
    off = a("PUT", "/admin/features", body={"flags": {"reruns": False}, "reason": WHY})
    assert off.status_code == 200 and next(f for f in off.json()["flags"] if f["name"] == "reruns")["on"] is False and off.json()["state"] == "applied"
    wait = lambda n: [x["min_confidence"] for x in [a("PUT", "/approval-modes/reply", email=A1, body={"min_confidence": n, "reason": WHY}).json()]]  # noqa: E731
    assert wait(0.99) and a("GET", "/approval-modes", "reviewer").json()["can_edit"] is False and a("GET", "/approval-modes").json()["can_edit"] is True


def test_what_is_held_about_people(a):
    s, person = a.b.store, "someone@example.invalid"
    h = privacy.hash_person(person, a.b.cfg)
    assert main._hash(f" {h} ") == h == main._hash(person) and main._hash("p_123") != "p_123" and main._hash(h.upper()) != h.upper()
    assert a("GET", "/admin/privacy", "governance").json() == {"hold_everyone": None, "held_people": 0, "to_erase": 0}
    for path, body in (("hold", {"on": True}), ("erase", {})):           # mistyped, or never seen: nobody could tell that from a hash
        r = a("POST", f"/admin/privacy/{path}", body={**body, "person": person, "reason": WHY})
        assert told(r, 409, "Nothing is on record") and erasure.held(s, h) is None and s.count("change_requests") == 0
    assert a("POST", "/admin/privacy/hold", body={"on": True, "person": person, "reason": WHY, "confirm_none": True}).json()["questions"] == 0 and erasure.held(s, h)
    lift = lambda who: a("POST", "/admin/privacy/hold", "governance", body={"on": False, "reason": WHY, **who})         # noqa: E731
    assert lift({"person": person}).status_code == 200 and told(lift({"person": person}), 409, "No hold is in place") and told(lift({}), 409, "no hold on everyone") and len(a.b.log("privacy.hold_off")) == 1
    turn(a.b, "held1", person=h), case(a.b, "held1")
    a.b.store.update("turns_redacted", {"turn_id": "held1"}, {"person_hash": h})
    r = a("POST", "/admin/privacy/hold", "admin", body={"on": True, "person": person, "reason": WHY}).json()
    assert r["held_people"] == 1 and (r["questions"], r["cases"]) == (1, 1) and erasure.held(s, h)
    assert a("POST", "/admin/privacy/erase", body={"person": person, "reason": WHY}).status_code == 409 and a("POST", "/admin/privacy/hold", "approver", body={"on": False, "person": person, "reason": WHY}).status_code == 403
    assert a("POST", "/admin/privacy/hold", "governance", body={"on": False, "person": person, "reason": WHY}).json()["held_people"] == 0
    asked = a("POST", "/admin/privacy/erase", email=A1, body={"person": person, "reason": WHY})
    assert asked.status_code == 202 and asked.json()["questions"] == 1 and s.select("change_requests")[0]["change"] == {"person": h, "questions": 1, "cases": 1}      # what the second admin reads
    done = a("POST", f"/changes/{asked.json()['request_id']}/decide", email=A2, body={"decision": "approved", "reason": WHY}).json()["request"]
    assert done["state"] == "applied" and done["result"] == {"state": "erased", "questions": 1, "cases": 1, "waiting_for_a_hold": []} and s.count("turns_redacted", {"person_hash": h}) == 0
    assert a("POST", "/admin/privacy/hold", "governance", body={"on": True, "reason": WHY}).json()["hold_everyone"]


def test_jobs_by_hand(a, monkeypatch):
    ran = []
    monkeypatch.setattr(main, "run_job", lambda name, store, cfg: ran.append(name) or {"ok": 1})
    assert a("POST", "/ops/jobs/ledger").json() == {"job": "ledger", "result": {"ok": 1}} and told(a("POST", "/ops/jobs/rm"), 404) and ran == ["ledger"] and [x["subject"] for x in a.b.log("job.started")] == ["ledger"] and a("POST", "/ops/jobs/all").status_code == 200
    a.b.add("alerts", kind="x", seen=False, message="m")
    assert a("POST", "/ops/alerts/seen").json()["ok"] is True and a.b.store.select("alerts", {"seen": False}) == []
    real = a.b.cfg.with_overrides({})
    real.data["deployment"] = {**real.data["deployment"], "mode": "databricks"}
    monkeypatch.setattr(main, "BASE", real)
    for name, status in (("intake", 409), ("seal", 409), ("ledger", None)):
        try:
            main.run_one(name, {"email": "a", "roles": ["admin"]})
            got = None
        except HTTPException as e:
            got = e.status_code
        assert got == status


# ---- sources -----------------------------------------------------------------------------------------------------------------------------
def test_attaching_a_source(a):
    s = a.b.store
    a.b.add("turns", turn_id="q1", question="one", answer="", time=util.iso()), a.b.add("turns", turn_id="q2", question="two", answer="x", time=util.iso())
    good = {"trace_id": "turn_id", "time": " time ", "question": "question", "answer": "answer", "sql": ""}
    put = lambda kind="traces", location="turns", mapping=None: a("PUT", "/admin/sources", body={"kind": kind, "location": location, "mapping": mapping})  # noqa: E731
    assert told(put("nothing"), 400) and told(put(mapping={**good, "answer": ""}), 400, "answer") and told(put(mapping={**good, "answer": "no_such.part"}), 400, "no_such", "answer") and setting(s, "sources") is None
    r = put(mapping=good).json()
    assert r["coverage"] == {"trace_id": 2, "time": 2, "question": 2, "answer": 1, "_rows": 2} and setting(s, "sources")["traces"] == {"location": "turns", "mapping": {**good, "time": "time"}} and a.b.log("source.attached")[0]["subject"] == "traces"
    assert put("audit", "", {}).json()["coverage"] == {} and set(setting(s, "sources")) == {"traces", "audit"} and len(a.b.log("source.detached")) == 1
    set_setting(s, "intake.watermark.traces", "2026-01-01", "x")
    got = {x["kind"]: x for x in a("GET", "/admin/sources").json()["sources"]}
    assert set(got) == set(main.SOURCE_KINDS) and got["traces"]["location"] == "turns" and got["traces"]["watermark"] == "2026-01-01" and {k for k, x in got.items() if x["optional"]} == {"table_changes", "directory", "audit"} and got["annotations"]["required"] == ["trace_id", "value"] and got["annotations"]["mapping"] and got["annotations"]["fields"] == list(got["annotations"]["mapping"])


def test_people_are_counted_by_a_column_one_admin_cannot_change(a):
    """Pointed at a column that is different in every row, each question comes from somebody new, and no group is small any more."""
    s = a.b.store
    rows = lambda name, who: s.create_source(name, [{"id": f"t{k}", "at": util.iso(), "q": "one", "a": "x", "talk": f"c{k // 2}", "who": who(k), "other": f"team{k % 3}", "nr": str(k)} for k in range(300)])     # noqa: E731
    rows("src_one", lambda k: f"person{k % 40}"), rows("src_two", lambda k: f"person{k % 40}")
    good = {"trace_id": "id", "time": "at", "question": "q", "answer": "a", "person": "who", "conversation_id": "talk"}
    put = lambda mapping=good, location="src_one", email=A1, kind="traces": a("PUT", "/admin/sources", email=email, body={"kind": kind, "location": location, "mapping": mapping, "reason": WHY})  # noqa: E731
    for bad, word in (("nr", "different in each"), ("id", "trace id"), ("talk", "conversation id")):
        assert told(put({**good, "person": bad}), 400, word) and setting(s, "sources") is None
    assert told(put({**good, "Zebolin": "who"}), 400, "field is named") and "Zebolin" not in put({**good, "Zebolin": "who"}).text and told(put({**good, "question": "q.Jane Doe 12"}), 400, "written as its name")
    first = put()
    assert first.status_code == 200 and (first.json()["state"], first.json()["people"], first.json()["rows_tried"]) == ("applied", 40, 300) and a.b.log("source.attached")[0]["detail"]["people"] == 40
    assert put({**good, "error": "nr"}).status_code == 200 and setting(s, "sources")["traces"]["mapping"]["error"] == "nr"          # says nothing about people: one admin
    for change in ({"mapping": {**good, "person": "other"}}, {"location": "src_two"}):
        r = put(**change)
        assert r.status_code == 202 and r.json()["waiting"]["people"] and setting(s, "sources")["traces"]["location"] == "src_one" and setting(s, "sources")["traces"]["mapping"]["person"] == "who", r.text
        assert a("POST", f"/changes/{r.json()['request_id']}/decide", email=A1, body={"decision": "approved", "reason": WHY}).status_code == 403
    assert a.settle(r)["state"] == "applied" and setting(s, "sources")["traces"]["location"] == "src_two"
    assert put(good, "").status_code == 200 and setting(s, "sources")["traces"]["location"] == ""                                   # away at once
    assert put({**good, "person": "other"}).status_code == 202 and put(location="src_one").status_code == 202 and put(location="src_two").status_code == 200       # and back only as it was
    with pytest.raises(ValueError, match="use the action source"):
        duties.request(s, "setting", "sources", {"value": {}}, A1, WHY, a.b.cfg)


def test_looking_at_a_source(a, monkeypatch):
    look = lambda kind="traces", location=" turns ": a("POST", "/admin/sources/inspect", body={"kind": kind, "location": location})  # noqa: E731
    a.b.add("turns", turn_id="q1")
    out = look().json()
    assert out["rows"] == 1 and "question" in [c["name"] for c in out["columns"]] and out["suggested"]["question"] == "question" and out["required"] == main.REQUIRED["traces"]
    assert told(look("nothing"), 400) and look(location="a; drop").status_code == 400
    monkeypatch.setattr(type(a.b.store), "describe_source", lambda self, location: 1 / 0)
    assert told(look(), 400, "ZeroDivisionError")


# ---- signing in ----------------------------------------------------------------------------------------------------------------------------
@pytest.fixture()
def door(monkeypatch):
    """The workspace that says whose token it is, and the calls it got."""
    auth._known.clear()
    calls, said = [], {"email": "ann@example.invalid", "names": ["ann@example.invalid", "a.b@example.invalid"], "groups": ["Finance"]}
    def ask(token):
        calls.append(token)
        if isinstance(said.get("raise"), Exception):
            raise said["raise"]
        return {k: said[k] for k in ("email", "names", "groups")}
    monkeypatch.setattr(auth, "_who", ask)
    yield said, calls
    auth._known.clear()


def refused(call, *args):
    with pytest.raises(HTTPException) as e:
        call(*args)
    return e.value.status_code


def test_whose_token_it_is(door, monkeypatch):
    said, calls = door
    assert auth.identity("t")["email"] == "ann@example.invalid" and auth.identity("t") and calls == ["t"] and "t" not in auth._known, "asked once, and the token itself is not kept"
    now = time.time()
    monkeypatch.setattr(auth.time, "time", lambda: now + auth.KEEP_SECONDS + 1)
    assert auth.identity("t") and calls == ["t", "t"]
    for error, status in ((400, 401), (401, 401), (403, 401), (500, 503), (404, 503)):
        said["raise"] = urllib.error.HTTPError("u", error, "m", {}, None)
        assert refused(auth.identity, "u") == status
    said["raise"] = OSError("x")
    assert refused(auth.identity, "u") == 503
    said["raise"], said["email"] = None, ""
    assert refused(auth.identity, "u") == 401 and len(auth._known) == 1, "no failure is kept"


def test_the_oldest_sign_ins_are_forgotten(door, monkeypatch):
    monkeypatch.setattr(auth, "KEEP_MOST", 8)
    now = [1000.0]
    monkeypatch.setattr(auth.time, "time", lambda: now[0])
    for k in range(9):
        now[0] += 1
        auth.identity(f"t{k}")
    _, calls = door
    assert len(auth._known) == 7
    for k in (2, 8, 0, 1):
        auth.identity(f"t{k}")
    assert calls[9:] == ["t0", "t1"]


class Asked:
    def __init__(self, cfg, **headers):
        from types import SimpleNamespace as NS
        self.headers, self.method, self.state = {k.replace("_", "-"): v for k, v in headers.items()}, "GET", NS()
        self.app = NS(state=NS(cfg=lambda: cfg))


def test_the_person_is_whoever_the_token_says(door, monkeypatch):
    monkeypatch.setenv("ARBITER_HASH_SALT", "a salt of this test")
    said, _ = door
    real = Board().cfg.with_overrides({"roles": {"reviewers": ["Finance"], "approvers": [" Ann@Example.Invalid "], "governances": [], "admins": ["somebody"]}})
    real.data["deployment"] = {**real.data["deployment"], "mode": "databricks"}
    ask = lambda **h: auth.current_user(Asked(real, **h))  # noqa: E731
    u = ask(x_forwarded_access_token=" t ", x_forwarded_email="A.B@example.invalid")
    assert (u["email"], u["name"], sorted(u["roles"]), u["token"], u["sim"], u["person_hash"]) == ("ann@example.invalid", "ann", ["approver", "reviewer"], "t", False, privacy.hash_person("ann@example.invalid", real))
    assert refused(lambda: ask()) == 401 and refused(lambda: ask(x_forwarded_access_token=" ")) == 401 and refused(lambda: ask(x_forwarded_access_token="t", x_forwarded_email="eve@example.invalid")) == 401 and ask(x_forwarded_access_token="t")["email"] == "ann@example.invalid"
    assert refused(lambda: ask(x_arbiter_dev_role="admin", x_arbiter_dev_user="eve")) == 401
    said["groups"] = ["Admins"]
    auth._known.clear()
    assert ask(x_forwarded_access_token="t")["roles"].count("admin") == 1
    with pytest.raises(HTTPException) as e:
        auth.need({"roles": ["reviewer"]}, "admin", "approver")
    assert e.value.status_code == 403 and "admin" in e.value.detail and "approver" in e.value.detail and auth.need({"roles": ["reviewer"]}, "admin", "reviewer") is None


# ---- what every request passes --------------------------------------------------------------------------------------------------------------------
def test_how_many_requests_one_person_may_make(monkeypatch):
    now = [100.0]
    monkeypatch.setattr(guard.time, "monotonic", lambda: now[0])
    r = guard.Rate()
    def most(who, method):
        for n in range(1000):
            try:
                r.take(who, method)
            except HTTPException as e:
                assert e.status_code == 429 and int(e.headers["Retry-After"]) > 0
                return n
    (reads, read_burst), (changes, change_burst) = guard.RATE["read"], guard.RATE["change"]
    assert most("a", "GET") == read_burst and most("a", "POST") == change_burst and most("b", "HEAD") == read_burst and most("a", "OPTIONS") == 0
    now[0] += 10
    assert most("a", "POST") == changes / 6 and most("a", "GET") == reads / 6
    now[0] += 3600
    assert most("a", "POST") == change_burst
    now[0] += 30
    r.buckets.update({(f"x{k}", "read"): (1.0, now[0] - (60 if k % 2 else 59)) for k in range(10001)})
    r.take("c", "GET")
    assert ("a", "change") in r.buckets and ("x0", "read") in r.buckets and ("x1", "read") not in r.buckets


@pytest.mark.parametrize("headers, foreign", [({}, False), ({"sec-fetch-site": "same-origin"}, False), ({"sec-fetch-site": "none", "origin": "https://evil"}, False), ({"sec-fetch-site": "same-site"}, True), ({"sec-fetch-site": "cross-site"}, True),
                                              ({"origin": "https://App.example", "host": " app.example "}, False), ({"origin": "https://app.example", "x-forwarded-host": "app.example", "host": "inner"}, False), ({"origin": "https://evil", "host": "app.example"}, True), ({"origin": "null"}, True)])
def test_a_request_another_site_started(headers, foreign):
    assert guard._foreign(headers) is foreign


def test_what_is_refused_before_a_route(a):
    post = lambda data, **h: a.http.post("/api/ops/stop", content=data, headers={**who("admin"), **h})  # noqa: E731
    fill = lambda n: b'{"on": true, "reason": "' + b"x" * (n - 26) + b'"}'  # noqa: E731
    assert len(fill(guard.BODY_MAX)) == guard.BODY_MAX
    json_ = {"content-type": "Application/JSON; charset=utf-8"}
    assert told(post(fill(guard.BODY_MAX + 1), **json_), 413) and post(fill(guard.BODY_MAX), **json_).status_code == 422 and told(post(iter([fill(guard.BODY_MAX), b" "]), **json_), 413) and told(post(b'{"on": true}', **{"content-type": "text/plain"}), 415) and told(post(b'{"on": true}', origin="https://evil"), 403)
    assert not controls.stopped(a.b.store) and post(b'{"on": true}', **json_).status_code == 200 and post(b'{"on": "true"}', **json_).status_code == 422 and post(b'{"on": true, "of": 1}', **json_).status_code == 422
    r = a("GET", "/cases")
    assert r.headers["cache-control"] == "no-store" and r.headers["x-frame-options"] == "DENY" and "frame-ancestors 'none'" in r.headers["content-security-policy"]


def test_an_answer_the_privacy_gate_cannot_read_is_not_given(a, monkeypatch):
    monkeypatch.setattr(guard.Guard, "_gate", lambda *a: 1 / 0)
    assert told(a("GET", "/cases"), 500) and a("GET", "/me").status_code == 200 and "x-frame-options" in a("GET", "/cases").headers
