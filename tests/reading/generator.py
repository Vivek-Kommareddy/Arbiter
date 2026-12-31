"""Builds a query as a plan first, then writes the plan down in many styles, for Databricks and for SQLite.

The plan is the truth: two statements written from one plan ask for the same figure, and a changed plan asks for another
one in the parts it names. This file knows nothing of the reader it is used to test and must not import it.
"""
from __future__ import annotations

import copy
import random
from calendar import monthrange
from dataclasses import dataclass, field
from datetime import date, timedelta

TODAY = date(2026, 12, 15)
ORDERS, RAW, CUSTOMERS, LINES = "main.sales.orders", "main.sales.orders_raw", "main.crm.customers", "main.sales.order_lines"
MEASURES = {"amount": "{o}amount", "cost": "{o}cost", "margin": "{o}amount - {o}cost", "gross": "{o}quantity * {o}unit_price"}
VALUES = {"region": ["west", "east", "north"], "status": ["paid", "open", "void"], "channel": ["web", "store", "phone"]}


@dataclass
class Plan:
    table: str = ORDERS
    measure: str = "amount"
    agg: str = "SUM"                       # SUM AVG MIN MAX COUNT COUNT_DISTINCT
    start: date | None = None              # the period is [start, end)
    end: date | None = None
    outside: bool = False                  # everything but the period
    loose: str | None = None               # a value of `region` that is let in from any date: the slip of an OR without brackets
    keep: dict = field(default_factory=dict)       # column -> values kept
    drop: dict = field(default_factory=dict)       # column -> values left out
    tier: str | None = None                # a condition on the customer
    join: str | None = None                # lines (many rows per order), cross
    by: str | None = None                  # a grouping nobody asked for
    limit: int | None = None               # only so many rows are read
    sample: bool = False
    twice: bool = False                    # every row counted twice


# ---- changes that make it another question: name -> (parts that then truly differ, change) -------------
def _shift(p, months):
    p.start, p.end = _months(p.start, months), _months(p.end, months)


def _months(d, n):
    y, m = divmod(d.year * 12 + d.month - 1 + n, 12)
    return date(y, m + 1, min(d.day, monthrange(y, m + 1)[1]))


def _set(p, **kw):
    for k, v in kw.items():
        setattr(p, k, v)


def _other_value(p, rng):
    c = rng.choice(list(p.keep))
    p.keep[c] = [next(v for v in VALUES[c] if v not in p.keep[c])]


def _wider_value(p, rng):
    c = rng.choice(list(p.keep))
    p.keep[c] = p.keep[c] + [next(v for v in VALUES[c] if v not in p.keep[c])]


def _negated_value(p, rng):
    c = rng.choice(list(p.keep))
    p.drop[c] = p.keep.pop(c)


def _extra(p, rng):
    c = next(c for c in VALUES if c not in p.keep)
    p.keep[c] = [rng.choice(VALUES[c])]


def _extra_drop(p, rng):
    c = next(c for c in VALUES if c not in p.keep)
    p.drop[c] = [rng.choice(VALUES[c])]


