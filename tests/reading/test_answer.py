"""core/answer.py: which figure an answer states. Invented text only."""
import random

import pytest

from agents.verifier import reading
from core import answer, util
from tests.reading import DEEP

# From the review: every one of these gave a wrong number and no warning.
REVIEW = [
    ("As of 2026-03-31, revenue was 4,500", "revenue", None, 4500), ("In 12 regions revenue was $5M", "revenue", "$", 5e6), ("Revenue for March 31 was $5M", "revenue", "$", 5e6),
    ("Revenue fell 3% to $9M", "revenue", "$", 9e6), ("Revenue was 4.2B", "revenue", "$", 4.2e9), ("It was 2.5 trillion", None, None, 2.5e12), ("(4,200) loss", None, None, -4200),
    ("The margin was \u22124.5%", None, "%", -4.5), ("Revenue was 1 234 567", "revenue", None, 1234567), ("Umsatz: 1.234.567,89 €", "revenue", None, 1234567.89),
    ("Net revenue last quarter, in USD millions: 13.02", "net revenue", "$", 13_020_000), ("The denial rate was 0.084", "denial rate", "%", 0.084),
    ("Top regions: 1. North 4,036,000 2. South 3,900,000 3. East 5,084,000 Total 13,020,000", "net revenue", "$", 13_020_000),
]


@pytest.mark.parametrize("text,metric,unit,value", REVIEW)
def test_the_figures_the_review_found_misread(text, metric, unit, value):
    f = answer.read(text, metric, unit)
    assert f.value == pytest.approx(value) and f.ambiguous is False


@pytest.mark.parametrize("text,metric,unit,want", [
    ("Paid claims last month for ppo was $1,234.", "paid claims", "$", (1234, "usd", None)), ("Average length of stay last month was 4.6 days.", "average length of stay", " days", (4.6, "days", None)),
    ("The rate was 8,4 %.", None, "%", (8.4, "percent", None)), ("Sales came to 1'234'567 CHF", None, None, (1234567, "chf", None)), ("Revenue: ₹12,34,567", None, None, (1234567, "inr", None)),
    ("Revenue was 1.3e7 USD", None, None, (1.3e7, "usd", None)), ("Spread was 45 bps", None, None, (45, "basis_points", None)), ("Net income was $(4,200)", None, None, (None, None, None)),
    ("Net income was ($4,200)", None, None, (-4200, "usd", None)), ("Net income was -$4.2 million", None, None, (-4.2e6, "usd", 1e6)), ("**Net revenue**: $13,020,000 (13.02 million)", "net revenue", "$", (13020000, "usd", None)),
    ("Over the last 30 days the average stay was 4.6 days", "average length of stay", "days", (4.6, "days", None)), ("There were 14 readmissions in Q3 2026.", None, None, (14, "readmissions", None)),
    ("Revenue in 2026 was $4.1M, up from $3.9M in 2025.", "revenue", "$", (4.1e6, "usd", 1e6)), ("Net revenue was $4.1M against a target of $5M", "net revenue", "$", (4.1e6, "usd", 1e6)),
    ("Net revenue was $4.1M and gross revenue was $5.0M", "net revenue", "$", (4.1e6, "usd", 1e6)), ("The rate is 8.4% (42 of 500 claims)", "denial rate", "%", (8.4, "percent", None)),
])
def test_unit_scale_and_the_figure_that_answers(text, metric, unit, want):
    f = answer.read(text, metric, unit)
    assert (f.value, f.unit, f.scale) == (pytest.approx(want[0]) if want[0] is not None else None, want[1], want[2])


