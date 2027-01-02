"""The figure an answer states: every way to write a scale, a currency and a number, and what stands around the figure."""
import itertools

import pytest

from core import answer

SCALES = {1e3: "k K thousand thousands tsd. thsd thou", 1e6: "M mn mm million millions mio. mln mill Millionen", 1e9: "B bn billion billions Mrd. milliard Milliarden", 1e12: "T tn trn trillion trillions", 1e5: "lakh lakhs", 1e7: "crore crores"}
MONEY = {"usd": "$ US$ USD", "eur": "€ EUR", "gbp": "£ GBP", "jpy": "¥ JPY", "inr": "₹ INR", "cad": "CAD", "aud": "AUD", "chf": "CHF", "sek": "SEK", "nok": "NOK", "dkk": "DKK"}
AFTER = {"usd": "$ dollars dollar", "eur": "€ euros euro", "gbp": "£ pounds", "jpy": "yen ¥", "inr": "rupees ₹", "percent": "% percent pct", "basis_points": "bps|basis points|basis point"}


def value(text, metric=None, unit=None):
    return answer.read(text, metric, unit).value


@pytest.mark.parametrize("factor", SCALES)
def test_every_scale_with_every_currency(factor):
    for word, (code, marks) in itertools.product(SCALES[factor].split(), MONEY.items()):
        for mark in marks.split():
            f = answer.read(f"Revenue was {mark} 4.25 {word}", "revenue", "$")
            assert (f.value, f.unit, f.scale, f.ambiguous, f.candidates) == (pytest.approx(4.25 * factor), code, factor, False, [pytest.approx(4.25 * factor)]), f"{mark} {word}"


@pytest.mark.parametrize("unit", AFTER)
def test_every_unit_after_the_figure(unit):
    for mark in AFTER[unit].split("|" if "|" in AFTER[unit] else None):
        f = answer.read(f"It was 412 {mark}")
        assert (f.value, f.unit, f.scale, f.kind) == (412, unit, None, "number"), mark


@pytest.mark.parametrize("digits, number", [("1,234", 1234), ("1,234,567.5", 1234567.5), ("12,34,567", 1234567), ("1.234.567", 1234567), ("1.234.567,8", 1234567.8), ("1.234,56", 1234.56), ("1'234'567", 1234567), ("1'234.5", 1234.5), ("1 234 567", 1234567),
                                            ("1 234,5", 1234.5), ("12,5", 12.5), ("12,55", 12.55), ("0.5", 0.5), (".5", 0.5), ("1.5e3", 1500), ("1.5 × 10^3", 1500), ("007", 7), ("1234567", 1234567)])
def test_every_way_to_write_a_number(digits, number):
    for text, sign in ((f"It was {digits}.", 1), (f"It was -{digits}.", -1), (f"It was minus {digits}.", -1), (f"It was negative {digits}.", -1), (f"It was +{digits}", 1)):
        assert value(text) == pytest.approx(sign * number), text


@pytest.mark.parametrize("text", ["It was 5 m", "It was 5 b", "It was 5 mm", "$1.234 was it", "It was $12,34", "It was $4.200 thousand", "It was 5 cr", "It was 5 mil", "Amounts in millions: 13,020,000", "1.234 € it was", "2 hundred it was", "It was 1.234,5 and then 1,234", "It was between 4 and 5", "It was 4-5", "from 4 to 5 or so, 4 – 5",
                                  "1 in 12 it was", "8.4 per 100", "4 days and 14 hours", "2024", "$5M or $6M", "It was $5M, sorry, $6M", "It was 1e400"])
def test_what_can_be_read_two_ways_has_no_value(text):
    f = answer.read(text)
    assert f.value is None and f.ambiguous, f


