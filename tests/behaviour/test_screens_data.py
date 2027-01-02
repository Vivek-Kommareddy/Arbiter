"""The figures and lists behind the screens: what is counted and over which time, what comes first, where a list stops, and which
small groups are never shown."""
from datetime import timedelta

import pytest

from app.backend import views
from core import outcome, util
from core.log import set_setting
from core.platform import Health, Platform
from tests.behaviour.desk import Board


class Tables(Platform):
    """Who owns which table, and how old it is."""
    owners = {"a": "sales", "b": "sales", "c": None}
    health = {}

    def asset_health(self, asset, at=None):
        return self.health.get(asset) or Health(True, True, 5.0, True, owner=self.owners.get(asset))


def ids(rows, key="case_id"):
    return [r[key] for r in rows]


def turn(b, tid, days=0.0, team="alpha", person=None, **kw):
    return b.add("turns_redacted", turn_id=tid, time=util.ago(days=days), team=team, person_hash=person or tid, question=f"About {tid}?", channel="chat", **kw)


def case(b, tid, state="act", **kw):
    return b.add("cases", **{"turn_id": tid, "turn_ids": [tid], "state": state, "planted": False, "reopened": 0, "domain": "sales", "trigger": "thumbs_down", "assets": [], "related_cases": [], "pattern_key": tid, **kw})


def crowd(b, team, n):
    """A team large enough to be named."""
    for k in range(n):
        b.add("turns_redacted", turn_id=f"{team}{k}", time=util.ago(days=40), team=team, person_hash=f"{team}{k}", question="x")


# ---- a row of the case list -----------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("n", [3, 251])
def test_a_row_for_each_case(n):
    """A page is read one way, a long list another. Both say the same."""
    b = Board()
    crowd(b, "alpha", 5), turn(b, "t1"), turn(b, "t2", team="beta")
    one, two, three = case(b, "t1", turn_ids=["t1", "x"]), case(b, "t2"), case(b, "gone")
    for k in range(n - 3):
        case(b, f"more{k}")
    b.verdict(one, reviewer="ann"), b.later(), b.verdict(one), b.verdict(two, reviewer="ann")
    b.fix(one, state="awaiting_approval"), b.fix(one, state="awaiting_approval"), b.fix(two, state="approved")
    got = {r["case_id"]: r for r in views.case_rows(b.store, b.store.select("cases"))}
    shown = [(r["question"], r["team"], r["channel"], r["members"], r["reviewed"], r["awaiting_approval"]) for r in (got[c["case_id"]] for c in (one, two, three))]
    assert len(got) == n and shown[0] == ("About t1?", "alpha", "chat", 2, False, 2) and shown[1][1:] == (shown[1][1], "chat", 1, True, 0) and shown[1][1] != "beta" and shown[2][0] == "(source turn past retention)" and shown[2][2] is None


def test_arbiters_own_questions_are_shown_redacted():
    b = Board()
    b.add("turns", turn_id="sentinel_1", question="What did john.doe@example.com spend?", answer="5", channel="sentinel", status="ok", cited_assets=None), b.add("turns", turn_id="real", question="Raw words")
    got = views._questions(b.store, ["sentinel_1", "real"])
    assert list(got) == ["sentinel_1"] and "john" not in got["sentinel_1"]["question"] and got["sentinel_1"]["person_hash"] is None and got["sentinel_1"]["cited_assets"] == [] and views._questions(b.store, []) == {}
    for k in range(501):
        turn(b, f"q{k:03}")
    assert len(views._questions(b.store, [f"q{k:03}" for k in range(501)])) == 501


# ---- the first screen ---------------------------------------------------------------------------------------------------------------
def overview(b):
    return views.overview(b.store, b.cfg, Tables(b.cfg, b.store))


