"""What people are told about their own feedback: never blank, never more than is true, never about somebody else."""
import itertools
import os
import random

import pytest

from app.backend import views
from board.schema import CASE_STATES, FIX_STATES, SUB_CAUSES, VERDICTS
from core import outcome, truth, util
from product import stores

DEEP = os.environ.get("ARBITER_DEEP") == "1"
AT = "2026-11-20T10:00:00.000Z"
OPEN = {"open", "enrich", "investigate", "verdict", "review", "act", "prove"}


def _expected(thumb, case, verdict, fixes, asked, before=None):
    """The same rules, written by hand from the plan and not from the code: what may be claimed, as a set of allowed words."""
    if not case:
        return {"received"} if thumb == "down" else {"thanks"}
    if case["state"] in OPEN:
        if case["state"] == "review":
            return {"question_for_you"} if asked else {"with_person"}
        return {"fixing"} if case["state"] in ("act", "prove") else {"looking_again"} if case["reopened"] else {"looking"}
    v = verdict and verdict["verdict"]
    if v != "ai_wrong":
        return {{"belief_wrong": "answer_was_right", "data_wrong": "table_was_wrong", "org_disagrees": "definitions_differ"}.get(v, "not_settled")}
    out = [f for f in fixes if f["state"] in ("handed_off", "watching", "confirmed") and f["type"] not in ("reply", "explanation", "follow_up", "recall_notice")]
    good = [f for f in out if not (f["watch_result"] and f["watch_result"]["helped"] is False)]
    if not good:            # a correction that left and was rolled back, or that did not help, was sent all the same
        left = any(f["handed_off_at"] and f["type"] not in ("reply", "explanation", "follow_up", "recall_notice") for f in fixes)
        return {"not_fixed"} if left else {before} if before else {"no_action"}
    if [f for f in good if f["state"] == "watching"]:
        return {"watching"}
    changes = [f for f in good if f["type"] in ("ontology_page", "agent_instruction", "clarification_rule")]
    return {"fixed"} if changes and all(f["watch_result"] and f["watch_result"]["helped"] is True for f in changes) else {"fix_sent"}


def test_every_state_verdict_and_fix_has_one_plain_status():
    n, seen = 0, set()
    kinds = [None, "ontology_page", "access_request", "data_incident", "decision_brief", "reply"]
    for thumb, state, reopened, v, kind, fstate, helped, asked, before in itertools.product(("down", "up"), [None, *CASE_STATES], (0, 1), [None, *VERDICTS], kinds, FIX_STATES, (None, True, False), (False, True), (None, "wrong_again", "known_before")):
        case = state and {"state": state, "reopened": reopened, "reopened_at": AT if reopened else None}
        fixes = [{"type": kind, "state": fstate, "handed_off_at": AT if fstate in ("handed_off", "watching", "confirmed", "reverted") else None, "watch_result": {"helped": helped}}] if kind else []
        verdict = v and {"verdict": v, "sub_cause": SUB_CAUSES[n % 13]}
        got = outcome.status(thumb, case, verdict, fixes, asked, before)
        assert got in _expected(thumb, case, verdict, fixes, asked, before), (thumb, case, v, fixes, got)
        sentence, then = outcome.say(got, fixes)
        assert sentence.endswith(".") or sentence.endswith("?")
        assert ("owner of the data" in sentence) == (got == "table_was_wrong" and kind == "data_incident" and fstate in truth.SENT)
        assert ("governance" in sentence) == (got == "definitions_differ" and kind == "decision_brief" and fstate in truth.SENT)
        n += 1
        seen.add(got)
    assert seen == set(outcome.SAID), set(outcome.SAID) - seen
    print(f"\n{n} combinations, {len(seen)} statuses")


@pytest.mark.parametrize("value,why,everyone", list(itertools.product((None, 0.0, 1234.5), ("corrected", "source_was_stale", "unknown", None), (True, False))))
def test_a_recall_always_has_a_sentence_and_never_a_blank_figure(value, why, everyone):
    """It says "wrong" only where a check gave another figure: taken back because the data was not right is not the same."""
    f = {"recall": {"corrected_value": value, "reason": why}, "findings": [{"claim": "visibility_full" if everyone else "visibility_unknown", "value": {}}]}
    shown, said = outcome.recalled(f["recall"], f["findings"])
    assert said and "None" not in said and shown == (value if everyone else None)
    assert ("out of date" in said) == (why == "source_was_stale") and ("This answer was wrong." in said) == (value is not None)
    assert ("data that was not right" in said) == (value is None and why != "source_was_stale") and ("is not known" in said) == (value is None)
    assert (truth.num(value) in said if shown is not None else "is not" in said)
    assert all(r["claim"] and r["true"] is not False for r in truth.report(said, f)), said          # from the closed table, like everything else that is said


