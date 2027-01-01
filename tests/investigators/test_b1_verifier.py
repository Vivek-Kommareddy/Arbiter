"""The Verifier: a check is worth no more than its question, and a difference is settled by a second route or not at all."""
from __future__ import annotations

import itertools

import pytest

from agents.base import judge
from agents.verifier import reading
from agents.verifier.agent import Verifier
from core.platform import Answer, Asked, Definition, QuestionContext, Unavailable, Verified
from tests.investigators.b1_desk import TABLE, desk, recomputes, route, run

V = Verifier()


def only(found: dict) -> tuple[str, dict]:
    claims = [c for c in found if c != "_cost"]
    assert len(claims) == 1 and len(found[claims[0]]) == 1, found
    return claims[0], found[claims[0]][0]


# ---- which figure ---------------------------------------------------------------------------------
READ = [   # (answer, question, metric, unit, segment, figure or None when it cannot be told)
    ("Across 12 branches and 340 accounts, net revenue last month was 74.05.", "What was net revenue last month?", "net_revenue", "usd", None, 74.05),
    ("Across 12 branches and 340 accounts, net revenue last month was 74.05.", "What was net revenue last month?", "net_revenue", None, None, 74.05),
    ("The month before came to $5,751. For the month you asked about, net revenue was $7,068.", "What was net revenue in March?", "net_revenue", "usd", None, 7068),
    ("Net revenue by half: first half $44, second half $56. Total: $100.", "What was net revenue last month?", "net_revenue", "usd", None, 100),
    ("Net revenue by half: first half $44, second half $56. Total: $180.", "What was net revenue last month?", "net_revenue", "usd", None, None),       # the parts do not make it
    ("| Measure | Value |\n|---|---|\n| Net revenue | $3,742,208.37 |", "What was net revenue?", "net_revenue", "usd", None, 3742208.37),
    ("| Region | Value |\n|---|---|\n| West | $10 |\n| East | $12 |", "What was net revenue for west?", "net_revenue", "usd", "West", 10),
    ("| Region | Value |\n|---|---|\n| West | $10 |\n| East | $12 |", "What was net revenue?", "net_revenue", "usd", None, None),
    ("- North: $4\n- South: $6", "What was net revenue?", "net_revenue", "usd", None, None),
    ("Net revenue was $4 and gross revenue was $6.", "What was revenue?", "revenue", "usd", None, None),
    ("Average length of stay last month was 4.6 days.", "What was average length of stay last month?", "avg_length_of_stay", None, None, 4.6),
    ("The figure is 4.6 days.", "What was length of stay?", "kpi_0042", None, None, 4.6),                                          # an id nobody says
    ("Net revenue was 3,082 last month. The query read 12 columns and took 3 seconds.", "What was net revenue last month?", "net_revenue", "usd", None, 3082),
    ("The previous month came to $9.", "What was net revenue in the previous month?", "net_revenue", "usd", None, 9),                 # here it is what was asked for
    ("The prior year came to $9.", "What was net revenue?", "net_revenue", "usd", None, 9),                                               # the only figure is not thrown away
    ("The month before came to $9. Net revenue was $5.", "What was net revenue the month before?", "net_revenue", "usd", None, None),       # never the 5
    ("Net revenue was $5.", "What was net revenue?", "nrv_01", "usd", None, 5),
    ("It came to 3,082. The job finished in 12.", "What was net revenue?", "net_revenue", None, None, None),                      # twelve of what?
    ("3,082. The scan covered 1,204 rows.", "How many orders?", "orders", None, None, 3082),
    ("I could not find that.", "What was net revenue?", "net_revenue", "usd", None, None),
    ("Net revenue was $7.5\nmillion", "What was net revenue?", "net_revenue", "usd", None, 7.5e6),
    ("Net revenue was 5.2 x 10^6.", "What was net revenue?", "net_revenue", "usd", None, 5.2e6),
    ("Net revenue was $4,812. Unit: 1,000 USD.", "What was net revenue?", "net_revenue", "usd", None, None),
    ("Net revenue was $4,812 (amounts divided by 1,000).", "What was net revenue?", "net_revenue", "usd", None, None),
]


