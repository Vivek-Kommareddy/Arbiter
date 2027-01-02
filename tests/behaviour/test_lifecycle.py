"""The nine states: what moves a case on, what stops it, and what is left on record at each stop."""
import json

import pytest

from agents.steward import agent as steward
from core import approvals, breaker, controls, pipeline, queue, util
from core.config import Config
from core.log import set_setting
from core.platform import LostLease, QuestionContext, Unavailable
from core.store import StoreUnavailable
from tests.behaviour.desk import WHO, Board
from tests.behaviour.desk import Target as Outbound


class Target(Outbound):
    """A platform that says as little as it may, and counts what it is asked."""
    def __init__(self, cfg, store):
        from core.platform import Platform
        super().__init__()
        self.base, self.calls, self.context = Platform(cfg, store), [], QuestionContext()

    def describe(self, question):
        self.calls.append(question)
        return self.context

    def __getattr__(self, name):
        return getattr(self.base, name)


@pytest.fixture()
def b():
    b = Board()
    b.target = Target(b.cfg, b.store)
    breaker.use(b.store, b.cfg)
    return b


def asked(b, state, question="What was net revenue for EMEA last month?", **kw):
    c = b.case(state, question=question, **kw)
    b.add("turns", turn_id=c["turn_id"], question=question, answer="$5", time=util.iso(), person_hash="p", conversation_id="c", cited_assets=["main.sales.orders"])
    return c


def failed(b, c):
    """A question that ended in the same error each time: the plainest way to go wrong as an earlier case did."""
    b.store.update("turns", {"turn_id": c["turn_id"]}, {"status": "error", "error": "PERMISSION_DENIED"})
    return c


def step(b, c, name=None):
    return pipeline.STEPS[name or c["state"]](b.store, b.cfg, b.target, b.get(c, "cases"))


def decided(monkeypatch, **v):
    verdict = {"verdict": "ai_wrong", "sub_cause": "wrong_source", "confidence": 0.9, "rule": "r1", "rules_version": "v", "precedents": [], "support": {"for": ["x"], "against": []}, "needs_review": False, "review_reasons": [], "contributing": [], "basis": "experiment", **v}
    monkeypatch.setattr(pipeline.engine, "decide", lambda *a, **k: dict(verdict))


# ---- walking a case ---------------------------------------------------------------------------------------------
def test_a_case_goes_on_until_a_step_stops_it(b, monkeypatch):
    c = asked(b, "open")
    beats, mark = [], {}

    def investigated(store, cfg, platform, case):
        pipeline.set_state(store, case["case_id"], "verdict", "x", was="investigate")
        return True
    monkeypatch.setitem(pipeline.STEPS, "investigate", investigated)
    decided(monkeypatch, needs_review=True, review_reasons=["low_confidence"])
    assert pipeline.advance(b.store, b.cfg, b.target, c["case_id"], beat=lambda: beats.append(1), mark=mark) == "review"
    assert len(beats) == 4 and mark["seen"] == f"review@{b.get(c, 'cases')['updated_at']}" and [a["detail"]["state"] for a in b.log("case.state")] == ["enrich", "investigate", "verdict", "review"]
    assert pipeline.advance(b.store, b.cfg, b.target, c["case_id"], mark=mark) == "review" and pipeline.advance(b.store, b.cfg, b.target, asked(b, "open")["case_id"], max_steps=1) == "enrich"


def test_the_stop_switch_ends_it_before_the_next_step(b):
    c, mark = asked(b, "open"), {}
    controls.set_stop(b.store, True, "ann", "wait for me")
    assert pipeline.advance(b.store, b.cfg, b.target, c["case_id"], mark=mark) == "open" and mark["seen"] == ""
    done = asked(b, "learn")
    assert pipeline.advance(b.store, b.cfg, b.target, done["case_id"], mark=mark) == "learn" and mark["seen"] == f"learn@{done['updated_at']}", "nothing is left to do there"