def test_what_the_first_screen_counts():
    b = Board()
    for tid, days, thumb, score in (("a", 0, "up", 1.0), ("b", 1, "down", 0.2), ("c", 30, "down", 0.3), ("d", 30.1, "down", 0.0), ("e", 0, None, None)):
        turn(b, tid, days), b.add("signals", turn_id=tid, thumb=thumb)
        if score is not None:
            b.add("scores", turn_id=tid, satisfaction=score)
    made = [case(b, s, s, **kw) for s, kw in (("open", {}), ("review", {"opened_at": util.ago(days=7)}), ("act", {"trigger": "silent_failure"}), ("prove", {"trigger": "silent_failure", "opened_at": util.ago(days=31)}), ("close", {"closed_at": util.ago(days=30), "opened_at": util.ago(days=60)}), ("learn", {"closed_at": util.ago(days=31), "opened_at": util.ago(days=60)}), ("learn", {"closed_at": util.iso(), "planted": True}))]
    for c, v in zip(made, ("ai_wrong", "ai_wrong", "data_wrong", None, "belief_wrong", "unresolved", "ai_wrong")):
        if v:       # a case carries the verdict that stands
            b.verdict(c, v), b.store.update("cases", {"case_id": c["case_id"]}, {"cause": v})
    b.fix(made[2], state="awaiting_approval"), b.fix(made[2], state="approved"), b.add("recalls", state="awaiting_signoff"), b.add("recalls", state="notified"), b.add("proposals", state="proposed"), b.add("proposals", state="rejected")
    for mode, decision, days in (("manual", "approved", 1), ("manual", "approved", 31), ("manual", "rejected", 1), ("auto", "approved", 1), ("auto", "approved", 2)):
        b.add("approvals", mode=mode, decision=decision, time=util.ago(days=days))
    out = overview(b)
    assert out["kpis"] == {"turns": 4, "satisfaction": 0.5, "thumbs_down": 2, "thumbs_up": 1, "proposals_waiting": 1, "open_cases": 4, "awaiting_review": 1, "awaiting_approval": 1, "closed": 1, "closed_ever": 2, "recalls_pending": 1, "silent_failures": 1, "approved_by_person": 1, "approved_auto": 2}
    assert out["verdict_totals"] == {"ai_wrong": 2, "data_wrong": 1, "belief_wrong": 1, "unresolved": 1} and {s["state"]: s["count"] for s in out["states"] if s["count"]} == {"open": 1, "review": 1, "act": 1, "prove": 1, "close": 1, "learn": 1}
    assert len(out["trend"]) == 30 and out["trend"][-1] == {"date": "2026-11-02", "turns": 2, "satisfaction": 1.0, "down": 0, "up": 1} and out["trend"][-2] == {"date": "2026-11-01", "turns": 1, "satisfaction": 0.2, "down": 1, "up": 0} and out["trend"][0] == {"date": "2026-10-04", "turns": 0, "satisfaction": None, "down": 0, "up": 0}
    assert len(out["verdict_mix"]) == 8 and [m["week"] for m in out["verdict_mix"]][-2:] == ["2026-10-26", "2026-11-02"] and out["verdict_mix"][-1]["ai_wrong"] == 1 and out["verdict_mix"][-1]["data_wrong"] == 1 and out["verdict_mix"][-2] == {"week": "2026-10-26", "ai_wrong": 1, "data_wrong": 0, "belief_wrong": 0, "org_disagrees": 0, "unresolved": 0}
    assert set(views.WINDOWS) >= set(out["kpis"]) and overview(Board())["kpis"]["satisfaction"] is None


def test_the_latest_and_the_first_in_line():
    b = Board()
    made = [case(b, f"t{k}", updated_at=util.ago(days=k), priority=k) for k in range(7)]
    assert ids(overview(b)["recent"]) == ids(made)[:6] and ids(overview(b)["first"]) == ids(made)[:0:-1]
    b = Board()
    same = [case(b, f"s{k}", priority=p, metric="revenue", cause="ai_wrong", sub_cause="wrong_source") for k, p in enumerate((0.5, 0.9, None))]
    other, none, shut = case(b, "o", priority=0.7, metric="revenue", cause="ai_wrong", sub_cause="wrong_filter"), case(b, "n", priority=0.0), case(b, "x", "close", priority=1.0)
    bare = [case(b, f"b{k}", priority=0.1 * k + 0.1, metric="revenue") for k in range(2)]
    got = overview(b)["first"]
    assert [(r["case_id"], r["alike"], r["metric"]) for r in got] == [(same[1]["case_id"], 2, "revenue"), (other["case_id"], 0, "revenue"), (bare[1]["case_id"], 0, "revenue"), (bare[0]["case_id"], 0, "revenue"), (none["case_id"], 0, None)] and shut["case_id"] not in ids(got), "one row for one problem; without a cause, each case is its own"