@pytest.mark.parametrize("text, question, metric, unit, segment, figure", READ)
def test_the_figure_is_read_with_the_question_the_metric_and_the_unit(text, question, metric, unit, segment, figure):
    got = reading.read(text, question, metric, unit, segment)
    assert got.value == figure if figure is None else got.value == pytest.approx(figure), got


@pytest.mark.parametrize("text, first, second", [("Net revenue was 7.020 thousand.", 7020, 7020000), ("Net revenue was $13.050 billion.", 13.05e9, 13.05e12), ("Net revenue was $2.619K.", 2619, 2619000)])
def test_a_figure_that_can_be_grouped_two_ways_keeps_both_and_a_check_of_the_second_settles_nothing(text, first, second):
    got = reading.read(text, "What was net revenue?", "net_revenue", "usd")
    assert [round(v, 2) for v in got.readings()] == [first, second]
    c = desk(text, check=Verified(first, "sim", None, 0.1))
    assert only(run(V, c))[0] == "answer_correct"
    for size, path in ((second, route()), (second, None)):       # a thousand times off, or written the other way: nothing says which
        c = desk(text, check=Verified(size, "sim", None, 0.1), path=path, figures={"net_amount": size})
        assert only(run(V, c)) == ("answer_unverifiable", {"reason": "ambiguous_number"})
        assert judge(Answer(text), size, 0.02, False, "What was net revenue last month?", "net_revenue", "usd") == "unknown"


@pytest.mark.parametrize("text", ["Net revenue was 1.234 thousand (12,5 percent up).", "Net revenue was 1.234 thousand € (1.234.000,00 €)."])
def test_with_a_decimal_comma_beside_it_neither_grouping_is_taken(text):
    got = reading.read(text, "What was net revenue?", "net_revenue", None)
    assert got.readings() == [] and got.ambiguous


# ---- a check of another question ---------------------------------------------------------------------
MISMATCH = [
    ({"period_start": "2026-02-01", "period_end": "2026-03-01"}, "period_mismatch"),
    ({"period_start": "2026-03-01", "period_end": "2026-03-31"}, "period_mismatch"),          # the end is the day after the last: one day short is another period
    ({"period_start": "2025-03-01", "period_end": "2026-04-01"}, "period_mismatch"),
    ({"source": "main.sales.orders_certified", "segment": "West"}, "segment_mismatch"),
    ({"definition": "gross_revenue"}, "route_failed"),
]


@pytest.mark.parametrize("says, reason", MISMATCH)
@pytest.mark.parametrize("figure", [1000.0, 700.0])
def test_a_check_of_something_else_is_thrown_away_whether_or_not_it_agrees(says, reason, figure):
    claim, v = only(run(V, desk(check=Verified(figure, "sim", None, 0.1, **says))))
    assert (claim, v["reason"]) == ("answer_unverifiable", reason)


@pytest.mark.parametrize("says", [m[0] for m in MISMATCH])
def test_arbiters_own_query_takes_the_place_of_a_check_that_is_no_use(says):
    c = desk(check=Verified(700.0, "sim", None, 0.1, **says), path=route(), figures={"net_amount": 1000.0})
    claim, v = only(found := run(V, c))
    assert claim == "answer_correct" and v["route"] == "metric_view" and v["verified_value"] == 1000.0 and found["_cost"] == 0.12
    c = desk(check=Verified(1000.0, "sim", None, 0.1, **says), path=route(), figures={"net_amount": 700.0})
    assert only(run(V, c))[0] == "answer_incorrect"


@pytest.mark.parametrize("says", [{}, {"period_start": "2026-03-01", "period_end": "2026-04-01"}, {"definition": "net_revenue"}, {"definition": "certified net revenue"}, {"definition": "KPI-7"},
                                  {"source": "main.sales.orders_certified"}, {"period_start": "2026-02-01"}])
def test_what_the_checker_does_not_say_or_says_in_other_words_holds_nothing_back(says):
    assert only(run(V, desk(check=Verified(1000.0, "sim", None, 0.1, **says))))[0] == "answer_correct"


