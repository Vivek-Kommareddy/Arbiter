"""The last word on a case: what each person is told for every state a fix can be in, whether a question is a known issue, and steps that
finish what an earlier one began."""
from datetime import timedelta

import pytest

from app.backend import enterprise, views
from core import approvals, intents, learning, ledger, living, outcome, truth, util
from tests.behaviour.desk import BASE, START, Board
from tests.behaviour.test_screens_data import turn


def at(**kw):
    return util.iso(START + timedelta(**kw))


# ---- one word for where feedback stands --------------------------------------------------------------------------------------------
def fix(type="ontology_page", state="handed_off", helped=None, sent=1, **more):
    return {"type": type, "state": state, "watch_result": {"helped": helped}, "handed_off_at": at(days=sent) if sent is not None else None, **more}


CASE = {"state": "learn", "reopened": 0, "reopened_at": None}
WRONG = {"verdict": "ai_wrong"}


@pytest.mark.parametrize("fixes, said", [
    ([], "no_action"), ([fix(state="drafted", sent=None)], "no_action"), ([fix("reply")], "no_action"), ([fix()], "fix_sent"), ([fix(state="watching")], "watching"), ([fix(state="confirmed", helped=True)], "fixed"), ([fix(state="confirmed")], "fix_sent"), ([fix(state="reverted", helped=False)], "not_fixed"),
    ([fix(state="confirmed", helped=True), fix(state="watching")], "watching"), ([fix(state="confirmed", helped=True), fix()], "fix_sent"), ([fix("access_request", state="confirmed", helped=True)], "fix_sent"), ([fix(state="confirmed", helped=True), fix("access_request")], "fixed"), ([fix(state="rejected", sent=None)], "no_action"), ([fix("reply", "reverted")], "no_action")])
def test_what_a_sent_fix_allows_to_be_said(fixes, said):
    assert outcome.status("down", CASE, WRONG, fixes) == said


def test_fixed_only_if_it_was_sent_after_the_case_came_back():
    done = [fix(state="confirmed", helped=True, sent=3)]
    for day, said in ((2, "fixed"), (3, "fixed"), (4, "fix_sent")):
        assert outcome.status("down", {**CASE, "reopened_at": at(days=day)}, WRONG, done) == said
    assert outcome.status("down", CASE, WRONG, [], before="wrong_again") == "wrong_again" and outcome.status("down", CASE, WRONG, [fix(state="reverted", helped=False)], before="wrong_again") == "not_fixed"
    assert (outcome.left_before([]), outcome.left_before([fix("reply")]), outcome.left_before([fix(sent=None)]), outcome.left_before([fix("access_request")]), outcome.left_before([fix("access_request"), fix()])) == (None, None, None, "known_before", "wrong_again")


@pytest.mark.parametrize("state, asked, reopened, said", [("investigate", False, 0, "looking"), ("investigate", True, 0, "looking"), ("investigate", False, 1, "looking_again"), ("review", False, 1, "with_person"), ("review", True, 0, "question_for_you"), ("act", True, 1, "fixing"), ("prove", False, 0, "fixing"), ("something new", False, 0, "looking"), ("close", True, 1, "no_action")])
def test_where_an_open_case_stands(state, asked, reopened, said):
    assert outcome.status("down", {**CASE, "state": state, "reopened": reopened}, WRONG, [], asked) == said


def test_other_verdicts_and_no_case():
    say = lambda v, thumb="down", case=CASE: outcome.status(thumb, case, v and {"verdict": v}, [fix(state="watching")])  # noqa: E731
    assert [say(v) for v in ("belief_wrong", "data_wrong", "org_disagrees", "unresolved", None)] == ["answer_was_right", "table_was_wrong", "definitions_differ", "not_settled", "not_settled"] and say("ai_wrong", "down", None) == "received" and say("ai_wrong", "up", None) == "thanks"


@pytest.mark.parametrize("name, type, added", [("table_was_wrong", "data_incident", True), ("table_was_wrong", "decision_brief", False), ("definitions_differ", "decision_brief", True), ("definitions_differ", "data_incident", False), ("fixed", "data_incident", False)])
def test_who_was_told_is_said_only_when_they_were(name, type, added):
    plain, next_ = outcome.say(name)
    for state in truth.SENT:
        assert (len(outcome.say(name, [fix(type, state)])[0]) > len(plain)) is added and outcome.say(name, [fix(type, state)])[1] == next_
    for state in ("drafted", "awaiting_approval", "approved", "rejected", "failed"):
        assert outcome.say(name, [fix(type, state)]) == (plain, next_)


