"""What a SQL statement reads, as a typed shape: where its figure comes from, how it is added up, over which period,
with which conditions, joins and groups.

The statement is parsed by a real parser (sqlglot, Databricks dialect) and then followed from the figure back to the
tables, through aliases, subqueries, WITH parts and UNION ALL. It is never run.

One rule holds everywhere: only syntax this module knows is read. A function, a clause or an argument it does not know
marks the field it touches as unknown, with a reason from a closed list. The rest of the statement is still read.
`quality` is `exact` only when every part of the statement was read. A field can still be in doubt then, because the
statement itself does not settle it (`DOUBTS`): two date columns, a figure that is not added up.

Two things are taken for granted, because no statement can show them: a column named like a date (`order_date`) holds
days, not moments; and a table written without its catalog or schema is the one of that name the session would find.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field, replace
from fractions import Fraction
from functools import lru_cache

import sqlglot
from sqlglot import exp

from core import periods
from core.periods import CannotTell, NotTime, columns, unknown
from core.platform import Interval

QUALITY = ("exact", "partial", "unreadable")
FIELDS = ("source", "measure", "aggregate", "window", "filter", "join", "grain", "rows")
# Read in full, and still not settled by the statement alone. These leave a field unknown without making the reading partial.
DOUBTS = {"date_of_another_table", "several_time_columns", "bookkeeping_date", "date_or_timestamp", "no_aggregate", "several_aggregates", "arithmetic_on_total", "rounded",
          "older_version", "union_branches", "always_false", "nested_aggregate", "narrow_cast", "distinct_rows", "date_moved", "file_path"}
MAX_CHARS, MAX_SELECTS, MAX_CASES = 40_000, 200, 96
logging.getLogger("sqlglot").disabled = True      # its warnings quote the statement, and a statement can hold personal data

_PLAIN_NAME = re.compile(r"[A-Za-z0-9_$\-]+")
TRUE, FALSE, NONE = ("true",), ("false",), ("none",)
RATE = ("rate",)                                        # the average of a yes or no is the share of rows that say yes


@dataclass(frozen=True)
class Filter:
    """One condition that is not about time. `op`: in, not in, <, <=, >, >=, null, notnull, like, notlike, semi, anti, other, notother."""
    ref: object
    column: str
    op: str
    values: frozenset = frozenset()
    any_case: bool = False
    under: frozenset = field(default=frozenset(), compare=False)      # what was taken off the column before it was compared: case, trim, a cast. Spellings that only differ in that pass alike


@dataclass
class Value:
    """One figure a statement returns, seen from the table its rows come from."""
    owner: object = None                                # the row source the figure is added up over
    refs: dict = field(default_factory=dict)            # row source -> table name, None when it is not a named table
    tables: list = field(default_factory=list)          # the tables the figure itself is taken from
    aggregate: str | None = None
    measure: tuple = NONE                               # the expression added up
    period: tuple = ()                                  # the sets of moments the conditions may stand for (periods.readings)
    mixed: bool = False                                 # an OR lets some rows past the period
    filters: list = field(default_factory=list)
    edges: list = field(default_factory=list)           # ((source, column), (source, column)) that a join sets equal
    optional: set = field(default_factory=set)          # sources joined with an outer join: they cannot remove rows
    pinned: set = field(default_factory=set)            # (source, column) held to one constant, in the rows or in what is joined to them
    held: dict = field(default_factory=dict)            # (source, column) -> what was taken off it (Filter.under) before it was held to one constant in every row
    dated_by: object = None                             # the row source whose column the period is on
    dated_on: str | None = None                         # the column of the figure's own rows that the period is on
    dated_as: str | None = None                         # the calendar's column, when the period is on a calendar joined to that one
    label: tuple | None = None                          # (row source, name) the period goes by (`period = 'last_30_days'`), when that alone sets it
    loose: list = field(default_factory=list)           # conditions that hold in one branch of an OR only
    divisor: object = 1                                 # what the total was divided by before it was shown
    keys: list = field(default_factory=list)            # what the figure is still split by
    rows: dict = field(default_factory=dict)            # limit, sample, distinct, having, qualify, repeated
    unknown: dict = field(default_factory=dict)         # field -> reason: not read, or in doubt


@dataclass
class QueryShape:
    """`quality` says how far the shape may be trusted: only `exact` can clear or accuse on its own."""
    quality: str = "unreadable"
    reasons: list = field(default_factory=list)
    tables: list = field(default_factory=list)
    lineage: dict = field(default_factory=dict)         # output column -> the source columns its value comes from
    aggregates: list = field(default_factory=list)
    window: Interval | None = None
    filters: dict = field(default_factory=dict)         # column -> value, or a list of values. Literals: never copy them into a finding
    joins: list = field(default_factory=list)
    flags: list = field(default_factory=list)
    values: list = field(default_factory=list)          # one entry per figure: its Values, one per table an unqualified column may belong to
    periods: list = field(default_factory=list)         # what the statement compares a period column with, as written. Literals: echo only what periods.named allows
    renames: list = field(default_factory=list)         # (new name, expression) for every AS
    today: object = None
    odd: set = field(default_factory=set, repr=False)               # names written with spaces or signs: text somebody typed, not to be repeated


@dataclass
class Join:
    kind: str           # left | full
    right: set
    on: list


@dataclass
class Rel:
    """Rows on their way to the figure."""
    refs: dict = field(default_factory=dict)
    where: list = field(default_factory=list)
    joins: list = field(default_factory=list)
    cols: dict = field(default_factory=dict)
    open: list = field(default_factory=list)            # sources whose columns are all visible under their own names
    out: list = field(default_factory=list)
    level: str = "rows"                                 # rows | grouped | one (exactly one row)
    keys: list = field(default_factory=list)
    rows: dict = field(default_factory=dict)
    unknown: dict = field(default_factory=dict)
    parts: list | None = None                           # the branches of a UNION ALL
    merged: bool = False                                # an aggregate over all branches: one value, not a list of rows
    names: dict = field(default_factory=dict)           # of a join in brackets: the names of its tables, which can still be used outside
    apart: list = field(default_factory=list)           # one-row subqueries that only stand side by side: each figure belongs to one of them


class Grouped(dict):
    """The names a HAVING may use. After a GROUP BY a name that is not a group can only be one given in the SELECT."""


class Refused(Exception):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def _set(node, *known) -> set:
    """The arguments of a syntax node that are filled in and not in `known`."""
    return {k for k, v in node.args.items() if v and k not in known}


_FORMATS_OF_FILES = {"csv", "parquet", "json", "delta", "orc", "avro", "text", "xml", "binaryfile", "iceberg", "excel"}


def _is_path(parts: list) -> bool:
    return any(c in p for p in parts for c in "/\\:@") or (len(parts) == 2 and parts[0].lower() in _FORMATS_OF_FILES and not parts[1].replace("_", "").isalnum())


def _walk(e):
    if isinstance(e, tuple):
        yield e
        for x in e:
            yield from _walk(x)


def _has_agg(e) -> bool:
    return any(x and x[0] in ("agg", "nest") for x in _walk(e))


_WIDE = {"DOUBLE", "FLOAT", "DECIMAL", "BIGDECIMAL"}
_PURE = {exp.Lower: "lower", exp.Upper: "upper", exp.Trim: "trim", exp.Abs: "abs", exp.Mod: "mod", exp.Bracket: "item", exp.JSONExtract: "path", exp.ArrayContains: "contains",
         exp.Length: "length", exp.IntDiv: "div", exp.Floor: "floor", exp.Ceil: "ceil", exp.Concat: "concat", exp.DPipe: "concat", exp.RegexpLike: "regexp", exp.Coalesce: "coalesce", exp.Nullif: "nullif"}
_DATE_PARTS = {exp.Year: "year", exp.Month: "month", exp.Quarter: "quarter", exp.Day: "day", exp.DayOfMonth: "day", exp.DayOfWeek: "dayofweek", exp.WeekOfYear: "weekofyear", exp.DayOfYear: "dayofyear"}
_AGGS = {exp.Sum: "sum", exp.Avg: "avg", exp.Min: "min", exp.Max: "max", exp.Count: "count", exp.Median: "median", exp.ApproxDistinct: "approx_count_distinct", exp.AnyValue: "any_value",
         exp.First: "first", exp.Last: "last", exp.Stddev: "stddev", exp.Variance: "variance", exp.ArrayAgg: "collect_list"}
_NAMED_AGGS = {"try_sum": "sum", "try_avg": "avg", "mean": "avg", "measure": "measure", "std": "stddev", "mode": "mode", "first_value": "first", "last_value": "last"}
_OPS = {exp.EQ: "=", exp.NEQ: "<>", exp.LT: "<", exp.LTE: "<=", exp.GT: ">", exp.GTE: ">=", exp.NullSafeEQ: "="}
_NEGATED = {"=": "<>", "<>": "=", "<": ">=", ">=": "<", ">": "<=", "<=": ">"}
_FORMATS = {"%Y", "%m", "%-m", "%d", "%-d", "%B", "%b"}


class Reader:
    def __init__(self):
        self.sources, self.selects = 0, 0
        self.renames: list = []
        self.filter_tables: list = []
        self.periods: list = []

    # ---- rows ------------------------------------------------------------------------------------
    def query(self, node, env: dict) -> Rel:
        self.selects += 1
        if self.selects > MAX_SELECTS:
            raise Refused("too_large")
        if isinstance(node, exp.Subquery):
            if _set(node, "this", "alias"):
                return self.lost("unknown_syntax")
            return self.query(node.this, env)
        env = self.names(node, env)
        if isinstance(node, exp.Union):
            left, right = self.query(node.this, env), self.query(node.expression, env)
            if type(node) is not exp.Union or node.args.get("distinct") or _set(node, "this", "expression", "distinct", "with_", "order"):
                return self.lost("set_operation", left, right)
            parts = [p for r in (left, right) for p in (r.parts if r.parts and not r.merged else [r])]
            stars = all(len(p.open) == 1 and not p.out and not p.cols for p in parts)      # SELECT * from one table in every branch: each keeps its own names
            if not stars and any(p.merged or len(p.out) != len(parts[0].out) or p.open for p in parts):
                return self.lost("set_operation", left, right)
            names = [n for n, _ in parts[0].out]
            for p in parts:
                p.out = [(n, e) for n, (_, e) in zip(names, p.out)]
                p.cols = {n.lower(): e for n, e in p.out}
            return Rel(out=parts[0].out, cols=parts[0].cols, level="union", parts=parts)
        if isinstance(node, exp.Select):
            return self.select(node, env)
        if isinstance(node, exp.Table):
            return self.table(node, env)[0]
        return self.lost("unknown_syntax")

    def lost(self, reason: str, *rels) -> Rel:
        """Rows that could not be followed. The tables are still known."""
        out = Rel(unknown=dict.fromkeys(FIELDS, reason))
        for r in rels:
            for x in [r, *(r.parts or [])]:
                out.refs |= x.refs
        out.open = list(out.refs)
        return out

    def names(self, node, env: dict) -> dict:
        with_ = node.args.get("with_")
        if not with_:
            return env
        env = dict(env)
        for cte in with_.expressions:
            alias = cte.args.get("alias")
            env[alias.name.lower()] = (None if with_.args.get("recursive") else cte.this, dict(env), [c.name for c in alias.args.get("columns") or []])
        return env

    def table(self, node, env: dict) -> tuple[Rel, list[str]]:
        """One row source and the names it can be called by."""
        alias = node.args.get("alias")
        given = [alias.name] if alias is not None and isinstance(alias.args.get("this"), exp.Identifier) else []
        renamed = [c.name for c in alias.args.get("columns") or []] if alias is not None else []
        if isinstance(node, exp.Table):
            if not isinstance(node.this, exp.Identifier):
                fn = node.this.name.upper() if isinstance(node.this, exp.Anonymous) else ""
                if fn == "IDENTIFIER":
                    r = self.base(None)
                    r.unknown = {"source": "dynamic_table"}
                    return r, given
                return self.made_up("table_function"), given
            parts = [p.name for p in node.parts]
            if len(parts) == 1 and parts[0].lower() in env:
                tree, scope, cols = env[parts[0].lower()]
                r = self.lost("recursive_query") if tree is None else self.query(tree, scope)
                r = self.rename(r, renamed or cols)
                names = given or parts
            else:
                r = self.base(".".join(parts))
                if _is_path(parts):       # a file read by its path: the path can hold anything, a person's name too, so it is kept nowhere
                    r = self.base(None)
                    r.unknown = {"source": "file_path"}
                if renamed:
                    r = self.lost("unknown_syntax", r)
                names = given or [".".join(parts[i:]) for i in range(len(parts))]
            odd = _set(node, "this", "db", "catalog", "alias", "joins", "sample", "version")
            if odd or (alias is not None and not given and alias.args.get("this")):
                r = self.lost("unknown_syntax", r)
            if node.args.get("version"):
                r.unknown = {**r.unknown, "source": "older_version"}
            if node.args.get("sample"):
                r.rows["sample"] = True
            if node.args.get("joins"):
                return self.bracketed([(r, names)], node.args["joins"], env), []
            return r, names
        if isinstance(node, exp.Subquery):
            inner = node.this
            if isinstance(inner, exp.Table) and not given and not _set(node, "this"):
                return self.table(inner, env)
            r = self.query(inner, self.names(node, env))
            if _set(node, "this", "alias", "with_", "sample"):
                r = self.lost("unknown_syntax", r)
            if node.args.get("sample"):
                r.rows["sample"] = True
            return self.rename(r, renamed), given
        if isinstance(node, exp.Values):
            return self.made_up("values"), given
        return self.made_up("table_function" if isinstance(node, exp.Lateral) else "unknown_syntax"), given

    def bracketed(self, sources: list, joins: list, env: dict) -> Rel:
        """`(orders o JOIN customers c ON ...)`: one set of rows, and `o` and `c` are known outside too."""
        r, scope = self.joined(sources, joins, [], env)
        r.names = {n: x for n, x in scope.items() if not n.startswith("\0")}
        return r

    def base(self, name: str | None) -> Rel:
        self.sources += 1
        return Rel(refs={self.sources: name}, open=[self.sources])

    def made_up(self, reason: str) -> Rel:
        """Rows made by a function: how many is not known, so what they do to a join is not either."""
        r = self.base(None)
        r.unknown = {"join": reason}
        return r

    def rename(self, r: Rel, names: list) -> Rel:
        if not names:
            return r
        if len(names) != len(r.out) or r.parts:
            return self.lost("unknown_syntax", r)
        r.out = [(n, e) for n, (_, e) in zip(names, r.out)]
        self.renames += r.out
        r.cols, r.open = {n.lower(): e for n, e in r.out}, []
        return r

    def joined(self, sources: list, joins: list, laterals: list, env: dict) -> tuple[Rel, dict]:
        """All the sources of one FROM as one set of rows, and the names they go by."""
        scope: dict = {}
        shared: set = set()

        def add(r, names):
            for n, x in [*((n.lower(), r) for n in names), *(r.names.items() if not names else ())]:
                scope[n] = None if n in scope else x
        for r, names in sources:
            add(r, names)
        parts = [r for r, _ in sources]
        for lat in laterals:
            r = self.made_up("explode")
            alias = lat.args.get("alias")
            r.cols = {c.name.lower(): ("unk", "explode") for c in (alias.args.get("columns") or [] if alias else [])}
            r.open = []
            add(r, [alias.name] if alias and alias.name else [])
            parts.append(r)
        out = parts[0] if len(parts) == 1 else None
        if len(parts) > 1:
            out = parts[0]
            for r in parts[1:]:
                out = self.beside(out, r)
        for j in joins:
            r, names = self.table(j.this, env)
            add(r, names)
            side, kind, method = (j.args.get("side") or "").upper(), (j.args.get("kind") or "").upper(), (j.args.get("method") or "").upper()
            on = []
            for u in j.args.get("using") or []:
                u = u if isinstance(u, exp.Identifier) else u.this
                left = [x for x in (out.cols.get(u.name.lower()), *(("col", i, u.name) for i in out.open[:1])) if x]
                right = [x for x in (r.cols.get(u.name.lower()), *(("col", i, u.name) for i in r.open[:1])) if x]
                on.append(("cmp", "=", left[0], right[0]) if left and right and len(out.open) <= 1 and len(r.open) <= 1 else ("unk", "ambiguous_column"))
                shared.add(u.name.lower())
            scope["\0shared"] = shared
            scope["\0rels"] = [out, r]
            if j.args.get("on"):
                on += self.conjuncts(self.cond(j.args["on"], scope, env))
            if method or _set(j, "this", "on", "using", "side", "kind", "method") or side not in ("", "LEFT", "RIGHT", "FULL") or kind not in ("", "INNER", "OUTER", "CROSS", "SEMI", "ANTI"):
                out = self.lost("unknown_syntax", out, r)
            elif kind in ("SEMI", "ANTI"):
                cols = [c for o in on for c in columns(o) if c[1] in out.refs]
                self.filter_tables += [t for t in r.refs.values() if t]
                out.where.append(("semi", kind == "ANTI", *cols))
            else:
                out = self.beside(out, r, side.lower(), on)
        scope["\0rels"], scope["\0shared"] = [out], shared
        return out, scope

    def beside(self, a: Rel, b: Rel, side: str = "", on: list = ()) -> Rel:
        """Two row sources side by side."""
        if a.parts or b.parts or (a.level == "grouped" or b.level == "grouped") or (("one" in (a.level, b.level)) and side):
            return self.lost("joined_subquery", a, b)
        if side == "right":
            a, b, side = b, a, "left"
        out = Rel(refs=a.refs | b.refs, joins=a.joins + b.joins, cols={**b.cols, **a.cols}, open=a.open + b.open, rows={**a.rows, **b.rows}, unknown={**a.unknown, **b.unknown},
                  level="one" if a.level == b.level == "one" else "rows")
        if "one" in (a.level, b.level) and out.level == "rows" and any(_has_agg(e) for r in (a, b) for _, e in r.out):
            return self.lost("joined_subquery", a, b)
        if a.level == b.level == "one" and not on and a.refs and b.refs:
            out.apart = [x for r in (a, b) for x in (r.apart or [_marked(r)])]
            out.cols = {**b.cols, **a.cols}
        clash = {k for k in a.cols.keys() & b.cols.keys() if a.cols[k] != b.cols[k]}
        for k in clash:
            out.cols[k] = ("unk", "ambiguous_column")
        if side == "full":
            out.unknown.setdefault("join", "full_join")
        if side == "left":
            out.where = list(a.where)
            out.joins = out.joins + [Join("left", set(b.refs), [*on, *b.where])]
        else:
            out.where = [*a.where, *b.where, *on]
        return out

    def select(self, node, env: dict) -> Rel:
        odd = _set(node, "with_", "hint", "distinct", "expressions", "from_", "joins", "laterals", "where", "group", "having", "qualify", "windows", "order", "limit", "offset", "sort", "distribute", "cluster")
        from_ = node.args.get("from_")
        if from_ is None:
            src, scope = Rel(level="one"), {}
            if node.args.get("joins") or node.args.get("laterals"):
                odd = {"joins"}
        else:
            src, scope = self.joined([self.table(from_.this, env)], node.args.get("joins") or [], node.args.get("laterals") or [], env)
        if odd:
            return self.lost("unknown_syntax", src)
        if src.parts:
            many = not src.merged
            done = [self.over(node, p, env, scope, src, many) for p in src.parts]
            merged = src.merged or any(p.level != "rows" and _has_agg(tuple(e for _, e in p.out)) and not self.passes(node) for p in done)
            return Rel(out=done[0].out, cols=done[0].cols, level=done[0].level if merged else "union", keys=done[0].keys, parts=done, merged=merged)
        return self.over(node, src, env, scope, src, False)

    @staticmethod
    def passes(node) -> bool:
        """Does this SELECT only hand on the rows it gets, without adding anything up?"""
        return not node.args.get("group") and not any(isinstance(x, exp.AggFunc) or (isinstance(x, exp.Anonymous) and x.name.lower() in _NAMED_AGGS)
                                                      for e in node.expressions for x in e.walk(prune=lambda n: isinstance(n, exp.Query)))

    def over(self, node, src: Rel, env: dict, scope: dict, whole: Rel, many: bool) -> Rel:
        """One SELECT over one set of rows."""
        if whole.parts:       # the same SELECT read over one branch of a UNION ALL: its columns stand where the union's stood
            scope = {k: (src if v is whole else v) for k, v in scope.items() if not k.startswith("\0")} | {"\0rels": [src], "\0shared": set()}
        out = Rel(refs=dict(src.refs), where=list(src.where), joins=list(src.joins), rows=dict(src.rows), unknown=dict(src.unknown), keys=list(src.keys), level=src.level, apart=src.apart)
        self.src, self.many = src, many
        if node.args.get("where"):
            for c in self.conjuncts(self.cond(node.args["where"].this, scope, env)):
                if _has_agg(c):
                    out.rows["having"] = True
                else:
                    out.where.append(c)
        aliases: dict = {}
        starred = False
        for i, item in enumerate(node.expressions):
            self.src, self.many = src, many
            if isinstance(item, exp.Star) or (isinstance(item, exp.Column) and isinstance(item.this, exp.Star)):
                rel = src if isinstance(item, exp.Star) else scope.get(item.table.lower())
                if rel is None or _set(item, "this", "table"):
                    out.unknown.setdefault("measure", "unknown_syntax")
                    continue
                starred = starred or bool(rel.open)
                out.open += rel.open
                out.out += rel.out if rel.out else [(n, e) for n, e in rel.cols.items()]
                continue
            e = self.expr(item.unalias() if isinstance(item, exp.Alias) else item, scope, env, aliases)
            name = item.alias or (item.name if isinstance(item, exp.Column) else f"column_{i + 1}")
            if item.alias:
                self.renames.append((item.alias, e))
                aliases[name.lower()] = e
            out.out.append((name, e))
        out.cols = {n.lower(): e for n, e in out.out}
        self.src, self.many = src, many
        added = _has_agg(tuple(e for _, e in out.out)) if src.level == "rows" else not self.passes(node)
        group = node.args.get("group")
        if group is not None:
            out.level = "grouped"
            if _set(group, "expressions", "all"):
                out.unknown.setdefault("grain", "grouping_sets")
            out.keys = [e for _, e in out.out if not _has_agg(e)] if group.args.get("all") else [k for g in group.expressions for k in self.key(g, out, scope, env, aliases)]
        elif added:
            out.level, out.keys = "one", []
        having = node.args.get("having")
        if having is not None:
            for c in self.conjuncts(self.cond(having.this, scope, env, Grouped(aliases))):
                if _has_agg(c) or out.level == "one":
                    out.rows["having"] = True
                else:
                    out.where.append(c)
        if node.args.get("qualify"):
            out.rows["qualify"] = True
        if node.args.get("distinct") and out.level != "one":
            whole_row = len(out.out) == 1 and not out.open and out.level == "rows" and not node.args["distinct"].args.get("on")
            out.rows["distinct"] = out.out[0][1] if whole_row else ("unk", "distinct")
        if out.level != "one":
            limit = node.args.get("limit")
            if limit is not None:
                n = limit.args.get("expression")
                out.rows["limit" if out.level == "rows" else "top"] = int(n.this) if isinstance(n, exp.Literal) and str(n.this).isdigit() else 0
            if node.args.get("offset"):
                out.rows["offset"] = True
        elif node.args.get("offset") or (node.args.get("limit") is not None and node.args["limit"].args.get("expression") is not None and node.args["limit"].args["expression"].name == "0"):
            out.rows["offset"] = True
        if starred and out.level != "rows":
            out.unknown.setdefault("measure", "unknown_syntax")
        return out

    def key(self, node, out: Rel, scope, env, aliases) -> list:
        if isinstance(node, exp.Literal) and not node.is_string and str(node.this).isdigit():
            i = int(node.this)
            return [out.out[i - 1][1]] if 0 < i <= len(out.out) and not out.open else [("unk", "unknown_syntax")]
        if isinstance(node, (exp.Rollup, exp.Cube, exp.GroupingSets)):
            out.unknown.setdefault("grain", "grouping_sets")
            return []
        if isinstance(node, exp.Column) and not node.table and node.name.lower() in aliases:
            return [aliases[node.name.lower()]]
        if isinstance(node, exp.Tuple):
            return [k for x in node.expressions for k in self.key(x, out, scope, env, aliases)]
        return [self.expr(node, scope, env)]

    # ---- expressions -----------------------------------------------------------------------------
    def column(self, node, scope: dict, aliases: dict | None = None) -> tuple:
        path = [p.name for p in node.parts]
        for k in range(len(path) - 1, 0, -1):
            q = ".".join(path[:k]).lower()
            if q in scope:
                rel = scope[q]
                return self.inside(self.of(rel, path[k]) if rel is not None else ("unk", "ambiguous_column"), path[k + 1:])
        name, rels = path[0].lower(), scope.get("\0rels", [])
        hits = [r.cols[name] for r in rels if name in r.cols]
        opens = [i for r in rels for i in r.open]
        if hits:
            e = hits[0] if len(hits) == 1 or name in scope.get("\0shared", ()) else ("unk", "ambiguous_column")
        elif aliases and name in aliases and aliases[name][:1] != ("col",):
            e = aliases[name] if not opens or isinstance(aliases, Grouped) else ("unk", "alias_or_column")
        elif opens:
            e = ("col", opens[0] if len(opens) == 1 or name in scope.get("\0shared", ()) else tuple(opens), path[0])
        else:
            e = ("unk", "unknown_column")
        return self.inside(e, path[1:])

    @staticmethod
    def of(rel: Rel, name: str) -> tuple:
        if name.lower() in rel.cols:
            return rel.cols[name.lower()]
        return ("col", rel.open[0] if len(rel.open) == 1 else tuple(rel.open), name) if rel.open else ("unk", "unknown_column")

    @staticmethod
    def inside(e: tuple, fields: list) -> tuple:
        for f in fields:
            e = ("fn", "path", e, ("lit", f.lower()))
        return e

    def expr(self, node, scope: dict, env: dict, aliases: dict | None = None) -> tuple:
        if node is None:
            return ("unk", "unknown_syntax")
        go = lambda n: self.expr(n, scope, env, aliases)  # noqa: E731
        t = type(node)
        if t is exp.Paren:
            return go(node.this)
        if t is exp.Column:
            return self.column(node, scope, aliases)
        if t is exp.Literal:
            if node.is_string:
                return ("lit", node.this)
            try:
                f = float(node.this)
                return ("lit", int(f) if f == int(f) and abs(f) < 1e15 else f)
            except (ValueError, OverflowError):
                return ("unk", "unknown_syntax")
        if t is exp.Boolean:
            return ("lit", bool(node.this))
        if t is exp.Null:
            return ("lit", None)
        if t is exp.Neg:
            a = go(node.this)
            return ("lit", -a[1]) if a[0] == "lit" and type(a[1]) in (int, float) else ("fn", "neg", a)
        if t in (exp.Placeholder, exp.Parameter, exp.SessionParameter):
            return ("unk", "bound_parameter")
        if t is exp.CurrentDate:
            return ("today",) if not node.this else ("unk", "time_zone")
        if t is exp.CurrentTimestamp:
            return ("now",)
        if t in _DATE_PARTS:
            return ("fn", _DATE_PARTS[t], self.undated(go(node.this)))
        if t is exp.Extract:
            return self.part(node.this.name, go(node.expression))
        if t in (exp.Cast, exp.TryCast):
            return self.cast(node, go(node.this))
        if t in (exp.TsOrDsToDate, exp.TimeStrToTime):
            fmt = node.args.get("format")
            if fmt is not None and fmt.name.replace("strict", "") != "%Y-%m-%d":
                return ("unk", "unknown_format", go(node.this))
            return ("fn", "to_date" if t is exp.TsOrDsToDate else "to_ts", go(node.this))
        if t in (exp.TimestampTrunc, exp.DateTrunc):
            if node.args.get("zone"):
                return ("unk", "time_zone", go(node.this))
            return self.dated(lambda: ("fn", "trunc", periods.unit_name(node.args["unit"].name), go(node.this)), go(node.this))
        if t is exp.AddMonths:
            return self.shift("month", go(node.expression), go(node.this))
        if t in (exp.TsOrDsAdd, exp.DateAdd, exp.TimestampAdd, exp.DateSub):
            n = go(node.expression)
            n = ("fn", "neg", n) if t is exp.DateSub else n
            return self.dated(lambda: self.shift(periods.unit_name(node.args["unit"].name if node.args.get("unit") else "day"), n, go(node.this)), go(node.this))
        if t is exp.LastDay:
            return ("fn", "last_day", go(node.this)) if not _set(node, "this") else ("unk", "unknown_syntax", go(node.this))
        if t is exp.DateDiff:
            days = not node.args.get("unit") or node.args["unit"].name.upper() in ("DAY", "DAYS")
            return ("fn", "days_between", go(node.this), go(node.expression)) if days else ("unk", "unknown_unit", go(node.this), go(node.expression))
        if t is exp.TimeToStr:
            fmt, inner = node.args["format"].name.replace("strict", ""), self.undated(go(node.this))
            if set(re.findall(r"%-?[A-Za-z]", fmt)) <= _FORMATS and not re.search(r"[A-Za-z]", re.sub(r"%-?[A-Za-z]", "", fmt)):
                return ("fn", "fmt", fmt, inner)
            return ("unk", "unknown_format", inner)
        if t in (exp.Add, exp.Sub):
            return self.plus(node, go)
        if t is exp.Mul:
            a, b = go(node.this), go(node.expression)
            return ("lit", a[1] * b[1]) if a[0] == b[0] == "lit" and type(a[1]) is type(b[1]) is int else ("fn", "*", a, b)
        if t in (exp.Div, exp.SafeDivide):
            return ("fn", "/", go(node.this), go(node.expression))
        if t is exp.Round:
            d = node.args.get("decimals")
            return ("fn", "round", go(node.this), go(d) if d is not None else ("lit", 0))
        if t in (exp.Left, exp.Substring):
            n = go(node.expression if t is exp.Left else node.args.get("length") or exp.Null())
            begin = ("lit", 1) if t is exp.Left else go(node.args.get("start") or exp.Null())
            inner = self.undated(go(node.this))
            fmt = {4: "%Y", 7: "%Y-%m", 10: "%Y-%m-%d"}.get(n[1]) if n[0] == "lit" and begin in (("lit", 1), ("lit", 0)) else None
            text = inner[0] == "fn" and inner[1] == "text"
            if fmt and (text or inner[0] == "col" and periods.role(inner[2]) in ("date", "ts")):
                return ("fn", "fmt", fmt, inner[2] if text else inner)
            return ("fn", "part", inner, n, begin)
        if t in (exp.If, exp.Case):
            return ("unk", "conditional_value", *(self.column(c, scope, aliases) for c in node.find_all(exp.Column)))
        if t is exp.Subquery:
            return self.scalar(node, env)
        if t in (exp.Window,):
            return ("unk", "window_function", *(columns(go(node.this)) if not isinstance(node.this, (exp.RowNumber, exp.Rank, exp.DenseRank)) else ()))
        if t is exp.Interval:
            return ("unk", "unknown_unit")
        agg = self.aggregate(node, scope, env, aliases)
        if agg is not None:
            return agg
        if t is exp.Anonymous:
            return self.called(node, go)
        if t in (exp.Lower, exp.Upper, exp.Trim) and not _set(node, "this") and (x := go(node.this))[0] == "lit" and isinstance(x[1], str):
            return ("lit", {exp.Lower: str.lower, exp.Upper: str.upper, exp.Trim: str.strip}[t](x[1]))
        if t in _PURE:
            return ("fn", _PURE[t], *(go(x) if not isinstance(x, (exp.JSONPath,)) else ("lit", x.sql()) for x in self.children(node)))
        if t is exp.Exists and not isinstance(node.this, exp.Query) and isinstance(node.expression, exp.Lambda):
            return ("fn", "any_item", go(node.this), ("lit", True))
        if t in _OPS or t in (exp.And, exp.Or, exp.Not, exp.In, exp.Between, exp.Is, exp.Like, exp.ILike):
            return ("truth", self.cond(node, scope, env, aliases))
        return ("unk", "unknown_function", *(go(x) for x in self.children(node) if isinstance(x, (exp.Column, exp.Func, exp.Binary, exp.Unary))))

    @staticmethod
    def children(node) -> list:
        return [x for v in node.args.values() for x in (v if isinstance(v, list) else [v]) if isinstance(x, exp.Expression)]

    @staticmethod
    def dated(make, inner: tuple) -> tuple:
        try:
            return make()
        except CannotTell as e:
            return ("unk", e.reason, inner)

    @staticmethod
    def undated(e: tuple) -> tuple:
        """`year(d)` arrives as year(to_date(d)): the inner step adds nothing."""
        while e[0] == "fn" and e[1] in ("to_date", "to_ts") and len(e) == 3:
            e = e[2]
        return e

    @staticmethod
    def shift(unit: str, n: tuple, x: tuple) -> tuple:
        if n[0] == "fn" and n[1] == "neg" and n[2][0] == "lit" and type(n[2][1]) is int:
            n = ("lit", -n[2][1])
        if n[0] == "fn" and n[1] == "*" and n[2][0] == n[3][0] == "lit":
            n = ("lit", n[2][1] * n[3][1])
        return ("fn", "add", unit, n, x)

    def part(self, unit: str, x: tuple) -> tuple:
        name = {"dow": "", "yearofweek": "", "days": "day"}.get(unit.lower(), unit.lower())
        name = {"years": "year", "months": "month", "quarters": "quarter", "doy": "dayofyear"}.get(name, name)
        return ("fn", name, self.undated(x)) if name in ("year", "month", "quarter", "day", "dayofyear") else ("unk", "unknown_unit", x)

    @staticmethod
    def cast(node, x: tuple) -> tuple:
        if _set(node, "this", "to", "safe", "_type"):
            return ("unk", "unknown_syntax", x)
        to = node.args["to"]
        kind = getattr(to.this, "name", str(to.this))
        if kind == "DATE":
            return ("fn", "to_date", x)
        if kind in ("TIMESTAMP", "TIMESTAMPTZ", "TIMESTAMPNTZ", "DATETIME"):
            return ("fn", "to_ts", x)
        if kind in ("TEXT", "VARCHAR", "CHAR", "NVARCHAR"):
            return ("fn", "text", x)
        if kind in _WIDE:
            digits = [p.name for p in to.expressions]
            if kind not in ("DOUBLE", "FLOAT") and digits and all(d.isdigit() for d in digits) and int(digits[0]) - int(digits[1] if len(digits) > 1 else 0) < 8:
                return ("unk", "narrow_cast", x)      # a large amount does not fit, and becomes empty
            return ("fn", "cast", x) if kind in ("DOUBLE", "FLOAT") or (len(digits) == 2 and digits[1].isdigit() and int(digits[1]) >= 2) else ("fn", "whole", x)
        if kind in ("INT", "BIGINT", "SMALLINT", "TINYINT"):
            return ("fn", "whole", x)
        return ("unk", "unknown_function", x)

    def plus(self, node, go) -> tuple:
        sign = 1 if isinstance(node, exp.Add) else -1
        a, right = go(node.this), node.expression
        spans = []
        stack = [right]
        while stack:
            n = stack.pop()
            n = n.this if isinstance(n, exp.Paren) else n
            if isinstance(n, exp.Add):
                stack += [n.expression, n.this]
            else:
                spans.append(n)
        if all(isinstance(s, exp.Interval) for s in spans):
            for s in spans:
                n = go(s.this) if s.this is not None else ("unk", "unknown_unit")
                n = ("lit", int(n[1])) if n[0] == "lit" and str(n[1]).lstrip("-").isdigit() else n
                if n[0] != "lit" or type(n[1]) is not int or s.args.get("unit") is None:
                    return ("unk", "unknown_unit", a)
                a = self.dated(lambda: self.shift(periods.unit_name(s.args["unit"].name), ("lit", sign * n[1]), a), a)  # noqa: B023
            return a
        b = go(right)
        if a[0] == b[0] == "lit" and type(a[1]) in (int, float) and type(b[1]) in (int, float):
            return ("lit", a[1] + sign * b[1])
        return ("fn", "+" if sign > 0 else "-", a, b)

    def called(self, node, go) -> tuple:
        name, args = node.name.lower(), [go(a) for a in node.expressions]
        if name == "make_date" and len(args) == 3:
            return ("fn", "make_date", *args)
        if name in ("date_part", "datepart") and len(args) == 2:
            unit = node.expressions[0]
            return self.part(unit.name, args[1])
        if name in ("bround",) and args:
            return ("fn", "round", args[0], args[1] if len(args) > 1 else ("lit", 0))
        if name == "format_number" and len(args) == 2:
            return ("fn", "round", args[0], args[1])
        return ("unk", "unknown_function", *args)

    def scalar(self, node, env: dict) -> tuple:
        """A subquery used as one value. A fixed value is read; anything else stays unknown."""
        kept = self.src, self.many
        r = self.query(node.this, env) if not _set(node, "this", "alias") else self.lost("unknown_syntax")
        self.src, self.many = kept
        if r.level == "one" and len(r.out) == 1 and not r.unknown and not r.refs and not r.where:
            return r.out[0][1]
        self.filter_tables += [t for x in [r, *(r.parts or [])] for t in x.refs.values() if t]
        return ("unk", "subquery")

    # ---- aggregates ------------------------------------------------------------------------------
    def aggregate(self, node, scope, env, aliases) -> tuple | None:
        t, only = type(node), TRUE
        if t is exp.Filter:
            only = self.cond(node.expression.this, scope, env, aliases)
            node, t = node.this, type(node.this)
        ordered = None
        if t is exp.WithinGroup:
            ordered = node.expression.expressions[0].this if isinstance(node.expression, exp.Order) and len(node.expression.expressions) == 1 else None
            node, t = node.this, type(node.this)
            if ordered is None or t not in (exp.PercentileCont, exp.PercentileDisc):
                return ("unk", "unknown_function")
        go = lambda n: self.expr(n, scope, env, aliases)  # noqa: E731
        if t is exp.CountIf:
            return self.outer("count", NONE, self.both(only, self.cond(node.this, scope, env, aliases)))
        if t in (exp.PercentileCont, exp.PercentileDisc, exp.Quantile):
            q = go(node.this if ordered is not None else node.args.get("quantile"))
            func = "median" if q == ("lit", 0.5) and t is not exp.PercentileDisc else "percentile"
            return self.outer(func, go(ordered if ordered is not None else node.this), only)
        name = _AGGS.get(t) or (_NAMED_AGGS.get(node.name.lower()) if t is exp.Anonymous else None)
        if name is None:
            if isinstance(node, exp.AggFunc):
                return self.outer(type(node).__name__.lower(), ("unk", "unknown_function", *(go(x) for x in self.children(node) if isinstance(x, exp.Column))), only)
            return ("unk", "unknown_function") if only is not TRUE else None
        inner = (node.expressions[0] if len(node.expressions) == 1 else None) if t is exp.Anonymous else node.this
        if inner is None or _set(node, "this", "expressions", "big_int", "ignore_nulls", "nulls_excluded") or (t is not exp.Anonymous and node.expressions):
            return ("unk", "unknown_function")
        if isinstance(inner, exp.Distinct):
            if _set(inner, "expressions"):
                return ("unk", "unknown_function")
            name = name + ("_distinct" if name not in ("min", "max") else "")
            if len(inner.expressions) != 1:
                return self.outer(name, ("fn", "row", *(go(x) for x in inner.expressions)), only)
            inner = inner.expressions[0]
        if isinstance(inner, exp.Star):
            return self.outer(name, NONE, only) if name == "count" and not _set(inner) else ("unk", "unknown_function")
        inner = inner.unnest()
        if isinstance(inner, (exp.If, exp.Case)):
            before = only
            only, inner = self.conditional(name, inner, only, scope, env, aliases)
            if inner is None:
                return self.outer(name, only, TRUE)
            if inner is NONE:
                return self.outer("count", NONE, only)
            if inner is RATE:
                return self.outer("rate", only, before)
        arg = go(inner) if isinstance(inner, exp.Expression) else inner
        if name == "sum" and arg[:2] == ("fn", "coalesce") and arg[3:] == (("lit", 0),):      # a sum skips empty values anyway
            arg = arg[2]
        if name == "count" and arg[0] == "lit" and arg[1] is not None:
            arg = NONE
        elif name == "sum" and arg == ("lit", 1):
            name, arg = "count", NONE
        return self.outer(name, arg, only)

    def conditional(self, name: str, node, only, scope, env, aliases) -> tuple:
        """`SUM(CASE WHEN c THEN x END)` is SUM(x) over the rows where c holds. Returns (condition, x), or (unknown, None)."""
        go = lambda n: self.expr(n, scope, env, aliases)  # noqa: E731
        lost = ("unk", "conditional_value", *columns(go(node))), None
        if isinstance(node, exp.If):
            test, yes, no = node.this, node.args.get("true"), node.args.get("false")
        elif len(node.args.get("ifs") or []) == 1 and node.this is None:
            test, yes, no = node.args["ifs"][0].this, node.args["ifs"][0].args.get("true"), node.args.get("default")
        else:
            return lost
        a, b = go(yes), go(no) if no is not None else ("lit", None)
        empty = [("lit", None), ("lit", 0)] if name == "sum" else [("lit", None)]
        c = self.cond(test, scope, env, aliases)
        if name not in ("sum", "count", "avg", "min", "max", "count_distinct"):
            return lost
        if name == "avg" and (a, b) == (("lit", 1), ("lit", 0)) and (one := _share(self.both(only, c), only)):
            return one[2], RATE
        if b in empty and a not in empty:
            picked, c = a, c
        elif a in empty and b not in empty:
            picked, c = b, ("nottrue", c)
        else:
            return lost
        if (name == "sum" and picked == ("lit", 1)) or (name == "count" and picked[0] == "lit"):
            return self.both(only, c), NONE
        return (self.both(only, c), picked) if picked[0] != "lit" else lost

    @staticmethod
    def both(a: tuple, b: tuple) -> tuple:
        return b if a == TRUE else a if b == TRUE else ("and", a, b)

    def outer(self, func: str, arg: tuple, only: tuple) -> tuple:
        """An aggregate over the current rows, which may themselves be the result of an aggregate."""
        if self.src.level in ("rows", "union") or not self.src.refs:
            return ("agg", func, arg, only) if not _has_agg(arg) else ("unk", "nested_aggregate")
        a, scale, rough = core(arg)
        if a[0] != "agg" or _has_agg(only) or a[2][0] == "agg":
            return ("unk", "nested_aggregate", *columns(arg))
        if rough:
            return ("unk", "rounded", *columns(arg))
        shown = (lambda e: e) if scale == 1 else (lambda e: ("fn", "/", e, ("lit", scale)))      # the parts were scaled, so the total is
        if (func, a[1]) in (("sum", "sum"), ("sum", "count"), ("min", "min"), ("max", "max")):
            return shown(("agg", a[1], a[2], self.both(a[3], only)))
        if only != TRUE or func not in ("sum", "avg", "min", "max", "median", "any_value", "first", "measure"):
            return ("unk", "nested_aggregate", *columns(arg))
        if self.src.level == "one" and not self.many:
            return shown(a)
        return shown(("nest", func, a, self.many, *self.src.keys))

    # ---- conditions ------------------------------------------------------------------------------
    @staticmethod
    def conjuncts(c: tuple) -> list:
        return [x for part in c[1:] for x in Reader.conjuncts(part)] if c[0] == "and" else [] if c == TRUE else [c]

    def cond(self, node, scope: dict, env: dict, aliases: dict | None = None) -> tuple:
        if node is None:
            return ("unk", "unknown_syntax")
        go = lambda n: self.expr(n, scope, env, aliases)  # noqa: E731
        t = type(node)
        if t is exp.Paren:
            return self.cond(node.this, scope, env, aliases)
        if t in (exp.And, exp.Or):
            word, items, stack = "and" if t is exp.And else "or", [], [node]
            while stack:
                n = stack.pop()
                if type(n) is t:
                    stack += [n.expression, n.this]
                else:
                    items.append(self.cond(n, scope, env, aliases))
            return (word, *items)
        if t is exp.Not and isinstance(node.this, exp.Is) and isinstance(node.this.expression, exp.Boolean):      # IS NOT TRUE keeps the empty rows too
            c = self.cond(node.this.this, scope, env, aliases)
            return ("nottrue", c if node.this.expression.this else ("not", c))
        if t is exp.Not:
            return ("not", self.cond(node.this, scope, env, aliases))
        if t in _OPS:
            a, b = go(node.this), go(node.expression)
            for x, y in ((a, b), (b, a)):
                if x[0] == "truth" and y[0] == "lit" and isinstance(y[1], bool) and t is exp.EQ:
                    return x[1] if y[1] else ("not", x[1])
            for x, y in ((a, b), (b, a)):
                if x[0] == "col" and y[0] == "lit" and periods.role(x[2]) == "period":
                    self.periods.append(str(y[1]))
            return ("sure", ("cmp", "=", a, b)) if t is exp.NullSafeEQ else ("cmp", _OPS[t], a, b)
        if t is exp.Between:
            if _set(node, "this", "low", "high"):
                return ("unk", "unknown_syntax")
            x = go(node.this)
            return ("and", ("cmp", ">=", x, go(node.args["low"])), ("cmp", "<=", x, go(node.args["high"])))
        if t is exp.In:
            x = go(node.this)
            if node.args.get("query") is not None:
                return self.semi(node.args["query"], env, x)
            return ("in", x, *(go(v) for v in node.expressions)) if node.expressions and not _set(node, "this", "expressions") else ("unk", "unknown_syntax", x)
        if t is exp.Exists and isinstance(node.this, exp.Query):
            return self.semi(node.this, env)
        if t is exp.Is:
            if _set(node, "this", "expression"):
                return ("unk", "unknown_syntax", go(node.this))
            right = node.expression
            if isinstance(right, exp.Null):
                return ("null", go(node.this))
            if isinstance(right, exp.Boolean):
                c = self.cond(node.this, scope, env, aliases)
                return ("sure", c if right.this else ("not", c))
            return ("unk", "unknown_syntax", go(node.this))
        if t in (exp.Like, exp.ILike):
            pattern = go(node.expression)
            if _set(node, "this", "expression", "negate") or pattern[0] != "lit" or not isinstance(pattern[1], str) or "\\" in pattern[1]:
                return ("unk", "unknown_syntax", go(node.this))
            c = ("like", go(node.this), pattern, t is exp.ILike)
            return ("not", c) if node.args.get("negate") else c      # the parser keeps the NOT of NOT LIKE in here
        if t is exp.Escape:
            return ("unk", "unknown_syntax", go(node.this.this))
        e = go(node)
        if e[0] == "truth":
            return e[1]
        if e[0] == "lit":
            return TRUE if e[1] is True else FALSE if e[1] in (False, None) else ("unk", "unknown_syntax")
        return e if e[0] == "unk" else ("test", e)

    def behind(self, query, env: dict, seen: set) -> list[str]:
        """Every table a query looks into, through the names WITH gives. Only the tables: what is done with them is not read."""
        for w in [query, *(w.parent for w in query.find_all(exp.With))]:
            env = self.names(w, env) if w is not None else env
        out = []
        for t in query.find_all(exp.Table):
            parts = [p.name for p in t.parts]
            if not isinstance(t.this, exp.Identifier) or _is_path(parts):
                continue
            tree, scope, _ = env[parts[0].lower()] if len(parts) == 1 and parts[0].lower() in env else (t, None, None)
            if tree is t:
                out.append(".".join(parts))
            elif tree is not None and id(tree) not in seen:
                seen.add(id(tree))
                out += self.behind(tree, scope, seen)
        return out

    def semi(self, query, env: dict, x: tuple | None = None) -> tuple:
        self.filter_tables += self.behind(query, env, set())
        return ("semi", False, *(columns(x) if x else ()))


# ---- from rows to the figure ---------------------------------------------------------------------------
def core(e: tuple) -> tuple[tuple, Fraction, bool]:
    """The expression without what only changes how it is shown: rounding, a wide cast, a round factor. Returns
    (expression, divisor, rough): rough means the rounding could change the figure by more than a hair."""
    scale, rounds = Fraction(1), []                      # each rounding with the divisor outside it
    while e[0] == "fn":
        if e[1] in ("cast", "coalesce") and (e[1] == "cast" or (len(e) == 4 and e[3] == ("lit", 0))):
            e = e[2]
        elif e[1] == "round" and e[3][0] == "lit" and type(e[3][1]) is int:
            rounds.append((e[3][1], scale))
            e = e[2]
        elif e[1] == "whole":
            rounds.append((0, scale))
            e = e[2]
        elif (one := _scaled(e)):
            e, scale = one[0], scale * one[1]
        elif e[1] == "/" and (r := _ratio(e)):
            e, scale = r[0], scale * r[1]
            break
        else:
            break
    small = e[0] in ("agg", "nest") and e[1] in ("avg", "median", "measure", "percentile")
    need = lambda by: 0 if by <= 1 else 1 if by <= 1000 else 2 if by <= 10**6 else 3      # noqa: E731 - 13.02 million is a figure, 0 billion is not
    return e, scale, any(d < need(scale / outer) or d < 1 and small for d, outer in rounds)


def _scaled(e: tuple) -> tuple | None:
    """(expression, divisor) of one step that divides or multiplies by a power of ten."""
    if e[0] != "fn" or e[1] not in ("/", "*") or len(e) != 4:
        return None
    if e[3][0] == "lit" and (by := _tens(e[3][1])):
        return e[2], by if e[1] == "/" else 1 / by
    return (e[3], 1 / by) if e[1] == "*" and e[2][0] == "lit" and (by := _tens(e[2][1])) else None


def _measured(e: tuple) -> tuple[tuple, Fraction]:
    """What is added up per row, and what each row was divided by: SUM(x / 100) is SUM(x) / 100."""
    by = Fraction(1)
    while e[0] == "fn" and (e[1] == "cast" or _scaled(e)):
        e, by = (e[2], by) if e[1] == "cast" else (_scaled(e)[0], by * _scaled(e)[1])
    return e, by


def _tens(x) -> Fraction | None:
    """A power of ten as an exact number. Any other factor changes the figure, not how it is shown."""
    if isinstance(x, bool) or not isinstance(x, (int, float, Fraction)) or x <= 0:
        return None
    f = Fraction(str(x)) if isinstance(x, float) else Fraction(x)
    n = f.numerator if f.denominator == 1 else f.denominator if f.numerator == 1 else 0
    return f if n and n <= 10**12 and str(n).strip("0") == "1" else None


def _ratio(e: tuple) -> tuple | None:
    """(AVG(x), divisor) for SUM(x) / COUNT(x), and (the share of rows where c holds, divisor) for COUNT(rows where c) / COUNT(rows)."""
    (a, scale, rough), b = core(e[2]), e[3]
    b = b[2] if b[0] == "fn" and b[1] == "nullif" and b[3] == ("lit", 0) else b
    if not rough and a[:3] == b[:3] == ("agg", "count", NONE) and (one := _share(a[3], b[3])):
        return one, scale
    return (("agg", "avg", a[2], a[3]), scale) if not rough and a[0] == b[0] == "agg" and a[1] == "sum" and b[1] == "count" and a[2:] == b[2:] and a[2] != NONE else None


def _share(of: tuple, rows: tuple = TRUE) -> tuple | None:
    """The rate of `of` among `rows`: one condition more than all rows are held to, on one column, for one or more values. Dates are
    left alone: a total of another period over this one's is no share."""
    shared, more = Reader.conjuncts(rows), Reader.conjuncts(of)
    extra = [c for c in more if c not in shared]
    if any(c not in more for c in shared) or len(extra) != 1:
        return None
    c = extra[0]
    (column, any_case), values = (_bare(c[2]), c[3:4]) if c[:2] == ("cmp", "=") else (_bare(c[1]), c[2:]) if c[0] == "in" else ((NONE, False), ())
    said = [v[1] for v in values if str(v[-1]).lower() != "closed"]       # a closed ticket, and no closed period: a column about time has shown itself by its name
    if column[0] != "col" or any_case or not values or any(v[0] != "lit" or v[1] is None for v in values) or periods.role(column[2]) or periods.timely(column[2], said):
        return None
    return ("agg", "rate", ("fn", "is", column, *sorted(values, key=repr)), rows)


