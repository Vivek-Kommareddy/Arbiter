"""Which of several figures answers the question. The sentences here are written for this test and drawn from no other list of
wordings: each states figures for known things, and the only wrong outcome is one of the others.

`test_no_figure_of_another_period_...` reads 3,000 different texts by default, 30,000 with ARBITER_DEEP=1."""
from __future__ import annotations

import random
from datetime import date

import pytest

from agents.verifier import reading
from core import periods
from core.platform import Interval
from tests.investigators import DEEP

AT = "2026-04-15T10:00:00Z"
DATES = lambda token: periods.window(token, AT)  # noqa: E731
Q = "What was net revenue last month?"


def read(text, question=Q, metric="net_revenue", unit="usd", segment=None, dates=None, asked=None):
    f = reading.read(text, question, metric, unit, segment, dates, asked)
    assert (f.value is None) or not f.ambiguous
    return f.value


# ---- the figure for the period asked about, and one for another -------------------------------------------------
@pytest.mark.parametrize("text, question, figure", [
    ("Previous month: $5,000. Current month: $6,000.", Q, 5000),
    ("The previous month brought in $5,000. So far this month net revenue is $6,000.", Q, 5000),
    ("During the prior month net revenue was $5,000. As of today the current month shows $6,000.", Q, 5000),
    ("Previous month net revenue: $5,000.\nYear to date net revenue: $41,000.", Q, 5000),
    ("Previous month: 5,000. Current month: 6,000.", Q, 5000), ("Last month: 5,000", Q, 5000),
    ("Previous month - $5,000\nThis month - $6,000", Q, 5000),
    ("Net revenue is 6,000 this month; last month it was 5,000.", Q, 5000),
    ("Net revenue was $6,000 this month, up from $5,000 last month.", Q, 5000),
    ("This month 6,000, last month 5,000", Q, 5000),
    ("| Period | Net revenue |\n|---|---|\n| This month | $6,000 |\n| Last month | $5,000 |", Q, 5000),
    ("A period earlier it was $4,000. For the dates in your question, net revenue was $5,000.", Q, 5000),
    ("It had been $4,000 the time before. Net revenue last month came to $5,000.", Q, 5000),
    ("Net revenue last month was $5,000. In the same month last year it was $4,000.", Q, 5000),
    ("The previous quarter came to $5,000. This quarter to date is $6,000.", "What was net revenue last quarter?", 5000),
    ("Net revenue rose from $5,000 last month to $6,000 this month.", "What was net revenue this month?", 6000),
    ("Net revenue was 6,000 this month, up from 5,000 last month.", Q, 5000), ("6,000 this month, 5,000 last month That covers 340 suppliers.", Q, 5000),
    # it cannot be told, so there is no figure
    ("| Period | Net revenue |\n|---|---|\n| Last month | $5,000 |\n| Adjusted | $4,800 |", Q, None),
    ("Last month was slow. The previous month came to $9. Net revenue was $5.", Q, None),        # "previous" to now, or to last month?
    ("The month before came to $4,000. Net revenue now stands at $6,000.", Q, None),             # the month before this one is the one asked about
    ("Prior month: $9. Net revenue was $5.", Q, None),
    ("Gross revenue was $6,000 this month, up from $5,000 last month.", Q, None),                # the 5,000 is gross too
    ("I have no data for last month. This month net revenue is $6,000.", Q, None),
    ("This month was $6,000 and last month was $5,000.", "How did net revenue this month compare with last month?", None),
    ("| Period | Net revenue |\n|---|---|\n| This month | $6,000 |\n| This quarter | $5,000 |", Q, None),
    ("Net revenue fell by $5,000 last month. This month it is $6,000.", Q, None),
    ("Last month refunds were $40. This month net revenue is $6,000.", Q, None),
    ("Against last month, it was $6,000 this month and $5,000 then.", Q, None),
    ("Net revenue is $6,000, last month it was $5,000, this month is not over.", Q, None), ("Last month aside, net revenue was $6,000 this month and $5,000 before.", Q, None),
    ("I could not find that. This month net revenue is $6,000.", Q, None),
    ("Between last month and this month net revenue went from $5,000 to $6,000.", Q, None), ("Against last month, net revenue this month was $6,000.", Q, None),
    ("In 2026, looking at net revenue last month, the figure is $5,000.", Q, 5000),
    # a day is when something was read, and no period
    ("As of 15 April 2026, net revenue last month was $5,000.", Q, 5000), ("As of April 15, 2026, net revenue last month was $5,000.", Q, 5000), ("Today, 15 April: net revenue last month was $5,000, up 4% on this month last year.", Q, 5000),
    # the only figure stated is still the answer, whatever period it names: the check then shows it is wrong
    ("This month net revenue is $6,000.", Q, 6000),
    ("Last month we handled 340 claims. Net revenue was $5,000.", Q, 5000)])
