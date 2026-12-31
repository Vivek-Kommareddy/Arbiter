"""Analyst — what has everyone else missed?

FRIDAY sends the Analyst in when the standard experiments leave the cause open.
It works in two halves that never mix:

1. **A hosted model proposes.** The model sees typed facts about the case (the
   SQL's shape, the findings so far, FRIDAY's belief) and returns up to four
   hypotheses, each with one probe from a closed list. It cannot name a new
   kind of cause or a new kind of probe.
2. **The platform tests.** Each probe is a fixed, read-only check: recompute a
   neighbouring window or metric through the independent checker, read the
   source's freshness and change history, look up the definition, or hand the
   question to the Genie Code task. A hypothesis counts only if its probe
   supports it.

Without a model, the hypotheses come from FRIDAY's belief instead, and the same
probes run. A cause first proposed here is posted below the review threshold on
purpose: a person always looks at it.
"""
from __future__ import annotations

from pathlib import Path

from agents.base import Agent, Ctx
from board.findings import Finding
from core import llm, privacy, reasoning, sqlscan, util

PROBES = {   # hypothesis → the probes that can test it
    "ai_wrong:wrong_time_window": ["compare_window"], "ai_wrong:wrong_metric_definition": ["compare_neighbor", "definition_lookup"],
    "ai_wrong:wrong_source": ["compare_neighbor", "recompute"], "ai_wrong:wrong_agent": ["recompute"],
    "ai_wrong:missing_knowledge": ["definition_lookup"], "ai_wrong:should_have_asked": ["definition_lookup"],
    "data_wrong": ["lineage_freshness", "recompute"], "belief_wrong": ["rating_review", "recompute"], "org_disagrees": ["definition_lookup", "rating_review"],
}
SCHEMA = {"hypotheses": [{"hypothesis": "enum:" + "|".join(PROBES), "probe": "enum:recompute|compare_window|compare_neighbor|lineage_freshness|definition_lookup|rating_review",
                          "rationale": "text:400"}]}
PROMPT = Path(__file__).with_name("prompt.md")


