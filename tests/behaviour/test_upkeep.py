"""What runs between cases: the hourly check that the records agree, the living benchmark, the forecast, the pulse and the copies.
Each rule is met with the record that breaks it, the one beside it that does not, and the one that is too young to judge."""
from datetime import timedelta
from types import SimpleNamespace as NS

import pytest

from board import cases
from core import approvals, backup, benchmark, controls, living, privacy, reconcile, util
from core.log import set_setting, setting
from core.platform import TRANSIENT, Asked, Verified
from tests.behaviour.desk import BASE, START, Board


def checked(b, **flags):
    return reconcile.run(b.store, b.cfg.with_overrides({"features": {"clustering": False, **flags}}), None)


def hour(b):
    return b.later(hours=1)


def test_two_verdicts_in_force():
    b = Board()
    c, d, e = b.case("review"), b.case("review"), b.case("review")
    for case, gaps in ((c, (0, 1, 1)), (d, (0,))):
        for m in gaps:
            last = b.later(minutes=m).add("verdicts", case_id=case["case_id"], verdict="ai_wrong", superseded=False)
        newest = last if case is c else newest
    hour(b)
    for _ in range(2):
        b.add("verdicts", case_id=e["case_id"], verdict="ai_wrong", superseded=False)
    out = checked(b)
    assert out["repaired"] == {"a_verdict_replaces_the_one_before": 1} and out["broken"] == {} and [v["verdict_id"] for v in b.store.select("verdicts", {"case_id": c["case_id"], "superseded": False})] == [newest["verdict_id"]] and b.store.count("verdicts", {"case_id": e["case_id"], "superseded": False}) == 2 and b.log("reconcile.repaired")[0]["detail"] == {"subjects": [c["case_id"]], "count": 1}
    assert checked(b)["repaired"] == {} and setting(b.store, "reconcile.last")["at"] == util.iso()


def test_a_decision_the_log_does_not_know():
    b = Board()
    c = b.case("prove")
    made = lambda f, decision="approved", mode="manual": b.add("approvals", fix_id=f["fix_id"], decision=decision, mode=mode, approver="ann")  # noqa: E731
    lost, kept, back, auto, gone = (b.fix(c, state=s) for s in ("approved", "approved", "awaiting_approval", "approved", "rejected"))
    first = made(lost), made(kept), made(back), made(auto, mode="auto"), made(gone, "rejected")
    b.later(), b.add("activity_log", action="fix.approved", subject=kept["fix_id"]), b.add("approvals", fix_id="no such fix", decision="approved", mode="manual")
    assert checked(b)["repaired"] == {}, "too young to judge"
    hour(b)
    assert checked(b)["repaired"] == {"a_decision_is_in_the_log": 2} and {a["subject"] for a in b.log("fix.approved")} == {lost["fix_id"], kept["fix_id"]} and b.log("fix.rejected")[0]["detail"]["decided_at"] == first[4]["time"] and b.log("fix.approved", lost["fix_id"])[0]["detail"]["recorded_late"] is True and b.log("fix.approved", lost["fix_id"])[0]["actor"] == "ann"
    assert checked(b)["repaired"] == {}


def test_what_was_sent_is_entered():
    b = Board()
    c = b.case("close")
    rec = b.add("recalls", case_id=c["case_id"], turn_id="t", state="awaiting_signoff")
    a = b.fix(c, "recall_notice", "handed_off", handed_off_at=util.iso(), undo={"recall_id": rec["recall_id"]}, approver="ann", handoff_ref="r")
    o = b.fix(c, "ontology_page", "watching", handed_off_at=util.iso(), undo={"recall_id": rec["recall_id"]})
    b.fix(c, "ontology_page", "confirmed", handed_off_at=util.ago(days=9)), b.fix(c, "reply", "approved", handed_off_at=util.iso())
    b.add("activity_log", action="fix.handed_off", subject=o["fix_id"])
    hour(b), b.fix(c, "reply", "handed_off", handed_off_at=util.iso())
    assert checked(b)["repaired"]["what_was_sent_is_on_record"] == 2 and [x["detail"]["ref"] for x in b.log("fix.handed_off", a["fix_id"])] == ["r"]
    r = b.get(rec, "recalls")
    assert (r["state"], r["signed_off_by"], r["notified_at"]) == ("notified", "ann", util.iso(START)) and len(b.log("fix.handed_off")) == 2


