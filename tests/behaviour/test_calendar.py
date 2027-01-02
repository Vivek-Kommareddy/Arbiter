"""core/periods.py by hand: names of periods on one day, what a column name says, and every comparison tried on single days."""
import itertools
import random
from datetime import date, datetime, timedelta

import pytest

from core import periods as P
from core.platform import Interval

AT = "2026-11-02T09:00:00Z"            # a Monday
CK = P.clock(AT)
D = date


def iv(a, b):
    return Interval(D.fromisoformat(a), D.fromisoformat(b))


# ---- sets of moments -----------------------------------------------------------------------------------------------
def some(rng, n=12):
    cuts = sorted(rng.sample(range(1, n), rng.choice([0, 2, 4, 6])))
    return tuple((a * P.DAY, b * P.DAY) for a, b in zip(cuts[::2], cuts[1::2]))


def holds(s, m):
    return any(a <= m < b for a, b in s)


def test_sets_of_moments():
    rng = random.Random(6)
    for _ in range(300):
        a, b = some(rng), some(rng)
        for m in [k * P.DAY + x for k in range(13) for x in (0, 5)]:
            assert holds(P.union(a, b), m) is (holds(a, m) or holds(b, m)) and holds(P.common(a, b), m) is (holds(a, m) and holds(b, m)) and holds(P.outside(a), m) is not holds(a, m)
        for s in (P.union(a, b), P.common(a, b), P.outside(a)):
            assert all(x < y for x, y in s) and all(x[1] < y[0] for x, y in zip(s, s[1:])) or s == P.common(a, b), "sorted and apart"
        assert P.outside(P.outside(a)) == a and P.common(a, P.ALL) == a and P.union(a, ()) == a and P.common(a, ()) == ()
    assert P.outside(()) == P.ALL and P.outside(P.ALL) == () and P.union(((1, 2), (3, 3)), ((2, 3),)) == ((1, 3),)


def test_a_set_as_one_period():
    day, x = P.moment(D(2026, 11, 2)), P.of(iv("2026-11-02", "2026-11-05"))
    assert x == ((day, day + 3 * P.DAY),) and P.as_interval(x) == iv("2026-11-02", "2026-11-05") and P.of(iv("2026-11-02", "2026-11-02")) == ()
    for bad in ((), x + ((day + 9 * P.DAY, day + 10 * P.DAY),), ((P.LO, day),), ((day, P.HI),), ((day + 1, day + P.DAY),), ((day, day + 1),)):
        assert P.as_interval(bad) is None
    assert P.as_interval(((P.DAY, P.HI - P.DAY),)) == iv("1970-01-02", "2099-12-31")
    assert [P.moment(d) for d in (D(1960, 1, 1), D(1970, 1, 1), D(1970, 1, 2), datetime(1970, 1, 1, 0, 0, 2, 5), D(2150, 1, 1))] == [0, 0, P.DAY, 2_000_005, P.HI] and P.day_of(day + 7) == D(2026, 11, 2)


# ---- steps -----------------------------------------------------------------------------------------------------------
def test_steps_and_starts():
    assert [P.month_add(D(2026, 1, 31), n) for n in (1, 13, -1, -11, 0, 3)] == [D(2026, 2, 28), D(2027, 2, 28), D(2025, 12, 31), D(2025, 2, 28), D(2026, 1, 31), D(2026, 4, 30)] and P.month_add(D(2024, 1, 30), 1) == D(2024, 2, 29)
    assert P.month_add(D(9999, 11, 1), 1) == D(9999, 12, 1) and P.month_add(D(1, 2, 1), -1) == D(1, 1, 1)
    for d, n in ((D(9999, 12, 1), 1), (D(1, 1, 1), -1)):
        with pytest.raises(P.CannotTell) as e:
            P.month_add(d, n)
        assert e.value.reason == "date_out_of_range"
    d = D(2026, 8, 20)
    assert [P.floor(d, u) for u in ("day", "week", "month", "quarter", "half", "year")] == [d, D(2026, 8, 17), D(2026, 8, 1), D(2026, 7, 1), D(2026, 7, 1), D(2026, 1, 1)] and [P.floor(d, u, 2) for u in ("month", "quarter", "half", "year")] == [D(2026, 8, 1), D(2026, 8, 1), D(2026, 8, 1), D(2026, 2, 1)] and P.floor(D(2026, 1, 5), "year", 10) == D(2025, 10, 1)
    assert [P.step(d, u, n) for u, n in (("day", 3), ("week", -2), ("month", 2), ("quarter", -1), ("half", 1), ("year", -1))] == [D(2026, 8, 23), D(2026, 8, 6), D(2026, 10, 20), D(2026, 5, 20), D(2027, 2, 20), D(2025, 8, 20)]