def test_a_case_learns_what_the_platform_says_of_its_question(b):
    first = [asked(b, "learn") for _ in range(6)]
    c = asked(b, "enrich")
    b.target.context = QuestionContext("net_revenue", "finance2", "Finance")
    assert step(b, c) is True
    now = b.get(c, "cases")
    assert (now["state"], now["domain"], now["owner"], now["metric"], now["related_cases"]) == ("investigate", "finance2", "Finance", "net_revenue", [x["case_id"] for x in first[:5]]) and b.target.calls == ["What was net revenue for EMEA last month?"]
    b.target.context = QuestionContext()
    c = asked(b, "enrich", owner="Kept")
    step(b, c)
    assert (b.get(c, "cases")["domain"], b.get(c, "cases")["owner"], b.get(c, "cases")["metric"]) == ("finance", "Kept", None)


@pytest.mark.parametrize("kw, covered", [({}, True), ({"state": "confirmed"}, True), ({"state": "approved"}, False), ({"state": "reverted"}, False), ({"type": "reply"}, False), ({"type": "data_incident"}, False), ({"handed_off_at": None}, False), ({"handed_off_at": "now"}, False)])
def test_an_answer_from_before_a_fix_that_covers_it(b, kw, covered):
    old = failed(b, asked(b, "learn", pattern_key="other"))
    b.add("findings", case_id=old["case_id"], claim="failure_region", value={"failing_keys": ["revenue"]})
    at = kw.pop("handed_off_at", "later")
    b.fix(old, **{"state": "watching", **kw}, handed_off_at=at and util.iso(util.now() + util.timedelta(hours=at == "later")))
    c = failed(b, asked(b, "investigate"))
    got = pipeline.covering_case(b.store, c)
    assert (got and got["case_id"]) == (old["case_id"] if covered else None) and pipeline.covering_case(b.store, {**old, "pattern_key": "revenue"}) is None and pipeline.covering_case(b.store, {**c, "pattern_key": "third"}) is None


def test_the_same_question_is_covered_without_a_region(b):
    old = failed(b, asked(b, "learn"))
    b.fix(old, state="watching", handed_off_at=util.iso(util.now() + util.timedelta(hours=1)))
    assert pipeline.covering_case(b.store, failed(b, asked(b, "investigate")))["case_id"] == old["case_id"]


# ---- the verdict ---------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("v, state, reasons", [({}, "act", []), ({"needs_review": True, "review_reasons": ["low_confidence"]}, "review", ["low_confidence"]), ({"sub_cause": "wrong_join_grain"}, "review", ["sub_cause_not_approved"]), ({"rule": "watched"}, "review", ["always_review"]), ({"verdict": "data_wrong", "sub_cause": None}, "act", [])])
def test_what_a_verdict_leads_to(b, monkeypatch, v, state, reasons):
    set_setting(b.store, "rules.always_review", ["watched"], "admin")
    c = asked(b, "verdict", turn_ids=["t1", "t2"], assets=["main.sales.orders"])
    b.add("findings", case_id=c["case_id"], claim="failure_region", value={"failed": 5, "assets": ["main.gold.revenue"]})
    b.add("findings", case_id=c["case_id"], claim="impact", value={"tier": 2})
    decided(monkeypatch, contributing=[{"cause": "x", "asset": "main.a.b"}, {"cause": "y"}], **v)
    assert step(b, c) is (state == "act")
    now, row = b.get(c, "cases"), approvals.current_verdict(b.store, c["case_id"])
    want = v.get("verdict", "ai_wrong")
    assert (now["state"], now["cause"], now["sub_cause"], now["confidence"], now["reach"], now["impact"]) == (state, want, v.get("sub_cause", "wrong_source"), 0.9, 5, 2) and now["assets"] == ["main.a.b", "main.gold.revenue", "main.sales.orders"] and now["priority"] == pipeline.priority(want, 5, 2, 2)
    assert (row["review_reasons"], row["skipped_review"], row["rule"], row["basis"], row["support"]["for"], row["superseded"]) == (reasons, not reasons, v.get("rule", "r1"), "experiment", ["x"], False)
    entry, = b.log("verdict.issued")
    assert entry["actor"] == "rules" and entry["detail"] == {"verdict": want, "sub_cause": v.get("sub_cause", "wrong_source"), "confidence": 0.9, "rule": v.get("rule", "r1")}


def test_what_friday_holds_is_read_by_a_person(b, monkeypatch):
    from agents.friday import agent as friday
    c = asked(b, "verdict")
    decided(monkeypatch, review_reasons=["y"])
    monkeypatch.setattr(friday, "must_review", lambda *a: ["contradiction"])
    assert step(b, c) is False
    row = approvals.current_verdict(b.store, c["case_id"])
    assert row["review_reasons"] == ["contradiction", "y"] and row["support"] == {"for": ["x"], "against": [], "held_by": ["contradiction"]} and b.get(c, "cases")["state"] == "review"


