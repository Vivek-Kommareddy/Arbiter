"""What one figure was made of, and what it would have been otherwise.

`read` puts the statement Genie One ran beside the certified route, clause by clause. `Bench` turns any mix of the two into one
read-only query of the closed form (core/certified.py) and asks the platform to run it on the certified source. The Repairer,
the Lineage agent, the Sceptic and the Diagnoser all ask their "what if" through here, so that they mean the same thing by it.

A clause that cannot be put in the closed form is None, and any figure that needs it is None too: not known, never guessed.
The values of the conditions stay in here. A finding gets the clause's name, dates and figures only.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field
from datetime import date

from agents.base import Ctx
from board.findings import CLAIMS, Finding
from core import periods, sqldiff, sqlshape, util
from core.platform import CertifiedRoute, Interval, RecomputeSpec

SILENT = ("not_stated", "not_known", "segment_column_not_stated")      # why a comparison could not be made: the certified route does not say
CLAUSES = ("source", "measure", "aggregate", "window", "filter", "join")      # as `minimal_repair` and `gap_part` name them
FIRST, LAST = date(1900, 1, 1), date(9999, 12, 31)      # an open side of a period: every row there is
WHY = {"no_route": "not_configured", "not_cleared": "no_access"}      # any other reason: the query does not fit
GAPS = {f: tuple(kind[5:].split("|")) for f, kind in CLAIMS["could_not_check"].items()}
_NAME = re.compile(r"(agent:)?[A-Za-z0-9_$\-]+(\.[A-Za-z0-9_$\-]+){0,3}")
EXACT = 0.001               # two figures that agree to the digits an answer is written with
AGGREGATES = ("sum", "avg", "min", "max", "count", "count_distinct")


@dataclass(frozen=True)
class Share:
    """A rate as a statement works it out: of all rows, those where `column` has one of these values, times a round number."""
    column: str
    values: tuple
    times: float


@dataclass(frozen=True)
class Not:
    """A condition turned round: every row but those with one of these values."""
    values: tuple

    def __str__(self) -> str:
        return "not " + ", ".join(sorted(map(str, self.values)))


@dataclass
class Reading:
    route: CertifiedRoute | None = None
    quality: str = "unreadable"
    shape: sqlshape.QueryShape | None = None
    value: sqlshape.Value | None = None                     # the one figure the statement returns, None when that is not clear
    parts: list = field(default_factory=list)               # sqldiff.Part: every comparison, those that cannot be told as well
    certified: dict = field(default_factory=dict)           # clause -> how the certified figure has it
    used: dict = field(default_factory=dict)                # clause -> how the statement has it

    @property
    def tables(self) -> list[str]:
        """The tables the statement's figure is read from or held to."""
        return list(dict.fromkeys(t for t in [*self.value.tables, *self.value.refs.values()] if t)) if self.value else []

    def differ(self) -> list[str]:
        """The clauses that are told to be different, in the order of CLAUSES."""
        found = {p.part for p in self.parts if p.outcome == "different"}
        return [c for c in CLAUSES if c in found]

    def changed(self) -> list[str]:
        """The clauses the statement has otherwise than the certified route, by the words of both. The table is not among them: no
        figure of another table can be asked for here."""
        told = isinstance(self.used.get("measure"), Share) and "measure" in self.differ()      # the same column and another value of it: only the figures say so
        return [c for c in CLAUSES if c != "source" and (self._otherwise(self.used.get(c), self.certified.get(c)) or c == "measure" and told)]

    def taken_as_certified(self, part: str) -> bool:
        """Was this part of the statement put into the query the certified way, or left out of it? A rate that may count another value was not."""
        a, b = self.used.get(part), self.certified.get(part)
        return part not in self.used or None not in (a, b) and not isinstance(a, Share) and not self._otherwise(a, b)

    def counted(self) -> bool:
        """The statement counts rows. It names no column, so it cannot be said to have added up the wrong one."""
        return bool(self.value) and self.value.aggregate == "count" and self.value.measure == sqlshape.NONE

    def elsewhere(self) -> bool:
        """The figure was read from another table than the certified one, or that cannot be ruled out."""
        a, b = self.used.get("source"), self.certified.get("source")
        return not (a and b and sqldiff._table(a, b))

    @staticmethod
    def _otherwise(a, b) -> bool:
        if a is None or b is None:
            return False
        a, b = (x.column if isinstance(x, Share) else x for x in (a, b))
        if isinstance(a, str):
            return a.lower() != b.lower()
        if isinstance(a, dict):
            a, b = ({k.lower(): sorted(map(str, v)) if isinstance(v, list) else v if isinstance(v, dict) else [str(v)] for k, v in f.items()} for f in (a, b))
        return a != b

    def open(self) -> list[str]:
        """The clauses of the statement nobody could settle. What the certified route itself does not say is not among them."""
        return list(dict.fromkeys(p.part for p in self.parts if p.outcome == "cannot_tell" and p.why not in SILENT and p.part in (*CLAUSES, "rows")))


