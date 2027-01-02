"""The desk as pages, the audit trail and the search box: what is listed, in which order, where a page ends, what an export holds
and what is withheld from it."""
import csv
import io
import json
from types import SimpleNamespace as NS

import pytest

from app.backend import desk, enterprise, main
from core import approvals, controls, util
from tests.behaviour.desk import WHY, Board
from tests.behaviour.test_over_http import a, told  # noqa: F401
from tests.behaviour.test_screens_data import case, ids, turn
from tests.control.people import A1

ME = {"email": "Ann@example.invalid", "roles": ["approver"]}


@pytest.fixture()
def b():
    return Board(reruns=True)


def items(b, name="waiting", **kw):
    return desk.items(b.store, b.store, b.cfg, kw.pop("user", ME), name, **kw)


def given(b, f, to, **kw):
    return b.add("assignments", item_type="fix", item_id=f["fix_id"], assignee=to, state="open", **kw)


# ---- the list -------------------------------------------------------------------------------------------------------------------
def test_the_list_in_its_order_page_by_page(b):
    cases = [case(b, f"t{k}", priority=p, cause="ai_wrong", sub_cause="wrong_source", assets=["a.b"]) for k, p in enumerate((0.1, 0.9, None, 0.9))]
    first = [b.later().fix(c, "access_request", "awaiting_approval", target=c["turn_id"]) for c in cases]
    order = [first[k]["fix_id"] for k in (1, 3, 0, 2)]
    out = items(b, page_size=3)
    assert ids(out["items"], "fix_id") == order[:3] and (out["total"], out["page"], out["pages"], out["counts"]["waiting"]) == (4, 1, 2, 4) and ids(items(b, page_size=3, page=2)["items"], "fix_id") == order[3:] and items(b, page_size=4)["pages"] == 1 and items(b, page=9)["items"] == []
    assert out["choices"] == {"type": ["access_request"], "verdict": ["ai_wrong"], "cause": ["wrong_source"], "proof": ["none"]} and out["items"][0]["digest"] == approvals.digest(b.get(first[1])) and out["some_withheld"] is False and out["halted"] is None
    nothing = items(Board())
    assert (nothing["items"], nothing["pages"], nothing["total"], nothing["counts"]["overdue"]) == ([], 1, 0, 0)
    controls.set_stop(b.store, True, "ann", WHY)
    assert "stop" in items(b)["halted"].lower()
    with pytest.raises(ValueError):
        items(b, "nothing")
    with pytest.raises(ValueError):
        items(b, order="nothing")


def test_when_a_decision_is_due(b):
    b.cfg = b.cfg.with_overrides({"slo": {"decide_hours": 48}})
    c = case(b, "t", priority=0.5)
    old, sent, own = (b.fix(c, t, "awaiting_approval") for t in ("access_request", "reply", "data_incident"))
    b.later(hours=47).add("activity_log", action="fix.submitted", subject=sent["fix_id"]), given(b, own, "someone", due_at=util.iso())
    rows = {r["fix_id"]: r for r in items(b.later(hours=1))["items"]}
    assert rows[old["fix_id"]]["due_at"] == util.iso() and not rows[old["fix_id"]]["overdue"] and rows[own["fix_id"]]["overdue"] and rows[sent["fix_id"]]["waiting_since"] > rows[old["fix_id"]]["waiting_since"]
    assert ids(items(b, order="due")["items"], "fix_id") == [own["fix_id"], old["fix_id"], sent["fix_id"]] and ids(items(b.later(seconds=1), overdue=True)["items"], "fix_id") and items(b)["counts"]["overdue"] == 2
    assert all(r["due_at"] is None and not r["overdue"] and r["waiting_since"] is None for r in [b.fix(c, state="approved")] and items(b, "held")["items"])