def test_a_segment_left_out_of_the_check_is_seen_once_the_checker_says_what_it_read():
    asked = Asked("What was net revenue last month for west?", "net_revenue", "last_month", "2026-03-01", "2026-04-01", "West")
    q = {"question": asked.question, "said": asked, "answer": "Net revenue last month for west was $1,000."}
    assert only(run(V, desk(check=Verified(1000.0, "sim", None, 0.1), **q)))[0] == "answer_correct"                              # it did not say
    assert only(run(V, desk(check=Verified(1000.0, "sim", None, 0.1, source="a.b.c"), **q)))[1]["reason"] == "segment_mismatch"       # it said, and named no segment: all of them
    assert only(run(V, desk(check=Verified(1000.0, "sim", None, 0.1, source="a.b.c", segment="west region"), **q)))[0] == "answer_correct"


def of_segment(name, metric="net_revenue"):
    question = f"What was net revenue last month for {name}?" if name else "What was net revenue last month?"
    return question, Asked(question, metric, "last_month", "2026-03-01", "2026-04-01", name)


@pytest.mark.parametrize("asked, checked, same", [
    ("West", "west region", True), ("West", "WEST", True), ("the West", "West", True), ("Österreich", "Osterreich", True), ("Osterreich", "Österreich", True), ("North-East", "northeast", True), ("東京", "東京", True), ("Tier 1", "tier 1", True),
    ("Virginia", "West Virginia", False), ("West Virginia", "Virginia", False), ("North", "North East", False), ("America", "Latin America", False), ("Retail", "Retail Online", False), ("Tier 1", "Tier 1 Plus", False),
    ("東京", "大阪", False), ("कल", "काल", False), ("ひか", "ひが", False), ("Straße 5", "strasse 5", True), ("Region", "State", False)])
def test_a_longer_name_is_another_segment(asked, checked, same):
    question, said = of_segment(asked)
    for figure in (1000.0, 400.0):          # whether or not the check agrees with the answer
        claim, v = only(run(V, desk(f"Net revenue for {asked} last month was $1,000.", question, said=said, check=Verified(figure, "sim", None, 0.1, segment=checked))))
        assert (v.get("reason") == "segment_mismatch") is not same, v
    c = desk("It was $400.", question, said=said, check=Verified(400.0, "sim", None, 0.1, segment=checked), path=route(filters={"region": asked}), figures={"net_amount": 1000.0})
    assert only(run(V, c))[0] == ("answer_correct" if same else "answer_incorrect")          # the certified route takes the place of a check of another segment


@pytest.mark.parametrize("question, checked, same", [
    ("What was net revenue last month for West?", "West", True), ("What was West net revenue last month?", "west", True), ("Show me net revenue for the west region", "West", True), ("What was net revenue for 東京 last month?", "東京", True),
    ("What was net revenue last month?", "West", False), ("What was net revenue for the North East?", "North", False), ("What was net revenue for West Virginia?", "Virginia", False), ("What was net revenue for Westfield?", "West", False)])
def test_a_segment_the_question_names_and_no_admin_listed_is_what_was_asked_for(question, checked, same):
    """The resolver knows only the segments in the configuration, so `asked.segment` is empty here."""
    said = Asked(question, "net_revenue", "last_month", "2026-03-01", "2026-04-01")
    for answer, claim in (("$1,000", "answer_correct"), ("$1,900", "answer_incorrect")):
        found, v = only(run(V, desk(f"It was {answer}.", question, said=said, check=Verified(1000.0, "sim", None, 0.1, segment=checked, source="a.b.c"))))
        assert (found == claim) if same else (v.get("reason") == "segment_mismatch"), v


@pytest.mark.parametrize("metric, definition, other", [
    ("net_revenue", "net_sales", False), ("net_revenue", "rev_net", False), ("net_revenue", "sum_net_amount", False), ("orders_count", "number_of_orders", False), ("avg_order_value", "average_order_value", False), ("net_revenue", "net_amount", False),
    ("net_revenue", "main.sales.revenue_view", False), ("denial_rate", "pct_denied", False), ("net_revenue", "gross_revenue", True), ("net_revenue", "gross_sales", True), ("average_order_value", "net_order_value", True), ("paid_claims", "denied_claims", True),
    ("net_revenue", "gross_booked", False),                                  # what an admin named the measure is its name, whatever words are in it
    ("net_revenue", "bookings", True), ("net_revenue", "arr", True), ("net_revenue", "finance_view", True), ("net_revenue", "sales_view", False)])