def test_a_recall_nobody_can_sign():
    b = Board()
    c, busy = b.case("prove"), b.case("prove")
    lone, two, late, held = (b.add("recalls", case_id=x["case_id"], turn_id="t", state="awaiting_signoff") for x in (c, c, c, busy))
    b.add("turns", turn_id="t", question="What was net revenue?"), b.add("work", subject=busy["case_id"], state="leased", lease_until=util.iso(START + timedelta(hours=9)), lease_owner="x")
    one, spare = (b.fix(c, "recall_notice", "drafted", undo={"recall_id": two["recall_id"]}) for _ in range(2))
    b.fix(c, "recall_notice", "awaiting_approval", undo={"recall_id": late["recall_id"]})
    hour(b), b.add("recalls", case_id=c["case_id"], turn_id="t", state="awaiting_signoff")
    checked(b)
    mine = {r["recall_id"]: [f for f in b.store.select("fixes", {"type": "recall_notice"}) if (f["undo"] or {}).get("recall_id") == r["recall_id"]] for r in b.store.select("recalls")}
    assert [len(mine[r["recall_id"]]) for r in (lone, two, late, held)] == [1, 1, 1, 0] and mine[two["recall_id"]][0]["fix_id"] == one["fix_id"] and mine[two["recall_id"]][0]["state"] != "drafted" and sum(len(v) for v in mine.values()) == 3


def test_a_fix_that_did_not_help():
    b = Board()
    def made(state="close", helped=False, reopened_at=None, fixed="confirmed", log=None):
        c = b.case(state, reopened_at=reopened_at)
        b.fix(c, state=fixed, handed_off_at=util.ago(days=3), watch_until=util.ago(days=1), watch_result={"helped": helped, "before": 0.5})
        if log:
            b.add("activity_log", action="case.reopened", subject=c["case_id"], time=log)
        return c["case_id"]
    bad, learned = made(), made("learn")
    made(helped=True), made(helped=None), made("act"), made(reopened_at=util.ago(days=2)), made(log=util.ago(hours=5)), made(fixed="reverted")
    again = made(reopened_at=util.ago(days=5), log=util.ago(days=2))
    assert checked(b)["repaired"]["a_fix_that_did_not_help_reopens_its_case"] == 3 and {c["case_id"] for c in b.store.select("cases", {"reopened": 1})} == {bad, learned, again}


def test_cases_that_could_move():
    b = Board()
    def made(state, *fixes, work="done", seen=True, planted=False):
        c = b.case(state, planted=planted)
        for t, s, *w in fixes:
            b.fix(c, t, s, watch_result=w[0] if w else None)
        if work:
            b.add("work", subject=c["case_id"], state=work, seen=f"{state}@{c['updated_at']}" if seen else "other")
        return c["case_id"]
    sent, draft, wait, no = ("ontology_page", "handed_off"), ("ontology_page", "drafted"), ("ontology_page", "awaiting_approval"), ("ontology_page", "rejected")
    yes = [made("open"), made("act"), made("close"), made("prove", draft, wait), made("prove", ("agent_instruction", "proving")), made("prove", no), made("prove", sent, ("reply", "drafted")), made("prove", sent, ("reply", "handed_off")), made("prove", sent), made("prove", sent, ("ontology_page", "confirmed", {"helped": False}), ("ontology_page", "reverted"))]
    made("open", work=None), made("open", work="queued"), made("open", seen=False), made("close", planted=True), made("prove", wait), made("prove", sent, ("reply", "awaiting_approval")), made("prove", sent, wait, ("reply", "drafted")), made("review"), made("prove", ("follow_up", "drafted"), wait), made("prove", ("recall_notice", "drafted"), wait)
    hour(b), made("open")
    got = list(reconcile._Run(b.store, b.cfg, None).cases_move_on())
    assert [s for s, _ in got] == yes
    got[0][1]()
    assert "queued" in {w["state"] for w in b.store.select("work", {"subject": yes[0]})}


def test_clusters_follow_their_cases():
    b = Board(clustering=True)
    shut, live, new, planted = b.case("close"), b.case("act"), b.case("act"), b.case("act", planted=True)
    for c in (shut, live):
        b.add("clusters", case_id=c["case_id"], open=True)
    b.case("act", opened_at=util.ago(days=3)), hour(b)
    young = b.case("act"), b.case("close")
    b.add("clusters", case_id=young[1]["case_id"], open=True)
    rule = lambda flag: [s for s, _ in reconcile._Run(b.store, b.cfg.with_overrides({"features": {"clustering": flag}}), None).open_cases_can_be_joined()]  # noqa: E731
    want = [new["case_id"]] if cases.wants_cluster(b.store, new) else []
    assert rule(False) == [shut["case_id"]] and rule(True) == [shut["case_id"], *want]
    checked(b)
    assert b.store.select("clusters", {"case_id": shut["case_id"]})[0]["open"] is False and planted["planted"] is True