def test_the_lists_beside_the_waiting_ones(b):
    c = case(b, "t", priority=0.5)
    held, unsure = b.fix(c, state="approved", decided_at=util.iso()), b.fix(c, state="check_at_target", decided_at=util.iso())
    done = [b.later().fix(c, state="rejected", decided_at=util.iso()) for _ in range(3)]
    b.fix(c, state="drafted")
    assert ids(items(b, "held")["items"], "fix_id") == [held["fix_id"]] and ids(items(b, "check_at_target")["items"], "fix_id") == [unsure["fix_id"]] and ids(items(b, "decided")["items"], "fix_id") == [*ids(done, "fix_id")[::-1], unsure["fix_id"]]
    for mode, decision, n in (("manual", "approved", 1), ("auto", "approved", 2), ("manual", "rejected", 3), ("manual", "sent_back", 4)):
        for _ in range(n):
            b.add("approvals", mode=mode, decision=decision, fix_id=done[0]["fix_id"])
    k = items(b, "held")["counts"]
    assert [k[x] for x in ("waiting", "held", "check_at_target", "decided", "approved_by_person", "approved_auto", "rejected", "sent_back")] == [0, 1, 1, 4, 1, 2, 3, 4]
    row = next(r for r in items(b, "decided")["items"] if r["fix_id"] == done[0]["fix_id"])
    assert row["decision"] and row["question"] == "(source turn past retention)"


def test_filters_and_whose_work_it_is(b):
    one, two = case(b, "a", cause="data_wrong", assets=["x", "y"]), case(b, "b", cause="ai_wrong", sub_cause="wrong_source", assets=["y"])
    p, q, r = b.fix(one, "data_incident", "awaiting_approval"), b.fix(two, "reply", "awaiting_approval"), b.fix(two, "ontology_page", "awaiting_approval", cause="ai_wrong:wrong_source", proof={"status": "passed"})
    got = lambda **kw: set(ids(items(b, **kw)["items"], "fix_id"))  # noqa: E731
    P, Q, R = (x["fix_id"] for x in (p, q, r))
    assert got(type="reply") == {Q} and got(verdict="data_wrong") == {P} and got(cause="wrong_source") == {Q, R} and got(asset="x") == {P} and got(asset="y") == {P, Q, R} and got(proof="passed") == {R} and got(proof="none") == {P, Q} and got(type="") == {P, Q, R}
    given(b, p, "ANN@example.invalid"), given(b, q, "bob@example.invalid")
    assert got(assignee="me") == {P} and got(assignee="nobody") == {R} and got(assignee="Bob@example.invalid") == {Q} and items(b)["counts"]["mine"] == 1
    stands = b.add("delegations", person="Bob@example.invalid", delegate="ann@example.invalid", role="approver", state="open", starts_at=util.iso(), ends_at=util.ago(hours=-1))
    assert got(assignee="me") == {P, Q} and items(b)["counts"]["mine"] == 2 and {x["fix_id"]: x["assigned_for"] for x in items(b)["items"]}[Q] == "Bob@example.invalid"
    assert desk.standing_in(b.store, "ann@example.invalid", util.ago(seconds=1)) == {} and desk.standing_in(b.later(hours=1).store, "ann@example.invalid") == {} and desk.standing_in(b.store, "bob@example.invalid", stands["starts_at"]) == {}
    b.add("delegations", person="eve@example.invalid", delegate="ann@example.invalid", role="reviewer", state="open", starts_at=util.ago(hours=1), ends_at=None), b.add("delegations", person="old@example.invalid", delegate="ann@example.invalid", role="admin", state="ended", starts_at=util.ago(hours=1), ends_at=None)
    assert desk.standing_in(b.store, "ann@example.invalid") == {}


