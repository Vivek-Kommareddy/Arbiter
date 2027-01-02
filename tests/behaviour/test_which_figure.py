"""Which of several figures answers the question: each sentence with the figure a careful reader takes, or None where nobody could say.
The same sentence is then read with another question, so that the period, the metric and the segment each have to matter."""
from datetime import date

import pytest

from agents.verifier import reading
from core.platform import Interval

ASK = "What was net revenue last month?"


def read(text, question=ASK, metric="net_revenue", **kw):
    return reading.read(text, question, metric, **kw)


def value(*a, **kw):
    f = read(*a, **kw)
    assert f.value is None or not f.ambiguous
    return f.value


# ---- the period ----------------------------------------------------------------------------------------------------------------
TWO = ["Previous month: 5,000. Current month: 6,000.", "Net revenue was 5,000 last month and 6,000 this month.", "Last month net revenue was 5,000; this month it is 6,000.", "This month net revenue is 6,000. Last month it was 5,000.", "Net revenue: 6,000 month to date, 5,000 in the previous month.", "Last month - 5,000\nThis month - 6,000", "In the prior full month net revenue was 5,000, and in the current month 6,000.", "For the month you asked about, net revenue was 5,000. Month-to-date it is 6,000.", "Net revenue was 5,000 in the requested period, against 6,000 in the month before that.",
       "Net revenue was 5,000 last month, compared with 6,000 a year earlier."]


@pytest.mark.parametrize("text", TWO)
def test_the_figure_of_the_period_asked_about(text):
    assert value(text) == 5000


@pytest.mark.parametrize("text", TWO[:7])
def test_the_same_sentence_asked_about_the_other_period(text):
    assert value(text, "What is net revenue this month?") == 6000


@pytest.mark.parametrize("question, text, want", [
    ("Net revenue last quarter?", "Last quarter: 5,000. This quarter: 6,000.", 5000), ("Net revenue yesterday?", "Yesterday net revenue was 5,000; today 6,000.", 5000), ("Net revenue today?", "Yesterday net revenue was 5,000; today 6,000.", 6000), ("Net revenue this year?", "Net revenue YTD is 6,000. Last year it was 5,000.", 6000), ("Net revenue QTD?", "Net revenue quarter-to-date is 6,000. Last quarter it was 5,000.", 6000), ("Net revenue WTD?", "This week: 6,000. Last week: 5,000.", 6000),

    ("Net revenue the month before last?", "The month before last: 4,000. Last month: 5,000.", 4000), ("Net revenue in the same month last year?", "Net revenue in the same month last year was 4,000. Last month it was 5,000.", 4000),
     ("Net revenue in March?", "March: 4,000. April: 5,000.", 4000), ("Net revenue in Q2?", "Q1: 4,000. Q2: 5,000.", 5000)])
def test_every_way_to_name_a_period(question, text, want):
    assert value(text, question) == want


@pytest.mark.parametrize("text", ["This month net revenue is 6,000.", "Net revenue is 6,000 this month."])
def test_one_figure_named_for_another_period(text):
    """One figure, and it is the only one there: it may be the answer to a question that was put badly, so it is kept."""
    assert value(text) in (6000, None) and value(text, "What is net revenue this month?") == 6000


@pytest.mark.parametrize("text", ["I have no data for last month. This month net revenue is 6,000.", "This month: 6,000. Last year: 9,000.", "Net revenue was 5,000 or 6,000."])
def test_no_figure_for_the_period_asked_about(text):
    f = read(text)
    assert f.value is None and f.ambiguous and f.readings() == []


@pytest.mark.parametrize("question, text, want", [("Net revenue over the last 30 days?", "Last 30 days: 5,000. Last 7 days: 900.", 5000), ("Net revenue over the past 7 days?", "Last 30 days: 5,000. Last 7 days: 900.", 900), ("Net revenue in the last fiscal year?", "Last fiscal year: 4,000. Last year: 5,000.", 4000), ("Net revenue in Q2 2026?", "Q1 2026: 4,000. Q2 2026: 5,000.", 5000), ("Net revenue in March 2026?", "March 2025: 4,000. March 2026: 5,000.", 5000), ("Net revenue in 2025?", "Net revenue in 2024 was 4,000. In 2025 it was 5,000.", 5000)])
def test_periods_that_only_their_dates_tell_apart(question, text, want):
    days = lambda name: Interval(date(2000 + sum(map(ord, name)), 1, 1), date(2000 + sum(map(ord, name)), 2, 1))  # noqa: E731
    assert value(text, question, dates=days) == want and value(text, question) in (None, want)


