"""What the reader says of a statement, carried out by hand, gives the figure the statement gives when it is run.

Statements are put together by chance from parts. SQLite runs each one on a few invented rows with many empty values. The shape
the reader made of it is carried out here, row by row, by code that knows nothing of SQL text. Where the reader says it read
everything, the two figures must be the same, and a statement made of ordinary parts only must be read whole."""
import os
import random
import re
import sqlite3
import statistics
from collections import Counter
from datetime import date, timedelta

import pytest

from core import periods, sqlshape

TODAY = date(2026, 12, 15)
AT = f"{TODAY}T10:00:00Z"
COLUMNS = {"main.sales.orders": "order_id order_date customer_id amount cost quantity region status is_web", "main.sales.orders_old": "order_id order_date customer_id amount cost quantity region status is_web",
           "main.crm.customers": "customer_id tier country", "main.ref.calendar": "day fiscal_month"}
REGIONS, STATES = ["west", "east", "West", None], ["paid", "open", "void", None]


def invented(rng) -> dict:
    day = lambda: date(2026, 9, 20) + timedelta(days=rng.randrange(90))  # noqa: E731
    order = lambda n: [n, str(day()) if rng.random() > 0.05 else None, rng.choice([1, 2, 3, 4, 9, None]), rng.choice([None, 0.0, -20.0, 1.5, *(float(rng.randrange(1, 900)) for _ in range(6))]), float(rng.randrange(1, 90)),  # noqa: E731
                       rng.choice([1, 2, 5, None]), rng.choice(REGIONS), rng.choice(STATES), rng.choice([True, False, None])]
    return {"main.sales.orders": [order(n) for n in range(70)], "main.sales.orders_old": [order(100 + n) for n in range(25)],
            "main.crm.customers": [[1, "gold", "US"], [2, "basic", "DE"], [3, None, "US"], [4, "gold", None], [5, "gold", "FR"]],
            "main.ref.calendar": [[str(date(2026, 9, 1) + timedelta(days=n)), f"{(date(2026, 9, 1) + timedelta(days=n)):%Y-%m}"] for n in range(120)]}


def _a_day(text):
    return None if text is None else str(text)[:10]


class _Median:
    def __init__(self):
        self.seen = []

    def step(self, x):
        self.seen += [] if x is None else [x]

    def finalize(self):
        return statistics.median(self.seen) if self.seen else None


class _CountIf(_Median):
    def step(self, x):
        self.seen += [1] if x else []

    def finalize(self):
        return len(self.seen)