SAID = """
Net revenue was $5M | 5e6
Net revenue was $5M, up 3% | 5e6
Net revenue fell by 200,000 to $5M | 5e6
Net revenue rose 12 points to $5M | 5e6
Net revenue was $5M versus $4M | 5e6
Net revenue was $5M compared with $4M last year | 5e6
Net revenue was $5M and last year $4M | 5e6
Net revenue was $5M against a target of $6M | 5e6
Net revenue was $5M, $1M short of plan | 5e6
Net revenue was $5M ± 0.2M | 5e6
Net revenue was $5M, including $1M from services | 5e6
Net revenue was $5M (3 regions) | 5e6
Net revenue was $5M (12% of the total) | 5e6
Net revenue was $5M across 12 regions | 5e6
Net revenue for the last 30 days was $5M | 5e6
Net revenue for the top 5 was $5M | none
Net revenue for 2025 was $5M | 5e6
Net revenue on 2026-03-31 at 10:30 was $5M | 5e6
Net revenue in March 2026 was $5M | 5e6
Net revenue in Q3 2026 was $5M | 5e6
Net revenue for FY26 was $5M | 5e6
Net revenue for region 7 was $5M | 5e6
Net revenue was $5M [1] | 5e6
Net revenue was $5M, 95% confidence | 5e6
I scanned 1,234 rows. Net revenue was $5M | 5e6
Net revenue was $5M. That took 12 seconds | 5e6
See https://example.invalid/12/34: net revenue was $5M | 5e6
Net revenue was over $5M | none
Net revenue was more than $5M | none
Was net revenue $5M? | none
Net revenue was $5M. Shall I show 12 months? | 5e6
Gross revenue was $5M | none
Gross revenue was $6M and net revenue was $5M | 5e6
Net revenue was $5M; gross revenue was $6M | 5e6
Net revenue was $5M in the north and $6M in the south | none
Net revenue was $5M (about €5.6M) | 5e6
The budgeted net revenue was $5M | none
Net revenue per claim was $5 | none
The average net revenue was $5 | none
The best region had net revenue of $5M | none
Net revenue was 12% | none
Employees: 1,200 | none
Net revenue: 1,200 | 1200
Net revenue was $13,020,000 (13.02 million) | 13020000
Net revenue, in thousands: 1,200 | 1200000
Net revenue ($000s): 1,200 | 1200000
Net revenue in USD millions was 13.02 | 13020000
I could not find net revenue | none
We lost $5M of net revenue | none
Net revenue | none
"""


@pytest.mark.parametrize("text, want", [line.split(" | ") for line in SAID.strip().split("\n")])
def test_what_stands_around_a_figure(text, want):
    f = answer.read(text, "net revenue", "$")
    assert f.value == (None if want == "none" else pytest.approx(float(want))), f
    assert f.ambiguous is (want == "none" and any(c.isdigit() for c in text))


@pytest.mark.parametrize("text, metric, unit, want", [("The net loss was $5M", "net income", "$", -5e6), ("There was a loss of $5M", "net revenue", "$", None), ("Net income was ($5M)", "net income", "$", -5e6), ("Net income was $5M in the red", "net income", "$", -5e6), ("The loss ratio was 5%", "loss ratio", "%", 5),
                                                     ("The score is 7.8 out of 10", "score", "", 7.8), ("It was 0.084 (8.4%)", "denial rate", "%", 8.4), ("The spread was 45 bps", "spread", "%", 45), ("ALOS was 4.6 days", "average length of stay", " days", 4.6), ("The median stay was 4 days", "average length of stay", " days", None),
                                                     ("The stay was 4.6 hours", "length of stay", " days", None), ("The stay was 4.6", "length of stay", " days", 4.6), ("Cost was 5 EUR", "cost", "$", 5), ("There were 14 claims", "claim count", "", 14), ("The claim count was 5%", "claim count", "", None)])
def test_the_metric_and_its_unit_decide(text, metric, unit, want):
    assert value(text, metric, unit) == (None if want is None else pytest.approx(want)), answer.read(text, metric, unit)


@pytest.mark.xfail(strict=True, reason="amounts in two currencies that round to each other are taken for one amount, and the more exact one wins (core/answer.py _close does not look at the currency)")
def test_an_amount_beside_it_in_another_currency_is_not_the_same_amount():
    assert value("Net revenue was $5M (about €4.6M)", "net revenue", "$") == 5e6


@pytest.mark.xfail(strict=True, reason="a metric named a loss is not known as one: _words strips every s and makes it 'lo' (core/answer.py _loss)")
def test_a_metric_that_is_a_loss_is_stated_as_one():
    assert value("The net loss was $5M", "net loss", "$") == 5e6