def test_what_may_be_decided_together(b):
    same = [case(b, f"s{k}", cause="data_wrong", assets=["x", "y"][::1 if k else -1]) for k in range(3)]
    other, bare = [case(b, f"o{k}", cause="data_wrong", assets=["z"]) for k in range(1)], [case(b, f"n{k}", cause="data_wrong", assets=[]) for k in range(2)]
    fixes = {c["turn_id"]: b.fix(c, "data_incident", "awaiting_approval", target="Owner") for c in [*same, *other, *bare]}
    alone = [b.fix(c, t, "awaiting_approval", target="The rater") for c in same for t in ("recall_notice", "explanation")]
    rows = {r["fix_id"]: r for r in items(b, page_size=50)["items"]}
    groups = [rows[fixes[c["turn_id"]]["fix_id"]] for c in same]
    assert len({r["group"] for r in groups}) == 1 and groups[0]["group"] and [r["group_size"] for r in groups] == [3, 3, 3]
    assert all(rows[x]["group"] is None and rows[x]["group_size"] == 1 for x in [*(fixes[c["turn_id"]]["fix_id"] for c in [*other, *bare]), *(f["fix_id"] for f in alone)])
    b.store.update("fixes", {"fix_id": fixes["s0"]["fix_id"]}, {"target": "Somebody else"})
    assert sorted(r["group_size"] for r in items(b, page_size=50, type="data_incident", asset="x")["items"]) == [1, 2, 2]


# ---- one fix, open -----------------------------------------------------------------------------------------------------------------
def test_one_fix_and_the_way_to_the_next(b):
    cases = [case(b, f"t{k}", priority=1 - k / 10, cause="ai_wrong", sub_cause="wrong_source", assets=["a"]) for k in range(3)]
    fs = [b.fix(c, "access_request", "awaiting_approval") for c in cases]
    other = b.fix(cases[1], "reply", "approved")
    b.verdict(cases[1], confidence=0.77)
    look = lambda f, **kw: desk.item(b.store, b.store, b.cfg, kw.pop("user", ME), f["fix_id"], **kw)  # noqa: E731
    one, two, three = (look(f) for f in fs)
    assert [(x["before_id"], x["next_id"], x["place"]["at"], x["place"]["of"]) for x in (one, two, three)] == [(None, fs[1]["fix_id"], 1, 3), (fs[0]["fix_id"], fs[2]["fix_id"], 2, 3), (fs[1]["fix_id"], None, 3, 3)]
    assert two["item"]["confidence"] == 0.77 and two["siblings"][0]["fix_id"] == other["fix_id"] and len(two["siblings"]) == 1 and two["item"]["auto_checks"] and look(other)["item"]["auto_checks"] == [] and look(other)["place"]["list"] == "held" and two["may_decide"] is True and two["why_not"] is None
    assert look(fs[1], type="reply")["place"] == {"list": "waiting", "at": None, "of": 0} and look(fs[1], type="reply")["next_id"] is None and look(other)["may_decide"] is False and look(fs[0], user={"email": "x", "roles": ["reviewer"]})["may_decide"] is False
    gone = b.fix(cases[0], "access_request", "superseded")
    alone = look(gone)
    assert alone["place"] == {"list": None, "at": None, "of": 0} and alone["item"]["cause"] == "wrong_source" and alone["item"]["assets"] == ["a"] and alone["item"]["group_size"] == 1 and look({"fix_id": "none"}) is None
    b.add("findings", case_id=cases[1]["case_id"], agent="steward", claim="fix_conflict", value={"asset": "a", "with_definition": "net"}), b.add("findings", case_id=cases[1]["case_id"], agent="steward", claim="blast_radius", value={"covers": 3, "failing": 1, "passing": 1})
    assert two["conflicts"] == [] == look(fs[1])["conflicts"] and look(b.fix(cases[1], "ontology_page", "awaiting_approval"))["conflicts"][0]["sentence"] and look(fs[1])["blast_radius"] is None


@pytest.mark.parametrize("stop, outbound, leaves", [(True, True, False), (False, False, False), (False, True, True)])
def test_what_an_approval_sets_in_motion(stop, outbound, leaves):
    b = Board(outbound=outbound)
    if stop:
        controls.set_stop(b.store, True, "ann", WHY)
    c = case(b, "t")
    said = {t: desk.after(b.store, b.cfg, b.fix(c, t, "awaiting_approval", target="The owner"), c) for t in ("reply", "follow_up", "explanation", "recall_notice", "ontology_page", "data_incident")}
    assert all(("nothing leaves yet" not in s) is leaves for s in said.values()) and len(set(said.values())) == 6 and "The owner" in said["data_incident"] and "The owner" not in said["reply"] and "watches" in said["ontology_page"] and "watches" not in said["reply"]
    assert ("every correction" in said["data_incident"]) is leaves and "every correction" not in said["reply"] and ("stopped" in said["reply"]) is stop


