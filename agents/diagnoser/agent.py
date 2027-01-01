"""Diagnoser: if it is wrong, what caused it?

A cause is named when two things hold: the statement is proven to depart from the certified route, and that departure moves
the figure. The first comes from reading the statement (core/sqldiff.py). The second comes from asking the certified source
for the figure with and without the departure, or the checker where Arbiter cannot build that query itself. Every cause that
passes is posted, not only the first. A departure whose effect nobody could work out is posted too, and never as an experiment.

What it says about its own ground matters as much as the name:
- `experiment`: something was changed and the figure, or the answer, changed with it.
- `coincidence`: two things are there together and nothing showed that one makes the other: an answer that equals another
  period's figure, or several departures beside a wrong answer.
- `elimination`: nothing else was left, such as the only departure of a statement whose figure could not be asked for.
Only the first may close a case. When part of the gap stays without a name, that is posted as well (`no_context_cause`, with
what was seen), and the causes beside it are held below the review threshold: half a story does not close a case either.

A cause an admin has not approved yet cannot be named. It is posted as an observation.

With reruns on it also asks again. A failure that comes and goes is `intermittent`; a steady one is asked again without the
table or the agent under suspicion (rates.py). The state of the tables is the Lineage agent's question, not this one's.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date

from agents.base import Agent, Ctx, rerun, trial
from agents.diagnoser import rates
from agents.repairer import figures
from board.findings import Finding
from board.schema import active_sub_causes
from core import controls, periods, privacy, sqldiff, stats, util

BUDGET, MATCHES = 1.2, 8               # what the recomputed figures of one case may cost; how many other questions are looked through for one that fits
SURE, REPEATED, HALF = 0.88, 0.9, 0.6  # shown by the statement; shown by asking again too; true, and not the whole story
CHECKED = 3                            # batches between two looks at the stop switch and the day's money: nine reruns, where the Hunter has twelve
CAUSE = {"agent": "wrong_agent", "source": "wrong_source", "measure": "wrong_metric_definition", "aggregate": "wrong_aggregation", "window": "wrong_time_window",
         "filter": "wrong_filter", "join": "wrong_join_grain", "unit": "presentation_error"}
SEEN = {"wrong_aggregation": "aggregate", "wrong_filter": "filter", "wrong_join_grain": "join", "presentation_error": "unit", "rows": "rows", "unclear": "unclear_sql"}


@dataclass
class Cause:
    sub: str
    asset: str
    experiment: str = "sql_forensics"
    basis: str = "experiment"
    derived: str = "sql_forensics"
    confidence: float = SURE


class Diagnoser(Agent):
    name, version = "diagnoser", "2"
    question = "If it is wrong, what caused it?"

    def run(self, ctx: Ctx) -> list[Finding]:
        ctx = figures.Board(ctx)
        ev = [{"table": "turns", "id": ctx.turn["turn_id"]}]
        incorrect, scaled = ctx.first("answer_incorrect"), ctx.first("unit_or_scale_mismatch")
        if ctx.failed_turn():
            return self._failed(ctx, ev)
        if not incorrect and not scaled:
            return [Finding(self.name, "skipped", {"reason": "not_applicable"})]
        return _Work(ctx, ev, incorrect or {}, scaled).findings()

    def _failed(self, ctx: Ctx, ev) -> list[Finding]:
        error = (ctx.turn.get("error") or "").lower()
        access = re.search(r"permission|denied|not authori[sz]ed|access|forbidden|privilege", error)
        asset = (re.search(r"\b([a-z_][\w]*\.[a-z_][\w]*\.[a-z_][\w]*)\b", error) or [None, ""])[1] if access else ""
        sub, asset = "access_gap" if access else "tool_error", asset or (ctx.turn.get("cited_assets") or [""])[0]
        return [trial("status", "supports", sub, asset, ev),
                Finding(self.name, "context_cause", {"sub_cause": sub, "asset": asset, "experiment": "status", "basis": "experiment", "derived_from": "status"}, ev, 0.9)]


class _Work:
    """One case. The agent itself is shared between threads and keeps nothing."""

    def __init__(self, ctx: Ctx, ev: list, incorrect: dict, scaled: dict | None):
        self.ctx, self.ev, self.scaled = ctx, ev, scaled
        self.answer, self.verified = incorrect.get("answer_value"), incorrect.get("verified_value")
        said = ctx.answer_value() if scaled and self.answer is None else None
        self.meant = self.answer if said is None else said * (scaled.get("factor") or 1)         # the figure the statement gave, before it was put in thousands
        self.tol = ctx.cfg.threshold("judge_tolerance", 0.02)
        self.trail: list[Finding] = []
        self.causes: list[Cause] = []
        self.unnamed: list[str] = []            # what was seen and has no name: rows, unclear, or a cause nobody has approved
        self.experiments, self.cost, self.whole = 0, 0.0, True
        self._told: dict = {}                   # what the checker said about another question
        self.settled = False
        self.by_label = False                   # all that is open is which days a label stands for, on a table nobody can ask
        self.unshown: set[str] = set()          # clauses that differ, and nobody could work out whether that moves the figure
        self.r = figures.read(ctx)
        self.bench = figures.Bench(ctx, self.r, BUDGET)
        used = self.r.value.tables if self.r.value else []
        self.target = (ctx.turn.get("cited_assets") or [""])[0] or figures.shown(self.r, used[0] if used else None) or ""

    def findings(self) -> list[Finding]:
        ctx, extra = self.ctx, []
        asked_first = self._ambiguous()
        if figures.settle(self.bench, self.meant, self.tol) and self.r.used["window"] == self.r.certified.get("window"):
            self.trail.append(trial("clause_repair", "refutes", "wrong_time_window", "window", self.ev))
        if figures.settle_share(self.bench, self.verified if self.verified is not None else self.meant):
            self.trail.append(trial("clause_repair", "refutes", "wrong_metric_definition", "measure", self.ev))
        self._statement(asked_first)
        self._context()
        extra += self._again()
        if not self.causes and not self.unnamed:
            self._elsewhere()
        gaps = figures.gaps(ctx)
        if self.unshown and not any(g.value["what"] == "route" for g in gaps):
            gaps.append(Finding("", "could_not_check", {"what": "route", "reason": self.bench.why or "malformed"}, self.ev, 0.9))
        return [*self.trail, *extra, *self._posted(), *gaps]

    def _posted(self) -> list[Finding]:
        active, out = active_sub_causes(self.ctx.store), []
        named = {(c.sub, c.asset): c for c in reversed(self.causes) if c.sub in active}
        seen = list(dict.fromkeys([SEEN.get(c.sub, "none") for c in self.causes if c.sub not in active] + [SEEN[u] for u in self.unnamed]))
        half = bool(seen) or not self.whole
        for c in sorted(named.values(), key=lambda c: -c.confidence):
            value = {"sub_cause": c.sub, "asset": c.asset, "experiment": c.experiment, "basis": c.basis, "derived_from": c.derived}
            out.append(Finding("", "context_cause", value, self.ev, min(c.confidence, HALF) if half else c.confidence))
        if seen or not named:
            out += [Finding("", "no_context_cause", {"experiments": self.experiments, "observation": o}, self.ev, 0.7) for o in seen or ["none"]]
        out[0].cost = round(self.cost + self.bench.cost, 4)
        return out

    # -- the question itself -------------------------------------------------------------------------
    def _ambiguous(self) -> bool:
        """A question that fits two metrics should have been answered with a question. The statement is then read against the
        metric it did use, so that a wrong period on top of it is seen too."""
        ctx, context = self.ctx, self.ctx.context()
        if not context.ambiguous or ctx.signals.get("clarifying_question"):
            return False
        self.trail.append(trial("ambiguity", "supports", "should_have_asked", context.metric or self.target, self.ev))
        self.causes.append(Cause("should_have_asked", self.target, "ambiguity", derived="none", confidence=0.85))
        if (r := figures.meant(ctx)):
            self.r, self.bench = r, figures.Bench(ctx, r, BUDGET)
            if (v := self.bench.value(self.bench.mix())) is not None:        # by its own certified route, whatever the checker said
                self.trail.append(trial("metric_match", "supports" if figures.exact(v, self.answer) else "refutes", "should_have_asked", self.target, self.ev, value=v, compared_with=self.answer))
        elif context.variants:          # the statement works out neither of them: something else is going on, and nobody has said what
            self.whole = self._took()
            self.causes[-1].basis = "experiment" if self.whole else "elimination"
        return True

    def _took(self) -> bool:
        """Nobody can say how the metrics this question fits are worked out, so the statement cannot be held against them. Their
        figures can still be asked for. An answer that is the figure of one, to the digit, and of no other, is that metric's answer."""
        near = [v for v in self.ctx.context().variants if v.kind == "neighbor_metric"][:4]
        routes = [figures.route(self.ctx, v.question) for v in near]
        if self.answer is None or not self._may_check() or any(r and r.measure and r.aggregate for r in routes):
            return False
        for v in near:
            self._ask(v.question)
        told = [(v, self._told[v.question].value) for v in near]
        hits = [v for v, x in told if figures.exact(x, self.answer)]
        for v, x in told:
            if x is not None:
                self.trail.append(trial("metric_match", "supports" if [v] == hits else "refutes", "should_have_asked", privacy.key(v.question), self.ev, value=x, compared_with=self.answer))
        return len(hits) == 1

    def _may_check(self) -> bool:
        return bool(self.ctx.cfg.sim or self.ctx.cfg.flag("genie_code_task") or self.ctx.cfg.flag("metric_view_verifier"))

    def _ask(self, question: str) -> float | None:
        """The checker's figure for another question, asked for once in a case."""
        if question not in self._told:
            self._told[question] = got = self.ctx.platform.verify(question, self.ctx.turn["time"])
            self.experiments, self.cost = self.experiments + 1, self.cost + got.cost
        return self._told[question].value

    # -- the statement ---------------------------------------------------------------------------------
    def _statement(self, asked_first: bool) -> None:
        r, bench = self.r, self.bench
        if not r.route:
            return self._period()
        differ = r.differ() if r.quality == "exact" else []
        parts = {p.part: p for p in r.parts if p.outcome == "different"}
        other = {p.part for p in r.parts if p.outcome == "different"} - set(figures.CLAUSES) if r.quality == "exact" else set()
        certified = bench.value(bench.mix())
        elsewhere = bool({"source", "agent"} & (set(differ) | other))
        changed = r.changed()
        rebuilt = bench.value({**r.used, "source": r.certified.get("source")}) if r.used else None
        vague = False
        if rebuilt is None and r.used and None not in [r.used.get(c) for c in (*figures.CLAUSES[1:], "rows") if c in r.used]:
            rebuilt = self._checked(changed)
            vague = any(r.certified.get(c) is None for c in figures.CLAUSES)      # the route leaves something unsaid: the same figure is a match, and another one may come from that
        target = self.verified if self.verified is not None else certified
        # What the statement gives on the certified source, against what the person was told. None: another table, or not in the closed form.
        explained = None if rebuilt is None else figures.same(rebuilt, self.answer, self.tol) or (None if elsewhere or vague else False)
        if explained:       # the certified source gives the same answer when it is read the way the statement reads it: what it does otherwise is known
            differ = [c for c in figures.CLAUSES if c in differ or c in changed]
        effect = {c: self._moves(c, changed) for c in differ}
        moved = [c for c in differ if effect[c] is not False]
        both = {"measure", "aggregate"}         # a count of rows and a count of a key: either half put right alone may change nothing
        if both <= set(differ) and not both & set(moved) and self._moves(both, changed) is not False:
            moved = [c for c in differ if c in moved or c in both]
        if "agent" in other and self._moves("source", changed) is False:
            other -= {"agent"}                  # another agent, and the certified source read the same way gives the same answer
        # Another agent and another grain are undone with the rest: the certified source, read with what else the statement changed.
        effect |= {c: self._moves("source", changed) for c in other & {"agent", "grain"}}
        self.settled = bool(explained and moved)
        self.unshown = {c for c in (*moved, *(other & {"agent", "grain"})) if effect[c] is None}
        self.trail.append(trial("sql_forensics", "supports" if set(moved) - self.unshown or other - self.unshown else "inconclusive" if self.unshown else "refutes" if r.quality == "exact" and not r.open() else "inconclusive",
                                CAUSE.get(moved[0], "") if moved else "", self._found(parts, moved), self.ev))
        for c in differ:
            if rebuilt is not None:
                self.trail.append(trial("clause_repair", "inconclusive" if effect[c] is None else "supports" if c in moved else "refutes", CAUSE[c], c, self.ev, value=bench.value(bench.mix([x for x in changed if x != c])), compared_with=target))
        if rebuilt is not None and not vague and figures.exact(rebuilt, self.answer):      # the very answer, with this part as certified or left out: so it is as certified, or moves nothing
            for c in dict.fromkeys(p.part for p in r.parts if p.outcome == "cannot_tell" and p.part not in parts and r.taken_as_certified(p.part)):
                self.trail.append(trial("clause_repair", "refutes", CAUSE.get(c, "wrong_join_grain" if c == "grain" else ""), c, self.ev, value=rebuilt, compared_with=self.answer))
        self._name(moved, parts, "agent" in other, asked_first)
        self._no_page(asked_first, changed)
        if {"measure", "aggregate"} <= set(moved) and not asked_first:
            self._other_metric(changed, "wrong_metric_definition")
        self._scale(rebuilt, elsewhere)
        if other & {"rows"}:
            self.unnamed.append("rows")
        if "grain" in other and "join" not in moved:
            self.causes.append(Cause("wrong_join_grain", self.target))
        self._own_up({CAUSE[c] for c in self.unshown if c in CAUSE} | ({"wrong_join_grain"} if "grain" in self.unshown else set()), len(moved) + len(other) > 1 or bool(r.open()))
        if explained or any(c.sub == "presentation_error" for c in self.causes):
            return
        # Something is left: a clause nobody could read, or a figure the clauses do not account for.
        left = [c for c in r.open() if not (elsewhere and c == "measure" and self._same_words())]
        if left or r.quality != "exact":
            self.by_label = left == ["window"] and r.quality == "exact" and any(p.part == "window" and p.why == "label_of_another_table" for p in r.parts)
            self.whole = False
            if self.causes:         # without one, `_elsewhere` looks further
                self.unnamed.append("unclear")
        if explained is False and not other & {"rows"}:
            self.whole = False

    def _period(self) -> None:
        """No certified route is on record. The period the person named still is, and the statement shows which one it took. When its
        own query, moved to the period that was asked for and changed in nothing else, comes to the checked figure, the period was it."""
        asked, used = self.ctx.asked_period(), self.r.used
        if None in (asked, used.get("window"), self.verified, self.answer) or self.ctx.one_period((used["window"].start.isoformat(), used["window"].end.isoformat()), asked):
            return
        want = periods.Interval(*(date.fromisoformat(d) for d in asked))
        mine, moved = (self.bench.value({**used, "window": w}) for w in (used["window"], want))
        if mine is None or moved is None:
            return
        hit = figures.same(mine, self.answer, self.tol) and figures.exact(moved, self.verified) and not figures.same(mine, moved, self.tol)
        self.trail.append(trial("clause_repair", "supports" if hit else "inconclusive", "wrong_time_window", "window", self.ev, value=moved, compared_with=self.verified))
        if hit:
            self.causes.append(Cause("wrong_time_window", self.target))

    def _own_up(self, subs: set[str], several: bool) -> None:
        """A difference whose effect nobody could work out: with nothing beside it, it is what is left. Beside another, it is only there."""
        for c in self.causes:
            if c.sub in subs and c.basis == "experiment":
                c.basis, c.confidence, self.whole = "coincidence" if several else "elimination", HALF, False

    def _value(self, changed) -> float | None:
        """The certified figure with these clauses as the statement has them, and with them any the certified route does not say."""
        silent = {c for c in figures.CLAUSES if self.r.certified.get(c) is None}
        v = self.bench.value(self.bench.mix(sorted({*changed, *silent}, key=figures.CLAUSES.index)))
        return self._checked(changed) if v is None else v

    def _checked(self, changed) -> float | None:
        """The same figure from the checker, for a query Arbiter cannot build or may not run: a rate, a source that is not on its
        list. The checker answers questions, so it knows the certified figure and those of other periods and other metrics."""
        changed, r, ctx = set(changed), self.r, self.ctx
        if not changed:
            return self.verified
        if changed == {"window"}:
            kind, fits = "time_window", lambda near: near.window == r.used["window"]
        elif changed <= {"measure", "aggregate"}:
            want = {c: r.used[c] if c in changed else r.certified.get(c) for c in ("measure", "aggregate")}
            want["measure"] = getattr(want["measure"], "column", want["measure"])
            kind, fits = "neighbor_metric", lambda near: near.measure and near.measure.lower() == str(want["measure"]).lower() and near.aggregate == want["aggregate"]
        else:
            return None
        if not self._may_check():
            return None
        for v in [v for v in ctx.context().variants if v.kind == kind][:MATCHES]:
            near = figures.route(ctx, v.question)
            if near is None or not fits(near):
                continue
            return self._ask(v.question)
        return None

    def _moves(self, clause: str | set, changed: list[str]) -> bool | None:
        """Does the figure change when this clause alone is put right, or alone is put wrong? A difference that moves nothing is
        no cause. None: the figures it takes could not be had."""
        mine = {clause} if isinstance(clause, str) else clause
        if clause == "source" or not mine <= set(changed):      # not something the certified source can be asked to repeat. Everything else as the statement has it: the answer itself?
            v = self._value(changed)
            return None if v is None else not figures.same(v, self.answer, self.tol)
        every, without = self._value(changed), self._value([c for c in changed if c not in mine])
        if every is None or without is None:
            return None
        if not figures.same(every, without, self.tol):
            return True
        alone, plain = self._value(mine), self._value([])
        return None if alone is None or plain is None else not figures.same(alone, plain, self.tol)

    def _found(self, parts: dict, moved: list[str]) -> str:
        p = parts.get(moved[0]) if moved else None
        return figures.shown(self.r, p.found) or self.target if p and p.part in ("source", "measure") else self.target

    def _name(self, moved: list[str], parts: dict, elsewhere: bool, asked_first: bool) -> None:
        r = self.r
        if elsewhere:           # the wrong agent reads its own tables: one cause, not two
            self.causes.append(Cause("wrong_agent", self.ctx.turn.get("agent") or self.target))
        elif "source" in moved:
            found = parts["source"].found if "source" in parts else None
            self.causes.append(Cause("wrong_source", figures.full_name(self.ctx, found) if figures.shown(r, found) else self.target))
        if asked_first:         # which metric was meant is the open question: its measure is no second fault
            moved = [c for c in moved if c not in ("measure", "aggregate")]
        kin = figures.kin(self.ctx, r)
        if "measure" in moved and "aggregate" in parts and ("measure" not in parts or r.counted()):
            moved = [c for c in moved if c != "measure"]        # counting rows instead of adding a column up: one change, to how it is worked out
        if kin == "certified" and {"measure", "aggregate"} & set(moved):
            self.whole = False                                  # another certified definition: not a wrong one, and no cause of its own
        elif "measure" in moved:
            self.causes.append(Cause("wrong_metric_definition", self.target))
            if "aggregate" in moved and kin != "neighbour":
                self.causes.append(Cause("wrong_aggregation", self.target))
        elif "aggregate" in moved:
            self.causes.append(Cause("wrong_aggregation", self.target))
            if kin == "neighbour" and r.counted():              # and the count of rows is a metric of its own: two names fit, and the statement cannot say which
                self.causes.append(Cause("wrong_metric_definition", self.target, basis="coincidence", confidence=0.65))
                self.whole = False
        elif elsewhere or "source" in moved:       # a column of another table proves nothing by its name: one known to be another metric's is a hint
            if kin == "neighbour":
                self.causes.append(Cause("wrong_metric_definition", self.target, basis="coincidence", confidence=0.65))
                self.whole = False
        self.causes += [Cause(CAUSE[c], self.target) for c in moved if c in ("window", "filter", "join")]

    def _same_words(self) -> bool:
        return figures.kin(self.ctx, self.r) == "same"

    def _no_page(self, asked_first: bool, changed: list[str]) -> None:
        """Nobody has written down what the metric is, and the statement used something that is not it."""
        ctx, r = self.ctx, self.r
        page = ctx.context().has_definition_page
        if page is not None:
            self.trail.append(trial("ontology_lookup", "supports" if page is False else "refutes", "missing_knowledge", ctx.context().metric or self.target, self.ev))
        if page is not False or asked_first or r.certified.get("measure") and r.route.provenance != "ontology" or r.quality == "unreadable":
            return                      # a certified measure is on record: the search missed the page, the knowledge is there
        if r.used.get("measure") and r.used.get("aggregate"):
            # Everything as certified, and the statement's own measure. When that is the certified figure, the statement knew what to add up.
            others = [c for c in changed if c not in ("measure", "aggregate")]
            if not others and not r.counted():      # a count of rows is a metric, and the usual slip where something else is to be counted: its figure shows neither
                self._other_metric(changed, "missing_knowledge")
            v = self.bench.value(self.bench.mix(["measure", "aggregate"]))
            if v is not None and self.verified is not None:
                self.experiments += 1
                right = figures.same(v, self.verified, self.tol)
                self.trail.append(trial("clause_repair", "refutes" if right else "supports", "missing_knowledge", self.target, self.ev, value=v, compared_with=self.verified))
                if not right and not others and self._added_up_otherwise(v):
                    return
                if not right:
                    self.causes.append(Cause("missing_knowledge", self.target, "ontology_lookup", derived="none", confidence=0.85))
                return
            if others:
                self.whole = False
        if not self.causes and r.quality == "exact":
            self.causes.append(Cause("missing_knowledge", self.target, "ontology_lookup", "elimination", "none", 0.75))
        elif not self.causes:
            self.causes.append(Cause("missing_knowledge", self.target, "ontology_lookup", "elimination", "none", HALF))
        else:
            self.whole = False

    def _added_up_otherwise(self, given: float) -> bool:
        """Nobody has written down how the metric is worked out, and the statement may have the right column and the wrong sum. The same
        column added up another way is the checked figure to the digit: then that is the mistake, whatever metric the answer is the
        figure of."""
        r = self.r
        for how in [h for h in ("sum", "avg", "count_distinct") if h != r.used["aggregate"]] if isinstance(r.used["measure"], str) else []:
            v = self.bench.value(self.bench.mix(["measure"], aggregate=how))
            if v is not None and figures.exact(v, self.verified) and not figures.same(v, given, self.tol):
                self.trail.append(trial("clause_repair", "supports", "wrong_aggregation", "aggregate", self.ev, value=v, compared_with=self.verified))
                self.causes.append(Cause("wrong_aggregation", self.target))
                self.whole = False
                return True
        return False

    def _other_metric(self, changed: list[str], sub: str) -> None:
        """The statement adds up what another metric is made of. Is the answer that metric's figure, by the checker's own account?
        Then the other metric is what was taken, whole, and the checker is right about a question like this one. A checker that is
        always out by the same factor gives another number here. Nothing is asked when anything else was changed as well."""
        if set(changed) - {"measure", "aggregate"} or figures.kin(self.ctx, self.r) != "neighbour":
            return
        v = self._checked({"measure", "aggregate"})
        if v is None and sub == "wrong_metric_definition":      # the checker has none of it. The certified source has, and it is that metric by its own route
            v = self.bench.value(self.bench.mix(["measure", "aggregate"]))
        if v is not None:
            self.trail.append(trial("metric_match", "supports" if figures.exact(v, self.answer) else "refutes", sub, self.target, self.ev, value=v, compared_with=self.answer))

    def _scale(self, rebuilt: float | None, elsewhere: bool) -> None:
        """The right figure said in thousands, or as a fraction: exactly a power of ten off."""
        nothing = self.r.quality == "exact" and not self.causes
        figure = None if elsewhere else rebuilt if rebuilt is not None else self.verified if nothing else None
        if self.scaled or figures.scaled(figure, self.answer):
            self.causes.append(Cause("presentation_error", self.target, derived="none"))

    # -- the conversation --------------------------------------------------------------------------------
    def _context(self) -> None:
        """In a follow-up, a period or a segment that differs may be one the person had set and Genie One forgot. The Context
        Keeper says so; where it has said nothing yet, the name stands and a person looks."""
        ctx = self.ctx
        lost = [f["value"].get("slot") for claim in ("context_lost", "context_overcarried") for f in ctx.findings(claim)]
        slots = {"window": ("wrong_time_window",), "segment": ("wrong_filter",), "metric": ("wrong_metric_definition", "missing_knowledge")}
        subs = {s for slot in lost for s in slots.get(slot, ())}
        if lost:
            hit = [c for c in self.causes if c.sub in subs]
            self.causes = [c for c in self.causes if c.sub not in subs]
            if hit:
                self.causes.append(Cause("lost_context", self.target, hit[0].experiment, hit[0].basis, "none", hit[0].confidence))
            elif not self.causes:       # the conversation shows that something was dropped, and nothing shows yet that the figure comes from that
                self.causes.append(Cause("lost_context", self.target, basis="elimination", derived="none", confidence=HALF))
            return
        spoke = any(f["claim"] not in ("skipped", "could_not_check") for f in ctx.findings(agent="context_keeper"))
        turn, talk = ctx.turn, ("conversation_id", "person_hash", "time")
        # A clause from an earlier turn can be left out of a follow-up, and can be kept after a change of subject.
        earlier = ctx.asked().turns_used > 1 or all(turn.get(k) for k in talk) and bool(ctx.store.select("turns", {**{k: turn[k] for k in talk[:2]}, "time": ("<", turn["time"])}, limit=1))
        if earlier and not spoke and any(c.sub in ("wrong_time_window", "wrong_filter") for c in self.causes):
            self.whole = False

    # -- asking again ------------------------------------------------------------------------------------
    def _again(self) -> list[Finding]:
        ctx, turn, cfg = self.ctx, self.ctx.turn, self.ctx.cfg
        if self.verified is None or controls.reruns_allowed(ctx.store, cfg) is not None:
            return []
        question, who = ctx.asked().question, cfg.get("identities.hunter", "test")
        by_name, run = {}, []

        def batch(suspect):
            if run and len(run) % CHECKED == 0 and controls.reruns_allowed(ctx.store, cfg) is not None:
                return None
            run.append(suspect)
            r = rerun(ctx, question, self.verified, "diagnose", "original", by_name.get(suspect), phase="access_removed" if suspect else "baseline")
            self.cost += r["cost"]
            return r["votes"].get("pass", 0), r["votes"].get("pass", 0) + r["votes"].get("fail", 0)

        got, out = rates.baseline(batch, rates.Rates()), []
        right, asked = got.base
        if got.state == "open":
            return []
        self.trail.append(trial("baseline", {"steady": "supports", "not_repeated": "refutes"}.get(got.state, "inconclusive"), "", who, self.ev, runs=asked, passed=right, compared_with=self.verified))
        if got.state == "not_repeated":
            return [Finding("", "identity_differs", {"identity": who}, self.ev, 1.0)]      # it does not fail under a service identity: nothing further can be read from asking
        if got.state == "intermittent":
            low, high = stats.binom_interval(right, asked)
            return [Finding("", "intermittent", {"passes": right, "runs": asked, "low": round(low, 3), "high": round(high, 3)}, self.ev, 0.9)]
        suspects = [] if self.settled else self._suspects()      # the certified source gives this very answer when it is read as the statement reads it: no table is left to suspect
        by_name.update({i["lacks"][0]: i for i in ctx.platform.test_identities(suspects)} if suspects else {})
        if not by_name:
            return out
        got = rates.compare(batch, list(by_name), got)
        self.experiments += len(got.screened)
        sub = lambda s: "wrong_agent" if s.startswith("agent:") or s == turn.get("agent") else "wrong_source"  # noqa: E731
        for s, (right, asked) in got.screened.items():
            if s not in got.tested:
                self.trail.append(trial("access_removed", "refutes" if 2 * right <= asked else "inconclusive", sub(s), s, self.ev, runs=asked, passed=right, compared_with=self.verified))
        for s, (right, asked, p) in got.tested.items():
            rose = p <= rates.ALPHA / len(by_name)
            self.trail.append(trial("access_removed", "supports" if rose else "inconclusive", sub(s), s, self.ev, runs=asked, passed=right, compared_with=self.verified))
            self.trail.append(trial("rate_comparison", "supports" if rose else "inconclusive", sub(s), s, self.ev, runs=asked + got.fresh[1], passed=right, value=round(p, 4), compared_with=got.fresh[0] / got.fresh[1]))
        if got.named:
            mine = next((c for c in self.causes if c.sub == sub(got.named)), None)
            if mine is None and not any(c.sub == "wrong_agent" for c in self.causes):
                self.causes.append(mine := Cause(sub(got.named), got.named))
            if mine:
                mine.asset, mine.experiment, mine.basis, mine.derived, mine.confidence = got.named, "access_removed", "experiment", "none", REPEATED
                if self.by_label:               # without that table the answer is right, so what its label meant is no second fault
                    self.whole, self.unnamed = True, [u for u in self.unnamed if u != "unclear"]
        return out

    def _suspects(self) -> list[str]:
        """The tables and the agent that the statement has not cleared: taking away one that is as certified tells nothing."""
        turn, r = self.ctx.turn, self.r
        clear = {p.part for p in r.parts if p.outcome == "same"}
        own = r.certified.get("source")
        tables = [a for a in turn.get("cited_assets") or [] if not (own and sqldiff._table(a, own))]
        if "source" in clear:
            tables = []
        elif r.value and (used := r.tables):
            tables = [a for a in tables if any(sqldiff._table(a, t) for t in used)] or tables
        return tables + ([turn["agent"]] if turn.get("agent") and "agent" not in clear else [])

    # -- when the statement shows nothing ------------------------------------------------------------------
    def _elsewhere(self) -> None:
        """Does the answer equal another period's figure, or another metric's? Asked only for what the statement left open.
        A match is a coincidence until something else shows it, and two matches show that there are such coincidences."""
        ctx, r = self.ctx, self.r
        parts = {p.part: p.outcome for p in r.parts}
        unread = r.quality == "unreadable" or not r.route or not r.parts
        left = [c for c in ("window", "measure") if unread or parts.get(c, "cannot_tell") == "cannot_tell"]
        hits: list[Cause] = []
        if self.answer is not None and self._may_check():
            for kind, clause, sub, name in (("time_window", "window", "wrong_time_window", "window_match"), ("neighbor_metric", "measure", "wrong_metric_definition", "metric_match")):
                for v in [v for v in ctx.context().variants if v.kind == kind and clause in left][:4]:
                    if privacy.key(v.question) == ctx.case["pattern_key"]:
                        continue
                    value = self._ask(v.question)
                    hit = bool(util.same_number(value, self.answer, self.tol))
                    self.trail.append(trial(name, "supports" if hit else "refutes", sub, privacy.key(v.question), self.ev, value=value, compared_with=self.answer))
                    if hit:
                        hits.append(Cause(sub, self.target, name, "coincidence", "none", 0.65))
        if len(hits) == 1:
            self.causes += hits
            return
        if left == ["measure"] and not unread and r.open() == ["measure"] and ctx.context().has_definition_page and not hits:
            self.causes.append(Cause("wrong_metric_definition", self.target, "ontology_lookup", "elimination", "none", HALF))       # all the rest was read and is as certified
        elif left or r.open():
            self.unnamed.append("unclear")