def test_a_send_nobody_settled_raises_one_alert_a_day():
    b = Board()
    c = b.case("prove")
    f = b.fix(c, state="sending", undo={"sending_since": util.ago(minutes=61)})
    b.fix(c, state="sending", undo={"sending_since": util.ago(minutes=60)}), b.fix(c, state="sending", undo=None)
    for hours, alerts in ((0, 1), (1, 1), (24, 2)):
        b.later(hours=hours)
        out = checked(b)
        assert out["broken"]["no_send_is_left_undecided"][0] == f["fix_id"] and len(b.alerts("invariant_broken")) == alerts and (b.alerts("invariant_broken")[0]["subject"] if "subject" in b.alerts("invariant_broken")[0] else f["fix_id"]) == f["fix_id"]
    b.store.update("fixes", {"state": "sending"}, {"state": "check_at_target"})
    assert checked(b)["broken"] == {} and setting(b.store, "reconcile.last")["told"] == {}


def test_what_could_not_be_looked_at_is_not_called_right(monkeypatch):
    b = Board()
    f = b.fix(b.case("prove"), state="sending", undo={"sending_since": util.ago(hours=2)})
    checked(b)
    def away(self):
        raise (TRANSIENT[0] if isinstance(TRANSIENT, tuple) else TRANSIENT)("x")
    monkeypatch.setattr(reconcile._Run, "no_send_is_left_undecided", away)
    out = checked(b)
    assert out["unchecked"] == ["no_send_is_left_undecided"] and out["broken"] == {"no_send_is_left_undecided": [f["fix_id"]]} and len(b.alerts("invariant_broken")) == 1


def test_whether_the_check_itself_runs():
    b = Board()
    assert not reconcile.overdue(b.store)
    checked(b)
    assert not reconcile.overdue(b.later(hours=3).store) and reconcile.overdue(b.later(seconds=1).store)


# ---- the living benchmark -------------------------------------------------------------------------------------------------------
class Checker:
    """A checker with a figure for each question: a number, or why there is none."""
    def __init__(self, **says):
        self.says, self.asked = says, []

    def resolve(self, turns):
        return Asked(turns[-1]["question"])

    def verify(self, question, at=None, want=None):
        self.asked.append(question)
        x = next((v for k, v in self.says.items() if k in question), None)
        if isinstance(x, Exception):
            raise x
        return Verified(value=x, cost=0.5) if isinstance(x, (int, float)) else x if isinstance(x, Verified) else Verified(value=None, reason=x or "no_route", cost=0.5)


def item(b, word, value=100.0, days=8, **kw):
    return b.add("benchmark", question=f"What was {word}?", pattern_key=word, verified_value=value, last_verified=util.ago(days=days) if days is not None else None, **{"state": "active", "time_sensitive": False, **kw})


def test_items_are_checked_again():
    b = Board()
    rows = {w: item(b, w, **kw) for w, kw in {"same": {}, "near": {"value": 101.0}, "moved": {"value": 50.0}, "gone": {}, "failed": {}, "fresh": {"days": 6}, "edge": {"days": 7}, "dated": {"days": 0, "time_sensitive": True}, "never": {"days": None}, "off": {"state": "retired"}}.items()}
    p = Checker(same=100.0, near=100.0, moved=100.0, gone="no_route", failed="route_failed", edge=100.0, dated=100.0, never=100.0, fresh=7.0, off=7.0)
    out = benchmark.reverify(b.store, b.cfg, p)
    now = {w: b.get(r, "benchmark") for w, r in rows.items()}
    assert out == {"checked": 8, "moved": 1, "retired": 1, "unsettled": 1} and {w for w, r in now.items() if r["state"] == "retired"} == {"gone", "off"} and (now["moved"]["verified_value"], now["fresh"]["verified_value"], now["near"]["verified_value"]) == (100.0, 100.0, 100.0)
    assert now["failed"]["last_verified"] == util.ago(days=8) and now["never"]["last_verified"] == util.iso() and b.log("benchmark.reverify")[0]["cost"] == 4.0
    assert benchmark.reverify(b.store, b.cfg, p, max_age_days=5)["checked"] == 3, "the fresh one, the dated one, the one that failed"


def test_a_checker_that_can_do_nothing_retires_nothing():
    for more in ({}, {"failed": "route_failed"}):
        b = Board()
        rows = [item(b, w) for w in ("gone", "gone too", *more)]
        out = benchmark.reverify(b.store, b.cfg, Checker(gone="no_route", **more))
        assert (out["retired"], out["kept"], out["checked"]) == (0, 2, len(rows)) and all(b.get(r, "benchmark")["state"] == "active" for r in rows)
    b = Board()
    item(b, "same"), controls.set_stop(b.store, True, "ann", "why it is so")
    assert benchmark.reverify(b.store, b.cfg, Checker(same=1.0))["checked"] == 0
    real = type(b.cfg)({**b.cfg.data, "deployment": {**b.cfg.data["deployment"], "mode": "databricks"}})
    assert "skipped" in benchmark.reverify(b.store, real, Checker()) and "skipped" in benchmark.harvest(b.store, real, Checker()) and [benchmark.can_check(real.with_overrides({"features": {f: True}})) for f in ("genie_code_task", "metric_view_verifier", "outbound")] == [True, True, False]