# ---- names -----------------------------------------------------------------------------------------------------------
NAMES = {"today": ("2026-11-02", "2026-11-03"), "yesterday": ("2026-11-01", "2026-11-02"), "tomorrow": ("2026-11-03", "2026-11-04"), "this_week": ("2026-11-02", "2026-11-09"), "last_week": ("2026-10-26", "2026-11-02"), "next week": ("2026-11-09", "2026-11-16"), "Last-Month": ("2026-10-01", "2026-11-01"),
         "previous_month": ("2026-10-01", "2026-11-01"), "prior month": ("2026-10-01", "2026-11-01"), "current/month": ("2026-11-01", "2026-12-01"), "next_month": ("2026-12-01", "2027-01-01"), "this_quarter": ("2026-10-01", "2027-01-01"), "last_quarter": ("2026-07-01", "2026-10-01"), "last_half": ("2026-01-01", "2026-07-01"),
         "this_year": ("2026-01-01", "2027-01-01"), "last_year": ("2025-01-01", "2026-01-01"), "last_day": ("2026-11-01", "2026-11-02"), "ytd": ("2026-01-01", "2026-11-03"), "qtd": ("2026-10-01", "2026-11-03"), "mtd": ("2026-11-01", "2026-11-03"), "wtd": ("2026-11-02", "2026-11-03"), "year_to_date": ("2026-01-01", "2026-11-03"), "month to date": ("2026-11-01", "2026-11-03"),
         "2026": ("2026-01-01", "2027-01-01"), "2026-11": ("2026-11-01", "2026-12-01"), "202602": ("2026-02-01", "2026-03-01"), "2026_12": ("2026-12-01", "2027-01-01"), "2026-02-28": ("2026-02-28", "2026-03-01"), "2026q3": ("2026-07-01", "2026-10-01"), "2026-Q4": ("2026-10-01", "2027-01-01"), "q1 2025": ("2025-01-01", "2025-04-01"), "h2 2026": ("2026-07-01", "2027-01-01"), "2026h1": ("2026-01-01", "2026-07-01"), " 1999 ": ("1999-01-01", "2000-01-01")}


@pytest.mark.parametrize("name", NAMES)
def test_the_dates_of_a_name(name):
    assert P.window(name, AT) == iv(*NAMES[name]) and P.named(name)
    assert P.window(name, AT, fiscal=1) == iv(*NAMES[name])


@pytest.mark.parametrize("name, is_name", [("last_30_days", True), ("trailing_12_months", True), ("rolling_7_day", True), ("fy2026", True), ("fy_2026q1", True), ("fiscal_ytd", True), ("last_fiscal_quarter", True), ("2026-13", False), ("2026-02-31", True), ("2026q5", False), ("1899", False), ("lately", False), ("", False), (None, False), ("last_year_sales", False), ("last_1000_days", False), ("h3 2026", False), ("last_decade", False)])
def test_names_without_dates(name, is_name):
    assert P.window(name, AT) is None and P.named(name) is is_name


def test_a_fiscal_year_that_starts_in_another_month():
    w = lambda name, first, at=AT: P.window(name, at, fiscal=first)  # noqa: E731
    assert w("this_fiscal_year", 2) == iv("2026-02-01", "2027-02-01") and w("last_fiscal_quarter", 2) == iv("2026-08-01", "2026-11-01") and w("fiscal_ytd", 2) == w("fytd", 2) == iv("2026-02-01", "2026-11-03") and w("fiscal_quarter_to_date", 2) == iv("2026-11-01", "2026-11-03") and w("last_fiscal_year", 10) == iv("2025-10-01", "2026-10-01")
    assert [w(n, 2) for n in ("last_quarter", "this_year", "ytd", "qtd", "last_half")] == [None] * 5 and w("last_month", 2) == iv("2026-10-01", "2026-11-01") and w("last_quarter", 4) == w("last_quarter", 10) == iv("2026-07-01", "2026-10-01") and w("last_year", 4) is None, "it says so when the two years agree"
    assert w("fy2026", 1) == iv("2026-01-01", "2027-01-01") and w("fy 2026 q2", 1) == iv("2026-04-01", "2026-07-01") and w("fy2026", 2) is None and P.window("this_fiscal_year", AT) is None and w("2026q1", 2) == iv("2026-01-01", "2026-04-01")