def test_what_a_test_of_a_fix_showed():
    p = {"status": "passed", "failing": {"runs": {"before": [1, 10], "after": [9, 10]}, "gain": 0.8, "low": 0.5, "high": 0.9, "p_value": 0.01}, "benchmark": {"total": 20, "before_pass": 0.9, "after_pass": 0.95, "regressions": 2, "unclear": 1}, "questions": ["a", "b"], "cost": 1.5, "caution": "c", "reason": "r"}
    got = desk.proof(p)
    assert (got["before"], got["after"], got["runs"], got["gain"], got["gain_low"], got["gain_high"], got["p_value"], got["questions"], got["cost"]) == (0.1, 0.9, 10, 0.8, 0.5, 0.9, 0.01, 2, 1.5) and got["low"] < 0.9 < got["high"] and all(x in got["sentence"] for x in ("9 of 10", "1 of 10", "20 benchmark", "2 got worse", "1 could not", "(r)"))
    bare = desk.proof({"status": "skipped", "failing": {"gain": 1, "p_value": 1}, "benchmark": {"total": 0}})
    assert (bare["before"], bare["after"], bare["low"], bare["gain"], bare["p_value"], bare["questions"]) == (None, None, None, None, None, 0) and "runs were right" not in bare["sentence"] and "benchmark" not in bare["sentence"] and bare["benchmark"] == {**bare["benchmark"], "total": 0, "regressions": 0, "unclear": 0} and desk.proof(None) is None and desk.proof({}) is None and desk.proof({"x": 1})["status"] == "none"
    assert "could not be judged" not in desk.proof({**p, "benchmark": {**p["benchmark"], "unclear": 0}})["sentence"] and len({desk.proof({**p, "status": s})["sentence"] for s in ("passed", "failed", "inconclusive", "skipped", "other")}) == 5


def test_what_people_did_after_a_fix():
    w = {"verdict": "helped", "before": 0.4, "after": 0.1, "note": "few", "final": False, "other_fixes": 2}
    got = desk.watch(w, "watching")
    assert all(x in got["sentence"] for x in ("40%", "10%", "(few)", "goes on")) and got["other_fixes"] == 2 and got["final"] is False and "goes on" not in desk.watch({**w, "final": True}, "watching")["sentence"] and "goes on" not in desk.watch(w, "proven")["sentence"] and "%" not in desk.watch({**w, "after": None})["sentence"] and "0%" in desk.watch({**w, "after": 0.0})["sentence"]
    assert desk.watch(None) is None and desk.watch({"x": 1})["verdict"] == "inconclusive" and len({desk.watch({**w, "verdict": v})["sentence"] for v in ("helped", "harmed", "no idea")}) == 3


def test_what_a_change_does():
    parts = ("source", "measure", "aggregate", "window", "agent", "page", "ask", "join", "filter", "unit", "context", "something_else")
    said = {p: desk.patch_sentence({"part": p, "to": "one_thing", "metric": "net_revenue", "window": "last_month"}) for p in parts}
    assert len(set(said.values())) == len(parts) and all("net revenue" in s for s in said.values()) and "one_thing" in said["source"] and "last month" in said["window"] and "becomes" in said["something_else"] and "net revenue" not in desk.patch_sentence({"part": "ask", "to": "x"}) and desk.patch_sentence(None) is None and "one thing" in desk.patch_sentence({"part": "window", "to": "one_thing"})
    assert desk.conflict({"with_definition": "fix_1", "asset": "a"}) != desk.conflict({"with_definition": "net", "asset": "a"}) and "net" in desk.conflict({"with_definition": "net", "asset": "a"})