def test_one_item_by_itself():
    b = Board()
    a, c = item(b, "gone"), item(b, "other")
    assert benchmark.refresh(b.store, b.cfg, Checker(gone="no_number"), a, retire=False)[0] == "retired" and b.get(a, "benchmark")["state"] == "active" and benchmark.refresh(b.store, b.cfg, Checker(gone="no_number"), a)[0] == "retired" and b.get(a, "benchmark")["state"] == "retired"
    far = Checker(other=Verified(value=5.0, period_start="2026-09-01", cost=0.0))
    far.resolve = lambda turns: Asked("q", window_start="2026-10-01")
    assert benchmark.refresh(b.store, b.cfg, far, c)[0] == "unsettled" and b.get(c, "benchmark")["verified_value"] == 100.0


@pytest.mark.parametrize("want, got, yes", [({}, {}, True), ({"segment": "EMEA"}, {"segment": "emea"}, True), ({"segment": "EMEA"}, {"segment": "APAC"}, False), ({"segment": "EMEA"}, {}, True), ({}, {"segment": "x"}, True), ({"window_start": "2026-10-01"}, {"period_start": "2026-10-02"}, False), ({"window_end": "2026-10-01"}, {"period_end": "2026-10-02"}, False), ({"window_end": "2026-10-01"}, {"period_start": "2026-10-02"}, True)])
def test_whether_the_check_measured_what_was_asked(want, got, yes):
    assert benchmark.same_request(Asked("q", **want), Verified(value=1.0, **got)) is yes


def test_an_item_is_written_once():
    b = Board()
    one = benchmark.add(b.store, "What was net revenue last month?", 5.0, "thumbs_up", ["a.b"])
    b.later(days=1)
    b.store.update("benchmark", {"benchmark_id": one}, {"state": "retired"})
    assert benchmark.add(b.store, "What was net revenue last month?", 6.0, "expert") == one
    r, = b.store.select("benchmark")
    assert (r["verified_value"], r["state"], r["source"], r["last_verified"], r["time_sensitive"], r["assets"], r["pattern_key"]) == (6.0, "active", "expert", util.iso(), True, ["a.b"], privacy.key(r["question"]))
    assert benchmark.add(b.store, "", 5.0, "x") is None and benchmark.add(b.store, "What was gross margin in Q3?", None, "x") is None and b.store.count("benchmark") == 1
    benchmark.add(b.store, "What was gross margin in March 2026?", 0.0, "x")
    assert [x["time_sensitive"] for x in b.store.select("benchmark", {"verified_value": 0.0})] == [False] and [bool(benchmark.RELATIVE.search(q)) for q in ("Sales YTD", "lastly", "sales in the past week", "past")] == [True, False, True, True]


def test_answers_people_liked_become_items():
    b = Board()
    def asks(tid, question, answer, thumb="up", key=None, minute=0):
        b.add("turns", turn_id=tid, question=question, answer=answer, conversation_id=tid, time=util.iso(START - timedelta(minutes=minute)), pattern_key=key or privacy.key(question), cited_assets=["a.b"], person_hash="p")
        b.add("signals", turn_id=tid, thumb=thumb)
    asks("right", "What was net revenue in March 2026?", "Net revenue was 100."), asks("wrong", "What was order count in March 2026?", "There were 70 orders.", minute=1), asks("words", "Who owns net revenue?", "Finance does.", minute=2), asks("down", "What was churn in March 2026?", "It was 5.", thumb="down")
    asks("no", "What was gross margin in March 2026?", "It was 55.", minute=3), asks("private", "What did john.doe@example.com spend?", "It was 100.", minute=4), asks("twice", "What was net revenue in March 2026?", "Net revenue was 100.", minute=5)
    out = benchmark.harvest(b.store, b.cfg, Checker(revenue=100.0, count=100.0, margin="no_route", spend=100.0, churn=5.0))
    assert out == {"considered": 3, "added": 1, "disagreed": 1, "not_compared": 1} and [(r["question"], r["verified_value"], r["source"], r["assets"]) for r in b.store.select("benchmark")] == [("What was net revenue in March 2026?", 100.0, "thumbs_up", ["a.b"])] and b.log("benchmark.harvest")[0]["cost"] == 1.5
    assert benchmark.harvest(b.store, b.cfg, Checker(revenue=100.0), limit=1)["considered"] == 1 and benchmark.harvest(b.store, b.cfg, Checker(), limit=0)["considered"] == 0