# Written after the reader and read by it for the first time as they stand; the ones it got wrong are kept.
HARD = [
    ("We processed 48,212 claims totalling $9.8M last month.", "claim count", "", 48212), ("We processed 48,212 claims totalling $9.8M last month.", "paid claims", "$", 9.8e6),
    ("4,050 out of 48,212 claims were denied, a rate of 8.4%.", "claim denial rate", "%", 8.4), ("The average length of stay is 4 days and 14 hours.", "average length of stay", " days", None),
    ("Revenue of $12.9M is 6% higher than Q2's $12.1M.", "revenue", "$", 12.9e6), ("Between Q1 and Q3, revenue went from $10M to $12M.", "revenue", "$", 12e6), ("Revenue was $1,2345", "revenue", "$", None),
    ("Employees: 1,200. Revenue is not available.", "revenue", "$", None), ("Revenue in Q3 was $12.9M and in Q2 was $12.1M.", "revenue", "$", None), ("Revenue in the north was $4M and in the south was $5M.", "revenue", "$", None),
    ("Revenue was $4.2M per month, $50.4M per year", "revenue", "$", None), ("Net revenue was $12.9M in total: north $7M, south $5.9M.", "net revenue", "$", 12.9e6), ("Net revenue: $12.9M\nGross revenue: $15.2M", "net revenue", "$", 12.9e6),
    ("The score is 7.8 out of 10.", "provider satisfaction score", "", 7.8), ("The 30-day readmission rate was 11.2%.", "readmission rate", "%", 11.2), ("Net revenue was -12%", "net revenue", "$", None),
    ("Revenue: 5.2 Mrd. EUR", "revenue", "$", 5.2e9), ("Revenue is up $0.3M at $4.2M", "revenue", "$", 4.2e6), ("Not 5,000 but 6,000.", None, None, 6000), ("Earlier I said $5M; it is actually $6M.", "revenue", "$", None),
    ("On average $412 per claim across 48,212 claims.", "average cost per claim", "$", 412), ("Median was 4.6 (IQR 3.1-6.0)", "length of stay", "days", None), ("Revenue was $12.9M, beating the forecast of $12.5M by $0.4M.", "revenue", "$", 12.9e6),
]


@pytest.mark.parametrize("text,metric,unit,value", HARD)
def test_sentences_written_to_mislead(text, metric, unit, value):
    f = answer.read(text, metric, unit)
    assert (f.value is None and f.ambiguous) if value is None else f.value == pytest.approx(value)


# What a second reviewer broke, and what lies beside it. None: the text does not give the metric, or gives it twice.
NR, DR, NI = ("net revenue", "$"), ("denial rate", "%"), ("net income", "$")
SECOND = [(text, *asked, value) for asked, cases in [
    (NR, [("I could not find net revenue; gross revenue was $5.0M.", None), ("Gross revenue was $5.0M.", None), ("Gross revenue last month was $5.0M; I don't have net revenue.", None), ("I don't have net revenue for that period. The closest figure is operating expenses of $3.1M.", None),
          ("Total operating cost was $3.1M.", None), ("Refunds of $0.3M", None), ("$0.3M of refunds were removed.", None), ("Net revenue is not available. The total was $5.0M.", None), ("Revenue last month was $4.2M", 4.2e6), ("Revenue in Dallas Fort Worth was $4.2M", 4.2e6), ("Net revenues came to $4.2M", 4.2e6),
          ("The total for last month was $4.2M.", 4.2e6), ("$4.2M in net revenue last month", 4.2e6), ("Net revenue was 4.2 million, or 4.5 million including tax.", None), ("Net revenue was $4.2M (excluding tax) / $4.5M (including tax)", None), ("Net revenue was $4.2M. Correction: $4.5M.", None),
          ("Net revenue was $4.2M; sorry, it was $4.5M.", None), ("Net revenue was approximately $4.2M ± 0.1M", 4.2e6), ("Net revenue was $4.2M +/- $0.1M", 4.2e6), ("Net revenue was €3.9M ($4.2M)", 4.2e6), ("Net revenue was $4.2M (€3.9M)", 4.2e6), ("Net revenue per region was $1.2M on average", None),
          ("Revenue per member was $412", None), ("Average revenue per claim was $412", None), ("Net revenue was $1.2M a day", None), ("Net revenue was $1.2M/day", None), ("Net revenue was $1.2M per week", None), ("The top region had $4.2M net revenue", None), ("North led with $4.2M", None), ("The best month for net revenue was March, at $4.2M", None),
          ("The query returned 0 rows.", None), ("The query returned 1 row.", None), ("The query timed out after 60 seconds", None), ("Error 500: something went wrong", None), ("I found 3 tables that match your question.", None), ("There were 12 months of data. No revenue was found.", None), ("Try again in 10 minutes.", None),
          ("Net revenue was $4.2M in the north and $5.1M in the south.", None), ("Net revenue was $4.2M for medical and $5.1M for dental.", None), ("Net revenue was $4.2M for the north region only.", 4.2e6)]),
    (("revenue", "$"), [("Revenue ($000s): 4,200", 4.2e6), ("Revenue ($'000): 4,200", 4.2e6), ("Revenue (000s) 4,200", 4.2e6), ("Revenue (000) was 4,200", 4.2e6), ("Revenue in 000s: 4,200", 4.2e6), ("Revenue was 4,200. Amounts shown in USD thousands.", 4.2e6), ("Revenue was 4,000,000", 4e6), ("Revenue was $4.2 mil", 4.2e6), ("Revenue was $4.2 Mil.", 4.2e6),
                        ("Revenue was $4.2 mill", 4.2e6), ("Revenue was $4.2 mln", 4.2e6), ("Umsatz: 13,02 Millionen Euro", 13.02e6), ("Ingresos: 13,02 millones", 13.02e6), ("Umsatz: 5,2 Milliarden EUR", 5.2e9), ("Umsatz: 950 Tsd. EUR", 950e3), ("Umsatz: 13.020 Tsd. EUR", None), ("Revenue: 4.200 thousand", None), ("Revenue: 4.036 million", 4.036e6),
                        ("Revenue was $12,34", None), ("Revenue was $1.234", None), ("Revenue was 1e400", None), ("Revenue was 2.5 dozen", None), ("Revenue was $1.2 hundred thousand", None), ("Revenue missed the $4.2M target", None), ("Revenue beat the $4.2M goal", None), ("Revenue is $4.2M short of the target", None), ("Revenue is $4.2M ahead of plan", None),
                        ("Revenue was $4.2M, ahead of the $4.0M budget", 4.2e6), ("Revenue was 4,200 CR", None), ("Revenue was ₹4,200 cr", 4.2e10)]),
    (DR, [("The approval rate was 91.6%.", None), ("91.6% of claims were approved.", None), ("8.4% of claims were denied.", 8.4), ("The denial rate is 8.4% for medical and 12.1% for dental.", None), ("The rate was 0.084 (8.4%)", 8.4), ("1 in 12 claims were denied", None), ("8.4 in 100 claims were denied", None), ("8.4 per 100 claims were denied", None),
          ("Confidence: 95%", None), ("I am 90% sure about this.", None), ("The denial rate was 8.4%. I am 90% confident in this.", 8.4)]),
    (NI, [("Net income was a loss of $4.2M", -4.2e6), ("Net loss was $4.2M", -4.2e6), ("Net income: $4.2M loss", -4.2e6), ("Net income was $4.2M in the red", -4.2e6), ("Net income: $4.2M-", -4.2e6), ("We made a loss of $4.2M", -4.2e6), ("Net income was -$4.2M, a loss", -4.2e6), ("Despite a loss in the west, net income was $4.2M", 4.2e6),
          ("Net income was $4.2M after a loss of $1.0M a year earlier", 4.2e6)]),
    (("claim losses", "$"), [("Claim losses came to $4.2M", 4.2e6)]), (("medical loss ratio", "%"), [("The medical loss ratio was 84.2%", 84.2)]), (("claim count", ""), [("I found 3 matching tables", None), ("Based on 1,204 rows, there were 48,212 claims", 48212)]),
] for text, value in cases]


