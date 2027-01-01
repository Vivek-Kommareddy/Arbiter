"""Forensic — what did the SQL actually do?

Reads the statement a Genie agent ran (from the trace) and compares its shape with the certified route for the question:
the table, the measure, how it is added up, the dates, the conditions, the joins, the groups, and the agent that answered.
It runs no SQL and costs nothing, so it can name a difference even while reruns are switched off.

Each part is the same, different, or cannot be told. The headline names a difference only when the whole statement was
read; anything less is `unclear`, and the parts say what is known. No value written in the SQL enters a finding: a period
is shown as dates only when its column dates something the business did, a segment only when it is the certified one, a
name only when it is written like a name. Anything else is `other_value`, and a file read by its path has no name at all.
"""
from __future__ import annotations

import copy
import re

from agents.base import Agent, Ctx
from agents.repairer import figures
from board.findings import Finding
from core import answer, certified, periods, sqldiff, sqlshape
from core.platform import CertifiedRoute

_NAME = re.compile(r"(agent:)?[A-Za-z0-9_$\-]+(\.[A-Za-z0-9_$\-]+){0,3}")
_ID_SAFE = re.compile(r"[^A-Za-z0-9_.:\-/ ]")
SILENT = ("not_known", "not_stated", "not_read", "segment_column_not_stated")      # the route does not say, or nothing was read: no doubt about this statement
UNREAD = {"no_sql": "no_sql", "bound_parameter": "bound_parameter", "dynamic_table": "dynamic_table", "not_a_query": "not_a_query", "too_large": "too_large"}


def _word(v) -> str:
    return _ID_SAFE.sub("", str(v or ""))[:160]


def _name(v) -> str | None:
    """A table, column or agent name as a finding may carry it. Spaces become underscores."""
    v = "_".join(str(v or "").split())
    return v if v and len(v) <= 160 and _NAME.fullmatch(v) else "other_value" if v else None


def _seen(v, shape, certified=None) -> str | None:
    """A name taken from the statement. One written with spaces or signs is text somebody typed: it is shown only when it is the certified name."""
    if v and certified and sqldiff._name(v) == sqldiff._name(certified):
        return _name(certified)
    return "other_value" if v and ("_".join(str(v).split()).lower() in shape.odd or any("_".join(p.split()).lower() in shape.odd for p in str(v).split("."))) else _name(v)


def _dates(w) -> str:
    return f"{w.start} to {periods.step(w.end, 'day', -1)}" if w else ""


def _told(parts: list) -> list:
    """Take back a difference this reading cannot be sure of.

    A ratio of two totals is an expression whose parts were not added up one by one: until the calculation itself was
    read, it cannot be called another measure.

    What cannot be told because of the statement, and not because the route is silent, says so by its `relation`: a condition
    that may be one too many, or something that may be otherwise. Without it the two look the same on the board."""
    unread = any(p.part == "aggregate" and p.outcome == "cannot_tell" and p.why == "several_aggregates" for p in parts)
    for p in parts:
        if p.outcome == "different" and p.part == "measure" and p.found == "expression" and unread:
            p.outcome, p.relation, p.why = "cannot_tell", "none", "several_aggregates"
        if p.outcome == "cannot_tell" and p.relation == "none" and not p.expected and not p.expected_window and p.why not in SILENT:
            p.relation = "extra" if p.found and p.part == "filter" else "other"
    return parts


