"""What people do and say after an answer: which turn a follow-up, a share or a remark counts for, how satisfied they seem, and what was
asked of an agent that could no longer change anything."""
import math
from datetime import timedelta

import pytest

from agents.friday import worth
from core import evals, reasoning, util
from intake import signals
from intake.signals import Remark, remark
from rules import engine
from tests.behaviour.desk import BASE, START, Board

M = 1e6


# ---- remarks ------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("text, said", {
    "I expected 13M": Remark("lower", 13 * M), "too high, I expected 13M": Remark("lower", 13 * M), "I expected 13M and got 15.2M": Remark("lower", 13 * M), "Too low. I expected 20M": Remark("higher", 20 * M), "the real number is 12M": Remark("lower", 12 * M), "I expected 13": Remark("different"),
    "It should be higher": Remark("higher"), "too high. Wrong": Remark("lower"), "wrong": Remark("different"), "not what I expected": Remark("different"), "You forgot EMEA": Remark("different"), "I expected something else": Remark("different"), "I did not expect 15.2M": Remark("different"), "It should be different": Remark("different"), "The correct number is off": Remark("different"),
    "finance has it at 12M": Remark("lower", 12 * M), "finance has it at 12": None, "finance has it at 15.2M": None, "we expected 40 people": None, "I expected 15.2M": None, "It can't be under 16M": Remark("higher"), "It should be at least 15M": None, "it should be under 15M": Remark("lower"),
    "not lower than 16M": None, "it should not be over 15M": Remark("lower"), "wrong table": Remark(about="source"), "I meant last month": Remark(about="period"), "I wanted it by region": Remark(about="breakdown"), "I wanted a chart": Remark(about="format"), "I meant last month. Wrong": Remark(about="period"),
    "the last period was wrong": Remark(about="period"), "not wrong": None, "looks fine": None, "I expected it to look fine": None, "I expect the report by Friday": None, "as I expected": None, "The plan is wrong": None, "the wrong person": None, "is this right?": None, "too high but never mind": None,
    "by region please": None, "": None, None: None}.items())
def test_what_a_remark_says_about_fifteen_million(text, said):
    assert remark(text, 15.2 * M, "usd") == said


def test_a_later_remark_can_take_back_an_earlier_one():
    first, spoke = signals.follow(None, "too high", 15.2 * M)
    assert first == Remark("lower") and spoke and signals.follow(first, "Thanks for the help", 15.2 * M) == (first, False) and signals.follow(first, "never mind", 15.2 * M) == (None, True) and signals.follow(first, "I expected 13M", 15.2 * M)[0] == Remark("lower", 13 * M)
    assert signals.follow(Remark("lower", 13 * M), "it should be higher")[0] == Remark("higher") and signals.follow(Remark("lower", 13 * M), "it should be lower")[0] == Remark("lower", 13 * M)


# ---- what people do ------------------------------------------------------------------------------------------------------------------
def talk(*turns, shares=()):
    """A conversation; each turn is (minute, question, more)."""
    rows = [{"turn_id": f"t{n}", "time": util.iso(START + timedelta(minutes=m)), "question": q, "answer": "It was 5.", "person_hash": "p", "status": "ok", **more} for n, (m, q, more) in enumerate(turns)]
    out = signals.conversation_signals(rows, [util.iso(START + timedelta(minutes=m)) for m in shares], BASE)
    return [out[r["turn_id"]] for r in rows]


Q, AGAIN, OTHER = "What was net revenue for EMEA last month?", "What was the net revenue for EMEA last month?", "How many people joined in May?"


def test_asking_the_same_again():
    for minutes, text, more, again in ((10, AGAIN, {}, True), (10.1, AGAIN, {}, False), (1, OTHER, {}, False), (1, AGAIN, {"person_hash": "q"}, False)):
        first, second = talk((0, Q, {}), (minutes, text, more))
        assert first["rephrase"] is again and not second["rephrase"] and first["follow_ups"] == (0 if again else 1) and second["follow_ups"] == 0
    assert [s["follow_ups"] for s in talk((0, Q, {}), (1, OTHER, {}), (2, "And in June, how many people left?", {}))] == [2, 1, 0]


