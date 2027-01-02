"""Reconciler: does the figure agree with its own parts, with each certified definition, and with the SQL that made it?

The Verifier compares an answer with one check. This agent asks what else has to hold if the check, or the answer, is right:

* More than one certified definition: the figure is computed under each, so that an answer that follows another team's
  definition is seen for what it is.
* Arithmetic an admin declared for the metric (`verify.metric_identities`): both figures are held against it, never only the
  answer. When it is the checked figure that breaks the rule, the check is in doubt.
* The SQL follows the certified route in every part and the check still disagrees: one of the two cannot be right.
* Two independent routes give different figures. Where the question fits several metrics, the checked figure has to be the
  certified figure of one of them.

It decides nothing: every conflict it reports is for a person. Its own queries read certified sources only, and a test that
cannot be finished within its budget is not begun, because half a sum says nothing.
"""
from __future__ import annotations

import math
import re
from dataclasses import replace

from agents.base import Agent, Ctx
from agents.repairer import figures
from board.findings import Finding, is_name
from core import certified, periods, util
from core.platform import Interval, RecomputeSpec

ADDS_UP = ("sum", "count")              # figures whose parts add up to the whole. A distinct count, an average or a rate never does
PARTS_MAX = 12
MUST_MATCH = ("source", "measure", "aggregate", "window", "filter")
_NAME = re.compile(r"[A-Za-z0-9_$\-]+(\.[A-Za-z0-9_$\-]+){0,3}")


