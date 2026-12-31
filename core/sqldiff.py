"""A query's shape against the certified route, one part at a time.

Every part is `same`, `different` or `cannot_tell`. `different` is said only when both sides are known and cannot mean the
same; everything short of that is `cannot_tell`, with the reason in `why`. Every difference is returned, not just the first.

What the route has to say:
  - `source`, `measure`, `aggregate` and `window` left None are not known, so that part cannot be told.
  - `measure` is a column of `source`, or an expression over its columns. A business name that is not a column belongs in `unknown`.
  - Empty `filters` and no `segment` mean the certified figure has no other condition, unless `unknown` names `filters` or `segment`.
  - `joins` names the tables the certified figure joins: a table name, or {"table": name, "keys": [columns], "optional": True}.
    `optional` is a lookup that may be joined or left out: every row has a match in it, so it changes nothing.
  - `time_column`, when the route has it, is the column the certified period is on. Without it a period on a column that dates
    another event (shipping, payment, creation) cannot be told, and any other date column is taken to be the right one.
  - The certified figure is one number. When it is a breakdown, `unknown` names `grain`.
"""
from __future__ import annotations

from dataclasses import dataclass

from core import periods, sqlshape
from core.platform import CertifiedRoute, Interval
from core.sqlshape import Filter, QueryShape, Value

PARTS = ("source", "measure", "aggregate", "window", "filter", "join", "grain", "rows", "agent")
OUTCOMES = ("same", "different", "cannot_tell")
LEAD = ("agent", "source", "measure", "aggregate", "window", "filter", "join", "grain", "rows")
SAME_ROWS = ("max", "min", "count_distinct", "sum_distinct", "avg_distinct")      # a repeated row does not change these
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


def _figure(alts: list[Value], shape: QueryShape, route: CertifiedRoute, repeats: dict) -> list[Part]:
    if len(alts) > 1:
        # An unqualified column belongs to one of several tables. The route says its measure is a column of its source, and a
        # statement that ran cannot have it in two of them, so then it is that table's.
        wanted, near = _measure(route), [v for v in alts if len(v.tables) == 1 and _table(v.tables[0], route.source) is True]
        if len(near) == 1 and wanted and wanted[1] == alts[0].measure:
            alts = near
    if len(alts) == 1:
        return _value(alts[0], shape, route, repeats)
    return _agree([_value(v, shape, route, repeats) for v in alts])


def _value(v: Value, shape: QueryShape, route: CertifiedRoute, repeats: dict) -> list[Part]:
    source = _source(v, route)
    if not v.tables and not v.refs:      # the figure comes from something that was not read, so nothing else was either
        return [Part(name, why=next(iter(v.unknown.values()), "not_read")) for name in PARTS[:-1]]
    return [source, _measured(v, shape, route, source), _aggregate(v, route), _window(v, shape, route), *_filters(v, route), _join(v, route, repeats),
            _grain(v, route), _rows(v)]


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
    """(aggregate the measure names itself or None, expression). A bare `*` or nothing beside a count is every row."""
    if route.measure and "measure" not in route.unknown:
        return (None, sqlshape.NONE) if route.measure.strip() == "*" else sqlshape.expression(route.measure)
    return (None, sqlshape.NONE) if _func(route) == "count" and "measure" not in route.unknown else None


def _func(route: CertifiedRoute) -> str | None:
    f = _name(route.aggregate)
    if not f and route.measure and "measure" not in route.unknown:
        f = (sqlshape.expression(route.measure) or (None,))[0] or ""
    return None if not f or "aggregate" in route.unknown else _AGGREGATES.get(f, f)


def _cols(e: tuple) -> set:
    return {x[1] for x in sqlshape._walk(e) if x and x[0] == "col"}