def test_a_known_pattern_takes_over_the_earlier_verdict(b, monkeypatch):
    from agents.friday import agent as friday
    old = asked(b, "learn")
    b.verdict(old, sub_cause="missing_knowledge", confidence=0.97)
    c = asked(b, "verdict", note="known pattern: already fixed", related_cases=[old["case_id"]])
    decided(monkeypatch, verdict="unresolved", needs_review=True)
    monkeypatch.setattr(friday, "must_review", lambda *a: ["contradiction"])
    assert step(b, c) is True
    row = approvals.current_verdict(b.store, c["case_id"])
    assert (row["verdict"], row["sub_cause"], row["confidence"], row["rule"], row["support"]) == ("ai_wrong", "missing_knowledge", 0.9, "known_pattern", {"for": ["shipped_fix"], "against": []})
    other = asked(b, "verdict", note="known pattern: already fixed", related_cases=[asked(b, "learn")["case_id"]])
    assert step(b, other) is False, "no verdict to take over"


@pytest.mark.parametrize("verdict, findings, caught", [("ai_wrong", [], True), ("data_wrong", [], True), ("unresolved", ["answer_incorrect"], True), ("unresolved", [], False), ("belief_wrong", ["answer_correct"], False)])
def test_a_planted_case_ends_with_whether_it_was_caught(b, monkeypatch, verdict, findings, caught):
    c = asked(b, "verdict", planted=True)
    for f in findings:
        b.add("findings", case_id=c["case_id"], claim=f, value={})
    decided(monkeypatch, verdict=verdict, sub_cause=None, needs_review=True)
    assert step(b, c) is False
    now = b.get(c, "cases")
    assert (now["state"], now["note"]) == ("close", "planted test: " + ("caught" if caught else "MISSED")) and len(b.log("planted.caught")) == caught and len(b.log("planted.missed")) == len(b.alerts("planted_missed")) == (not caught)
    assert pipeline.STEPS["close"](b.store, b.cfg, b.target, now) is False and b.get(c, "cases")["state"] == "close" and b.store.count("precedents") == 0


@pytest.mark.parametrize("decides, earlier, drafts", [(True, [], 1), (False, [], 0), (True, ["handed_off"], 0), (True, ["rejected"], 1), (True, ["drafted"], 0)])
def test_one_question_back_where_it_would_decide(b, monkeypatch, decides, earlier, drafts):
    c = asked(b, "verdict")
    for s in earlier:
        b.fix(c, "follow_up", s)
    decided(monkeypatch, verdict="unresolved", sub_cause=None, needs_review=True)
    monkeypatch.setattr(pipeline.engine, "follow_up_would_decide", lambda f: decides)
    monkeypatch.setattr(steward, "draft_follow_up", lambda ctx: b.fix(c, "follow_up"))
    step(b, c)
    rows = b.store.select("fixes", {"type": "follow_up"})
    assert len(rows) == len(earlier) + drafts and sum(f["state"] == "awaiting_approval" for f in rows) == drafts + ("drafted" in earlier) and b.get(c, "cases")["state"] == "review" and approvals.current_verdict(b.store, c["case_id"])["verdict"] == "unresolved" and b.store.count("verdicts") == 1


def test_a_verdict_replaces_the_one_before_and_is_written_once(b):
    c = asked(b, "verdict")
    v = {"verdict": "ai_wrong", "sub_cause": "wrong_source", "confidence": 0.9, "rule": "r1"}
    one = pipeline._write_verdict(b.store, c, v)
    assert pipeline._write_verdict(b.store, c, dict(v)) == one and b.store.count("verdicts") == 1, "a step that is repeated"
    two = pipeline._write_verdict(b.later().store, c, {**v, "confidence": 0.8})
    assert [(r["verdict_id"], r["superseded"]) for r in b.store.select("verdicts", order="created_at asc")] == [(one, True), (two, False)]
    three = pipeline._write_verdict(b.later().store, c, {**v, "confidence": 0.8}, reviewer=WHO, outcome="confirmed", reason="note")
    row = b.store.get("verdicts", three)
    assert three != two and (row["reviewer"], row["review_outcome"], row["review_reason"], row["reviewed_at"], row["skipped_review"]) == (WHO, "confirmed", "note", util.iso(), False) and b.log("verdict.issued")[-1]["actor"] == WHO and b.store.get("verdicts", two)["reviewed_at"] is None
    b.later()
    again = {**b.get(c, "cases"), "reopened_at": util.iso()}
    assert pipeline._write_verdict(b.store, again, {**v, "confidence": 0.8}) not in (one, two, three), "after the case was opened again the same verdict is a new one"


