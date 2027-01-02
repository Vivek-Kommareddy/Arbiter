"""Each sentence Arbiter can send, with the facts under which it is true, and what makes it untrue."""
import random
import re

import pytest

from core import privacy, truth
from tests.behaviour.desk import Board

AT = "2026-11-02T09:00:00.000Z"


def found(claim, **value):
    return {"claim": claim, "value": value}


def sent(type, state="handed_off", **kw):
    return {"fix_id": "f2", "type": type, "state": state, "handed_off_at": AT, "title": "t", "cause": None, "proof": {}, **kw}


def facts(verdict="ai_wrong", sub=None, findings=(), fixes=(), **kw):
    return {"fix": {"fix_id": "f1", "undo": {}, "handoff_ref": None}, "verdict": {"verdict": verdict, "sub_cause": sub, "contributing": []}, "findings": list(findings), "fixes": list(fixes), "earlier": [], "recalls": [], "recall": None, "question": "How much?", "thumb": "down", **kw}


OPEN = found("visibility_full")
WRONG = found("answer_incorrect", answer_value=120, verified_value=100)
RIGHT = found("answer_correct", answer_value=100, verified_value=100)


def recall(corrected=100, wrong=120, reason="corrected", verdict="ai_wrong", findings=(OPEN,), **kw):
    return facts(verdict, findings=findings, recall={"recall_id": "r1", "corrected_value": corrected, "wrong_value": wrong, "reason": reason}, **kw)


STALE = recall(None, reason="source_was_stale", verdict="data_wrong")
LATE, FAILED, CHANGED = found("source_unhealthy", check="freshness", age_hours=30.2, asset="a.b.c"), found("source_unhealthy", check="quality", asset="a.b.c"), found("source_unhealthy", check="changed_just_before", age_hours=2, asset="a.b.c")
TRUE = {     # claim -> (the facts, the sentence)
    "flagged": (facts(), 'Thank you for flagging the answer to "How much?".'), "flagged_any": (facts(question=None), "Thank you for flagging an answer."), "asked": (facts(thumb=None), 'You asked "How much?".'), "marked": (facts(), 'You marked the answer to "How much?" as unhelpful.'),
    "answer_was_wrong": (facts(sub="wrong_source"), "The answer was wrong."), "answer_said": (facts(findings=[WRONG]), "It said 120."), "certified_figure": (facts(findings=[WRONG, OPEN]), "The certified figure is 100."),
    "figure_withheld": (facts(findings=[WRONG]), None), "owner_told": (facts("data_wrong", fixes=[sent("data_incident")]), "The owner of the data has been told."), "platform_told": (facts(fixes=[sent("data_incident", cause="ai_wrong:tool_error")]), None),
    "proved": (facts(fixes=[sent("ontology_page", proof={"status": "passed"})]), None), "sent_before": (facts(earlier=[sent("ontology_page"), sent("data_incident", handed_off_at="2026-10-01T00:00:00Z")]), "The same problem was reported before, and what was found was passed on on 2026-11-02."),
    "data_was_wrong": (facts("data_wrong"), None), "answer_matched_table": (facts("data_wrong", findings=[RIGHT]), None), "table_late": (facts("data_wrong", findings=[LATE]), "One table had not been updated for 30 hours when you asked."),
    "table_out_of_date": (facts("data_wrong", findings=[LATE]), None), "table_failed_check": (facts("data_wrong", findings=[FAILED]), None), "table_changed": (facts("data_wrong", findings=[CHANGED]), "One table had changed 2 hours before you asked."),
    "figure_was_right": (facts("belief_wrong"), None), "recomputed": (facts("belief_wrong", findings=[RIGHT]), None), "compared": (facts("belief_wrong", findings=[RIGHT]), None), "source_sound": (facts("belief_wrong", findings=[found("source_healthy")]), None),
    "definitions_differ": (facts("org_disagrees", findings=[found("dual_definition", definitions=2)]), None), "teams_differ": (facts("org_disagrees", findings=[found("rating_split", teams_up=["a"], teams_down=["b"])]), None), "definition_contested": (facts("org_disagrees"), None),
    "not_settled": (facts("unresolved"), None), "person_read": ({**facts(), "verdict": {"verdict": "ai_wrong", "reviewer": "ann"}}, None),
    "recall_answer": (recall(), None), "recall_data": (STALE, None), "recall_question": (recall(), 'Your question: "How much?".'), "recall_said": (recall(), "The answer you received: 120."), "recall_figure": (recall(), "Corrected figure: 100."), "recall_no_figure": (STALE, None), "recall_figure_withheld": (recall(findings=[]), None),
    "taken_back_wrong": (recall(), None), "taken_back_stale": (STALE, None), "taken_back_data": (recall(None, reason="unknown"), None), "taken_back_unknown": (STALE, None), "taken_back_withheld": (recall(findings=[]), None), "taken_back_figure": (recall(), "The certified figure for it is 100."),
    **{f"cause_{s}": (facts(sub=s), None) for s in truth.CAUSE_SAID}, **{f"like_{s}": (facts(sub=s), None) for s in truth.CAUSE_SAID}, **{f"sent_{t}": (facts(fixes=[sent(t)]), None) for t in truth.SENT_SAID},
}
TRUE.update({n: ({**facts(), "before": [sent("ontology_page", handed_off_at=at) for at in days]}, words) for n, days, words in [
    ("tried_once", [AT], "Tried before: 1 earlier fix for this case, the last sent on 2026-11-02, did not hold."), ("tried_often", [AT, "2026-10-01T00:00:00Z"], "Tried before: 2 earlier fixes for this case, the last sent on 2026-11-02, did not hold."),
    ("reported_once", [AT], "This has been reported once before, on 2026-11-02, and the question came back."), ("reported_often", ["2026-10-01T00:00:00Z", AT, AT], "This has been reported 3 times before, last on 2026-11-02, and the question came back.")]})