def route(ctx, question: str | None = None) -> CertifiedRoute | None:
    """The certified route of a question, or failing that the ontology's word about it: a table, a column and a period, and nothing about how they are added up."""
    at = ctx.turn.get("time")
    found = ctx.platform.certified_route(question or ctx.asked().question, at)
    c = ctx.context() if question is None else ctx.platform.describe(question) if found is None else None
    if found is None and (c.source or c.measure):
        window = periods.window(c.window, at, ctx.cfg.get("calendar.fiscal_year_start_month", 1), ctx.cfg.get("calendar.timezone", "UTC"))
        return CertifiedRoute(c.source, c.measure, None, window, segment=c.segment, agent=c.agent, provenance="ontology", unknown=["aggregate", "filters"])
    return found


def read(ctx, question: str | None = None) -> Reading:
    """The statement of this turn against the certified route of `question`: what was asked, when none is given, or the metric the
    statement took where the question fits several."""
    if question is None and ctx.context().ambiguous and (r := meant(ctx)):
        return r
    turn, certified = ctx.turn, route(ctx, question)
    tz, fiscal = ctx.cfg.get("calendar.timezone", "UTC"), ctx.cfg.get("calendar.fiscal_year_start_month", 1)
    out = Reading(certified)
    if not ctx.cfg.get("features.sql_parser", True):
        return out
    shape = sqlshape.read(turn.get("sql"), turn.get("time"), tz, fiscal)
    out.quality, out.shape = shape.quality, shape
    out.value = _one(shape, certified)
    if certified:
        out.certified = _certified(certified)
        out.parts = sqldiff.compare(shape, certified, turn.get("agent"), _repeats(ctx, shape, certified))
        if out.certified["window"] and out.value:
            out.quality = sqldiff.by_name(shape, out.parts, ctx.context().window or ctx.asked().window)
        out.used = _used(out.value, certified, {p.part for p in out.parts} - {p.part for p in out.parts if p.outcome != "same"}) if out.value else {}
    elif out.value:         # nobody can say what the figure should be made of. What the statement made it of can still be asked for again
        out.used = _used(out.value, CertifiedRoute(out.value.tables[0] if len(out.value.tables) == 1 else None), set())
    if (join := out.used.get("join")):
        join["table"] = full_name(ctx, join["table"])
    return out


def meant(ctx) -> Reading | None:
    """A question that fits several metrics, with the statement read against the one it did work out. By its words, on whatever table
    it read: what else is wrong with the statement has to show as well. None: it works out none of them."""
    near = [read(ctx, v.question) for v in [v for v in ctx.context().variants if v.kind == "neighbor_metric"][:4]]
    fits = [r for r in near if r.route and None not in [d.get(c) for d in (r.used, r.certified) for c in ("measure", "aggregate")] and not {"measure", "aggregate"} & set(r.changed())]
    return min(fits, key=lambda r: len(r.differ()), default=None)