# ---- drafts -------------------------------------------------------------------------------------------------------------
def test_the_fixes_a_case_works_with_now(b):
    c = asked(b, "act")
    b.fix(c), b.fix(c, "follow_up"), b.fix(c, "recall_notice")
    at = util.iso(b.later() and util.now())
    b.store.update("cases", {"case_id": c["case_id"]}, {"reopened_at": at})
    new, reply = b.fix(c), b.later().fix(c, "reply")
    b.fix(c, state="confirmed", watch_result={"helped": False})
    useful = b.later().fix(c, state="confirmed", watch_result={"helped": None})
    assert [f["fix_id"] for f in pipeline.current_fixes(b.store, c["case_id"])] == [new["fix_id"], reply["fix_id"], useful["fix_id"]] and len(pipeline.current_fixes(b.store, c["case_id"], {"reopened_at": None})) == 4


def drafting(b, monkeypatch, c, *rows):
    asked_for = []

    def draft(ctx, verdict, reply_only=False):
        asked_for.append(reply_only)
        return [b.fix(c, **r) for r in rows]
    monkeypatch.setattr(steward, "draft", draft)
    return asked_for


@pytest.mark.parametrize("contributing, causes, note", [([], [None], None), ([{"cause": "data_wrong"}], [None], "also found, with no fix drafted: data wrong"), ([{"cause": "data_wrong"}], ["ai_wrong:wrong_source", "data_wrong"], None), ([{"cause": "data_wrong"}, {"cause": "ai_wrong:wrong_filter"}], ["wrong_source"], "also found, with no fix drafted: data wrong, wrong filter"), ([{"cause": None}, {"cause": "ai_wrong:wrong_source"}], [None], None)])
def test_a_cause_without_a_draft_is_said(b, monkeypatch, contributing, causes, note):
    c = asked(b, "act")
    b.verdict(c, contributing=contributing)
    drafting(b, monkeypatch, c, *({"cause": x} for x in causes))
    assert step(b, c) is True and b.get(c, "cases")["state"] == "prove" and b.get(c, "cases")["note"] == note and len(b.log("fix.cause_without_draft")) == bool(note)


def test_drafts_that_are_there_are_not_made_again(b, monkeypatch):
    c = asked(b, "act")
    b.verdict(c)
    asked_for = drafting(b, monkeypatch, c, {})
    have = b.fix(c)
    step(b, c)
    assert asked_for == [] and b.store.count("fixes") == 1
    b.store.update("cases", {"case_id": c["case_id"]}, {"state": "act", "note": "known pattern: x"})
    b.store.update("fixes", {"fix_id": have["fix_id"]}, {"state": "rejected"})
    step(b, c)
    assert asked_for == [True] and b.store.count("fixes") == 2


def test_after_a_rollback_everything_is_drafted_anew(b, monkeypatch):
    c = asked(b, "act")
    b.verdict(c)
    asked_for = drafting(b, monkeypatch, c, {})
    rows = {s: b.fix(c, "reply", s) for s in ("drafted", "awaiting_approval", "approved", "handed_off")}
    b.fix(c, state="reverted")
    step(b, c)
    assert asked_for == [False] and {s: b.get(f)["state"] for s, f in rows.items()} == {"drafted": "rejected", "awaiting_approval": "rejected", "approved": "approved", "handed_off": "handed_off"}
    other = asked(b, "act")
    b.verdict(other)
    b.fix(other, state="reverted"), b.fix(other, state="awaiting_approval"), (kept := b.fix(other, "reply"))
    step(b, other)
    assert asked_for == [False] and b.get(kept)["state"] == "drafted", "another fix for the cause is still on its way"