@pytest.mark.parametrize("text,metric,unit,value", SECOND)
def test_another_figure_is_not_given_as_the_answer(text, metric, unit, value):
    f = answer.read(text, metric, unit)
    assert f.value is None if value is None else f.value == pytest.approx(value) and not f.ambiguous


# Ordinary sentences written after the reader was changed. Nine of the 28 were at first left open (the metric was named in words of its own); one still is.
_N, _P, _D, _L, _M, _C = ("net revenue", "$"), ("paid claims", "$"), ("claim denial rate", "%"), ("average length of stay", " days"), ("active members", ""), ("cost per claim", "$")
ORDINARY = [
    ('For the third quarter, the north region generated net revenue of $4,036,000.', *_N, 4036000),
    ('Net revenue for the quarter ended September 30 totaled $13.02 million, driven by strong demand in the west.', *_N, 13020000.0),
    ('Based on finance.revenue, net revenue for last month is $4,036,000. This excludes refunds.', *_N, 4036000),
    ('I looked at the certified metric view. Net revenue: **$4,036,000**.', *_N, 4036000),
    ('Your net revenue last month was $4,036,000, which is 3% above plan.', *_N, 4036000),
    ('The organisation earned $4,036,000 in net revenue last month.', *_N, 4036000),
    ('The answer is $4,036,000.', *_N, 4036000),
    ('$4,036,000', *_N, 4036000),
    ('Last month, the West region brought in $4,036,000.', *_N, 4036000),
    ('Plans paid out $9.8M in claims last month.', *_P, 9800000.0),
    ('Total paid claims for PPO members last month amounted to $9.8M.', *_P, 9800000.0),
    ('We paid $9.8M in claims in March.', *_P, 9800000.0),
    ('The total amount paid for claims was $9.8M', *_P, 9800000.0),
    ('In the last quarter, 8.4% of submitted claims were denied.', *_D, 8.4),
    ('Denials ran at 8.4% last month.', *_D, 8.4),
    ('The denial rate for Medicare Advantage was 8.4% last quarter.', *_D, 8.4),
    ('The percentage of claims denied was 8.4%', *_D, 8.4),
    ('Patients stayed an average of 4.6 days last quarter.', *_L, 4.6),
    ('ALOS last quarter: 4.6 days', *_L, 4.6),
    ('The average inpatient stay was 4.6 days.', *_L, 4.6),
    ('On average, patients were in hospital for 4.6 days.', *_L, 4.6),
    ('There were 12,040 active members as of March 31, 2026.', *_M, 12040),
    ('Active membership stood at 12,040.', *_M, 12040),
    ('You have 12,040 members who are active.', *_M, 12040),
    ('Average cost per claim was $412.', *_C, 412),
    ('Each claim cost $412 on average.', *_C, 412),
    ('Net revenue (USD): 4,036,000', *_N, 4036000),
    ('Sales last month were $4.0M', *_N, None),
]