def test_the_day_depends_on_where_the_clock_hangs():
    late = "2026-11-02T23:30:00Z"
    assert P.window("today", late).start == D(2026, 11, 2) and P.window("today", late, tz="Asia/Tokyo").start == D(2026, 11, 3) and P.window("today", "2026-11-02T03:00:00Z", tz="America/New_York").start == D(2026, 11, 1) and P.window("today", late, tz="").start == D(2026, 11, 2)
    assert P.window("today", None) is None and P.window("2026", None) == iv("2026-01-01", "2027-01-01") and P.clock("nonsense", fiscal=3) == P.Clock(None, 3) and P.clock(AT, "No/Where").now is None and P.clock(AT, fiscal=3) == P.Clock(datetime(2026, 11, 2, 9), 3)
    with pytest.raises(P.CannotTell) as e:
        P.Clock().today  # noqa: B018
    assert e.value.reason == "no_clock"


# ---- what a column is ----------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("name, role, event, dates_shown", [
    ("order_date", "date", ("order",), True), ("orderDate", "date", ("order",), True), ("order_ts", "ts", ("order",), True), ("created_at", "ts", ("created",), True), ("order_dt_sk", "date", ("order",), True), ("order_year", "year", ("order",), True), ("fiscal_month", "month", (), True), ("month_start", "month", (), True), ("month_id", "month", (), True),
    ("end_date", "date", ("end",), True), ("year_month", "month", (), True), ("yyyymm", "month", (), True), ("reporting_period", "period", (), True), ("week", "week", (), True), ("qtr", "quarter", (), True), ("date_range", "date", ("range",), False), ("time_range", "period", ("range",), False), ("visit_date", "date", ("visit",), False), ("hired_at", "ts", ("hired",), False),
    ("birth_date", None, ("birth",), False), ("dob", None, ("dob",), False), ("date_of_death", None, ("of", "death"), False), ("is_month", None, ("is",), False), ("num_days", None, ("num", "days"), False) , ("day_of_week", None, ("of",), False), ("region", None, ("region",), False), ("months_ago", None, ("months", "ago"), False), ("date_flag", None, ("flag",), False), ("month_offset", None, ("offset",), False), ("date_shipped", "date", ("shipped",), True), ("", None, (), True), ("id", None, (), True), ("sale_day_key", "date", ("sale",), True)])
def test_what_a_column_name_says(name, role, event, dates_shown):
    assert (P.role(name), P.event(name) if name != "num_days" else event, P.shown(name)) == (role, event, dates_shown)


def test_which_columns_may_be_about_time():
    for name in ("is_last_month", "months_ago", "reporting_cycle", "ytd_flag", "rel_offset", "season", "orderDate", "fytd", "is_fqtd"):
        assert P.timely(name), name
    for name in ("region", "amount", "birth_month", "status", "", None):
        assert not P.timely(name), name
    assert all(P.timely("bucket_name", [v]) for v in ("2026-11", "FY26", "q3", "last month", "Nov", "ytd", "fytd", "FQTD", "LM", 2026, "week 7")) and not any(P.timely("label", [v]) for v in ("west", "gold", 7, None, True, "q", "bronze")) and P.timely("label", ["west", "2026"]) and not P.timely("birth_year", ["2026"])
    assert P.shown("visit_date", "visit_ts") and not P.shown("visit_date", "order_ts") and not P.shown("visit_date", None) and not P.shown("visit_date", "")
    assert [P.personal(x) for x in ("birthday", "customer_dob", "bdate", "deceased_on", "order_date", "broth")] == [True, True, True, True, False, False] and [P.fiscal_name(x) for x in ("fiscal_year", "fy", "fisc_qtr", "year")] == [True, True, True, False]
    assert P.family("t", "order_year") == P.family("t", "order_month") == P.family("t", "order_quarter_id") == ("t", "parts", "order") != P.family("t", "ship_year") and P.family("t", "order_date") == ("t", "column", "order_date") == P.family("t", "Order_Date") != P.family("u", "order_date")