def database(rows: dict) -> sqlite3.Connection:
    db = sqlite3.connect(":memory:")
    db.execute("PRAGMA case_sensitive_like = ON")
    on_day = lambda f: lambda x: None if x is None else f(date.fromisoformat(str(x)[:10]))  # noqa: E731
    for name, n, f in (("to_date", 1, _a_day), ("year", 1, on_day(lambda d: d.year)), ("month", 1, on_day(lambda d: d.month)), ("quarter", 1, on_day(lambda d: (d.month + 2) // 3)),
                       ("date_trunc", 2, lambda u, x: on_day(lambda d: str(periods.floor(d, u.lower())))(x)), ("add_months", 2, lambda x, n: on_day(lambda d: str(periods.month_add(d, n)))(x)),
                       ("date_sub", 2, lambda x, n: on_day(lambda d: str(d - timedelta(days=n)))(x)), ("date_add", 2, lambda x, n: on_day(lambda d: str(d + timedelta(days=n)))(x)), ("current_date", 0, lambda: str(TODAY)),
                       ("date_format", 2, lambda x, f: on_day(lambda d: f"{d:%Y-%m}" if f == "yyyy-MM" else str(d))(x)), ("last_day", 1, on_day(lambda d: str(periods.step(periods.floor(d, "month"), "month", 1) - timedelta(days=1))))):
        db.create_function(name, n, f, deterministic=True)
    db.create_aggregate("median", 1, _Median)
    db.create_aggregate("count_if", 1, _CountIf)
    for t, cols in COLUMNS.items():
        db.execute(f"CREATE TABLE {t.replace('.', '_')} ({cols.replace(' ', ', ')})")
        db.executemany(f"INSERT INTO {t.replace('.', '_')} VALUES ({', '.join('?' * len(cols.split()))})", rows[t])
    return db


def for_sqlite(sql: str) -> str:
    for t in COLUMNS:
        sql = re.sub(rf"\b{re.escape(t)}\b", t.replace(".", "_"), sql)
    sql = re.sub(r"\bDATE\s*('[^']*')", r"\1", sql)
    sql = re.sub(r"CAST\(([^()]*(?:\([^()]*\))?) AS DATE\)", r"to_date(\1)", sql).replace("current_date()", "arbiter_today").replace("arbiter_today", f"'{TODAY}'")
    return re.sub(r" AS (?:DOUBLE|DECIMAL\(\d+, ?\d+\))\)", " AS REAL)", sql).replace(" / ", " * 1.0 / ").replace("<=>", "IS")


# ---- statements by chance ------------------------------------------------------------------------------
def a_condition(rng, o: str) -> str:
    r, s = rng.choice(["west", "east", "north"]), rng.choice(["paid", "open", "void"])
    return rng.choice([f"{o}region = '{r}'", f"{o}region <> '{r}'", f"{o}region IN ('{r}', 'east')", f"{o}region NOT IN ('{r}', 'north')", f"lower({o}region) = 'west'", f"upper({o}status) = 'PAID'", f"{o}status = '{s}'", f"{o}status != '{s}'", f"'{s}' = {o}status",
                       f"{o}amount > 100", f"{o}amount <= 300", f"100 < {o}amount", f"300 >= {o}amount", f"{o}amount <> 0", f"{o}region IS NULL", f"{o}region IS NOT NULL", f"{o}is_web", f"NOT {o}is_web", f"{o}is_web = true", f"{o}is_web = false", f"{o}region LIKE 'we%'", f"{o}region LIKE 'west'",
                       f"{o}quantity = 2", f"{o}quantity BETWEEN 2 AND 5", f"coalesce({o}quantity, 0) <> 0", f"coalesce({o}region, 'none') = 'west'", f"{o}customer_id IN (1, 2, 3)", "1 = 1"])


def a_period(rng, col: str) -> str:
    m = rng.choice([10, 11, 12])
    a, b = date(2026, m, 1), periods.month_add(date(2026, m, 1), rng.choice([1, 1, 2]))
    last = b - timedelta(days=1)
    return rng.choice([f"{col} >= '{a}' AND {col} < '{b}'", f"{col} BETWEEN DATE '{a}' AND DATE '{last}'", f"{col} > '{a - timedelta(days=1)}' AND {col} <= '{last}'", f"'{a}' <= {col} AND '{b}' > {col}", f"date_trunc('MONTH', {col}) = '{a}'",
                       f"year({col}) = 2026 AND month({col}) = {m}", f"year({col}) = 2026 AND month({col}) IN ({m - 1}, {m})", f"year({col}) = 2026 AND quarter({col}) = 4", f"date_format({col}, 'yyyy-MM') = '{a:%Y-%m}'", f"date_format({col}, 'yyyy-MM') IN ('{a:%Y-%m}', '2026-09')",
                       f"{col} >= add_months(date_trunc('MONTH', current_date()), -1) AND {col} < date_trunc('MONTH', current_date())", f"{col} >= date_sub(current_date(), 30)", f"CAST({col} AS DATE) BETWEEN '{a}' AND last_day('{a}')", f"{col} = '{a}'", f"{col} <> '{a}'", f"{col} < '{b}'", f"NOT ({col} < '{a}' OR {col} >= '{b}')",
                       f"({col} >= '{a}' AND {col} < '{b}' OR {col} = '2026-09-30')", f"{col} IN ('{a}', '{a + timedelta(days=1)}')", f"{col} IS NOT NULL", f"{col} > date_add('{a}', 3)", f"{col} LIKE '{a:%Y-%m}%'", f"{col} >= '{a}' AND {col} >= '2026-10-15' AND {col} < '{b}' AND {col} < '2026-11-20'"])


def a_test(rng, o: str, deep: int = 2) -> str:
    """A condition, or several tied together."""
    if deep and rng.random() < rng.tied:
        a, b = a_test(rng, o, deep - 1), a_test(rng, o, deep - 1)
        return rng.choice([f"({a} AND {b})", f"({a} OR {b})", f"NOT ({a})", f"NOT ({a} OR {b})", f"NOT ({a} AND {b})"])
    return a_condition(rng, o)


def a_total(rng, o: str) -> str:
    x = rng.choice([f"{o}amount", f"{o}amount", f"{o}cost", f"{o}amount - {o}cost", f"{o}cost * {o}quantity", f"{o}amount / 100", f"{o}amount * 0.01", f"CAST({o}amount AS DOUBLE)", f"({o}cost + {o}amount)", f"abs({o}amount)", f"-{o}amount"])
    c = a_test(rng, o, 1)
    total = rng.choice([f"SUM({x})"] * 5 + [f"AVG({x})"] * 2 + [f"MIN({x})", f"MAX({x})", f"MEDIAN({x})", f"SUM(coalesce({x}, 0))", "COUNT(*)", "COUNT(1)", f"COUNT({x})", f"COUNT({o}amount)", f"COUNT(DISTINCT {o}customer_id)", f"COUNT(DISTINCT {o}region)", "SUM(1)", f"SUM(DISTINCT {o}amount)",
                       f"SUM(CASE WHEN {c} THEN {x} END)", f"SUM(CASE WHEN {c} THEN {x} ELSE 0 END)", f"SUM(CASE WHEN {c} THEN 1 ELSE 0 END)", f"COUNT(CASE WHEN {c} THEN {o}amount END)", f"AVG(CASE WHEN {c} THEN {x} END)", f"SUM(CASE WHEN {o}cost <= {rng.choice([20, 50])} THEN 0 ELSE {x} END)", f"SUM(CASE WHEN {o}order_id IN (3, 5, 8) THEN 0 ELSE {x} END)", f"COUNT(DISTINCT CASE WHEN {c} THEN {o}customer_id END)",
                       f"SUM({x}) FILTER (WHERE {c})", f"COUNT(*) FILTER (WHERE {c})", f"count_if({c})", f"SUM({x}) / COUNT({x})", f"SUM({x}) / NULLIF(COUNT({x}), 0)", f"AVG(CASE WHEN {o}status = 'paid' THEN 1 ELSE 0 END)", f"count_if({o}status = 'paid') / COUNT(*)", *([f"SUM({x}) - SUM({o}cost)"] if rng.tied else [])])
    return rng.choice([total] * 6 + [f"{total} / 1000", f"{total} * 100", f"100 * {total}", f"ROUND({total}, 4)", f"ROUND({total} / 1000, 6)", f"coalesce({total}, 0)", f"CAST({total} AS DOUBLE)", f"CAST({total} AS DECIMAL(18, 4))", f"({total})"])


class Chance(random.Random):
    """`tied`: how often conditions are tied together by OR, NOT and brackets. Without it a statement is made of ordinary parts only."""
    tied = 0.35


def a_statement(rng) -> str:
    """One figure, or one for each group, over one table, a part of it, two tables one after the other, or several side by side."""
    where = lambda o, k=2: " AND ".join([*rng.sample([a_period(rng, f"{o}order_date"), a_test(rng, o), a_test(rng, o)], rng.randrange(0, k + 1))]) or "1 = 1"  # noqa: E731
    o, kind = rng.choice(["", "o."]), rng.choice(["plain"] * 4 + ["nested", "with", "renamed", "union", "halves", "customers", "left", "right", "using", "calendar", "twice_grouped", "product", *(["having"] if rng.tied else [])])
    table = "main.sales.orders"
    keys = rng.choice([None] * 6 + [f"{o}region", f"date_trunc('MONTH', {o}order_date)", f"{o}status, {o}region", f"month({o}order_date)"])
    grouped = lambda sql: f"{sql} GROUP BY {keys}" if keys else sql  # noqa: E731
    total = a_total(rng, o)
    shown = rng.choice([total, f"{total} AS figure"])
    if kind == "plain":
        return grouped(f"SELECT {shown} FROM {table} {o[:-1]} WHERE {where(o, 3)}")
    if kind == "nested":
        return grouped(f"SELECT {shown} FROM (SELECT * FROM {table} WHERE {where('')}) {o[:-1] or 't'} WHERE {where(o, 1)}")
    if kind == "with":
        return grouped(f"WITH part AS (SELECT order_id, order_date, customer_id, amount, cost, quantity, region, status, is_web FROM {table} WHERE {where('')}), again AS (SELECT * FROM part) SELECT {shown} FROM {rng.choice(['part', 'again'])} {o[:-1]} WHERE {where(o, 1)}")
    if kind == "renamed":
        return f"SELECT SUM(x) FROM (SELECT {rng.choice(['amount', 'amount - cost', 'cost * quantity'])} AS x, region AS r, order_date AS d FROM {table}) t WHERE {a_period(rng, 'd')} AND r = '{rng.choice(['west', 'east'])}'"
    if kind in ("union", "halves"):
        cols, w, r = "order_id, order_date, amount, cost, quantity, region, status, is_web, customer_id", a_period(rng, "order_date"), a_condition(rng, "")
        a, b = (rng.choice([(w, w), (r, r), (f"{w} AND {r}", f"{r} AND {w}")])) if kind == "union" else (f"region = 'west' AND {w}", f"region = '{rng.choice(['east', 'west' if rng.tied else 'east'])}' AND {w}")
        return f"SELECT {shown} FROM (SELECT {cols} FROM {table} WHERE {a} UNION ALL SELECT {cols} FROM {table}{'_old' if kind == 'union' else ''} WHERE {b}) {o[:-1] or 't'}"
    if kind in ("customers", "left", "right", "using"):
        total, on = a_total(rng, "o."), "o.customer_id = c.customer_id"
        more = rng.choice(["", "", " AND c.tier = 'gold'", " AND c.country IS NOT NULL", " AND c.tier <> 'gold'", *([" AND (c.tier = 'gold' OR o.region = 'west')"] if rng.tied else [])])
        joined = {"customers": f"{table} o JOIN main.crm.customers c ON {on}", "left": f"{table} o LEFT JOIN main.crm.customers c ON {on}{rng.choice(['', more])}", "right": f"main.crm.customers c RIGHT JOIN {table} o ON {on}", "using": f"{table} o JOIN main.crm.customers c USING (customer_id)"}[kind]
        return f"SELECT {total} FROM {joined} WHERE {where('o.', 1)}{more}"
    if kind == "product":
        return f"SELECT {a_total(rng, 'o.')} FROM {table} o, main.crm.customers c WHERE o.customer_id = c.customer_id AND {where('o.', 1)} AND c.country = 'US'"
    if kind == "calendar":
        return f"SELECT {a_total(rng, 'o.')} FROM {table} o JOIN main.ref.calendar d ON o.order_date = d.day WHERE {rng.choice([a_period(rng, 'd.day'), a_period(rng, 'o.order_date')])}"
    if kind == "twice_grouped":
        f = rng.choice(["SUM", "MIN", "MAX"])
        return f"SELECT {f}(x) FROM (SELECT region, {f}(amount) AS x FROM {table} WHERE {where('')} GROUP BY region) t"
    return f"SELECT {total} AS figure FROM {table} {o[:-1]} WHERE {where(o)} HAVING COUNT(*) > 0"


# ---- a shape carried out by hand --------------------------------------------------------------------------
class NotByHand(Exception):
    """Something the shape keeps as an opaque mark, or a figure this file does not work out."""


def worked_out(e, get):
    """The value of an expression for one row; `get` gives a column's. Empty in, empty out."""
    if e[0] == "col":
        return get(e)
    if e[0] == "lit":
        return e[1]
    if e[0] != "fn":
        raise NotByHand(e[0])
    name = e[1]
    if name in ("trunc", "year", "month", "quarter", "to_date", "fmt"):
        x = worked_out(e[-1], get)
        return None if x is None else str(periods.value((*e[:-1], ("lit", str(x))), None, periods.clock(AT)))
    args = [worked_out(x, get) for x in e[2:]]
    if name == "coalesce":
        return next((a for a in args if a is not None), None)
    if None in args:
        return None
    if name in ("+", "*") and len(args) >= 2:
        out = args[0]
        for a in args[1:]:
            out = out + a if name == "+" else out * a
        return out
    simple = {"-": lambda a, b: a - b, "/": lambda a, b: a / b if b else None, "neg": lambda a: -a, "abs": abs, "cast": float, "lower": str.lower, "upper": str.upper}
    if name not in simple:
        raise NotByHand(name)
    return simple[name](*args)


def holds(f, x) -> bool:
    """Does one condition let this value through? An empty value passes only where the condition says so."""
    if f.op in ("null", "notnull"):
        if f.values:
            raise NotByHand("null of an expression")
        return (x is None) == (f.op == "null")
    if f.op not in ("in", "not in", "<", "<=", ">", ">=", "like", "notlike"):
        raise NotByHand(f.op)
    if x is None:
        return False
    low = lambda v: v.lower() if f.any_case and isinstance(v, str) else v  # noqa: E731
    if f.op in ("in", "not in"):
        same = lambda a, b: a == b if not isinstance(b, bool) and not isinstance(a, bool) else bool(a) == b  # noqa: E731
        return any(same(low(x), low(v)) for v in f.values) == (f.op == "in")
    v = next(iter(f.values))
    if "like" in f.op:
        return bool(re.fullmatch("".join({"%": ".*", "_": "."}.get(ch, re.escape(ch)) for ch in v), low(x))) == (f.op == "like")
    return {"<": x < v, "<=": x <= v, ">": x > v, ">=": x >= v}[f.op]


def by_hand(v, data: dict):
    """The figure of one `Value`, or one figure for each group."""
    if v.mixed or v.unknown or len(v.period) != 1 or v.rows:
        raise NotByHand(next(iter([*v.unknown.values(), *v.rows, "several readings"])))
    names = v.refs
    rows = {r: [dict(zip(COLUMNS[t].split(), x)) for one in (v.tables if r == v.owner else [t]) for x in data[one]] for r, t in names.items()}      # of a UNION ALL: the rows of every table
    sides = [{v.owner: x} for x in rows[v.owner]]
    for r in [r for r in names if r != v.owner]:
        ties = [(a, b) if a[0] == r else (b, a) for a, b in v.edges if r in (a[0], b[0])]
        if not ties or any(not (a[2] is True and b[2] is True) for a, b in ties):
            raise NotByHand("a join on something else")
        grown = []
        for at in sides:
            fits = [x for x in rows[r] if all(x[a[1]] is not None and x[a[1]] == at[b[0]][b[1]] for a, b in ties)]
            grown += [{**at, r: x} for x in fits] or ([{**at, r: dict.fromkeys(COLUMNS[names[r]].split())}] if r in v.optional else [])
        sides = grown
    column = lambda at, ref, name: next((at[r][name.lower()] for r in ([ref] if isinstance(ref, int) else at) if name.lower() in at[r]))  # noqa: E731
    within = lambda at: v.period == (periods.ALL,) and v.dated_on is None or (d := column(at, v.owner, v.dated_on)) is not None and bool(periods.common(periods.of(periods.Interval(date.fromisoformat(d), date.fromisoformat(d) + timedelta(days=1))), v.period[0]))  # noqa: E731
    sides = [at for at in sides if within(at) and all(holds(f, column(at, f.ref, f.column)) for f in v.filters)]
    groups: dict = {}
    for at in sides:
        groups.setdefault(tuple(worked_out(k, lambda c: column(at, c[1], c[2])) for k in v.keys), []).append(at)
    if not v.keys:
        groups.setdefault((), [])
    return sorted((added_up(v, [at for at in g], column) for g in groups.values()), key=repr)


def added_up(v, sides: list, column):
    get = lambda at: lambda c: column(at, v.owner if c[1] in at[v.owner] else None, c[1])  # noqa: E731
    if v.aggregate == "rate":
        yes = [column(at, None, v.measure[2][2] if v.measure[2][0] == "col" and len(v.measure[2]) > 2 else v.measure[2][1]) in [x[1] for x in v.measure[3:]] for at in sides]
        total = sum(yes) / len(yes) if yes else None
    else:
        xs = [1 if v.measure == sqlshape.NONE else worked_out(v.measure, get(at)) for at in sides]
        xs = [x for x in xs if x is not None]
        if (v.aggregate or "").endswith("_distinct"):
            xs = list(set(xs))
        how = (v.aggregate or "none").replace("_distinct", "")
        if how not in ("sum", "avg", "min", "max", "count", "median"):
            raise NotByHand(how)
        total = len(xs) if how == "count" else None if not xs else {"sum": sum, "min": min, "max": max, "avg": statistics.fmean, "median": statistics.median}[how](xs)
    return None if total is None else float(total / float(v.divisor))


def figures(rows) -> list[float]:
    """Without what is nothing: a group in which no row passes, an empty total, and the 0 a statement may show in its place."""
    return sorted(round(float(x), 4) for x in rows if x)


def the_same(sql: str, db, data) -> str | None:
    """None when the figure worked out by hand is the one SQLite gives, else why nothing was compared. Fails when they differ.
    COUNT(*) over two tables may count either, and the reader gives both: one of them must be right."""
    shape = sqlshape.read(sql, AT)
    assert shape.reasons != ["reader_failed"], sql
    if shape.quality != "exact" or len(shape.values) != 1:
        return shape.reasons[0] if shape.reasons else "several figures"
    mine, why = [], None
    for v in shape.values[0]:
        try:
            mine.append(figures(by_hand(v, data)))
        except NotByHand as e:
            why = str(e)
    if not mine:
        return why
    run = figures(x[-1] for x in db.execute(for_sqlite(sql)))
    close = lambda xs: len(run) == len(xs) and all(abs(a - b) <= 2e-3 + 1e-6 * abs(a) for a, b in zip(run, xs))  # noqa: E731
    assert any(map(close, mine)) or len(mine) < len(shape.values[0]), (sql, run, mine, shape.values[0][0])
    return None


def tried(rng, n: int) -> tuple[Counter, dict]:
    data, left, told = invented(rng), Counter(), {}
    db = database(data)
    for _ in range(n):
        sql = a_statement(rng)
        why = the_same(sql, db, data)
        left[why] += 1
        told.setdefault(why, sql)
    return left, told


DEEP = bool(os.environ.get("ARBITER_DEEP"))


@pytest.mark.parametrize("seed", range(40 if DEEP else 6))
def test_what_was_read_of_a_statement_gives_the_figure_it_gives_when_run(seed):
    left, told = tried(Chance(seed), n := 1000 if DEEP else 400)
    assert left[None] > 0.6 * n, (left, told)


@pytest.mark.parametrize("seed", range(20 if DEEP else 4))
def test_a_statement_made_of_ordinary_parts_is_read_whole(seed):
    rng = Chance(100 + seed)
    rng.tied = 0
    left, told = tried(rng, 400)
    assert set(left) <= {None, "always_false", "union_branches", "conditional_nulls"} and left[None] > 350, (left, told)      # `status = 'open' AND status <> 'open'`; a median over two tables


def test_an_empty_flag_is_not_a_yes():
    rng = Chance(7)
    data = invented(rng)
    for no in ("is_web = false", "NOT is_web", "is_web <> true"):
        assert the_same(f"SELECT SUM(CASE WHEN {no} THEN 0 ELSE amount END) FROM main.sales.orders", database(data), data) != "never"


@pytest.mark.parametrize("empty", ["region IS NULL", "region IS NOT NULL", "NOT region IS NULL"])
def test_the_else_of_an_empty_field_leaves_nothing_in_doubt(empty):
    """A field is empty or it is not: there is no third answer that the ELSE could keep as well."""
    data = invented(Chance(7))
    text = f"SELECT SUM(CASE WHEN {empty} THEN 0 ELSE amount END) FROM main.sales.orders"
    assert sqlshape.read(text, AT).reasons == [] and the_same(text, database(data), data) is None


def test_two_spellings_of_one_value_are_two_groups():
    rng = Chance(7)
    data = invented(rng)
    for where, key, splits in (("upper(region) = 'WEST'", "region", True), ("upper(region) = 'WEST'", "upper(region)", False), ("upper(region) = 'WEST'", "lower(region)", False), ("region = 'west'", "upper(region)", False),
                               ("trim(region) = 'west'", "region", True), ("trim(region) = 'west'", "lower(trim(region))", False), ("lower(trim(region)) = 'west'", "trim(region)", True)):
        text = f"SELECT COUNT(*) FROM main.sales.orders WHERE {where} GROUP BY {key}"
        assert the_same(text, database(data), data) in (None, "trim") and bool(sqlshape.read(text, AT).values[0][0].keys) is splits, text


def test_one_value_in_capitals_is_the_same_value():
    rng = Chance(7)
    data = invented(rng)
    for where in ("lower(region) = 'west' AND upper(region) = 'WEST'", "lower(region) = 'west' AND NOT upper(region) = 'WEST'"):
        assert the_same(f"SELECT COUNT(*) FROM main.sales.orders WHERE {where}", database(data), data) in (None, "always_false")
    assert sqlshape.read("SELECT COUNT(*) FROM t WHERE lower(region) = 'west' AND upper(region) = 'WEST'", AT).reasons == []
    assert sqlshape.read("SELECT COUNT(*) FROM t WHERE upper(region) = 'west'", AT).reasons == sqlshape.read("SELECT COUNT(*) FROM t WHERE region = 'a' AND region = 'b'", AT).reasons == ["always_false"]
    assert sqlshape.read("SELECT COUNT(*) FROM t WHERE trim(region) = 'west' AND region <> 'west'", AT).reasons == []      # ' west' is left


def test_rows_side_by_side_keep_what_is_their_own():
    """Two subqueries of one row each: what the one counts, and where, says nothing of the other. A join in brackets keeps the names of its tables."""
    data = invented(Chance(7))
    a, b = "(SELECT COUNT(*) AS n FROM main.sales.orders WHERE status = 'paid') x", "(SELECT COUNT(*) AS n FROM main.crm.customers WHERE tier = 'gold') y"
    for text, tables in ((f"SELECT x.n FROM {a}, {b}", ["main.sales.orders"]), (f"SELECT y.n FROM {a} CROSS JOIN {b}", ["main.crm.customers"]), (f"SELECT x.n FROM {a}, {b}, (SELECT MAX(day) AS d FROM main.ref.calendar) z", ["main.sales.orders"]),
                         ("SELECT SUM(o.amount) FROM (main.sales.orders o JOIN main.crm.customers c ON o.customer_id = c.customer_id) WHERE c.tier = 'gold' AND o.status = 'paid'", ["main.sales.orders"])):
        assert the_same(text, database(data), data) is None and [v.tables for v in sqlshape.read(text, AT).values[0]] == [tables], text
    assert "filter" in sqlshape.read(f"SELECT x.n / y.n FROM {a}, {b}", AT).values[0][0].unknown


@pytest.mark.parametrize("where", ["(status = 'open') IS NOT TRUE", "NOT (status = 'open') IS TRUE", "(status = 'open') IS NOT FALSE"])
def test_a_condition_that_keeps_the_empty_rows_is_not_read_as_one_that_drops_them(where):
    data = invented(Chance(7))
    assert the_same(f"SELECT COUNT(*) FROM main.sales.orders WHERE {where}", database(data), data) == "conditional_nulls"


def test_a_table_and_a_part_of_it_again_is_read():
    part = "SELECT region, amount FROM main.sales.orders"
    for a, b in ((part, f"{part} WHERE region = 'west'"), (f"{part} WHERE amount > 5", part)):
        shape = sqlshape.read(f"SELECT SUM(amount) FROM ({a} UNION ALL {b}) t", AT)
        assert shape.reasons == [] and shape.flags[:1] == ["repeated"] and shape.values[0][0].filters == []      # every row, and some of them twice