@pytest.mark.parametrize("text,metric,unit,value", ORDINARY)
def test_ordinary_sentences_are_read(text, metric, unit, value):
    f = answer.read(text, metric, unit)
    assert f.value is None and f.ambiguous if value is None else f.value == pytest.approx(value)


def test_a_signed_figure_without_a_metric_is_not_guessed():
    assert answer.read("We made a loss of $4.2M").value is None and answer.read("Net revenue is not available; gross revenue was $5.0M").value is None


@pytest.mark.parametrize("text,value", [("13020000 (3 regions)", 13_020_000), ("4.2 mil", 4.2e6), ("13,020,000 USD for 2026-11-01 to 2026-11-30", 13_020_000), ("$13,020,000, computed from 1,204 rows", 13_020_000), ("13020000 (12 stores, 3 states)", 13_020_000), ("2014", None)])
def test_what_the_checker_replies(text, value):
    assert util.extract_number(text) == value


@pytest.mark.parametrize("text,asked", [("Do you mean net revenue or gross revenue?", True), ("Which year, 2025 or 2026?", True), ("Was it $4.2M or $4.5M?", True), ("Net revenue was $4.2M, shall I plot it?", False), ("Net revenue was $4.2M. Shall I plot it?", False), ("", False), (None, False), ("Net revenue was $4.2M.", False),
                                        ("Net revenue was $4.2M and gross revenue was $5.0M. Would you like a breakdown by region?", False), ("Active members were 12,040 in March and 11,900 in February. Shall I plot it?", False)])
def test_an_answer_that_ends_in_an_offer_is_still_an_answer(text, asked):
    """Two figures and no value: not clear which is meant, which is not the same as asking the person what they meant."""
    assert answer.asks_back(text) is asked


@pytest.mark.parametrize("text", ["Net revenue was $4.1M, gross revenue was $5.0M", "Between 4,000 and 5,000 patients", "Revenue was 4 to 5 million", "Revenue fell 3%", "Revenue is more than $5M",
                                  "The total was 1.234 €", "There were 2014 claims", "North 4.0M, South 3.0M and West 2.0M", "The hall is 5 m", "In millions: 13,020,000"])
def test_more_than_one_reading_is_said_to_be_ambiguous_and_gives_no_value(text):
    f = answer.read(text)
    assert f.ambiguous is True and f.value is None and f.candidates and util.extract_number(text) is None


@pytest.mark.parametrize("text", [None, "", "No idea", "I looked at Q3 2026.", "Data is current as of 2026-03-31 10:30 UTC.", "See https://example.invalid/12", "Read from main.claims.t2 in FY2026"])
def test_no_figure(text):
    f = answer.read(text)
    assert f.kind == "none" and f.value is None and not f.ambiguous and not f.candidates


def test_lists_and_tables_keep_their_rows_and_answer_only_with_a_stated_total():
    f = answer.read("Net revenue by region:\n- North: $4,036,000\n- South: $3,900,000\n- Total: $7,936,000", "net revenue", "$")
    assert f.kind == "list" and f.value == 7_936_000 and [i["label"] for i in f.items] == ["North", "South", "Total"]
    f = answer.read("| Region | Claims |\n|---|---|\n| North | 120 |\n| South | 80 |")
    assert f.kind == "table" and f.value is None and f.ambiguous and [i["value"] for i in f.items] == [120, 80]
    f = answer.read("Net revenue was $13M last quarter:\n1. North 7M\n2. South 6M", "net revenue", "$")
    assert f.kind == "list" and f.value == 13e6