def taken(ctx, said: float | None, budget: float) -> tuple[Bench, float] | None:
    """The answer as another metric's figure: the statement is the same as that metric's certified route in every part and was read
    whole, and the route gives `said` to the digit. (what it was worked out with, the figure). None: it is nobody's in full, or that is not known."""
    r = meant(ctx) if said is not None else None
    if r is None:
        return None
    bench = Bench(ctx, r, budget)
    settle(bench, said, ctx.cfg.threshold("judge_tolerance", 0.02))
    whole = r.quality == "exact" and not r.differ() and not r.open() and all(p.part != "measure" or p.outcome == "same" for p in r.parts)
    v = bench.value(bench.mix()) if whole else None
    return (bench, v) if exact(v, said) else None


class Board:
    """A case whose board is read once: the findings as they stood when an agent began, for one statement instead of ten. All else is the case's own."""

    def __init__(self, ctx):
        self._ctx, self._rows = ctx, ctx.findings()

    def findings(self, claim: str | None = None, agent: str | None = None) -> list[dict]:
        return [f for f in self._rows if claim in (None, f["claim"]) and agent in (None, f["agent"])]

    all, first = Ctx.all, Ctx.first

    def __getattr__(self, name):
        return getattr(self._ctx, name)


def is_name(v) -> bool:
    return isinstance(v, str) and len(v) <= 160 and bool(_NAME.fullmatch(v))


def shown(r: Reading, v: str | None) -> str | None:
    """A name from the statement as a finding may carry it. One written with spaces or signs is text somebody typed: it stays here."""
    odd = r.shape.odd if r.shape else set()
    return v if v and is_name(v) and v.lower() not in odd and not any(p.lower() in odd for p in v.split(".")) else None


def columns(r: Reading, table: str) -> set[str]:
    """The columns of one table that the statement's figure uses, or the certified figure's when the statement was not read. Empty: not known."""
    v, out = r.value, set()
    if v is None:
        if r.route and sqldiff._table(table, r.route.source) and r.route.time_column:       # without it one column in use is missing, and the list may not be used to leave a table out
            out = {r.route.measure, r.route.time_column, *(r.route.filters or {})}
        return {str(c).lower() for c in out if c}
    refs = {ref for ref, t in v.refs.items() if sqldiff._table(t, table)}
    if any(k in v.unknown for k in ("measure", "filter", "window", "join")) and v.unknown.get("aggregate") != "several_aggregates":
        return set()
    out = {f.column for f in v.filters if f.ref in refs} | {e[1] for edge in v.edges for e in edge if e[0] in refs}
    out |= sqldiff._cols(v.measure) if v.owner in refs else set()
    out |= {v.dated_on} if v.dated_by in refs else set()
    out = {str(c).lower() for c in out if c}
    return out if v.unknown.get("aggregate") != "several_aggregates" else out | columns(Reading(r.route), table)


def gaps(ctx) -> list[Finding]:
    """What the platform could not read since it was last asked, as findings."""
    out = [(g.get("what"), g.get("reason")) for g in [*(getattr(ctx, "gaps", None) or []), *(ctx.platform.gaps() or [])]]
    return [Finding("", "could_not_check", {"what": w, "reason": why}, [], 0.9) for w, why in dict.fromkeys(out) if w in GAPS["what"] and why in GAPS["reason"]]


def full_name(ctx, table: str) -> str:
    """The name a table is cited by, when the statement writes it without its catalog or schema."""
    return next((a for a in ctx.turn.get("cited_assets") or [] if a.count(".") > table.count(".") and sqldiff._table(table, a)), table)


def _one(shape, route) -> sqlshape.Value | None:
    """The figure, when the statement returns one, and one reading of it. An unqualified column that may be of two tables is the certified one's."""
    if len(shape.values) != 1:
        return None
    alts = shape.values[0]
    alts = sqldiff.counted_from(alts, route) if route and len(alts) > 1 else alts
    near = [v for v in alts if route and v.tables and all(sqldiff._table(t, route.source) for t in v.tables)]
    v = alts[0] if len(alts) == 1 else near[0] if len(near) == 1 else None
    return None if v is None or v.unknown.get("measure") == "no_figure" else v        # a statement that returns no figure says nothing about one