def test_an_incident_that_comes_back_says_how_often_it_was_reported(b, monkeypatch):
    """It changes nothing by itself, so it cannot have failed to hold."""
    c = asked(b, "act", reopened=1)
    b.verdict(c, "data_wrong", None)
    days = []
    for n in range(3):
        for kind in ("data_incident",) if n else ("data_incident", "access_request"):
            b.later(days=1).fix(c, kind, state="handed_off", handed_off_at=util.iso())
        days.append(util.iso()[:10])
    b.later(days=1).add("activity_log", action="case.reopened", subject=c["case_id"], actor="watcher", detail={})
    b.store.update("cases", {"case_id": c["case_id"]}, {"reopened_at": util.iso()})
    drafting(b, monkeypatch, c, {"type": "data_incident"}, {"type": "access_request"}, {"type": "ontology_page"})
    step(b, c)
    last = lambda kind: b.store.select("fixes", {"type": kind}, order="created_at desc")[0]["draft"]  # noqa: E731
    assert last("data_incident").endswith(f"\n\nThis has been reported 3 times before, last on {days[-1]}, and the question came back.")
    assert last("access_request").endswith("and the question came back.") and "reported once before" in last("access_request") and "before" not in last("ontology_page")
    assert not any("did not hold" in f["draft"] for f in b.store.select("fixes"))


@pytest.mark.parametrize("n, words", [(1, "1 earlier fix for this case"), (2, "2 earlier fixes for this case")])
def test_the_approver_reads_what_was_tried_before(b, monkeypatch, n, words):
    c = asked(b, "act", reopened=1)
    b.verdict(c)
    for _ in range(n):
        b.later(days=1).fix(c, state="confirmed", handed_off_at=util.iso(), watch_result={"helped": False})
    sent = util.iso()[:10]
    b.later(days=1).add("activity_log", action="case.reopened", subject=c["case_id"], actor="watcher", detail={})
    b.store.update("cases", {"case_id": c["case_id"]}, {"reopened_at": util.iso()})
    drafting(b, monkeypatch, c, {}, {"type": "reply"})
    step(b, c)
    page, reply = (b.store.select("fixes", {"type": t}, order="created_at desc")[0]["draft"] for t in ("ontology_page", "reply"))
    assert f"\n\nTried before: {words}, the last sent on {sent}, did not hold." in page and "Tried before" not in reply and b.log("fix.did_not_hold")[0]["detail"]["last_sent"] == sent
    b.store.update("cases", {"case_id": c["case_id"]}, {"state": "act"})
    step(b, c)
    assert b.store.select("fixes", {"type": "ontology_page"}, order="created_at desc")[0]["draft"] == page, "said once"


# ---- the desk and what follows ---------------------------------------------------------------------------------------------
def proving(b, monkeypatch, status="passed"):
    seen = []

    def prove(ctx, fix, verdict):
        seen.append((fix["type"], verdict["sub_cause"]))
        ctx.store.update("fixes", {"fix_id": fix["fix_id"]}, {"proof": {"status": status}})
    monkeypatch.setattr(pipeline.fixlib, "prove", prove)
    monkeypatch.setattr(steward, "refresh", lambda store, r: r)
    return seen


def test_each_fix_is_proved_against_its_own_cause_and_waits_at_the_desk(b, monkeypatch):
    seen = proving(b, monkeypatch)
    c = asked(b, "prove")
    b.verdict(c)
    one, two, three = b.fix(c, proof=None, cause="ai_wrong:wrong_filter"), b.fix(c, "agent_instruction", "proving", proof={"status": "x"}, cause="x"), b.fix(c, "data_incident", proof=None)
    done, reply = b.fix(c, "clarification_rule"), b.fix(c, "reply", proof=None)
    assert step(b, c) is False and seen == [("ontology_page", "wrong_filter"), ("agent_instruction", "wrong_source")]
    assert {b.get(f)["state"] for f in (one, two, three, done)} == {"awaiting_approval"} and b.get(reply)["state"] == "drafted" and b.get(c, "cases")["state"] == "prove"