def test_a_remark_counts_for_the_answer_before_it():
    silent = {"answer": "", "cited_assets": []}
    first, second = talk((0, Q, {}), (1, "That is too high", silent))
    assert first["stated_expectation"] and not second["stated_expectation"] and first["follow_ups"] == 0
    for text, more in (("Thanks", silent), ("That is too high", {**silent, "person_hash": "q"})):
        assert not talk((0, Q, {}), (1, text, more))[0]["stated_expectation"]


@pytest.mark.parametrize("tool, key, tier", [("create_task", "schedule", 3), ("create_dashboard", "artifact", 3), ("send_email", "notification", 3), ("ask_user", "clarifying_question", 0), ("execute_sql", None, 0)])
def test_what_was_made_of_an_answer(tool, key, tier):
    alone, = talk((0, Q, {"tools": [{"name": tool}]}))
    assert alone["impact_tier"] == tier and [k for k in ("schedule", "artifact", "notification", "clarifying_question") if alone[k]] == ([key] if key else [])
    first, second = talk((0, Q, {}), (1, "Put it in a tool", {"answer": "", "tools": [tool.upper()]}))
    assert first["impact_tier"] == tier and second["impact_tier"] == 0


def test_shares_errors_and_cancelled_turns():
    first, second = talk((0, Q, {}), (5, OTHER, {}), shares=(4,))
    assert first["share"] and first["impact_tier"] == 2 and not second["share"] and talk((0, Q, {}), shares=(0,))[0]["share"] and not talk((1, Q, {}), shares=(0,))[0]["share"] and talk((0, Q, {}), (5, OTHER, {}), shares=(9,))[1]["share"]
    a, b = talk((0, Q, {"status": "error"}), (1, OTHER, {"status": "error"}))
    assert not a["abandon"] and b["abandon"] and a["follow_ups"] == 1 and a["impact_tier"] == 1 and talk((0, Q, {"status": "cancelled"}))[0]["cancel"] and not talk((0, Q, {}))[0]["cancel"] and signals.conversation_signals([], [], BASE) == {}


def test_how_satisfied_somebody_seems():
    say = lambda status="ok", **s: signals.satisfaction(s, status)  # noqa: E731
    none = say()
    assert none["satisfaction"] == 0.72 and none["basis"] == ["base_rate"] and (none["low"], none["high"]) == (0.4, 1.0)
    for name in ("share", "schedule", "artifact", "notification", "follow_ups"):
        assert say(**{name: 1})["satisfaction"] > 0.72 and say(**{name: 1})["basis"] == [name]
    for name in ("rephrase", "cancel", "abandon", "stated_expectation"):
        assert say(**{name: True})["satisfaction"] < 0.72
    logit = math.log(0.72 / 0.28)
    for got, weight, total in ((say(thumb="up"), 3.0, 4), (say(thumb="down"), -3.5, 4), (say("error"), -2.0, 2), (say(rephrase=True), -1.2, 1), (say(thumb="down", rephrase=True), -4.7, 5), (say(follow_ups=3), 0.3, 0.5)):
        p = 1 / (1 + math.exp(-logit - weight))
        assert got["satisfaction"] == round(p, 3) and got["low"] == round(max(0, p - 0.32 / math.sqrt(1 + total)), 3) and got["high"] == round(min(1, p + 0.32 / math.sqrt(1 + total)), 3)


# ---- who is still worth asking ---------------------------------------------------------------------------------------------------------------
def found(agent, claim, confidence=0.9, **value):
    return {"agent": agent, "claim": claim, "value": value, "confidence": confidence}