# Why a figure that was checked is still not stated. These came with the fourth wave; a version without them has nothing to prove here.
DISPUTED, UNSOUND = found("check_conflict", between="second_route"), found("source_unhealthy", check="quality", asset="a.b.c", material="yes")
TRUE.update({n: (f, None) for n, f in {"figure_disputed": facts(findings=[WRONG, OPEN, DISPUTED]), "figure_unsound": facts(findings=[WRONG, OPEN, UNSOUND]), "recall_figure_disputed": recall(findings=(OPEN, DISPUTED)), "recall_figure_unsound": recall(findings=(OPEN, UNSOUND)),
                                       "taken_back_disputed": recall(findings=(OPEN, DISPUTED)), "taken_back_unsound": recall(findings=(OPEN, UNSOUND))}.items() if n in truth.CLAIMS})


@pytest.mark.parametrize("name", sorted(TRUE))
def test_a_sentence_is_said_where_it_is_true_and_checked_the_same_way(name):
    f, words = TRUE[name]
    said = truth.sentence(name, f)
    assert said and (words is None or said == words) and truth.check(name, f) is True is truth.check(said, f)
    assert truth.report(said, f) in [[{"claim": n, "sentence": said, "true": True, "why": None}] for n, c in truth.CLAIMS.items() if c.text == truth.CLAIMS[name].text]
    empty = {k: [] if isinstance(v, list) else None for k, v in f.items() if k != "fix"} | {"fix": f["fix"]}
    if name not in ("figure_withheld",):
        assert truth.check(name, empty) is False and truth.sentence(name, empty) is None and truth.report(said, empty)[0]["why"]
    assert truth.check(name, {"fix": {}}) is None, "facts that were not handed in are not false"


def test_every_sentence_is_proved_or_is_advice():
    assert set(truth.CLAIMS) == set(TRUE) | {n for n, c in truth.CLAIMS.items() if c.holds is None}
    for n, c in truth.CLAIMS.items():
        if c.holds is None:
            assert truth.check(n, facts()) is None and truth.sentence(n, facts()) == c.text and truth.check(c.text, facts()) is True, "advice alone holds nothing back"


