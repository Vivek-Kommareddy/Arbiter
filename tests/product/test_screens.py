"""The other new routes, asked as the people who use them: governance by metric, the quality page's actions, one's own feedback, and
what a small group's case may not give away."""
import pytest

from control.people import A1, A2, GOV, REV, WHY, Api
from core import privacy, util
from product import stores
from rules import precedents

AT = "2026-12-01T10:00:00.000Z"
RULING = {"decision": "Net revenue is after refunds.", "reason": WHY}


def _dispute(s, n, metric, domain, raters, state="learn", ups=0, team="sales"):
    """A case about a contested definition: `raters` people of one team rated the answer down, `ups` of another rated it up."""
    ids = [f"q{n}_{i}" for i in range(raters + ups)]
    s.insert("cases", {"case_id": f"case_{n}", "state": state, "turn_id": ids[0], "turn_ids": ids, "cause": "org_disagrees", "metric": metric, "domain": domain, "assets": ["main.a.b"], "pattern_key": f"key {n}",
                       "opened_at": AT, "updated_at": AT, "planted": False, "priority": 1.0, "confidence": 0.9})
    s.insert("verdicts", {"verdict_id": f"v_{n}", "case_id": f"case_{n}", "verdict": "org_disagrees", "confidence": 0.9, "superseded": False, "created_at": AT})
    s.insert("turns_redacted", [{"turn_id": t, "time": AT, "person_hash": f"p_{n}_{i}", "team": team if i < raters else "finance", "question": f"What was figure {n}?", "answer": "5.", "pattern_key": f"key {n}", "domain": domain} for i, t in enumerate(ids)])
    s.insert("signals", [{"turn_id": t, "thumb": "down" if i < raters else "up"} for i, t in enumerate(ids)])
    s.insert("findings", {"finding_id": f"d{n}", "case_id": f"case_{n}", "agent": "reconciler", "claim": "dual_definition", "value": {"metric": metric or "unknown_metric", "definitions": 2}, "evidence": [], "confidence": 0.9, "created_at": AT})


@pytest.fixture()
def api():
    s = stores.empty()
    _dispute(s, 1, "net_revenue", "finance", 6, state="review", ups=5)
    _dispute(s, 2, "net_revenue", "finance", 5, ups=5)
    _dispute(s, 3, "net_revenue", "sales", 5, ups=5)
    _dispute(s, 4, None, "claims", 5, ups=5)
    a = Api(s)
    from app.backend import guard
    guard.RATES.buckets.clear()
    yield a
    a.close()


def test_one_item_for_each_metric_with_what_a_ruling_would_reach(api):
    got = api("GET", "/governance/metrics", "governance", GOV).json()
    by = {m["metric"] or m["label"]: m for m in got["metrics"]}
    assert set(by) == {"net_revenue", "unknown_metric"}
    m = by["net_revenue"]
    assert (m["case_count"], m["open_cases"], m["domain"], m["domains"]) == (3, 1, None, ["finance", "sales"]) and m["definitions_sentence"].startswith("2 certified")
    assert m["ruling_scope"] == {"kind": "metric", "cases_now": 1, "sentence": m["ruling_scope"]["sentence"]} and "in every subject area" in m["ruling_scope"]["sentence"]
    assert by["unknown_metric"]["ruling_scope"]["kind"] == "pattern" and "only this exact question" in by["unknown_metric"]["ruling_scope"]["sentence"]       # the metric is not on the case: a ruling would not find it
    assert m["teams"] == [{"team": "finance", "accepts": True, "rejects": False}, {"team": "sales", "accepts": False, "rejects": True}]


