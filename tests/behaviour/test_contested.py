"""What people do not agree on, who may settle it and from when; whose work something is; and whether the records can be trusted."""
from datetime import timedelta
from types import SimpleNamespace

import pytest

from app.backend import governance, product, records, views
from core import util
from core.log import set_setting, setting
from core.platform import Definition
from tests.behaviour.desk import START, WHY, Board
from tests.behaviour.test_over_http import told
from tests.behaviour.test_over_http import a  # noqa: F401
from tests.control.people import A1, GOV

SILENT = SimpleNamespace(definitions=lambda q: [])


def at(days=0, **kw):
    return util.iso(START + timedelta(days=days, **kw))


def dispute(b, metric=None, state="review", domain="finance", findings=(), days=0, key="revenue", **more):
    c = b.case(state, cause="org_disagrees", metric=metric, domain=domain, pattern_key=key, opened_at=at(days), updated_at=at(days), **more)
    b.store.update("turns_redacted", {"turn_id": c["turn_id"]}, {"pattern_key": key, "domain": domain})
    for k, (claim, value) in enumerate(findings):
        b.add("findings", case_id=c["case_id"], agent="reconciler", claim=claim, value=value, evidence=[], confidence=0.9, created_at=at(days, minutes=k))
    return c


def page(b, platform=SILENT, **kw):
    return governance.metrics(b.store, b.cfg, platform, **kw)["metrics"]


# ---- the page of contested metrics -----------------------------------------------------------------------------------------------
def test_one_row_for_each_metric():
    b = Board()
    assert governance.metrics(b.store, b.cfg, SILENT) == {"metrics": [], "floor": 5, "some_withheld": False} and governance.metrics(b.store, b.cfg, SILENT, True)["some_withheld"]
    one, two = dispute(b, "margin", days=-3), dispute(b, None, "closed", "sales", [("dual_definition", {"metric": "other", "definitions": 2}), ("dual_definition", {"metric": "margin", "definitions": 3})], days=-1)
    lone, far = dispute(b, None, "act", key="churn", days=-9), dispute(b, "cost", "closed", days=-2)
    dispute(b, "planted", planted=True), b.case("review", cause="data_wrong", metric="margin")
    rows = page(b)
    assert [(r["metric"], r["case_count"], r["open_cases"]) for r in rows] == [("margin", 2, 1), (None, 1, 1), ("cost", 1, 0)], "most open ones first"
    margin, question, cost = rows
    assert (margin["domains"], margin["domain"], margin["cases"], margin["last_seen"]) == (["finance", "sales"], None, [two["case_id"], one["case_id"]], at(-1)) and "3" in margin["definitions_sentence"] and cost["domain"] == "finance" and cost["cases"] == [far["case_id"]] and question["cases"] == [lone["case_id"]] and "net revenue" in question["label"]
    assert len({r["definitions_sentence"] for r in rows}) == 2, "a count that is known and one that is not"


def test_definitions_side_by_side():
    b = Board()
    match = lambda i, v, default=False: ("definition_match", {"definition": i, "value": v, "is_default": default})  # noqa: E731
    dispute(b, "margin", findings=[match("old", 4.0), match("old", 5.0, True)], days=0), dispute(b, "margin", findings=[match("net", 9.0), match("net", 1.0)], days=1)
    known = lambda q: [Definition("gross", "s.g", "g", "sum", "team", False), Definition("net", "s.n", "n", "avg", "team", True)] if "net revenue" in q else []  # noqa: E731
    row, = page(b, SimpleNamespace(definitions=known))
    assert [(d["id"], d["source"], d["aggregate"], d["is_default"], d["value"]) for d in row["definitions"]] == [("net", "s.n", "avg", True, 1.0), ("old", None, None, True, 5.0), ("gross", "s.g", "sum", False, None)] and "3" in row["definitions_sentence"]

    def down(q):
        raise RuntimeError("catalog")
    row, = page(b, SimpleNamespace(definitions=down))
    assert [d["id"] for d in row["definitions"]] == ["old", "net"] and "2" in row["definitions_sentence"]
    said = [governance._count(n) for n in range(4)]
    assert len(set(said)) == 4 and "3" in said[3]


