"""Sceptic: what would prove the leading explanation wrong?

It takes only the name of the leading explanation from the board, not the evidence behind it. It lists the tests whose
result could overturn that explanation, leaves out the ones that were already run, and runs the cheapest of the rest.

- `definition` (free): is the thing the explanation rests on there at all? A cause in the period, when the statement has the
  certified period; a missing definition, when a certified one is on record.
- `clause_repair`: put the blamed clause right and leave everything else as it was. A figure that does not move clears it.
- `second_route`: ask the certified source itself for the figure. An answer said to be wrong that the source gives back is
  not wrong; an answer said to be right that it does not give is not right. Where Genie One should have asked which of two
  metrics was meant: two metrics with one and the same figure left nothing to ask.
- `metric_match`: an explanation by elimination (nobody wrote the metric down, and the statement did something) fails unless the
  statement did something known: it must be another metric's own certified query, and the answer that metric's figure to the
  digit. Passing is more than survival. What was taken is then shown by a route the checker had no part in.
- `value_as_of`: a table said to have moved the figure is read once more, one version earlier. A figure that moves as much
  from one ordinary day to the next was not moved by that change.
- `repeat_baseline` (reruns only): does it still fail when it is asked again?

`broke` sends the case to a person. `survived` is no evidence for the explanation: one failed attempt to break it proves little.
"""
from __future__ import annotations

from datetime import timedelta

from agents.base import Agent, Ctx, rerun, trial
from agents.repairer import figures
from board.findings import Finding
from core import controls, sqldiff, util

BUDGET = 0.35
CLAUSE = {"wrong_time_window": "window", "wrong_filter": "filter", "wrong_metric_definition": "measure", "wrong_aggregation": "aggregate", "wrong_join_grain": "join", "wrong_source": "source"}
NAMED = {"definition": "ontology_lookup", "repeat_baseline": "baseline"}     # a test of ours and the name another agent runs it under