def _repeats(ctx, shape, route) -> dict:
    """How often one join key occurs in a joined table whose key the route does not give."""
    out: dict = {}
    for v in (x for alts in shape.values for x in alts):
        for ref, table in v.refs.items():
            keys = tuple(sorted({s[1] for edge in v.edges for s in edge if s[0] == ref and s[2] is True}))
            if table and ref != v.owner and keys and (table, keys) not in out and not any(sqldiff._table(table, t) for t in route.unique_keys or {}):
                if (rows := ctx.platform.join_max_rows(table, list(keys))) is not None:
                    out[(table, keys)] = rows
    return out


def _certified(r: CertifiedRoute) -> dict:
    """A clause the route does not know is None. Its joins are left out: they may only look something up, which changes no figure."""
    unknown, joins = set(r.unknown or []), [j for j in r.joins or [] if not (isinstance(j, dict) and (j.get("optional") or j.get("kind") in ("left", "many_to_one")))]
    return {"source": None if "source" in unknown else r.source, "measure": None if "measure" in unknown else r.measure, "aggregate": None if "aggregate" in unknown else r.aggregate,
            "window": None if "window" in unknown else r.window, "filter": None if {"filters", "segment"} & unknown or r.segment and not r.filters else dict(r.filters or {}),
            "join": None if joins else {}}


def _used(v: sqlshape.Value, r: CertifiedRoute, same: set) -> dict:
    """The statement's own clauses. One that is the same as the certified one is taken from there: it is already in the closed form."""
    ours, out = _certified(r), {}
    out["source"] = v.tables[0] if len(v.tables) == 1 and "source" not in v.unknown else None
    col = "*" if v.measure == sqlshape.NONE and v.aggregate == "count" else v.measure[1] if v.measure[0] == "col" and v.divisor == 1 else None
    if v.aggregate == "rate" and v.measure[:2] == ("fn", "is"):
        col = Share(v.measure[2][1], tuple(x[1] for x in v.measure[3:]), float(1 / v.divisor))
    out["measure"] = None if "measure" in v.unknown else col
    out["aggregate"] = v.aggregate if "aggregate" not in v.unknown and v.aggregate in (*AGGREGATES, "rate") else None
    if v.unknown.get("aggregate") == "several_aggregates":      # a rate: nothing said it is another one than the certified
        out["measure"], out["aggregate"] = ours["measure"], ours["aggregate"]
    out["window"] = held[0] if len(held := windows(v)) == 1 else None
    plain = [f for f in v.filters if f.op in ("in", "not in") and f.column and f.values]
    out["filter"] = None if "filter" in v.unknown and v.unknown["filter"] != "several_aggregates" or v.mixed or len(plain) != len(v.filters) or len({f.column.lower() for f in plain}) != len(plain) else \
        {f.column: Not(tuple(sorted(f.values, key=str))) if f.op == "not in" else next(iter(f.values)) if len(f.values) == 1 else sorted(f.values, key=str) for f in plain}
    fans = [(r2, t) for r2, t in v.refs.items() if r2 != v.owner and t and not sqldiff._stated(t, r)]
    out["join"] = {} if not fans else _fan(v, *fans[0]) if len(fans) == 1 and "join" not in v.unknown else None
    if v.rows or "rows" in v.unknown:       # a limit, a sample, a HAVING: the closed form has no such thing
        out["rows"] = None
    for c in same:
        if c in out and ours.get(c) is not None:
            out[c] = ours[c]
    if out["measure"] == "*" and ours["measure"] and out["source"] and sqldiff._table(out["source"], r.source) and ours["aggregate"] == "count":
        out["measure"] = ours["measure"]
    elif out["measure"] == "*":
        key = next((k for t, k in (r.unique_keys or {}).items() if sqldiff._table(t, r.source)), None)
        out["measure"] = key[0] if key and len(key) == 1 else "*"
    return out