@pytest.mark.parametrize("name, f", [
    ("flagged", facts(thumb="up")), ("flagged", facts(question=None)), ("flagged_any", facts(thumb=None)), ("marked", facts(thumb="up")), ("asked", facts(question=None)), *[("answer_was_wrong", facts(sub=s)) for s in ("access_gap", "tool_error", "should_have_asked")], ("answer_was_wrong", facts("data_wrong")),
    ("certified_figure", facts(findings=[WRONG])), ("certified_figure", facts("data_wrong", findings=[RIGHT, OPEN])), ("certified_figure", facts(findings=[RIGHT, OPEN])), ("certified_figure", facts(findings=[WRONG, OPEN, found("visibility_scoped")])), ("certified_figure", facts(findings=[WRONG, OPEN, found("visibility_unknown")])),
    ("figure_withheld", facts(findings=[WRONG, OPEN])), ("figure_withheld", facts(findings=[found("answer_incorrect", answer_value=1)])), ("owner_told", facts(fixes=[sent("data_incident", "approved")])), ("owner_told", facts(fixes=[sent("data_incident", handed_off_at=None)])), ("owner_told", facts(fixes=[sent("data_incident", "reverted")])),
    ("owner_told", facts(sub="tool_error", fixes=[sent("data_incident")])), ("platform_told", facts(fixes=[sent("data_incident")])), ("platform_told", facts(sub="tool_error", fixes=[sent("data_incident", cause="data_wrong")])), ("proved", facts(fixes=[sent("ontology_page", proof={"status": "passed"}), sent("agent_instruction")])), ("proved", facts(fixes=[sent("data_incident", proof={"status": "passed"})])),
    ("sent_before", facts(earlier=[sent("reply")])), ("answer_matched_table", facts("data_wrong", findings=[RIGHT, WRONG])), ("answer_matched_table", facts(findings=[RIGHT])), ("table_late", facts(findings=[FAILED])), ("table_failed_check", facts(findings=[LATE])), ("table_late", facts(findings=[{**LATE, "value": {**LATE["value"], "material": "no"}}])),
    ("table_late", {**STALE, "findings": [LATE]}), ("table_late", facts(findings=[found("source_unhealthy", check="freshness", age_hours=0.049)])), ("table_late", facts(findings=[found("source_unhealthy", check="freshness", age_hours=True)])), ("table_late", facts(findings=[found("source_unhealthy", check="freshness", age_hours=float("nan"))])),
    ("recomputed", facts(findings=[RIGHT, WRONG])), ("compared", facts(findings=[RIGHT, WRONG])), ("source_sound", facts(findings=[found("source_healthy"), LATE])), ("definitions_differ", facts("org_disagrees", findings=[found("dual_definition", definitions=1)])), ("definitions_differ", facts(findings=[found("dual_definition", definitions=2)])),
    ("definitions_differ", facts("org_disagrees", findings=[found("definition_match", definition="a"), found("definition_match", definition="a")])), ("teams_differ", facts("org_disagrees", findings=[found("rating_split", teams_up=["a"], teams_down=[])])), ("teams_differ", facts("org_disagrees", findings=[found("rating_split", teams_up=[], teams_down=["a"])])),
    ("teams_differ", facts(findings=[found("rating_split", teams_up=["a"], teams_down=["b"])])), ("recall_answer", STALE), ("recall_answer", recall(verdict="belief_wrong")), ("recall_data", recall()), ("recall_data", facts("data_wrong")), ("recall_no_figure", recall()), ("recall_no_figure", facts()), ("recall_figure", recall(findings=[])),
    ("recall_figure_withheld", recall()), ("taken_back_wrong", STALE), ("taken_back_stale", recall()), ("taken_back_data", STALE), ("taken_back_data", recall()), ("taken_back_data", facts()), ("taken_back_unknown", recall()), ("taken_back_unknown", facts()), ("taken_back_withheld", recall()), ("table_out_of_date", recall(None, reason="unknown", findings=[LATE])),
    *[(f"like_{s}", facts("data_wrong", sub=s)) for s in truth.CAUSE_SAID], ("cause_wrong_source", facts(sub="wrong_filter"))])
def test_what_makes_it_untrue(name, f):
    assert truth.check(name, f) is False and truth.sentence(name, f) is None


@pytest.mark.parametrize("name, f", [
    ("definitions_differ", facts("org_disagrees", findings=[found("definition_match", definition="a"), found("definition_match", definition="b")])), ("recall_answer", recall(verdict="data_wrong")), ("owner_told", facts(sub="tool_error", fixes=[sent("data_incident", cause="data_wrong")])), ("platform_told", facts(sub="tool_error", fixes=[sent("data_incident")])),
    ("table_late", facts(findings=[found("source_unhealthy", check="freshness", age_hours=0.05)])), ("table_out_of_date", {**STALE, "findings": []}), ("certified_figure", facts("belief_wrong", findings=[RIGHT, OPEN])), ("table_changed", facts(findings=[{**CHANGED, "value": {**CHANGED["value"], "material": "unknown"}}])),
    ("data_was_wrong", {**facts(), "verdict": {"verdict": "ai_wrong", "sub_cause": "wrong_source", "contributing": [{"cause": "data_wrong"}]}}), ("cause_wrong_filter", {**facts(), "verdict": {"verdict": "ai_wrong", "sub_cause": "wrong_source", "contributing": [{"cause": "ai_wrong:wrong_filter"}, {"cause": None}]}})])