def _measured(v: Value, shape: QueryShape, route: CertifiedRoute, source: Part) -> Part:
    wanted = _measure(route)
    one = lambda e: next(iter(_cols(e))) if len(_cols(e)) == 1 else "all_rows" if e == sqlshape.NONE else "expression"  # noqa: E731
    p = Part("measure", expected=route.measure or (one(wanted[1]) if wanted else None), found=one(v.measure))
    if wanted is None:
        p.why = "not_known"
    elif "measure" in v.unknown and not (v.unknown["measure"] == "rounded" and v.measure != wanted[1]):
        p.why = v.unknown["measure"]
    elif source.outcome != "same":
        p.why = "other_source"        # a column of another table: its name proves nothing either way
    elif v.measure == wanted[1]:
        p.outcome = "same"
    elif v.aggregate == _func(route) == "count" and sqlshape.NONE in (v.measure, wanted[1]) and len(cols := _cols(v.measure) | _cols(wanted[1])) == 1:
        # Counting a column skips its empty rows, and a column that identifies the row has none.
        if _rows_per_key(route.source, {_name(c) for c in cols}, route.unique_keys or {}, {}) == 1:
            p.outcome = "same"
        else:
            p.why = "may_skip_empty_rows"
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
    elif v.aggregate == wanted:
        p.outcome = "same"
    elif wanted == "measure" or {v.aggregate, wanted} in ({"count_distinct", "approx_count_distinct"}, {"any_value", "first"}, {"any_value", "last"}, {"first", "last"}, {"median", "percentile"}) \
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
    p.found_window = periods.as_interval(v.period[0]) if len(v.period) == 1 and not v.mixed else None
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
        stated = getattr(route, "time_column", None)
        if p.outcome == "same" and v.dated_on and (_name(stated) != v.dated_on if stated and v.dated_by == v.owner else periods.other_event(v.dated_on)):
            p.outcome, p.why = "cannot_tell", "other_date_column"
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
    """Two values of a condition. None when they may be one value spelled two ways: another case, a code, a yes or no."""
    number = lambda x: isinstance(x, (int, float)) and not isinstance(x, bool)  # noqa: E731
    if (type(a) is type(b) or number(a) and number(b)) and a == b:
        return True
    if type(a) is not type(b) and not (number(a) and number(b)):
        return None
    if not isinstance(a, str):
        return False
    x, y = ("".join(ch for ch in v.lower() if ch.isalnum()) for v in (a, b))
    return None if x.startswith(y) or y.startswith(x) else False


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


def _filters(v: Value, route: CertifiedRoute) -> list[Part]:
    if "filter" in v.unknown or v.mixed:
        return [Part("filter", expected=_label(route), why=v.unknown.get("filter", "mixed_conditions"))]
    left, out = [f for f in v.filters if not _harmless(f, v)], []
    for column, value in (route.filters or {}).items():
        wanted = list(value) if isinstance(value, (list, tuple, set, frozenset)) else [value]
        mine = [f for f in left if _name(f.column) == _name(column)]
        if not mine and (coded := [f for f in left if any(_same(a, b) is not False for a in f.values for b in wanted)]):      # the same condition on another column?
            left = [f for f in left if f not in coded]
            out.append(Part("filter", expected=column, found=coded[0].column, why="other_column"))
        elif not mine:
            out.append(Part("filter", "different", "missing", column))
        for f in mine:
            left.remove(f)
            outcome, relation = _held(f, wanted)
            out.append(Part("filter", outcome, relation, column, column, why="value" if outcome == "different" else None if outcome == "same" else "may_change_nothing" if f.op == "not in" else "spelling"))
    if route.segment and "segment" not in route.unknown and not any(_same(route.segment, x) for x in (route.filters or {}).values()):
        tried = [(f, *_held(f, [route.segment])) for f in left if f.op in ("in", "not in")]
        tried.sort(key=lambda t: t[2] != "wider" or not any(_same(x, route.segment) for x in t[0].values))
        if tried and tried[0][2] == "wider" and any(_same(x, route.segment) for x in tried[0][0].values):
            tried[0] = (tried[0][0], "different", "wider")
        best = next((t for want in (("same",), ("different", "negated"), ("cannot_tell",)) for t in tried if t[1:1 + len(want)] == want), None)
        texts = [t for t in tried if t[0].op == "in" and all(isinstance(x, str) for x in t[0].values)]
        if best is None and len(texts) == 1:      # one other value where the segment should be
            best = texts[0]
        if best:
            left.remove(best[0])
            out.append(Part("filter", best[1], best[2], None, best[0].column, why="segment"))
        elif any(f.op in ("other", "notother", "like", "notlike", "semi", "anti") for f in left):
            out.append(Part("filter", why="condition_not_compared"))      # the segment may be hidden in it
        else:
            out.append(Part("filter", "different", "missing", why="segment"))
    silent = {"filters", "segment"} & set(route.unknown)
    for f in left:
        if silent or f.op in ("notnull", "semi", "like") or _version(f, v):
            out.append(Part("filter", found=f.column or None, why="not_known" if silent else "may_change_nothing"))
        else:
            out.append(Part("filter", "different", "extra", None, f.column or None))
    if silent and not out:
        out.append(Part("filter", why="not_known"))
    return out or [Part("filter", "same")]