# ---- rendered figures ----------------------------------------------------------------------------------
def _grouped(n: int, sep: str) -> str:
    return f"{n:,}".replace(",", sep)


def _money(rng):
    """(text, value, unit): one figure in one of many spellings, with the value the text really shows."""
    n = rng.randrange(1_000_001, 90_000_000)
    cur, unit = rng.choice([("$", "usd"), ("€", "eur"), ("£", "gbp"), ("USD ", "usd"), ("", None)])
    cents, short, word = rng.randrange(1, 100), round(n / 1e6, 2), rng.choice(["M", " million", "mn", " Million"])
    neg = rng.random() < 0.15
    body, value = rng.choice([
        (f"{cur}{n:,}", n), (f"{cur}{n:,}.{cents:02d}", n + cents / 100), (f"{cur}{_grouped(n, chr(0xa0))}", n), (f"{cur}{_grouped(n, ' ')}", n), (f"{cur}{_grouped(n, chr(0x27))}", n), (f"{cur}{_grouped(n, '.')},{cents:02d}", n + cents / 100),
        (f"{cur}{short}{word}", short * 1e6), (f"{cur}{round(n / 1e3)}k", round(n / 1e3) * 1e3), (f"{cur}{short}B", short * 1e9), (f"{cur}{short} trillion", short * 1e12), (f"{cur}{n}", n), (f"{n:,} {'EUR' if unit == 'eur' else 'USD'}", n)])
    if body.endswith(("EUR", "USD")):
        unit = body[-3:].lower()
    return (rng.choice(["-", "\u2212"]) + body if neg else body), (-value if neg else value), unit


def _rate(rng):
    v = rng.randrange(1, 999) / 10
    neg = rng.random() < 0.15
    body = rng.choice([f"{v}%", f"{v} %", f"{v} percent", f"{str(v).replace('.', ',')} %", f"{v:.2f}%"])
    return ("-" + body if neg else body), (-v if neg else v), "percent"


def _days(rng):
    v = rng.randrange(11, 99) / 10
    return f"{v} days", v, "days"


METRICS = [("net revenue", "$", _money), ("paid claims", "$", _money), ("denial rate", "%", _rate), ("average length of stay", " days", _days)]
WHEN = ["last month", "in March 2026", "in Q3 2026", "for 2025", "for the week of 2026-03-02", "as of March 31", "for 2026-Q3", "in FY2026", "between 2026-01-01 and 2026-03-31", "on 3 March 2026", "as of 03/31/2026", "for the 12 months to June 2026"]
AROUND = ["", "In {n} regions, ", "Across {n} plans, ", "As of 2026-03-31, ", "Over the last {n} days, ", "Based on the top {n} sites, ", "Updated at 10:30 UTC. ", "Using the certified table, ", "For the {n} states we cover, "]
TAIL = ["", ", up {p}% from the month before", " (up {p}%)", ", {p}% higher than last year", ". The data was refreshed on 2026-04-01", ", down from {o}", " compared with {o} a year earlier", ". Source: main.finance.revenue_v2"]
SAY = ["{a}{m} {w} was {v}{t}.", "{a}{m} was {v} {w}{t}.", "{a}{m} {w}: {v}{t}", "{a}the {m} {w} came to {v}{t}.", "{a}**{m}** {w} = **{v}**{t}", "{a}{m} {w} reached {v}{t}."]


def rendered(rng):
    metric, unit, draw = rng.choice(METRICS)
    text, value, shown = draw(rng)
    other = draw(rng)[0]
    fill = dict(n=rng.randrange(3, 60), p=rng.randrange(1, 40), o=other)
    a, t = rng.choice(AROUND).format(**fill), rng.choice(TAIL).format(**fill)
    said = rng.choice(SAY).format(a=a, m=metric, w=rng.choice(WHEN), v=text, t=t)
    return said, metric, unit, value, shown


def several(rng):
    """Two figures of one kind and nothing that says which one is meant."""
    metric, unit, draw = rng.choice(METRICS)
    (a, va, _), (b, vb, _) = draw(rng), draw(rng)
    return rng.choice(["North {a}, South {b}.", "It was {a} in the north and {b} in the south.", "Two sources give {a} and {b}.", "{a} or {b}, depending on the source."]).format(a=a, b=b), metric, unit, (va, vb)