# ---- one case -----------------------------------------------------------------------------------------------------------------------------
def test_everything_about_one_case():
    b = Board()
    crowd(b, "alpha", 5), turn(b, "t1"), turn(b, "t2")
    c = case(b, "t1", turn_ids=["t1", "gone", "t2"], assets=["a"], related_cases=["r"])
    b.add("signals", turn_id="t1", thumb="down"), b.add("scores", turn_id="t2", satisfaction=0.5), b.add("turns", turn_id="t1", question="Raw", answer="Raw answer", sql="SELECT 1")
    v, f = b.verdict(c), b.fix(c, "reply", "awaiting_approval")
    b.add("findings", case_id=c["case_id"], agent="reader", claim="no_expectation", value={}, confidence=0.9, cost=0.0), b.add("findings", case_id=c["case_id"], agent="steward", claim="skipped", value={"reason": "not_built"}, confidence=1.0, cost=0.0)
    for purpose, judge, n in (("hunt", "pass", 1), ("hunt", "fail", 2), ("baseline", "fail", 1)):
        for _ in range(n):
            b.add("reruns", case_id=c["case_id"], purpose=purpose, judge=judge)
    b.add("activity_log", subject=c["case_id"], action="one"), b.later(), b.add("activity_log", subject=f["fix_id"], action="two"), b.add("activity_log", subject="other", action="three")
    b.add("recalls", case_id=c["case_id"], turn_id="t1", state="notified", person_hash="secret"), b.add("precedents", pattern_key="t1", state="active", verdict="ai_wrong"), b.add("precedents", pattern_key="t2", state="active", verdict="ai_wrong")
    out = views.case_detail(b.store, b.cfg, c["case_id"], b.store)
    assert [t["turn_id"] for t in out["turns"]] == ["t1", "t2"] and out["turns"][0]["signals"]["thumb"] == "down" and out["turns"][0]["score"] is None and out["turns"][1]["score"]["satisfaction"] == 0.5 and all("person_hash" not in t and t["team"] == "alpha" for t in out["turns"]) and "secret" not in str(out["recalls"])
    assert ids(out["verdicts"], "verdict_id") == [v["verdict_id"]] and ids(out["fixes"], "fix_id") == [f["fix_id"]] and out["fixes"][0]["claims"] and [x["agent"] for x in out["findings"]] == ["reader"] and [a["action"] for a in out["timeline"]] == ["one", "two"] and out["reruns"] == [{"purpose": "baseline", "judge": "fail", "count": 1}, {"purpose": "hunt", "judge": "fail", "count": 2}, {"purpose": "hunt", "judge": "pass", "count": 1}]
    assert len(out["recalls"]) == len(out["precedents"]) == 1 and out["case"]["assets"] == ["a"] and out["restricted"]["sql"] == "SELECT 1" and "evidence" in out
    plain = views.case_detail(b.store, b.cfg, c["case_id"], can_see_findings=False)
    assert plain["findings"] == [] and "evidence" not in plain and plain["restricted"] is None and views.case_detail(b.store, b.cfg, "no case") is None


# ---- the desk ---------------------------------------------------------------------------------------------------------------------------------
def test_what_lies_on_the_desk():
    b = Board()
    low, high, none = case(b, "l", priority=0.1), case(b, "h", priority=0.9), case(b, "n")
    b.verdict(high, sub_cause="wrong_filter")
    waits = [b.fix(c, state="awaiting_approval") for c in (low, none, high)]
    held = b.fix(low, state="approved", decided_at=util.iso())
    done = []
    for k in range(42):
        b.later()
        done.append(b.fix(low, state=("handed_off", "rejected")[k % 2], decided_at=util.iso()))
    b.fix(low, state="drafted"), b.add("approvals", mode="auto"), b.add("approvals", mode="manual"), b.add("approvals", mode="manual")
    out = views.desk(b.store, b.cfg)
    assert ids(out["waiting"], "fix_id") == [waits[2]["fix_id"], waits[0]["fix_id"], waits[1]["fix_id"]] and ids(out["held"], "fix_id") == [held["fix_id"]] and ids(out["decided"], "fix_id") == ids(done, "fix_id")[:1:-1]
    assert out["counts"] == {"waiting": 3, "held": 1, "auto_passed": 1, "manual": 2} and out["waiting"][0]["verdict"]["sub_cause"] == "wrong_filter" and out["waiting"][0]["case"]["case_id"] == high["case_id"] and out["waiting"][1]["verdict"]["verdict"] is None and out["halted"] is False