def test_a_ruling_on_one_question_leaves_a_trace_where_it_was_made(api):
    case = next(c for c in api.store.select("cases") if c["metric"] == "net_revenue" and c["state"] != "review")
    assert api("POST", f"/contested/{case['case_id']}/decide", "governance", GOV, RULING).status_code == 200
    seen = lambda: next(x for x in api("GET", "/governance/metrics", "governance", GOV).json()["metrics"] if x["metric"] == "net_revenue")  # noqa: E731
    m = seen()
    assert m["questions_settled"] == [] and m["waiting"]["decision"] == RULING["decision"]                  # nothing is settled before it is approved
    api.store.update("proposals", {"proposal_id": m["waiting"]["proposal_id"]}, {"state": "approved"})
    precedents.put_in_force(api.store, api.store.select("precedents", {"binding": True})[0]["precedent_id"], A1)
    m = seen()
    assert m["ruling"] is None and [(x["case_id"], x["decision"]) for x in m["questions_settled"]] == [(case["case_id"], RULING["decision"])]      # the metric is still open, and one question is not


@pytest.mark.parametrize("raters", [1, 4, 5])
def test_a_team_is_named_only_when_enough_of_it_rated(raters):
    s = stores.empty()
    _dispute(s, 1, "net_revenue", "finance", raters, ups=5)
    a = Api(s)
    try:
        teams = {t["team"] for t in a("GET", "/governance/metrics", "admin", A1).json()["metrics"][0]["teams"]}
        assert teams == ({"finance", "sales"} if raters >= 5 else {"finance"})
    finally:
        a.close()


def test_a_ruling_waits_for_an_admin_and_then_decides_its_metric(api):
    made = api("POST", "/governance/rulings", "governance", GOV, {"metric": "net_revenue", "domain": "finance", "effective_from": "2026-12-01", **RULING})
    assert made.status_code == 202 and made.json()["state"] == "waiting"
    assert made.json()["sentence"].startswith("Two admins")          # a ruling sends fewer verdicts to a person, and that takes two
    m = next(x for x in api("GET", "/governance/metrics", "governance", GOV).json()["metrics"] if x["metric"] == "net_revenue")
    assert m["ruling"] is None and m["waiting"]["proposal_id"] == made.json()["proposal_id"] and m["waiting"]["proposed_by"] == GOV and "refunds" in m["waiting"]["decision"]
    assert api("POST", "/governance/rulings", "governance", GOV, {"metric": "net_revenue", "domain": "finance", **RULING}).status_code == 400      # one is waiting
    done = api("POST", f"/learning/proposals/{made.json()['proposal_id']}/decide", "admin", A1, {"decision": "approved", "reason": WHY})
    assert done.status_code in (200, 202), done.text
    if done.status_code == 202:
        change = next(r for r in api("GET", "/changes", "admin", A2).json()["requests"] if r["state"] == "waiting")
        assert api("POST", f"/changes/{change['request_id']}/decide", "admin", A2, {"decision": "approved", "reason": WHY}).status_code == 200
    assert api.store.select("precedents")[0]["binding"]
    p = next(x for x in api("GET", "/learning", "admin", A1).json()["proposals"])
    assert p["sentence"] == "Settle what net revenue means in finance from 2026-12-01."


def test_a_ruling_that_would_settle_nothing_is_refused(api):
    ask = lambda role="governance", email=GOV, **k: api("POST", "/governance/rulings", role, email, {"metric": "net_revenue", **RULING, **k}).status_code       # noqa: E731
    assert ask(metric="something_else") == 404 and ask(domain="claims") == 404 and ask(decision="ok") == 400 and ask(effective_from="soon") == 400 and ask("reviewer", REV) == 403
    api.store.update("turns_redacted", {"turn_id": "q3_1"}, {"person_hash": privacy.hash_person(GOV, api.main.BASE)})
    assert ask() == 403         # nobody rules on their own complaint
    assert api.store.select("proposals") == [] and api.store.select("precedents") == []