def plain(e: tuple) -> tuple:
    """An expression in one fixed form, so that two spellings of the same sum compare equal. Column names only, no sources."""
    if e[0] == "col":
        return ("col", "_".join(e[2].lower().split()))
    if e[0] != "fn":
        return e if e[0] in ("lit", "none") else (e[0], *(plain(x) if isinstance(x, tuple) and x else x for x in e[1:]))
    if e[1] == "cast":
        return plain(e[2])
    args = [plain(x) if isinstance(x, tuple) else x for x in e[2:]]
    if e[1] in ("+", "*"):
        flat = [y for x in args for y in (x[2:] if isinstance(x, tuple) and x[:2] == ("fn", e[1]) else [x])]
        flat = [x for x in flat if x != ("lit", 1)] if e[1] == "*" else [x for x in flat if x != ("lit", 0)]
        return flat[0] if len(flat) == 1 else ("fn", e[1], *sorted(flat, key=repr))
    return ("fn", e[1], *args)


def _bare(e: tuple) -> tuple[tuple, bool]:
    """A column under lower(), upper(), trim() or a cast, and whether case was dropped."""
    any_case = False
    while e[0] == "fn" and e[1] in ("lower", "upper", "trim", "text", "cast", "whole") and len(e) == 3:
        any_case, e = any_case or e[1] in ("lower", "upper"), e[2]
    return e, any_case