def test_an_answer_that_was_right_is_not_called_wrong_because_its_table_was_not(make_world):
    """A failed quality check takes back every answer read from the table. Nobody found that the figures were wrong, and one of them was right."""
    from core import recalls
    w = make_world(investigate=True)
    s = w.store
    c = next(c for c, e, v in w.labelled() if v and v["verdict"] == "data_wrong")
    s.delete("recalls", {"case_id": c["case_id"]})
    for f in s.select("findings", {"case_id": c["case_id"], "claim": "source_unhealthy"}):
        s.update("findings", {"finding_id": f["finding_id"]}, {"value": {"asset": f["value"]["asset"], "check": "quality"}})
    out = recalls.sweep(s, w.cfg, w.platform, s.get("cases", c["case_id"]))
    assert out and all(r["reason"] == "unknown" and r["corrected_value"] is None for r in out)
    s.update("recalls", {"case_id": c["case_id"]}, {"state": "notified", "notified_at": util.iso()})
    for r in out:
        said = views.my_feedback(s, r["person_hash"])["recalls"][0]["sentence"]
        assert "wrong." not in said.replace("Whether the figure itself was wrong is not known.", "") and said.startswith("This answer was read from data that was not right.")


@pytest.mark.parametrize("figure", ["1e400", "-1e400", "1e300", "-1000000000000001", "NaN", "Infinity"])
def test_a_figure_nobody_could_mean_is_refused_before_anything_is_written(figure):
    """The log is never erased from. An endless number in it would close the audit page, Operations, the case and one's own page for good."""
    from control.people import Api
    s = stores.empty()
    api = Api(s)
    try:
        me = api("GET", "/me", "none", "someone@example.invalid").json()
        from core import privacy
        who_am_i = privacy.hash_person("someone@example.invalid", api.main.BASE)
        _person(s, "1", who_am_i)
        _case(s, 1, ["t1"], "t1")
        before = (s.count("activity_log"), s.get("cases", "case_1"))
        got = api("POST", "/my-feedback/t1/still-wrong", "none", "someone@example.invalid", content='{"about":"figure","expected_value":%s}' % figure, headers={"content-type": "application/json"})
        assert me and got.status_code == 400 and "plain number" in got.json()["detail"] and s.select("activity_log", {"action": "feedback.still_wrong"}) == [] and s.get("cases", "case_1") == before[1], got.text
        for path, role in (("/my-feedback", "none"), ("/cases/case_1", "reviewer"), ("/audit", "admin"), ("/ops", "admin")):
            assert api("GET", path, role, "someone@example.invalid" if role == "none" else None).status_code == 200, path
        assert api("POST", "/my-feedback/t1/still-wrong", "none", "someone@example.invalid", {"about": "figure", "expected_value": -12.5}).status_code == 200
    finally:
        api.close()


def _person(s, n, who, question="What was net revenue?", thumb="down", time=AT):
    s.insert("turns_redacted", {"turn_id": f"t{n}", "time": time, "person_hash": who, "team": "a", "question": question, "answer": "It was 5.", "pattern_key": f"key {n}", "domain": "finance"})
    s.insert("signals", {"turn_id": f"t{n}", "thumb": thumb})


def _case(s, n, turns, lead, state="learn", verdict="ai_wrong", **more):
    s.insert("cases", {"case_id": f"case_{n}", "state": state, "turn_id": lead, "turn_ids": turns, "cause": verdict, "sub_cause": "wrong_source" if verdict == "ai_wrong" else None, "opened_at": AT, "updated_at": AT,
                       "closed_at": AT if state in ("close", "learn") else None, "planted": False, "pattern_key": f"key of {n}", "reopened": 0, **more})
    s.insert("verdicts", {"verdict_id": f"v{n}", "case_id": f"case_{n}", "verdict": verdict, "sub_cause": "wrong_source", "superseded": False, "created_at": AT})
    s.insert("activity_log", {"activity_id": f"a{n}", "time": AT, "actor": "intake", "action": "case.opened", "subject": f"case_{n}", "detail": {"turn_id": turns[0]}})


