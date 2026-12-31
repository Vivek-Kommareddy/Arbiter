"""The Context Keeper: a slip is reported only where the conversation shows it."""
from __future__ import annotations

import pytest

from agents.context_keeper.agent import ContextKeeper
from core.platform import Asked, QuestionContext, Unavailable, Variant
from tests.investigators.b1_desk import SQL, TABLE, desk, route, run

K = ContextKeeper()
FEB = SQL.replace("2026-04-01", "2026-03-02").replace("2026-03-01", "2026-02-01").replace("2026-03-02", "2026-03-01")
WEST = " AND o.region = 'west'"
BEFORE = ("What was net revenue in February for West?", FEB + WEST)
FOLLOW = Asked("What was net revenue in March for West?", "net_revenue", "2026_03", "2026-03-01", "2026-04-01", "West", "total", 2, True)
WESTERN = route(filters={"region": "West"}, segment="West")


def follow(sql, question="And in March?", said=FOLLOW, path=WESTERN, earlier=(BEFORE,), **more):
    return run(K, desk("Net revenue was $1,000.", question, sql, earlier=list(earlier), said=said, path=path, **more))


def slips(found) -> set:
    return {(c, v["slot"]) for c in ("context_lost", "context_overcarried", "ambiguous_slot") for v in found.get(c, [])}


def test_a_follow_up_that_kept_everything_is_clear_and_says_what_was_asked():
    found = follow(SQL + WEST)
    assert slips(found) == set() and found["_cost"] == 0
    assert found["resolved_request"] == [{"metric": "net_revenue", "window": "2026_03", "window_start": "2026-03-01", "window_end": "2026-04-01", "grain": "total", "has_segment": True, "turns_used": 2, "changed": True}]


@pytest.mark.parametrize("path", [WESTERN, None])
def test_a_segment_set_earlier_and_missing_from_the_sql_was_lost(path):
    assert slips(follow(SQL, path=path)) == {("context_lost", "segment")}


def test_another_value_in_its_place_is_a_wrong_filter_and_not_a_lost_one():
    assert slips(follow(SQL + " AND o.region = 'east'")) == set() and slips(follow(SQL + " AND o.region <> 'west'")) == set()


def test_a_segment_the_question_names_itself_was_not_lost_from_the_conversation():
    assert slips(follow(SQL, "And for West in March?")) == set()
    assert slips(run(K, desk(question="What was net revenue in March for West?", sql=SQL, said=FOLLOW, path=WESTERN))) == set()          # one turn: nothing to lose


@pytest.mark.parametrize("sql", [None, "SELECT (", SQL + " UNION ALL " + SQL, SQL + " AND (o.region = 'west' OR o.x = 1)", SQL + " AND my_udf(o.region)", SQL + " AND o.region LIKE 'we%'"])
def test_sql_that_cannot_be_read_whole_shows_no_slip_and_is_not_called_clear(sql):
    found = follow(sql)
    assert slips(found) == set() and "resolved_request" not in found and found["skipped"] == [{"reason": "not_applicable"}]


SWITCH = Asked("What was gross margin last month?", "gross_margin", "last_month", "2026-03-01", "2026-04-01", None, "total", 1, False)


@pytest.mark.parametrize("path, listed, seen", [(route(filters={}), False, True), (route(filters={"region": "west"}), False, False), (None, False, False), (None, True, True), (route(unknown=["filters"]), True, True)])
def test_a_new_question_starts_afresh_and_a_filter_that_stayed_was_carried_over(path, listed, seen):
    config = {"endpoints": {"verifier_metric_views": {"net_revenue": {"view": TABLE, "segments": {"region": ["West", "East"]}}}}} if listed else None
    found = follow(SQL + WEST, "What was gross margin last month?", SWITCH, path, config=config)
    assert slips(found) == ({("context_overcarried", "segment")} if seen else set())