def test_what_else_makes_it_true(name, f):
    assert truth.check(name, f) is True


@pytest.mark.parametrize("sub, part", list(truth.SEEN.items()))
def test_a_cause_the_statement_disproves_is_not_told(sub, part):
    of = lambda *outcomes: truth.check(f"cause_{sub}", facts(sub=sub, findings=[found("sql_part", part=p, outcome=o) for p, o in outcomes]))  # noqa: E731
    assert of((part, "same")) is False and of((part, "different")) is True is of((part, "cannot_tell")) is of((part, "same"), (part, "different")) is of(("grain", "same"))
    assert truth.check("cause_missing_knowledge", facts(sub="missing_knowledge", findings=[found("sql_part", part=part, outcome="same")])) is True


def test_the_owner_has_been_told_only_once_every_table_was_named():
    two = [LATE, found("source_unhealthy", check="quality", asset="a.b.d")]
    of = lambda found_, *titles: truth.check("owner_told", facts("data_wrong", findings=found_, fixes=[sent("data_incident", title=t) for t in titles]))  # noqa: E731
    assert of(two, "Late: a.b.c") is False and of(two, "Late: a.b.c", "Failed: a.b.d") is True and of([LATE, LATE], "x") is True and of(two, "Late: a.b.c", "xa.b.d") is False


def test_which_recall_a_notice_is_about():
    rows = [{"recall_id": i, "corrected_value": v, "wrong_value": 1, "reason": "corrected"} for i, v in (("r1", 10), ("r2", 20))]
    of = lambda **fix: truth.sentence("recall_figure", facts(findings=[OPEN], recalls=rows, fix={"undo": None, "handoff_ref": None, **fix}))  # noqa: E731
    assert of(undo={"recall_id": "r2"}) == "Corrected figure: 20." == of(handoff_ref="r2") and of(undo={"recall_id": "r1"}, handoff_ref="r2") == "Corrected figure: 10." and of(undo={"recall_id": "r9"}) is None is of()


def test_a_figure_is_told_apart_from_the_one_beside_it():
    assert [truth.num(v) for v in (0, -0.0, 7, 7.0, 0.042, 0.04267, 999.94, 999.996, 1000.4, 1234567.89, -12.5, 12.345)] == ["0", "0", "7", "7", "0.042", "0.04267", "999.94", "1,000", "1,000", "1,234,568", "-12.5", "12.35"]
    assert truth.num(1000.4, 1000.2) == "1,000.4" and truth.num(1000.4, 1000.4) == "1,000" and truth.num(0.12345, 0.12346) == "0.12345" and truth.num(1000, 1000.3) == "1,000"
    rng = random.Random(5)
    for _ in range(3000):
        v = rng.choice([1, -1]) * rng.random() * 10 ** rng.randint(-5, 9)
        other = v * (1 + rng.choice([0, 1e-3, 1e-5, -1e-4]))
        back = float(truth.num(v).replace(",", ""))
        assert abs(back - v) <= max(abs(v) * 5.1e-4, 1e-12) or abs(back - v) <= 0.5 and abs(v) >= 1000, v
        assert other == v or truth.num(v, other) != truth.num(other, v), (v, other)


def test_hours_and_questions_as_they_are_written():
    assert [truth.hours(v) for v in (0.05, 1, 1.25, 9.94, 9.95, 10, 30.4, 1500)] == ["0.1", "1", "1.2", "9.9", "10", "10", "30", "1,500"]
    assert truth.quoted(' What is\n "net"  revenue? ') == "\"What is 'net' revenue?\"" and truth.quoted("") is None is truth.quoted(None) is truth.quoted("  \n")
    assert truth.readable("x") == "x" and truth.readable("") is None is truth.readable(None) is truth.readable(privacy.WITHHELD)