class Forensic(Agent):
    name, version = "forensic", "2"
    question = "What did the SQL actually do?"

    def run(self, ctx: Ctx) -> list[Finding]:
        turn = ctx.turn
        ev = [{"table": "turns", "id": turn.get("turn_id", "")}]
        if ctx.failed_turn():
            return [Finding(self.name, "skipped", {"reason": "not_applicable"})]
        tz, fiscal = ctx.cfg.get("calendar.timezone", "UTC"), ctx.cfg.get("calendar.fiscal_year_start_month", 1)
        route, asked = self._route(ctx, tz, fiscal)
        if route is None or not (route.source or route.measure or route.agent):
            return [Finding(self.name, "sql_unavailable", {"reason": "no_definition"}, ev, 0.9)]
        elsewhere = bool(route.agent and turn.get("agent") and turn["agent"].lower() != route.agent.lower())
        shape = sqlshape.read(turn.get("sql"), turn.get("time"), tz, fiscal) if ctx.cfg.get("features.sql_parser", True) else sqlshape.QueryShape(reasons=["switched_off"])
        if shape.quality == "unreadable" and not elsewhere:
            why = shape.reasons[0] if shape.reasons else ""
            return [Finding(self.name, "sql_unavailable", {"reason": UNREAD.get(why, "unparsed" if why == "switched_off" else "unknown_syntax")}, ev, 0.9)]
        parts = sqldiff.compare(shape, route, turn.get("agent"), self._repeats(ctx, shape, route))
        shape.quality = sqldiff.by_name(shape, parts, asked)
        parts = self._columns(ctx, route, _told(parts))
        return [self._summary(shape, route, parts, turn, asked, ev), *(self._part(p, shape, ev) for p in parts if p.why not in ("not_stated", "not_read"))]

    @staticmethod
    def _route(ctx: Ctx, tz: str, fiscal: int) -> tuple[CertifiedRoute | None, str | None]:
        """The certified route, and the name of the period when it has one. Where the platform cannot give a full route, what the
        ontology says about the question stands in; it does not say how the figure is added up or filtered, so those stay unknown."""
        asked = ctx.asked()
        known = ctx.context()
        route = ctx.platform.certified_route(asked.question, ctx.turn.get("time"))
        if route is None and known.ambiguous and ctx.cfg.get("features.sql_parser", True) and (r := figures.meant(ctx)):      # the question fits several metrics: the statement is read against the one it worked out
            route = r.route
        if route is None:
            route = CertifiedRoute(known.source, known.measure, None, periods.window(known.window, ctx.turn.get("time"), fiscal, tz), segment=known.segment, agent=known.agent,
                                   provenance="ontology", unknown=["aggregate", "filters"])
        if asked.grain not in (None, "", "total") or answer.read(ctx.turn.get("answer")).kind in ("list", "table"):      # a breakdown was asked for, or given: groups are no fault
            route = copy.copy(route)
            route.unknown = [*route.unknown, "grain"]
        return route, known.window or asked.window

    @staticmethod
    def _repeats(ctx: Ctx, shape, route) -> dict:
        """How many rows one join key has, for joined tables whose key the route does not give."""
        out = {}
        for v in (x for alts in shape.values for x in alts):
            for ref, table in v.refs.items():
                keys = tuple(sorted({s[1] for edge in v.edges for s in edge if s[0] == ref and s[2] is True}))
                if table and ref != v.owner and keys and (table, keys) not in out and not any(sqldiff._table(table, t) for t in route.unique_keys or {}):
                    rows = ctx.platform.join_max_rows(table, list(keys))
                    if rows is not None:
                        out[(table, keys)] = rows
        return out

    def _summary(self, shape, route, parts, turn, asked, ev) -> Finding:
        by = {p.part: p for p in reversed(parts)}
        kind = sqldiff.headline(parts)
        if shape.quality != "exact" and kind not in ("agent", "none"):
            kind = "unclear"              # part of the statement was not read: what differs is on the board part by part, and names no cause
        lead = next((p for p in parts if p.outcome == "different" and sqldiff.kind(p) == kind), None)
        first = shape.values[0][0] if shape.values else None
        filters = [f for f in first.filters if f.op == "in" and len(f.values) == 1] if first else []
        segment = next((route.segment for f in filters if route.segment and str(next(iter(f.values))).lower() == str(route.segment).lower()), None)
        window = by.get("window") or sqldiff.Part("window")
        spelled = next((lit for lit in shape.periods if periods.named(lit)), None)
        spelled = asked if spelled and asked and periods.spell(spelled) == periods.spell(asked) else spelled
        period = _word(spelled) if spelled else _dates(window.found_window) or ("" if first is None or first.period == (periods.ALL,) else "other_value")
        sides = {"expected": "", "found": ""}
        if lead and kind == "window":
            sides = {"expected": _word(asked) or _dates(route.window), "found": period or "missing"}
        elif lead and lead.part == "filter":
            sides = {"expected": _word(route.segment) if kind == "segment" else lead.expected or "", "found": _seen(lead.found, shape, lead.expected) or "missing"}
        elif lead:
            sides = {"expected": _word(lead.expected), "found": _word(lead.found) if lead.part in ("agent", "aggregate") else _seen(lead.found, shape, lead.expected) or ""}
        value = {"kind": kind, **sides, "tables": [_seen(t, shape, route.source) or "other_value" for t in shape.tables[:6]], "joins": len(shape.joins), "quality": shape.quality,
                 "differences": sum(p.outcome == "different" for p in parts),
                 "expected_source": _word(route.source), "found_source": _seen(by["source"].found, shape, route.source) or "" if "source" in by else "",
                 "expected_measure": _word(route.measure), "found_measure": _seen(by["measure"].found, shape, route.measure) or "" if "measure" in by else "",
                 "expected_window": _word(asked) or _dates(route.window), "found_window": period,
                 "expected_segment": _word(route.segment), "found_segment": _word(segment) or ("missing" if route.segment else ""),
                 "expected_agent": _word(route.agent), "found_agent": _word(turn.get("agent")),
                 "aggregates": [_word(a) for a in shape.aggregates][:6], "filters": len(first.filters) if first else 0}
        for side, w in (("expected", route.window), ("found", window.found_window)):
            if w:
                value |= {f"{side}_start": w.start.isoformat(), f"{side}_end": w.end.isoformat()}
        return Finding(self.name, "sql_diff", value, ev, 0.5 if kind == "unclear" else 0.8 if kind == "none" else 0.88)

    @staticmethod
    def _columns(ctx: Ctx, route, parts: list[sqldiff.Part]) -> list[sqldiff.Part]:
        """A condition is named by its column. Where the route gives only the segment's value, the admin's own list of the metric's segments says which
        column holds it: "filters differ" beside "filters are the same" tells a reader nothing."""
        known = certified.metrics(ctx.cfg).get(ctx.metric() or "")
        held = [c for c, values in (known.segments.items() if known and route.segment else ()) if any(str(v).lower() == str(route.segment).lower() for v in values)]
        for p in parts:
            if p.part == "filter" and p.why == "segment" and not p.expected and len(held) == 1:
                p.expected = held[0]
        return parts

    def _part(self, p: sqldiff.Part, shape, ev) -> Finding:
        value = {"part": p.part, "outcome": p.outcome, "relation": p.relation}
        found = _name(p.found) if p.part == "agent" else _seen(p.found, shape, p.expected)
        if found and p.shown_as:
            found = _name(f"{found}_{p.shown_as}")      # net_revenue_times_100: the total was not shown as it was added up
        for side, name in (("expected", _name(p.expected)), ("found", found)):
            if name:
                value[side] = name
            if w := getattr(p, f"{side}_window"):
                value |= {f"{side}_start": w.start.isoformat(), f"{side}_end": w.end.isoformat()}
        return Finding(self.name, "sql_part", value, ev, 0.5 if p.outcome == "cannot_tell" else 0.88)