@pytest.mark.xfail(strict=True, reason="the cases are read newest first and the last one read stays, so the page shows the figure of the oldest case")
def test_the_figure_of_a_definition_is_the_latest_one():
    b = Board()
    for day, v in ((0, 9.0), (1, 1.0)):
        dispute(b, "margin", findings=[("definition_match", {"definition": "net", "value": v})], days=day)
    assert page(b)[0]["definitions"][0]["value"] == 1.0


@pytest.mark.parametrize("up, down, shown", [(5, 0, (True, False)), (4, 0, None), (0, 5, (False, True)), (4, 4, None), (5, 4, (True, False)), (6, 5, (True, True))])
def test_a_team_is_named_only_when_enough_of_it_rated(up, down, shown):
    b = Board()
    c = dispute(b, "margin")
    for k in range(up + down):
        t = b.add("turns_redacted", pattern_key="revenue", person_hash=f"p{k}", team="alpha")
        b.add("signals", turn_id=t["turn_id"], thumb="up" if k < up else "down")
    b.add("signals", turn_id=c["turn_id"], thumb="up")
    if up:
        t = b.add("turns_redacted", pattern_key="revenue", person_hash="p0", team="alpha")
        b.add("signals", turn_id=t["turn_id"], thumb="up")
    row, = page(b)
    assert row["teams"] == ([{"team": "alpha", "accepts": shown[0], "rejects": shown[1]}] if shown else []) and bool(row["teams_sentence"])


def test_three_ways_to_say_who_rated():
    said = [governance._teams([], False, 5), governance._teams([], True, 5), governance._teams([{"team": "x"}], True, 5)]
    assert len(set(said)) == 3 and "5" in said[1]


def ruling(b, **kw):
    return b.add("precedents", **{"state": "active", "binding": True, "decision": "Net it is.", "decided_at": at(), "verdict": "org_disagrees", "scope": "pattern", "effective_from": at(-1), **kw})


def test_what_is_ruled_already():
    b = Board()
    dispute(b, "margin", key="k1"), dispute(b, None, key="k2"), dispute(b, "cost", key="k3")
    whole, exact, part = ruling(b, scope="metric", metric="margin", pattern_key=None), ruling(b, pattern_key="k2"), ruling(b, pattern_key="k3")
    ruling(b, pattern_key="k3", binding=False, decision="No."), ruling(b, pattern_key="k3", state="superseded", decision="No.")
    rows = {r["metric"]: r for r in page(b)}
    assert rows["margin"]["ruling"]["precedent_id"] == whole["precedent_id"] and rows["margin"]["questions_settled"] == [] and rows[None]["ruling"]["precedent_id"] == exact["precedent_id"] and rows[None]["questions_settled"] == []
    assert rows["cost"]["ruling"] is None and [q["decision"] for q in rows["cost"]["questions_settled"]] == [part["decision"]]


@pytest.mark.parametrize("target, found", [("margin", True), ("margin in finance", True), ("margin in sales", False), ("cost", False)])
def test_what_waits_for_an_admin(target, found):
    b = Board()
    dispute(b, "margin")
    b.add("proposals", kind="metric_ruling", target=target, state="proposed", change={"decision": "Net."}, proposed_by="ann"), b.add("proposals", kind="metric_ruling", target="margin", state="rejected", change={"decision": "Old."}), b.add("proposals", kind="threshold", target="margin", state="proposed", change={})
    row, = page(b)
    assert (row["waiting"] or {}).get("decision") == ("Net." if found else None)


def test_what_a_ruling_reaches():
    """It is asked of each case by the metric written on it: a case that only an agent's finding ties to the metric is not counted."""
    b = Board()
    dispute(b, "margin"), dispute(b, "margin", "closed"), dispute(b, None, findings=[("dual_definition", {"metric": "margin", "definitions": 2})])
    row, = page(b)
    assert (row["ruling_scope"]["kind"], row["ruling_scope"]["cases_now"], row["open_cases"]) == ("metric", 1, 2) and "1 open case " in row["ruling_scope"]["sentence"]
    scope = lambda metric, *cases: governance.scope(metric, None, list(cases), [c for c in cases if c["state"] in views.OPEN])  # noqa: E731
    x, y = {"metric": "m", "state": "review"}, {"metric": None, "state": "review"}
    only, none = scope("m", y), scope(None, y, y)
    assert (only["kind"], only["cases_now"], none["kind"], none["cases_now"]) == ("pattern", 1, "pattern", 2) and only["sentence"] != none["sentence"] and "2 open cases " in scope("m", x, x)["sentence"] and "No open cases " in scope("m", {"metric": "m", "state": "closed"})["sentence"]


