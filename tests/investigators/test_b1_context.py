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


@pytest.mark.parametrize("sql, slip", [(FEB + WEST, ("context_overcarried", "window")), (f"SELECT SUM(o.net_amount) AS v FROM {TABLE} o WHERE o.region = 'west'", None),      # March was named in this very turn: nothing that had been set was lost
                                       (SQL.replace("2026-03-01", "2026-01-01").replace("2026-04-01", "2026-04-16") + WEST, ("context_lost", "window")),
                                       (SQL.replace("2026-03-01", "2025-03-01").replace("2026-04-01", "2025-04-01") + WEST, None), (SQL.replace("2026-04-01", "2026-03-20") + WEST, None)])
def test_a_period_kept_or_dropped_is_a_slip_and_any_other_wrong_period_is_not(sql, slip):
    assert slips(follow(sql)) == ({slip} if slip else set())


def test_a_period_set_earlier_and_missing_from_the_sql_was_lost():
    said = Asked("What was net revenue in February for East?", "net_revenue", "2026_02", "2026-02-01", "2026-03-01", "East", "total", 2, True)
    bare = f"SELECT SUM(o.net_amount) AS v FROM {TABLE} o WHERE o.region = 'east'"
    assert slips(follow(bare, "And for East?", said, route(filters={"region": "East"}))) == {("context_lost", "window")}
    assert slips(follow(bare, "And for East between 1 and 28 February?", said, route(filters={"region": "East"}))) == set()


NAMED = [  # what the turn says after a turn about West, what it asks for by its name, and whether it names the period itself: yes, no, or nobody can tell
    *[(q, "2026_03", True) for q in ("And in March?", "And for East in March?", "What about March 2026?", "In March, please", "what was net revenue for East during March?")],
    *[(q, "last_month", True) for q in ("And last month?", "And for East last month?", "How about last month for the East?", "and the previous month?")],
    ("And over the last 30 days?", "last_30_days", True),
    *[(q, "last_month", False) for q in ("And for East?", "And the month before that?", "And the previous period?", "And for East in the period you asked about?", "And for the specified period?", "And the same month last year?", "It may be East", "")],
    *[(q, "last_month", None) for q in ("And for East? I need it today", "And for East? The board meets on 3 March", "And East? you told me 5M last month", "And for East, more than last month?", "And for East? Last month was higher", "And last quarter?", "And for East in 2026?",
                                         "And for East between 1 and 31 March?", "And last month, or this month?", "And last month against the month before?", "And for the March team?", "And by 2026-03?", "East, before 31.3.")]]


@pytest.mark.parametrize("question, window, own", NAMED)
def test_a_word_of_time_is_the_period_asked_about_only_where_the_turn_asks_for_it(question, window, own):
    """The SQL has lost the period. If the turn named it, that is a slip of the query; if an earlier one did, it was lost; if nobody can tell, a person looks."""
    said = Asked("What was net revenue in March for East?", "net_revenue", window, "2026-03-01", "2026-04-01", "East", "total", 2, True)
    bare = f"SELECT SUM(o.net_amount) AS v FROM {TABLE} o WHERE o.region = 'east'"
    found = follow(bare, question, said, route(filters={"region": "East"}))
    assert slips(found) == ({("context_lost", "window")} if own is False else set())
    assert ("resolved_request" in found) is (own is not None)


def test_a_period_was_lost_or_kept_only_where_the_turn_before_had_another_one_to_lose_or_to_keep():
    """East is asked for, for the February of the turn before. What that turn's own SQL had wrong is not a slip between the two."""
    said = Asked("What was net revenue in February for East?", "net_revenue", "2026_02", "2026-02-01", "2026-03-01", "East", "total", 2, True)
    east, bare = route(filters={"region": "East"}), f"SELECT SUM(o.net_amount) AS v FROM {TABLE} o WHERE o.region = '{{}}'"
    now = lambda sql, *before: follow(sql, "And for East?", said, east, tuple((q, s) for q, s in zip((BEFORE[0], "And again?"), before)))  # noqa: E731
    assert slips(now(bare.format("east"), FEB + WEST)) == {("context_lost", "window")} == slips(now(bare.format("east"), FEB + WEST, bare.format("west")))
    for sql, before in ((bare.format("east"), bare.format("west")), (bare.format("east"), "SELECT ("), (SQL + " AND o.region = 'east'", SQL + WEST)):
        assert slips(now(sql, before)) == set(), before
    assert slips(follow(FEB + WEST)) == {("context_overcarried", "window")}, "March was asked for in this turn, and February stayed"