def _cased(e: tuple):
    """How a value looks that has gone through the outermost lower() or upper()."""
    while e[1] not in ("lower", "upper"):
        e = e[2]
    return str.lower if e[1] == "lower" else str.upper


def _under(e: tuple) -> frozenset:
    """What `_bare` takes off a column and two different values may differ in: case, trim, a cast to a number. As text a value stays itself."""
    out = set()
    while e[0] == "fn" and e[1] in ("lower", "upper", "trim", "text", "cast", "whole") and len(e) == 3:
        out |= {{"lower": "case", "upper": "case"}.get(e[1], e[1])} - {"text"}
        e = e[2]
    return frozenset(out)


def _lets(f: Filter, x) -> bool | None:
    """Does this condition let the value through? None when that cannot be worked out here."""
    if f.under - {"case", "trim"}:
        return None
    x = x.strip() if "trim" in f.under and isinstance(x, str) else x
    low = lambda v: v.lower() if f.any_case and isinstance(v, str) else v  # noqa: E731
    if f.op in ("null", "notnull"):
        return None if f.values else f.op == "notnull"
    if f.op in ("in", "not in"):
        return (low(x) in {low(v) for v in f.values}) == (f.op == "in") if all(type(v) is type(x) for v in f.values) else None
    if f.op in ("like", "notlike") and isinstance(x, str):
        pattern = "".join({"%": ".*", "_": "."}.get(c, re.escape(c)) for c in low(next(iter(f.values))))
        return bool(re.fullmatch(pattern, low(x), re.S)) == (f.op == "like")
    return periods._TEST[f.op](x, next(iter(f.values))) if f.op in ("<", "<=", ">", ">=") and type(x) in (int, float) and all(type(v) in (int, float) for v in f.values) else None