# ---- making one -------------------------------------------------------------------------------------------------------------------------------
def test_proposing_a_ruling(a):
    for k in range(20):         # enough people ask about the subject for everybody to see what became of it
        a.b.add("turns_redacted", domain="finance", person_hash=f"p{k}", team="alpha", time=util.ago(days=40))
    c = dispute(a.b, "margin")
    send = lambda role="governance", email=GOV, **kw: a("POST", "/governance/rulings", role, email, {"metric": "margin", "decision": "Net of refunds.", "reason": WHY, **kw})  # noqa: E731
    for role in ("employee", "reviewer", "approver"):
        assert send(role).status_code == 403
    assert told(send(metric="nothing"), 404) and told(send(domain="sales"), 404) and send(decision=" . ").status_code == 400 and send(reason="x").status_code == 400 and told(send(effective_from="soon"), 400, "2027-01-31") and send(effective_from="2027-02-01", expires_at="2027-02-01").status_code == 400
    assert a.store.count("proposals") == 0 == a.store.count("precedents", {"scope": "metric"})
    got = send(metric=" margin ", domain="finance", effective_from="2027-01-01", expires_at="2027-02-01")
    assert got.status_code == 202 and got.json()["state"] == "waiting"
    p, r = a.store.get("proposals", got.json()["proposal_id"]), a.store.get("precedents", got.json()["precedent_id"])
    assert (p["kind"], p["target"], p["state"], p["proposed_by"]) == ("metric_ruling", "margin in finance", "proposed", GOV) and (r["state"], r["binding"], r["metric"], r["domain"], r["effective_from"], r["expires_at"]) == ("proposed", True, "margin", "finance", util.iso("2027-01-01"), util.iso("2027-02-01"))
    assert told(send(domain="finance"), 400) and page(a.b)[0]["ruling"] is None and page(a.b)[0]["waiting"]["proposal_id"] == p["proposal_id"]
    from core import privacy
    a.store.update("turns_redacted", {"turn_id": c["turn_id"]}, {"person_hash": privacy.hash_person(GOV, a.b.cfg)})
    assert send().status_code in (400, 403, 409) and a.store.count("proposals") == 1, "nobody rules on what they complained about"


# ---- whose work it is ------------------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("text, ok", [("ann@example.invalid", True), (" ann@example.invalid ", True), ("ann", False), ("a@b@c", False), ("@b", False), ("a@", False), ("a b@c", False)])
def test_an_address(text, ok):
    if ok:
        assert product._address(text) == "ann@example.invalid"
    else:
        with pytest.raises(product.HTTPException):
            product._address(text)


@pytest.mark.parametrize("text, year", [(None, None), ("", None), ("2000-01-01", "2000"), ("2199-12-31T23:00:00Z", "2199"), ("1999-12-31", False), ("2200-01-01", False), ("soon", False)])
def test_a_moment(text, year):
    if year is False:
        with pytest.raises(product.HTTPException):
            product._moment(text)
    else:
        assert (product._moment(text) or "")[:4] == (year or "")


