"""Analyst — what has everyone else missed?

FRIDAY sends the Analyst in when the standard experiments leave the cause open.
It works in two halves that never mix:

1. **A hosted model proposes.** The model sees typed facts about the case (how
   far the SQL was read and which clauses are open, the findings so far, FRIDAY's
   belief) and returns up to four hypotheses, each with one probe from a closed
   list. It cannot name a new kind of cause or a new kind of probe, and it never
   sees a value that was written in the SQL.
2. **The platform tests.** Each probe is a fixed, read-only check: ask the
   certified source for the figure with one clause put right, compare the answer
   with a neighbouring window or metric, look up the definition. A hypothesis
   counts only if its probe supports it, and one that another agent has settled
   is not tested again: the same evidence must not count twice.

Where the checker had nothing to say, there is no wrong figure to explain, and
the other agents stay silent. Two things can be shown without it, by Arbiter's
own queries alone: a question that fits two metrics was answered with the figure
of one, and the other's is different; or nobody has written down what the metric
is, and the answer is the figure of another one. Those are tested first. The
first shows that Genie One should have asked. The second shows what was taken
and not that it was wrong: a second name for the same metric, which nobody has
written down either, looks the same. It is posted as a coincidence.

Without a model, the hypotheses come from FRIDAY's belief instead, and the same
probes run. A cause first proposed here is posted below the review threshold on
purpose: a person always looks at it. A question that had to be asked back, as
above, is posted as an experiment, and the live rules still leave it to a person, because nothing is
wrong by their word without a checked figure.
"""
from __future__ import annotations

from pathlib import Path

from agents.base import Agent, Ctx
from agents.repairer import figures
from board.findings import Finding
from board.schema import active_sub_causes
from core import llm, privacy, reasoning, util

BUDGET = 0.6
PROBES = {   # hypothesis → the probes that can test it
    "ai_wrong:wrong_time_window": ["compare_window", "recompute"], "ai_wrong:wrong_metric_definition": ["compare_neighbor", "recompute", "definition_lookup"],
    "ai_wrong:wrong_source": ["recompute", "compare_neighbor"], "ai_wrong:wrong_agent": ["recompute"], "ai_wrong:wrong_filter": ["recompute"],
    "ai_wrong:wrong_aggregation": ["recompute"], "ai_wrong:wrong_join_grain": ["recompute"], "ai_wrong:presentation_error": ["recompute"],
    "ai_wrong:missing_knowledge": ["definition_lookup"], "ai_wrong:should_have_asked": ["definition_lookup"],
    "data_wrong": ["lineage_freshness", "recompute"], "belief_wrong": ["rating_review", "recompute"], "org_disagrees": ["definition_lookup", "rating_review"],
}
CLAUSE = {"ai_wrong:wrong_time_window": "window", "ai_wrong:wrong_metric_definition": "measure", "ai_wrong:wrong_filter": "filter", "ai_wrong:wrong_aggregation": "aggregate",
          "ai_wrong:wrong_join_grain": "join", "ai_wrong:wrong_source": "source"}
RAN = {("window", "compare_window"): "window_match", ("measure", "compare_neighbor"): "metric_match"}       # a probe of ours, and the name the Diagnoser runs it under
BASIS = {"recompute": "experiment", "compare_window": "coincidence", "compare_neighbor": "coincidence", "definition_lookup": "elimination"}
SCHEMA = {"hypotheses": [{"hypothesis": "enum:" + "|".join(PROBES), "probe": "enum:recompute|compare_window|compare_neighbor|lineage_freshness|definition_lookup|rating_review",
                          "rationale": "text:400"}]}
PROMPT = Path(__file__).with_name("prompt.md")