def test_another_rule_set_is_only_proposed(api):
    q = api("GET", "/quality", "admin", A1).json()
    now, other = (next(r for r in q["rule_sets"] if r["in_use"] is x) for x in (True, False))
    assert q["may_go_back"] is False and all(r["kind"] in ("current", "what_if", "proposal", "evidence") for r in q["history"])
    out = api("POST", "/quality/rule-set", "admin", A1, {"version": other["version"]})
    assert out.status_code == 202, out.text
    assert next(r for r in api("GET", "/quality", "admin", A1).json()["rule_sets"] if r["in_use"])["version"] == now["version"]
    p = next(x for x in api("GET", "/learning", "admin", A1).json()["proposals"] if x["kind"] == "rule_set")
    assert other["version"] in p["sentence"] and now["version"] in p["sentence"] and p["sentence"].endswith(".")
    assert api("POST", "/quality/rule-set", "admin", A1, {"version": "../../secret"}).status_code == 404


def test_two_admins_are_enough_to_change_the_rules_and_to_go_back(api):
    """Whoever proposes it is the first of the two. Were two more needed, an installation with two admins could never change its rules, nor go back."""
    from rules import engine
    now = engine.active_rules(api.store)["version"]
    other = next(r["version"] for r in api("GET", "/quality", "admin", A1).json()["rule_sets"] if not r["in_use"])
    evals_pass = lambda p: api.store.update("proposals", {"proposal_id": p["proposal_id"]}, {"change": {**p["change"], "back": True}})         # noqa: E731  how well they score is not asked here
    for path, body, version in (("/quality/rule-set", {"version": other}, other), ("/quality/rule-set/back", None, now)):
        assert api("POST", path, "admin", A1, body).status_code == 202
        p, = api.store.select("proposals", {"kind": "rule_set", "state": "proposed"})
        evals_pass(p)
        decide = lambda who: api("POST", f"/learning/proposals/{p['proposal_id']}/decide", "admin", who, {"decision": "approved", "reason": "Both read the scorecard together."})      # noqa: E731
        assert decide(A1).status_code == 403 and api.store.get("proposals", p["proposal_id"])["state"] == "proposed"
        r = decide(A2)
        assert r.status_code == 200 and r.json()["change"]["state"] == "applied", r.text
        assert engine.active_rules(api.store)["version"] == version
    assert api.store.count("change_requests", {"state": "failed"}) == 0


def test_what_arbiter_proposes_itself_still_takes_two_admins_and_a_yes_that_cannot_count_leaves_the_request(api):
    s = api.store
    s.insert("proposals", {"proposal_id": "prop_low", "kind": "threshold", "target": "review_confidence", "change": {"from": 0.7, "to": 0.65}, "evidence": {}, "replay": {}, "state": "proposed", "proposed_by": "learning", "created_at": "2026-10-01T00:00:00.000Z"})
    decide = lambda who: api("POST", "/learning/proposals/prop_low/decide", "admin", who, {"decision": "approved", "reason": "Both read the scorecard together."})      # noqa: E731
    first = decide(A1)
    assert first.status_code == 202 and s.get("proposals", "prop_low")["state"] == "proposed"
    s.update("proposals", {"proposal_id": "prop_low"}, {"proposed_by": A2})             # proposed by somebody who was no admin then
    r = api("POST", f"/changes/{first.json()['change']['request_id']}/decide", "admin", A2, {"decision": "approved", "reason": "Both read the scorecard together."})
    assert r.status_code == 403 and s.get("change_requests", first.json()["change"]["request_id"])["state"] == "waiting"


def test_who_has_to_approve_a_ruling_is_said_as_it_is(api):
    ask = lambda role, email: api("POST", "/governance/rulings", role, email, {"metric": "net_revenue", **RULING})       # noqa: E731
    assert ask("admin", A1).json()["sentence"].startswith("Another admin has to approve it")
    p, = api.store.select("proposals", {"kind": "metric_ruling"})
    r = api("POST", f"/learning/proposals/{p['proposal_id']}/decide", "admin", A2, {"decision": "rejected", "reason": "Governance should ask for it."})
    assert r.status_code == 200 and ask("governance", GOV).json()["sentence"].startswith("Two admins have to approve it")