# ---- trust, regions, recalls --------------------------------------------------------------------------------------------------------------------
def test_the_ledger_of_tables():
    b = Board()
    for k in range(10):
        b.add("asset_trust", asset="a", trust=0.1 * k, computed_at=util.ago(days=10 - k), period=f"p{k}", trend=0.0, domain="sales")
    b.add("asset_trust", asset="b", trust=0.5, computed_at=util.iso(), period="p9", trend=0.0), b.add("asset_trust", asset="c", trust=0.6, computed_at=util.iso(), period="p9", trend=0.0)
    p = Tables(b.cfg, b.store)
    p.health = {"b": Health(True, False, None, True), "c": Health(True, True, None, True)}
    out = views.ledger_view(b.store, b.cfg, p)
    assert [(a["asset"], a["fresh"], a["owner"]) for a in out["assets"]] == [("b", False, None), ("c", None, None), ("a", True, "sales")] and [h["period"] for h in out["assets"][2]["history"]] == [f"p{k}" for k in range(2, 10)] and out["floor"] == b.cfg.get("privacy.min_group_size", 5) and out["alerts"] == []


def test_where_failures_reach():
    b = Board()
    turn(b, "t1")
    one, two, drill = case(b, "t1"), case(b, "gone"), case(b, "t1", planted=True)
    b.verdict(one, sub_cause="wrong_filter")
    for c, v in ((two, {"tested": 4, "failed": 1}), (one, {"tested": 9, "failed": 5, "failing_kinds": ["segment"], "assets": ["a"], "failing_keys": ["k"], "passing_keys": ["p"]}), (drill, {"tested": 9, "failed": 9}), ({"case_id": "no case"}, {})):
        b.add("findings", case_id=c["case_id"], claim="failure_region", value=v)
    got = views.regions(b.store)
    assert [(r["case_id"], r["tested"], r["failed"], r["sub_cause"], r["question"], r["kinds"], r["assets"], r["failing"], r["passing"]) for r in got] == [(one["case_id"], 9, 5, "wrong_filter", "About t1?", ["segment"], ["a"], ["k"], ["p"]), (two["case_id"], 4, 1, None, None, [], [], [], [])] and views.regions(Board().store) == []


