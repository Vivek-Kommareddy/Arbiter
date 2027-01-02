"""A query's shape against the certified route, one part at a time.

Every part is `same`, `different` or `cannot_tell`. `different` is said only when both sides are known and cannot mean the
same; everything short of that is `cannot_tell`, with the reason in `why`. Every difference is returned, not just the first.

What the route has to say, or a part stays `cannot_tell`:
  - `source`, `measure`, `aggregate` and `window` left None are not known.
  - `measure` is a column of `source`, or an expression over its columns. A business name that is not a column belongs in `unknown`.
  - Empty `filters` and no `segment` mean the certified figure has no other condition, unless `unknown` names `filters` or `segment`.
  - `segment` is a value without a column. A statement is right about it only when `filters` also names the column that holds it:
    shipping to the west is not being billed in the west.
  - `time_column` is the column the certified period is on. Without it, a period on a column named for an event (`order_date` as
    much as `ship_date`) cannot be told. A column named for nothing but time (`period`, `fiscal_month`, `date`) needs no such word.
  - `joins` names the tables the certified figure joins: a table name, or {"table": name, "keys": [its columns], "on": [the
    figure's columns], "kind": "left", "optional": True}. `optional` is a lookup that may be joined or left out: every row has
    one match in it on that key, so it changes nothing.
  - `base` is the table under a certified metric view, and `on_base` the same figure written on it. A statement is compared
    with the side it reads: on the view it needs neither the view's joins nor the conditions the view adds by itself. Those are
    in `already`: a statement on the view may say one again.
  - `unique_keys` lists what identifies a row, for the source as well: that a count of orders is a count of order ids.
  - The certified figure is one number. When it is a breakdown, `unknown` names `grain`.

A condition nobody can place (`is_last_month = true`) may be the period or may be something else. While there is one, a period
that lets in too much is not called wrong, and the condition is not called too many.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, replace
from difflib import SequenceMatcher

from core import periods, sqlshape
from core.platform import CertifiedRoute, Interval
from core.sqlshape import Filter, QueryShape, Value

PARTS = ("source", "measure", "aggregate", "window", "filter", "join", "grain", "rows", "agent")
OUTCOMES = ("same", "different", "cannot_tell")
LEAD = ("agent", "source", "measure", "aggregate", "window", "filter", "join", "grain", "rows")
SAME_ROWS = ("max", "min", "count_distinct", "sum_distinct", "avg_distinct")      # a repeated row does not change these
KNOWN_AGGREGATES = ("sum", "avg", "min", "max", "median", "count", "measure", *SAME_ROWS[2:])
_CURRENT = {"current", "active", "valid", "effective", "expired", "expiry", "latest", "rownum"}      # conditions that pick one version of a lookup row
_AGGREGATES = {"mean": "avg", "average": "avg", "count(distinct)": "count_distinct", "count distinct": "count_distinct", "distinct_count": "count_distinct"}


@dataclass
class Part:
    """One compared part. The fields fit the `sql_part` finding (board/findings.py). Two different conditions are two parts."""
    part: str
    outcome: str = "cannot_tell"
    relation: str = "none"
    expected: str | None = None
    found: str | None = None
    expected_window: Interval | None = None
    found_window: Interval | None = None
    shown_as: str | None = None    # measure: the total is shown divided or multiplied: per_1000, times_100
    why: str | None = None         # why it cannot be told. `not_stated`: the route does not say, and does not say it matters


def compare(shape: QueryShape, route: CertifiedRoute | None, agent: str | None = None, repeats: dict | None = None) -> list[Part]:
    """`agent` is the agent that answered. `repeats` is the most rows one join key has, where it was looked up: {(table, (columns)): rows}."""
    if route is None:
        return [Part(p, why="no_route") for p in PARTS]
    if shape.quality == "unreadable" or not shape.values:
        parts = [Part(p, why="not_read") for p in PARTS[:-1]]
    else:
        parts = _agree([_figure(alts, shape, route, repeats or {}) for alts in shape.values])
    if route.agent and agent:
        same = _name(route.agent) == _name(agent)
        return [*parts, Part("agent", "same" if same else "different", "none" if same else "other", route.agent, agent)]
    return [*parts, Part("agent", expected=route.agent, why="not_stated" if not route.agent else "not_read")]


def names_period(shape: QueryShape, asked: str | None) -> bool:
    """Does the statement ask for the very period that was asked for, by the label its table keeps (`period = 'last_fiscal_quarter'`), and by nothing else?"""
    named = lambda v: v.label and periods.named(v.label[1]) and periods.spell(v.label[1]) == periods.spell(asked)  # noqa: E731
    return bool(asked and shape.values) and all(all(map(named, alts)) and any(v.label[0] == v.owner for v in alts) for alts in shape.values)      # COUNT(*) over a join: either table may be the one that is counted


def by_name(shape: QueryShape, parts: list[Part], asked: str | None) -> str:
    """The statement asks for the period by the name it was asked for, and lets its table say which days those are. That is the
    period of the question: `window` becomes the same, and a label nobody could turn into dates is no reason to call the reading
    partial. Whether the table keeps the label right shows in the figure, which is worked out from the days. No figure can be worked
    out on a table that is not the certified one, so there nobody knows which days its label stands for. Returns the quality."""
    named = names_period(shape, asked)
    if any(p.part == "source" and p.outcome != "same" for p in parts) and any(v.label for alts in shape.values for v in alts):
        for p in parts:
            if p.part == "window" and (named or p.outcome == "same"):
                p.outcome, p.relation, p.why, p.found_window = "cannot_tell", "other", "label_of_another_table", None
        return shape.quality
    if not named:
        return shape.quality
    for p in parts:
        if p.part == "window" and p.outcome != "same":
            p.outcome, p.relation, p.why, p.found_window = "same", "none", None, p.expected_window
    return "exact" if shape.quality == "partial" and set(shape.reasons) == {"unknown_period"} else shape.quality


def headline(parts: list[Part]) -> str:
    """The one kind a `sql_diff` finding reports: the leading difference, `none`, or `unclear`.

    `none` needs every part to be the same, or left out by the route on purpose."""
    for name in LEAD:
        for p in parts:
            if p.part == name and p.outcome == "different":
                return kind(p)
    return "none" if parts and any(p.outcome == "same" for p in parts) and all(p.outcome == "same" or p.why == "not_stated" for p in parts) else "unclear"


def kind(p: Part) -> str:
    if p.part == "filter":
        return "extra_filter" if p.relation == "extra" else "missing_filter" if p.relation == "missing" and p.why != "segment" else "segment"
    return {"join": "fan_out", "rows": "partial_rows"}.get(p.part, p.part) if p.relation != "fan_out" else "fan_out"


# ---- one figure --------------------------------------------------------------------------------------
def _agree(figures: list[list[Part]]) -> list[Part]:
    """A statement may return several figures, and it does not say which one was the answer. A part is told only when it is
    the same story for all of them."""
    first = figures[0]
    if len(figures) == 1:
        return first
    out = []
    for name in PARTS[:-1]:
        versions = [[p for p in f if p.part == name] for f in figures]
        told = {tuple((p.outcome, p.relation, p.found) for p in v) for v in versions}
        out += versions[0] if len(told) == 1 else [Part(name, why="several_figures")]
    return out


def _side(v: Value, route: CertifiedRoute) -> CertifiedRoute:
    """The route as a statement has to meet it that reads the certified view, or the table under it. A statement on some third
    table is most like one on the table under it: it cannot count on what the view adds."""
    if not route.base or not v.tables or any(_table(t, route.source) for t in v.tables):
        return replace(route, joins=[], unknown=[n for n in route.unknown if n != "joins"]) if route.base and v.tables else route
    if not any(_table(t, route.base) for t in v.tables):
        return replace(route.on_base, source=route.source) if route.on_base else replace(route, already={})
    return route.on_base or replace(route, source=route.base, time_column=None, already={}, unknown=[*route.unknown, "measure", "aggregate", "filters"])


def _figure(alts: list[Value], shape: QueryShape, route: CertifiedRoute, repeats: dict) -> list[Part]:
    if len(alts) > 1:
        # An unqualified column belongs to one of several tables. The route says its measure is a column of its source, and a
        # statement that ran cannot have it in two of them, so then it is that table's.
        near = [v for v in alts if len(v.tables) == 1 and _table(v.tables[0], _side(v, route).source) is True]
        wanted = _measure(_side(near[0], route)) if len(near) == 1 else None
        if wanted and (wanted[1] == alts[0].measure or alts[0].aggregate == "rate"):
            alts = near
        else:
            alts = counted_from(alts, route)
    if len(alts) == 1:
        return _value(alts[0], shape, route, repeats)
    return _agree([_value(v, shape, route, repeats) for v in alts])


def counted_from(alts: list[Value], route: CertifiedRoute) -> list[Value]:
    """Whose rows a count over several joined tables counts. A table the certified route joins only to look something up, one row
    for each key, adds no row of its own: what is counted is the other table."""
    once = lambda t: (j := _stated(t, route)) and (j.get("optional") or j.get("kind") == "many_to_one" or any(_table(t, k) for k in route.unique_keys or {}))  # noqa: E731
    left = [v for v in alts if not (v.tables and all(once(t) for t in v.tables))]
    return left if len(left) == 1 and (alts[0].measure == sqlshape.NONE or alts[0].aggregate == "rate") else alts


def _value(v: Value, shape: QueryShape, route: CertifiedRoute, repeats: dict) -> list[Part]:
    under_a_view, route = bool(route.base), _side(v, route)
    source = _source(v, route)
    if not v.tables and not v.refs:      # the figure comes from something that was not read, so nothing else was either
        return [Part(name, why=next(iter(v.unknown.values()), "not_read")) for name in PARTS[:-1]]
    filters, spare = _filters(v, route)
    window = _window(v, shape, route)
    if window.outcome == "different" and _may_be_elsewhere(v, route, spare):
        window.outcome, window.relation, window.why = "cannot_tell", "none", "may_be_in_a_condition"
        filters = [Part("filter", expected=p.expected, found=p.found, why="may_be_the_period") if p.outcome == "different" and p.relation in ("extra", "missing", "other") else p for p in filters]
    return [source, _measured(v, shape, route, source), _aggregate(v, route), window, *filters, _join(v, route, repeats, under_a_view), _grain(v, route), _rows(v)]


def _may_be_elsewhere(v: Value, route: CertifiedRoute, spare: list) -> bool:
    """Could the period be held by something that was read as an ordinary condition, or not read at all? Only when what was
    found keeps every certified day: one more condition can take days away, never add them."""
    if any(_timely(f, v) for f in [*spare, *(v.loose if v.mixed else [])]) or spare and v.dated_on and not periods.shown(v.dated_on, _time_column(route)):
        return True
    if any(periods.common(periods.of(route.window), periods.outside(got)) for got in v.period):
        return False
    if v.mixed:
        return False
    drops = any(r not in v.optional and r != v.dated_by and not _stated(v.refs[r], route) for r in v.refs if r != v.owner)
    return bool(spare or "filter" in v.unknown or drops or {"limit", "qualify", "having"} & set(v.rows))


def _timely(f: Filter, v: Value) -> bool:
    """May this condition be about time? One made of several (`region = 'a' OR is_last_month`) is asked about each of them."""
    if f.op == "other" and v.loose:
        return periods.timely(f.column) or any(g.op != "other" and periods.timely(g.column, g.values) for g in v.loose)
    return periods.timely(f.column, f.values)


def _time_column(route: CertifiedRoute) -> str | None:
    return getattr(route, "time_column", None)


def _stated(table: str | None, route: CertifiedRoute) -> dict | None:
    """What the route says of a joined table."""
    joins = [j if isinstance(j, dict) else {"table": j} for j in route.joins or []]
    return next((j for j in joins if _table(table, j.get("table"))), None)


def _name(s) -> str:
    return "_".join(str(s or "").strip().strip("`").lower().split())


def _table(found: str | None, wanted: str | None) -> bool | None:
    """Is it the same table? A name written without its catalog or schema is the certified one when the rest agrees."""
    if not found or not wanted:
        return None
    a, b = _name(found).split("."), _name(wanted).split(".")
    n = min(len(a), len(b))
    return a[-n:] == b[-n:]


def _source(v: Value, route: CertifiedRoute) -> Part:
    p = Part("source", expected=route.source, found=v.tables[0] if len(v.tables) == 1 else next((t for t in v.tables if t and _table(t, route.source) is False), None))
    if not route.source or "source" in route.unknown:
        p.why = "not_known"
    elif "source" in v.unknown or not v.tables:
        p.why = v.unknown.get("source", "not_read")
    elif all(_table(t, route.source) for t in v.tables):
        p.outcome = "same"
    else:
        beside = [j.get("table") if isinstance(j, dict) else j for j in route.joins or []]
        other = [t for t in v.tables if not _table(t, route.source) and not any(_table(t, b) for b in beside)]
        if not other:
            p.why = "certified_join"
        else:
            p.outcome, p.relation, p.found = "different", "other" if len(other) == len(v.tables) else "extra", other[0]
    return p


def _measure(route: CertifiedRoute) -> tuple | None:
    """(aggregate the measure names itself or None, expression, what it is divided by). A bare `*` or nothing beside a count is every row."""
    if route.measure and "measure" not in route.unknown:
        return (None, sqlshape.NONE, 1) if route.measure.strip() == "*" else sqlshape.expression(route.measure)
    return (None, sqlshape.NONE, 1) if _func(route) == "count" and "measure" not in route.unknown else None


def _func(route: CertifiedRoute) -> str | None:
    f = _name(route.aggregate)
    if not f and route.measure and "measure" not in route.unknown:
        f = (sqlshape.expression(route.measure) or (None,))[0] or ""
    return None if not f or "aggregate" in route.unknown else _AGGREGATES.get(f, f)


def _cols(e: tuple) -> set:
    return {x[1] for x in sqlshape._walk(e) if x and x[0] == "col"}


def _same_count(v: Value, route: CertifiedRoute) -> bool | None:
    """Rows, filled values of a key and distinct values of a key are one count when the key identifies the row of the
    source. None when the route does not say what identifies a row."""
    wanted, kinds = _measure(route), ("count", "count_distinct")
    if wanted is None or v.aggregate not in kinds or _func(route) not in kinds:
        return False
    ways = [(e, _cols(e)) for e, f in ((v.measure, v.aggregate), (wanted[1], _func(route))) if e != sqlshape.NONE or f != "count"]
    if any(not c or e[0] not in ("col", "fn") or e[0] == "fn" and e[1] != "row" for e, c in ways):
        return False
    unique = [_rows_per_key(route.source, {_name(c) for c in cols}, route.unique_keys or {}, {}) for _, cols in ways]
    return True if all(u == 1 for u in unique) else False if any(_table(route.source, t) for t in route.unique_keys or {}) else None


def _shown_as(v: Value, wanted: tuple) -> tuple[str | None, bool]:
    """(how the total is shown beside the certified one, whether that is a usual way to show it): in thousands, millions,
    billions or trillions. A hundred times too much may be a rate as a percentage, or money in cents: that cannot be told."""
    by = v.divisor / wanted[2]
    if by == 1:
        return None, True
    return (f"per_{by}" if by > 1 else f"times_{1 / by}"), by in (10**3, 10**6, 10**9, 10**12)


def _measured(v: Value, shape: QueryShape, route: CertifiedRoute, source: Part) -> Part:
    wanted = _measure(route)
    one = lambda e: next(iter(_cols(e))) if len(_cols(e)) == 1 else "all_rows" if e == sqlshape.NONE else "expression"  # noqa: E731
    p = Part("measure", expected=route.measure or (one(wanted[1]) if wanted else None), found=one(v.measure))
    if wanted is None:
        p.why = "not_known"
    elif "measure" in v.unknown and not (v.unknown["measure"] == "rounded" and v.measure != wanted[1]):
        p.why = v.unknown["measure"]
    elif v.unknown.get("aggregate") == "several_aggregates" and _func(route) and _func(route) not in KNOWN_AGGREGATES:
        p.why = "several_aggregates"  # the certified figure is worked out in a way that has no name here (a rate): its parts were not compared
    elif source.outcome != "same":
        p.why = "other_source"        # a column of another table: its name proves nothing either way
    elif v.measure == wanted[1]:
        p.shown_as, usual = _shown_as(v, wanted)
        p.outcome, p.why = ("same", None) if usual else ("cannot_tell", "scaled")
    elif (counted := _same_count(v, route)) is not False:
        p.outcome, p.why = ("same", None) if counted else ("cannot_tell", "key_not_known")
    elif v.aggregate == _func(route) == "count" and sqlshape.NONE in (v.measure, wanted[1]) and len(_cols(v.measure) | _cols(wanted[1])) == 1:
        p.why = "may_skip_empty_rows"      # counting a column skips its empty rows
    elif _cols(v.measure) == _cols(wanted[1]):
        p.why = "same_columns"
    elif any(_name(n) == _name(route.measure) and sqlshape.plain(sqlshape.core(e)[0]) != wanted[1] for n, e in shape.renames):
        p.why = "renamed"             # the statement itself calls something else by the measure's name: a claim, not a proof
    else:
        p.outcome, p.relation = "different", "other"
    return p


def _aggregate(v: Value, route: CertifiedRoute) -> Part:
    wanted = _func(route)
    p = Part("aggregate", expected=wanted, found=v.aggregate)
    if v.aggregate == "measure" and "aggregate" not in v.unknown:      # MEASURE() is the certified definition itself, whatever it adds up
        p.outcome = "same"
    elif wanted is None:
        p.why = "not_known"
    elif "aggregate" in v.unknown or not v.aggregate:
        p.why = v.unknown.get("aggregate", "no_aggregate")
    elif v.aggregate == wanted or (counted := _same_count(v, route)):
        p.outcome = "same"
    elif counted is None or wanted == "measure" or {v.aggregate, wanted} in ({"count_distinct", "approx_count_distinct"}, {"any_value", "first"}, {"any_value", "last"}, {"first", "last"}, {"median", "percentile"}) \
            or "other" in (v.aggregate, wanted):
        p.why = "near_aggregate"
    else:
        p.outcome, p.relation = "different", "other"
    return p


# ---- the period ----------------------------------------------------------------------------------------
def _window(v: Value, shape: QueryShape, route: CertifiedRoute) -> Part:
    p = Part("window", expected_window=route.window)
    if "window" in v.unknown:
        p.why = v.unknown["window"]
        return p
    stated = _time_column(route)
    p.found_window = periods.as_interval(v.period[0]) if len(v.period) == 1 and not v.mixed and periods.shown(v.dated_on, stated) else None      # the date of an unknown column may be a person's
    if route.window is None or "window" in route.unknown:
        p.why = "not_stated" if "window" not in route.unknown and v.period == (periods.ALL,) else "not_known"
        return p
    want, today = periods.of(route.window), shape.today
    told = {_relation(got, want, today, v.mixed) for got in v.period}
    if len(told) == 1:
        p.relation = next(iter(told))
        if p.relation in ("same", "future", "part_of_a_day", "mixed"):
            p.outcome, p.relation, p.why = ("same", "none", None) if p.relation == "same" else ("cannot_tell", "none", p.relation)
        else:
            p.outcome = "different"
        if p.outcome == "same" and periods.event(v.dated_on) and periods.event(v.dated_on) != periods.event(stated):
            p.outcome, p.why = "cannot_tell", "other_date_column" if stated else "date_column_not_stated"
    elif told & {"same", "future", "part_of_a_day", "mixed"}:
        p.why = "date_or_timestamp"
    else:
        p.outcome, p.relation = "different", "other"
    return p


def _relation(got: tuple, want: tuple, today, mixed: bool) -> str:
    extra, short = periods.common(got, periods.outside(want)), periods.common(want, periods.outside(got))
    if not extra and not short:
        return "mixed" if mixed else "same"
    if mixed and not extra:
        return "mixed"
    if today is not None:       # rows of today or later may not exist yet: a difference that lies only there proves nothing
        past = ((periods.LO, max(periods.LO, periods.moment(today))),)
        if not periods.common(extra, past) and not periods.common(short, past):
            return "future"
    if got == ((periods.LO, periods.HI),):
        return "unbounded" if mixed else "missing"
    if not got:
        return "other"
    if got == periods.outside(want):
        return "negated"
    if got[0][0] <= periods.LO or got[-1][1] >= periods.HI:
        return "unbounded"
    if sum(b - a for a, b in extra + short) < periods.DAY:
        return "part_of_a_day"
    if len(got) == 1:
        a, b = got[0][0] - want[0][0], got[0][1] - want[0][1]
        if max(abs(a), abs(b)) <= periods.DAY:
            return "off_by_one_day"
    return "wider" if not short else "narrower" if not extra else "shifted" if len(got) == 1 else "other"


# ---- conditions, joins, groups -------------------------------------------------------------------------
def _same(a, b) -> bool | None:
    """Two values of a condition. None when they may be one value spelled two ways: another case, a code or a short form, a yes
    or no. Two whole words that have nothing in common are taken to be two values; that they are synonyms cannot be seen here."""
    number = lambda x: isinstance(x, (int, float)) and not isinstance(x, bool)  # noqa: E731
    if (type(a) is type(b) or number(a) and number(b)) and a == b:
        return True
    if type(a) is not type(b) and not (number(a) and number(b)):
        return None
    if not isinstance(a, str):
        return False
    x, y = ("".join(ch for ch in v.lower() if ch.isalnum()) for v in (a, b))
    if x.isdigit() and y.isdigit():
        return None if int(x) == int(y) else False
    if not x or not y or x.startswith(y) or y.startswith(x):
        return None
    code, other = sorted((x, y), key=len)
    if len(code) <= 2 or len(code) == 3 != len(other):
        return None                    # US, GB or DEU beside a name, or beside a code of another list
    letters = iter(other)
    if len(code) <= 5 and all(ch in letters for ch in code):
        return None                    # BCBS holds the letters of "blue cross blue shield" in their order
    if {w for w in re.findall(r"[a-z0-9]+", a.lower()) if len(w) > 2} & {w for w in re.findall(r"[a-z0-9]+", b.lower()) if len(w) > 2}:
        return None                    # "North America" and "Americas - North"
    return None if SequenceMatcher(None, x, y).ratio() >= 0.8 else False      # "canceled" and "cancelled"


def _held(f: Filter, wanted: list) -> tuple[str, str]:
    """(outcome, relation) of one condition against the values the certified figure keeps."""
    if f.op == "not in":
        told = [_same(a, b) for a in f.values for b in wanted]
        return ("different", "negated") if True in told else ("cannot_tell", "none")      # there may be no other value than these
    if f.op != "in":
        return "cannot_tell", "none"
    hits = [[_same(a, b) if not (f.any_case and isinstance(a, str) and isinstance(b, str)) else a.lower() == b.lower() for a in f.values] for b in wanted]
    if all(True in h for h in hits):
        return ("same", "none") if len(f.values) == len(wanted) else ("different", "wider")
    if any(None in h for h in hits):
        return "cannot_tell", "none"
    return "different", "narrower" if any(True in h for h in hits) else "other"


def _filters(v: Value, route: CertifiedRoute) -> tuple[list[Part], list[Filter]]:
    """(the compared conditions, the conditions nothing in the route accounts for and that could stand for something else)."""
    left, out = [f for f in v.filters if not _harmless(f, v)], []
    if "filter" in v.unknown or v.mixed:
        return [Part("filter", expected=_label(route), why=v.unknown.get("filter", "mixed_conditions"))], []
    already = {_name(k): x for k, x in (route.already or {}).items()}
    kept = lambda f: already.get(_name(f.column)) if f.ref == v.owner else None  # noqa: E731
    left = [f for f in left if kept(f) is None or not _adds_nothing(f, kept(f))]
    segment = route.segment if "segment" not in route.unknown else None
    for column, value in (route.filters or {}).items():
        wanted = list(value) if isinstance(value, (list, tuple, set, frozenset)) else [value]
        is_segment = "segment" if segment and any(_same(segment, x) for x in wanted) else None
        mine = [f for f in left if _name(f.column) == _name(column)]
        if not mine and _name(column) in already:       # the view may see to it
            sure = already[_name(column)] is not None and [already[_name(column)]] == wanted
            out.append(Part("filter", "same" if sure else "cannot_tell", expected=column, why=None if sure else "the_view_may_apply_it"))
        elif not mine and (coded := [f for f in left if any(_same(a, b) is not False for a in f.values for b in wanted)]):      # the same condition on another column?
            left = [f for f in left if f not in coded]
            out.append(Part("filter", expected=column, found=coded[0].column, why="other_column"))
        elif not mine:
            out.append(Part("filter", "different", "missing", column, why=is_segment))
        for f in mine:
            left.remove(f)
            outcome, relation = _held(f, wanted)
            if relation == "wider" and any(g is not f and g.op not in ("in", "null", "notnull") for g in mine):
                outcome, relation = "cannot_tell", "none"      # another condition on the column may keep just the right value of these
            out.append(Part("filter", outcome, relation, column, column, why=is_segment or "value" if outcome == "different" else None if outcome == "same" else "may_change_nothing" if f.op == "not in" else "spelling"))
    if segment and not any(_same(segment, x) for value in (route.filters or {}).values() for x in (value if isinstance(value, (list, tuple, set, frozenset)) else [value])):
        tried = [(f, *_held(f, [segment])) for f in left if f.op in ("in", "not in")]
        tried.sort(key=lambda t: t[2] != "wider" or not any(_same(x, segment) for x in t[0].values))
        if tried and tried[0][2] == "wider" and any(_same(x, segment) for x in tried[0][0].values):
            tried[0] = (tried[0][0], "different", "wider")
        best = next((t for want in (("same",), ("different", "negated"), ("cannot_tell",)) for t in tried if t[1:1 + len(want)] == want), None)
        texts = [t for t in tried if t[0].op == "in" and all(isinstance(x, str) for x in t[0].values) and not periods.timely(t[0].column, t[0].values)]
        if best is None and len(texts) == 1:      # one other value where the segment should be
            best = texts[0]
        if best and best[1] == "same":            # the right value, on a column the route does not name
            left.remove(best[0])
            out.append(Part("filter", found=best[0].column, why="segment_column_not_stated"))
        elif best:
            left.remove(best[0])
            out.append(Part("filter", best[1], best[2], None, best[0].column, why="segment"))
        elif any(f.op in ("other", "notother", "like", "notlike", "semi", "anti") for f in left) or any(r not in v.optional and not _stated(v.refs[r], route) for r in v.refs if r != v.owner):
            out.append(Part("filter", why="condition_not_compared"))      # the segment may be hidden in it, or in the rows of the other table
        else:
            out.append(Part("filter", "different", "missing", why="segment"))
    silent = {"filters", "segment"} & set(route.unknown)
    for f in left:
        if silent or f.op in ("notnull", "semi", "like") or _version(f, v) or f.ref == v.owner and _name(f.column) in already and (kept(f) is None or _held(f, [kept(f)])[0] == "cannot_tell"):
            out.append(Part("filter", found=f.column or None, why="not_known" if silent else "may_change_nothing"))
        elif f.op != "null" and _timely(f, v):
            out.append(Part("filter", found=f.column, why="may_be_the_period"))
        else:
            out.append(Part("filter", "different", "extra", None, f.column or None))
    if silent and all(p.why != "not_known" for p in out):       # the segment may be right and another condition missing: nobody can say
        out.append(Part("filter", why="not_known"))
    return out or [Part("filter", "same")], [f for f in left if f.op not in ("null", "notnull")]


def _adds_nothing(f: Filter, value) -> bool:
    """A condition on what a certified view keeps already, that lets that value through."""
    if f.op == "notnull":
        return not f.values
    if f.op == "not in":
        return all(_same(x, value) is False for x in f.values)
    return _held(f, [value]) in (("same", "none"), ("different", "wider"))


def _label(route: CertifiedRoute) -> str | None:
    return next(iter(route.filters), None) if route.filters else None


def _harmless(f: Filter, v: Value) -> bool:
    """An aggregate over a column skips its empty rows anyway, a sum does not notice a zero, and a day inside a period is not empty."""
    if f.ref != v.owner:
        return False
    if f.op == "notnull" and not f.values and f.column.lower() == v.dated_on and v.dated_by == v.owner and v.period and v.period != (periods.ALL,) and not v.mixed:
        return True
    return v.measure == ("col", f.column.lower()) and (f.op == "notnull" and not f.values or v.aggregate == "sum" and f.op == "not in" and f.values == {0})


def _version(f: Filter, v: Value) -> bool:
    """A condition on a joined table that only picks the current version of its rows."""
    return f.ref != v.owner and (bool(_CURRENT & set(periods.words(f.column))) or (f.op == "null" and periods.words(f.column)[-1:] in (["to"], ["end"], ["date"], ["at"])))


def _join(v: Value, route: CertifiedRoute, repeats: dict, under_a_view: bool = False) -> Part:
    others = [r for r in v.refs if r != v.owner]
    if "join" in v.unknown:
        return Part("join", relation="fan_out_possible" if others else "none", found=next((t for t in v.tables if t), None), why=v.unknown["join"])
    joins = [j if isinstance(j, dict) else {"table": j} for j in route.joins or []]
    left_out = next((j["table"] for j in joins if not j.get("optional") and not any(_table(v.refs[r], j["table"]) for r in others)), None)
    if left_out:
        return Part("join", expected=left_out, why="certified_join_left_out")
    if under_a_view and "joins" in route.unknown:       # the view joins something, and what was not read
        return Part("join", relation="fan_out_possible" if others else "none", why="not_known")
    seen, waiting, doubt = {v.owner}, list(others), None
    while waiting:
        ready = [r for r in waiting if any({a[0], b[0]} & seen and r in (a[0], b[0]) for a, b in v.edges)] or waiting[:1]
        r = ready[0]
        waiting.remove(r)
        table, known = v.refs[r], _stated(v.refs[r], route)
        links = [(side, other) for a, b in v.edges for side, other in ((a, b), (b, a)) if side[0] == r and other[0] in seen]
        keys = {side[1] for side, _ in links if side[2] is True} | {c for x, c in v.pinned if x == r}
        seen.add(r)
        its = _columns(known, "keys", "on")
        rows = 1 if its and its <= keys else _rows_per_key(table, keys, route.unique_keys or {}, repeats)
        picked = any(f.ref == r and _version(f, v) for f in v.filters)
        if v.aggregate in SAME_ROWS:
            rows = 1
        outer = r in v.optional and r != v.dated_by
        if rows is True and not picked:
            return Part("join", "different", "fan_out", found=table)
        if rows != 1:
            doubt = doubt or Part("join", relation="fan_out_possible", found=table, why="key_not_known")
        elif outer:
            # One row at most, and none is dropped. Only a certified join that does drop rows is another one.
            if known and not known.get("optional") and known.get("kind") != "left":
                doubt = doubt or Part("join", relation="extra", found=table, why="may_keep_more_rows")
        elif not (known or r == v.dated_by or any(f.ref == r for f in v.filters)) or links and not _right_key(links, known, table, v):
            # A row with no match is dropped. A lookup promises a match on its own key only: not on another, nor on one condition more.
            doubt = doubt or Part("join", relation="extra", found=table, why="may_drop_rows" if not known else "other_join_key")
    return doubt or Part("join", "same")


def _columns(known: dict | None, *names: str) -> set:
    said = next((known[n] for n in names if known.get(n)), None) if known else None
    return {_name(c) for c in ([said] if isinstance(said, str) else said or [])}


def _right_key(links: list, known: dict | None, table: str | None, v: Value) -> bool:
    """Is the join on the columns the lookup is meant to be joined on? The route says so with `on`. Without it only a name
    can: `customer_id` leads to the key `id` or `customer_id` of customers; `id`, `order_id` and `parent_customer_id` do not."""
    its, ours = _columns(known, "keys", "on"), _columns(known, "on")
    if its and {side[1] for side, _ in links} != its or any(side[2] is not True for side, _ in links):
        return False
    if any(periods.role(side[1]) in ("date", "ts") for side, _ in links):      # a calendar: joined on the day the period is on, and on nothing else
        return len(links) == 1 and bool(links[0][1][2]) and (ours == {links[0][1][1]} or v.dated_on is not None and periods.event(links[0][1][1]) == periods.event(v.dated_on))
    if ours:
        return {other[1] for _, other in links} == ours and all(other[2] is True for _, other in links)
    return len(links) == 1 and links[0][1][2] is True and _leads_to(links[0][1][1], links[0][0][1], table)


def _leads_to(column: str, key: str, table: str | None) -> bool:
    stem = lambda w: re.sub(r"(?:ies|y)$", "i", w) if w.endswith(("ies", "y")) else w[:-1] if w.endswith("s") else w  # noqa: E731
    ids = {"id", "key", "code", "no", "number", "sk", "nbr", "num", "cd", "fk"}
    of = lambda name: [stem(w) for w in periods.words(name) if w not in ids]  # noqa: E731
    mine, theirs = of(column), of(key)
    named = [w for w in of((table or "").split(".")[-1]) if w not in {"dim", "fact", "tbl", "ref", "lkp", "lookup", "vw", "view", "master"}]
    return bool(mine) and mine == (theirs or named)


def _rows_per_key(table: str | None, keys: set, unique: dict, repeats: dict):
    """1: at most one row per key. True: known to be more. None: not known."""
    for t, cols in unique.items():
        if _table(table, t):
            sets = [cols] if cols and not isinstance(cols[0], (list, tuple, set)) else list(cols or [])
            sets = [{_name(c) for c in s} for s in sets]
            if any(s and s <= keys for s in sets):
                return 1
            if sets and all(keys < s for s in sets):       # part of a key never identifies a row on its own
                return True
    for (t, cols), n in repeats.items():
        if _table(table, t) and {_name(c) for c in cols} <= keys and n == 1:
            return 1
        if _table(table, t) and {_name(c) for c in cols} == keys and n and n > 1:
            return True
    return None


def _grain(v: Value, route: CertifiedRoute) -> Part:
    if "grain" in v.unknown:
        return Part("grain", why=v.unknown["grain"])
    if not v.keys:
        return Part("grain", "same") if "grain" not in route.unknown else Part("grain", why="not_known")
    cols = [c for k in v.keys for c in periods.columns(k)]
    found = cols[0][2] if cols else None
    if "grain" in route.unknown:
        return Part("grain", found=found, why="not_known")
    if {"filter", "window"} & set(v.unknown):      # a condition that was not read may hold the group to one value
        return Part("grain", found=found, why="condition_not_read")
    return Part("grain", "different", "extra", None, found)


def _rows(v: Value) -> Part:
    if v.rows.get("repeated"):
        return Part("rows", "different", "fan_out")
    if "rows" in v.unknown:
        return Part("rows", why=v.unknown["rows"])
    limit = v.rows.get("limit")
    if v.rows.get("sample") or (v.aggregate and limit is not None and 0 < limit <= 1000):      # a limit on rows before they are added up
        return Part("rows", "different", "narrower")
    if v.rows:
        return Part("rows", why=next(iter(v.rows)))
    return Part("rows", "same")