class Reconciler(Agent):
    name, version = "reconciler", "2"
    question = "Does the figure agree with its own parts and definitions?"

    def run(self, ctx: Ctx) -> list[Finding]:
        ev = [{"table": "turns", "id": ctx.turn["turn_id"]}]
        context, out, spent = ctx.context(), [], 0.0
        if (context.certified_definitions or 1) >= 2 and context.metric:
            out.append(Finding(self.name, "dual_definition", {"metric": context.metric, "definitions": context.certified_definitions}, ev, 0.9))
        figure = self._figures(ctx)
        if figure and (figure["answer"] is not None or figure["verified"] is not None):
            purse = _Purse(ctx, self.limit())
            if figure["answer"] is not None and not figure["agree"]:
                out += self._definitions(ctx, figure, purse, ev)
            out += self._routes(ctx, figure, purse, ev)
            out += self._arithmetic(ctx, figure, purse, ev)
            if out and out[0].claim == "dual_definition":
                out += self._each(ctx, figure, purse, ev, {f.value["definition"]: f.value["value"] for f in out if f.claim == "definition_match"})
            spent = round(purse.spent, 4)
        out = out or [Finding(self.name, "skipped", {"reason": "not_applicable"})]       # one definition, one route, nothing declared: nothing to compare
        out[0].cost = spent
        return out

    @staticmethod
    def _figures(ctx: Ctx) -> dict | None:
        """The two figures on the board, and whether they agree. None when there was no figure, or its unit is what is wrong."""
        if ctx.failed_turn() or ctx.first("unit_or_scale_mismatch"):
            return None
        right, wrong = ctx.first("answer_correct"), ctx.first("answer_incorrect")
        seen = right or wrong
        if seen:
            return {"answer": seen["answer_value"], "verified": seen["verified_value"], "agree": right is not None, "judged": True}
        why = (ctx.first("answer_unverifiable") or {}).get("reason")
        if why in (None, "ambiguous_number", "shape", "no_number", "scale"):
            return None
        checked = ctx.checked if why == "route_failed" else None           # a check of another period or segment is no figure for this question
        return {"answer": ctx.figure(checked.unit if checked else None).value, "verified": checked.value if checked else None, "agree": False, "judged": False}

    # -- under each certified definition -----------------------------------------------
    def _each(self, ctx: Ctx, figure: dict, purse: "_Purse", ev: list, known: dict) -> list[Finding]:
        """What each certified definition is, and its figure for this question: what the people who rule on it have to see side by side."""
        named, route, out = ctx.definitions(), ctx.route(), []
        rows = route is not None and route.window and not {"window", "filters"} & set(route.unknown)
        for k, d in enumerate(named if len(named) > 1 else []):
            name, v = self._name(d, k), None
            if rows and d.source and d.measure and d.aggregate:
                same = (d.source, d.measure, d.aggregate) == (route.source, route.measure, route.aggregate)
                v = known[name] if name in known else figure["verified"] if same and figure["judged"] else purse.run(RecomputeSpec(d.source, d.measure, d.aggregate, route.window, dict(route.filters))) if purse.can(1) else None
            about = {f: getattr(d, f) for f in ("source", "measure", "aggregate", "owner") if is_name(getattr(d, f))}       # a board holds names, never free text
            out.append(Finding(self.name, "certified_definition", {"definition": name, **about, "is_default": bool(d.is_default), **({} if v is None else {"value": v})}, ev, 0.9))
        return out

    @staticmethod
    def _name(d, k: int) -> str:
        name = "_".join(str(d.id).split())
        return name if _NAME.fullmatch(name) else f"definition_{k + 1}"

    def _definitions(self, ctx: Ctx, figure: dict, purse: "_Purse", ev: list) -> list[Finding]:
        """One row per certified definition: what the figure is under it, and whether that is what the answer said."""
        named = [d for d in ctx.definitions() if d.source and d.measure and d.aggregate]
        route = ctx.route()
        if len(named) < 2:
            return []
        if route is None or not route.window or {"window", "filters"} & set(route.unknown):
            return [Finding(self.name, "could_not_check", {"what": "route", "reason": "not_configured"}, ev, 1.0)]      # two definitions, and no telling over which rows
        if not purse.can(len(named)):
            return []
        out = []
        for k, d in enumerate(named):
            v = purse.run(RecomputeSpec(d.source, d.measure, d.aggregate, route.window, dict(route.filters)))
            if v is None:
                return [Finding(self.name, "could_not_check", {"what": "route", "reason": "not_configured"}, ev, 1.0)]
            out.append(Finding(self.name, "definition_match", {"definition": self._name(d, k), "value": v,
                                                               "matches": self._same(ctx, v, figure["answer"]), "is_default": bool(d.is_default)}, ev, 0.88))
        return out

    # -- the routes against each other ---------------------------------------------------
    def _routes(self, ctx: Ctx, figure: dict, purse: "_Purse", ev: list) -> list[Finding]:
        out, verified, answer = [], figure["verified"], figure["answer"]
        followed = _sql_follows_route(ctx)
        if figure["judged"] and not figure["agree"] and followed:
            out.append(Finding(self.name, "check_conflict", {"between": "sql_matches_route", "gap": _gap(verified, answer)}, ev, 0.85))
        spec = ctx.spec() if verified is not None and ctx.checked is not None and ctx.checked.route != "metric_view" else None
        # When they agree there is something to test only if the SQL is known to differ: a right figure by a wrong route, or a check that went the same wrong way.
        if spec and (not figure["agree"] or followed is False) and purse.can(1):
            second = purse.run(spec)
            if second is not None and not self._same(ctx, second, verified):
                out.append(Finding(self.name, "check_conflict", {"between": "second_route", "gap": _gap(verified, second)}, ev, 0.88))
        if spec is None and verified is not None and not figure["agree"] and ctx.context().ambiguous:
            bench = figures.Bench(ctx, figures.read(ctx), purse.limit - purse.spent)
            told = figures.readings(ctx, bench)
            purse.spent = round(purse.spent + bench.cost, 4)
            if told and None not in told and not any(self._same(ctx, v, verified) for v in told):       # whichever metric was meant, the check gives another figure
                out.append(Finding(self.name, "check_conflict", {"between": "second_route", "gap": min(_gap(verified, v) for v in told)}, ev, 0.88))
        return out

    # -- the arithmetic declared for the metric ------------------------------------------------
    def _arithmetic(self, ctx: Ctx, figure: dict, purse: "_Purse", ev: list) -> list[Finding]:
        out = []
        for identity, want in _declared(ctx):
            total = purse.total(want)
            if total is None:
                continue
            sides = {side: self._same(ctx, figure[side], total) for side in ("answer", "verified") if figure[side] is not None}
            broken = [s for s, holds in sides.items() if not holds]
            if not broken:
                out.append(Finding(self.name, "reconciles", {"identity": identity, "gap": max(_gap(figure[s], total) for s in sides)}, ev, 0.85))
                continue
            side = broken[0] if len(broken) < len(sides) else "unknown"        # both break the rule, or the rule itself is wrong here
            gap = _gap(figure[broken[0]], total)
            out.append(Finding(self.name, "does_not_reconcile", {"identity": identity, "side": side, "gap": gap}, ev, 0.85))
            if side != "answer":
                out.append(Finding(self.name, "check_conflict", {"between": "reconciliation", "gap": gap}, ev, 0.85))
        return out

    @staticmethod
    def _same(ctx: Ctx, a, b) -> bool:
        return util.same_number(a, b, ctx.cfg.threshold("judge_tolerance", 0.02)) is True