class Analyst(Agent):
    name, version = "analyst", "1"
    question = "What has everyone else missed?"

    def __init__(self):
        self.last_call: dict = {}

    def run(self, ctx: Ctx) -> list[Finding]:
        turn, cfg = ctx.turn, ctx.cfg
        ev = [{"table": "turns", "id": turn.get("turn_id", "")}]
        belief = reasoning.Belief().update(reasoning.observe(ctx.findings(), turn))
        ranked = [h for h, _ in belief.ranked() if h in PROBES]
        shape = sqlscan.scan(turn.get("sql"))
        facts = {"findings": [{"claim": f["claim"], **{k: v for k, v in (f["value"] or {}).items() if not isinstance(v, (list, dict))}} for f in ctx.findings()],
                 "sql": {k: shape[k] for k in ("tables", "measures", "aggregates", "window", "joins")} if shape["parsed"] else None,
                 "belief": [[h, round(p, 3)] for h, p in belief.ranked()[:5]], "status": turn.get("status"), "agent": turn.get("agent")}
        reply, info = llm.ask(ctx.store, cfg, ctx.platform, self.name, ctx.case["case_id"], "analyst", PROMPT.read_text(), facts, SCHEMA)
        self.last_call = info
        proposals = [(h["hypothesis"], h["probe"]) for h in (reply or {}).get("hypotheses", []) if h.get("probe") in PROBES.get(h.get("hypothesis"), [])][:4]
        model = info["model"] if proposals else "none"
        if not proposals:      # no model, or nothing usable came back: test what the belief ranks highest
            proposals = [(h, PROBES[h][0]) for h in ranked[:3]]
        out, cost, supported = [], info["cost"], None
        for rank, (hyp, probe) in enumerate(dict.fromkeys(proposals), 1):
            outcome, c = self._probe(ctx, hyp, probe)
            cost += c
            out.append(Finding(self.name, "deep_dive", {"hypothesis": hyp, "probe": probe, "outcome": outcome, "rank": rank, "model": model or "none"}, ev, 0.65, c))
            if outcome == "supports" and supported is None:
                supported = hyp
        if supported and supported.startswith("ai_wrong:") and not ctx.first("context_cause"):
            target = (turn.get("cited_assets") or [""])[0]
            out.append(Finding(self.name, "context_cause", {"sub_cause": supported.split(":", 1)[1], "asset": target, "experiment": "deep_dive"}, ev, 0.65))
        if out:
            out[0].cost = round(out[0].cost + info["cost"], 4)
        return out or [Finding(self.name, "skipped", {"reason": "not_applicable"})]

    def _probe(self, ctx: Ctx, hyp: str, probe: str) -> tuple[str, float]:
        """One fixed, read-only check. Returns (supports | refutes | inconclusive, cost)."""
        turn, cfg, platform = ctx.turn, ctx.cfg, ctx.platform
        context, tol = ctx.context(), cfg.threshold("judge_tolerance", 0.02)
        answer = ctx.answer_value()
        can_verify = cfg.sim or cfg.flag("genie_code_task") or cfg.flag("metric_view_verifier")
        if probe in ("compare_window", "compare_neighbor"):
            if answer is None or not can_verify:
                return "inconclusive", 0.0
            kind, cost = ("time_window" if probe == "compare_window" else "neighbor_metric"), 0.0
            for variant in [v for v in context.variants if v.kind == kind][:4]:
                if privacy.key(variant.question) == ctx.case["pattern_key"]:
                    continue
                v = platform.verify(variant.question, turn.get("time"))
                cost += v.cost
                if util.same_number(v.value, answer, tol):
                    return "supports", cost
            return "refutes", cost
        if probe == "recompute":
            if answer is None or not can_verify:
                return "inconclusive", 0.0
            v = platform.verify(ctx.asked().question, turn.get("time"), ctx.asked())
            same = util.same_number(v.value, answer, tol)
            if same is None:
                return "inconclusive", v.cost
            wrong_number = hyp in reasoning.WRONG_NUMBER
            return ("supports" if same != wrong_number else "refutes"), v.cost
        if probe == "lineage_freshness":
            seen = False
            for asset in (turn.get("cited_assets") or [])[:4]:
                h = platform.asset_health(asset, turn.get("time"))
                recent = h.changed_hours_before is not None and h.changed_hours_before <= cfg.threshold("changed_just_before_hours", 24)
                if h.fresh is False or h.quality_ok is False or recent:
                    return "supports", 0.0
                seen = seen or h.fresh is not None
            return ("refutes" if seen else "inconclusive"), 0.0
        if probe == "definition_lookup":
            if hyp == "ai_wrong:missing_knowledge":
                return ("inconclusive" if context.has_definition_page is None else "supports" if context.has_definition_page is False else "refutes"), 0.0
            if hyp == "org_disagrees":
                return ("supports" if (context.certified_definitions or 0) > 1 else "refutes"), 0.0
            if hyp == "ai_wrong:should_have_asked":
                return ("supports" if context.ambiguous and not ctx.signals.get("clarifying_question") else "refutes"), 0.0
            return ("supports" if context.has_definition_page and ctx.first("answer_incorrect") else "inconclusive"), 0.0
        if probe == "rating_review":
            split = ctx.first("rating_split") or {}
            if hyp == "org_disagrees":
                return ("supports" if split.get("follows_team_lines") else "refutes"), 0.0
            return ("supports" if ctx.first("answer_correct") and ctx.first("stated_expectation") else "inconclusive"), 0.0
        r = platform.investigate(ctx.asked().question, probe, turn.get("time"))
        return r.get("outcome", "inconclusive"), float(r.get("cost") or 0.0)