# ---- expressions, one day at a time --------------------------------------------------------------------------------------------
COL = ("col", "t", "order_date")
LIT = lambda v: ("lit", v)  # noqa: E731


def fn(name, *args):
    return ("fn", name, *args)


X = D(2026, 8, 20)             # a Thursday
VALUES = [(fn("year", COL), 2026), (fn("month", COL), 8), (fn("quarter", COL), 3), (fn("day", COL), 20), (fn("dayofweek", COL), 5), (fn("weekofyear", COL), 34), (fn("dayofyear", COL), 232), (fn("last_day", COL), D(2026, 8, 31)), (fn("to_date", COL), X), (fn("trunc", "month", COL), D(2026, 8, 1)), (fn("trunc", "week", COL), D(2026, 8, 17)),
          (fn("add", "month", LIT(-2), COL), D(2026, 6, 20)), (fn("add", "day", LIT(3), LIT("2026-02-27")), D(2026, 3, 2)), (fn("add", "day", LIT(1), LIT("2026-02-27 10:30")), datetime(2026, 2, 28, 10, 30)), (fn("to_ts", COL), datetime(2026, 8, 20)), (fn("to_ts", LIT("2026-02-27 10:30")), datetime(2026, 2, 27, 10, 30)), (fn("fmt", "%Y-%m", COL), "2026-08"), (fn("fmt", "%-m/%-d/%Y", COL), "8/20/2026"), (fn("fmt", "%d %b %B %m", COL), "20 Aug August 08"),
          (fn("+", fn("*", fn("year", COL), LIT(100)), fn("month", COL)), 202608), (fn("-", fn("year", COL), LIT(1)), 2025), (fn("neg", LIT(4)), -4), (fn("+", COL, LIT(3)), D(2026, 8, 23)), (fn("-", COL, LIT(20)), D(2026, 7, 31)), (fn("make_date", fn("year", COL), LIT(1), LIT(5)), D(2026, 1, 5)), (fn("days_between", LIT("2026-08-25"), COL), 5), (("today",), D(2026, 11, 2)), (("now",), datetime(2026, 11, 2, 9)), (COL, X), (LIT(None), None),
          (fn("dayofweek", LIT("2026-08-23")), 1), (fn("dayofweek", LIT("2026-08-22")), 7), (fn("quarter", LIT("2026-03-31")), 1), (fn("quarter", LIT("2026-04-01")), 2)]


@pytest.mark.parametrize("e, want", VALUES, ids=lambda x: str(x)[:50])
def test_the_value_of_an_expression_on_one_day(e, want):
    got = P.value(e, X, CK)
    assert got == want and type(got) is type(want)


@pytest.mark.parametrize("e, why", [(fn("add", "month", LIT("2"), COL), "not_a_date"), (fn("add", "month", LIT(True), COL), "not_a_date"), (fn("add", "day", LIT(1), LIT("soon")), "not_a_date"), (fn("to_ts", LIT(7)), "not_a_date"), (fn("year", LIT("soon")), "not_a_date"), (fn("+", LIT("a"), LIT(1)), "unknown_function"), (fn("+", LIT(True), LIT(1)), "unknown_function"), (fn("*", COL, LIT(2)), "unknown_function"),
                                    (fn("-", COL, LIT(1.5)), "unknown_function"), (fn("-", fn("to_ts", COL), LIT(1)), "unknown_function"), (fn("sin", LIT(1)), "unknown_function"), (("unk", "odd"), "odd"), (("zzz",), "unknown_function"), (fn("neg", COL), "unknown_function")])
def test_an_expression_that_has_no_value(e, why):
    with pytest.raises(P.CannotTell) as x:
        P.value(e, X, CK)
    assert x.value.reason == why