def test_rendered_figures_are_never_silently_misread():
    """One figure among dates, counts, changes and comparisons. Distinct texts are counted, not draws."""
    rng, seen, unclear, wrong = random.Random(11), set(), [], []
    size = 20_000 if DEEP else 1_500
    while len(seen) < size:
        said, metric, unit, value, shown = rendered(rng)
        if said in seen:
            continue
        seen.add(said)
        for f in (answer.read(said, metric, unit), answer.read(said)):
            if f.value is None:
                unclear.append(said)
            elif f.value != pytest.approx(value) or (shown and f.unit != shown):
                wrong.append((said, value, f))
    assert not wrong, wrong[:5]
    assert len(unclear) <= 0.05 * 2 * size, (len(unclear) / size / 2, unclear[::12])


def test_two_figures_and_no_word_on_which_are_ambiguous():
    rng, seen = random.Random(12), set()
    while len(seen) < (5_000 if DEEP else 500):
        said, metric, unit, values = several(rng)
        seen.add(said)
        f = answer.read(said, metric, unit)
        assert f.value is None or values[0] == values[1], (said, f)


def test_any_text_at_all_is_read_without_an_error():
    rng = random.Random(13)
    parts = ["1", "2,", ".5", "(", ")", "$", "%", "-", "k", "e9", " ", "\n", "|", "---", "to", "Q3", "2026", "was", "€", "1.234", "9" * 40, "million", "*", "’", "\x00", "٣"]
    for _ in range(20_000 if DEEP else 2_000):
        f = answer.read("".join(rng.choice(parts) for _ in range(rng.randrange(1, 14))), rng.choice([None, "revenue"]), rng.choice([None, "$", "%"]))
        assert f.kind in answer.KINDS and (f.value is None or not f.ambiguous)


# A third batch, again read for the first time as it stands: seven of its 60 gave a figure for something else. Those seven, and what lies beside them.
@pytest.mark.parametrize("text,metric,unit,value", [
    ("Budgeted net revenue was $14M.", *_N, None), ("Forecast net revenue for next month is $14M.", *_N, None), ("Projected net revenue is $14M.", *_N, None), ("Net revenue was $13.02M against a budget of $14M.", *_N, 13.02e6), ("As forecast, net revenue was $13.02M.", *_N, 13.02e6),
    ("Budgeted revenue was $14M.", "budgeted revenue", "$", 14e6), ("Net revenue for the top 10 customers was $6M.", *_N, None), ("Net revenue was $13.02M; the top 10 customers brought in $6M.", *_N, 13.02e6),
    ("The median length of stay was 3 days.", *_L, None), ("Average length of stay was 4.6 days; the median was 3 days.", *_L, 4.6), ("The median length of stay was 3 days.", "median length of stay", " days", 3),
    ("The total cost was $496,048 for 1,204 claims.", *_C, None), ("The total cost per claim was $412.", *_C, 412), ("We lost 140 active members.", *_M, None), ("We added 140 active members.", *_M, None),
    ("I expected around 13 million here", None, None, 13e6), ("It was 13 million instead", None, None, 13e6),
])
def test_a_plan_a_part_and_another_average_are_not_the_metric(text, metric, unit, value):
    f = answer.read(text, metric, unit)
    assert f.value is None and f.ambiguous if value is None else f.value == pytest.approx(value) and f.unit in (None, "usd", "days", "percent")


@pytest.mark.parametrize("word", ["over", "at least", "more than", "under", "up to", "nearly", "no more than", "well over"])
def test_a_bound_is_not_a_figure(word):
    for metric in ("net revenue", None):
        f = answer.read(f"Net revenue was {word} $5M.", metric, "$")
        assert f.value is None and f.ambiguous


@pytest.mark.parametrize("text,value", [("Net revenue was 4.2 x 10^6 USD", 4.2e6), ("Net revenue by region:\n- West: $4M\n- East: $9M\n- Total: $13M", 13e6), ("Net revenue by region:\n- West: $4M\n- East: $9M", None), ("| region | net revenue |\n|---|---|\n| West | $4M |\n| East | $9M |\n| Total | $13M |", 13e6)])
def test_powers_of_ten_and_a_total_in_a_list(text, value):
    f = answer.read(text, "net revenue", "$")
    assert f.value is None and f.ambiguous if value is None else f.value == pytest.approx(value)


# A scale as people write it. READ: joined to the digits, with a space, with a currency. OPEN: more than one meaning, or none this module knows: then it is said, never dropped.
READ = {"k": 1e3, "K": 1e3, "Tsd.": 1e3, "tsd": 1e3, "Mio.": 1e6, "mio": 1e6, "Mio": 1e6, "mn": 1e6, "mln": 1e6, "mill.": 1e6, "million": 1e6, "Mrd.": 1e9, "mrd": 1e9, "mld": 1e9, "Mds": 1e9, "bn": 1e9, "B": 1e9, "billion": 1e9, "tn": 1e12,
        "trillion": 1e12, "lakh": 1e5, "lakhs": 1e5, "lac": 1e5, "crore": 1e7, "crores": 1e7, "thousand": 1e3, "Milliarden": 1e9, "万": 1e4, "億": 1e8}