class Sceptic(Agent):
    name, version = "sceptic", "1"
    question = "What would prove the leading explanation wrong?"

    def run(self, ctx: Ctx) -> list[Finding]:
        ctx = figures.Board(ctx)
        lead = self._lead(ctx)
        if lead is None:
            return [Finding(self.name, "skipped", {"reason": "not_applicable"})]
        ev, r = [{"table": "turns", "id": ctx.turn["turn_id"]}], figures.read(ctx)
        bench, spent, outcome, test = figures.Bench(ctx, r, BUDGET), 0.0, "could_not_test", None
        if (shown := self._metric_match(ctx, lead, r, ev)):
            return [shown, *figures.gaps(ctx)]
        for name in self._tests(ctx, lead, r):
            got = getattr(self, "_" + name)(ctx, lead, r, bench)
            if isinstance(got, tuple):
                got, spent = got
            test = test or name
            if got is not None:
                outcome, test = "survived" if got else "broke", name
                break
        if test is None:
            return [Finding(self.name, "skipped", {"reason": "settled"})]        # every test that could overturn it has been run
        out = Finding(self.name, "sceptic_test", {"against": lead[0], "test": test, "outcome": outcome}, ev, 0.85, round(bench.cost + spent, 4))
        return [out, *figures.gaps(ctx)]

    @staticmethod
    def _lead(ctx: Ctx) -> tuple[str, str | None] | None:
        """(the explanation a verdict would rest on, what it blames)."""
        if ctx.failed_turn():
            return None                  # the platform said itself that it failed
        cause = max(ctx.all("context_cause"), key=lambda c: c["_confidence"], default=None)
        if cause and ctx.first("answer_incorrect"):
            return cause["sub_cause"], cause.get("asset")
        if ctx.first("answer_correct"):
            sick = max(ctx.all("source_unhealthy"), key=lambda s: (s.get("material") == "yes", s["_confidence"]), default=None)
            return ("data_wrong", sick["asset"]) if sick else ("belief_wrong", None)
        return None

    @staticmethod
    def _tests(ctx: Ctx, lead, r) -> list[str]:
        """The tests that could overturn it, the cheapest first, without those already run by others."""
        sub, _ = lead
        done = {f["value"].get("name") for f in ctx.findings("experiment") if f["agent"] != "lineage"}
        fits = {c for f in ctx.findings("minimal_repair") for c in [f["value"].get("clause")] if f["value"].get("matches") and (f["value"].get("alternatives") or 1) < 2}
        if sub == "data_wrong":
            return ["value_as_of"]
        if sub == "belief_wrong":
            return ["second_route"]
        out = []
        if sub in CLAUSE:
            out = ["definition"] + (["clause_repair"] if CLAUSE[sub] not in fits and sub != "wrong_source" else [])
        elif sub in ("missing_knowledge", "wrong_agent"):
            out = ["definition"]
        return out + ["second_route"] + (["repeat_baseline"] if "baseline" not in done and controls.reruns_allowed(ctx.store, ctx.cfg) is None else [])

    # -- the tests: True it survived, False it broke, None it could not be told --------------------------
    def _definition(self, ctx, lead, r, bench) -> bool | None:
        """Only an answer that overturns counts: a cause whose ground is there has not been tested by that."""
        sub, asset = lead
        same = {p.part for p in r.parts} - {p.part for p in r.parts if p.outcome != "same"}
        if sub == "missing_knowledge":
            known = r.route and r.route.provenance != "ontology" and r.route.measure and "measure" not in r.route.unknown
            return False if known and "measure" in same and "aggregate" in same else None
        if sub == "wrong_agent":
            return False if "agent" in same else None
        if CLAUSE[sub] in ("measure", "aggregate") and figures.kin(ctx, r) == "certified":
            return False                 # it used another certified definition: that is not a wrong one
        return False if CLAUSE[sub] in same else None

    @staticmethod
    def _metric_match(ctx, lead, r, ev) -> Finding | None:
        """Is the answer another metric's figure, by that metric's own certified query? Where the metric that was asked for has
        a certified query as well, nothing was missing: `definition` says so."""
        if lead[0] != "missing_knowledge" or r.certified.get("measure") and r.route.provenance != "ontology" or any(t.get("name") == "metric_match" and t.get("outcome") == "supports" for t in ctx.all("experiment")):
            return None
        said = (ctx.first("answer_incorrect") or {}).get("answer_value")
        if (got := figures.taken(ctx, said, BUDGET)) is None:
            return None
        bench, v = got
        out = trial("metric_match", "supports", lead[0], bench.r.route.source, ev, value=v, compared_with=said)
        out.cost = bench.cost
        return out

    def _clause_repair(self, ctx, lead, r, bench) -> bool | None:
        clause, changed = CLAUSE[lead[0]], r.changed()
        if clause not in changed:
            return None
        pair = {"measure", "aggregate"} if clause in ("measure", "aggregate") else {clause}
        there, without = bench.value(bench.mix(changed)), bench.value(bench.mix([c for c in changed if c not in pair]))
        if there is None or without is None:
            return None
        return not figures.same(there, without, ctx.cfg.threshold("judge_tolerance", 0.02))

    def _second_route(self, ctx, lead, r, bench) -> bool | None:
        right = lead[0] == "belief_wrong"
        said = (ctx.first("answer_correct" if right else "answer_incorrect") or {}).get("answer_value")
        if lead[0] == "should_have_asked":
            return None if said is None else figures.readings_differ(ctx, bench)
        v = bench.value(bench.mix()) if r.route else None
        if v is None or said is None:
            return None
        same = figures.same(v, said, ctx.cfg.threshold("judge_tolerance", 0.02))
        return same if right else not same

    def _value_as_of(self, ctx, lead, r, bench) -> bool | None:
        """Did the figure move more across the change than it does from one ordinary version to the next?"""
        asset, now = lead[1], util.parse_ts(ctx.turn["time"])
        events = sorted((util.parse_ts(e.at) for e in ctx.platform.history(asset, ctx.turn["time"]) or [] if e.operation != "metadata"), reverse=True)
        window = r.used.get("window") or r.certified.get("window")
        if len(events) < 3 or window is None or not sqldiff._table(asset, r.certified.get("source")):
            return None
        before, earlier = (events[k] - timedelta(minutes=1) for k in (0, 1))
        end = min(window.end, events[2].date())          # the days that were over when the earliest of the three versions was written
        if window.start >= end:
            return None
        closed = bench.mix([c for c in r.changed() if c != "window"], window=type(window)(window.start, end))
        late, mid, early = (bench.value(closed, util.iso(t)) for t in (now, before, earlier))
        if None in (late, mid, early):
            return None
        tol = ctx.cfg.threshold("judge_tolerance", 0.02)
        moved, usual = abs(late - mid), abs(mid - early)
        if moved <= tol * abs(mid) or usual > 2 * moved:
            return None                  # it is not this change that moved it, and the one before may well have
        return moved > 2 * usual

    def _repeat_baseline(self, ctx, lead, r, bench):
        wrong = ctx.first("answer_incorrect") or {}
        if wrong.get("verified_value") is None:
            return None
        got = rerun(ctx, ctx.asked().question, wrong["verified_value"], "sceptic", phase="baseline")
        votes = got["votes"]
        return (None if votes.get("pass", 0) + votes.get("fail", 0) == 0 else votes.get("fail", 0) > 0), got["cost"]