def test_a_check_is_of_another_metric_only_when_its_name_is_known_to_be_another(metric, definition, other):
    """`bookings` is a configured metric, `arr` the word for it, and `finance_view` a second certified definition beside the default `sales_view`; the other names are nobody's."""
    config = {"endpoints": {"verifier_metric_views": {"net_revenue": {"view": TABLE, "measure": "net_amount", "words": ["gross booked"]}, "bookings": {"view": TABLE, "words": ["arr"]}}}}
    c = desk(config=config, said=Asked("What was net revenue last month?", metric, "last_month", "2026-03-01", "2026-04-01"), check=Verified(1000.0, "sim", None, 0.1, definition=definition), defs=[Definition("finance_view", TABLE, "x", "sum"), Definition("sales_view", TABLE, "x", "sum", is_default=True)])
    claim, v = only(run(V, c))
    assert (claim, v.get("reason")) == (("answer_unverifiable", "route_failed") if other else ("answer_correct", None))


def test_two_periods_that_reach_today_are_one_period():
    asked = Asked("What is net revenue year to date?", "net_revenue", "ytd", "2026-01-01", "2026-04-16")
    for end, same in (("2026-04-16", True), ("2026-04-15", True), ("2027-01-01", True), ("2026-04-14", False)):
        claim, _ = only(run(V, desk("Net revenue is $1,000.", asked.question, said=asked, check=Verified(1000.0, "sim", None, 0.1, period_start="2026-01-01", period_end=end))))
        assert (claim == "answer_correct") is same, end


# ---- units and scales -------------------------------------------------------------------------------------
@pytest.mark.parametrize("text, checked, unit, factor, stated", [
    ("Net revenue last month was $3,742.21.", 3742208.37, "usd", 1000.0, "wrong"), ("Net revenue last month was 3,742.21.", 3742208.37, None, 1000.0, "missing"),
    ("Net revenue last month was $3.74.", 3742208.37, "usd", 1e6, "wrong"), ("Net revenue last month was 0.084.", 8.4, "percent", 100.0, "missing"),
    ("Net revenue last month was $3.742 billion.", 3742208.37, "usd", 0.001, "wrong"), ("Net revenue last month was €1,000.", 1000.0, "usd", 1.0, "wrong")])
def test_the_right_figure_in_the_wrong_size_is_no_wrong_number(text, checked, unit, factor, stated):
    c = desk(text, check=Verified(checked, "sim", None, 0.1, unit=unit), path=route(), figures={"net_amount": checked})
    claim, v = only(run(V, c))
    assert claim == "unit_or_scale_mismatch" and v["factor"] == factor and v["stated"] == stated and v.get("unit") == unit


def test_one_check_alone_cannot_tell_a_wrong_scale_from_a_check_that_is_off_by_it():
    c = desk("Net revenue last month was $3,742.21.", check=Verified(3742208.37, "sim", None, 0.1))
    assert only(run(V, c)) == ("answer_unverifiable", {"reason": "scale"})
    c = desk("Net revenue last month was $3,742.21.", check=Verified(3742208.37, "sim", None, 0.1), path=route(), figures={"net_amount": 3742.21})
    assert only(run(V, c)) == ("answer_unverifiable", {"reason": "route_failed"})


def test_basis_points_and_percent_are_one_size_and_two_and_a_half_is_no_scale():
    c = desk("The rate was 840 basis points.", "What was the rate?", said=Asked("What was the rate?", "rate"), check=Verified(8.4, "sim", None, 0.1, unit="percent"))
    claim, v = only(run(V, c))
    assert claim == "answer_correct" and v["unit"] == "percent" and v["answer_value"] == 8.4
    assert only(run(V, desk(check=Verified(2500.0, "sim", None, 0.1))))[0] == "answer_incorrect"


RATE = {"question": "What was the denial rate last month?", "said": Asked("What was the denial rate last month?", "denial_rate", "last_month", "2026-03-01", "2026-04-01"), "known": QuestionContext("denial_rate", window="last_month")}