def test_the_register_of_recalls():
    b = Board()
    crowd(b, "alpha", 5), turn(b, "t1")
    c = case(b, "t1", cause="data_wrong")
    made = [b.later().add("recalls", case_id=c["case_id"], turn_id="t1" if k else "gone", impact_tier=k // 2, state=("notified", "awaiting_signoff")[k % 2], wrong_value=1.0, corrected_value=2.0) for k in range(5)]
    order = [made[k]["recall_id"] for k in (4, 3, 2, 1, 0)]
    page = lambda *a: views.recall_register(b.store, *a)  # noqa: E731
    assert ids(page()["recalls"], "recall_id") == order and ids(page(2, 2)["recalls"], "recall_id") == order[2:4] and [page(n, 2)["pages"] for n in (1, 3)] == [3, 3] and ids(page(3, 2)["recalls"], "recall_id") == order[4:] and page(1, 5)["pages"] == 1 and page(1, 50, "no such")["pages"] == 1
    some = page(1, 50, "notified")
    assert (some["total"], len(some["recalls"]), some["counts"]) == (3, 3, {"notified": 3, "awaiting_signoff": 2}) and (page()["recalls"][0]["question"], page()["recalls"][0]["team"], page()["recalls"][0]["cause"]) == ("About t1?", "alpha", "data_wrong") and page()["recalls"][-1]["question"] is None


# ---- groups too small to show ---------------------------------------------------------------------------------------------------------------------
def test_beliefs_only_of_groups_of_five():
    b = Board()
    crowd(b, "alpha", 5), crowd(b, "beta", 4)
    def held(team, people, domain="sales", outcome_=None, **kw):
        tids = []
        for k, p in enumerate(people):
            tids.append(f"{team}-{domain}-{k}-{b._id('x')}")
            turn(b, tids[-1], team=team, person=p)
        c = case(b, tids[0], turn_ids=[*tids, "gone"], domain=domain, **kw)
        b.verdict(c, "belief_wrong", None, review_outcome=outcome_)
        return c
    held("alpha", [f"alpha{k}" for k in range(5)], outcome_="confirmed"), held("alpha", ["alpha0"]), held("alpha", ["alpha0", "alpha0", "alpha1", "alpha2", "alpha3"], "hr"), held("beta", ["beta0"]), held("alpha", [f"alpha{k}" for k in range(5)], planted=True)
    out = views.beliefs(b.store, b.cfg)
    assert out["cells"] == [{"team": "alpha", "topic": "sales", "count": 6, "confirmed": 5, "people": 5}] and out["hidden_small_groups"] == 6 and (out["teams"], out["topics"], out["floor"]) == (["alpha"], ["sales"], 5) and views.beliefs(Board().store, b.cfg)["cells"] == []


def test_contested_definitions(monkeypatch):
    b = Board()
    crowd(b, "alpha", 5), crowd(b, "beta", 4)
    made = [case(b, f"k{n}", state, opened_at=util.ago(days=days)) for n, (state, days) in enumerate((("close", 0), ("act", 5), ("review", 1)))]
    for c in made:
        b.verdict(c, "org_disagrees", None)
    b.verdict(case(b, "other"), "ai_wrong")
    add = lambda c, claim, **v: b.later().add("findings", case_id=c["case_id"], claim=claim, value=v)  # noqa: E731
    add(made[1], "dual_definition", metric="revenue", definitions=9), add(made[1], "dual_definition", metric="revenue", definitions=2), add(made[1], "rating_split", teams_up=["alpha", "beta"], teams_down=["beta"], ratings=7)
    b.fix(made[1], "decision_brief", title="old"), b.later(), b.fix(made[1], "decision_brief", title="new"), b.add("precedents", pattern_key="k1", state="active", binding=True, decision="Use net.", decided_at=util.iso()), b.add("precedents", pattern_key="k2", state="active", binding=False, decision="x"), b.add("precedents", pattern_key="k0", state="retired", binding=True, decision="x")
    out = views.contested(b.store, b.cfg)
    first, *rest = {r["case_id"]: r for r in out["items"]}, ids(out["items"])
    assert rest[0] == [made[2]["case_id"], made[1]["case_id"], made[0]["case_id"]] and out["total"] == 3
    r = first[made[1]["case_id"]]
    assert (r["metric"], r["definitions"], r["teams_accept"], r["teams_reject"], r["ratings"], r["brief"]["title"], r["decision"]["decision"]) == ("revenue", 2, ["alpha"], [], 7, "new", "Use net.") and all((x["decision"], x["brief"], x["definitions"], x["metric"], x["ratings"]) == (None, None, 1, "sales", 0) for k, x in first.items() if k != made[1]["case_id"])
    monkeypatch.setattr(views, "LONG", 2)
    assert len(views.contested(b.store, b.cfg)["items"]) == 2 and views.contested(b.store, b.cfg)["total"] == 3 and views.contested(Board().store, b.cfg)["items"] == []


def test_what_each_owner_has_to_look_at(monkeypatch):
    b = Board()
    for a in "abc":
        b.add("asset_trust", asset=a, trust=0.5, computed_at=util.iso(), asset_type="table", volume=3)
    low, high, third = case(b, "l", assets=["a", "b"], priority=0.1), case(b, "h", assets=["a", "x"], priority=0.9), case(b, "t", assets=["a"])
    shut, drill, loose = case(b, "s", "close", assets=["a"]), case(b, "d", assets=["a"], planted=True), case(b, "x", assets=["c"])
    for c in (low, shut):
        b.fix(c, "data_incident", title=c["turn_id"])
    b.fix(low, "reply"), drill
    p = Tables(b.cfg, b.store)
    out = views.inbox(b.store, b.cfg, p)["owners"]
    assert [(o["owner"], o["case_count"], ids(o["cases"]), o["incident_count"], [a["asset"] for a in o["assets"]]) for o in out] == [("sales", 3, [high["case_id"], low["case_id"], third["case_id"]], 2, ["a", "b"]), ("unassigned", 1, [loose["case_id"]], 0, ["c"])] and out[0]["assets"][0]["volume"] == 3
    monkeypatch.setattr(views, "LONG", 1)
    o = views.inbox(b.store, b.cfg, p)["owners"][0]
    assert (o["case_count"], len(o["cases"]), o["incident_count"], len(o["incidents"])) == (3, 1, 2, 1) and views.inbox(Board().store, b.cfg, p)["owners"] == []


# ---- what one person sees of their own ---------------------------------------------------------------------------------------------------------------
def told(state="learn", thumb="down", closed=True, **kw):
    """One person, one question, one case."""
    b = Board()
    turn(b, "mine", person="me", pattern_key="k"), b.add("signals", turn_id="mine", thumb=thumb)
    b.later()
    c = case(b, "mine", state, pattern_key="k", closed_at=util.iso() if closed else None, **kw)
    b.verdict(c)
    return b, c


def test_my_question_and_what_became_of_it():
    b, c = told()
    b.later(), b.fix(c, "reply", "handed_off", draft="First.", handed_off_at=util.iso()), b.later()
    b.fix(c, "reply", "handed_off", draft="Last.", handed_off_at=util.iso()), b.fix(c, "reply", "drafted", draft="Not yet.")
    turn(b, "no thumb", person="me"), b.add("signals", turn_id="no thumb", thumb=None), turn(b, "theirs", person="you"), b.add("signals", turn_id="theirs", thumb="down")
    out = views.my_feedback(b.store, "me")
    r, = out["feedback"]
    assert (r["turn_id"], r["thumb"], r["reply"], r["reply_at"], r["case_id"], r["state"], r["verdict"], r["may_say_still_wrong"], r["still_wrong"], r["note"]) == ("mine", "down", "Last.", util.iso(), c["case_id"], "learn", "ai_wrong", True, None, None) and out["recalls"] == [] and r["sentence"]
    assert views.my_feedback(b.store, "")["feedback"] == [] and views.my_feedback(b.store, "me", "theirs")["feedback"] == [] and len(views.my_feedback(b.store, "me", "mine")["feedback"]) == 1
    b, c = told("act", closed=False)
    r, = views.my_feedback(b.store, "me")["feedback"]
    assert (r["state"], r["verdict"], r["may_say_still_wrong"], r["reply"]) == ("act", None, False, None), "no verdict before the case is closed"


def test_my_feedback_newest_first_and_without_a_case():
    b = Board()
    for tid, days in (("a", 2), ("b", 1), ("c", 1)):
        turn(b, tid, days, person="me"), b.add("signals", turn_id=tid, thumb="up" if tid == "a" else "down")
    got = views.my_feedback(b.store, "me")["feedback"]
    assert ids(got, "turn_id") == ["c", "b", "a"] and all(r["case_id"] is None and not r["may_say_still_wrong"] for r in got) and got[2]["status"] != got[1]["status"]


def test_the_case_my_question_went_into():
    b = Board()
    turn(b, "mine", person="me", pattern_key="k")
    mine = {"mine": {"turn_id": "mine", "pattern_key": "k"}}
    old, new = case(b, "other", turn_ids=["other", "mine"], pattern_key="else", opened_at=util.ago(days=3)), case(b, "mine", opened_at=util.ago(days=1))
    case(b, "mine", planted=True)
    assert views._cases_of(b.store, mine, "me")["mine"]["case_id"] == new["case_id"]
    b.store.delete("cases", {"case_id": new["case_id"]})
    assert views._cases_of(b.store, mine, "me")["mine"]["case_id"] == old["case_id"], "found by its members, when nothing else names it"
    b.store.delete("cases", {"case_id": old["case_id"]})
    assert views._cases_of(b.store, mine, "me") == {}


def test_still_wrong_once_for_each_time_it_was_closed():
    b, c = told()
    say = lambda *a: views.still_wrong(b.later().store, "me", "mine", *a)  # noqa: E731
    for bad in (float("nan"), float("inf"), 1.1e15, -1.1e15):
        with pytest.raises(views.NoFigure):
            say("figure", "higher", bad)
    assert views.still_wrong(b.store, "you", "mine", "figure", None, None) is None and b.log("feedback.still_wrong") == []
    r = say("figure", "higher", 1e15)
    now = b.get(c, "cases")
    assert (r["still_wrong"]["about"], r["still_wrong"]["direction"], r["still_wrong"]["expected_value"]) == ("figure", "higher", 1e15) and now["state"] not in outcome.CLOSED and now["reopened"] == 1 and now["turn_id"] == "mine" and not r["may_say_still_wrong"] and "me" not in str(b.log("feedback.still_wrong")[0]["detail"])
    with pytest.raises(ValueError):
        say("figure", "higher", 5.0)
    b.store.update("cases", {"case_id": c["case_id"]}, {"state": "learn", "closed_at": util.iso(util.now() + timedelta(minutes=1))})
    b.later(minutes=5)
    assert say("period", None, None)["still_wrong"]["about"] == "period" and b.get(c, "cases")["reopened"] == 2


def test_what_was_taken_back_from_me():
    b = Board()
    turn(b, "q", 5, person="me")
    for k, (state, who) in enumerate((("notified", "me"), ("acknowledged", "me"), ("awaiting_signoff", "me"), ("notified", "you"))):
        b.add("recalls", recall_id=f"r{k}", case_id="c", turn_id="q" if k else "gone", person_hash=who, state=state, notified_at=util.ago(days=k), wrong_value=1.0, corrected_value=2.0)
    got = views.my_feedback(b.store, "me")["recalls"]
    assert ids(got, "recall_id") == ["r0", "r1"] and [r["question"] for r in got] == [None, "About q?"] and all(r["corrected_value"] is None for r in got), "nobody has shown that this person may see the figure"
    b.add("findings", case_id="c", claim="visibility_full", value={})
    assert [r["corrected_value"] for r in views.my_feedback(b.store, "me")["recalls"]] == [2.0, 2.0] and views.my_feedback(b.store, "me", "q")["recalls"] == []


# ---- operations ----------------------------------------------------------------------------------------------------------------------------------------------
def test_what_ran_and_what_it_cost():
    b = Board()
    for actor, action, cost, days in (("verifier", "agent.run", 0.5, 0), ("verifier", "agent.run", 0.25, 1), ("intake", "intake.run", None, 0), ("x", "case.opened", 1.0, 0), ("old", "agent.run", 9.0, 14.1), ("edge", "agent.run", 2.0, 14)):
        b.add("activity_log", actor=actor, action=action, cost=cost, time=util.ago(days=days), subject="")
    for state in ("active", "active", "retired"):
        b.add("benchmark", state=state)
    set_setting(b.store, "memory.patterns", [1], "x")
    out = views.ops(b.store, b.cfg, Tables(b.cfg, b.store))
    runs = {r["agent"]: r for r in out["agents"]}
    assert (runs["verifier"]["runs"], runs["verifier"]["cost"], runs["verifier"]["last"]) == (2, 0.75, util.iso()) and runs["intake"]["cost"] == 0 and "old" not in runs and "edge" in runs and "x" not in runs and out["agents"][0]["agent"] == "verifier"
    assert len(out["cost"]) == 14 and out["cost"][-1] == {"date": "2026-11-02", "cost": 1.5} and out["cost"][-2]["cost"] == 0.25 and out["cost"][0]["date"] == "2026-10-20" and out["benchmark"] == {"active": 2, "retired": 1} and out["patterns"] == [1] and out["stop_switch"] == {"on": False} and out["activity"][0]["time"] >= out["activity"][-1]["time"]
    for _ in range(90):
        b.add("activity_log", actor="x", action="y", subject="")
    assert len(views.ops(b.store, b.cfg, Tables(b.cfg, b.store))["activity"]) == 80


@pytest.mark.parametrize("decided, sampled, needs, holds, lacks", [(0, 0, 9, ["Not known", "drawn"], ["%"]), (0, 4, 9, ["Not known", "4 verdicts"], ["%"]), (1, 4, 9, ["1 random second look,", "9 more", "5%"], ["looks"]), (30, 40, 0, ["30 random second looks", "it is met", "2 of them", "1.0%", "7.5%"], ["Not known", "more without"])])
def test_how_many_unread_verdicts_are_wrong(decided, sampled, needs, holds, lacks):
    e = {"decided": decided, "sampled": sampled, "needs": needs, "wrong": 2, "rate": 0.03, "low": 0.01, "high": 0.075, "target": 0.05}
    got = views._escapes(e)
    assert all(h in got["sentence"] for h in holds) and not any(x in got["sentence"] for x in lacks) and {k: got[k] for k in e} == e