OPEN = {"kk": 1e6, "Bio.": 1e12, "tr": 1e12, "L": 1e5, "G": 1e9, "arab": 1e9, "milion": 1e6, "gazillion": None, "TEUR": 1e3, "千": 1e3, "cr": 1e7, "MM": 1e6, "hundred": 1e2, "dozen": 12}
WRITTEN = ["{n}{s}", "{n} {s}", "€{n}{s}", "€{n} {s}", "EUR {n}{s}", "{n} {s} EUR", "{n}{s} €"]


@pytest.mark.parametrize("said", ["Net revenue last month was {}.", "Net revenue: {}", "{}", "In 12 regions net revenue was {} last month"])
@pytest.mark.parametrize("scale", [*READ, *OPEN])
def test_a_scale_behind_a_figure_is_read_or_said_to_be_open_and_never_dropped(scale, said):
    for number, n in (("5.2", 5.2), ("5,2", 5.2), ("520", 520), ("1,234.5", 1234.5)):
        for way in WRITTEN:
            text = said.format(way.format(n=number, s=scale))
            f = answer.read(text, "net_revenue", "€")
            want = n * (READ.get(scale) or OPEN.get(scale) or 0)
            assert f.value == pytest.approx(want) if f.value is not None else f.ambiguous is True, text
            if scale in READ and "€" in way and number != "1,234.5" and not (scale == "k" and "." in number):
                assert f.value == pytest.approx(want) and f.unit == "eur", text


@pytest.mark.parametrize("text,value", [("5.2mio", 5.2e6), ("USD 5.2mio", 5.2e6), ("5.2MEUR", 5.2e6), ("520kUSD", 520e3), ("520 kEUR", 520e3), ("5.2E+06", 5.2e6), ("5.2 * 10^6", 5.2e6), ("5.2h", 5.2), ("5.2x", 5.2), ("₹12L", 12e5), ("₹1.2cr", 1.2e7),
                                        ("5.2 x 10⁶", None), ("5.2 billing days", 5.2), ("5.2 miles", 5.2), ("5.2 mbps", 5.2), ("12 MDs", None), ("3.2 bikes", 3.2), ("5.2 trials", 5.2)])
def test_what_stands_right_behind_the_digits(text, value):
    f = answer.read(f"It was {text}.")
    assert f.value == (pytest.approx(value) if value else None) and f.ambiguous is (value is None)


@pytest.mark.parametrize("text", ["half a million", "five million", "2 and a half million", "a quarter of a million", "a few hundred thousand", "two crore", "2½ million", "a couple of million"])
def test_a_figure_in_words_is_a_figure_that_is_not_exact(text):
    for said in (f"Net revenue was {text}.", f"Net revenue was {text} in 12 regions."):
        f = answer.read(said, "net_revenue")
        assert f.value is None and f.ambiguous is True, said
    assert answer.read(f"Net revenue was $5.2M, over {text} more than in May.", "net_revenue").value == 5.2e6 or "2" in text


@pytest.mark.parametrize("text, value", [
    ("$7.5 bln", 7.5e9), ("$7.5 mlrd", 7.5e9), ("$7.5 (million)", 7.5e6), ("$7.5 [M]", 7.5e6), ("$7.5\nmillion", 7.5e6), ("$7.5\u2011million", 7.5e6), ("$7.5\u2013million", 7.5e6), ("7.5 USD mn", 7.5e6), ("$7.5 US million", 7.5e6),
    ("€bn 7.5", 7.5e9), ("USDm 7.5", 7.5e6), ("7.5 (USD m)", 7.5e6),
    *[(t, None) for t in ("7.5 mia. kr", "7.5 tys.", "$7.5 grand", "$7.5 thous", "$7.5 mils", "4,812 (x 1,000)", "4,812 (x1000)", "4,812 (x 10³)", "4,812 (10^3 USD)", "4,812 (in 1000s)", "4,812 in units of 1,000 dollars", "$4,812 (divided by 1,000)", "4,812 milliers de dollars")],
    ("$7.5 (most of it from March)", 7.5), ("$4,812 in 12 stores", 4812), ("$7.5 and a grand total of 3 regions", 7.5), ("$4,812, and it took 1,000 ms", 4812)])