@pytest.mark.parametrize("before, slip, told", [
    (FEB, set(), True), (FEB + " AND o.region = 'east'", set(), True),                # left out, or wrong, in the turn before as well: a filter that is missing each time
    (FEB + " AND my_udf(o.region)", set(), False), (None, set(), False),                 # nobody can read whether it was there
    (FEB + WEST, {("context_lost", "segment")}, True)])
def test_a_segment_was_lost_only_where_a_statement_before_had_it(before, slip, told):
    found = follow(SQL, earlier=((BEFORE[0], before),))
    assert slips(found) == slip and ("resolved_request" in found) is told


def test_a_count_over_two_tables_before_is_read_by_the_one_the_certified_route_counts():
    """COUNT(*) over orders and customers may count either, and the certified route only looks customers up."""
    looked = "SELECT COUNT(*) AS v FROM {t} o JOIN main.sales.customers c ON c.customer_id = o.customer_id WHERE o.order_date >= '2026-02-01' AND o.order_date < '2026-03-01' AND c.region = 'west'".format(t=TABLE)
    path = route(measure="order_id", aggregate="count", filters={"region": "West"}, segment="West", joins=[{"table": "main.sales.customers", "on": ["customer_id"], "keys": ["customer_id"], "kind": "many_to_one"}])
    found = follow(SQL.replace("SUM(o.net_amount)", "COUNT(*)"), path=path, earlier=((BEFORE[0], looked),))
    assert slips(found) == {("context_lost", "segment")}


def test_a_segment_that_two_turns_kept_apart_was_still_there():
    assert slips(follow(SQL, earlier=((BEFORE[0], FEB + WEST), ("And in January?", FEB)))) == {("context_lost", "segment")}


def test_the_year_so_far_is_no_slip_when_the_conversation_spoke_of_a_year():
    ytd = SQL.replace("2026-03-01", "2026-01-01").replace("2026-04-01", "2026-04-16") + WEST
    said = Asked("What was net revenue last year for West?", "net_revenue", "last_year", "2025-01-01", "2026-01-01", "West", "total", 2, True)
    found = follow(ytd, "And last year?", said)
    assert slips(found) == set() and "resolved_request" not in found          # the words were misread, or the period was lost: a person looks


def test_in_january_the_year_so_far_may_be_the_month_so_far():
    """The running month in place of the one asked for is a wrong period; the year so far is what is left when the period was lost. On 10 January they are the same days."""
    def found(at, start, end, asked):
        c = desk("Net revenue was $1,000.", "And in November?" if asked[1] == "2025-12-01" else "And in Q4 2025?", SQL.replace("2026-03-01", start).replace("2026-04-01", end) + WEST, earlier=[BEFORE], path=WESTERN,
                 said=Asked("What was net revenue then for West?", "net_revenue", None, *asked, "West", "total", 2, True))
        c.turn["time"] = at
        c.store.update("turns", {"turn_id": "t_0"}, {"time": "2026-01-01T00:00:00Z"})
        return run(K, c)
    month, quarter = ("2025-11-01", "2025-12-01"), ("2025-10-01", "2026-01-01")
    for at, end, asked, lost in (("2026-01-10T10:00:00Z", "2026-01-11", month, False), ("2026-02-10T10:00:00Z", "2026-02-11", month, True), ("2026-02-10T10:00:00Z", "2026-02-11", quarter, False), ("2026-04-10T10:00:00Z", "2026-04-11", quarter, True)):
        got = found(at, "2026-01-01", end, asked)
        assert slips(got) == ({("context_lost", "window")} if lost else set()) and ("resolved_request" in got) is lost, (at, asked)


def test_the_year_so_far_that_was_asked_for_was_not_lost_when_a_day_is_missing():
    said = Asked("What was net revenue year to date for West?", "net_revenue", "ytd", "2026-01-01", "2026-04-16", "West", "total", 2, True)
    found = follow(SQL.replace("2026-03-01", "2026-01-01").replace("2026-04-01", "2026-04-15"), "And year to date?", said)
    assert slips(found) == {("context_lost", "segment")}