def test_the_reply_goes_to_the_desk_once_every_fix_has_left(b, monkeypatch):
    proving(b, monkeypatch)
    c = asked(b, "prove")
    b.verdict(c)
    _, two, reply = b.fix(c, state="watching"), b.fix(c, "explanation", state="awaiting_approval"), b.fix(c, "reply")
    b.fix(c, state="reverted")
    assert step(b, c) is False and b.get(reply)["state"] == "drafted", "an explanation is waited for"
    b.store.update("fixes", {"fix_id": two["fix_id"]}, {"state": "handed_off"})
    assert step(b, c) is False and b.get(reply)["state"] == "awaiting_approval"
    b.store.update("fixes", {"fix_id": reply["fix_id"]}, {"state": "rejected"})
    assert step(b, c) is True and b.get(c, "cases")["state"] == "close", "a refused reply ends the wait as well"
    other = asked(b, "prove")
    b.verdict(other)
    b.fix(other, state="watching"), b.fix(other, "data_incident", "rejected")
    assert step(b, other) is False and b.get(other, "cases")["state"] == "review" and "rejected at the approval desk" in b.get(other, "cases")["note"]


@pytest.mark.parametrize("cause, swept", [("ai_wrong", True), ("data_wrong", True), ("belief_wrong", False), ("org_disagrees", False)])
def test_closing_a_case(b, monkeypatch, cause, swept):
    from core import benchmark
    calls, added = [], []
    monkeypatch.setattr(pipeline.recalls, "sweep", lambda *a: calls.append(a[3]["case_id"]))
    monkeypatch.setattr(benchmark, "add", lambda store, *a: added.append(a))
    c = asked(b, "close", cause=cause, assets=["main.a.b"])
    b.verdict(c, cause)
    b.add("findings", case_id=c["case_id"], claim="answer_incorrect", value={"verified_value": 7})
    for t, s in (("ontology_page", "watching"), ("data_incident", "confirmed"), ("reply", "handed_off"), ("recall_notice", "handed_off"), ("agent_instruction", "rejected")):
        b.fix(c, t, s, target=f"the {t}")
    notice = b.fix(c, "recall_notice", handoff_ref="rcl_1")
    assert step(b, c) is False
    now, p = b.get(c, "cases"), b.store.select("precedents")[0]
    assert now["state"] == "learn" and now["closed_at"] == util.iso() and bool(calls) is swept and p["decision"] == "ontology page → the ontology_page; data incident → the data_incident" and b.log("case.learned")[0]["detail"] == {"verdict": cause, "decision": p["decision"]}
    assert added == ([("What was net revenue for EMEA last month?", 7, "correction", ["main.a.b"])] if cause == "ai_wrong" else [])
    assert (b.get(notice)["state"], b.get(notice)["undo"], b.get(notice)["handoff_ref"]) == (("awaiting_approval", {"recall_id": "rcl_1"}, None) if swept else ("drafted", {}, "rcl_1"))


def test_a_case_that_shipped_nothing_or_has_no_verdict(b):
    c = asked(b, "close", cause="belief_wrong", closed_at="2026-01-01T00:00:00.000Z")
    b.verdict(c, "belief_wrong")
    step(b, c)
    assert b.store.select("precedents")[0]["decision"] == "no fix shipped" and b.get(c, "cases")["closed_at"] == "2026-01-01T00:00:00.000Z"
    bare = asked(b, "close", cause="unresolved")
    step(b, bare)
    assert b.get(bare, "cases")["state"] == "learn" and b.store.count("precedents") == 1 and len(b.log("case.learned")) == 1


# ---- the platform as a worker sees it ---------------------------------------------------------------------------------------
class Service:
    name = "svc"

    def __init__(self):
        self.error, self.reports = None, None

    def verify(self, x):
        if self.reports is not None:
            breaker.record("verifier", self.reports)
        if self.error:
            raise self.error
        return x + 1

    send = undo = verify


def test_every_call_proves_the_case_is_still_ours_and_is_counted(b):
    svc, beats = Service(), []
    held = pipeline.Held(svc, lambda: beats.append(1))
    told = breaker.recorded("verifier")
    assert held.verify(1) == 2 and held.send(1) == 2 and len(beats) == 2 and breaker.recorded("verifier") == told + 1 and held.name == "svc"
    svc.reports = True
    held.verify(1)
    assert breaker.recorded("verifier") == told + 2, "an adapter that reports its own calls is not counted twice"
    held.extra = 5
    assert svc.extra == 5 and len(beats) == 3