def test_a_reply_goes_only_to_who_asked_the_question_it_quotes():
    """A case that opens again is about somebody else's question. The reply written before that is not theirs, and was shown to them."""
    s = stores.empty()
    for n, who in (("1", "p_1"), ("2", "p_2"), ("3", "p_3")):
        _person(s, n, who, f"Question of {who}?")
    _case(s, 1, ["t1", "t2", "t3"], "t3", reopened=1, reopened_at="2026-11-22T10:00:00.000Z")
    s.insert("activity_log", {"activity_id": "b1", "time": "2026-11-22T10:00:00.000Z", "actor": "intake", "action": "case.reopened", "subject": "case_1", "detail": {"turn_id": "t3"}})
    fix = lambda i, at, text: s.insert("fixes", {"fix_id": i, "case_id": "case_1", "type": "reply", "state": "handed_off", "draft": text, "created_at": at, "handed_off_at": at})       # noqa: E731
    fix("f1", "2026-11-21T10:00:00.000Z", "About p_1.")
    assert [views.my_feedback(s, p)["feedback"][0]["reply"] for p in ("p_1", "p_2", "p_3")] == ["About p_1.", None, None]
    fix("f2", "2026-11-23T10:00:00.000Z", "About p_3.")
    assert [views.my_feedback(s, p)["feedback"][0]["reply"] for p in ("p_1", "p_2", "p_3")] == ["About p_1.", None, "About p_3."]
    for p in ("p_1", "p_2", "p_3"):
        row = views.my_feedback(s, p)["feedback"][0]
        assert row["sentence"] and row["question"] == f"Question of {p}?" and not {"p_1", "p_2", "p_3"} - {p} & set(str(row).replace("?", " ").replace(".", " ").split())


def test_a_fix_sent_before_the_question_is_not_credited_with_it():
    """Somebody asks again after the correction went out, and gets it wrong: what was sent before says nothing about their answer."""
    s = stores.empty()
    _person(s, "1", "p_1")
    _person(s, "2", "p_2", time="2026-11-25T10:00:00.000Z")
    _case(s, 1, ["t1", "t2"], "t1")
    s.insert("fixes", {"fix_id": "f1", "case_id": "case_1", "type": "ontology_page", "state": "confirmed", "watch_result": {"helped": True}, "created_at": AT, "handed_off_at": "2026-11-21T10:00:00.000Z"})
    assert [views.my_feedback(s, p)["feedback"][0]["status"] for p in ("p_1", "p_2")] == ["fixed", "wrong_again"]


@pytest.mark.parametrize("kind, state, helped, first, second", [
    ("ontology_page", "reverted", False, "not_fixed", "wrong_again"), ("ontology_page", "reverted", None, "not_fixed", "wrong_again"), ("agent_instruction", "confirmed", False, "not_fixed", "wrong_again"),
    ("access_request", "handed_off", None, "fix_sent", "known_before"), ("data_incident", "handed_off", None, "fix_sent", "known_before"), ("ontology_page", "approved", None, "no_action", "no_action")])
def test_nothing_was_sent_is_said_only_where_nothing_was(kind, state, helped, first, second):
    """One person asked before the fix left and one after. A fix that was rolled back did leave, and an access request corrects nothing."""
    s = stores.empty()
    _person(s, "1", "p_1")
    _person(s, "2", "p_2", time="2026-11-25T10:00:00.000Z")
    _case(s, 1, ["t1", "t2"], "t1")
    s.insert("fixes", {"fix_id": "f1", "case_id": "case_1", "type": kind, "state": state, "watch_result": helped is not None and {"helped": helped} or None, "created_at": AT, "handed_off_at": None if state == "approved" else "2026-11-21T10:00:00.000Z"})
    rows = [views.my_feedback(s, p)["feedback"][0] for p in ("p_1", "p_2")]
    assert [r["status"] for r in rows] == [first, second]
    assert all(("nothing has been sent" in r["sentence"]) == (state == "approved") and ("correction" in r["sentence"]) == (r["status"] == "wrong_again") for r in rows)


def test_still_wrong_opens_the_case_once_about_that_persons_question():
    s = stores.empty()
    _person(s, "1", "p_1")
    _person(s, "2", "p_2")
    _case(s, 1, ["t1", "t2"], "t1")
    assert views.still_wrong(s, "p_9", "t2", "period", None, None) is None and views.still_wrong(s, None, "t2", "period", None, None) is None
    out = views.still_wrong(s, "p_2", "t2", "period", "higher", 12.5)
    case = s.get("cases", "case_1")
    assert (case["state"], case["turn_id"], case["turn_ids"], case["reopened"]) == ("investigate", "t2", ["t1", "t2"], 1)
    assert out["status"] == "looking_again" and out["may_say_still_wrong"] is False
    assert {k: out["still_wrong"][k] for k in ("about", "direction", "expected_value")} == {"about": "period", "direction": "higher", "expected_value": 12.5}
    assert "p_2" not in str(s.select("activity_log"))           # the log can never be erased from
    with pytest.raises(ValueError):
        views.still_wrong(s, "p_2", "t2", "period", None, None)
    s.update("cases", {"case_id": "case_1"}, {"state": "learn", "closed_at": util.iso()})
    with pytest.raises(ValueError) if out["still_wrong"]["time"] > s.get("cases", "case_1")["closed_at"] else _nothing():
        assert views.still_wrong(s, "p_2", "t2", "figure", None, None)["status"] == "looking_again"


class _nothing:
    def __enter__(self): return self
    def __exit__(self, *a): return False