# ---- the audit trail --------------------------------------------------------------------------------------------------------------------
@pytest.fixture()
def log(a, monkeypatch):  # noqa: F811
    """Six entries, one a day, asked as governance."""
    s = a.b.store
    for k, (actor, action, subject, detail) in enumerate((("ann", "fix.approved", "case_1", {"reason": "one 100% sure"}), ("bob", "fix.rejected", "case_2", {"reason": "two"}), ("ann", "alert.seen", "case_1", {}), ("intake", "intake.run", None, {"n": 1}), ("=cmd", "fix.approved", "+x", {"question": "secret words of a person"}), ("ann", "fix.approved", "case_12", {"api_key": "k", "note": 'a "quoted" word'}))):
        s.insert("activity_log", {"activity_id": f"log_{k}", "time": util.ago(days=5 - k), "actor": actor, "action": action, "subject": subject, "detail": detail, "cost": k / 10})
    a.get = lambda q="", path="/audit": a("GET", path + q, "governance").json()
    a.ids = lambda q="": [int(e["activity_id"][4:]) for e in a.get(q)["entries"] if e["activity_id"].startswith("log_")]
    return a


def test_the_audit_trail_page_by_page(log):
    assert log.ids() == [5, 4, 3, 2, 1, 0] and log.ids("?page=2&page_size=4") == [1, 0] and log.get("?page_size=4")["pages"] == 2 and log.get("?page_size=6")["pages"] == 1 and log.get("?page_size=0")["page_size"] == 1 and log.get("?page_size=999")["page_size"] == 200 and log.get("?page=0")["page"] == 1
    assert log.ids("?actor=ann") == [5, 2, 0] and log.ids("?actor=nn") == [5, 2, 0] and log.ids("?action=fix.") == [5, 4, 1, 0] and log.ids("?action=approved") == [] and log.ids("?subject=case_1") == [5, 2, 0] and log.ids("?q=two") == [1] and log.ids("?q=%22quoted%22") == [5] and log.ids("?actor=ann&action=fix&q=sure") == [0] and log.ids("?actor=%25") == log.ids() and log.ids("?q=100%25") == [0]
    got = log.get("?action=fix.")
    assert got["total"] == 4 and {x["action"]: x["n"] for x in got["facets"]["actions"]} == {"alert.seen": 1, "fix.approved": 3, "fix.rejected": 1, "intake.run": 1} and {x["prefix"]: x["n"] for x in got["facets"]["groups"]} == {"alert": 1, "fix": 4, "intake": 1} and got["facets"]["actors"][0] == {"actor": "ann", "n": 3} and got["facets"]["sample"] == 6 and got["some_withheld"] is False
    assert got["entries"][-1]["cost"] == 0.0 and got["entries"][0]["detail"]["api_key"] == enterprise.WITHHELD and got["entries"][0]["masked"] == ["api_key"] and got["entries"][1]["masked"] == ["question"] and "secret" not in json.dumps(got) and log.get("?action=intake")["entries"][0]["subject"] == ""


def test_from_when_to_when(log):
    """A bare day as the end counts to its last moment. START is 2 November, 09:00."""
    assert log.ids("?since=2026-10-31") == [5, 4, 3] and log.ids("?until=2026-10-31") == [3, 2, 1, 0] and log.ids("?until=2026-10-31T08:59:59Z") == [2, 1, 0] and log.ids("?until=2026-10-31T09:00:00Z") == [3, 2, 1, 0] and log.ids("?since=2026-10-31T09:00:00Z&until=2026-10-31T09:00:00Z") == [3]
    assert enterprise._when("2026-10-31", "until", True) == "2026-10-31T23:59:59.999Z" and enterprise._when(" ", "since") is None and told(log("GET", "/audit?since=yesterday"), 400, "since") and told(log("GET", "/audit?until=2026-13-01"), 400, "until")


def test_one_entry(log):
    assert log.get(path="/audit/entry/log_1")["detail"] == {"reason": "two"} and told(log("GET", "/audit/entry/none", "governance"), 404) and log("GET", "/audit", "approver").status_code == 403