class _Purse:
    """The recomputes of one run, within what the charter allows. A set of them is begun only when it can be finished."""

    def __init__(self, ctx: Ctx, limit: float):
        self.ctx, self.limit, self.spent, self.price = ctx, limit, 0.0, float(ctx.cfg.get("budget.cost_per_recompute", 0.02))

    def can(self, n: int) -> bool:
        return self.spent + n * self.price <= self.limit + 1e-9

    def run(self, spec: RecomputeSpec) -> float | None:
        v = self.ctx.recompute(spec)
        self.spent, self.price = self.spent + v.cost, max(self.price, v.cost)       # the first tells what the next will cost
        return v.value if v.value is not None and math.isfinite(v.value) else None

    def total(self, terms: list) -> float | None:
        """The declared arithmetic, worked out: [(sign, spec)] added up, or {"over": [a, b], "scale": s}. None when any part is missing."""
        specs = terms["over"] if isinstance(terms, dict) else [s for _, s in terms]
        if not specs or not self.can(len(specs)):
            return None
        got = []
        for s in specs:
            if not self.can(1) or (v := self.run(s)) is None:
                return None
            got.append(v)
        if isinstance(terms, dict):
            return got[0] / got[1] * terms["scale"] if got[1] else None
        return sum(sign * v for (sign, _), v in zip(terms, got))


def _gap(a, b) -> float:
    return round(abs(a - b) / max(abs(a), abs(b), 1e-9), 4) if a is not None and b is not None else 0.0


def _sql_follows_route(ctx: Ctx) -> bool | None:
    """True: every part of the SQL is what the certified route does. False: one is known to differ. None: it cannot be told.
    The groups may stay open: the answer states one figure."""
    diff, parts = ctx.first("sql_diff"), ctx.all("sql_part")
    if ctx.context().ambiguous:
        return None            # the question fits several metrics: the statement was read against the one it took, and the check may have taken another
    if not diff or diff.get("quality") != "exact" or not parts:
        return None
    if any(p["outcome"] == "different" for p in parts):
        return False
    same = {p["part"] for p in parts if p["outcome"] == "same"}
    open_ = {p["part"] for p in parts if p["outcome"] == "cannot_tell"}
    return True if set(MUST_MATCH) <= same and open_ <= {"grain"} else None