@pytest.mark.parametrize("text, unit, want, others", [
    ("Amounts in millions: 1,200,000", None, None, [1.2e12]), ("Amounts in millions: 900,000", None, 9e11, [9e11]), ("Amounts in millions: 13.02", None, 13.02e6, [13.02e6]), ("It was 12.345 bps", "bps", 12.345, [12.345]), ("1. North $4.0M 2. South $5.0M", None, None, [4e6, 5e6]), ("1. North $4.0M 2. South $5.0M 3. West $6.0M", None, None, [4e6, 5e6, 6e6]), ("1. Net revenue was $5M", None, 5e6, [5e6]),
    ("It was 13,020,000 or 13.02 million", None, 13020000, [13020000]), ("It was 13.0 million (13,020,000)", None, 13020000, [13020000]), ("It was 1.2 million (1,234,567)", None, 1234567, [1234567]), ("It was 1,3 Mio. (1.302.000)", None, 1302000, [1302000]), ("It was 0.084 (8.4%)", "%", 8.4, [8.4]), ("It was 8% (8.4%)", "%", None, [8, 8.4]),
    ("It was 412 days", "days", 412, [412]), ("It was 412 days", "$", None, [412]), ("It was 412 days", "%", None, [412]), ("It was 412 orders", "$", None, [412]), ("It was 12 in 5 stores", None, 12, [12])])
def test_one_value_said_twice_and_a_value_in_another_unit(text, unit, want, others):
    f = answer.read(text, None, unit)
    assert f.value == (want if want is None else pytest.approx(want)) and f.ambiguous is (want is None) and (others is None or f.candidates == [pytest.approx(x) for x in others])


def test_a_word_behind_a_number_is_its_unit_only_when_it_names_things():
    assert [answer.read(f"It was 412 {w}").unit for w in ("in", "for", "and", "was", "today", "claims", "orders")] == [None] * 5 + ["claims", "orders"]


def test_tables_and_lists():
    t = answer.read("| Region | Revenue |\n|---|---|\n| North | $4M |\n| South | $5M |")
    assert (t.kind, t.value, t.ambiguous, t.items) == ("table", None, True, [{"label": "North", "value": 4e6, "unit": "usd"}, {"label": "South", "value": 5e6, "unit": "usd"}]) and t.candidates == [4e6, 5e6]
    t = answer.read("| Region | Revenue |\n|---|---|\n| North | $4M |\n| South | $5M |\n| Total | $9M |", "revenue", "$")
    assert (t.kind, t.value, t.unit, len(t.items)) == ("table", 9e6, "usd", 3)
    for text in ("- North: 4,000\n- South: 5,000", "1. North 4,000\n2. South 5,000", "1. North 4,000 2. South 5,000"):
        f = answer.read(text)
        assert (f.kind, f.value, [i["value"] for i in f.items], [i["label"] for i in f.items]) == ("list", None, [4000, 5000], ["North", "South"])
    f = answer.read("Revenue was $9M:\n- North: $4M\n- South: $5M", "revenue", "$")
    assert (f.kind, f.value, len(f.items)) == ("list", 9e6, 2) and answer.read("- Revenue was $9M", "revenue", "$").kind == "number"
    assert answer.read("- North: $4M\n- South: $5M\nTotal: $9M", "revenue", "$").value == 9e6 and answer.read("Revenue was $8M:\n- North: $4M\n- Total: $9M", "revenue", "$").value is None


def test_nothing_was_said():
    for text, ambiguous in ((None, None), ("", None), ("No figure.", False)):
        f = answer.read(text)
        assert (f.kind, f.value, f.ambiguous, f.candidates, f.items) == ("none", None, ambiguous, [], [])


@pytest.mark.parametrize("text, back", [("Which region do you mean?", True), ("Did you mean Q3 2026 or Q4 2026?", True), ("It was $5M. Shall I plot it?", False), ("It was $5M.", False), ("Which one: 12 regions or 4 plans?", True), (None, False), ("", False), ("- North 4,000\n- South 5,000\nWhich one?", False), ("Which region do you mean?  \n", True)])
def test_an_answer_that_only_asks_back(text, back):
    assert answer.asks_back(text) is back


@pytest.mark.parametrize("unit, name", [(None, None), ("", "plain"), ("  ", "plain"), ("$", "usd"), ("%", "percent"), ("Percentage", "percent"), (" days", "days"), ("bps", "basis_points"), ("EUR", "eur"), ("claims", "claims")])
def test_a_unit_has_one_name(unit, name):
    assert answer.unit_name(unit) == name


def test_a_long_answer_is_read_to_a_limit():
    for n, want in ((19_000, 5e6), (21_000, None)):
        assert value("x " * (n // 2) + "Net revenue was $5M", "net revenue", "$") == want