@pytest.mark.parametrize("error, counts, failures", [(Unavailable("x"), 1, 1), (TimeoutError(), 1, 1), (ValueError(), 1, 0), (StoreUnavailable("x"), 0, 0), (LostLease("x"), 0, 0)])
def test_what_an_error_says_about_the_dependency(b, error, counts, failures):
    svc = Service()
    svc.error = error
    told = breaker.recorded("verifier")
    with pytest.raises(type(error)):
        pipeline.Held(svc, lambda: None).verify(1)
    row = b.store.get("breakers", "verifier")
    assert breaker.recorded("verifier") - told == counts and ((row or {}).get("failures") or 0) == failures and getattr(error, "dependency", None) == ("verifier" if failures else None)


def test_a_dependency_that_is_left_alone_is_not_called(b):
    b.add("breakers", dependency="verifier", state="open", failures=5, open_until=util.iso(util.now() + util.timedelta(seconds=60)), changed_at=util.iso())
    b.store.__dict__.pop("_breakers", None)
    breaker.use(b.store, b.cfg)
    with pytest.raises(breaker.Open) as e:
        pipeline.Held(Service(), lambda: None).verify(1)
    assert e.value.dependency == "verifier" and pipeline.Held(Service(), lambda: None).send(1) == 2


# ---- carrying on -------------------------------------------------------------------------------------------------------------
def test_after_a_decision_the_case_goes_on_through_its_row_in_the_queue(b, monkeypatch):
    c = asked(b, "enrich", priority=3)
    monkeypatch.setitem(pipeline.STEPS, "investigate", lambda *a: False)
    assert pipeline.carry_on(b.store, b.cfg, b.target, c["case_id"]) == "investigate"
    w = b.store.get("work", queue.work_id("advance", c["case_id"]))
    assert (w["state"], w["result"], w["priority"]) == ("done", "investigate", 3.0) and w["seen"] == f"investigate@{b.get(c, 'cases')['updated_at']}"
    for error, state, raises in ((Unavailable("x"), "queued", False), (KeyError("x"), "queued", True), (LostLease("x"), "leased", False)):
        b.store.update("work", {}, {"state": "done"})
        monkeypatch.setitem(pipeline.STEPS, "investigate", lambda *a, e=error: (_ for _ in ()).throw(e))
        if raises:
            with pytest.raises(KeyError):
                pipeline.carry_on(b.store, b.cfg, b.target, c["case_id"])
        else:
            assert pipeline.carry_on(b.store, b.cfg, b.target, c["case_id"]) == "investigate"
        w = b.store.select("work")[0]
        assert w["state"] == state and (w["attempts"], w["error"]) == ((0, "Unavailable") if state == "queued" and not raises else (1, "KeyError") if raises else (1, None))
    assert pipeline.carry_on(b.store, b.cfg, b.target, c["case_id"]) == "investigate", "a worker holds it and will see the change"


def test_one_run_works_everything_and_says_what_went_wrong(b, monkeypatch):
    from core.config import effective
    b.cfg = Config({**b.cfg.data, "features": {**b.cfg.data["features"], "outbound": True}})
    rows = [asked(b, "enrich") for _ in range(3)]
    monkeypatch.setitem(pipeline.STEPS, "investigate", lambda *a: False)
    assert pipeline.run(b.store, b.cfg, b.target) == {"investigate": 3} and b.log("pipeline.run")[0]["detail"] == {"investigate": 3, "queued": 3}
    assert pipeline.run(b.store, b.cfg, b.target) == {}
    for c in rows[:2]:
        b.fix(c, state="approved")
    tried = []
    monkeypatch.setattr(approvals, "release_held", lambda *a: (_ for _ in ()).throw(KeyError()))
    monkeypatch.setattr(approvals, "handoff", lambda store, cfg, platform, fid: tried.append(fid))
    out = pipeline.run(b.store, b.cfg, b.target)
    assert out["trouble"] == 1 and len(tried) == 2 and list(b.log("pipeline.run")[-1]["detail"]["trouble"]) == ["release"] and effective(b.cfg, b.store)
    assert json.dumps(b.log("pipeline.run")[-1]["detail"])


def test_work_is_limited_per_run(b, monkeypatch):
    for _ in range(3):
        asked(b, "enrich")
    monkeypatch.setitem(pipeline.STEPS, "investigate", lambda *a: False)
    assert pipeline.run(b.store, b.cfg, b.target, limit=2) == {"investigate": 2} and pipeline.run(b.store, b.cfg, b.target, seconds=0) == {}