@pytest.mark.parametrize("minutes, status", [(-1, "wrong_again"), (0, "watching"), (1, "watching")])
def test_a_fix_sent_before_somebody_asked_is_not_about_them(minutes, status):
    b = Board()
    turn(b, "mine", person="me"), b.add("signals", turn_id="mine", thumb="down")
    asked = b.store.get("turns_redacted", "mine")["time"]
    c = b.case("learn", turn_id="mine", turn_ids=["mine"], closed_at=at())
    b.verdict(c), b.fix(c, state="watching", handed_off_at=util.iso(util.parse_ts(asked) + timedelta(minutes=minutes)))
    assert views.my_feedback(b.store, "me")["feedback"][0]["status"] == status


@pytest.mark.parametrize("minutes, may", [(-1, True), (0, True), (1, False)])
def test_still_wrong_may_be_said_again_once_it_was_closed_again(minutes, may):
    b = Board()
    turn(b, "mine", person="me"), b.add("signals", turn_id="mine", thumb="down")
    c = b.case("learn", turn_id="mine", turn_ids=["mine"], closed_at=at())
    b.verdict(c), b.add("activity_log", action="feedback.still_wrong", subject=c["case_id"], actor="me", time=at(minutes=minutes), detail={"turn_id": "mine", "about": "figure"})
    assert views.my_feedback(b.store, "me")["feedback"][0]["may_say_still_wrong"] is may


# ---- is it a known issue ----------------------------------------------------------------------------------------------------------------
def test_a_question_like_one_that_went_wrong():
    from core import privacy
    b = Board()
    q = "What was net revenue for EMEA last month?"
    look = lambda text=q: living.known_issue(b.store, b.cfg, text)  # noqa: E731
    assert look() == {"known_issue": False} and b.log("known_issue.lookup")[0]["detail"] == {"matched": False}
    make = lambda state="act", cause="ai_wrong", key=privacy.key(q), **kw: b.case(state, cause=cause, pattern_key=key, **kw)  # noqa: E731
    near = make(key=privacy.key("What was net revenue for EMEA last month by team?"))
    got = look()
    assert got["known_issue"] is (util.similarity(near["pattern_key"], privacy.key(q)) >= b.cfg.threshold("region_similarity", 0.6) + 0.15)
    make(key=privacy.key("How many people left the company?")), make(planted=True)
    old, new = make(updated_at=at(days=1)), make(cause="data_wrong", updated_at=at(days=2))
    got = look()
    assert (got["case_id"], got["kind"], got["match"]) == (new["case_id"], "data_wrong", 1.0) and look("Weather in Paris tomorrow?") == {"known_issue": False} and old["case_id"] != new["case_id"]
    plain = got["advice"]
    b.fix(new, "ontology_page", "handed_off"), b.fix(new, "data_incident", "approved"), b.fix(old, "data_incident", "handed_off")
    assert look()["advice"] == plain
    b.fix(new, "data_incident", "watching")
    assert look()["advice"].startswith(plain) and len(look()["advice"]) > len(plain)


# ---- steps that finish what an earlier one began -----------------------------------------------------------------------------------------------
def test_a_move_that_was_made_already():
    """A worker that stopped after its move: the next one may go on only while the row is where that move left it."""
    b = Board()
    c = b.case("act", updated_at=at())
    move = lambda to, again, when=at(minutes=5): intents._move(b.store, "cases", {"case_id": c["case_id"], "state": "act"}, {"state": to, "updated_at": when}, again=again)  # noqa: E731
    assert move("prove", False) is True and move("prove", False) is True, "the very same move says so again"
    b.store.update("cases", {"case_id": c["case_id"]}, {"updated_at": at(minutes=9)})
    assert move("prove", False) is False and move("prove", True) is True and move("close", True) is False
    b.store.update("cases", {"case_id": c["case_id"]}, {"updated_at": at(minutes=4)})
    assert move("prove", True) is False and intents._move(b.store, "cases", {"case_id": "none", "state": "act"}, {"state": "prove", "updated_at": at()}, again=True) is False