def _lowered(f: Filter) -> Filter:
    """`WEST` and `west` are one value where case does not matter."""
    return replace(f, values=frozenset(v.lower() if isinstance(v, str) else v for v in f.values)) if f.any_case else f


class Conditions:
    """Conditions as a list of alternatives, each a list of parts that must all hold: ("time", Atom), Filter, or ("lost", field, reason)."""

    def __init__(self, ck: periods.Clock):
        self.ck = ck
        self.loose: list = []

    def cases(self, c: tuple, no: bool = False) -> list[list]:
        kind = c[0]
        if kind in ("true", "false"):
            return [[]] if (kind == "true") != no else []
        if kind == "not":
            return self.cases(c[1], not no)
        if kind in ("and", "or"):
            if (kind == "and") != no:
                out = [[]]
                for x in c[1:]:
                    more = self.cases(x, no)
                    if len(out) * len(more) > MAX_CASES:
                        return [[("lost", "window", "too_many_conditions"), ("lost", "filter", "too_many_conditions")]]
                    out = [a + b for a in out for b in more]
                return out
            out = [case for x in c[1:] for case in self.cases(x, no)]
            return out if len(out) <= MAX_CASES else [[("lost", "window", "too_many_conditions"), ("lost", "filter", "too_many_conditions")]]
        if kind == "sure":                                 # never empty, so NOT lets the rows through where the column is
            return self.cases(("nottrue", c[1]) if no else c[1])
        if kind == "nottrue":
            inner = self.cases(c[1], True)
            timed = any(p[0] != "lost" and p[0] == "time" for case in inner for p in case if isinstance(p, tuple))
            if no:
                return self.cases(c[1], False)
            if timed:
                return [[("lost", "window", "conditional_nulls")]]
            # The rows where the column is empty are kept as well, so this is wider than the values it names.
            return [[("lost", "filter", "conditional_nulls")]] if any(isinstance(p, Filter) and p.op not in ("null", "notnull") for case in inner for p in case) else inner
        return [self.leaf(c, no)] if (p := self.fixed(c, no)) is None else [[]] if p else []

    @staticmethod
    def fixed(c: tuple, no: bool) -> bool | None:
        """A comparison of two constants is settled here."""
        if c[0] == "cmp" and c[2][0] == c[3][0] == "lit" and type(c[2][1]) is type(c[3][1]) and c[2][1] is not None:
            return periods._TEST[c[1]](c[2][1], c[3][1]) != no
        return None

    def leaf(self, c: tuple, no: bool) -> list:
        kind = c[0]
        try:
            if kind == "cmp":
                return [("time", periods.atom(_NEGATED[c[1]] if no else c[1], c[2], c[3], self.ck))]
            if kind == "in":
                atoms = [periods.atom("=", c[1], v, self.ck) for v in c[2:]]
                one = atoms[0]
                for a in atoms[1:]:
                    one = periods.either(one, a)
                return [("time", periods.negate(one) if no else one)]
            if kind == "like" and (made := self.prefix(c)):
                return [("time", periods.atom("<>" if no else "=", *made, self.ck))]
        except CannotTell as e:
            return [("lost", "window", e.reason)]
        except NotTime:
            pass
        why, cols = unknown(c), list(dict.fromkeys(columns(c)))
        timed = any(periods.role(x[2]) for x in cols)
        if why or kind == "unk":
            return [("lost", "window", why)] if timed and all(periods.role(x[2]) for x in cols) else [("lost", "window", why), ("lost", "filter", why)] if timed or not cols else [("lost", "filter", why)]
        if kind == "semi":
            col = cols[0] if cols else ("col", None, "")
            return [("lost", "window", "subquery")] if timed else [Filter(col[1], col[2], "anti" if c[1] != no else "semi")]
        if not cols:
            return [("lost", "filter", "constant_condition")]
        ref = cols[0][1]
        if kind == "null":
            x, _ = _bare(c[1])
            if x[0] == "col":
                return [Filter(x[1], x[2], "notnull" if no else "null")]
            return [Filter(ref, cols[0][2], "notnull" if no else "other", frozenset([repr(plain(x))]))]      # of an expression: not the same as of the column
        if kind == "test":
            x, _ = _bare(c[1])
            return [Filter(x[1], x[2], "in", frozenset([not no]))] if x[0] == "col" else [Filter(ref, cols[0][2], "notother" if no else "other", frozenset([repr(plain(x))]))]
        if kind in ("cmp", "in") and (c := self.filled(c, no)) is None:
            return [("lost", "filter", "conditional_nulls")]
        raw = c[1] if kind in ("in", "like") else c[2]
        x, any_case = _bare(raw)
        rest = c[2:] if kind == "in" else c[3:4] if kind == "cmp" else ()
        op = c[1] if kind == "cmp" else "in"
        if kind == "cmp" and x[0] != "col":
            other, case2 = _bare(c[3])
            if other[0] == "col" and c[2][0] == "lit":
                raw, x, any_case, rest, op = c[3], other, case2, (c[2],), {"<": ">", "<=": ">=", ">": "<", ">=": "<="}.get(op, op)
        under, loose = _under(raw) | ({"case"} if kind == "like" and c[3] else set()), any_case or kind == "like" and c[3]
        if any_case and not (kind == "like" and c[3]) and any(r[0] == "lit" and isinstance(r[1], str) and r[1] != _cased(raw)(r[1]) for r in (c[2:3] if kind == "like" else rest)):
            return [("lost", "filter", "always_false")]      # upper(x) = 'west': no row has it
        if kind == "like" and x[0] == "col":
            pattern = c[2][1]
            if not any(w in pattern for w in "%_"):
                return [Filter(x[1], x[2], "not in" if no else "in", frozenset([pattern]), loose, under)]
            return [Filter(x[1], x[2], "notlike" if no else "like", frozenset([pattern]), loose, under)]
        if x[0] == "col" and rest and all(r[0] == "lit" for r in rest):
            values = frozenset(r[1] for r in rest)
            if None in values:
                return [("lost", "filter", "null_comparison")]
            if op in ("=", "<>", "in"):
                return [Filter(x[1], x[2], "not in" if (op == "<>") != no else "in", values, any_case, under)]
            return [Filter(x[1], x[2], _NEGATED[op] if no else op, values, False, under)]
        return [Filter(ref, cols[0][2], "notother" if no else "other", frozenset([repr(plain(c))]))]

    @staticmethod
    def filled(c: tuple, no: bool) -> tuple | None:
        """`coalesce(x, 0) <> 0` leaves the empty rows out, as `x <> 0` does. None when it lets them in: then it keeps more than any condition on x."""
        i = 1 if c[0] == "in" else 2
        e = c[i]
        if e[0] != "fn" or e[1] != "coalesce" or len(e) != 4 or e[2][0] != "col" or e[3][0] != "lit" or any(r[0] != "lit" for r in c[i + 1:]):
            return c
        try:
            kept = any(periods._TEST["=" if c[0] == "in" else c[1]](*periods._alike(e[3][1], r[1])) for r in c[i + 1:]) != no
        except (CannotTell, TypeError):
            return None
        return None if kept else (*c[:i], e[2], *c[i + 1:])

    @staticmethod
    def prefix(c: tuple) -> tuple | None:
        """`d LIKE '2026-11%'`, on a date, is a month."""
        x, pattern = c[1], c[2][1]
        x = x[2] if x[0] == "fn" and x[1] == "text" else x
        m = re.fullmatch(r"(\d{4})(-\d\d)?(-\d\d)?-?%", pattern)
        if not m or x[0] != "col" or periods.role(x[2]) not in ("date", "ts"):
            return None
        return ("fn", "fmt", "%Y-%m-%d" if m[3] else "%Y-%m" if m[2] else "%Y", x), ("lit", pattern.rstrip("%").rstrip("-"))

    def merge(self, cases: list[list]) -> tuple:
        """All alternatives as one: (time Atom or None, filters, mixed, {field: reason})."""
        lost: dict = {}
        done: list = []
        for case in cases:
            for p in case:
                if isinstance(p, tuple) and p[0] == "lost":
                    lost.setdefault(p[1], p[2])
            when, filters = None, self.simplify([p for p in case if isinstance(p, Filter)])
            atoms = [p[1] for p in case if isinstance(p, tuple) and p[0] == "time"]
            if filters is None:
                continue
            try:
                when = periods.settle(atoms) if atoms else None
            except CannotTell as e:
                lost.setdefault("window", e.reason)
            done.append((when, filters))
        if not done:
            return None, [], False, {"window": "always_false", "filter": "always_false", **lost}
        if "window" in lost:
            done = [(None, f) for _, f in done]
        changed = True
        while changed and len(done) > 1:
            changed = False
            for i in range(len(done)):
                for k in range(i + 1, len(done)):
                    one = self.pair(done[i], done[k])
                    if one:
                        done = [d for n, d in enumerate(done) if n not in (i, k)] + [one]
                        changed = True
                        break
                if changed:
                    break
        if len(done) == 1:
            return done[0][0], sorted(done[0][1], key=repr), False, lost
        self.loose = [f for d in done for f in d[1]]
        whens = {d[0] for d in done}
        shared = sorted(frozenset.intersection(*(d[1] for d in done)), key=repr)
        if len(whens) == 1:
            odd = next(f for d in done for f in d[1] if f not in shared)
            return done[0][0], [*shared, Filter(odd.ref, odd.column, "other", frozenset([repr(sorted(map(repr, done)))]))], False, lost
        every = None
        try:
            if None not in whens:
                every = done[0][0]
                for w, _ in done[1:]:
                    every = periods.either(every, w)
        except CannotTell as e:
            lost.setdefault("window", e.reason)
        return every, shared, True, lost

    @staticmethod
    def simplify(filters: list) -> frozenset | None:
        """Conditions on one column drawn together. None when they cannot all hold."""
        out: dict = {}
        for f in filters:
            if f.op == "not in" and len(f.values) == 1 and isinstance(next(iter(f.values)), bool):      # a yes or no has only two values
                f = replace(f, op="in", values=frozenset([not next(iter(f.values))]))
            key = (f.ref, f.column.lower(), "in" if f.op in ("in", "not in") else f.op, f.under)
            old = out.get(key)
            if f.op not in ("in", "not in") or old is None:
                out[key if old is None else (*key, f.values)] = f
                continue
            a, b = map(_lowered, (old, f) if old.op == "in" else (f, old))
            op, values = (a.op, a.values & b.values) if a.op == b.op == "in" else (a.op, a.values | b.values) if a.op == b.op else ("in", a.values - b.values)
            if op == "in" and not values:
                return None
            out[key] = replace(f, op=op, values=values)
        for one in [f for f in out.values() if f.op == "in"]:      # beside the values it may have, another condition on the column lets each through or does not
            if one not in out.values():
                continue
            for key, f in [(k, f) for k, f in out.items() if f is not one and (f.ref, f.column.lower()) == (one.ref, one.column.lower()) and one.under <= f.under]:
                told = {x: _lets(f, x) for x in one.values}
                if None not in told.values():
                    del out[key]
                    left = frozenset(x for x in one.values if told[x])
                    if not left:
                        return None
                    held = next(k for k, v in out.items() if v is one)
                    out[held] = one = replace(one, values=left)
        return frozenset(out.values())

    @staticmethod
    def pair(a: tuple, b: tuple) -> tuple | None:
        """Two alternatives as one, when that says exactly the same."""
        (ta, fa), (tb, fb) = a, b
        if fa == fb:
            try:
                return (None if ta is None or tb is None else periods.either(ta, tb)), fa
            except CannotTell:
                return None
        if ta != tb:
            return None
        if fa <= fb or fb <= fa:
            return ta, min(fa, fb, key=len)
        only_a, only_b = fa - fb, fb - fa
        if len(only_a) == len(only_b) == 1:
            x, y = map(_lowered, (next(iter(only_a)), next(iter(only_b))))
            if (x.ref, x.column.lower()) != (y.ref, y.column.lower()):
                return None
            if x.any_case == y.any_case and {x.op, y.op} <= {"in", "not in"}:
                if x.op == y.op == "in":
                    return ta, (fa & fb) | {replace(x, values=x.values | y.values, under=x.under | y.under)}
                a, b = (x, y) if x.op == "not in" else (y, x)      # everything but some values, or one of others: everything but what neither lets in
                left = a.values & b.values if a.op == b.op else a.values - b.values
                return ta, (fa & fb) | {replace(a, values=left, under=a.under | b.under) if left else Filter(x.ref, x.column, "notnull")}
            if {x.op, y.op} == {"null", "notnull"} and not x.values and not y.values:
                return ta, fa & fb
        return None