@pytest.mark.parametrize("sql, question, earlier", [
    (SQL + " AND o.status = 'complete'", "What was gross margin last month?", (BEFORE,)),                     # nobody spoke of it: the metric's own filter
    (SQL + WEST, "What was gross margin in the west last month?", (BEFORE,)),                                 # said again
    (SQL + WEST, "What was gross margin last month?", (("What was net revenue in February?", FEB),)),         # invented, not carried over
    (SQL + " AND o.region <> 'west'", "What was gross margin last month?", (BEFORE,)),
    (SQL + " AND o.region IN ('west', 'east')", "What was gross margin last month?", (BEFORE,))])
def test_a_condition_the_conversation_did_not_leave_behind_is_not_called_carried_over(sql, question, earlier):
    assert slips(follow(sql, question, SWITCH, route(filters={}), earlier)) == set()


def test_a_follow_up_that_changes_the_segment_and_keeps_the_old_one():
    said = Asked("What was net revenue in February for East?", "net_revenue", "2026_02", "2026-02-01", "2026-03-01", "East", "total", 2, True)
    assert slips(follow(FEB + WEST, "And for East?", said, route(filters={"region": "East"}))) == set()          # the column belongs to the route: a wrong value there is Forensic's
    assert slips(follow(FEB + WEST, "And for East?", said, route(filters={}))) == {("context_overcarried", "segment")}


@pytest.mark.parametrize("sql, slip", [(FEB + WEST, ("context_overcarried", "window")), (f"SELECT SUM(o.net_amount) AS v FROM {TABLE} o WHERE o.region = 'west'", ("context_lost", "window")),
                                       (SQL.replace("2026-03-01", "2026-01-01").replace("2026-04-01", "2026-04-16") + WEST, ("context_lost", "window")),
                                       (SQL.replace("2026-03-01", "2025-03-01").replace("2026-04-01", "2025-04-01") + WEST, None), (SQL.replace("2026-04-01", "2026-03-20") + WEST, None)])
def test_a_period_kept_or_dropped_is_a_slip_and_any_other_wrong_period_is_not(sql, slip):
    assert slips(follow(sql)) == ({slip} if slip else set())


def test_the_year_so_far_is_no_slip_when_the_conversation_spoke_of_a_year():
    ytd = SQL.replace("2026-03-01", "2026-01-01").replace("2026-04-01", "2026-04-16") + WEST
    said = Asked("What was net revenue last year for West?", "net_revenue", "last_year", "2025-01-01", "2026-01-01", "West", "total", 2, True)
    assert slips(follow(ytd, "And last year?", said)) == set()


def test_what_nothing_completes_is_open_and_so_is_a_metric_with_two_readings():
    found = run(K, desk(question="And in March?", earlier=[("What was the thing?", None)], said=Asked("And in March?"), known=QuestionContext()))
    assert found["ambiguous_slot"] == [{"slot": "metric"}] and "resolved_request" not in found
    known = QuestionContext("value", ambiguous=True, variants=[Variant("neighbor_metric", "a"), Variant("neighbor_metric", "b"), Variant("rewording", "c")])
    assert run(K, desk(question="What was value last month?", said=Asked("What was value last month?"), known=known))["ambiguous_slot"] == [{"slot": "metric", "candidates": 2}]


def test_no_word_of_a_question_or_of_the_sql_reaches_a_finding():
    c = desk("x 1", "And for Dana Whitfield?", SQL + " AND o.region = 'Dana Whitfield'", earlier=[("Net revenue for West?", SQL + WEST)], path=WESTERN,
             said=Asked("Net revenue for Dana Whitfield?", "net revenue of Dana", "dana whitfield", "soon", "later", "Dana Whitfield", "by Dana!", 2, True))
    found = run(K, c)
    assert "whitfield" not in str(found).lower() and "!" not in str(found) and "window_start" not in found["resolved_request"][0]


@pytest.mark.parametrize("where", ["resolve", "describe", "certified_route"])
def test_an_outage_is_passed_on(where):
    c = desk("Net revenue was $1,000.", "And in March?", SQL, earlier=[BEFORE], said=FOLLOW, path=WESTERN, gone=(where,))
    with pytest.raises(Unavailable):
        K.execute(c)