@pytest.mark.parametrize("text, value, unit, agrees", [("It was 100.", 100.0, None, True), ("It was 101.9.", 100.0, None, True), ("It was 103.", 100.0, None, False), ("It was 12.5%.", 0.125, "fraction", True), ("It was 0.5%.", 0.5, None, None), ("It was 100.", 100000.0, None, None), ("It was high.", 100.0, None, None), ("It was 100.", None, None, None)])
def test_an_answer_beside_a_check(text, value, unit, agrees):
    got = benchmark.compared(BASE, Asked("What was the rate?"), text, Verified(value=value, unit=unit))
    assert got[0] is agrees
    if text == "It was 100." and value == 100000.0:
        assert benchmark.compared(BASE, Asked("What was the rate?"), text, Verified(value=value), scale_is_wrong=True)[0] is False


# ---- what runs between cases -----------------------------------------------------------------------------------------------------------
class Quiet:
    """A platform with a change feed and a pulse."""
    def __init__(self, changes=(), pulse=None):
        self.feed, self.says, self.since = list(changes), pulse if pulse is not None else {}, None

    def changes(self, since):
        self.since = since
        return self.feed

    def pulse(self):
        if isinstance(self.says, Exception):
            raise self.says
        return self.says


def test_which_domain_is_likely_to_fail():
    b = Board()
    for asset, domain, trend, trust, days in (("a", "sales", -0.9, 0.1, 2), ("a", "sales", -0.1, 0.8, 0), ("b", "sales", 0.1, 0.6, 0), ("c", None, 0.5, 1.0, 0), ("d", "hr", -0.2, 0.7, 0), ("e", "ops", None, None, 0)):
        b.add("asset_trust", asset=asset, domain=domain, trend=trend, trust=trust, computed_at=util.ago(days=days))
    set_setting(b.store, "planned_changes", [{"asset": "a"}, {"asset": "zz"}], "x")
    p = Quiet([{"asset": "a", "change_type": "schema"}, {"asset": "a", "change_type": "data_update"}, {"asset": "b"}, {"asset": "zz", "change_type": "schema"}])
    out = {d["domain"]: d for d in living.forecast(b.store, b.cfg, p)}
    assert p.since == util.ago(days=7) and out["sales"] == {"domain": "sales", "assets": 2, "trend": 0.0, "trust": 0.7, "recent_changes": 2, "planned_changes": 1, "risk": 0.76, "level": "high"}
    assert (out["unknown"]["risk"], out["unknown"]["level"]) == (0.0, "low") and (out["hr"]["risk"], out["hr"]["level"]) == (0.68, "high") and (out["ops"]["risk"], out["ops"]["level"]) == (0.6, "high") and [d["domain"] for d in living.forecast(b.store, b.cfg, p)] == ["sales", "hr", "ops", "unknown"]
    b = Board()
    b.add("asset_trust", asset="a", domain="x", trend=0.0, trust=0.4, computed_at=util.iso()), b.add("asset_trust", asset="b", domain="y", trend=-1.0, trust=0.0, computed_at=util.iso()), b.add("asset_trust", asset="c", domain="z", trend=-0.14, trust=1.0, computed_at=util.iso())
    assert {d["domain"]: (d["risk"], d["level"]) for d in living.forecast(b.store, b.cfg, Quiet())} == {"x": (0.36, "medium"), "y": (1.0, "high"), "z": (0.35, "medium")}


def test_what_it_did_for_people():
    b = Board()
    for k, (days, sat, thumb, tier) in enumerate(((1, 0.7, "up", 2), (1, 0.69, "up", 1), (30, 0.9, "down", 3), (31, 0.9, "up", 3))):
        t = b.add("turns_redacted", time=util.ago(days=days), question="q", person_hash="p")["turn_id"]
        b.add("scores", turn_id=t, satisfaction=sat), b.add("signals", turn_id=t, thumb=thumb, impact_tier=tier)
    b.add("activity_log", action="x", subject="", cost=1.0, time=util.ago(days=1)), b.add("activity_log", action="x", subject="", cost=5.0, time=util.ago(days=31))
    for state, days in (("notified", 1), ("acknowledged", 1), ("awaiting_signoff", 1), ("notified", 31)):
        b.add("recalls", case_id="c", turn_id="t", state=state, notified_at=util.ago(days=days) if state != "awaiting_signoff" else None)
    settled = lambda state="learn", planted=False, **v: b.verdict(b.case(state, planted=planted), **v)  # noqa: E731
    settled(), settled("close"), settled("act"), settled(planted=True), settled(reviewer="ann"), settled(verdict="unresolved"), settled(created_at=util.ago(days=31)), settled(superseded=True)
    out = living.value(b.store, b.cfg)
    assert out == {"days": 30, "turns": 3 + 8, "trusted_answers": 2, "spend": 1.0, "cost_per_trusted_answer": 0.5, "recall_notices_sent": 2, "recall_notices_read": 1, "decisions_protected": 2, "recalls_pending": 1, "settled_without_analyst": 2, "valued_answers": 1}
    assert living.value(Board().store, BASE)["cost_per_trusted_answer"] is None and living.value(b.store, b.cfg, days=0.5)["spend"] == 0