def _marked(r: Rel) -> Rel:
    """A count of rows names no column, so beside another subquery nothing says whose rows it counts: from here on it does."""
    mark = lambda e: ("none", tuple(r.refs)) if e == NONE else tuple(mark(x) if isinstance(x, tuple) and x else x for x in e)  # noqa: E731
    r.out, r.cols = [(n, mark(e)) for n, e in r.out], {n: mark(e) for n, e in r.cols.items()}
    return r


def _unmarked(e: tuple) -> tuple:
    return NONE if e[:1] == ("none",) else tuple(_unmarked(x) if isinstance(x, tuple) and x else x for x in e)


def _own(rel: Rel, e: tuple) -> Rel:
    """The one subquery that the figure `e` comes from, of several that stand side by side: what the others count, and under which conditions, says nothing of it."""
    refs = {r for x in _walk(e) if x and x[0] in ("col", "none") and len(x) > 1 for r in (x[1] if isinstance(x[1], tuple) else (x[1],))}
    mine = [p for p in rel.apart if refs & set(p.refs)]
    if len(mine) != 1 or len(rel.where) > sum(len(p.where) for p in rel.apart):
        return rel
    later = {k: why for k, why in rel.unknown.items() if all(p.unknown.get(k) != why for p in rel.apart)}
    return replace(mine[0], keys=rel.keys, level=rel.level, rows={**mine[0].rows, **{k: x for k, x in rel.rows.items() if all(k not in p.rows for p in rel.apart)}}, unknown={**mine[0].unknown, **later})