def test_still_wrong_is_for_ones_own_question_and_leaves_no_name(api):
    me = "asker@example.invalid"
    api.store.update("turns_redacted", {"turn_id": "q2_0"}, {"person_hash": privacy.hash_person(me, api.main.BASE)})
    ask = lambda email, body, turn="q2_0": api("POST", f"/my-feedback/{turn}/still-wrong", "none", email, body)     # noqa: E731
    row = api("GET", "/my-feedback", "none", me).json()["feedback"][0]
    assert row["may_say_still_wrong"] and row["status"] == "definitions_differ"
    assert ask("other@example.invalid", {"about": "period"}).status_code == 404 and ask(me, {"about": "period"}, "q1_0").status_code == 404
    for bad in ({"about": "everything"}, {"about": "period", "note": "words"}, {"about": "period", "expected_value": "many"}, {}):
        assert ask(me, bad).status_code == 422, bad
    out = ask(me, {"about": "definition", "direction": "higher", "expected_value": 7})
    assert out.status_code == 200 and out.json()["status"] == "looking_again" and api.store.get("cases", "case_2")["state"] == "investigate"
    assert ask(me, {"about": "period"}).status_code == 409
    log = str(api.store.select("activity_log"))
    assert me not in log and privacy.hash_person(me, api.main.BASE) not in log


def test_the_case_of_a_small_group_is_not_given_away_by_the_new_pages():
    """One person's question. Staff who may not see its verdict learn nothing about it from the desk, a filter, a count or governance."""
    s = stores.empty()
    _dispute(s, 1, "net_revenue", "a small subject", 1, state="prove")
    _dispute(s, 2, "net_revenue", "finance", 6, state="prove")
    for n in (1, 2):
        s.insert("fixes", {"fix_id": f"fix_{n}", "case_id": f"case_{n}", "type": "decision_brief", "state": "awaiting_approval", "title": "t", "draft": f"Draft {n}", "target": "x", "created_at": util.iso(), "cause": "org_disagrees"})
    _dispute(s, 3, "a_secret_metric", "a small subject", 1)
    s.insert("fixes", {"fix_id": "fix_3", "case_id": "case_3", "type": "decision_brief", "state": "handed_off", "title": "t", "draft": "Draft 3", "target": "x", "created_at": AT, "decided_at": AT})
    s.insert("approvals", {"approval_id": "a3", "fix_id": "fix_3", "case_id": "case_3", "decision": "approved", "mode": "manual", "time": AT})
    a = Api(s)
    try:
        assert a("POST", "/governance/rulings", "governance", GOV, {"metric": "a_secret_metric", **RULING}).status_code == 404
        for role in ("reviewer", "governance"):
            got = a("GET", "/desk/items", role).json()
            assert [r["fix_id"] for r in got["items"]] == ["fix_2"] and got["total"] == got["counts"]["waiting"] == 1 and got["some_withheld"]
            assert got["counts"]["approved_by_person"] == got["counts"]["decided"] == 0
            assert a("GET", "/desk/items/fix_1", role).status_code == 404 and a("GET", "/desk/items/fix_2", role).status_code == 200
            assert a("GET", "/desk/items/fix_2", role).json()["next_id"] is None
            m = a("GET", "/governance/metrics", role).json()["metrics"]
            assert [x["case_count"] for x in m] == [1] and m[0]["cases"] == ["case_2"]
        assert a("POST", "/assignments", "reviewer", REV, {"item_type": "fix", "item_id": "fix_1", "assignee": REV}).status_code == 404
    finally:
        a.close()


def test_every_page_answers_on_an_empty_workspace():
    a = Api(stores.empty())
    try:
        for path in ("/desk/items", "/desk/items?list=held", "/desk/items?list=decided&order=due", "/governance/metrics", "/delegations", "/overview", "/my-feedback", "/quality", "/learning", "/ops", "/recalls", "/meta", "/desk"):
            r = a("GET", path)
            assert r.status_code == 200, (path, r.text)
        assert a("GET", "/desk/items").json()["pages"] == 1 and a("GET", "/desk/items?page=0").status_code in (200, 400, 422)
    finally:
        a.close()