def test_dates_join_two_names_of_one_period():
    OCT, SEP = Interval(date(2026, 10, 1), date(2026, 11, 1)), Interval(date(2026, 9, 1), date(2026, 10, 1))
    days = {"last_month": OCT, "2026_10": OCT, "2026_09": SEP}.get
    text = "October 2026: 5,000. September 2026: 4,000."
    assert value(text, dates=days) == 5000 and value(text, "Net revenue in September 2026?", dates=days) == 4000 and value("October: 5,000. September: 4,000.", dates=days) == 5000
    assert value("September: 4,000. October: 5,000.", "What was net revenue?", asked=OCT, dates=days) == 5000 and value("September: 4,000. October: 5,000.", "What was net revenue?", asked=SEP, dates=days) == 4000
    assert value("September: 4,000. October: 5,000.", "What was net revenue?") is None


@pytest.mark.parametrize("period, question, dates, asked, want", [
    ("asked", ASK, None, None, "asked"), ("before", ASK, None, None, "before"), ("before", "the previous period", None, None, "asked"), ("last_month", ASK, None, None, "asked"), ("this_month", ASK, None, None, "other"), ("last_year", ASK, None, None, "other"), ("a_year_ago", ASK, None, None, "other"), ("2026_10", ASK, None, None, ""), ("last_7_days", ASK, None, None, ""), ("m10", ASK, None, None, ""), ("last_month", "how much?", None, None, ""), ("last_month", "last month or last year", None, None, ""),
    ("m04", "in March", None, None, "other"), ("q1", "in March", None, None, ""), ("q2", "in Q1", None, None, "other"), ("m03", "in March", None, None, "asked"),
    ("m10", ASK, (10, 1, 11, 1), None, "asked"), ("m09", ASK, (10, 1, 11, 1), None, "other"), ("q4", ASK, (10, 1, 11, 1), None, ""), ("m10", ASK, (10, 2, 11, 2), None, ""), ("m10", ASK, (10, 1, 12, 1), None, ""), ("m02", ASK, (2, 1, 3, 1), None, "asked"), ("m10", "how much?", None, (10, 1, 11, 1), "asked"), ("m09", "how much?", None, (10, 1, 11, 1), "other")])
def test_whose_period_it_is(period, question, dates, asked, want):
    span = lambda d: d and Interval(date(2026, d[0], d[1]), date(2026, d[2], d[3]))  # noqa: E731
    told = reading._Told(question, None, None, None, {"last_month": span(dates)}.get if dates else None, span(asked))
    assert told.of(period) == want


# ---- which number ----------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("text, want", [("Net revenue was 5,000 across 340 accounts.", 5000), ("Across 340 accounts, net revenue was 5,000.", 5000), ("This took 3 seconds. Net revenue was 5,000.", 5000), ("340 accounts.", None), ("Of 340 people, 12 signed up.", None), ("Net revenue was **5,000**.", 5000), ("Net revenue was __5,000__ and `ok`.", 5000), ("Net revenue: first half 44, second half 56. Total: 100.", 100), ("Net revenue: first half 44, second half 56. Total: 120.", None), ("First half 44, second half 56.", None),
                                        ("Net revenue - 5,000", 5000), ("Net revenue was -5,000", -5000), ("Gross revenue was 5,000.", None), ("", None), (None, None), ("There is no data.", None), ("Net revenue was 5,000.\nOrders came late.", 5000)])
def test_a_number_that_counts_something_else(text, want):
    assert value(text) == want


def test_what_was_asked_about_may_be_counted():
    assert value("There were 340 accounts.", "How many accounts do we have?", "account_count") == 340
    assert value("There were 340 accounts.", "How many orders did we have?", "order_count") is None and value("There were 340 orders.", "How many orders did we have?", "order_count") == 340
    assert value("It was 4.6 days.", "How long is a stay?", "length_of_stay") == 4.6


def test_figures_grouped_two_ways():
    f = read("Net revenue was 7.020 thousand.")
    assert f.readings() == [7020, 7020000] and f.scale == 1000 and read("Net revenue was 7.02 thousand.").readings() == [7020] and read("Net revenue was 1.234,50 or 7.020 thousand.").readings() in ([], [1234.5])