def _figures(rel: Rel) -> list[int]:
    """Which outputs are figures: what was added up, or, when nothing was, every column that is not a label."""
    out = [e for _, e in rel.out]
    added = [i for i, e in enumerate(out) if _has_agg(e) or (rel.level != "rows" and unknown(e) and e not in rel.keys)]
    return added or [i for i, e in enumerate(out) if e not in rel.keys and e[0] != "lit"]


def _values(rel: Rel, e: tuple, ck: periods.Clock) -> list[Value]:
    """The figure `e` of `rel`, once for each source an unqualified column may belong to."""
    own, e = _own(rel, e) if rel.apart else rel, _unmarked(e)
    main, scale, rough = core(e)
    lost = dict(own.unknown)
    if rel.apart and own is rel:      # a sum over one of the subqueries divided by one over another: each has its own rows and conditions
        lost |= dict.fromkeys(("aggregate", *(("filter", "window") if any(p.where for p in rel.apart) else ())), "several_aggregates")
    rel = own
    aggs = list(dict.fromkeys(x for x in _walk(main) if x and x[0] == "agg"))
    if main[0] == "nest":
        func, arg, only = main[1], main[2][2], main[2][3]
    elif main[0] == "agg":
        func, arg, only = main[1:]
    elif aggs:
        func, arg, only = None, ("fn", "several", *(a[2] for a in aggs)), aggs[0][3]
        lost.setdefault("aggregate", "several_aggregates")
        if len({a[3] for a in aggs}) > 1:      # a rate: what every total is held to is the figure's own condition, when only the others tell them apart
            held = [Reader.conjuncts(a[3]) for a in aggs]
            only = ("and", *(c for c in held[0] if all(c in h for h in held)))
            apart = [c for h in held for c in h if c not in only]
            lost |= dict.fromkeys(("filter", "window") if any(unknown(c) or not columns(c) or any(periods.role(x[2]) or periods.timely(x[2], [y[1] for y in _walk(c) if y and y[0] == "lit"]) for x in columns(c)) for c in apart) else ("filter",), "several_aggregates")
        if len(aggs) == 1:      # one total with more arithmetic around it
            lost["measure"] = "arithmetic_on_total"
            lost.pop("aggregate")
            func, arg = aggs[0][1], aggs[0][2]
    else:
        func, arg, only = None, main, TRUE
        if rel.level == "rows" and not unknown(main):
            lost.setdefault("aggregate", "no_aggregate")
    if (why := unknown(main)):
        for f in ("measure", "aggregate"):
            lost.setdefault(f, why)
        if not columns(main) and len(rel.refs) > 1:
            lost.setdefault("source", why)
    if rough:
        lost.setdefault("measure", "rounded")
    refs = [r for c in columns(arg) for r in [c[1]]]
    several = next((r for r in refs if isinstance(r, tuple)), None)
    owners = list(several) if several and not any(isinstance(r, int) for r in refs) and len(set(refs)) == 1 else \
        [r for r in rel.refs if r in refs][:1] or list(rel.refs)[:1] if not (arg == NONE or func == "rate") or len(rel.refs) < 2 else list(rel.refs)
    if several and len(set(refs)) > 1:
        lost.setdefault("source", "ambiguous_column")
    if func in ("sum", "avg", "min", "max", "median", "measure", None):
        arg, by = _measured(arg)
        scale *= by
    return [_value(rel, o, main, func, arg, only, dict(lost), ck, scale, {o} if several or arg == NONE or func == "rate" else {r for r in refs if isinstance(r, int)} or {o}) for o in owners] or \
        [Value(unknown=lost, measure=arg, aggregate=func)]