OTHER_AGG = {"SUM": ["AVG", "MAX", "COUNT"], "AVG": ["SUM", "MAX", "MIN"], "MIN": ["MAX", "AVG"], "MAX": ["MIN", "SUM"], "COUNT": ["COUNT_DISTINCT", "SUM"], "COUNT_DISTINCT": ["COUNT"]}
SUMS = ("SUM", "AVG", "COUNT")
MUTATIONS = {
    "other_table": ({"source", "measure"}, lambda p, r: _set(p, table=RAW)),
    "other_measure": ({"measure"}, lambda p, r: _set(p, measure=r.choice([m for m in MEASURES if m != p.measure]))),
    "other_aggregate": ({"aggregate", "measure"}, lambda p, r: _set(p, agg=r.choice(OTHER_AGG[p.agg]))),
    "month_earlier": ({"window"}, lambda p, r: _shift(p, -1)), "year_earlier": ({"window"}, lambda p, r: _shift(p, -12)),
    "month_longer": ({"window"}, lambda p, r: _set(p, start=_months(p.start, -1))), "month_shorter": ({"window"}, lambda p, r: _set(p, start=_months(p.start, 1)) if (p.end - p.start).days > 31 else _set(p, end=p.start + timedelta(days=14))),
    "one_day_more": ({"window"}, lambda p, r: _set(p, end=p.end + timedelta(days=1))), "one_day_less": ({"window"}, lambda p, r: _set(p, end=p.end - timedelta(days=1))), "first_day_lost": ({"window"}, lambda p, r: _set(p, start=p.start + timedelta(days=1))),
    "one_day_early": ({"window"}, lambda p, r: _set(p, start=p.start - timedelta(days=1))),
    "no_start": ({"window"}, lambda p, r: _set(p, start=None)), "no_end": ({"window"}, lambda p, r: _set(p, end=None)), "no_period": ({"window"}, lambda p, r: _set(p, start=None, end=None)), "outside_the_period": ({"window"}, lambda p, r: _set(p, outside=True)),
    "or_without_brackets": ({"window", "filter"}, lambda p, r: _set(p, loose=r.choice(VALUES["region"]))),
    "condition_lost": ({"filter"}, lambda p, r: p.keep.pop(r.choice(list(p.keep)))), "other_value": ({"filter"}, _other_value), "wider_value": ({"filter"}, _wider_value), "condition_turned_round": ({"filter"}, _negated_value),
    "extra_condition": ({"filter"}, _extra), "extra_exclusion": ({"filter"}, _extra_drop), "extra_condition_on_the_customer": ({"filter", "join"}, lambda p, r: _set(p, tier=r.choice(["gold", "basic"]))),
    "joined_to_the_lines": ({"join"}, lambda p, r: _set(p, join="lines")), "joined_to_everything": ({"join"}, lambda p, r: _set(p, join="cross")),
    "split_by_a_column": ({"grain"}, lambda p, r: _set(p, by=next(c for c in VALUES if c not in p.keep))), "only_some_rows": ({"rows"}, lambda p, r: _set(p, limit=r.choice([10, 50, 100]))), "a_sample": ({"rows"}, lambda p, r: _set(p, sample=True)),
    "counted_twice": ({"rows", "join"}, lambda p, r: _set(p, twice=True)),
}