# ---- what an admin declared ----------------------------------------------------------------------
def _declared(ctx: Ctx) -> list[tuple[str, list | dict]]:
    """The identities of the metric asked about, each as the queries that work it out. One that is not well formed, or that a
    metric of this kind cannot have, is left out: a rule nobody can state declares nothing.

    `verify.metric_identities` maps a metric to a list of parts that add up to it, or to a list of rules:
        net_revenue: [new_business, renewals]                                          names of configured metrics
        net_revenue: [{identity: sum_of_parts, by: region, values: [west, east], adds_up: true}]      every value of a column
        net_revenue: [{identity: sum_of_parts, parts: [gross_revenue, {metric: refunds, sign: -1}]}]
        net_revenue: [{identity: sub_periods, adds_up: true}]                          the months, weeks or days of the period
        denial_rate: [{identity: numerator_over_denominator, over: [denied, claims], scale: 100}]
        closing:     [{identity: roll_forward, opening: balance, changes: [paid_in, {metric: paid_out, sign: -1}]}]

    A metric view does not say how its measure is added up, and customers of two weeks are not the customers of both. So
    cutting such a metric by a column or by time needs `adds_up: true` beside the rule: the admin says that it is a sum."""
    named = (ctx.cfg.get("verify.metric_identities") or {}) if isinstance(ctx.cfg.get("verify.metric_identities"), dict) else {}
    rules = named.get(ctx.metric() or "")
    base = ctx.spec() if rules else None
    if base is None or not isinstance(rules, list) or not rules:
        return []
    if not all(isinstance(r, dict) and r.get("identity") for r in rules):
        rules = [{"identity": "sum_of_parts", "parts": rules}]
    known, out = certified.metrics(ctx.cfg), []
    kind = str(base.aggregate).lower()
    for r in rules:
        adds, cuts = kind in (*ADDS_UP, "measure"), kind in ADDS_UP or kind == "measure" and r.get("adds_up") is True
        what, terms = r["identity"], None
        if what == "sum_of_parts" and cuts and r.get("by"):
            values = r.get("values") or []
            taken = {k.lower() for k in base.filters}
            if certified.is_column(r["by"]) and isinstance(values, list) and str(r["by"]).lower() not in taken:
                terms = [(1, replace(base, filters={**base.filters, r["by"]: v})) for v in values]
        elif what == "sum_of_parts" and adds and not r.get("by"):
            terms = _terms(r.get("parts"), base, known)
        elif what == "sub_periods" and cuts:
            terms = [(1, replace(base, window=w)) for w in _pieces(base.window)]
        elif what == "numerator_over_denominator":
            over = _terms(r.get("over"), base, known)
            terms = {"over": [s for _, s in over], "scale": float(r.get("scale") or 1)} if over and len(over) == 2 else None
        elif what == "roll_forward":
            opening, changes = _terms([r.get("opening")], base, known), _terms(r.get("changes"), base, known)
            if opening and changes:
                day = periods.step(base.window.start, "day", -1)
                terms = [(1, replace(opening[0][1], window=Interval(day, base.window.start))), *changes]
        specs = terms["over"] if isinstance(terms, dict) else terms or []
        if 2 <= len(specs) <= PARTS_MAX:
            out.append((what, terms))
    return out


def _terms(parts, base: RecomputeSpec, known: dict) -> list[tuple[int, RecomputeSpec]] | None:
    """[(sign, query)] for parts named as configured metrics, or as {measure, aggregate} of the metric's own source."""
    out = []
    for p in parts if isinstance(parts, list) else []:
        p = {"metric": p} if isinstance(p, str) else p if isinstance(p, dict) else {}
        m = known.get(p.get("metric") or "")
        if m:
            spec = replace(base, source=m.source, measure=m.measure, aggregate=m.aggregate)
        elif certified.is_column(p.get("measure")) and p.get("aggregate") in ("sum", "count", "count_distinct", "avg", "min", "max", "measure"):
            spec = replace(base, measure=p["measure"], aggregate=p["aggregate"])
        else:
            return None
        out.append((-1 if p.get("sign") == -1 else 1, spec))
    return out or None


def _pieces(w: Interval) -> list[Interval]:
    """The period cut into its months; a month into weeks; a week into days. Together they cover it exactly, once."""
    days = (w.end - w.start).days
    unit = "month" if days > 31 else "week" if days > 7 else "day"
    cuts, at = [w.start], periods.floor(w.start, unit)
    while (at := periods.step(at, unit, 1)) < w.end:
        cuts.append(at)
    cuts.append(w.end)
    if len(cuts) - 1 > 6:       # a year in halves is as good a test as a year in months, and a sixth of the price
        cuts = [w.start, *cuts[1:-1][len(cuts) // 2 - 1:len(cuts) // 2], w.end]
    return [Interval(a, b) for a, b in zip(cuts, cuts[1:])]