def _value(rel: Rel, owner, main: tuple, func, arg: tuple, only: tuple, lost: dict, ck: periods.Clock, divisor, fed_by: set) -> Value:
    v = Value(owner, dict(rel.refs), list(dict.fromkeys(rel.refs[r] for r in rel.refs if r in fed_by)), func, plain(arg), rows=dict(rel.rows), unknown=lost, divisor=divisor)
    if None in v.tables:
        lost.setdefault("source", "table_function")
    must, may = [*rel.where, *Reader.conjuncts(only)], []
    for j in rel.joins:
        if owner in j.right:
            must += j.on
        else:
            v.optional |= j.right
            may += j.on
    kept = []
    for c, sure in [(c, True) for c in must] + [(c, False) for c in may]:
        refs = {r for x in columns(c) for r in (x[1] if isinstance(x[1], tuple) else (x[1],))}
        if len(refs) < 2:
            if sure:
                kept.append(c)
            else:
                v.pinned |= {(f.ref, f.column.lower()) for f in _single(c, ck)}
        elif c[0] == "cmp" and c[1] == "=" and len({x[1] for x in columns(c)}) == 2 and not any(isinstance(x[1], tuple) for x in columns(c)) and _side(c[2]) and _side(c[3]):
            v.edges.append((_side(c[2]), _side(c[3])))
        elif any(isinstance(x[1], tuple) for x in columns(c)) and len({x[1] for x in columns(c)}) == 1 and len(set(columns(c))) == 1:
            kept.append(c)      # a condition on one column that is not qualified
        else:
            lost.setdefault("join", "join_condition")
    found = Conditions(ck)
    cases = found.cases(("and", *kept) if kept else TRUE)
    when, v.filters, v.mixed, more = found.merge(cases)
    for f, why in more.items():
        lost.setdefault(f, why)
    v.loose = found.loose
    if when is not None:
        ref, name = when.family[0], when.family[2] if when.family[1] == "column" else "_".join([*when.family[2:], "month"])
        v.dated_by, v.dated_on = ref, name
        if "window" not in lost and ref != owner and len(rel.refs) > 1:
            # A period on another table's column counts only when that table is a calendar: joined to the figure's rows on a date.
            links = [(x, y) for a, b in v.edges for x, y in ((a, b), (b, a)) if isinstance(ref, int) and x[0] == ref and y[0] == owner and periods.role(x[1]) and periods.role(y[1])]
            if not links or periods.event(name):
                lost["window"] = "date_of_another_table"
            elif len(links) > 1 or links[0][0][2] is not True or not links[0][1][2]:
                lost["window"] = "date_moved"            # joined a month away, or on two dates
            else:
                v.dated_on, v.dated_as = links[0][1][1], links[0][0][1]
    if "window" not in lost:
        try:
            v.period = periods.readings(when) if when is not None else (periods.ALL,)
        except CannotTell as e:
            lost["window"] = e.reason
    v.label = _label(kept) if lost.get("window") in (None, "unknown_period", "date_of_another_table") else None       # a second date column is no label, whatever it is called
    v.held = {(f.ref, f.column.lower()): f.under for f in v.filters if f.op == "in" and len(f.values) == 1}
    if when is not None and when.family[1] == "column" and any(periods.role(when.family[2]) == "period" and len(p) == 1 for p in v.period):
        v.held[when.family[0], when.family[2]] = frozenset()
    v.pinned |= {c for c, under in v.held.items() if not under}
    v.keys = [k for k in rel.keys if not _held(k, v, when, ck)]
    if (why := next((w for k in v.keys if (w := unknown(k))), None)):      # it may put every row in one group
        lost.setdefault("grain", why)
    if main[0] == "nest":
        inner = [k for k in main[4:] if not _held(k, v, when, ck)]
        v.aggregate = main[2][1] if not inner and not main[3] else f"{func}_of_{main[2][1]}"
    if func and "distinct" in v.rows:
        one = v.rows["distinct"]
        if one[0] != "unk" and plain(one) == v.measure:
            v.rows.pop("distinct")
            v.aggregate = func if func in ("min", "max") else func + "_distinct"
        elif func == "count" and arg == NONE:
            # COUNT(*) over the distinct values of one column counts them, and the empty value too unless it is left out
            full = next((f for f in v.filters if one[:2] == ("col", f.ref) and f.column.lower() == one[2].lower() and f.op == "notnull" and not f.values), None)
            if full and not v.mixed:
                v.rows.pop("distinct")
                v.filters.remove(full)
                v.aggregate, v.measure = "count_distinct", plain(one)
            else:
                lost.setdefault("measure", "distinct_rows")
                lost.setdefault("aggregate", "distinct_rows")
    for r in rel.refs:
        if r != owner and rel.refs[r] is None:
            lost.setdefault("join", "table_function")
    return v


def _side(e: tuple) -> tuple | None:
    """One side of a join condition: (source, column, how): True for the bare column, "day" for its day, False for anything else made of it."""
    x = e
    while x[0] == "fn" and x[1] in ("text", "cast") and len(x) == 3:
        x = x[2]
    cols = columns(e)
    if x[0] == "fn" and (x[1] in ("to_date", "to_ts") or x[1:3] == ("trunc", "day")) and x[-1][0] == "col":
        return x[-1][1], x[-1][2].lower(), "day"
    return (x[1], x[2].lower(), True) if x[0] == "col" else (cols[0][1], cols[0][2].lower(), False) if len(cols) == 1 and not unknown(e) else None


def _label(conditions: list) -> tuple | None:
    """(the row source, the name of the period), when one plain `period = 'last_30_days'` is all that is said of any time."""
    timed = [c for c in conditions if unknown(c) or any(periods.role(x[2]) for x in columns(c))]
    if len(timed) != 1 or timed[0][:2] != ("cmp", "="):
        return None
    x, y = sorted(timed[0][2:4], key=lambda e: e[0] != "col")
    return (x[1], y[1]) if x[0] == "col" and not isinstance(x[1], tuple) and periods.role(x[2]) == "period" and y[0] == "lit" and isinstance(y[1], str) else None