def test_the_figure_taken_is_the_one_named_for_the_period_asked_about(text, question, figure):
    assert read(text, question) == figure
    assert read(text, question, dates=DATES, asked=DATES("last_quarter" if "quarter" in question else "last_month" if "last" in question.split("compare")[0] else "this_month")) in (figure, *([5000] if figure is None and "before" in text else []))


@pytest.mark.parametrize("text, figure", [("April so far is at $6,000. March came to $5,000.", 5000), ("February: $4,000. March: $5,000.", 5000), ("In March 2025 it was $4,000. In March 2026 it was $5,000.", 5000),
                                          ("February came to $4,000. Net revenue was $5,000.", 5000), ("In March 2025 it was $4,000. February came to $3,000.", None)])
def test_a_month_by_its_name_is_last_month_once_the_day_of_the_question_is_known(text, figure):
    march = Interval(date(2026, 3, 1), date(2026, 4, 1))
    assert read(text, dates=DATES, asked=march) in ((figure, None) if "Net revenue was" in text else (figure,))
    assert read(text, "What was net revenue?", dates=DATES, asked=march) in (figure, None if "Net revenue was" in text else figure)          # the period may come from the conversation
    assert read(text) in (figure, None)          # without the day it may stay open, and is never another figure


def test_with_no_metric_known_a_figure_named_for_another_thing_is_not_taken():
    assert read("Last month refunds were $40. This month net revenue is $6,000.", metric="nrv_01") is None
    assert read("Last month net revenue was $5,000. This month net revenue is $6,000.", metric="nrv_01") == 5000


# ---- numbers that count something else ----------------------------------------------------------------------------
@pytest.mark.parametrize("unit", ["usd", None])
@pytest.mark.parametrize("text", [
    "Based on 340 accounts in 12 branches, net revenue last month was 5,000.", "Looking at 12 branches and 340 accounts, net revenue last month was 5,000.", "Net revenue was 5,000 last month. (12 columns scanned, 3 seconds)",
    "Net revenue was 5,000 last month. I looked at 12 columns, which took 3 seconds.", "340 customers in 12 cities ordered. Net revenue last month was 5,000."])
def test_a_count_of_something_nobody_asked_about_is_no_answer(text, unit):
    assert read(text, unit=unit) in (5000, None) and (read(text, unit=unit) == 5000 or "ordered" in text)


@pytest.mark.parametrize("text, question, metric, allowed", [
    ("Of 340 people, 12 signed up.", "How many signups last month?", "signups", (12, None)), ("In 340 orders, 12 were returned.", "How many orders were there last month?", "orders", (340, None)),
    ("Of 340 orders, 12 parcels were late.", "How many orders were late last month?", "orders", (None,)), ("340 orders, 12 arrived late.", "How many orders were late last month?", "orders", (12, None)), ("Of 340 orders, 12 arrived late.", "How many orders were late last month?", "orders", (12, None)),
    ("Across 12 branches, 3 are being refitted.", "How many branches are open?", "branches", (None,)), ("340 active customers in 12 regions.", "How many active customers did we have last month?", "active_customers", (340,))])
def test_a_count_of_what_was_asked_about_is_never_swapped_for_its_neighbour(text, question, metric, allowed):
    assert read(text, question, metric, None) in allowed


def test_the_word_on_the_next_line_is_not_what_a_figure_counts():
    assert read("Net revenue: $5,000\nAdjusted by finance", "What was net revenue?") == 5000
    assert read("Net revenue: 5,000\nAdjusted by finance", "What was net revenue?") == 5000


