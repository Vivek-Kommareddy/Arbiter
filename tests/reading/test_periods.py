"""core/periods.py: which days a date condition keeps, checked against a day-by-day evaluation that does not use the reader.

The generator builds each condition from pieces that carry their own Python meaning, and renders them as Databricks SQL."""
import random
from calendar import monthrange
from datetime import date, datetime, timedelta

import pytest

from core import periods
from core.platform import Interval
from tests.reading import DEEP

FROM, TO = date(2023, 1, 1), date(2028, 1, 1)
DAYS = [FROM + timedelta(days=i) for i in range((TO - FROM).days)]


def _months(d, n):
    y, m = divmod(d.year * 12 + d.month - 1 + n, 12)
    return date(y, m + 1, min(d.day, monthrange(y, m + 1)[1]))


def _start(d, unit):
    return {"DAY": d, "WEEK": d - timedelta(days=d.weekday()), "MONTH": d.replace(day=1), "QUARTER": date(d.year, (d.month - 1) // 3 * 3 + 1, 1), "YEAR": date(d.year, 1, 1)}[unit]


UNITS = ["WEEK", "MONTH", "QUARTER", "YEAR"]
SPAN = {"MONTH": 1, "QUARTER": 3, "YEAR": 12}


def fixed(rng, today, moments):
    """(SQL, the date it stands for): a date that does not depend on the row."""
    d = DAYS[rng.randrange(400, len(DAYS) - 400)]
    n, unit = rng.randrange(1, 14), rng.choice(UNITS)
    s = d.isoformat()
    options = [(f"'{s}'", d), (f"DATE'{s}'", d), (f"DATE '{s}'", d), (f"to_date('{s}')", d), (f"CAST('{s}' AS DATE)", d), (f"'{s}'::date", d), (f"make_date({d.year}, {d.month}, {d.day})", d), ("current_date()", today), ("current_date", today),
               (f"date_trunc('{unit}', current_date())", _start(today, unit)), (f"add_months(date_trunc('MONTH', current_date()), -{n})", _months(_start(today, "MONTH"), -n)), (f"date_sub(current_date(), {n})", today - timedelta(days=n)),
               (f"date_add(DATE'{s}', {n})", d + timedelta(days=n)), (f"DATE'{s}' - INTERVAL {n} DAYS", d - timedelta(days=n)), (f"DATE'{s}' + INTERVAL '{n}' MONTH", _months(d, n)), (f"current_date() - {n}", today - timedelta(days=n)),
               (f"last_day(DATE'{s}')", d.replace(day=monthrange(d.year, d.month)[1])), (f"last_day(add_months(current_date(), -{n}))", (lambda x: x.replace(day=monthrange(x.year, x.month)[1]))(_months(today, -n))),
               (f"trunc(DATE'{s}', 'MM')", _start(d, "MONTH")), (f"trunc(current_date(), 'Q')", _start(today, "QUARTER")), (f"dateadd(MONTH, -{n}, date_trunc('YEAR', current_date()))", _months(_start(today, "YEAR"), -n)),
               (f"date_trunc('QUARTER', current_date()) - INTERVAL {n} MONTHS", _months(_start(today, "QUARTER"), -n))]
    return rng.choice(options)


OPS = {"=": lambda a, b: a == b, "<>": lambda a, b: a != b, "<": lambda a, b: a < b, "<=": lambda a, b: a <= b, ">": lambda a, b: a > b, ">=": lambda a, b: a >= b}
TURNED = {"<": ">", "<=": ">=", ">": "<", ">=": "<=", "=": "=", "<>": "<>"}


def condition(rng, today, col):
    """(SQL, test of one day) for one date condition."""
    op = rng.choice(["<", "<=", ">", ">=", ">=", "<"])
    kind = rng.randrange(14)
    if kind < 4:
        sql, c = fixed(rng, today, False)
        if rng.random() < 0.2 and "current_date" not in sql.lower().split("(")[0]:
            return f"{sql} {TURNED[op]} {col}", lambda d: OPS[op](d, c)
        return f"{col} {op} {sql}", lambda d: OPS[op](d, c)
    if kind == 4:
        (a, x), (b, y) = fixed(rng, today, False), fixed(rng, today, False)
        no = rng.random() < 0.2
        return f"{col} {'NOT ' if no else ''}BETWEEN {a} AND {b}", lambda d: (x <= d <= y) != no
    if kind == 5:
        unit = rng.choice(UNITS)
        c = _start(DAYS[rng.randrange(400, len(DAYS) - 400)], unit)
        o = rng.choice(list(OPS))
        return f"date_trunc('{unit}', {col}) {o} DATE'{c}'", lambda d: OPS[o](_start(d, unit), c)
    if kind == 6:
        y, m = rng.randrange(2024, 2027), rng.randrange(1, 13)
        return rng.choice([f"year({col}) = {y} AND month({col}) = {m}", f"extract(YEAR FROM {col}) = {y} AND extract(MONTH FROM {col}) = {m}", f"month({col}) = {m} AND year({col}) = {y}"]), lambda d: (d.year, d.month) == (y, m)
    if kind == 7:
        y, q, o = rng.randrange(2024, 2027), rng.randrange(1, 5), rng.choice(["=", "<=", ">"])
        return f"year({col}) = {y} AND quarter({col}) {o} {q}", lambda d: d.year == y and OPS[o]((d.month + 2) // 3, q)
    if kind == 8:
        y, m = rng.randrange(2024, 2027), rng.randrange(1, 13)
        return rng.choice([f"date_format({col}, 'yyyy-MM') = '{y}-{m:02d}'", f"CAST({col} AS STRING) LIKE '{y}-{m:02d}%'", f"left(CAST({col} AS STRING), 7) = '{y}-{m:02d}'", f"substr({col}, 1, 7) = '{y}-{m:02d}'"]), lambda d: (d.year, d.month) == (y, m)
    if kind == 9:
        ds = [DAYS[rng.randrange(400, len(DAYS) - 400)] for _ in range(rng.randrange(1, 4))]
        no = rng.random() < 0.2
        return f"{col} {'NOT ' if no else ''}IN ({', '.join(repr(d.isoformat()) for d in ds)})", lambda d: (d in ds) != no
    if kind == 10:
        n, o = rng.randrange(1, 60), rng.choice(["<", "<="])
        return f"datediff(current_date(), {col}) {o} {n}", lambda d: OPS[o]((today - d).days, n)
    if kind == 11:
        ms, y = sorted(rng.sample(range(1, 13), 3)), rng.randrange(2024, 2027)
        return f"month({col}) IN ({', '.join(map(str, ms))}) AND year({col}) = {y}", lambda d: d.month in ms and d.year == y
    if kind == 12:
        n = rng.randrange(1, 13)
        return f"add_months({col}, {n}) >= DATE'2026-02-28'", lambda d: _months(d, n) >= date(2026, 2, 28)
    y = rng.randrange(2024, 2027)
    return f"year({col}) {op} {y}", lambda d: OPS[op](d.year, y)


def predicate(rng, today, col, depth=0):
    r = rng.random()
    if depth < 2 and r < 0.45:
        (a, f), (b, g) = predicate(rng, today, col, depth + 1), predicate(rng, today, col, depth + 1)
        if r < 0.32:
            return f"({a}) AND ({b})", lambda d: f(d) and g(d)
        return f"({a}) OR ({b})", lambda d: f(d) or g(d)
    if depth < 2 and r < 0.5:
        a, f = predicate(rng, today, col, depth + 1)
        return f"NOT ({a})", lambda d: not f(d)
    return condition(rng, today, col)


def kept(sets):
    """The days a set of moments keeps, in the range the brute force looks at."""
    out = set()
    for lo, hi in sets:
        i = max(0, (periods.day_of(lo) - FROM).days)
        while i < len(DAYS) and periods.moment(DAYS[i]) < hi:
            out.add(DAYS[i])
            i += 1
    return out


def test_date_conditions_keep_exactly_the_days_a_day_by_day_check_keeps():
    """Distinct conditions, nested up to three levels, on a day column. Refusals are counted and capped."""
    from core import sqlshape
    rng, seen, refused, wrong = random.Random(31), set(), [], []
    while len(seen) < (6_000 if DEEP else 400):
        today = DAYS[rng.randrange(600, len(DAYS) - 300)]
        sql, f = predicate(rng, today, "order_date")
        if sql in seen:
            continue
        seen.add(sql)
        sets = sqlshape.moments([sql], periods.clock(f"{today}T10:00:00Z", "UTC", 1))
        if len(sets) != 1:
            refused.append(sql)
        elif kept(sets[0]) != {d for d in DAYS if f(d)}:
            wrong.append((today, sql))
    assert not wrong, (len(wrong), wrong[:4])
    print(f"{len(seen)} distinct conditions, {len(refused)} refused")
    assert len(refused) <= 0.02 * len(seen), (len(refused), refused[:6])


STAMPS = [timedelta(0), timedelta(microseconds=1), timedelta(hours=9, minutes=30), timedelta(hours=23, minutes=59, seconds=58)]


def test_conditions_on_a_moment_column_are_right_in_one_of_the_two_readings():
    """`order_ts <= '2026-11-30'` keeps the 30th when the column holds days and loses all but its first instant when it
    holds moments. Both readings are given; the moment one is checked four times a day."""
    from core import sqlshape
    rng, seen, two = random.Random(32), set(), 0
    while len(seen) < (2_000 if DEEP else 150):
        a, b = (DAYS[rng.randrange(400, len(DAYS) - 400)] for _ in range(2))
        at = rng.choice([timedelta(0), timedelta(hours=12), timedelta(hours=6, minutes=5, seconds=7)])
        x, y = (datetime(d.year, d.month, d.day) + (at if rng.random() < 0.5 else timedelta(0)) for d in (a, b))
        text = lambda v: f"'{v.date()}'" if v.time() == datetime.min.time() and rng.random() < 0.5 else f"TIMESTAMP'{v}'" if rng.random() < 0.5 else f"'{v}'"  # noqa: E731
        o, p = rng.choice([">=", ">"]), rng.choice(["<", "<="])
        sql, f = rng.choice([(f"order_ts {o} {text(x)} AND order_ts {p} {text(y)}", lambda t: OPS[o](t, x) and OPS[p](t, y)), (f"order_ts BETWEEN {text(x)} AND {text(y)}", lambda t: x <= t <= y), (f"order_ts {o} {text(x)}", lambda t: OPS[o](t, x)),
                             (f"date(order_ts) = '{a}'", lambda t: t.date() == a), (f"to_date(order_ts) <= '{a}'", lambda t: t.date() <= a)])
        if sql in seen:
            continue
        seen.add(sql)
        sets = sqlshape.moments([sql], periods.clock("2026-12-15T10:00:00Z"))
        assert 1 <= len(sets) <= 2, sql
        two += len(sets) == 2
        for d in (x.date(), y.date(), a, a + timedelta(days=1), a - timedelta(days=1), b + timedelta(days=1)):
            for s in STAMPS:
                t = datetime(d.year, d.month, d.day) + s
                assert any(lo <= periods.moment(t) < hi for lo, hi in sets[-1]) == f(t), (sql, t)
    assert two, "some of them must have two readings"


@pytest.mark.parametrize("token,want", [("last_month", ("2026-11-01", "2026-12-01")), ("last_quarter", ("2026-07-01", "2026-10-01")), ("ytd", ("2026-01-01", "2026-12-16")), ("last_year", ("2025-01-01", "2026-01-01")), ("this_week", ("2026-12-14", "2026-12-21")),
                                        ("yesterday", ("2026-12-14", "2026-12-15")), ("2026-Q3", ("2026-07-01", "2026-10-01")), ("2024-02", ("2024-02-01", "2024-03-01")), ("last_30_days", None), ("Dana Whitfield", None), (None, None)])
def test_a_window_name_as_dates(token, want):
    got = periods.window(token, "2026-12-15T10:00:00Z", 1)
    assert got == (Interval(*map(date.fromisoformat, want)) if want else None)


def test_a_fiscal_year_changes_the_quarters_and_a_name_that_fits_both_is_refused():
    at = "2026-12-15T10:00:00Z"
    assert periods.window("last_fiscal_quarter", at, 2) == Interval(date(2026, 8, 1), date(2026, 11, 1)) and periods.window("last_fiscal_year", at, 7) == Interval(date(2025, 7, 1), date(2026, 7, 1))
    assert periods.window("last_quarter", at, 2) is None and periods.window("last_quarter", at, 4) == Interval(date(2026, 7, 1), date(2026, 10, 1)), "quarters from April are calendar quarters"
    assert periods.window("last_year", at, 4) is None and periods.window("last_month", at, 4) is not None and periods.window("FY2026", at, 4) is None and periods.window("last_fiscal_year", at) is None


def test_the_session_time_zone_decides_what_today_is():
    assert periods.window("yesterday", "2026-12-15T01:00:00Z", 1, "America/New_York").start == date(2026, 12, 13)
    assert periods.interval_of(["order_date >= date_trunc('MONTH', current_date())", "order_date < '2027-01-01'"], "2026-12-01T02:00:00Z", "America/New_York") == Interval(date(2026, 11, 1), date(2027, 1, 1))


def test_what_is_not_one_period_has_none():
    of = lambda *p: periods.interval_of(list(p), "2026-12-15T10:00:00Z", "UTC", 1)  # noqa: E731
    assert of("order_date >= '2026-11-01'", "order_date < '2026-12-01'") == Interval(date(2026, 11, 1), date(2026, 12, 1))
    assert of() is None and of("order_date >= '2026-11-01'") is None and of("region = 'west'") is None and of("order_date >= :start") is None and of("not sql (") is None
    assert of("birth_date >= '1960-01-01'", "birth_date < '1970-01-01'") is None and of("order_date >= '2026-11-01'", "ship_date < '2026-12-01'") is None