SOURCES = {k: {"location": f"src.{k}"} for k in ("traces", "annotations", "audit", "table_changes")}


def test_the_pulse():
    b = Board()
    cfg, away = b.cfg.with_overrides({"sources": SOURCES}), set()
    def count(loc):
        if loc in away:
            raise OSError("x")
        return 1234
    b.store.count_source = count
    b.add("activity_log", action="intake.run", subject="", time=util.ago(hours=25.9))
    out = living.pulse(b.store, cfg, Quiet(pulse={"genie": {"ok": False, "detail": "x"}}))
    assert out["ok"] and not out["safe_mode"] and out["checks"]["source.traces"] == {"ok": True, "detail": "1,234 rows readable", "critical": True} and out["checks"]["platform.genie"]["critical"] is False and out["checks"]["intake.fresh"]["ok"] and out["spend_cap"] == cfg.get("budget.rerun_spend_cap_per_day") and not out["stopped"]
    assert living.pulse(b.later(hours=0.2).store, cfg, Quiet())["checks"]["intake.fresh"]["ok"] is False
    away.update({"src.audit", "src.table_changes"})
    assert living.pulse(b.store, cfg, Quiet(pulse=OSError("x")))["ok"] and living.pulse(b.store, cfg, Quiet(pulse=OSError("x")))["checks"]["platform"]["ok"] is False
    away.add("src.annotations")
    out = living.pulse(b.store, cfg, Quiet())
    assert (out["ok"], out["safe_mode"], controls.safe_mode(b.store)) == (False, True, True) and "source.annotations" in b.alerts("safe_mode")[0]["message"] and "audit" not in b.alerts("safe_mode")[0]["message"]
    living.pulse(b.store, cfg, Quiet())
    assert len(b.alerts("safe_mode")) == 1
    away.clear()
    assert living.pulse(b.store, cfg, Quiet())["safe_mode"] is False
    controls.set_safe_mode(b.store, True, "ann", "why it is so")
    assert living.pulse(b.store, cfg, Quiet())["safe_mode"] is True, "a person switched it on"
    b = Board()
    out = living.pulse(b.store, b.cfg.with_overrides({"sources": {**SOURCES, "traces": {"location": " "}, "audit": {"location": ""}}}), Quiet())["checks"]
    assert (out["source.traces"]["ok"], out["source.audit"]["ok"], out["intake.fresh"]["ok"]) == (False, True, False)


def test_a_question_that_matches_an_open_problem():
    q = "What was net revenue for EMEA last month?"
    def asked(question=q, fixes=(), **case):
        b = Board()
        c = b.case(**{"state": "act", "cause": "ai_wrong", "pattern_key": privacy.key(q), **case})
        for t, s in fixes:
            b.fix(c, t, s)
        out = living.known_issue(b.store, b.cfg, question)
        assert b.log("known_issue.lookup")[0]["detail"] == {"matched": out["known_issue"]}
        return out
    plain = asked()
    assert (plain["known_issue"], plain["kind"], plain["match"]) == (True, "ai_wrong", 1.0)
    assert asked(fixes=[("ontology_page", "handed_off")])["advice"] != plain["advice"] == asked(fixes=[("ontology_page", "approved"), ("reply", "handed_off")])["advice"]
    told = asked(cause="data_wrong", fixes=[("data_incident", "watching")])["advice"]
    assert told.startswith(asked(cause="data_wrong")["advice"]) and told != asked(cause="data_wrong")["advice"] and asked(cause="org_disagrees", fixes=[("decision_brief", "handed_off")])["advice"] == asked(cause="org_disagrees")["advice"]
    assert not asked(cause="belief_wrong")["known_issue"] and not asked(planted=True)["known_issue"] and not asked(state="learn")["known_issue"] and asked(state="learn", cause="data_wrong")["known_issue"] and not asked("How many people were hired?")["known_issue"] and not asked("")["known_issue"]
    b = Board()
    b.case(cause="ai_wrong", pattern_key=privacy.key(q), updated_at=util.ago(days=2)), b.case(cause="data_wrong", pattern_key=privacy.key(q), updated_at=util.ago(days=1)), b.case(cause="org_disagrees", pattern_key=privacy.key(q), updated_at=util.ago(days=3))
    assert living.known_issue(b.store, b.cfg, q)["kind"] == "data_wrong"
    near = next((x for x in ("What was net revenue for EMEA and APAC last month?", "What was the total net revenue for EMEA?") if 0.75 <= util.similarity(privacy.key(x), privacy.key(q)) < 1), None)
    if near:
        assert 0.75 <= asked(near)["match"] < 1