def test_text_that_is_a_date():
    assert P.when("2026") == D(2026, 1, 1) and P.when("2026-11") == D(2026, 11, 1) and P.when(" 2026-1-5 ") == D(2026, 1, 5) and P.when("2026-11-05 07:08") == datetime(2026, 11, 5, 7, 8) and P.when("2026-11-05T07:08:09.25") == datetime(2026, 11, 5, 7, 8, 9, 250000) and P.when("2026-11-05 07:08:09.1234567") == datetime(2026, 11, 5, 7, 8, 9, 123456)
    assert [P.when(x) for x in ("2026-13", "2026-02-30", "26-01-01", "soon", "", "2026-11-05 25:00", "2026-11-05 x")] == [None] * 7
    assert [P.unit_name(x) for x in ("DAYS", "yy", "YYYY", "mon", "MM", "q", "qtr", "dd", "wk", "weeks", "Year")] == ["day", "year", "year", "month", "month", "quarter", "quarter", "day", "week", "week", "year"]
    for bad in ("hour", "", None, "s"):
        with pytest.raises(P.CannotTell):
            P.unit_name(bad)


# ---- one comparison --------------------------------------------------------------------------------------------------------------
OPS = {"=": lambda a, b: a == b, "<>": lambda a, b: a != b, "<": lambda a, b: a < b, "<=": lambda a, b: a <= b, ">": lambda a, b: a > b, ">=": lambda a, b: a >= b}
TURN = {"<": ">", "<=": ">=", ">": "<", ">=": "<=", "=": "=", "<>": "<>"}
DAYS = [D(2024, 12, 29) + timedelta(days=k) for k in range(800)] + [D(1970, 1, 1), D(2099, 12, 31)]


def kept(s, d):
    return holds(s, P.moment(d))