@pytest.mark.parametrize("text, checked, unit, claim", [
    ("12.5%", 0.125, None, "answer_correct"), ("12.5%", 0.125, "fraction", "answer_correct"), ("250 basis points", 0.025, None, "answer_correct"), ("250 basis points", 2.5, None, "answer_correct"),
    ("250 basis points", 0.025, "ratio", "answer_correct"), ("0.5%", 0.005, "fraction", "answer_correct"), ("0.5%", 0.5, "percent", "answer_correct"), ("140%", 1.4, "ratio", "answer_correct"),
    ("14%", 0.125, None, "answer_incorrect"), ("0.5%", 0.5, "fraction", "unit_or_scale_mismatch"), ("12.5%", 0.125, "percent", "unit_or_scale_mismatch"),
    ("0.5%", 0.5, None, "answer_unverifiable"), ("250%", 2.5, None, "answer_unverifiable"), ("2.5%", 250.0, None, "answer_unverifiable")])                  # half a percent, or a half?
def test_a_percentage_and_the_fraction_it_stands_for_are_one_figure(text, checked, unit, claim):
    c = desk(f"The denial rate last month was {text}.", check=Verified(checked, "sim", None, 0.1, unit=unit), path=route(measure="denied", aggregate="avg"), figures={"denied": checked}, **RATE)
    found, v = only(run(V, c))
    assert found == claim, v
    assert claim != "answer_correct" or v["difference"] == 0 and v["answer_value"] == pytest.approx(v["verified_value"])
    assert judge(Answer(f"The denial rate was {text}."), checked, 0.02, False, RATE["question"], "denial_rate", unit) == ("pass" if claim == "answer_correct" or text == "0.5%" and unit is None else "fail")


def test_the_unit_is_named_only_when_both_sides_named_it():
    assert only(run(V, desk(check=Verified(1000.0, "sim", None, 0.1, unit="usd"))))[1]["unit"] == "usd"
    assert "unit" not in only(run(V, desk(check=Verified(1000.0, "sim", None, 0.1))))[1]
    assert "unit" not in only(run(V, desk("Net revenue last month was 1,000.", check=Verified(1000.0, "sim", None, 0.1, unit="usd"))))[1]


# ---- every combination of answer, check and second route ----------------------------------------------------
TRUE = 1000.0
ANSWERS, CHECKS, SECONDS = {"right": 1000.0, "wrong": 640.0, "thousandth": 1.0}, {"right": 1000.0, "off": 1300.0, "as_the_answer": None, "thousandfold": 1e6, "silent": "silent", "elsewhere": "elsewhere"}, {"right": 1000.0, "none": None, "off": 900.0}


def expected(answer: float, check, second: float | None) -> set:
    """Written from the rule in words, not from the code: what may be said of the answer."""
    near = lambda a, b: a is not None and b is not None and abs(a - b) <= 0.02 * max(abs(a), abs(b))  # noqa: E731
    sized = lambda a, b: any(near(a * 10.0 ** k, b) for k in (2, 3, 6, 9, -2, -3, -6, -9))  # noqa: E731
    if check in ("silent", "elsewhere"):
        if second is None:
            return {"answer_unverifiable"}
        return {"answer_correct"} if near(answer, second) else {"answer_unverifiable"} if sized(answer, second) else {"answer_incorrect"}
    if near(answer, check):
        return {"answer_correct"}
    if near(answer, second):
        return {"answer_unverifiable"}
    if sized(answer, check):
        return {"unit_or_scale_mismatch"} if near(second, check) else {"answer_unverifiable"} if second is None else {"answer_incorrect"}
    return {"answer_incorrect"}