def windows(v: sqlshape.Value | None) -> list[Interval]:
    """Every period the statement's dates may stand for. More than one where it depends on what the column holds: up to
    midnight of the 31st is the whole of the 31st in a column of dates and none of it in a column of times."""
    if v is None or "window" in v.unknown or v.mixed or any(len(p) != 1 for p in v.period):
        return []
    out = []
    for (lo, hi), in v.period:
        hi -= hi < periods.HI and hi % periods.DAY == 1        # the one moment of midnight itself
        if lo > periods.LO and lo % periods.DAY or hi < periods.HI and hi % periods.DAY:
            return []
        out.append(Interval(FIRST if lo <= periods.LO else periods.day_of(lo), LAST if hi >= periods.HI else periods.day_of(hi)))
    return [w for n, w in enumerate(out) if w not in out[:n]]


def _fan(v: sqlshape.Value, ref, table: str) -> dict | None:
    on = {}
    for a, b in v.edges:
        mine, other = (a, b) if a[0] == ref else (b, a)
        if mine[0] != ref:
            continue
        if other[0] != v.owner or mine[2] is not True or other[2] is not True:
            return None
        on[other[1]] = mine[1]
    return {"table": table, "on": on, "kind": "left" if ref in v.optional else "inner"} if on else None


class Bench:
    """Read-only figures for one agent's run on one case, up to a budget, with what they cost. Each is asked for once in an
    investigation: what one agent has had worked out, the next one reads for nothing."""

    def __init__(self, ctx, reading: Reading, budget: float):
        self.ctx, self.r, self.budget = ctx, reading, budget
        self.cost, self.asked = 0.0, 0
        self._kept: dict = vars(getattr(ctx, "_ctx", ctx)).setdefault("_figures", {})     # (query, version) -> (figure, why there is none)
        self.why: str | None = None             # why the last figure that could not be had was not, as `could_not_check` says it

    def spec(self, clauses: dict) -> RecomputeSpec | None:
        c, source = clauses, self.r.certified.get("source")
        if c.get("rows", 0) is None or isinstance(c.get("measure"), Share) or any(isinstance(x, Not) for x in (c.get("filter") or {}).values()) or any(c.get(k) is None for k in CLAUSES) or self.r.route and not sqldiff._table(c["source"], source):
            return None
        return RecomputeSpec(source or c["source"], c["measure"], c["aggregate"], c["window"], dict(c["filter"]), dict(c["join"]) or None)

    def mix(self, used: list | tuple = (), **other) -> dict:
        """The certified clauses, with those named in `used` as the statement has them, and any in `other` as given."""
        return {**self.r.certified, **{c: self.r.used.get(c) for c in used}, **other}

    def value(self, clauses: dict, version_at: str | None = None) -> float | None:
        """The figure of this mix, now or on the table as it stood at a time. None: not in the closed form, refused, or out of budget."""
        if isinstance(clauses.get("measure"), Share):
            return self._share(clauses, version_at)
        if any(isinstance(x, Not) for x in (clauses.get("filter") or {}).values()):
            return self._without(clauses, version_at)
        spec = self.spec(clauses)
        if spec is None:
            self.why = "malformed"
            return None
        key = (repr(spec), version_at)
        if key not in self._kept:
            if self.cost + self._dearest() > self.budget + 1e-9:
                return None
            v = self.ctx.platform.value_as_of(spec, version_at) if version_at else self.ctx.platform.recompute(spec, self.ctx.turn.get("time"))
            self.cost, self.asked = round(self.cost + (v.cost or 0.0), 4), self.asked + 1
            self._kept[key] = v.value, v.reason if v.value is None else None
        value, reason = self._kept[key]
        if value is None:
            self.why = WHY.get(reason, "malformed")
        return value

    def _share(self, clauses: dict, version_at: str | None) -> float | None:
        """A rate is no query of the closed form, and two counts are: the rows that count, and all of them."""
        s, held = clauses["measure"], clauses.get("filter")
        if clauses.get("aggregate") != "rate" or held is None or s.column.lower() in {c.lower() for c in held}:
            self.why = "malformed"
            return None
        rows = {**clauses, "measure": self._key() or "*", "aggregate": "count"}
        every = self.value(rows, version_at)
        some = self.value({**rows, "filter": {**held, s.column: s.values[0] if len(s.values) == 1 else list(s.values)}}, version_at) if every else None
        return None if some is None else round(s.times * some / every, 6)

    def _without(self, clauses: dict, version_at: str | None) -> float | None:
        """A condition turned round is no query of the closed form. All rows less those it leaves out are two of them, for what can
        be taken away. Rows that hold nothing in that column are counted in: where there are any, the figure is not the statement's."""
        if clauses.get("aggregate") == "avg":
            total, rows = (self.value({**clauses, "aggregate": a}, version_at) for a in ("sum", "count"))
            return total / rows if total is not None and rows else None
        if clauses.get("aggregate") not in ("sum", "count"):
            self.why = "malformed"
            return None
        held = clauses["filter"]
        column, out = next((c, x) for c, x in held.items() if isinstance(x, Not))
        rest = {c: x for c, x in held.items() if c != column}
        every = self.value({**clauses, "filter": rest}, version_at)
        some = self.value({**clauses, "filter": {**rest, column: out.values[0] if len(out.values) == 1 else list(out.values)}}, version_at) if every is not None else None
        return None if some is None else every - some

    def empty(self, clauses: dict, version_at: str | None = None) -> bool | None:
        """Is there no row at all for this mix? Rows are counted where the figure itself is a rate, or has no closed form. None: not known."""
        for c in (clauses, {**clauses, "measure": self._key() or "*", "aggregate": "count"}):
            v, spec = self.value(c, version_at), self.spec(c)
            if v is not None:
                return v == 0 if c["aggregate"] in ("count", "count_distinct") else False
            if spec is not None and self._kept.get((repr(spec), version_at)) == (None, "no_number"):
                return True
        return None

    def _key(self) -> str | None:
        """The column that names a row of the certified source, where the route says so."""
        r = self.r.route
        return next((k[0] for t, k in (r.unique_keys or {}).items() if len(k) == 1 and sqldiff._table(t, r.source)), None) if r else None

    def _dearest(self) -> float:
        return max(float(self.ctx.cfg.get("budget.cost_per_recompute", 0.02)), self.cost / self.asked if self.asked else 0.0)