def test_the_trail_as_a_file(log, monkeypatch):
    monkeypatch.setattr(enterprise, "EXPORT_CHUNK", 2)
    get = lambda q="": log("GET", "/audit/export" + q, "governance")  # noqa: E731
    r = get()
    log.b.later(seconds=1)
    rows = list(csv.reader(io.StringIO(r.text)))
    assert rows[0] == enterprise.LOG_COLUMNS and [x[0] for x in rows[1:] if x[0][:4] == "log_"] == [f"log_{k}" for k in (5, 4, 3, 2, 1, 0)] and r.headers["x-arbiter-export-truncated"] == "false" and r.headers["x-arbiter-export-withheld"] == "false" and ".csv" in r.headers["content-disposition"] and r.headers["cache-control"] == "no-store"
    bad = next(x for x in rows if x[0] == "log_4")
    assert bad[2] == "'=cmd" and bad[4] == "'+x" and "secret" not in r.text and json.loads(rows[-1][5]) == {"reason": "one 100% sure"}
    r = get("?format=jsonl&actor=ann")
    assert [json.loads(x)["activity_id"] for x in r.text.splitlines()] == ["log_5", "log_2", "log_0"] and ".jsonl" in r.headers["content-disposition"] and told(get("?format=pdf"), 400)
    said = log.b.log("audit.exported")[-1]["detail"]
    assert (said["format"], said["filters"], said["matched"], said["rows"], said["truncated"]) == ("jsonl", said["filters"], 3, 3, False) and said["filters"]["actor"].startswith("note_") and "ann" not in json.dumps(said) and len(log.b.log("audit.exported")) == 2
    monkeypatch.setattr(enterprise, "EXPORT_MAX", 3)
    r = get("?format=jsonl&until=2026-11-02T09:00:00Z")
    assert len(r.text.splitlines()) == 3 and r.headers["x-arbiter-export-truncated"] == "true" and r.headers["x-arbiter-export-matched"] != "3"


def test_what_is_masked():
    long = "x" * 65
    hits = []
    got = enterprise.mask({"Question": "two words", "sql": long, "answer": "column", "text": "x" * 64, "draft": 5, "password": "p", "secret": "", "api_key": None, "deep": [{"prompt": "two words"}, 3], "note": "two words"}, hits)
    w = enterprise.WITHHELD
    assert got == {"Question": w, "sql": w, "answer": "column", "text": "x" * 64, "draft": 5, "password": w, "secret": "", "api_key": None, "deep": [{"prompt": w}, 3], "note": "two words"} and hits == ["Question", "sql", "password", "prompt"]
    assert [enterprise._cell(x) for x in (None, 5, "a=b", "-1", "@x", "\tx", "\rx", "")] == ["", "5", "a=b", "'-1", "'@x", "'\tx", "'\rx", ""]


# ---- search ---------------------------------------------------------------------------------------------------------------------------------
def test_one_box_for_everything(a):  # noqa: F811
    b = a.b
    for k in range(5):
        b.add("turns_redacted", turn_id=f"x{k}", domain="sales", person_hash=f"p{k}", time=util.ago(days=40))
    one, two = case(b, "t1", "act", search="net revenue west", cause="ai_wrong", opened_at=util.ago(days=1)), case(b, "t2", "act", search="other words", pattern_key="net revenue|x")
    case(b, "t3", planted=True, search="net revenue drill")
    f = b.fix(one, "reply", "drafted", title="Net revenue reply")
    b.add("activity_log", action="net revenue.odd", actor="x", subject=""), b.add("activity_log", action="net revenue.odd", actor="x", subject=""), b.add("activity_log", action="net revenue.one", actor="x", subject="")
    find = lambda q, role="admin", **kw: {g["type"]: g["items"] for g in a("GET", f"/search?q={q}" + "".join(f"&{k}={v}" for k, v in kw.items()), role).json()["groups"]}  # noqa: E731
    got = find("NET%20%20Revenue")
    assert ids(got["case"], "id") == [one["case_id"], two["case_id"]] and ids(got["fix"], "id") == [f["fix_id"]] and [(x["id"], x["sub"].split()[0]) for x in got["audit"]] == [("net revenue.odd", "2"), ("net revenue.one", "1")] and "audit" not in find("net revenue", "reviewer")
    assert len(find("net revenue", limit=1)["case"]) == 1 and len(find("net revenue", limit=0)["case"]) == 1 and ids(find(one["case_id"])["case"], "id") == [one["case_id"]] and ids(find(f["fix_id"][:-1])["fix"], "id") and find("n") == {} and a("GET", "/search?q=n").json()["total"] == 0 and a("GET", "/search?q=net%20revenue").json()["total"] == 5
    agents = find("agent", limit=3)["agent"]
    assert len(agents) == 3 and [x["id"] for x in find("verif")["agent"]] == ["verifier"] and "0 strikes" in find("verif")["agent"][0]["sub"] and "active" in find("verif")["agent"][0]["sub"] and "strikes" not in find("friday")["agent"][0]["sub"]
    b.add("agent_health", agent="verifier", state="suspended", strikes=3, runs=5, violations=3)
    assert "suspended" in find("verif")["agent"][0]["sub"] and "3 strikes" in find("verif")["agent"][0]["sub"] and find("suspend")["incident"]