SIDES = [(COL, "2026-02-28", lambda d: d, D(2026, 2, 28)), (fn("year", COL), 2026, lambda d: d.year, 2026), (fn("month", COL), 2, lambda d: d.month, 2), (fn("trunc", "quarter", COL), D(2026, 4, 1), lambda d: D(d.year, (d.month - 1) // 3 * 3 + 1, 1), D(2026, 4, 1)), (fn("day", COL), 15, lambda d: d.day, 15), (fn("add", "day", LIT(7), COL), "2026-02-28", lambda d: d + timedelta(7), D(2026, 2, 28)),
         (fn("last_day", COL), "2026-02-28", lambda d: (d.replace(day=28) + timedelta(4)).replace(day=1) - timedelta(1), D(2026, 2, 28)), (fn("fmt", "%Y-%m", COL), "2026-02", lambda d: d.isoformat()[:7], "2026-02"), (fn("fmt", "%m/%Y", COL), "02/2026", lambda d: f"{d:%m/%Y}", "02/2026"), (fn("-", fn("*", fn("year", COL), LIT(12)), fn("neg", fn("month", COL))), 24314, lambda d: d.year * 12 + d.month, 24314),
         (fn("year", COL), "2026", lambda d: d.year, 2026), (fn("dayofweek", COL), 2, lambda d: d.isoweekday() % 7 + 1, 2), (fn("days_between", ("today",), COL), 30, lambda d: (D(2026, 11, 2) - d).days, 30), (fn("trunc", "week", COL), "2026-02-28", lambda d: d - timedelta(d.weekday()), D(2026, 2, 28))]


@pytest.mark.parametrize("side", range(len(SIDES)))
def test_a_comparison_is_true_on_the_days_on_which_it_is_true(side):
    e, c, by_hand, at = SIDES[side]
    for op in OPS:
        a = P.atom(op, e, LIT(c), P.clock(AT))
        assert a.days == P.atom(TURN[op], LIT(c), e, P.clock(AT)).days and a.family == ("t", "column", "order_date") and a.kind == "date"
        for d in DAYS:
            assert kept(a.days, d) is OPS[op](by_hand(d), at), (op, d)


def test_a_column_of_moments():
    ts, noon = ("col", "t", "created_at"), datetime(2026, 2, 28, 12)
    for op in OPS:
        for c, at in (("2026-02-28 12:00:00", noon), (D(2026, 2, 28), datetime(2026, 2, 28)), ("2026-02-28", datetime(2026, 2, 28))):
            a = P.atom(op, ts, LIT(c), CK)
            assert a.kind == "either"
            for m in (at, at + timedelta(microseconds=1), at - timedelta(microseconds=1), at + timedelta(days=3), at - timedelta(days=3)):
                assert kept(a.moments, m) is OPS[op](m, at), (op, c, m)
    day = P.atom("<=", ts, LIT("2026-02-28"), CK)
    assert kept(day.days, D(2026, 2, 28)) and len(P.readings(day)) == 2 and len(P.readings(P.atom("<", ts, LIT("2026-02-28"), CK))) == 1 and len(P.readings(P.atom("<=", COL, LIT("2026-02-28"), CK))) == 1
    full = P.readings(P.atom("<=", ts, LIT("2026-02-28 23:59:59"), CK))
    assert full == (P.atom("<=", COL, LIT("2026-02-28"), CK).days,), "up to the last second is the whole day"
    assert len(P.readings(P.atom("<=", ts, LIT("2026-02-28 23:59:58"), CK))) == 2
    floored = P.atom("=", fn("year", ts), LIT(2026), CK)
    assert floored.moments == floored.days and P.atom("=", fn("add", "day", LIT(1), ts), LIT("2026-02-28"), CK).moments is None
    with pytest.raises(P.CannotTell) as e:
        P.readings(P.atom(">=", fn("add", "day", LIT(1), ts), LIT("2026-02-28"), CK))
    assert e.value.reason == "date_or_timestamp"


def label(name, op, c, ck=CK):
    return P.atom(op, ("col", "t", name), LIT(c), ck)


@pytest.mark.parametrize("name, c, a, b", [("order_year", 2026, "2026-01-01", "2027-01-01"), ("order_year", "FY2026", None, None), ("reporting_period", "2026", "2026-01-01", "2027-01-01"), ("order_month", "2026-11", "2026-11-01", "2026-12-01"), ("order_month", 202611, "2026-11-01", "2026-12-01"), ("order_month", "2026/11", "2026-11-01", "2026-12-01"), ("order_month", "2026-11-01", "2026-11-01", "2026-12-01"), ("order_month", "2026-11-01 00:00:00", "2026-11-01", "2026-12-01"),
                                          ("order_month", D(2026, 11, 1), "2026-11-01", "2026-12-01"), ("order_month", "Nov-2026", "2026-11-01", "2026-12-01"), ("order_month", "november 2026", "2026-11-01", "2026-12-01"), ("order_month", "2026 nov", "2026-11-01", "2026-12-01"), ("order_month", "Nov '2026", "2026-11-01", "2026-12-01"), ("order_month", "last month", "2026-10-01", "2026-11-01"), ("order_quarter", "2026Q3", "2026-07-01", "2026-10-01"), ("order_quarter", "2026-q3", "2026-07-01", "2026-10-01"),
                                          ("order_quarter", "Q3 2026", "2026-07-01", "2026-10-01"), ("reporting_period", "ytd", "2026-01-01", "2026-11-03"), ("order_week", "2026-11-02", "2026-11-02", "2026-11-09"), ("reporting_period", "2026-11", "2026-11-01", "2026-12-01"), ("order_dt", 20261101, "2026-11-01", "2026-11-02"), ("order_date", "20261130", "2026-11-30", "2026-12-01"), ("fiscal_year", 2026, None, None), ("order_quarter", "2026-11-01", None, None), ("order_week", "2026-11-03", None, None), ("reporting_period", "2026-11-01", None, None),
                                          ("order_month", "13", None, None), ("order_month", "sometime", None, None), ("order_quarter", 5, None, None), ("order_month", 2026, None, None), ("order_week", 7, None, None), ("order_date", "soon", None, None), ("order_month", "xyz 2026", None, None)])
def test_a_label_of_a_period(name, c, a, b):
    if a is None:
        with pytest.raises(P.CannotTell):
            label(name, "=", c)
        return
    assert P.as_interval(label(name, "=", c).days) == iv(a, b) and label(name, "<>", c).days == P.outside(label(name, "=", c).days)
    if not isinstance(c, str) or c[0].isdigit() and c != "2026 nov":
        assert label(name, ">=", c).days == ((P.moment(D.fromisoformat(a)), P.HI),) and label(name, "<", c).days == ((P.LO, P.moment(D.fromisoformat(a))),) and label(name, "<=", c).days == ((P.LO, P.moment(D.fromisoformat(b))),)


def test_labels_without_a_year():
    for name, c, test in (("order_month", 11, lambda d: d.month == 11), ("order_month", "nov", lambda d: d.month == 11), ("order_month", "May", lambda d: d.month == 5), ("order_month", "december", lambda d: d.month == 12), ("order_month", 1, lambda d: d.month == 1), ("order_quarter", "Q3", lambda d: d.month in (7, 8, 9)), ("order_quarter", 1, lambda d: d.month < 4), ("order_quarter", "4", lambda d: d.month > 9)):
        assert all(kept(label(name, "=", c).days, d) is test(d) for d in DAYS), (name, c)
    assert all(kept(label("order_month", "<=", 2).days, d) is (d.month <= 2) for d in DAYS) and all(kept(label("order_quarter", ">", 2).days, d) is (d.month > 6) for d in DAYS)
    for name, op, c in (("order_month", "<", "nov"), ("order_month", ">", "nov 2026"), ("order_quarter", ">=", "q3"), ("order_quarter", "<", "q3 2026"), ("order_month", "<", "last month")):
        with pytest.raises(P.CannotTell) as e:
            label(name, op, c)
        assert e.value.reason == "unknown_period"
    assert P.as_interval(label("fiscal_year", "=", 2026, P.clock(AT, fiscal=1)).days) == P.as_interval(label("order_year", "=", "FY 2026", P.clock(AT, fiscal=1)).days) == iv("2026-01-01", "2027-01-01")
    for name, c in (("fiscal_year", 2026), ("order_year", "fy2026")):
        with pytest.raises(P.CannotTell) as e:
            label(name, "=", c, P.clock(AT, fiscal=2))
        assert e.value.reason == "fiscal_calendar"


@pytest.mark.parametrize("a, b, why", [(COL, COL, None), (LIT(1), LIT(2), None), (("col", "t", "region"), LIT("west"), None), (("col", "t", "birth_date"), LIT("2026-01-01"), None), (fn("year", ("col", "t", "birth_date")), LIT(2026), None), (fn("lower", ("col", "t", "region")), LIT("west"), None), (COL, LIT(None), None), (COL, LIT(True), None), (("col", "t", "region"), ("unk", "odd"), None), (("col", "t", "amount"), LIT(20261101), None), (("col", "t", "created_at"), LIT(5), None),
                                       (fn("-", COL, ("col", "t", "ship_date")), LIT(3), "several_time_columns"), (fn("+", ("col", "t", "a"), ("col", "t", "b")), LIT(3), None), (COL, ("unk", "odd"), "odd"), (("col", "t", "region"), fn("add", "day", ("unk", "odd"), ("today",)), "odd"), (("col", "t", "updated_at"), LIT("2026-01-01"), "bookkeeping_date"), (("col", "t", "load_date"), LIT("2026-01-01"), "bookkeeping_date"), (fn("sin", COL), LIT(1), "unknown_function"), (fn("year", ("col", "t", "order_month")), LIT(2026), "unknown_function"),
                                       (("col", "t", "created_at"), LIT("soon"), "not_a_date"), (COL, LIT("soon"), "not_a_date"), (COL, fn("year", LIT("soon")), "not_a_date"), (fn("sin", ("col", "t", "region")), LIT(1), None), (fn("sin", ("col", "t", "created_at")), LIT(1), None), (("col", "t", "region"), fn("sin", LIT(1)), None)])
def test_what_is_no_condition_on_time_and_what_cannot_be_told(a, b, why):
    with pytest.raises((P.NotTime, P.CannotTell)) as e:
        P.atom("=", a, b, CK)
    assert getattr(e.value, "reason", None) == why
    if not P.columns(a) or not P.columns(b):
        assert P.unknown(a) or P.unknown(b) or why != "odd"


def test_a_column_nobody_named_a_date_beside_a_date():
    other = ("col", "t", "fulfilled")
    assert P.as_interval(P.atom("=", other, LIT("2026-11-05"), CK).days) == iv("2026-11-05", "2026-11-06") and P.as_interval(P.atom("=", fn("trunc", "month", other), LIT("2026-11-01"), CK).days) == iv("2026-11-01", "2026-12-01")
    for c in ("2026-11", "2026", 20261105):
        with pytest.raises(P.NotTime):
            P.atom("=", other, LIT(c), CK)
    assert P.atom("=", fn("upper", fn("trim", COL)), LIT("2026-11-05"), CK).days == P.atom("=", COL, LIT("2026-11-05"), CK).days


def test_a_statement_with_too_many_odd_conditions_is_given_up():
    ck = P.clock(AT)
    for k in range(12):
        P.atom("=", fn("day", COL), LIT(k + 1), ck)
    for _ in range(3):
        P.atom("=", fn("month", COL), LIT(3), ck), P.atom("<", fn("year", COL), LIT(2026), ck)
    with pytest.raises(P.CannotTell) as e:
        P.atom("=", fn("day", COL), LIT(20), ck)
    assert e.value.reason == "too_many_conditions" and P.clock(AT) == P.clock(AT)


def test_several_conditions():
    lo, hi, other, moments = P.atom(">=", COL, LIT("2026-11-01"), CK), P.atom("<", COL, LIT("2026-12-01"), CK), P.atom("=", ("col", "t", "ship_date"), LIT("2026-12-01"), CK), P.atom(">=", fn("add", "day", LIT(1), COL), LIT("2026-11-02"), CK)
    both = P.settle([lo, hi])
    assert P.as_interval(both.days) == P.as_interval(both.moments) == iv("2026-11-01", "2026-12-01") and both.family == lo.family and both.kind == "date"
    gap = P.either(P.negate(lo), P.negate(hi))
    assert gap.days == P.outside(both.days) == P.negate(both).days and gap.moments == P.negate(both).moments and gap.kind == "date"
    assert moments.moments is None and P.settle([lo, moments]).moments is None and P.either(lo, moments).moments is None and P.either(moments, lo).moments is None and P.negate(moments).moments is None and P.settle([lo, moments]).days == lo.days
    loose = P.atom(">=", ("col", "t", "created_at"), LIT("2026-11-01"), CK)
    assert P.settle([loose, loose]).kind == P.either(loose, loose).kind == P.negate(loose).kind == "either"
    for f in (lambda: P.settle([lo, other]), lambda: P.either(lo, other)):
        with pytest.raises(P.CannotTell) as e:
            f()
        assert e.value.reason == "several_time_columns"


def test_written_conditions():
    of = lambda *ps, **kw: P.interval_of(list(ps), AT, **kw)  # noqa: E731
    assert of("order_date >= '2026-11-01'", "order_date < '2026-12-01'") == iv("2026-11-01", "2026-12-01") and of("order_date >= '2026-11-01'") is None and of("order_date = current_date()") == iv("2026-11-02", "2026-11-03") and of("order_date = current_date()", tz="Pacific/Auckland") == iv("2026-11-02", "2026-11-03") and P.interval_of(["order_date = current_date()"], "2026-11-02T12:00:00Z", "Pacific/Auckland") == iv("2026-11-03", "2026-11-04")
    assert of("fiscal_year = 2026", fiscal=1) == iv("2026-01-01", "2027-01-01") and of("fiscal_year = 2026") is None


def test_both_ways_of_finding_the_days_agree():
    for e, c in itertools.product((fn("fmt", "%Y-%m-%d", COL), fn("fmt", "%Y%m%d", COL), fn("fmt", "%Y/%m", COL), fn("add", "week", LIT(-3), COL), fn("trunc", "year", fn("add", "month", LIT(5), COL))), ("2026-02-28", "20260228", "2026/02")):
        for op in OPS:
            try:
                want = [OPS[op](*P._alike(P.value(e, d, CK), c)) for d in DAYS]
            except P.CannotTell:
                continue
            assert [kept(P.atom(op, e, LIT(c), P.clock(AT)).days, d) for d in DAYS] == want, (e, op, c)


@pytest.mark.parametrize("whole, parts", [(("2026-07-01", "2026-10-01"), ["2026-07-01", "2026-08-01", "2026-09-01"]), (("2026-07-10", "2026-09-05"), ["2026-07-10", "2026-08-01", "2026-09-01"]), (("2026-06-01", "2026-06-20"), ["2026-06-01", "2026-06-08", "2026-06-15"]), (("2026-06-02", "2026-06-05"), ["2026-06-02", "2026-06-03", "2026-06-04"])])
def test_a_period_is_added_up_from_the_parts_a_person_would_take(whole, parts):
    """Months of anything longer than one, weeks of a month, days of a week."""
    from agents.reconciler.agent import _pieces
    got = _pieces(iv(*whole))
    assert [p.start.isoformat() for p in got] == parts and [p.end for p in got] == [p.start for p in got[1:]] + [iv(*whole).end]