def base(rng: random.Random) -> Plan:
    unit = rng.choice([1, 1, 1, 3, 3, 12])
    start = _months(date(2026, 1, 1), -unit * rng.randrange(1, 1 + 24 // unit)) if unit != 1 else _months(date(2026, 11, 1), -rng.randrange(0, 20))
    keep = {c: rng.sample(VALUES[c], rng.choice([1, 1, 1, 2])) for c in rng.sample(list(VALUES), rng.choice([1, 1, 2]))}
    agg = rng.choice(["SUM", "SUM", "SUM", "AVG", "MAX", "MIN", "COUNT", "COUNT_DISTINCT"])
    return Plan(start=start, end=_months(start, unit), keep=keep, agg=agg, measure="amount" if agg.startswith("COUNT") else rng.choice(list(MEASURES)))


def mutate(p: Plan, name: str, rng: random.Random) -> Plan | None:
    """The changed plan, or None when the change does not apply or changes nothing."""
    q = copy.deepcopy(p)
    if name in ("joined_to_the_lines", "joined_to_everything", "counted_twice") and p.agg not in (("SUM", "COUNT") if name != "joined_to_the_lines" else SUMS):
        return None
    if name == "other_measure" and p.agg.startswith("COUNT"):
        return None
    if name in ("only_some_rows", "a_sample") and p.agg not in ("SUM", "COUNT") or name == "or_without_brackets" and "region" in p.keep or name == "wider_value" and all(len(v) > 2 for v in p.keep.values()):
        return None
    MUTATIONS[name][1](q, rng)
    return q


# ---- writing it down -----------------------------------------------------------------------------------
class Databricks:
    name = "databricks"
    table = staticmethod(lambda t: t)
    day = staticmethod(lambda d, rng: rng.choice([f"'{d}'", f"DATE'{d}'", f"DATE '{d}'", f"to_date('{d}')", f"CAST('{d}' AS DATE)", f"make_date({d.year}, {d.month}, {d.day})"]))
    ago = staticmethod(lambda n: f"date_sub(current_date(), {n})" if n >= 0 else f"date_add(current_date(), {-n})")
    trunc = staticmethod(lambda u, c: f"date_trunc('{u}', {c})")
    ym = staticmethod(lambda c: f"date_format({c}, 'yyyy-MM')")
    part = staticmethod(lambda u, c, rng: rng.choice([f"{u}({c})", f"extract({u} FROM {c})"]))
    true = "true"
    ratio = staticmethod(lambda a, b, rng: rng.choice([f"{a} / {b}", f"try_divide({a}, {b})", f"{a} / nullif({b}, 0)"]))
    month_ago = staticmethod(lambda n: f"add_months(date_trunc('MONTH', current_date()), {-n})")
    count_if = staticmethod(lambda c: f"count_if({c})")


class SQLite(Databricks):
    name = "sqlite"
    table = staticmethod(lambda t: t.replace(".", "_"))
    day = staticmethod(lambda d, rng: rng.choice([f"'{d}'", f"date('{d}')"]))
    ago = staticmethod(lambda n: f"date('{TODAY}', '{-n} days')")
    trunc = staticmethod(lambda u, c: {"MONTH": f"date({c}, 'start of month')", "YEAR": f"date({c}, 'start of year')",
                                       "QUARTER": f"date({c}, 'start of month', '-' || ((CAST(strftime('%m', {c}) AS INTEGER) - 1) % 3) || ' months')"}[u])
    ym = staticmethod(lambda c: f"strftime('%Y-%m', {c})")
    part = staticmethod(lambda u, c, rng: f"((CAST(strftime('%m', {c}) AS INTEGER) + 2) / 3)" if u == "QUARTER" else f"CAST(strftime('{dict(YEAR='%Y', MONTH='%m')[u]}', {c}) AS INTEGER)")
    true = "1"
    ratio = staticmethod(lambda a, b, rng: f"{a} * 1.0 / {b}")
    month_ago = staticmethod(lambda n: f"date('{TODAY}', 'start of month', '{-n} months')")
    count_if = staticmethod(lambda c: f"SUM(CASE WHEN {c} THEN 1 ELSE 0 END)")


def _unit(p: Plan) -> str | None:
    """MONTH, QUARTER or YEAR when the period is exactly one of them."""
    if not p.start or not p.end:
        return None
    n = (p.end.year - p.start.year) * 12 + p.end.month - p.start.month
    whole = p.start.day == p.end.day == 1 and (p.start.month - 1) % max(n, 1) == 0
    return {1: "MONTH", 3: "QUARTER", 12: "YEAR"}.get(n) if whole else None


def period(p: Plan, col: str, d, rng) -> str | None:
    """The period as a condition on `col`, in one of a dozen ways."""
    a, b, unit = p.start, p.end, _unit(p)
    day = lambda x: d.day(x, rng)  # noqa: E731
    if a is None and b is None:
        return None
    if a is None:
        return rng.choice([f"{col} < {day(b)}", f"{col} <= {day(b - timedelta(days=1))}"])
    if b is None:
        return rng.choice([f"{col} >= {day(a)}", f"{col} > {day(a - timedelta(days=1))}"])
    last = b - timedelta(days=1)
    ways = [f"{col} >= {day(a)} AND {col} < {day(b)}", f"{col} BETWEEN {day(a)} AND {day(last)}", f"{col} >= {day(a)} AND {col} <= {day(last)}", f"{day(a)} <= {col} AND {day(b)} > {col}", f"NOT ({col} < {day(a)} OR {col} >= {day(b)})",
            f"{col} > {day(a - timedelta(days=1))} AND {col} < {day(b)}", f"{col} >= {d.ago((TODAY - a).days)} AND {col} < {d.ago((TODAY - b).days)}"]
    if unit:
        ways += [f"{d.trunc(unit, col)} = {day(a)}"] * 2
        ways += {"MONTH": [f"{d.ym(col)} = '{a:%Y-%m}'", f"{d.part('YEAR', col, rng)} = {a.year} AND {d.part('MONTH', col, rng)} = {a.month}"], "YEAR": [f"{d.part('YEAR', col, rng)} = {a.year}"],
                 "QUARTER": [f"{d.part('YEAR', col, rng)} = {a.year} AND {d.part('QUARTER', col, rng)} = {(a.month + 2) // 3}", f"{d.ym(col)} IN ({', '.join(repr(f'{_months(a, i):%Y-%m}') for i in range(3))})"]}[unit]
    if a.day == b.day == 1:
        now = TODAY.year * 12 + TODAY.month
        ways += [f"{col} >= {d.month_ago(now - a.year * 12 - a.month)} AND {col} < {d.month_ago(now - b.year * 12 - b.month)}"] * 2
    sql = rng.choice(ways)
    return f"NOT ({sql})" if p.outside else sql


def conditions(p: Plan, o: str, d, rng, dated=True) -> list[str]:
    out = []
    when = period(p, f"{o}order_date", d, rng) if dated else None
    for c, values in p.keep.items():
        col, vs = f"{o}{c}", rng.sample(values, len(values))
        if len(vs) == 1:
            out.append(rng.choice([f"{col} = '{vs[0]}'", f"{col} IN ('{vs[0]}')", f"'{vs[0]}' = {col}", f"NOT ({col} <> '{vs[0]}')", f"({col} = '{vs[0]}')"]))
        else:
            out.append(rng.choice([f"{col} IN ({', '.join(map(repr, vs))})", "(" + " OR ".join(f"{col} = '{v}'" for v in vs) + ")"]))
    for c, values in p.drop.items():
        col = f"{o}{c}"
        out.append(rng.choice([f"{col} NOT IN ({', '.join(map(repr, values))})", " AND ".join(f"{col} <> '{v}'" for v in values)]))
    if p.loose:
        rest = " AND ".join([x for x in [when, *out] if x])
        return [f"({o}region = '{p.loose}' OR {rest})"]
    if when:
        out.insert(rng.randrange(len(out) + 1), when)
    return out


def _call(agg: str, x: str) -> str:
    return "COUNT(*)" if agg == "COUNT" else f"COUNT(DISTINCT {x})" if agg == "COUNT_DISTINCT" else f"{agg}({x})"


def _measured(p: Plan, o: str) -> str:
    return f"{o}customer_id" if p.agg == "COUNT_DISTINCT" else MEASURES[p.measure].format(o=o)


def _where(cs: list[str], word="WHERE") -> str:
    return f" {word} " + " AND ".join(cs) if cs else ""


def _from(p: Plan, d, a="o") -> str:
    """The rows, with the changes that sit in the FROM."""
    t = d.table(p.table)
    if p.sample:
        return f"{t} TABLESAMPLE (10 PERCENT) AS {a}"
    if p.limit:
        return f"(SELECT * FROM {t} LIMIT {p.limit}) AS {a}"
    if p.twice:
        return f"(SELECT * FROM {t} UNION ALL SELECT * FROM {t}) AS {a}"
    out = f"{t} AS {a}"
    if p.join == "lines":
        out += f" JOIN {d.table(LINES)} AS l ON {a}.order_id = l.order_id"
    if p.join == "cross":
        out += f" CROSS JOIN {d.table(CUSTOMERS)} AS x"
    if p.tier:
        out += f" JOIN {d.table(CUSTOMERS)} AS c ON c.customer_id = {a}.customer_id AND c.tier = '{p.tier}'"
    return out


def _simple(p: Plan) -> bool:
    return not (p.sample or p.limit or p.twice or p.join or p.tier or p.by or p.loose)


def s_plain(p, d, rng):
    if not _simple(p):
        return None
    return f"SELECT {_call(p.agg, _measured(p, ''))} FROM {d.table(p.table)}{_where(conditions(p, '', d, rng))}"


def s_alias(p, d, rng):
    x = _call(p.agg, _measured(p, "o."))
    if p.by:
        return f"SELECT o.{p.by}, {x} AS value FROM {_from(p, d)}{_where(conditions(p, 'o.', d, rng))} GROUP BY {rng.choice([f'o.{p.by}', '1'])}"
    return f"SELECT {x} AS value FROM {_from(p, d)}{_where(conditions(p, 'o.', d, rng))}"


def s_backticks(p, d, rng):
    if not _simple(p):
        return None
    t = "`" + d.table(p.table).replace(".", "`.`") + "`"
    return f"SELECT {_call(p.agg, MEASURES[p.measure].format(o='') if p.agg != 'COUNT_DISTINCT' else '`customer_id`')} AS `the value` FROM {t}{_where(conditions(p, '', d, rng))}"


def s_with(p, d, rng):
    if p.by or p.join or p.tier:
        return None
    return f"WITH kept AS (SELECT * FROM {_from(p, d)}{_where(conditions(p, 'o.', d, rng))}) SELECT {_call(p.agg, _measured(p, ''))} FROM kept"


def s_with_renamed(p, d, rng):
    if p.by:
        return None
    return (f"WITH a AS (SELECT {_measured(p, 'o.')} AS v, o.order_date AS happened_on, o.region AS r1, o.status AS s1, o.channel AS c1 FROM {_from(p, d)}), b AS (SELECT v, happened_on AS order_date, r1 AS region, s1 AS status, c1 AS channel FROM a) "
            f"SELECT {_call(p.agg, 'b.v')} AS value FROM b{_where(conditions(p, 'b.', d, rng))}")


def s_nested(p, d, rng):
    if p.by:
        return None
    cs = conditions(p, "o.", d, rng)
    k = rng.randrange(len(cs) + 1)
    inner = f"SELECT o.order_id, {_measured(p, 'o.')} AS v, o.order_date, o.region, o.status, o.channel FROM {_from(p, d)}{_where(cs[:k])}"
    return f"SELECT value FROM (SELECT {_call(p.agg, 'q.v')} AS value FROM ({inner}) q{_where([c.replace('o.', 'q.') for c in cs[k:]])}) z"


def s_case(p, d, rng):
    if p.by or p.loose or p.agg == "COUNT_DISTINCT":
        return None
    cs = conditions(p, "o.", d, rng)
    k = rng.randrange(len(cs)) if cs else 0
    if not cs:
        return None
    test, x = " AND ".join(cs[k:]), _measured(p, "o.")
    if p.agg == "COUNT":
        x = rng.choice([f"SUM(CASE WHEN {test} THEN 1 ELSE 0 END)", f"COUNT(CASE WHEN {test} THEN 1 END)", d.count_if(test)])
    else:
        x = f"{p.agg}(CASE WHEN {test} THEN {x} {'ELSE 0 ' if p.agg == 'SUM' and rng.random() < 0.5 else ''}END)"
    return f"SELECT {x} AS value FROM {_from(p, d)}{_where(cs[:k])}"


def s_filter(p, d, rng):
    if p.by:
        return None
    cs = conditions(p, "o.", d, rng)
    k = rng.randrange(len(cs)) if cs else 0
    if not cs:
        return None
    return f"SELECT {_call(p.agg, _measured(p, 'o.'))} FILTER (WHERE {' AND '.join(cs[k:])}) AS value FROM {_from(p, d)}{_where(cs[:k])}"


def s_two_steps(p, d, rng):
    """Totals per customer, then the total of those."""
    if p.by or p.agg in ("AVG", "COUNT_DISTINCT"):
        return None
    outer = {"COUNT": "SUM"}.get(p.agg, p.agg)
    key = rng.choice(["o.customer_id", "o.order_date", "o.channel"])
    return f"SELECT {outer}(t.part) AS value FROM (SELECT {key} AS k, {_call(p.agg, _measured(p, 'o.'))} AS part FROM {_from(p, d)}{_where(conditions(p, 'o.', d, rng))} GROUP BY {key}) t"


def s_lookup(p, d, rng):
    """A lookup joined on its key, and not used."""
    if p.join == "cross" or p.tier or not (p.sample is False):
        return None
    by = f"o.{p.by}, " if p.by else ""
    return f"SELECT {by}{_call(p.agg, _measured(p, 'o.'))} AS value FROM {_from(p, d)} LEFT JOIN {d.table(CUSTOMERS)} AS cu ON o.customer_id = cu.customer_id{_where(conditions(p, 'o.', d, rng))}" + (f" GROUP BY o.{p.by}" if p.by else "")


def s_halves(p, d, rng):
    """The period in two halves, added together."""
    if p.by or not p.start or not p.end or p.outside or p.loose or (p.end - p.start).days < 4 or p.agg not in ("SUM", "MIN", "MAX", "COUNT"):
        return None
    mid = p.start + timedelta(days=(p.end - p.start).days // 2)
    a, b = copy.deepcopy(p), copy.deepcopy(p)
    a.end = b.start = mid
    half = lambda q: f"SELECT {_measured(q, 'o.')} AS v FROM {_from(q, d)}{_where(conditions(q, 'o.', d, random.Random(1)))}"  # noqa: E731
    return f"SELECT {_call(p.agg, 'v')} AS value FROM ({half(a)} UNION ALL {half(b)}) u"


def s_one_group(p, d, rng):
    """Grouped by the only value a column can have."""
    fixed = [c for c, v in p.keep.items() if len(v) == 1]
    if p.by or not fixed or p.loose:
        return None
    c = rng.choice(fixed)
    return f"SELECT o.{c}, {_call(p.agg, _measured(p, 'o.'))} AS value FROM {_from(p, d)}{_where(conditions(p, 'o.', d, rng))} GROUP BY o.{c}"


def s_average_by_hand(p, d, rng):
    if p.agg != "AVG" or p.by:
        return None
    x = _measured(p, "o.")
    return f"SELECT {d.ratio(f'SUM({x})', f'COUNT({x})', rng)} AS value FROM {_from(p, d)}{_where(conditions(p, 'o.', d, rng))}"


def s_wrapped(p, d, rng):
    if p.by or p.agg in ("COUNT", "COUNT_DISTINCT"):
        return None
    x = _call(p.agg, _measured(p, "o."))
    return f"SELECT {rng.choice([f'ROUND({x}, 2)', f'COALESCE({x}, 0)', f'CAST({x} AS DOUBLE)', f'ROUND(COALESCE({x}, 0), 2)'])} AS value FROM {_from(p, d)}{_where(conditions(p, 'o.', d, rng))}"


def s_dates_apart(p, d, rng):
    """The dates in a WITH of their own."""
    if p.by or not p.start or not p.end or p.outside or p.loose or p.limit or p.join or p.tier or p.sample or p.twice:
        return None
    return (f"WITH span AS (SELECT {d.day(p.start, rng)} AS a, {d.day(p.end, rng)} AS b) SELECT {_call(p.agg, _measured(p, 'o.'))} AS value FROM {_from(p, d)} CROSS JOIN span"
            f"{_where([*conditions(p, 'o.', d, rng, dated=False), 'o.order_date >= span.a', 'o.order_date < span.b'])}")


def s_noisy(p, d, rng):
    """Comments that hold another query, an unused WITH, odd case and spacing."""
    sql = s_alias(p, d, rng)
    old = f"-- SELECT AVG(cost) FROM {d.table(RAW)} WHERE order_date >= '2020-01-01'\n"
    sql = sql.replace("SELECT ", "select\n   ", 1).replace(" FROM ", rng.choice(["\nfrom ", " /* from main.old.orders */ FROM "]), 1).replace(" WHERE ", "\n  Where ", 1)
    return old + f"WITH unused AS (SELECT MAX(cost) AS m FROM {d.table(RAW)})\n" + sql + rng.choice([";", "\n;\n", " -- done"])


STYLES = {f.__name__[2:]: f for f in (s_plain, s_alias, s_backticks, s_with, s_with_renamed, s_nested, s_case, s_filter, s_two_steps, s_lookup, s_halves, s_one_group, s_average_by_hand, s_wrapped, s_dates_apart, s_noisy)}


def render(p: Plan, style: str, dialect, rng: random.Random) -> str | None:
    """The plan in one style, or None when the style cannot say it."""
    return STYLES[style](p, dialect, rng)


def rows(rng: random.Random) -> dict:
    """Small tables in which every change of a plan shows: the certified rows, a raw copy with other amounts, customers and lines."""
    orders, raw, lines = [], [], []
    kinds = [(r, s, c) for r in VALUES["region"] + ["south"] for s in VALUES["status"] for c in VALUES["channel"]]
    slots = [(date(2023, 11, 1) + timedelta(days=i), kind) for i in range(1155) for kind in kinds]      # every day has a row of every kind, so a lost day shows
    rng.shuffle(slots)
    for i, (day, kind) in enumerate(slots, 1):
        r = (i, day.isoformat(), rng.randrange(1, 121), rng.randrange(1, 100_000) / 7, rng.randrange(1, 40_000) / 11, rng.randrange(1, 9), rng.randrange(1, 5_000) / 13, *kind)
        orders.append(r)
        raw.append((*r[:3], r[3] * 1.18, r[4] * 1.07 + 1, r[5] + 1, r[6], *kind))
        lines += [(i, n, f"sku{rng.randrange(40)}") for n in range(1, rng.randrange(2, 5))]
    return {ORDERS: orders, RAW: raw, CUSTOMERS: [(i, rng.choice(["gold", "basic", "new"])) for i in range(1, 121)], LINES: lines}