def test_search_of_somebody_with_no_role(a):  # noqa: F811
    from core import privacy
    me = privacy.hash_person("x@example.invalid", a.b.cfg)
    for k in range(3):
        turn(a.b, f"mine{k}", person=me), a.b.add("signals", turn_id=f"mine{k}", thumb="down")
    turn(a.b, "theirs", person="q"), a.b.add("signals", turn_id="theirs", thumb="down"), case(a.b, "theirs", search="about theirs")
    got = lambda q: a("GET", "/search?q=" + q, "none", "x@example.invalid").json()  # noqa: E731
    assert got("about")["total"] == 3 and [g["type"] for g in got("about")["groups"]] == ["feedback"] and got("theirs") == {"q": "theirs", "groups": [], "total": 0} and len(got("about&limit=2")["groups"][0]["items"]) == 2


# ---- incidents and their remedies -----------------------------------------------------------------------------------------------------------------
REMEDY = {"name": "retry_handoff", "roles": ["approver", "admin"], "available": True, "why_not": None, "needs_reason": True, "target_kind": "fix", "targets": [{"id": "f1"}, {"id": "f2"}]}


@pytest.fixture()
def trouble(a, monkeypatch):  # noqa: F811
    """One incident that offers a remedy, and what was carried out."""
    a.offer, a.did = dict(REMEDY), []
    found = {"id": "i1", "kind": "k", "status": "open", "severity": "warn", "cause": "c", "title": "t"}
    monkeypatch.setattr(enterprise.incidents, "get", lambda store, cfg, i: {**found, "remedies": [dict(a.offer)]} if i == "i1" else None)
    monkeypatch.setattr(enterprise.incidents, "record_remedy", lambda *x: a.did.append(x[2:]))
    a.fix = lambda name="retry_handoff", role="admin", **body: a("POST", f"/incidents/i1/remedy/{name}", role, body={"reason": WHY, **body})
    return a


def test_carrying_out_a_remedy(trouble, monkeypatch):
    from fastapi import HTTPException
    t, done = trouble, []
    def again(target, user, reason):
        if target == "f2":
            raise HTTPException(409, "Not this one.")
        done.append((target, reason))
        return {"state": "handed_off"}
    monkeypatch.setattr(main, "retry_handoff", again)
    r = t.fix().json()
    assert r["ok"] and r["done"] == [{"target": "f1", "result": {"state": "handed_off"}}] and r["failed"] == [{"target": "f2", "error": "Not this one."}] and r["status"] == "open" and done == [("f1", WHY)]
    assert t.did[0][2] == ["f1", "f2"] and t.did[0][4] == {"done": 1, "failed": r["failed"]}
    assert told(t.fix(target="f2"), 409, "Not this one") and len(t.did) == 2 and t.fix(target="f1").json()["failed"] == [] and told(t.fix(target="f3"), 400) and t.fix(reason="no").status_code == 400 and told(t.fix("other"), 404) and t.fix(role="reviewer").status_code == 403
    monkeypatch.setattr(main, "retry_handoff", lambda *x: (_ for _ in ()).throw(ValueError("Bad value.")))
    assert told(t.fix(), 400, "Bad value")
    monkeypatch.setattr(main, "retry_handoff", lambda *x: (_ for _ in ()).throw(HTTPException(403, "Not you.")))
    assert t.fix().status_code == 403
    t.offer |= {"available": False, "why_not": "all is well"}
    assert told(t.fix(), 409, "all is well")
    t.offer |= {"available": True, "targets": []}
    assert told(t.fix(), 409)
    assert told(t("POST", "/incidents/none/remedy/x", body={}), 404) and t("GET", "/incidents/i1", "reviewer").json()["remedies"][0]["allowed"] is False and t("GET", "/incidents/i1", "approver").json()["remedies"][0]["allowed"] is True