@pytest.mark.parametrize("window, start, end", [("this_month", "2026-04-01", "2026-05-01"), ("this_quarter", "2026-04-01", "2026-07-01"), ("this_year", "2026-01-01", "2027-01-01")])
@pytest.mark.parametrize("until, slip", [("2026-04-16", False), ("2026-04-15", False), (None, False), ("2026-04-02", True)])
def test_a_period_that_is_still_running_up_to_today_was_not_carried_over(window, start, end, until, slip):
    """Rows of a running period end today, however the statement writes the end of it. One that stops earlier is another period, and here the
    turn before was asked for the same one: it was wrong from the start and not kept by mistake, so nothing is called clear and a person looks."""
    sql = SQL.replace("2026-03-01", start).replace("2026-04-01'", f"{until or end}'") if start != "2026-04-01" else f"SELECT SUM(o.net_amount) AS v FROM {TABLE} o WHERE o.order_date >= '{start}' AND o.order_date < '{until or end}'"
    said = Asked(f"What was net revenue {window.replace('_', ' ')} for West?", "net_revenue", window, start, end, "West", "total", 2, True)
    found = follow(sql + WEST, "And for West?", said, earlier=((f"What was net revenue {window.replace('_', ' ')}?", sql),))
    assert slips(found) == set() and ("resolved_request" not in found) is slip


def test_the_year_so_far_is_the_year_up_to_today_and_not_up_to_some_day():
    for end, slip in (("2026-04-16", True), ("2026-04-15", True), ("2026-03-10", False), ("2026-02-01", False)):       # a period that ends elsewhere is wrong in another way
        ytd = SQL.replace("2026-03-01", "2026-01-01").replace("2026-04-01", end) + WEST
        assert slips(follow(ytd)) == ({("context_lost", "window")} if slip else set()), end


@pytest.mark.parametrize("sql, earlier", [
    (SQL.replace("orders_certified", "orders_west"), BEFORE),                                                                      # the table itself holds only the west
    (SQL + " AND o.region_id = 7", ("What was net revenue in February for West?", FEB + " AND o.region_id = 7")),               # the west by its number, as before
    (SQL + " AND o.area_cd = 'R7'", ("What was net revenue in February for West?", FEB + " AND o.area_cd = 'R7'"))])
def test_a_segment_that_a_table_or_a_code_may_hold_is_not_called_lost(sql, earlier):
    assert slips(follow(sql, earlier=(earlier,))) == set()


def test_a_segment_lost_from_the_table_of_the_turn_before_is_lost_wherever_the_certified_figure_comes_from():
    old = "main.sales.orders_raw"
    assert slips(follow(SQL.replace(TABLE, old), earlier=((BEFORE[0], (FEB + WEST).replace(TABLE, old)),))) == {("context_lost", "segment")}
    assert slips(follow(SQL + " AND o.status = 'complete'")) == {("context_lost", "segment")}         # a condition of another kind holds nothing of it


def test_a_turn_that_failed_dropped_nothing():
    assert slips(follow(SQL, status="error")) == set() and slips(follow(FEB + WEST, status="error")) == set()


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


def test_a_period_written_up_to_a_day_is_lost_as_well_whichever_way_its_last_day_is_read():
    """BETWEEN two dates is the whole of the last day in a column of dates, and its midnight in a column of times."""
    ytd = f"SELECT SUM(o.net_amount) AS v FROM {TABLE} o WHERE o.region = 'west' AND o.order_date BETWEEN '2026-01-01' AND '2026-04-15'"
    march = ytd.replace("2026-01-01", "2026-03-01").replace("2026-04-15", "2026-03-31")
    assert slips(follow(ytd)) == {("context_lost", "window")} and slips(follow(march)) == set()


def test_a_segment_is_carried_over_whatever_a_label_of_the_period_stands_for():
    """Nobody here can turn `rolling_4w` into dates. The conditions beside it are read all the same."""
    found = follow(f"SELECT SUM(o.net_amount) AS v FROM {TABLE} o WHERE o.period = 'rolling_4w' AND o.region = 'west'", "What was gross margin last month?", SWITCH, route(filters={}))
    assert slips(found) == {("context_overcarried", "segment")}


@pytest.mark.parametrize("where", ["resolve", "describe", "certified_route"])
def test_an_outage_is_passed_on(where):
    c = desk("Net revenue was $1,000.", "And in March?", SQL, earlier=[BEFORE], said=FOLLOW, path=WESTERN, gone=(where,))
    with pytest.raises(Unavailable):
        K.execute(c)