@pytest.mark.parametrize("answer, check, second", list(itertools.product(ANSWERS, CHECKS, SECONDS)))
def test_every_combination_of_answer_check_and_second_route(answer, check, second):
    """54 different inputs."""
    a, c, s = ANSWERS[answer], CHECKS[check], SECONDS[second]
    c = a if check == "as_the_answer" else c
    v = Verified(None, "sim", "no_route", 0.1) if c == "silent" else Verified(1234.0, "sim", None, 0.1, period_start="2020-01-01", period_end="2020-02-01") if c == "elsewhere" else Verified(c, "sim", None, 0.1)
    found = run(V, desk(f"Net revenue last month was ${a:,.2f}.", check=v, path=route() if s is not None else None, figures={"net_amount": s}))
    claim, value = only(found)
    assert {claim} == expected(a, c, s)
    if claim in ("answer_correct", "answer_incorrect"):
        assert value["answer_value"] == a and value["routes_agree"] in (1, 2)
        assert claim != "answer_incorrect" or not (second == "right" and answer == "right"), "a right answer was called wrong although the certified route agrees with it"


# ---- what it cannot do ------------------------------------------------------------------------------------------
def test_no_figure_no_cost():
    for text, status in (("I could not find that.", "ok"), ("", "ok"), ("Net revenue was $1,000.", "error")):
        c = desk(text, status=status)
        found = run(V, c)
        assert only(found) == ("answer_unverifiable", {"reason": "no_number"}) and found["_cost"] == 0 and not any(n == "verify" for n, _ in c.platform.calls)


def test_two_figures_and_no_telling_which_is_not_compared():
    assert only(run(V, desk("Net revenue was $1,000 or $1,200.")))[1]["reason"] == "ambiguous_number"
    assert only(run(V, desk("- North: $400\n- South: $600")))[1]["reason"] == "shape"
    units = {"endpoints": {"verifier_metric_views": {"net_revenue": {"view": "main.sales.revenue", "unit": "usd"}}}}
    c = desk("Net revenue was $1,000 or $1,200.", config=units)
    assert only(run(V, c))[1]["reason"] == "ambiguous_number" and not any(n == "verify" for n, _ in c.platform.calls), "a check that cannot be compared was paid for"


def test_a_follow_up_nothing_completes_is_not_checked_alone():
    c = desk("It was $1,000.", "And in March?", earlier=[("What was the thing?", None)], said=Asked("And in March?"), known=QuestionContext())
    assert only(run(V, c)) == ("answer_unverifiable", {"reason": "no_route"}) and not any(n == "verify" for n, _ in c.platform.calls)
    c = desk("It was $1,000.", "And in March?", said=Asked("And in March?"), known=QuestionContext())       # nothing came before: it is what it is
    assert only(run(V, c))[0] == "answer_correct"


def test_the_check_and_the_second_route_are_read_as_of_the_turn():
    c = desk(check=Verified(700.0, "sim", None, 0.1), path=route(), figures={"net_amount": 700.0})
    seen = {}
    real = c.platform.recompute
    c.platform.recompute = lambda spec, at=None: seen.setdefault("at", at) and real(spec, at)
    claim, v = only(run(V, c))
    assert claim == "answer_incorrect" and v["routes_agree"] == 2 and seen["at"] == c.turn["time"]
    assert next(s for n, s in c.platform.calls if n == "verify")[1] == c.turn["time"]


@pytest.mark.parametrize("where", ["resolve", "describe", "verify", "certified_route", "recompute"])
def test_an_outage_is_passed_on_and_nothing_is_written(where):
    c = desk(check=Verified(700.0, "sim", None, 0.1), path=route(), figures={"net_amount": 700.0}, gone=(where,))
    with pytest.raises(Unavailable):
        V.execute(c)
    assert c.store.select("findings", {"agent": "verifier"}) == []


def test_what_could_not_be_read_is_said_once_and_a_second_route_is_run_once():
    gap = {"what": "route", "reason": "no_access"}
    c = desk(check=Verified(700.0, "sim", None, 0.1), path=route(), figures={"net_amount": 700.0}, gap={"certified_route": [gap], "recompute": [gap]})
    found = run(V, c)
    assert found["could_not_check"] == [gap] and "answer_incorrect" in found
    again = c.recompute(c.spec())
    assert recomputes(c) == 1 and again.value == 700.0 and again.cost == 0.0        # paid for once