@pytest.mark.parametrize("name, job", [("run_pulse", "pulse"), ("run_intake", "intake"), ("run_workers", "investigate")])
def test_the_jobs_a_remedy_runs(trouble, monkeypatch, name, job):
    ran = []
    monkeypatch.setattr(main, "run_one", lambda n, user: ran.append(n) or {"job": n})
    trouble.offer |= {"name": name, "target_kind": None, "targets": [], "needs_reason": False}
    assert trouble.fix(name, reason="").json()["done"] == [{"target": None, "result": {"job": job}}] and ran == [job] and trouble.did[0][2] == []


def test_every_other_remedy(monkeypatch):
    calls = []
    said = lambda name, out: lambda *x: calls.append((name, x)) or out  # noqa: E731
    fake = NS(retry_work=said("work", {"ok": 1}), friday_agent=said("agent", {}), Reason=main.Reason, Stop=main.Stop, stop=said("stop", {"state": "waiting"}), quality_run=said("quality", {"passed": True, "reasons": [], "x": 1}), alerts_seen=said("seen", {"ok": True}), STORE=1, BASE=2, platform=lambda: 3)
    admin = {"email": A1, "roles": ["admin"]}
    do = lambda name, target=None, user=admin: enterprise._carry_out(fake, user, name, target, WHY)  # noqa: E731
    monkeypatch.setattr(enterprise.approvals, "release_held", lambda *x: calls.append(("held", x)) or 4)
    assert do("retry_work", "w") == {"ok": 1} and do("reinstate_agent", "verifier") == {"state": "active"} and do("release_stop") == {"state": "waiting"} and do("rerun_evaluation") == {"passed": True, "reasons": []} and do("alerts_seen") == {"ok": True} and do("release_held") == {"sent": 4}
    assert calls[1][1][:2] == ("verifier", "reinstate") and calls[1][1][2].reason == WHY and calls[2][1][0].on is False and calls[2][1][0].reason == WHY and calls[-1] == ("held", (1, 2, 3))
    for name, user in (("release_held", {"email": "a", "roles": ["approver"]}), ("no such", admin)):
        with pytest.raises(enterprise.HTTPException):
            do(name, user=user)


def test_taking_an_incident(a, monkeypatch):  # noqa: F811
    from core.incidents import IncidentError
    a.b.add("agent_health", agent="verifier", state="suspended", strikes=3, runs=5, violations=3)
    i = a("GET", "/incidents").json()
    row = i["incidents"][0]
    assert i["can"]["acknowledge"] is True and a("GET", "/incidents", "reviewer").json()["can"]["acknowledge"] is False
    url = f"/incidents/{row['id']}"
    got = a("POST", url + "/ack", body={"owner": "bob@example.invalid", "note": "Looking at it."})
    assert got.status_code == 200 and "bob@example.invalid" in got.text and a("POST", url + "/note", body={"note": "ab"}).status_code == 400 and a("POST", url + "/note", body={"note": "abc"}).status_code == 200 and a("POST", url + "/ack", "approver", body={}).status_code == 403
    monkeypatch.setattr(enterprise.incidents, "acknowledge", lambda *x: (_ for _ in ()).throw(IncidentError("no")))
    monkeypatch.setattr(enterprise.incidents, "add_note", lambda *x: (_ for _ in ()).throw(IncidentError("no")))
    assert a("POST", url + "/ack", body={}).status_code == 409 and a("POST", url + "/note", body={"note": "a good note"}).status_code == 400
