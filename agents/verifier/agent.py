"""Verifier — is the answer right?

Recomputes the figure from certified sources without seeing how the answer was computed, and compares the two. On Databricks
the check is a Genie Code job task under a read-only service principal, or a certified metric view.

A check is worth no more than its question. The figure is read with the metric's name and unit, and when it is not clear
which number answers, nothing is compared. A check that covered another period, another segment or another metric than the
person asked for is thrown away, whether or not it agrees; Arbiter's own query on the certified route, where there is one,
takes its place. And when check and answer differ, that query decides between them: if it agrees with the answer, the check is what is in doubt.

A figure that is a hundred, a thousand or a million times off is a wrong unit or scale and not a wrong number, but only when
the second route confirms the size. One check alone could be off by that factor itself.
"""
from __future__ import annotations

import re
from dataclasses import replace

from agents.base import Agent, Ctx
from board.findings import Finding
from core import answer, certified, periods, util
from core.platform import Interval, Verified

SCALES = tuple(10.0 ** k for k in (2, 3, 6, 9, -2, -3, -6, -9))      # percent and fraction, thousands, millions, billions


class Verifier(Agent):
    name, version = "verifier", "2"
    question = "Is the answer right?"

    def run(self, ctx: Ctx) -> list[Finding]:
        ev, spent = [{"table": "turns", "id": ctx.turn["turn_id"]}], 0.0
        cannot = lambda why, sure=0.9: [Finding(self.name, "answer_unverifiable", {"reason": why}, ev, sure, spent)]  # noqa: E731
        if not ctx.cfg.sim and not (ctx.cfg.flag("genie_code_task") or ctx.cfg.flag("metric_view_verifier")):
            return cannot("not_cleared", 1.0)
        said = ctx.figure() if not ctx.failed_turn() else None
        if said is None or said.value is None and not said.ambiguous:
            return cannot("no_number")
        if said.ambiguous and ctx.unit():
            return cannot(_unclear(said))           # a check would cost money and could not be compared
        if ctx.dangling():
            return cannot("no_route")               # "And last month?" with nothing to complete it: any figure would answer another question
        asked = ctx.asked()
        v = ctx.checked = ctx.platform.verify(asked.question, ctx.turn["time"], asked)   # what was asked only: never the original SQL
        spent = v.cost
        useless = (v.reason or "route_failed") if v.value is None else self._other_question(ctx, v)
        if useless:                                 # no check, or a check of something else: Arbiter's own query on the certified route stands in
            own = self._second(ctx, v)
            spent = round(spent + own.cost, 4)
            if own.value is None:
                return cannot(useless)
            v = ctx.checked = replace(own, route="metric_view", unit=own.unit or v.unit)
        said = ctx.figure(v.unit)
        if said.value is None:
            return cannot(_unclear(said))

        tol, theirs, stated = ctx.cfg.threshold("judge_tolerance", 0.02), answer.unit_name(v.unit), said.unit
        same = lambda a, b: util.same_number(a, b, tol) is True  # noqa: E731
        given = next((x for x in said.readings() if same(x, v.value)), said.value)
        if stated == "basis_points" and theirs == "percent":
            given, stated = given / 100, "percent"
        value = {"verified_value": v.value, "answer_value": given, "route": v.route, "difference": round(abs(v.value - given) / max(abs(v.value), abs(given), 1e-9), 4), "tolerance": tol,
                 "period_start": _date(v.period_start), "period_end": _date(v.period_end), "routes_agree": 1}
        value |= {"unit": certified.token(theirs)} if stated and theirs and stated == theirs else {}      # named only when both name it and it is the same
        clash = bool(stated and theirs and stated != theirs and {stated, theirs} <= NAMED)
        if same(given, v.value):
            if clash:
                return [self._scale(1.0, theirs, True, ev, spent)]
            return [Finding(self.name, "answer_correct", {k: x for k, x in value.items() if x is not None}, ev, 0.9, spent)]

        second = self._second(ctx, v)
        spent = round(spent + second.cost, 4)
        if second.value is not None and any(same(x, second.value) for x in said.readings()):
            return cannot("route_failed")           # two routes disagree and the answer follows one of them: the Reconciler says so
        confirmed = same(second.value, v.value) if second.value is not None else None
        factor = next((f for f in SCALES if given and same(given * f, v.value)), None)
        if factor and confirmed:
            return [self._scale(factor, theirs, bool(stated or said.scale), ev, spent)]
        if factor and confirmed is None:
            return cannot("scale")
        value["routes_agree"] = 1 + bool(confirmed)
        return [Finding(self.name, "answer_incorrect", {k: x for k, x in value.items() if x is not None}, ev, 0.9, spent)]

    def _scale(self, factor: float, unit: str | None, stated: bool, ev: list, spent: float) -> Finding:
        value = {"factor": factor, "unit": certified.token(unit), "stated": "wrong" if stated else "missing"}
        return Finding(self.name, "unit_or_scale_mismatch", {k: x for k, x in value.items() if x is not None}, ev, 0.88, spent)

    def _second(self, ctx: Ctx, v: Verified) -> Verified:
        """The same figure by Arbiter's own query on the certified route. Nothing when the check was that query already, or used up the budget."""
        spec = ctx.spec() if v.route != "metric_view" and v.cost + float(ctx.cfg.get("budget.cost_per_recompute", 0.02)) <= self.limit() else None
        return ctx.recompute(spec) if spec else Verified()

    @staticmethod
    def _other_question(ctx: Ctx, v: Verified) -> str | None:
        """Why this check answers another question than the one asked, or None. What the checker does not say counts for nothing."""
        want, route = _asked_period(ctx), ctx.route()
        if want and v.period_start and v.period_end:
            today = str(ctx.turn.get("time") or "")[:10]
            end = v.period_end == want[1] or today and min(v.period_end, want[1]) >= today       # beyond the day it was asked there are no rows yet
            if v.period_start != want[0] or not end:
                return "period_mismatch"
        asked, metric = ctx.asked(), ctx.metric()
        segment = asked.segment or ctx.context().segment or (route.segment if route else None)
        if (v.segment or v.definition or v.source) and (segment or v.segment and asked.metric):      # one that names its source and no segment covered them all
            if not (segment and v.segment and _same_name(segment, v.segment)):
                return "segment_mismatch"
        if v.definition and metric and _another(v.definition, metric):
            return "route_failed"
        return None