def test_an_agent_is_asked_while_it_could_change_something():
    rules = engine.load_rules()
    could = lambda agent, *board, **kw: worth.could_matter(agent, list(board), rules, [], 0.7, [], **kw)  # noqa: E731
    wrong, right = found("verifier", "answer_incorrect", verified_value=1.0, answer_value=2.0), found("verifier", "answer_correct", verified_value=1.0, answer_value=1.0)
    assert could("diagnoser", wrong) and could("hunter", right) and could("somebody new", right) and could("diagnoser", right), "its question may yet arise"
    settled = [wrong, found("diagnoser", "context_cause", 0.95, sub_cause="wrong_source", basis="experiment", experiment="access_removed", asset="a.b")]
    assert could("diagnoser", wrong, failed=True) and could("diagnoser", right, failed=True)
    assert worth._answers("repairer", {"answer_incorrect"}, False) and worth._answers("repairer", {"answer_correct"}, False) is None and worth._answers("diagnoser", {"answer_correct"}, False) is None and len(worth._answers("diagnoser", set(), True)) == 2 and worth._answers("hunter", set(), True) and worth._answers("hunter", set(), False) is None
    with_cause, without = worth._answers("analyst", {"context_cause"}, False), worth._answers("analyst", set(), False)
    assert len(without) - len(with_cause) == len(worth.SUB_CAUSES) and len(worth._answers("reconciler", set(), True)) == 1 < len(worth._answers("reconciler", set(), False)) and could("sceptic", *settled) in (True, False)


# ---- figures of a score -------------------------------------------------------------------------------------------------------------------------
def test_figures_of_a_score_are_cut_where_they_mean_nothing(monkeypatch):
    """Seven cases, so that nothing comes out even: shares have four digits, rates of one cause three."""
    monkeypatch.setattr(engine, "decide", lambda findings, rules=None, precedents=(), review_threshold=0.7: findings)
    v = lambda verdict, sure=0.8, review=False, sub=None: {"verdict": verdict, "sub_cause": sub, "rule": "r", "confidence": sure, "needs_review": review}  # noqa: E731
    items = [{"item_id": f"i{n}", "case_id": f"c{n}", "label": label, "findings": f} for n, (label, f) in enumerate((("data_wrong", v("data_wrong")), ("data_wrong", v("data_wrong", 0.95)), ("data_wrong", v("belief_wrong")), ("belief_wrong", v("data_wrong", review=True)), ("belief_wrong", v("belief_wrong", 0.6)),
                                                                                                                     ("ai_wrong:wrong_source", v("ai_wrong", sub="wrong_filter")), ("org_disagrees", v("unresolved", 0.1, True))))]
    m = evals.score(items)
    assert (m["n"], m["accuracy"], m["cause_accuracy"], m["escaped"], m["escaped_rate"], m["review_rate"]) == (7, 0.5714, 0.4286, 1, 0.1429, 0.2857) and m["right_ids"] == ["i0", "i1", "i4", "i5"] and m["escaped_ids"] == ["i2"]
    assert (m["per_verdict"]["data_wrong"]["precision"], m["per_verdict"]["data_wrong"]["recall"]) == (0.667, 0.667) and reasoning.verdict_of("ai_wrong:x")[0] == "ai_wrong"


# ---- a case that is investigated again ----------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("known, kept", [(False, False), (True, True)])
def test_old_findings_are_no_evidence_about_a_new_failure(monkeypatch, known, kept):
    from core import pipeline
    from tests.behaviour.test_supervised import WRONG, Room
    r = Room(monkeypatch, verifier=[WRONG])
    r.add("findings", case_id=r.c["case_id"], agent="an_agent_not_sent", claim="source_unhealthy", value={"asset": "old.table", "check": "quality"}, evidence=[], confidence=0.9)
    monkeypatch.setattr(pipeline, "covering_case", lambda store, case: r.c if known else None)
    r.go()
    assert bool([f for f in r.store.select("findings", {"claim": "source_unhealthy"}) if f["value"]["asset"] == "old.table"]) is kept


def test_who_was_refused_is_on_record():
    from tests.control.people import Api
    b = Board()
    a = Api(b.store)
    try:
        assert a("GET", "/cases", "employee", "eve@example.invalid").status_code == 403 and a("GET", "/cases", "reviewer").status_code == 200
        one, = b.log("auth.refused")
        assert one["actor"] == "eve@example.invalid" and (one["detail"]["status"], one["detail"]["what"]) == (403, "GET /api/cases")
    finally:
        a.close()