@pytest.mark.parametrize("text, kw, want", [("| region | net revenue |\n|---|---|\n| west | 5,000 |\n| east | 6,000 |", {"segment": "west"}, 5000), ("| region | net revenue |\n|---|---|\n| west | 5,000 |\n| east | 6,000 |", {"segment": "East"}, 6000), ("| region | net revenue |\n|---|---|\n| west | 5,000 |\n| east | 6,000 |", {"segment": "north"}, None), ("| region | net revenue |\n|---|---|\n| west | 5,000 |\n| east | 6,000 |", {}, None),
                                            ("| month | net revenue |\n|---|---|\n| last month | 5,000 |\n| this month | 6,000 |", {}, 5000), ("| month | net revenue |\n|---|---|\n| last month | 5,000 |\n| total | 6,000 |", {}, None), ("- West: 5,000\n- East: 6,000", {"segment": "west"}, 5000), ("- West: 5,000\n- East: 6,000", {}, None), ("| region | net revenue |\n|---|---|\n| west | 5,000 |", {}, 5000)])
def test_one_row_of_a_table(text, kw, want):
    assert value(text, **kw) == want


# ---- a figure beside a check -------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("said, unit, check, check_unit, want", [(12.5, "percent", 0.125, None, 0.125), (12.5, "percent", 12.5, None, 12.5), (12.5, "percent", 0.125, "ratio", 0.125), (12.5, "percent", 12.4, "percent", 12.5), (250, "basis_points", 2.5, None, 2.5), (250, "basis_points", 2.5, "percent", 2.5), (250, "basis_points", 0.025, "fraction", 0.025), (250, "basis_points", 250, None, 250), (250, "basis_points", 250, "basis_points", 250), (12.5, "percent", 1250, "basis_points", 1250), (0.9, "percent", 0.9, None, 0.9), (0.9, "percent", 0.009, None, 0.009), (5000, "usd", 50, None, 5000), (12.5, "percent", 0.125, "usd", 12.5), (100, "percent", 1, None, 1), (1, "percent", 1.01, None, 1)])
def test_a_rate_in_the_terms_of_its_check(said, unit, check, check_unit, want):
    f = reading.Figure(said, unit, other=[said * 2]).beside(check, check_unit)
    assert f.value == pytest.approx(want) and f.other == [pytest.approx(2 * f.value)]


def test_no_figure_stays_none():
    assert reading.Figure().beside(5).value is None and reading.Figure(unit="percent").beside(5).value is None and reading.Figure(0.0, other=[1.0]).readings() == [0.0, 1.0]
    f = reading.Figure(12.5, "percent")
    assert f.beside(0.125).unit == "percent" or f.beside(0.125).unit is None and f.beside(0.125, "ratio").unit == "ratio"


@pytest.mark.parametrize("metric, question, name", [("net_revenue", ASK, "net revenue"), ("nrv_01", ASK, None), (None, ASK, None), ("avg_order_value", "What is the average order value?", "average order value"), ("avg_order_value", "What is the order value?", None), ("tot_rev", "total revenue?", "total revenue"), ("", ASK, None), ("cost_of_goods", "the cost of our goods?", "cost of goods"), ("revenues", "what is the revenue?", "revenues")])
def test_a_metric_is_named_when_the_person_named_it(metric, question, name):
    assert reading._called(metric, question) == name


@pytest.mark.parametrize("text, names", [("last month and this quarter", ["last_month", "this_quarter"]), ("past 30 days", ["last_30_days"]), ("the previous complete fiscal year", ["last_fiscal_year"]), ("fiscal year to date", ["this_fiscal_year"]), ("MTD vs YTD", ["this_month", "this_year"]), ("next week", ["next_week"]), ("as of today", []), ("as of yesterday", []), ("yesterday", ["last_day"]), ("March 2026", ["2026_03"]), ("March", ["m03"]), ("it may be", []), ("we march on", []), ("in september", ["m09"]), ("May 2026", ["2026_05"]), ("3 March", []), ("March 3", []), ("Q3", ["q3"]), ("Q3 2026", ["2026_q3"]), ("2026Q3", ["2026_q3"]), ("Q5", []), ("in 2026", ["2026"]), ("2026", []), ("in 2026.5", []), ("a year ago", ["a_year_ago"]), ("the month before last", ["month_before_last"]), ("the month before that", ["before"]), ("the prior period", ["before"]), ("last months", []), ("the period in question", ["asked"]), ("the dates you asked for", ["asked"]), ("your question", [])])
def test_the_periods_a_text_names(text, names):
    found = reading._periods(text)
    assert [t for _, _, t in found] == names and all(0 <= s < e <= len(text) for s, e, _ in found) and found == sorted(found)