def test_two_rule_sets_on_old_cases():
    from rules import engine
    b = Board()
    rules = engine.active_rules(b.store)
    def old(verdict, outcome, n=1, rule="r", findings=True):
        for _ in range(n):
            c = b.case("learn")
            if findings:
                b.add("findings", case_id=c["case_id"], agent="verifier", claim="answer_correct", value={"verified_value": 1.0, "answer_value": 1.0}, confidence=0.95)
            b.verdict(c, verdict, None, review_outcome=outcome, rule=rule)
    fine = engine.decide([{"finding_id": "f", "agent": "verifier", "claim": "answer_correct", "value": {"verified_value": 1.0, "answer_value": 1.0}, "confidence": 0.95}], rules)["verdict"]
    old(fine, "confirmed", 9), old("org_disagrees", None), old("unresolved", "overturned")
    blank = {**rules, "version": "blank", "rules": {"only": {"needs": ["answer_correct"], "verdict": "data_wrong"}}, "order": ["only"]}
    out = living.champion_challenger(b.store, rules, blank)
    assert (out["cases"], out["champion"]["agree"], out["challenger"]["agree"], out["challenger"]["rate"], out["promote"], len(out["changed"])) == (9, 0, 9, 1.0, False, 9) and out["changed"][0]["challenger"] == fine and out["champion"]["version"] == "blank"
    old("unresolved" if fine != "unresolved" else "ai_wrong", None, rule="human_review")
    out = living.champion_challenger(b.store, rules, blank)
    assert (out["cases"], out["challenger"]["agree"], out["challenger"]["rate"], out["promote"]) == (10, 9, 0.9, True) and living.champion_challenger(b.store, rules)["promote"] is False and len(b.log("challenger.run")) == 3
    assert living.champion_challenger(Board().store, rules)["challenger"]["rate"] == 0


# ---- copies ---------------------------------------------------------------------------------------------------------------------------------------
def test_which_copies_are_kept():
    b = Board()
    b.case()
    first = backup.backup(b.store, b.cfg)
    assert first["tables"] == len(backup.tables()) and first["rows"] == sum(b.store.count(t) for t in backup.tables()) - b.store.count("activity_log", {"action": "backup.made"}) and "spans" not in backup.tables() and "fixes" in backup.tables() and first["removed"] == 0
    ids = [first["backup_id"]]
    for _ in range(9):
        b.later(days=0.5)
        ids.append(backup.backup(b.store, b.cfg)["backup_id"])
    assert [x["backup_id"] for x in backup.listing(b.store)] == ids[:2:-1], "seven, the newest first"
    b.later(days=8)
    assert backup.clear(b.store, b.cfg) == 6 and [x["backup_id"] for x in backup.listing(b.store)] == [ids[-1]] and all(x["detail"]["complete"] for x in b.log("backup.removed"))
    b.later(days=90)
    assert backup.clear(b.store, b.cfg) == 1 and backup.listing(b.store) == []


def test_a_copy_cut_short():
    b = Board()
    real, b.store.copy_add = b.store.copy_add, lambda *a, **k: (_ for _ in ()).throw(OSError("x"))
    with pytest.raises(OSError):
        backup.backup(b.store, b.cfg)
    assert b.store.copies() == {} and b.log("backup.made") == []
    b.store.copy_add = real
    part = "b" + util.now().strftime("%Y%m%d%H%M%S") + "abcd"
    b.store.copy_out(part, ["fixes"]), b.store.copy_out("somebodyelses", ["fixes"])
    assert backup.listing(b.store) == [] and backup.clear(b.later(hours=6).store, b.cfg) == 0 and backup.clear(b.later(seconds=1).store, b.cfg) == 1 and list(b.store.copies()) == ["somebodyelses"] and b.log("backup.removed")[0]["detail"]["complete"] is False
    with pytest.raises(backup.RestoreError):
        backup.restore(b.store, b.cfg, part)