def _single(c: tuple, ck) -> list[Filter]:
    cases = Conditions(ck).cases(c)
    return [f for f in cases[0] if isinstance(f, Filter) and f.op == "in" and len(f.values) == 1] if len(cases) == 1 else []


def _same_in_all(e, held: dict) -> bool:
    """`region`, where every row has region = 'west'. With upper(region) = 'WEST' the rows may still spell it in two ways, and only a
    key that drops the case as well is the same for all."""
    if not isinstance(e, tuple) or e[:1] == ("lit",):
        return True
    x, _ = _bare(e)
    under = held.get((x[1], x[2].lower())) if x[0] == "col" else None
    return under is not None and under <= _under(e) or e[0] == "fn" and all(_same_in_all(a, held) for a in e[2:])


def _held(key: tuple, v: Value, when, ck: periods.Clock) -> bool:
    """Is a grouping key the same for every row, so that it splits nothing?"""
    if key[0] == "lit":
        return True
    cols = columns(key)
    if unknown(key) or not cols:
        return False
    if _same_in_all(key, v.held):
        return True
    if len(set(cols)) != 1 or when is None or "window" in v.unknown or len(v.period) != 1 or v.mixed or periods.family(cols[0][1], cols[0][2]) != when.family:
        return False
    period = periods.as_interval(v.period[0])
    if period is None or (period.end - period.start).days > 400:
        return False
    kind = periods.role(cols[0][2])
    e = key if key[0] != "col" else ("fn", "trunc", kind, key) if kind in ("year", "month", "quarter", "week") else key
    if e[0] == "col" and v.period[0] and when.kind != "date":
        return False
    try:
        from datetime import timedelta
        return len({periods.value(e, period.start + timedelta(days=i), ck) for i in range((period.end - period.start).days)}) == 1
    except (CannotTell, ValueError, TypeError):
        return False


def _joined(parts: list[Value]) -> Value:
    """One figure added up over the branches of a UNION ALL."""
    a, lost = parts[0], {}
    for p in parts:
        for k, why in p.unknown.items():
            lost.setdefault(k, why)
    out = replace(a, tables=list(dict.fromkeys(t for p in parts for t in p.tables)), rows={k: x for p in parts for k, x in p.rows.items()}, unknown=lost)
    if len({p.measure for p in parts}) > 1 or len({p.divisor for p in parts}) > 1:
        lost.setdefault("measure", "union_branches")
    if len({p.aggregate for p in parts}) > 1 or (a.aggregate or "").startswith(("avg_", "median", "count_distinct")):
        lost.setdefault("aggregate", "union_branches")
    if any(_joins(p) != _joins(a) for p in parts):
        lost.setdefault("join", "union_branches")
    if len({periods.event(p.dated_on) for p in parts if p.dated_on}) > 1:
        lost.setdefault("window", "union_branches")
    if any([plain(k) for k in p.keys] != [plain(k) for k in a.keys] for p in parts):
        lost.setdefault("grain", "union_branches")
    if len(out.tables) > 1:
        lost.setdefault("window", "union_branches") if len({p.period for p in parts}) > 1 else None
        lost.setdefault("filter", "union_branches") if len({_unsourced(p.filters) for p in parts}) > 1 else None
        return out
    if {"window", "filter"} & set(lost) or any(len(p.period) != 1 for p in parts):
        return _no_rows(out, "union_branches")
    same_filters, same_period = len({_unsourced(p.filters) for p in parts}) == 1, len({p.period for p in parts}) == 1
    overlap = False
    if same_filters:
        whole = parts[0].period[0]
        for p in parts[1:]:
            overlap = overlap or bool(periods.common(whole, p.period[0]))
            whole = periods.union(whole, p.period[0])
        out.period = (whole,)
    elif same_period:
        split = [[f for f in p.filters if (_unsourced([f])) not in {_unsourced([g]) for g in a.filters} or p is a] for p in parts]
        common = [f for f in a.filters if all(_unsourced([f]) in {_unsourced([g]) for g in p.filters} for p in parts)]
        split = [[f for f in p.filters if _unsourced([f]) not in {_unsourced([g]) for g in common}] for p in parts]
        if not all(split):      # one branch keeps every row the others keep a part of: that part is there twice
            overlap, out.filters = True, common
        elif any(len(s) != 1 or s[0].op != "in" or (s[0].column.lower(), s[0].any_case) != (split[0][0].column.lower(), split[0][0].any_case) for s in split):
            return _no_rows(out, "union_branches")
        else:
            values = [_lowered(s[0]).values for s in split]
            overlap = len(frozenset().union(*values)) < sum(map(len, values))
            out.filters = [*common, replace(split[0][0], values=frozenset().union(*values), under=frozenset().union(*(s[0].under for s in split)))]
    else:
        return _no_rows(out, "union_branches")
    if overlap and a.aggregate not in ("min", "max"):
        out.rows["repeated"] = True
    return out


def _joins(v: Value) -> tuple:
    """How the tables of one branch are joined, by name."""
    if len(v.refs) == 1:
        return ()
    side = lambda s: (v.refs.get(s[0]) or "?", s[1], str(s[2]))  # noqa: E731
    return tuple(v.refs.values()), frozenset(frozenset(map(side, e)) for e in v.edges), frozenset(v.refs[r] or "?" for r in v.optional if r in v.refs)


def _unsourced(filters: list) -> frozenset:
    return frozenset((f.column.lower(), f.op, f.values, f.any_case) for f in map(_lowered, filters))


def _no_rows(v: Value, reason: str) -> Value:
    for f in ("window", "filter", "rows"):
        v.unknown.setdefault(f, reason)
    return v


def _parse(sql: str):
    if len(sql) > MAX_CHARS:
        raise Refused("too_large")
    try:
        trees = [t for t in sqlglot.parse(sql, read="databricks") if t is not None and not isinstance(t, exp.Semicolon)]
    except RecursionError:
        raise Refused("too_large") from None
    except Exception:      # a parse error, or a token it cannot read: both quote the statement, so nothing of them is kept
        raise Refused("unknown_syntax") from None
    if len(trees) != 1:
        raise Refused("not_a_query" if not trees else "several_statements")
    if any(isinstance(n, exp.Command) for n in trees[0].walk()):
        raise Refused("not_a_query" if isinstance(trees[0], exp.Command) else "unknown_syntax")
    if not isinstance(trees[0], (exp.Select, exp.Union, exp.Subquery)):
        raise Refused("not_a_query")
    return trees[0]


def read(sql: str | None, at: str | None, tz: str = "UTC", fiscal: int | None = None) -> QueryShape:
    """The shape of one statement, with relative dates worked out as of `at`. `fiscal` is the first month of the fiscal year.

    It never raises. Whatever it could not follow is in `reasons`."""
    if not sql or not sql.strip():
        return QueryShape(reasons=["no_sql"])
    try:
        return _read(sql, periods.clock(at, tz, fiscal))
    except Refused as e:
        return QueryShape(reasons=[e.reason])
    except RecursionError:
        return QueryShape(reasons=["too_large"])
    except Exception:      # a fault in this module must not become a fault in a case; a test holds that no known statement gets here
        return QueryShape(reasons=["reader_failed"])


def _read(sql: str, ck: periods.Clock) -> QueryShape:
    reader = Reader()
    tree = _parse(sql)
    rel = reader.query(tree, {})
    rels = [rel] if not rel.parts else rel.parts
    if rel.parts and rel.merged:
        figures = []
        for i in _figures(rel.parts[0]):
            options = [_values(p, p.out[i][1], ck) for p in rel.parts]
            n = min(map(len, options))
            figures.append([_joined([o[k] for o in options]) for k in range(n)])
    else:
        figures = [_values(r, r.out[i][1], ck) for r in rels for i in _figures(r)]
        if not figures:
            figures = [[Value(refs=dict(r.refs), tables=[t for t in r.refs.values() if t], unknown={"measure": "no_figure", "aggregate": "no_figure", **r.unknown})] for r in rels]
    s = QueryShape(values=figures, periods=list(dict.fromkeys(reader.periods)), renames=[(n, e) for n, e in reader.renames], today=ck.now.date() if ck.now else None)
    lost = [w for alts in figures for v in alts for w in v.unknown.values()]
    s.odd = {"_".join(n.name.split()).lower() for n in tree.find_all(exp.Identifier) if not _PLAIN_NAME.fullmatch(n.name)}
    s.reasons = list(dict.fromkeys(lost))
    s.quality = "partial" if set(lost) - DOUBTS else "exact"
    every = [v for alts in figures for v in alts]
    fed = [t for v in every for t in v.tables if t]
    s.tables = list(dict.fromkeys(fed + [t for v in every for t in v.refs.values() if t] + reader.filter_tables))
    s.lineage = {n: list(dict.fromkeys(f"{r.refs.get(c[1]) or '?'}.{c[2]}" if isinstance(c[1], int) else c[2] for c in columns(e))) for r in rels for n, e in r.out}
    s.aggregates = list(dict.fromkeys(v.aggregate for v in every if v.aggregate))
    first = every[0]
    s.window = periods.as_interval(first.period[0]) if len(first.period) == 1 and "window" not in first.unknown and not first.mixed else None
    s.filters = {f.column: next(iter(f.values)) if len(f.values) == 1 else sorted(f.values, key=str) for f in first.filters if f.op == "in"}
    s.joins = [{"table": t, "kind": "left" if r in first.optional else "inner"} for r, t in first.refs.items() if r != first.owner]
    s.flags = list(dict.fromkeys(k for v in every for k in [*v.rows, *(["mixed"] if v.mixed else []), *(["grouped"] if v.keys else []),
                                                            *(["unbounded"] if any(p and (p[0][0] <= periods.LO or p[-1][1] >= periods.HI) for p in v.period) else [])]))
    return s


@lru_cache(maxsize=2048)
def expression(text: str) -> tuple | None:
    """A measure given as a column name or an expression: (aggregate or None, expression in one fixed form, what it is divided by)."""
    try:
        node = _parse(f"SELECT {text} FROM t")
        rel = Reader().query(node, {})
        e, by, _ = core(rel.out[0][1])
        x, per = _measured(e[2] if e[0] == "agg" else e)
        return None if len(rel.out) != 1 or unknown(e) else (e[1], plain(x), by * per) if e[0] == "agg" and e[3] == TRUE else (None, plain(x), by * per) if not _has_agg(e) else None
    except (Refused, RecursionError, IndexError, KeyError, AttributeError):
        return None


def moments(conditions: list, ck: periods.Clock) -> tuple:
    """The sets of moments that date conditions given as SQL text may stand for. Empty when that cannot be told."""
    try:
        reader, kept = Reader(), []
        for text in conditions:
            rel = reader.query(_parse(f"SELECT 1 FROM t WHERE ({text})"), {})
            kept += rel.where
        refs = {c: ("col", 1, c[2]) for k in kept for c in columns(k)}
        kept = [_swap(k, refs) for k in kept]
        found = Conditions(ck)
        when, filters, mixed, lost = found.merge(found.cases(("and", *kept) if kept else TRUE))
        filters = [f for f in filters if not (f.op == "notnull" and when is not None and f.column.lower() == when.family[-1])]      # a day in a period is not empty
        return periods.readings(when) if when is not None and not filters and not mixed and not lost else ()
    except (Refused, CannotTell, RecursionError):
        return ()


def _swap(e, refs: dict):
    return refs[e] if e in refs else tuple(_swap(x, refs) if isinstance(x, tuple) else x for x in e)
