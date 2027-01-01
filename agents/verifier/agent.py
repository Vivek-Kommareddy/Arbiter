"""Verifier — is the answer right?

Recomputes the figure from certified sources without seeing how the answer was computed, and compares the two. On Databricks
the check is a Genie Code job task under a read-only service principal, or a certified metric view.

A check is worth no more than its question. The figure is read with the metric's name and unit, and when it is not clear
which number answers, nothing is compared. A check that covered another period, another segment or another metric than the
person asked for is thrown away, whether or not it agrees; Arbiter's own query on the certified route, where there is one,
takes its place. A name the checker uses that Arbiter does not know throws nothing away: only a known other does. And when
check and answer differ, that query decides between them: if it agrees with the answer, the check is what is in doubt.

A figure that is a hundred, a thousand or a million times off is a wrong unit or scale and not a wrong number, but only when
the second route confirms the size. One check alone could be off by that factor itself.
"""
from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import replace

from agents.base import Agent, Ctx
from board.findings import Finding
from core import answer, certified, util
from core.platform import Verified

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
        useless = (v.reason or "route_failed") if v.value is None or not math.isfinite(v.value) else self._other_question(ctx, v)
        if useless:                                 # no check, or a check of something else: Arbiter's own query on the certified route stands in
            own = self._second(ctx, v)
            spent = round(spent + own.cost, 4)
            if own.value is None or not math.isfinite(own.value):
                return cannot(useless)
            v = ctx.checked = replace(own, route="metric_view", unit=own.unit or v.unit)
        said = ctx.figure(v.unit)
        if said.value is None:
            return cannot(_unclear(said))

        tol, theirs = ctx.cfg.threshold("judge_tolerance", 0.02), answer.unit_name(v.unit)
        same = lambda a, b: util.same_number(a, b, tol) is True  # noqa: E731
        held = theirs or answer.unit_name(ctx.unit())
        said = said.beside(v.value, held)
        given, stated = said.value, said.unit
        if stated == "percent" and held is None and 0 < abs(v.value) < 1 and same(given, v.value):
            return cannot("scale")                  # "0.5%" and a check of 0.5: half a percent, or a half?
        value = {"verified_value": v.value, "answer_value": given, "route": v.route, "difference": round(abs(v.value - given) / max(abs(v.value), abs(given), 1e-9), 4), "tolerance": tol,
                 "period_start": _date(v.period_start), "period_end": _date(v.period_end), "routes_agree": 1}
        value |= {"unit": certified.token(theirs)} if stated and theirs and stated == theirs else {}      # named only when both name it and it is the same
        clash = bool(stated and theirs and stated != theirs and {stated, theirs} <= NAMED)
        if same(given, v.value):
            if clash and answer.unit_name(ctx.unit()) == stated:
                return cannot("scale")              # the figure is right in the unit an admin configured: the checker's own unit is what is in doubt
            if clash:
                return [self._scale(1.0, theirs, True, ev, spent)]
            return [Finding(self.name, "answer_correct", {k: x for k, x in value.items() if x is not None}, ev, 0.9, spent)]

        if any(same(x, v.value) for x in said.other):
            return cannot("ambiguous_number")       # "7.020 million" agrees only as 7,020 million, and nothing says it was meant so
        second = self._second(ctx, v)
        spent = round(spent + second.cost, 4)
        if second.value is not None and any(same(x, second.value) for x in said.readings()):
            return cannot("route_failed")           # two routes disagree and the answer follows one of them: the Reconciler says so
        confirmed = same(second.value, v.value) if second.value is not None else None
        factor = next((f for f in SCALES if given and same(given * f, v.value)), None)
        if factor in (100.0, 0.01) and stated == "percent" and held is None:
            return cannot("scale")                  # "250%" and a check of 2.5: a fraction, or a hundredth of it?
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
        want, route = ctx.asked_period(), ctx.route()
        if want and v.period_start and v.period_end and not ctx.one_period((v.period_start, v.period_end), want):
            return "period_mismatch"
        asked = ctx.asked()
        segment = asked.segment or ctx.context().segment or (route.segment if route else None)
        if segment and (v.segment or v.definition or v.source) and not (v.segment and _same_name(segment, v.segment)):       # one that names its source and no segment covered them all
            return "segment_mismatch"
        if not segment and v.segment and asked.metric and not _asks_for(asked.question, v.segment, asked.metric):       # the question may name one that no admin listed
            return "segment_mismatch"
        return "route_failed" if v.definition and ctx.metric() and _another_metric(ctx, v.definition) else None