def _label(route: CertifiedRoute) -> str | None:
    return next(iter(route.filters), None) if route.filters else None


def _harmless(f: Filter, v: Value) -> bool:
    """An aggregate over a column skips its empty rows anyway, and a sum does not notice a zero."""
    if v.measure != ("col", f.column.lower()) or f.ref != v.owner:
        return False
    return f.op == "notnull" or (v.aggregate == "sum" and f.op == "not in" and f.values == {0})


def _version(f: Filter, v: Value) -> bool:
    """A condition on a joined table that only picks the current version of its rows."""
    return f.ref != v.owner and (bool(_CURRENT & set(periods.words(f.column))) or (f.op == "null" and periods.words(f.column)[-1:] in (["to"], ["end"], ["date"], ["at"])))


def _join(v: Value, route: CertifiedRoute, repeats: dict) -> Part:
    others = [r for r in v.refs if r != v.owner]
    if "join" in v.unknown:
        return Part("join", relation="fan_out_possible" if others else "none", found=next((t for t in v.tables if t), None), why=v.unknown["join"])
    joins = [j if isinstance(j, dict) else {"table": j} for j in route.joins or []]
    stated = lambda t: next((j for j in joins if _table(t, j.get("table"))), None)  # noqa: E731
    left_out = next((j["table"] for j in joins if not j.get("optional") and not any(_table(v.refs[r], j["table"]) for r in others)), None)
    if left_out:
        return Part("join", expected=left_out, why="certified_join_left_out")
    seen, waiting, doubt = {v.owner}, list(others), None
    while waiting:
        ready = [r for r in waiting if any({a[0], b[0]} & seen and r in (a[0], b[0]) for a, b in v.edges)] or waiting[:1]
        r = ready[0]
        waiting.remove(r)
        table = v.refs[r]
        keys = {side[1] for a, b in v.edges for side, other in ((a, b), (b, a)) if side[0] == r and other[0] in seen and side[2]} | {c for x, c in v.pinned if x == r}
        seen.add(r)
        known = stated(table)
        if known and known.get("keys") and {_name(c) for c in known["keys"]} <= keys:
            continue
        rows = _rows_per_key(table, keys, route.unique_keys or {}, repeats)
        picked = any(f.ref == r and _version(f, v) for f in v.filters)
        if v.aggregate in SAME_ROWS:
            rows = 1
        if rows is True and not picked:
            return Part("join", "different", "fan_out", found=table)
        if rows != 1:
            doubt = doubt or Part("join", relation="fan_out_possible", found=table, why="key_not_known")
        elif not known and r not in v.optional and r != v.dated_by and not any(f.ref == r for f in v.filters):
            # One row at most, but a row with no match is dropped. Nothing on this table was asked for, so nothing shows it matters.
            doubt = doubt or Part("join", relation="extra", found=table, why="may_drop_rows")
    return doubt or Part("join", "same")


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