NAMED = {"percent", "usd", "eur", "gbp", "jpy", "inr", "chf", "cad", "aud"}       # units that cannot be two names for one thing


def _unclear(said) -> str:
    return "shape" if said.kind in ("list", "table") else "ambiguous_number"


def _date(v) -> str | None:
    return v if re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(v or "")) else None


def _asked_period(ctx: Ctx) -> tuple[str, str] | None:
    """The first day asked for and the day after the last, from whatever says it: the resolved question, the ontology, the route."""
    asked, route = ctx.asked(), ctx.route()
    if asked.window_start and asked.window_end:
        return asked.window_start, asked.window_end
    w = periods.window(asked.window or ctx.context().window, ctx.turn.get("time"), ctx.cfg.get("calendar.fiscal_year_start_month", 1), ctx.cfg.get("calendar.timezone", "UTC"))
    w = w or (route.window if route else None)
    return (w.start.isoformat(), w.end.isoformat()) if isinstance(w, Interval) and w.start and w.end else None


def _words(name) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", str(name).lower())}


def _same_name(a: str, b: str) -> bool:
    """One segment written two ways: "West" and "west region"."""
    a, b = _words(a), _words(b)
    return a <= b or b <= a


def _another(name: str, metric: str) -> bool:
    """Two names of one kind that part ways: net revenue and gross revenue. An id that shares no word with the metric says nothing."""
    a, b = _words(name), _words(metric)
    return bool(a & b and a - b and b - a)
