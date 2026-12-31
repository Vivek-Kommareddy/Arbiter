"""Diagnoser: if it is wrong, what caused it?

A cause is named when two things hold: the statement is proven to depart from the certified route, and that departure moves
the figure. The first comes from reading the statement (core/sqldiff.py). The second comes from asking the certified source
for the figure with and without the departure. Every cause that passes is posted, not only the first.

What it says about its own ground matters as much as the name:
- `experiment`: something was changed and the figure, or the answer, changed with it.
- `coincidence`: the answer happens to equal another period's or another metric's figure, and nothing showed that it is one.
- `elimination`: nothing else was left.
Only the first may close a case. When part of the gap stays without a name, that is posted as well (`no_context_cause`, with
what was seen), and the causes beside it are held below the review threshold: half a story does not close a case either.

A cause an admin has not approved yet cannot be named. It is posted as an observation.

With reruns on it also asks again. A failure that comes and goes is `intermittent`; a steady one is asked again without the
table or the agent under suspicion (rates.py). The state of the tables is the Lineage agent's question, not this one's.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass

from agents.base import Agent, Ctx, rerun, trial
from agents.diagnoser import rates
from agents.repairer import figures
from board.findings import Finding
from board.schema import active_sub_causes
from core import controls, privacy, sqldiff, stats, util

BUDGET = 1.2                           # what the recomputed figures of one case may cost
SURE, REPEATED, HALF = 0.88, 0.9, 0.6  # shown by the statement; shown by asking again too; true, and not the whole story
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
        self.tol = ctx.cfg.threshold("judge_tolerance", 0.02)
        self.trail: list[Finding] = []
        self.causes: list[Cause] = []
        self.unnamed: list[str] = []            # what was seen and has no name: rows, unclear, or a cause nobody has approved
        self.experiments, self.cost, self.whole = 0, 0.0, True
        self.r = figures.read(ctx)
        self.bench = figures.Bench(ctx, self.r, BUDGET)
        used = self.r.value.tables if self.r.value else []
        self.target = (ctx.turn.get("cited_assets") or [""])[0] or figures.shown(self.r, used[0] if used else None) or ""

    def findings(self) -> list[Finding]:
        ctx, extra = self.ctx, []
        asked_first = self._ambiguous()
        figures.settle(self.bench, self.answer, self.tol)
        self._statement(asked_first)
        self._context()
        extra += self._again()
        if not self.causes and not self.unnamed:
            self._elsewhere()
        return [*self.trail, *extra, *self._posted(), *figures.gaps(ctx)]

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
        tried = []
        for v in [v for v in context.variants if v.kind == "neighbor_metric"][:4]:
            r = figures.read(ctx, v.question)
            if r.route and {p.part: p.outcome for p in r.parts}.get("measure") == "same" and "aggregate" not in r.differ():
                tried.append(r)
        if tried:
            self.r = min(tried, key=lambda r: len(r.differ()))
            self.bench = figures.Bench(ctx, self.r, BUDGET)
        return True

    # -- the statement ---------------------------------------------------------------------------------
    def _statement(self, asked_first: bool) -> None:
        r, bench = self.r, self.bench
        if not r.route:
            return
        differ = r.differ() if r.quality == "exact" else []
        parts = {p.part: p for p in r.parts if p.outcome == "different"}
        other = {p.part for p in r.parts if p.outcome == "different"} - set(figures.CLAUSES) if r.quality == "exact" else set()
        certified = bench.value(bench.mix())
        elsewhere = bool({"source", "agent"} & (set(differ) | other))
        rebuilt = bench.value({**r.used, "source": r.certified.get("source")}) if r.used else None
        target = self.verified if self.verified is not None else certified
        # What the statement gives on the certified source, against what the person was told. None: another table, or not in the closed form.
        explained = None if rebuilt is None or elsewhere else figures.same(rebuilt, self.answer, self.tol)
        changed = [c for c in figures.CLAUSES if c != "source" and self._changed(c)]
        if explained:       # the certified source gives the same answer when it is read the way the statement reads it: what it does otherwise is known
            differ = [c for c in figures.CLAUSES if c in differ or c in changed]
        moved = [c for c in differ if self._moves(c, changed, certified)]
        self.trail.append(trial("sql_forensics", "supports" if moved or other else "refutes" if r.quality == "exact" and not r.open() else "inconclusive",
                                CAUSE.get(moved[0], "") if moved else "", self._found(parts, moved), self.ev))
        for c in differ:
            if rebuilt is not None:
                self.trail.append(trial("clause_repair", "supports" if c in moved else "refutes", CAUSE[c], c, self.ev, value=bench.value(bench.mix([x for x in changed if x != c])), compared_with=target))
        self._name(moved, parts, "agent" in other, asked_first)
        self._no_page(asked_first, changed)
        self._scale(rebuilt, elsewhere)
        if other & {"rows"}:
            self.unnamed.append("rows")
        if "grain" in other and "join" not in moved:
            self.causes.append(Cause("wrong_join_grain", self.target))
        if explained or any(c.sub == "presentation_error" for c in self.causes):
            return
        # Something is left: a clause nobody could read, or a figure the clauses do not account for.
        left = [c for c in r.open() if not (elsewhere and c == "measure" and self._same_words())]
        if left or r.quality != "exact" and r.quality != "unreadable":
            self.unnamed.append("unclear") if self.causes or not elsewhere else None
            self.whole = False
        if explained is False and not other & {"rows"}:
            self.whole = False

    def _changed(self, clause: str) -> bool:
        """The statement has it otherwise, as far as its own words go."""
        a, b = self.r.used.get(clause), self.r.certified.get(clause)
        if a is None or b is None:
            return False
        if clause == "filter":
            low = lambda f: {k.lower(): sorted(map(str, v)) if isinstance(v, list) else [str(v)] for k, v in f.items()}  # noqa: E731
            return low(a) != low(b)
        return a.lower() != b.lower() if isinstance(a, str) else a != b

    def _moves(self, clause: str, changed: list[str], certified: float | None) -> bool:
        """Does the figure change when this clause alone is put right, or alone is put wrong? A difference that moves nothing is
        no cause. Not known counts as yes: the statement itself has shown the difference."""
        if clause == "source":      # the other clauses as the statement has them, on the certified source: the answer itself?
            v = self.bench.value(self.bench.mix(changed))
            return v is None or not figures.same(v, self.answer, self.tol)
        every, without = self.bench.value(self.bench.mix(changed)), self.bench.value(self.bench.mix([c for c in changed if c != clause]))
        if every is None or without is None or clause not in changed or not figures.same(every, without, self.tol):
            return True
        alone = self.bench.value(self.bench.mix([clause]))
        return alone is None or certified is None or not figures.same(alone, certified, self.tol)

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
        kin = self._kin()
        if "measure" in moved and "measure" not in parts and "aggregate" in parts:
            moved = [c for c in moved if c != "measure"]        # counting rows instead of adding a column up: one change, to how it is worked out
        if kin == "certified" and {"measure", "aggregate"} & set(moved):
            self.whole = False                                  # another certified definition: not a wrong one, and no cause of its own
        elif "measure" in moved:
            self.causes.append(Cause("wrong_metric_definition", self.target))
            if "aggregate" in moved and not kin:
                self.causes.append(Cause("wrong_aggregation", self.target))
        elif "aggregate" in moved:
            self.causes.append(Cause("wrong_aggregation", self.target))
        elif elsewhere or "source" in moved:       # a column of another table proves nothing by its name: one known to be another metric's is a hint
            if kin == "neighbour" and not self._same_words():
                self.causes.append(Cause("wrong_metric_definition", self.target, basis="coincidence", confidence=0.65))
                self.whole = False
        self.causes += [Cause(CAUSE[c], self.target) for c in moved if c in ("window", "filter", "join")]

    def _words(self) -> tuple | None:
        a, b = self.r.used.get("measure"), self.r.used.get("aggregate")
        return (a.lower(), b) if a and b else None

    def _same_words(self) -> bool:
        m, a = self.r.certified.get("measure"), self.r.certified.get("aggregate")
        words = self._words()
        return bool(m and words) and words[0] == m.lower() and a in (None, words[1])

    def _kin(self) -> str | None:
        """What the statement added up, when it is something with a name of its own: `certified` for another certified
        definition of the same metric, `neighbour` for another metric."""
        words, ctx = self._words(), self.ctx
        if words is None:
            return None
        question = ctx.asked().question
        source = self.r.certified.get("source")
        for d in ctx.platform.definitions(question):
            if not d.is_default and d.measure and (d.measure.lower(), d.aggregate) == words and (not d.source or not source or sqldiff._table(d.source, source)):
                return "certified"
        for v in [v for v in ctx.context().variants if v.kind == "neighbor_metric"][:4]:
            near = ctx.platform.certified_route(v.question, ctx.turn.get("time"))
            if near and near.measure and (near.measure.lower(), near.aggregate) == words:
                return "neighbour"
        return None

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
            v = self.bench.value(self.bench.mix(["measure", "aggregate"]))
            if v is not None and self.verified is not None:
                self.experiments += 1
                right = figures.same(v, self.verified, self.tol)
                self.trail.append(trial("clause_repair", "refutes" if right else "supports", "missing_knowledge", self.target, self.ev, value=v, compared_with=self.verified))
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

    def _scale(self, rebuilt: float | None, elsewhere: bool) -> None:
        """The right figure said in thousands, or as a fraction: exactly a power of ten off."""
        if self.scaled:
            self.causes.append(Cause("presentation_error", self.target, derived="none"))
            return
        nothing = self.r.quality == "exact" and not self.causes
        figure = None if elsewhere else rebuilt if rebuilt is not None else self.verified if nothing else None
        if not figure or not self.answer or figure * self.answer < 0:
            return
        power = math.log10(abs(figure / self.answer))
        if round(power) and abs(power - round(power)) < 0.0005:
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
            if hit or not self.causes:
                self.causes.append(Cause("lost_context", self.target, hit[0].experiment if hit else "sql_forensics", derived="none"))
            return
        spoke = any(f["claim"] not in ("skipped", "could_not_check") for f in ctx.findings(agent="context_keeper"))
        if ctx.asked().turns_used > 1 and not spoke and any(c.sub in ("wrong_time_window", "wrong_filter") for c in self.causes):
            self.whole = False

    # -- asking again ------------------------------------------------------------------------------------
    def _again(self) -> list[Finding]:
        ctx, turn, cfg = self.ctx, self.ctx.turn, self.ctx.cfg
        if self.verified is None or controls.reruns_allowed(ctx.store, cfg) is not None:
            return []
        question, who = ctx.asked().question, cfg.get("identities.hunter", "test")
        by_name = {}

        def batch(suspect):
            if controls.reruns_allowed(ctx.store, cfg) is not None:
                return None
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
        suspects = self._suspects()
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
                mine.asset, mine.experiment, mine.derived, mine.confidence = got.named, "access_removed", "none", REPEATED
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
        ctx, r, cfg = self.ctx, self.r, self.ctx.cfg
        parts = {p.part: p.outcome for p in r.parts}
        unread = r.quality == "unreadable" or not r.route or not r.parts
        left = [c for c in ("window", "measure") if unread or parts.get(c, "cannot_tell") == "cannot_tell"]
        hits: list[Cause] = []
        if self.answer is not None and (cfg.sim or cfg.flag("genie_code_task") or cfg.flag("metric_view_verifier")):
            for kind, clause, sub, name in (("time_window", "window", "wrong_time_window", "window_match"), ("neighbor_metric", "measure", "wrong_metric_definition", "metric_match")):
                for v in [v for v in ctx.context().variants if v.kind == kind and clause in left][:4]:
                    if privacy.key(v.question) == ctx.case["pattern_key"]:
                        continue
                    self.experiments += 1
                    got = ctx.platform.verify(v.question, ctx.turn["time"])
                    self.cost += got.cost
                    hit = bool(util.same_number(got.value, self.answer, self.tol))
                    self.trail.append(trial(name, "supports" if hit else "refutes", sub, privacy.key(v.question), self.ev, value=got.value, compared_with=self.answer))
                    if hit:
                        hits.append(Cause(sub, self.target, name, "coincidence", "none", 0.65))
        if len(hits) == 1:
            self.causes += hits
            return
        if left == ["measure"] and not unread and r.open() == ["measure"] and ctx.context().has_definition_page and not hits:
            self.causes.append(Cause("wrong_metric_definition", self.target, "ontology_lookup", "elimination", "none", HALF))       # all the rest was read and is as certified
        elif left or r.open():
            self.unnamed.append("unclear")