def readings(ctx, bench: Bench) -> list[float | None]:
    """The certified figure of every metric the question fits, None where it is not known. Paid from `bench`."""
    got = []
    for v in [v for v in ctx.context().variants if v.kind == "neighbor_metric"][:4]:
        r = read(ctx, v.question)
        other = Bench(ctx, r, bench.budget - bench.cost)
        got.append(other.value(other.mix()) if r.route else None)
        bench.cost = round(bench.cost + other.cost, 4)
    return got


def readings_differ(ctx, bench: Bench) -> bool | None:
    """Was there anything to ask? Two readings of a question that give one and the same figure need no question back. Paid from `bench`."""
    tol, got = ctx.cfg.threshold("judge_tolerance", 0.02), readings(ctx, bench)
    known = [v for v in got if v is not None]
    return any(not same(v, known[0], tol) for v in known[1:]) if len(known) > 1 else None


def settle(bench: Bench, answer: float | None, tol: float) -> bool:
    """Where the dates can be read in more than one way, take the way that gives the answer, when only one does, or the certified one
    when it makes no difference to the figure. True when that settled them."""
    r, held = bench.r, windows(bench.r.value)
    if r.used.get("window") is not None or not 2 <= len(held) <= 3 or answer is None:
        return False
    got = [bench.value({**r.used, "source": r.certified.get("source"), "window": w}) for w in held]
    if r.certified.get("window") in held and all(same(v, got[0], tol) for v in got):       # the day in doubt moves nothing, on whatever table it was read: then the period is the certified one
        hits = [r.certified["window"]]
    else:
        hits = [w for w, v in zip(held, got) if same(v, answer, tol)]
        if len(hits) > 1 and r.certified.get("window") and r.certified["window"] not in held:      # not the period asked for in any reading, and the last day moves next to nothing
            hits = [min(zip(held, got), key=lambda x: math.inf if x[1] is None else abs(x[1] - answer))[0]]
    if len(hits) != 1:
        return False
    r.used["window"] = hits[0]
    for p in r.parts:
        if p.part == "window" and p.outcome == "cannot_tell" and r.certified.get("window"):
            p.outcome, p.why, p.relation = ("same", None, "none") if hits[0] == r.certified["window"] else ("different", "recomputed", "off_by_one_day")
            p.found_window = hits[0]
    return True