def test_what_a_restore_does_with_sends():
    b = Board(auto_mode=True)
    c, d = b.case("prove"), b.case("prove")
    made = {n: b.fix(c, t, s) for n, t, s in (("page", "ontology_page", "awaiting_approval"), ("reply", "reply", "awaiting_approval"), ("ok", "ontology_page", "approved"), ("fail", "reply", "failed"), ("wait", "reply", "awaiting_approval"), ("done", "reply", "handed_off"))}
    taken = b.fix(d, "ontology_page", "watching", handoff_ref="old")
    set_setting(b.store, "features", {"outbound": True, "clustering": True}, "x"), set_setting(b.store, "gone", 5, "x"), set_setting(b.store, "kept", 1, "x"), set_setting(b.store, "intake.watermark.traces", "2026-11-01T00:00:00Z", "x")
    b.add("work", subject=c["case_id"], state="leased", lease_owner="x", attempts=3, lease_until=util.iso())
    copy = backup.backup(b.store, b.cfg)["backup_id"]
    b.later(hours=1)
    b.add("activity_log", action="fix.sent", subject=made["page"]["fix_id"], detail={"ref": "r1", "undo": {"row": 1}}), b.add("activity_log", action="fix.handed_off", subject=made["reply"]["fix_id"], detail={"ref": "r2"}), b.add("activity_log", action="fix.sent", subject="never heard of", detail={}), b.add("activity_log", action="fix.rolled_back", subject=taken["fix_id"], detail={"undone_at_target": True}), b.add("activity_log", action="pipeline.run", subject="")
    b.store.update("cases", {"case_id": d["case_id"]}, {"state": "close"})
    set_setting(b.store, "features", {"outbound": True, "clustering": False}, "x"), b.store.delete("settings", {"key": "gone"}), set_setting(b.store, "kept", 2, "x"), set_setting(b.store, "intake.watermark.traces", util.iso(), "x"), set_setting(b.store, "intake.watermark.audit", util.iso(), "x"), b.store.delete("cases", {"case_id": c["case_id"]})
    out = backup.restore(b.store, b.cfg, copy, "ann")
    now = {n: b.get(f) for n, f in made.items()} | {"taken": b.get(taken)}
    assert {n: f["state"] for n, f in now.items()} == {"page": "watching", "reply": "handed_off", "ok": "check_at_target", "fail": "check_at_target", "wait": "awaiting_approval", "done": "handed_off", "taken": "reverted"}
    assert (now["page"]["handoff_ref"], now["page"]["undo"], now["page"]["handed_off_at"], now["page"]["watch_until"]) == ("r1", {"row": 1}, util.iso(START + timedelta(hours=1)), util.iso(START + timedelta(hours=1, days=BASE.threshold("watch_days", 14)))) and now["reply"]["handoff_ref"] == "r2" and now["reply"]["watch_until"] is None and now["taken"]["undo"]["undone_at_target"] is True and not now["wait"]["reason"]
    assert b.store.get("cases", d["case_id"])["state"] == "review" and b.store.get("cases", c["case_id"]) and (out["marked_as_sent"], out["rolled_back"], sorted(out["check_at_target"]), out["look_before_approving"], out["sent_but_no_longer_on_record"]) == ([made["page"]["fix_id"], made["reply"]["fix_id"]], [taken["fix_id"]], sorted([made["ok"]["fix_id"], made["fail"]["fix_id"]]), [], ["never heard of"])
    assert setting(b.store, "gone") == 5 and setting(b.store, "kept") == 2 and setting(b.store, "intake.watermark.traces") == "2026-11-01T00:00:00Z" and setting(b.store, "intake.watermark.audit") is None and setting(b.store, "features") == {"outbound": True, "clustering": False, "auto_mode": False} and out["settings_put_back"] == ["gone"] and out["switched_off"] == ["auto_mode", "clustering"]
    w, = b.store.select("work", {"subject": c["case_id"]})
    assert (w["state"], w["lease_owner"], w["attempts"]) == ("queued", None, 0) and controls.stopped(b.store) and setting(b.store, "recovery")["on"] is True and b.log("backup.restored", copy)


def test_a_restore_where_the_log_is_lost():
    for quiet in (False, True):
        b = Board()
        f, g = b.fix(b.case("prove"), state="awaiting_approval"), b.fix(b.case("prove"), state="rejected")
        copy = backup.backup(b.store, b.cfg)["backup_id"]
        b.add("activity_log", action="intake.run", subject="", time=util.iso())
        if quiet:
            b.later(hours=2, seconds=1)
        else:
            b.store._db.execute("DELETE FROM activity_log WHERE action = 'backup.made'")
        out = backup.restore(b.store, b.cfg, copy)
        assert out["look_before_approving"] == [f["fix_id"]] and b.get(f)["reason"] == backup.MAYBE_SENT and not b.get(g)["reason"]