def test_a_route_with_something_unknown_is_no_second_route():
    for r in (route(unknown=["filters"]), route(unknown=["currency"]), route(measure=None), route(window=None)):
        c = desk(check=Verified(700.0, "sim", None, 0.1), path=r, figures={"net_amount": 1000.0})
        assert only(run(V, c))[0] == "answer_incorrect" and recomputes(c) == 0
    c = desk(check=Verified(700.0, "sim", None, 0.1), path=route(unknown=["joins", "agent"]), figures={"net_amount": 1000.0})
    assert only(run(V, c))[0] == "answer_unverifiable"


def test_a_metric_view_check_is_not_confirmed_by_itself():
    c = desk(check=Verified(700.0, "metric_view", None, 0.02), path=route(), figures={"net_amount": 700.0})
    assert only(run(V, c))[1]["routes_agree"] == 1 and recomputes(c) == 0


# ---- the same reading judges a rerun ---------------------------------------------------------------------------------
@pytest.mark.parametrize("text, expected_, verdict", [
    ("Across 12 branches and 340 accounts, net revenue last month was $1,000.", 1000, "pass"), ("Across 12 branches and 340 accounts, net revenue last month was $1,000.", 340, "fail"),
    ("Net revenue was $1,000 or $1,200.", 1000, "unknown"), ("Nothing found.", 1000, "unknown"), ("Net revenue was 7.020 thousand.", 7020, "pass"), ("Previous month: $1,000. Current month: $1,200.", 1000, "pass")])
def test_a_rerun_is_read_the_way_the_answer_was(text, expected_, verdict):
    assert judge(Answer(text, 340.0 if "340" in text else None), expected_, 0.02, False, "What was net revenue last month?", "net_revenue", "usd") == verdict


def test_an_answer_with_a_value_and_no_figure_in_its_text_keeps_its_value():
    assert judge(Answer("See the chart.", 5.0), 5.0, 0.02) == "pass" and judge(Answer("", None, status="error"), 5.0, 0.02) == "fail"
    assert judge(Answer("Which one?", None, clarifying=True), 5.0, 0.02) == "fail" and judge(Answer("Which one?", None, clarifying=True), 5.0, 0.02, True) == "pass"


def test_a_second_route_the_charter_cannot_pay_for_is_not_run():
    for price, runs in ((0.02, 1), (0.4, 1), (0.41, 0), (3.0, 0)):
        c = desk(check=Verified(700.0, "sim", None, 0.1), path=route(), figures={"net_amount": 700.0}, price=price, config={"budget": {"cost_per_recompute": price}})
        run(V, c)          # holds the charter
        assert recomputes(c) == runs, price


def test_a_gap_is_charged_to_the_agent_that_left_it_and_to_nobody_after_it():
    """What another agent could not read is on record with that agent. The next one must not carry it."""
    c = desk(check=Verified(1000.0, "sim", None, 0.1))
    c.platform.missed = [{"what": "history", "reason": "no_access"}]          # left by whoever ran before
    assert "could_not_check" not in run(V, c)
    c.gaps = [{"what": "lineage", "reason": "no_access"}]
    assert "could_not_check" not in run(V, c)


@pytest.mark.parametrize("bad", [float("nan"), float("inf")])
def test_a_check_that_is_no_number_is_no_check(bad):
    assert only(run(V, desk(check=Verified(bad, "sim", None, 0.1)))) == ("answer_unverifiable", {"reason": "route_failed"})
    assert only(run(V, desk(check=Verified(bad, "sim", None, 0.1), path=route(), figures={"net_amount": 1000.0})))[0] == "answer_correct"
    assert only(run(V, desk(check=Verified(bad, "sim", None, 0.1), path=route(), figures={"net_amount": bad})))[1] == {"reason": "route_failed"}


def test_a_checker_that_names_another_currency_than_the_admin_did_is_itself_in_doubt():
    euros = {"endpoints": {"verifier_metric_views": {"net_revenue": {"view": TABLE, "unit": "eur"}}}}
    off = lambda config: only(run(V, desk("Net revenue last month was €1,000.", check=Verified(1000.0, "sim", None, 0.1, unit="usd"), config=config)))  # noqa: E731
    assert off(euros) == ("answer_unverifiable", {"reason": "scale"})
    assert off(None) == ("unit_or_scale_mismatch", {"factor": 1.0, "unit": "usd", "stated": "wrong"})