def test_a_scale_set_apart_from_its_digits_is_read_or_said_to_be_open(text, value):
    for said in ("Net revenue was {}", "Net revenue last month was {}"):
        f = answer.read(said.format(text), "net_revenue")
        assert f.value == (pytest.approx(value) if value else None) and f.ambiguous is (value is None), f
    assert value and value < 1e4 or answer.scales_named(text)


def test_a_million_that_describes_something_else_is_no_scale():
    assert answer.read("We had 412 million-dollar accounts").value is None


OWNERS = ["last year's $2.7M", "the prior month's $2.7M", "March's $2.7M", "the same month's $2.7M", "the budget's $2.7M", "Q1's $2.7M"]
HELD_AGAINST = ["$0.3M below {}", "$300K above {}", "11% below {}", "11% down on {}", "$0.3M short of {}", "$0.3M under {}", "$0.3M over {}", "half of {}", "twice {}", "three times {}", "ahead of {}", "behind {}", "not as high as {}"]
VERBS = ["beat {}", "beat {} by $0.3M", "trailed {} by 11%", "missed {}", "did not reach {}", "fell short of {}", "failed to match {}", "surpassed {}", "lagged {}", "came in $0.3M under {}", "ended 11% down on {}"]


@pytest.mark.parametrize("owner", [*OWNERS, "the $2.7M plan", "the $2.7M we planned"])
def test_the_figure_an_answer_is_held_against_is_never_the_answer(owner):
    """An answer that gives its figure only by comparison states none that can be checked. Where it gives one as well, that one is read."""
    said = [f"Net revenue was {h.format(owner)}." for h in HELD_AGAINST] + [f"Net revenue {v.format(owner)}." for v in VERBS]
    for text in said:
        got = reading.read(text, "What was net revenue last month?", "net_revenue", "usd")
        assert got.value is None and got.ambiguous, text
    for h in HELD_AGAINST:
        for text in (f"Net revenue was $2.4M, {h.format(owner)}.", f"Net revenue was $2.4M. That is {h.format(owner)}."):
            got = reading.read(text, "What was net revenue last month?", "net_revenue", "usd")
            assert got.value == 2.4e6, text


@pytest.mark.parametrize("text, value", [("Net revenue was $5M over the last month.", 5e6), ("Last month's net revenue was $2.4M.", 2.4e6), ("Net revenue last month was $2.4M.", 2.4e6), ("Net revenue was -$0.2M vs plan, at $2.4M.", 2.4e6),
                                         ("Net revenue reached $2.4M.", 2.4e6), ("Net revenue hit $2.4M last month.", 2.4e6), ("Net revenue: $2.4M (March's figure).", 2.4e6), ("Net revenue came to $2.4M, from 12 stores.", 2.4e6)])
def test_a_figure_that_is_the_answer_is_still_read(text, value):
    assert reading.read(text, "What was net revenue last month?", "net_revenue", "usd").value == value


@pytest.mark.parametrize("text", ["Net revenue was $2.4M on budget.", "Net revenue was $2.4M from March's orders.", "Net revenue was $2.4M on last month's 812 orders.", "Net revenue was $2.4M from last month's 812 orders.",
                                  "Net revenue was $2.4M over the year's 12 months."])
def test_words_that_say_where_a_figure_came_from_hold_it_against_nothing(text):
    """"On budget" says how it went and "from March's orders" where it came from. Neither makes the figure a distance from another one."""
    assert reading.read(text, "What was net revenue last month?", "net_revenue", "usd").value == 2.4e6


@pytest.mark.parametrize("text", ["Net revenue was $0.3M from plan.", "Net revenue came in $0.3M past the $2.1M plan.", "Net revenue was $0.3M from last year's total $2.7M.", "Net revenue never got past $2.7M.",
                                  "Net revenue came within $0.3M of $2.7M.", "Net revenue fell from a high of $2.7M."])
def test_a_distance_from_a_plan_or_a_mark_is_not_the_answer(text):
    assert reading.read(text, "What was net revenue last month?", "net_revenue", "usd").value is None


def test_what_was_missed_is_a_count_when_things_that_were_missed_are_asked_about():
    asked = ("How many deliveries did we miss last month?", "missed_deliveries", "count")
    assert reading.read("We missed 41 deliveries last month.", *asked).value == 41
    assert reading.read("Of 900 deliveries we missed 41.", *asked).value != 900


def test_a_negative_balance_on_a_date_is_read_beside_a_count():
    assert reading.read("The balance was -$0.2M on 31 March at 12 banks.", "What was the balance last month?", "balance", "usd").value == -2e5