def test_handing_work_over(a):
    me, other = "rev@example.invalid", "bob@example.invalid"
    send = lambda role="reviewer", email=me, **kw: a("POST", "/delegations", role, email, {"delegate": other, "role": "reviewer", "ends_at": at(5), **kw})  # noqa: E731
    made = send().json()["delegation"]
    assert (made["person"], made["delegate"], made["state"], made["now"], made["yours"], made["granted_by"], made["starts_at"], made["ends_at"]) == (me, other, "open", True, True, me, at(), at(5))
    assert send("employee").status_code == 403
    assert a("POST", "/delegations", "reviewer", me, {"delegate": other, "role": "approver", "ends_at": at(5)}).status_code == 400
    assert told(send(delegate=me.upper()), 400) and told(send(ends_at=at()), 400) and told(send(starts_at=at(6)), 400) and told(send(ends_at=at(product.DELEGATION_DAYS, seconds=1)), 400) and send(ends_at=at(product.DELEGATION_DAYS)).status_code == 200 and told(send(starts_at=at(-9), ends_at=at(-1)), 400)
    assert send("admin", A1, person=me).json()["delegation"]["yours"] is False and send("reviewer", me, person="cat@example.invalid").status_code == 403
    later = send(starts_at=at(1)).json()["delegation"]
    assert later["now"] is False and len(a("GET", "/delegations", "reviewer", me).json()["delegations"]) == 4 and a("GET", "/delegations", "employee").status_code == 403
    end = lambda i, role="reviewer", email=me: a("POST", f"/delegations/{i}/end", role, email)  # noqa: E731
    assert told(end("none"), 404) and told(end(made["delegation_id"], email=other), 403)
    done = end(made["delegation_id"])
    assert done.json()["delegation"]["state"] == "ended" and not done.json()["delegation"]["now"] and a.store.get("delegations", made["delegation_id"])["state"] == "ended" and end(made["delegation_id"]).status_code == 200 and len(a.b.log("delegation.ended")) == 1 and end(later["delegation_id"], "admin", A1).status_code == 200


def test_saying_whose_work_it_is(a):
    c = a.b.case("review")
    f = a.b.fix(c, state="awaiting_approval")
    send = lambda kind="fix", i=f["fix_id"], who="ann@example.invalid", role="reviewer", **kw: a("POST", "/assignments", role, None, {"item_type": kind, "item_id": i, "assignee": who, **kw})  # noqa: E731
    first = send(due_at="2026-12-01").json()["assignment"]
    assert (first["assignee"], first["state"], first["due_at"]) == ("ann@example.invalid", "open", util.iso("2026-12-01")) and "assignment_id" not in first and told(send(i="none"), 404) and told(send("case"), 404) and send("case", c["case_id"]).status_code == 200 and send(role="employee").status_code == 403
    gone = send(who=None, due_at="2026-12-01").json()["assignment"]
    assert (gone["assignee"], gone["state"], gone["due_at"]) == (None, "released", None) and a.store.count("assignments") == 2 and len(a.b.log("assignment.made")) == 2 and len(a.b.log("assignment.released", f["fix_id"])) == 1


def test_the_queue_of_second_looks(a):
    made = [a.b.case("closed") for _ in range(5)]
    set_setting(a.store, "audit.queue", ["gone", *(c["case_id"] for c in made)], "auditor")
    get = lambda q="", role="reviewer": a("GET", "/second-looks" + q, role).json()  # noqa: E731
    assert [r["case_id"] for r in get()["cases"]] == [c["case_id"] for c in made] and (get()["total"], get()["pages"], get()["page_size"], get()["may_look"], get("", "approver")["may_look"]) == (5, 1, 10, True, False)
    assert [r["case_id"] for r in get("?page=2&page_size=2")["cases"]] == [c["case_id"] for c in made[2:4]] and get("?page_size=2")["pages"] == 3 and a("GET", "/second-looks", "employee").status_code == 403
    set_setting(a.store, "audit.queue", None, "auditor")
    assert (get()["cases"], get()["total"], get()["pages"]) == ([], 0, 1)


def test_sets_of_rules_over_http(a):
    sets = a("GET", "/quality", "admin").json()["rule_sets"]
    assert sum(s["in_use"] for s in sets) == 1 and told(a("POST", "/quality/rule-set", "admin", A1, {"version": "none"}), 404) and a("POST", "/quality/rule-set", "reviewer", None, {"version": "none"}).status_code == 403
    used = next(s["version"] for s in sets if s["in_use"])
    assert a("POST", "/quality/rule-set", "admin", A1, {"version": used}).status_code == 400 and a.store.count("proposals") == 0
    other = [s["version"] for s in sets if not s["in_use"]]
    if other:
        first, again = (a("POST", "/quality/rule-set", "admin", A1, {"version": other[0]}) for _ in range(2))
        assert first.status_code == 202 and first.json()["proposed"] is True and again.json()["proposed"] is False and again.json()["sentence"] != first.json()["sentence"] and a.store.select("proposals")[0]["target"] == other[0] and setting(a.store, "rules.active", None) is None