class Analyst(Agent):
    name, version = "analyst", "2"
    question = "What has everyone else missed?"

    def __init__(self):
        self.last_call: dict = {}

    def run(self, ctx: Ctx) -> list[Finding]:
        ctx = figures.Board(ctx)
        turn, cfg = ctx.turn, ctx.cfg
        ev = [{"table": "turns", "id": turn.get("turn_id", "")}]
        belief = reasoning.Belief().update(reasoning.observe(ctx.findings(), turn))
        settled = self._settled(ctx)
        ranked = [h for h, _ in belief.ranked() if h in PROBES]
        r = figures.read(ctx)
        facts = {"findings": [{"claim": f["claim"], **{k: v for k, v in (f["value"] or {}).items() if not isinstance(v, (list, dict))}} for f in ctx.findings()],
                 "sql": {"read": r.quality, "tables": [figures.shown(r, t) or "other_value" for t in r.tables], "different": r.differ(), "open": r.open()} if r.value else None,
                 "belief": [[h, round(p, 3)] for h, p in belief.ranked()[:5]], "status": turn.get("status"), "agent": turn.get("agent")}
        reply, info = llm.ask(ctx.store, cfg, ctx.platform, self.name, ctx.case["case_id"], "analyst", PROMPT.read_text(), facts, SCHEMA)
        self.last_call = info
        proposals = [(h["hypothesis"], h["probe"]) for h in (reply or {}).get("hypotheses", []) if h.get("probe") in PROBES.get(h.get("hypothesis"), []) and (h["hypothesis"], h["probe"]) not in settled][:4]
        model = info["model"] if proposals else "none"
        if not proposals:      # no model, or nothing usable came back: test what the belief ranks highest
            proposals = [(h, p) for h in ranked for p in PROBES[h][:1] + PROBES[h][1:2] * ((h, PROBES[h][0]) in settled) if (h, p) not in settled][:3]
        bench = figures.Bench(ctx, r, BUDGET)
        if (shown := self._unchecked(ctx, ev)):
            shown[0].cost = round(shown[0].cost + info["cost"], 4)
            return shown + figures.gaps(ctx)
        out, supported = [], None
        for rank, (hyp, probe) in enumerate(dict.fromkeys(proposals), 1):
            before = bench.cost
            outcome, c = self._probe(ctx, hyp, probe, r, bench)
            out.append(Finding(self.name, "deep_dive", {"hypothesis": hyp, "probe": probe, "outcome": outcome, "rank": rank, "model": model or "none"}, ev, 0.65, round(c + bench.cost - before, 4)))
            if outcome == "supports" and supported is None:
                supported = hyp, probe
        if supported and self._nameable(ctx, supported[0]):
            target = (turn.get("cited_assets") or [""])[0]
            out.append(Finding(self.name, "context_cause", {"sub_cause": supported[0].split(":", 1)[1], "asset": target, "experiment": "deep_dive", "basis": BASIS[supported[1]], "derived_from": "none"}, ev, 0.6))
        if out:
            out[0].cost = round(out[0].cost + info["cost"], 4)
        return out + figures.gaps(ctx) or [Finding(self.name, "skipped", {"reason": "settled" if settled else "not_applicable"}, [], 1.0, info["cost"])]

    @staticmethod
    def _unchecked(ctx: Ctx, ev: list) -> list[Finding]:
        """No check, and the statement is another metric's own certified query in every part. Is the answer that metric's figure, and
        was there another one to give? By queries on certified tables, none of them the checker's. Where nobody defined the metric
        there is no second figure to hold the answer against, so the match is a coincidence: the two names may mean one thing."""
        said, context = ctx.answer_value(), ctx.context()
        if ctx.first("answer_incorrect") or ctx.first("answer_correct") or said is None or not (context.ambiguous and not ctx.signals.get("clarifying_question") or context.has_definition_page is False):
            return []
        route = ctx.platform.certified_route(ctx.asked().question, ctx.turn.get("time"))
        if route is not None and route.measure or (got := figures.taken(ctx, said, BUDGET)) is None:          # what was asked for has a certified measure of its own: the Diagnoser's case
            return []
        bench = got[0]
        sub, basis, sure = ("should_have_asked", "experiment", 0.85) if context.ambiguous else ("missing_knowledge", "coincidence", 0.6)
        if sub == "should_have_asked" and not figures.readings_differ(ctx, bench):
            return []
        return [Finding(Analyst.name, "deep_dive", {"hypothesis": "ai_wrong:" + sub, "probe": "recompute", "outcome": "supports", "rank": 1, "model": "none"}, ev, sure, bench.cost),
                Finding(Analyst.name, "context_cause", {"sub_cause": sub, "asset": bench.r.route.source, "experiment": "metric_match", "basis": basis, "derived_from": "none"}, ev, sure)]

    @staticmethod
    def _nameable(ctx: Ctx, hyp: str) -> bool:
        """A cause may be proposed where nobody has one, and nobody has seen something else that only lacks a name."""
        seen = {f["value"].get("observation") for f in ctx.findings("no_context_cause")}
        return hyp.startswith("ai_wrong:") and hyp.split(":", 1)[1] in active_sub_causes(ctx.store) and not ctx.first("context_cause") and not seen - {None, "none", "unclear_sql"} \
            and bool(ctx.first("answer_incorrect"))

    @staticmethod
    def _settled(ctx: Ctx) -> set[tuple[str, str]]:
        """What other agents have already tested, in the same way."""
        out, trials = set(), {f["value"].get("name") for f in ctx.findings("experiment") if f["agent"] == "diagnoser"}
        repaired = {f["value"].get("clause") for f in ctx.findings("minimal_repair")}
        for hyp, clause in CLAUSE.items():
            out |= {(hyp, probe) for (c, probe), name in RAN.items() if c == clause and name in trials} | ({(hyp, "recompute")} if clause in repaired else set())
        if "ontology_lookup" in trials:
            out |= {("ai_wrong:missing_knowledge", "definition_lookup"), ("ai_wrong:wrong_metric_definition", "definition_lookup")}
        if "ambiguity" in trials:
            out.add(("ai_wrong:should_have_asked", "definition_lookup"))
        if ctx.first("source_unhealthy") or (ctx.first("source_healthy") or {}).get("complete"):
            out |= {("data_wrong", p) for p in PROBES["data_wrong"]}
        if ctx.first("rating_split"):
            out.add(("org_disagrees", "rating_review"))
        return out

    def _probe(self, ctx: Ctx, hyp: str, probe: str, r, bench) -> tuple[str, float]:
        """One fixed, read-only check. Returns (supports | refutes | inconclusive, cost beside the recomputed figures)."""
        turn, cfg, platform = ctx.turn, ctx.cfg, ctx.platform
        context, tol = ctx.context(), cfg.threshold("judge_tolerance", 0.02)
        answer = (ctx.first("answer_incorrect") or ctx.first("answer_correct") or {}).get("answer_value")
        answer = ctx.answer_value() if answer is None else answer
        can_verify = cfg.sim or cfg.flag("genie_code_task") or cfg.flag("metric_view_verifier")
        parts = {p.part: p.outcome for p in reversed(r.parts)} if r.quality == "exact" else {}
        if hyp in ("ai_wrong:wrong_metric_definition", "ai_wrong:wrong_aggregation") and figures.kin(ctx, r) == "certified":
            return "refutes", 0.0              # another certified definition of the metric: the definitions disagree, and the assistant used one of them
        if probe in ("compare_window", "compare_neighbor"):
            clause = "window" if probe == "compare_window" else "measure"
            if parts.get(clause) == "same":
                return "refutes", 0.0          # the statement was read: a figure that matches another one's is chance
            if answer is None or not can_verify:
                return "inconclusive", 0.0
            kind, cost, hits, tried = ("time_window" if clause == "window" else "neighbor_metric"), 0.0, 0, 0
            for variant in [v for v in context.variants if v.kind == kind][:4]:
                if privacy.key(variant.question) == ctx.case["pattern_key"]:
                    continue
                v = platform.verify(variant.question, turn.get("time"))
                cost, tried = cost + v.cost, tried + (v.value is not None)
                hits += bool(util.same_number(v.value, answer, tol))
            return ("supports" if hits == 1 else "refutes" if tried and not hits else "inconclusive"), cost
        if probe == "recompute":
            return self._recompute(hyp, r, bench, answer, tol), 0.0
        if probe == "lineage_freshness":
            seen = False
            for asset in (r.tables or turn.get("cited_assets") or [])[:4]:
                h = platform.asset_health(asset, turn.get("time"))
                if h.fresh is False or h.quality_ok is False:
                    return "supports", 0.0
                seen = seen or h.fresh is not None
            return ("refutes" if seen else "inconclusive"), 0.0
        if probe == "definition_lookup":
            if hyp == "ai_wrong:missing_knowledge":
                return ("inconclusive" if context.has_definition_page is None else "supports" if context.has_definition_page is False and not r.certified.get("measure") else "refutes"), 0.0
            if hyp == "org_disagrees":
                return ("supports" if (context.certified_definitions or 0) > 1 else "refutes"), 0.0
            if hyp == "ai_wrong:should_have_asked":
                return ("supports" if context.ambiguous and not ctx.signals.get("clarifying_question") else "refutes"), 0.0
            return {"neighbour": "supports", "same": "refutes"}.get(figures.kin(ctx, r), "inconclusive"), 0.0
        if probe == "rating_review":
            split = ctx.first("rating_split") or {}
            if hyp == "org_disagrees":
                return ("supports" if split.get("follows_team_lines") else "refutes"), 0.0
            return ("supports" if ctx.first("answer_correct") and ctx.first("stated_expectation") else "inconclusive"), 0.0
        r = platform.investigate(ctx.asked().question, probe, turn.get("time"))
        return r.get("outcome", "inconclusive"), float(r.get("cost") or 0.0)

    @staticmethod
    def _recompute(hyp: str, r, bench, answer, tol) -> str:
        """The certified source, asked for the figure this hypothesis predicts."""
        target = bench.value(bench.mix()) if r.route else None
        if target is None or answer is None:
            return "inconclusive"
        if hyp == "belief_wrong":
            return "supports" if figures.same(target, answer, tol) else "refutes"
        if figures.same(target, answer, tol):
            return "refutes"                    # the answer is the certified figure: no clause of it is wrong
        if hyp == "ai_wrong:presentation_error":
            return "supports" if figures.scaled(target, answer) else "refutes"
        if hyp == "ai_wrong:wrong_agent":
            told = {p.part: p.outcome for p in r.parts}.get("agent")
            return {"same": "refutes", "different": "supports"}.get(told, "inconclusive")
        clause, changed = CLAUSE.get(hyp), r.changed()
        if clause == "source":
            whole = bench.value(bench.mix(changed)) if r.value else None      # the same statement, on the certified table
            return "inconclusive" if whole is None or not r.used.get("source") else "supports" if r.elsewhere() and not figures.same(whole, answer, tol) else "refutes"
        if clause is None or r.used.get(clause) is None:
            return "inconclusive"
        if clause not in changed:
            return "refutes"
        fixed = bench.value(bench.mix([c for c in changed if c != clause]))
        return "inconclusive" if fixed is None else "supports" if figures.same(fixed, target, tol) else "refutes"