NAMED = {"percent", "usd", "eur", "gbp", "jpy", "inr", "chf", "cad", "aud"}       # units that cannot be two names for one thing


def _unclear(said) -> str:
    return "shape" if said.kind in ("list", "table") else "ambiguous_number"


def _date(v) -> str | None:
    return v if re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(v or "")) else None


# ---- one segment written two ways ----------------------------------------------------------------------
_KINDS = {"region", "state", "country", "market", "segment", "area", "territory", "district", "zone", "channel", "category", "department", "division"}       # words that say what kind of thing a segment is


def _name(text) -> tuple[str, ...]:
    """A name as its words, in any script, without accents or case and without the word for its kind: "West" for "west region"."""
    plain = re.sub(r"[\u0300-\u036f]", "", unicodedata.normalize("NFKD", str(text))).casefold()      # an accent, and never the vowel signs of another script
    words = "".join(c if c.isalnum() or unicodedata.category(c)[0] == "M" else " " for c in plain).split()
    return tuple(w for w in words if w not in _KINDS | {"the", "only"}) or tuple(words)


def _same_name(a: str, b: str) -> bool:
    """Virginia is not West Virginia: every word counts."""
    a, b = _name(a), _name(b)
    return bool(a) and "".join(a) == "".join(b)


def _asks_for(question: str, segment: str, metric: str) -> bool:
    """Does the question name this segment, and not a longer name that holds it? "for the North East" does not ask for "North"."""
    said, name = _name(question), _name(segment)
    beside = answer._FILLER | answer._SAYING | answer._GENERIC | answer._stems(metric.replace("_", " ")) | {"what", "how", "many", "much", "show", "me", "give"}
    free = lambda i: not 0 <= i < len(said) or said[i].rstrip("s") in beside or said[i] in beside or said[i].isdigit()  # noqa: E731
    return any(said[i:i + len(name)] == name and free(i - 1) and free(i + len(name)) for i in range(len(said) - len(name) + 1)) if name else False


# ---- one metric under two names ------------------------------------------------------------------------
_ONE = {"avg": "average", "mean": "average", "number": "count", "num": "count", "cnt": "count", "pct": "rate", "percent": "rate", "percentage": "rate", "ratio": "rate", "share": "rate", "distinct": "unique", "canceled": "cancelled"}
_QUALIFIERS = {"gross", "net", "average", "median", "count", "rate", "unique", "active", "inactive", "new", "returning", "opened", "closed", "paid", "unpaid", "denied", "approved", "completed", "cancelled", "refunded", "delivered", "billed", "allowed",
               "budgeted", "planned", "forecast", "actual", "adjusted", "recurring", "pending", "open", "failed", "successful", "late", "first", "repeat", "lost", "won"}


def _parts(name) -> set[str]:
    return {_ONE.get(w, w) for w in _name(str(name).replace("_", " "))} - {"of", "sum", "total", "tot", "by", "per"}


def _another_metric(ctx: Ctx, definition: str) -> bool:
    """Is this the name of another metric than the one asked about? Only what is known to be another counts: a metric or a
    definition configured under that name, or a word that tells two apart ("gross" where the metric says "net"). A checker
    may well call net revenue `net_sales`, after the column it read."""
    metric, known = ctx.metric(), certified.metrics(ctx.cfg)
    names = lambda m: [m.name, m.measure, *m.words]  # noqa: E731
    said, route = _parts(definition), ctx.route()
    own = [metric, *(names(known[metric]) if metric in known else []), *([route.measure] if route and route.measure else [])]
    if any(said == _parts(n) for n in own):
        return False
    if any(said == _parts(n) for m in known.values() if m.name != metric for n in names(m)):
        return True
    if any(d.id == definition for d in ctx.definitions() if not d.is_default):
        return True
    mine = _parts(metric)
    return bool((said - mine) & _QUALIFIERS and (mine - said) & _QUALIFIERS)