# ---- whether the records can be trusted ----------------------------------------------------------------------------------------------------------------
def test_what_is_sealed():
    b = Board()
    seals = lambda: records.seals(b.store)  # noqa: E731
    assert (seals()["state"], seals()["seals"], seals()["last"], seals()["not_sealed"], seals()["oldest_not_sealed"], seals()["alert"]) == ("none", 0, None, 0, None, None)
    for h in (-9, -5, -2, -1):
        b.add("activity_log", time=at(hours=h), actor="a", action="x", subject="", detail={})
    assert (seals()["state"], seals()["not_sealed"], seals()["oldest_not_sealed"]) == ("none", 4, at(hours=-9))
    b.add("seals", table_name="activity_log", last_id=f"{at(hours=-9)} act_1", sealed_at=at(hours=-8), row_count=1), b.add("seals", table_name="other", last_id=f"{at(hours=5)} x", sealed_at=at(hours=-3), row_count=50)
    assert (seals()["state"], seals()["seals"], seals()["rows"], seals()["not_sealed"], seals()["oldest_not_sealed"], seals()["last"]) == ("behind", 1, 1, 3, at(hours=-5), at(hours=-8))
    b.add("seals", table_name="activity_log", last_id=f"{at(hours=-5)} act_2", sealed_at=at(hours=-4), row_count=2)
    good = seals()
    assert (good["state"], good["rows"], good["not_sealed"], good["last"]) == ("sealed", 3, 2, at(hours=-4))
    b.add("alerts", kind=records.BROKEN, time=at(hours=-3), message="old", seen=True), b.add("alerts", kind=records.BROKEN, time=at(hours=-1), message="new", seen=True), b.add("alerts", kind="other", time=at(), message="no", seen=False)
    assert seals()["state"] == "broken" and seals()["alert"] == {"time": at(hours=-1), "message": "new"} and seals()["sentence"] != good["sentence"]


@pytest.mark.parametrize("seconds, state", [(0, "sealed"), (1, "behind")])
def test_how_long_a_line_may_wait(seconds, state):
    b = Board()
    b.add("seals", table_name="activity_log", last_id=f"{at(-9)} x", sealed_at=at(-9), row_count=1), b.add("activity_log", time=at(hours=-records.LATE_HOURS, seconds=-seconds), actor="a", action="x", subject="", detail={})
    assert records.seals(b.store)["state"] == state


def test_what_is_watched_and_the_three_together():
    b = Board()
    c = b.case()
    for state, until, result in (("watching", at(-1), None), ("watching", at(3), None), ("watching", at(2), None), ("watching", at(), None), ("watching", None, None), ("confirmed", None, {"helped": True}), ("confirmed", None, {"helped": None}), ("reverted", None, {"helped": False}), ("reverted", None, {"helped": False}), ("rejected", None, {"helped": True})):
        b.fix(c, state=state, watch_until=until, watch_result=result)
    assert records.watches(b.store) == {"running": 4, "ended_not_read": 1, "next_ends": at(), "helped": 1, "did_not_help": 2}
    b.add("activity_log", time=at(-1), actor="a", action="x", subject="", detail={}), set_setting(b.store, "reconcile.last", {"at": at(-1), "repaired": {"x": 1}, "broken": {"y": 2}}, "reconcile")
    got, other = records.governed(b.store), records.governed(b.store, Board().store)
    assert (got["reconciler"]["last_run"], got["reconciler"]["repaired"], got["reconciler"]["broken"], got["reconciler"]["overdue"]) == (at(-1), {"x": 1}, {"y": 2}, True) and not {"rows", "not_sealed", "oldest_not_sealed"} & set(got["seals"]) and got["seals"]["newer_lines"] is True and got["watches"]["running"] == 4 and other["watches"]["running"] == 0 and other["reconciler"] == got["reconciler"]