def test_a_question_to_the_person_can_be_answered_while_the_case_waits():
    s = stores.empty()
    _person(s, "1", "p_1")
    _case(s, 1, ["t1"], "t1", state="review", verdict="unresolved")
    assert views.my_feedback(s, "p_1")["feedback"][0]["status"] == "with_person"
    s.insert("fixes", {"fix_id": "f1", "case_id": "case_1", "type": "follow_up", "state": "handed_off", "draft": "Which figure?", "created_at": AT, "handed_off_at": AT})
    row = views.my_feedback(s, "p_1")["feedback"][0]
    assert row["status"] == "question_for_you" and row["may_say_still_wrong"]
    out = views.still_wrong(s, "p_1", "t1", "figure", None, 7.0)
    assert out["status"] == "with_person" and s.get("cases", "case_1")["state"] == "review" and not out["may_say_still_wrong"]


@pytest.mark.parametrize("seed", range(40 if DEEP else 4))
def test_everything_shown_agrees_with_the_store(seed):
    """Random stores: every entry is about the person's own turn, in the case that holds it, and says nothing blank."""
    s, rng = stores.empty(), random.Random(seed)
    rows = stores.fill(s, 60, rng, people=8)
    turns, thumbs = {t["turn_id"]: t for t in rows["turns_redacted"]}, {x["turn_id"]: x["thumb"] for x in rows["signals"]}
    holds = {t: c for c in rows["cases"] if not c["planted"] for t in c["turn_ids"]}
    for p in {t["person_hash"] for t in turns.values()}:
        got = views.my_feedback(s, p)["feedback"]
        assert {r["turn_id"] for r in got} == {t for t, x in turns.items() if x["person_hash"] == p and thumbs[t]}
        assert [r["time"] for r in got] == sorted((r["time"] for r in got), reverse=True)
        for r in got:
            c = holds.get(r["turn_id"])
            assert r["case_id"] == (c and c["case_id"]) and r["state"] == (c and c["state"]) and r["sentence"] and r["status"] in outcome.SAID
            assert r["verdict"] is None or (c["state"] in ("close", "learn") and r["verdict"] == c["cause"])
            if r["reply"]:          # the case was never opened again here, so it is about its first question
                assert any(f["draft"] == r["reply"] and f["case_id"] == c["case_id"] and f["state"] in truth.SENT for f in rows["fixes"])


def test_a_reply_that_was_held_back_or_has_grown_old_is_said_to_be_so():
    s = stores.empty()
    _person(s, 1, "ann")
    _case(s, 1, ["t1"], "t1", state="investigate", reopened=1, reopened_at="2026-11-25T00:00:00+00:00")
    reply = {"case_id": "case_1", "type": "reply", "target": "The rater", "title": "Reply", "draft": "The answer was wrong.", "created_at": "2026-11-22T00:00:00+00:00"}
    s.insert("fixes", [{**reply, "fix_id": "f1", "state": "handed_off", "handed_off_at": "2026-11-23T00:00:00+00:00"}])
    row = views.my_feedback(s, "ann")["feedback"][0]
    assert row["reply"] and row["note"].startswith("The case was opened again after this was sent")
    s.update("fixes", {"fix_id": "f1"}, {"state": "rejected", "handed_off_at": None, "reason": "withdrawn: the case was opened again"})
    row = views.my_feedback(s, "ann")["feedback"][0]
    assert row["reply"] is None and row["note"].startswith("A reply to you was written and held back")
    s.update("fixes", {"fix_id": "f1"}, {"reason": "a reviewer did not like the tone"})
    assert views.my_feedback(s, "ann")["feedback"][0]["note"] is None
    s.update("fixes", {"fix_id": "f1"}, {"state": "handed_off", "handed_off_at": "2026-11-26T00:00:00+00:00"})
    assert views.my_feedback(s, "ann")["feedback"][0]["note"] is None


@pytest.mark.parametrize("second,reopened,want", [
    ({"helped": True}, None, "fixed"), (None, None, "fix_sent"), ({"helped": None}, None, "fix_sent"),
    ({"helped": True}, "2026-02-01T00:00:00+00:00", "fix_sent"), ({"helped": True}, "2026-01-01T00:00:00+00:00", "fixed")])
def test_fixed_is_said_only_when_every_correction_held_and_none_is_older_than_the_last_reopening(second, reopened, want):
    """Two corrections left. One that helped does not speak for the other, and a case opened again after both says that they did not do."""
    sent = [{"type": "ontology_page", "state": "confirmed", "handed_off_at": f"2026-01-1{i}T00:00:00+00:00", "watch_result": r} for i, r in enumerate(({"helped": True}, second))]
    assert outcome.status("down", {"state": "learn", "reopened": 1 if reopened else 0, "reopened_at": reopened}, {"verdict": "ai_wrong"}, sent) == want