def test_neighbours_go_out_together_and_in_order():
    row = lambda t: {"do": "insert", "table": t}  # noqa: E731
    effects = [row("a"), row("a"), row("b"), {"do": "log"}, {"do": "log"}, row("b"), {"do": "move", "table": "b"}, {"do": "move", "table": "b"}, row("b")]
    assert intents._alike(effects, list(range(9))) == [[0, 1], [2], [3, 4], [5], [6], [7], [8]] and intents._alike(effects, [0, 3, 5, 8]) == [[0], [3], [5, 8]] and intents._alike(effects, []) == []


def test_a_sweep_tells_what_it_learned():
    b = Board()
    c = b.case("learn")
    b.verdict(c, review_outcome="confirmed", reviewer="ann", reviewed_at=util.iso())
    got = learning.sweep(b.store, b.cfg)
    told = b.store.select("messages", {"kind": "learn"})
    assert got["absorbed"] == 1 and [m["case_id"] for m in told] == [c["case_id"]] and told[0]["payload"]["truth"] == "ai_wrong:wrong_source" and got["memory"] == b.store.count("memory") > 1
    assert learning.sweep(b.store, b.cfg)["absorbed"] == 0 and b.store.count("messages", {"kind": "learn"}) == 1


def test_the_days_the_ledger_counts():
    """From its first moment on, up to its last and not with it."""
    b = Board()
    for n, minutes in enumerate((-1, 0, 30, 60, 61)):
        b.add("turns_redacted", turn_id=f"t{n}", time=at(minutes=minutes), cited_assets=["a.b"], agent="agent:x", person_hash=None if n == 2 else "p", conversation_id="c", pattern_key="k", domain=None), b.add("scores", turn_id=f"t{n}", scored_at=at(minutes=minutes), satisfaction=0.5, basis={})
    b.add("turns_redacted", turn_id="silent", time=at(minutes=10)), b.add("turns_redacted", turn_id="none", time=at(minutes=10)), b.add("scores", turn_id="none", satisfaction=None, basis={})
    rows = ledger._rows(b.store, at(), at(minutes=60))
    assert [r["time"] for r in rows] == [at(), at(minutes=30)] and rows[0]["assets"] == ["a.b", "agent:x"] and rows[0]["domain"] == "unknown" and [r["voice"] for r in rows] == [("p", "k"), ("c", "k")]


def test_held_fixes_finish_their_records_first(monkeypatch):
    b, done = Board(), []
    monkeypatch.setattr(approvals, "finish_records", lambda store: done.append(1))
    approvals.release_held(b.store, b.cfg, None)
    assert done == [1], "also while nothing may leave"


def test_incidents_are_reused_for_a_moment_and_no_longer(monkeypatch):
    from types import SimpleNamespace
    now, calls = [1000.0], []
    monkeypatch.setattr(enterprise.time, "time", lambda: now[0]), monkeypatch.setattr(enterprise.incidents, "derive", lambda store, cfg: calls.append(1) or [])
    store = Board().store
    main, ann, bob = SimpleNamespace(STORE=store, _seen=lambda user: store, cfg=lambda: BASE), {"roles": ["admin"]}, {"roles": ["reviewer"]}
    enterprise._incident_cache.clear()
    for moment, user, n in ((0, ann, 1), (4.9, ann, 1), (4.9, bob, 2), (5.0, ann, 3), (9.8, bob, 3)):
        now[0] = 1000.0 + moment
        enterprise._incidents_for_search(main, user)
        assert len(calls) == n, (moment, user)
    enterprise._incident_cache.clear()


def test_of_cases_as_like_the_question_one_keeps_being_named():
    """Two cases resemble the question to the same degree: the one on record first is named, and a third makes no difference."""
    from core import privacy
    b, key = Board(), privacy.key("What was net revenue for EMEA last month by sales team?")
    first = b.case("act", cause="ai_wrong", pattern_key=key)
    for _ in range(2):
        b.case("act", cause="data_wrong", pattern_key=key)
        got = living.known_issue(b.store, b.cfg, "What was net revenue for EMEA last month by sales team and region?")
        assert got["known_issue"] and 0.75 <= got["match"] < 1 and got["case_id"] == first["case_id"]