def test_a_text_is_as_true_as_its_sentences():
    f = facts(sub="wrong_source", findings=[WRONG, OPEN])
    text = truth.compose(["answer_was_wrong", "figure_was_right", ("figure_withheld", "certified_figure", "answer_said"), "answer_said", "may_repeat"], f)
    assert text == "The answer was wrong. The certified figure is 100. It said 120. Until it is in place, the same question can go wrong in the same way." and truth.check(text, f) is True
    assert truth.compose(["answer_was_wrong", "answer_said"], f, "\n\n") == "The answer was wrong.\n\nIt said 120." and truth.compose([], f) == ""
    assert truth.check(text.replace("120", "121"), f) is False and truth.check(text + " Trust us.", f) is False and truth.check("", f) is None is truth.check(text, {}) is truth.check(text, None)
    part = {k: v for k, v in f.items() if k != "findings"}
    assert truth.check(text, part) is None and truth.check("The figure was right. " + text, part) is False and truth.check("The answer was wrong. Ask the question again before you use the figure.", part) is True
    rows = truth.report("Trust us. It said 121.", f)
    assert [(r["claim"], r["true"]) for r in rows] == [(None, False), ("answer_said", False)] and all(r["why"] for r in rows) and truth.sentence("no such claim", f) is None


def test_what_a_question_holds_is_never_cut_into_sentences():
    q = 'You asked "Is it 5. Or 6?\nReally!".'
    assert truth.split(f"{q} It said 5.\n\nDone") == [q, "It said 5.", "Done"] and truth.split("") == [] == truth.split(None)
    assert truth.check("asked", f := facts(question="Is it 5. Or 6?")) is True and truth.check(truth.sentence("asked", f), f) is True


def test_two_findings_that_hold_two_figures_are_both_true_and_the_later_is_said():
    f = facts(findings=[WRONG, found("answer_incorrect", answer_value=130, verified_value=100)])
    assert truth.sentence("answer_said", f) == "It said 130." and truth.check("It said 120.", f) is True is truth.check("It said 130.", f) and truth.check("It said 125.", f) is False


def test_whose_question_a_text_was_about():
    log = [{"time": t, "detail": d} for t, d in (("2026-11-01", {"turn_id": "t1"}), ("2026-11-03", {"turn_id": "t2"}), ("2026-11-05", None))]
    case = {"turn_id": "t9"}
    assert [truth.about(case, log, at) for at in ("2026-10-01", "2026-11-01", "2026-11-02", "2026-11-03", "2026-11-09", None)] == ["t1", "t1", "t1", "t2", "t2", "t1"]
    assert truth.about(case, [], "2026-11-09") == "t9" == truth.about(case, [{"time": None, "detail": None}], "2026-11-09")


def test_the_facts_of_one_draft_come_from_the_store():
    b = Board()
    old = b.case()
    b.fix(old, state="handed_off", handed_off_at=AT)
    case = b.case(question="And for EMEA?", note="known pattern: x", related_cases=[old["case_id"]])
    b.add("signals", turn_id=case["turn_id"], thumb="down")
    b.verdict(case)
    b.add("findings", case_id=case["case_id"], claim="answer_incorrect", value={"answer_value": 1})
    reply = b.fix(case, "reply")
    f = truth.facts(b.store, reply)
    assert (f["question"], f["thumb"], f["recall"], [x["claim"] for x in f["findings"]], f["verdict"]["verdict"], f["fixes"], len(f["earlier"])) == ("And for EMEA?", "down", None, ["answer_incorrect"], "ai_wrong", [], 1) and f["asked_at"]
    b.store.update("cases", {"case_id": case["case_id"]}, {"note": "other"})
    assert truth.facts(b.store, reply)["earlier"] == []
    turn = b.add("turns_redacted", question="Another person's", person_hash="p")
    rec = b.add("recalls", case_id=case["case_id"], turn_id=turn["turn_id"])
    for tie in ({"undo": {"recall_id": rec["recall_id"]}}, {"handoff_ref": rec["recall_id"]}):
        f = truth.facts(b.store, b.fix(case, "recall_notice", **tie))
        assert f["recall"] == rec and f["question"] == "Another person's" and f["thumb"] is None
    f = truth.facts(b.store, b.fix(case, "recall_notice"))
    assert f["recall"] is None and f["question"] is None and truth.facts(b.store, {**reply, "case_id": "gone"})["question"] is None


def test_the_words_stand_as_whole_sentences():
    for c in truth.CLAIMS.values():
        filled = c.say(q='"x"', n="1", d="2026-11-02")
        assert truth.split(filled) == [filled] and re.fullmatch(r'[A-Z].*\.', filled) and c.shape.fullmatch(filled) and (c.holds is None or c.why.endswith("."))