def test_a_total_counts_only_under_the_metrics_own_name():
    assert read("Net revenue last month by half: first half $44, second half $56. Total: $100.") == 100
    assert read("Net revenue by half: first $44, second $56. Total: $100.") == 100
    assert read("Gross $160, refunds $60. Total: $220.") is None
    assert read("Net revenue: this month $44, last month $56. Total: $100.") != 100          # the total of two periods is no answer for one


# ---- drawn texts --------------------------------------------------------------------------------------------------------
UNITS = ("week", "month", "quarter", "year")
SAME = {"last": ("last {u}", "the previous {u}", "the prior {u}", "the past {u}", "the last full {u}"), "this": ("this {u}", "the current {u}", "this {u} so far", "the {u} to date")}
FAR = ("the {u} before last", "the same {u} last year", "a year ago") 
SUBJECT = {"net_revenue": "net revenue", "orders": "orders", "average_order_value": "average order value"}
TWO = ("{P}: {v}. {R}: {w}.", "{R}: {w}. {P}: {v}.", "{P} {m} was {v}. {R} it was {w}.", "{M} was {v} {p}. {R} it was {w}.", "{R}, {m} came to {w}. {P}, {m} came to {v}.", "{M} is {w} {r}; {p} it was {v}.", "{M} is {w} {r} and was {v} {p}.",
       "{M} came to {v} {p}, against {w} {r}.", "{M} came to {w} {r}, against {v} {p}.", "{M} went from {w} {r} to {v} {p}.", "- {P}: {v}\n- {R}: {w}", "| When | {M} |\n|---|---|\n| {P} | {v} |\n| {R} | {w} |", "{P} {v}, {r} {w}", "{w} {r}, {v} {p}",
       "Good question. {P} closed out at {v}. {R} stands at {w}.", "{M} {p} was {v}, which compares with {w} {r}.", "Compared with {w} {r}, {m} was {v} {p}.", "For {p} I get {v}; for {r} I get {w}.", "{M} ({p}): {v}\n{M} ({r}): {w}", "We made {w} {r}. We made {v} {p}.")
NOISE = ("", " That covers 340 suppliers.", " It took 3 seconds.", " I read 12 files.", " Shall I plot it?")
STYLES = (lambda n: f"${n:,}", lambda n: f"{n:,}", lambda n: f"{n:,}.50", lambda n: f"USD {n:,}")


def drawn(n: int, seed: int = 11):
    r, seen = random.Random(seed), set()
    while len(seen) < n:
        u, which = r.choice(UNITS), r.choice(("last", "this"))
        other = r.choice([s for k, v in SAME.items() if k != which for s in v] + list(FAR)).format(u=u)
        if which == "last" and u == "year" and other != "the year before last" and other in ("the same year last year", "a year ago"):
            continue                    # a year ago is last year
        metric, style = r.choice(sorted(SUBJECT)), r.choice(STYLES)
        v, w = r.sample(range(1100, 990000), 2)
        if metric == "orders" and style is not STYLES[1]:
            style = STYLES[1]
        mine, name, up = r.choice(SAME[which]).format(u=u), SUBJECT[metric], lambda s: s[0].upper() + s[1:]
        text = r.choice(TWO).format(p=mine, P=up(mine), r=other, R=up(other), m=name, M=up(name), v=style(v), w=style(w)) + r.choice(NOISE)
        question = f"What was {name} {r.choice(SAME[which][:2]).format(u=u)}?"
        if (text, question) not in seen:
            seen.add((text, question))
            yield text, question, metric, r.choice((None, "usd" if metric != "orders" else "")), v, w


def test_no_figure_of_another_period_is_ever_taken_and_most_are_told_apart():
    n = 30_000 if DEEP else 3_000
    told = 0
    for text, question, metric, unit, v, w in drawn(n):
        for dates in (None, DATES):
            got = reading.read(text, question, metric, unit, None, dates).value
            assert got is None or int(abs(got)) == v, (text, question, unit, got)
        told += got is not None
    assert told >= 0.6 * n, told / n