@pytest.fixture(scope="module")
def shared():
    from conftest import World
    a = Api(World(investigate=True).store)
    yield a
    a.close()


def _shape(want, got, at, missing, seen):
    """Every field the page of the API promises, looked for in the answer. A null or an empty list tells nothing: another row may."""
    if isinstance(want, dict) and isinstance(got, dict):
        for k, v in want.items():
            if k.startswith("..."):
                continue
            seen.add(f"{at}.{k}")
            if k not in got:
                missing.add(f"{at}.{k}")
            else:
                _shape(v, got[k], f"{at}.{k}", missing, seen)
    elif isinstance(want, list) and want and isinstance(got, list):
        for row in got:
            _shape(want[0], row, at + "[]", missing, seen)


def test_the_answers_have_the_shape_the_page_of_the_api_promises(shared):
    """The interface is written from docs/api-changes.md, so the examples there are read and held against the app."""
    import json
    import re
    from pathlib import Path
    text = (Path(__file__).resolve().parents[2] / "docs" / "api-changes.md").read_text().split("# First wave")[0]
    parts = [(re.search(r"`GET (/api/[^`]+)`", p.splitlines()[0]), re.search(r"```json\n(.*?)```", p, re.S)) for p in re.split(r"^##+ ", text, flags=re.M)[1:]]
    said = {head[1]: json.loads(example[1]) for head, example in parts if head and example}
    assert set(said) == {"/api/meta", "/api/desk/items", "/api/desk/items/{fix_id}", "/api/my-feedback", "/api/governance/metrics", "/api/overview"}
    missing, seen = set(), set()
    for path, want in said.items():
        ids = [r["fix_id"] for r in shared("GET", "/desk/items?page_size=100").json()["items"]] if "{" in path else [""]
        for i in ids:
            r = shared("GET", path[4:].replace("{fix_id}", i))
            assert r.status_code == 200
            _shape(want, r.json(), path, missing, seen)
    assert missing == set()
    print(f"\n{len(seen)} promised fields found")


def test_no_screen_reads_a_table_the_app_may_not(make_world):
    """In a workspace the app's identity holds no right on the raw questions and answers (board/grants.py). A page that reads them works
    here and fails there."""
    from board.grants import APP_RESTRICTED
    from board.schema import RESTRICTED, TABLES
    from core.store import SqliteStore
    w = make_world(investigate=True, outbound=True)
    s, closed = w.store, {t for t, spec in TABLES.items() if spec["tier"] == RESTRICTED} - set(APP_RESTRICTED)
    assert "turns" in closed

    class Narrow(SqliteStore):
        """The same database, asked with the app's rights."""
    def refuse(fn):
        def call(self, table, *a, **k):
            if table in closed:
                raise PermissionError(f"the app may not read {table}")
            return fn(self, table, *a, **k)
        return call
    for name in ("get", "select", "count"):
        setattr(Narrow, name, refuse(getattr(SqliteStore, name)))
    s.__class__ = Narrow
    api = Api(s)
    try:
        fixes = s.select("fixes", columns=["fix_id", "type", "case_id"])
        one_of_each = {f["type"]: f for f in fixes}
        assert len(one_of_each) >= 7
        paths = [f"/desk/items?list={x}" for x in ("waiting", "held", "decided", "check_at_target")] + [f"/desk/items/{f['fix_id']}" for f in one_of_each.values()] + ["/governance/metrics", "/my-feedback", "/overview", "/contested", "/inbox", "/regions", "/recalls",
                                                                                                                                                                                   "/delegations", "/meta", "/quality"]
        for path in paths:
            got = api("GET", path, "admin", A1)
            assert got.status_code == 200, (path, got.text[:300])
        from core import truth
        for f in one_of_each.values():
            truth.facts(s, s.get("fixes", f["fix_id"]))
    finally:
        s.__class__ = SqliteStore
        api.close()