def settle_share(bench: Bench, checked: float | None = None) -> bool | None:
    """Does the statement's rate count the value the certified rate counts? The route names the column alone. Worked out for the
    question as it was asked, on the certified source, the two figures say. Where the certified one cannot be had in one query, a rate
    that comes to the figure the checker reached by itself is the same rate; one that does not proves nothing. None: no rate, or not known."""
    r = bench.r
    mine, ours = r.used.get("measure"), r.certified.get("measure")
    if not isinstance(mine, Share) or ours is None or r.certified.get("aggregate") != "rate" or ours.lower() != mine.column.lower():
        return None
    a, b = bench.value(bench.mix(["measure", "aggregate"])), bench.value(bench.mix())
    if a is not None and b is None and same(a, checked, 0.0005):
        r.certified["measure"], b = mine, a
    if a is None or b is None:
        return None
    told = math.isclose(a, b, rel_tol=1e-4, abs_tol=1e-4)
    if told and any(isinstance(x, Not) for x in (r.used.get("filter") or {}).values()):
        r.certified["measure"] = mine             # both are this value's share, and a condition turned round takes the counts a share is made of
    elif told:
        r.used["measure"] = r.certified["measure"]
    for p in r.parts:
        if p.part == "measure" and p.outcome == "cannot_tell":
            p.outcome, p.relation, p.why = ("same", "none", None) if told else ("different", "other", "recomputed")
    return told


def same(a, b, tol: float) -> bool:
    """The same number by the judge's tolerance. A figure that is not known is the same as nothing."""
    return bool(util.same_number(a, b, tol))


def exact(figure, said) -> bool:
    """The same number to the digits `said` is written with: 26.8467 is given as 26.8. Three digits at the least, or it may be chance."""
    if same(figure, said, EXACT):
        return True
    return same(figure, said, 2 * EXACT) and len(digits := f"{abs(said):.12g}".replace(".", "").strip("0")) >= 3 and float(f"{figure:.{len(digits)}g}") == said


def scaled(figure, answer) -> bool:
    """Exactly a power of ten apart: the same figure in thousands, in millions, or as a fraction."""
    if not figure or not answer or figure * answer < 0:
        return False
    power = math.log10(abs(figure / answer))
    return round(power) != 0 and abs(power - round(power)) < 0.0005


def kin(ctx, r: Reading) -> str | None:
    """What the statement added up, when that has a name: `same` for what the certified figure adds up, `certified` for another
    certified definition of the metric, `neighbour` for another metric. By the words only: on another table they prove nothing."""
    col, how = r.used.get("measure"), r.used.get("aggregate")
    mine, theirs = col, r.certified.get("measure")
    col, ours = (x.column if isinstance(x, Share) else x for x in (mine, theirs))
    by, source = r.certified.get("aggregate"), r.certified.get("source")
    if not col or not how:
        return None
    if ours and col.lower() == ours.lower() and by in (None, how):
        if not isinstance(mine, Share) or mine == theirs:
            return "same"
        if "measure" not in r.differ():
            return None                 # which value of the column is counted is open
    question = ctx.asked().question
    for d in ctx.platform.definitions(question):
        if not d.is_default and d.measure and (d.measure.lower(), d.aggregate) == (col.lower(), how) and (not d.source or not source or sqldiff._table(d.source, source)):
            return "certified"
    for v in [v for v in ctx.context().variants if v.kind == "neighbor_metric"][:4]:
        near = ctx.platform.certified_route(v.question, ctx.turn.get("time"))
        if near and near.measure and (near.measure.lower(), near.aggregate) == (col.lower(), how):
            return "neighbour"
    return None
