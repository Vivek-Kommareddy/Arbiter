"""Diagnoser — if it is wrong, what caused it?

Proves a cause by experiment where it can: it reruns the question under test
identities that each lack one table or agent, and checks whether the answer
matches a different time window or a neighbouring metric. The state of the
tables is the Lineage agent's question, not this one's.
"""
from __future__ import annotations

import re

from agents.base import Agent, Ctx, rerun, trial
from board.findings import Finding
from core import controls, privacy, util



class Diagnoser(Agent):
    name, version = "diagnoser", "1"
    question = "If it is wrong, what caused it?"

    def run(self, ctx: Ctx) -> list[Finding]:
        out: list[Finding] = []
        ev = [{"table": "turns", "id": ctx.turn["turn_id"]}]
        # -- context cause: only when there is a failure to explain -------------------
        incorrect = ctx.first("answer_incorrect")
        if not incorrect and not ctx.failed_turn():
            return [Finding(self.name, "skipped", {"reason": "not_applicable"})]
        cause = self._cause(ctx, ctx.context(), incorrect, ev, out)
        out.append(cause)
        return out

    def _cause(self, ctx: Ctx, context, incorrect, ev, out) -> Finding:
        turn, cfg, experiments = ctx.turn, ctx.cfg, 0
        question = ctx.asked().question
        target = (turn.get("cited_assets") or [""])[0]
        if ctx.failed_turn():
            error = (turn.get("error") or "").lower()
            access = re.search(r"permission|denied|not authori[sz]ed|access|forbidden|privilege", error)
            asset = (re.search(r"\b([a-z_][\w]*\.[a-z_][\w]*\.[a-z_][\w]*)\b", error) or [None, ""])[1] if access else ""
            out.append(trial("status", "supports", "access_gap" if access else "tool_error", asset or target, ev))
            return Finding(self.name, "context_cause", {"sub_cause": "access_gap" if access else "tool_error", "asset": asset or target, "experiment": "status"}, ev, 0.9)
        if context.ambiguous and not ctx.signals.get("clarifying_question"):
            out.append(trial("ambiguity", "supports", "should_have_asked", context.metric or target, ev))
            return Finding(self.name, "context_cause", {"sub_cause": "should_have_asked", "asset": target, "experiment": "ambiguity"}, ev, 0.85)

        verified, answer, tol = incorrect["verified_value"], incorrect["answer_value"], cfg.threshold("judge_tolerance", 0.02)
        cost = 0.0
        # Experiment 1: remove access to one table or agent at a time.
        blocked = controls.reruns_allowed(ctx.store, cfg)
        suspects = list(turn.get("cited_assets") or []) + ([turn["agent"]] if turn.get("agent") else [])
        reproduced = True
        if blocked is None and suspects:
            base = rerun(ctx, question, verified, "diagnose", "original", phase="baseline")
            cost += base["cost"]
            votes = base["votes"]
            out.append(trial("baseline", "refutes" if base["judge"] == "pass" else "supports", "", cfg.get("identities.hunter", "test"), ev,
                                   runs=sum(votes.values()), passed=votes.get("pass", 0), compared_with=verified))
            if base["judge"] == "pass":
                # The failure does not reproduce under a service identity. No access experiment can be read.
                reproduced = False
                out.append(Finding(self.name, "identity_differs", {"identity": cfg.get("identities.hunter", "test")}, ev, 1.0))
        if blocked is None and suspects and reproduced:
            for identity in ctx.platform.test_identities(suspects):
                experiments += 1
                r = rerun(ctx, question, verified, "diagnose", "original", identity, phase="access_removed")
                cost += r["cost"]
                lacked_now = identity["lacks"][0]
                points = "wrong_agent" if lacked_now.startswith("agent:") or lacked_now == turn.get("agent") else "wrong_source"
                if r["judge"] != "pass":
                    out.append(trial("access_removed", "refutes", points, lacked_now, ev, runs=sum(r["votes"].values()), passed=r["votes"].get("pass", 0), compared_with=verified))
                if r["judge"] == "pass":
                    # Genie's answers vary from run to run. One passing set could be chance, and this finding names
                    # a cause, so it must repeat before it is posted.
                    again = rerun(ctx, question, verified, "diagnose", "original", identity, phase="access_removed_repeat")
                    cost += again["cost"]
                    both = {k: r["votes"].get(k, 0) + again["votes"].get(k, 0) for k in set(r["votes"]) | set(again["votes"])}
                    out.append(trial("access_removed", "supports" if again["judge"] == "pass" else "inconclusive", points, lacked_now, ev,
                                           runs=sum(both.values()), passed=both.get("pass", 0), compared_with=verified))
                    if again["judge"] != "pass":
                        continue
                    lacked = identity["lacks"][0]
                    sub = "wrong_agent" if lacked.startswith("agent:") or lacked == turn.get("agent") else "wrong_source"
                    return Finding(self.name, "context_cause", {"sub_cause": sub, "asset": lacked, "experiment": "access_removed"}, ev, 0.9, cost)
        # The SQL itself: Forensic has already read what the statement did. Free, and needs no rerun.
        seen = ctx.first("sql_diff") or {}
        sub = {"source": "wrong_source", "measure": "wrong_metric_definition", "window": "wrong_time_window", "agent": "wrong_agent"}.get(seen.get("kind"))
        at = seen.get("found") if seen.get("found") not in (None, "", "other_value") else target
        if seen:
            out.append(trial("sql_forensics", "supports" if sub else "refutes", sub or "", at, ev))
        if sub:
            return Finding(self.name, "context_cause", {"sub_cause": sub, "asset": at, "experiment": "sql_forensics"}, ev, 0.88, cost)
        # Experiments 2 and 3: does the answer match another window, or a neighbouring metric?
        if cfg.sim or cfg.flag("genie_code_task") or cfg.flag("metric_view_verifier"):
            for kind, sub, experiment in (("time_window", "wrong_time_window", "window_match"), ("neighbor_metric", "wrong_metric_definition", "metric_match")):
                for variant in [v for v in context.variants if v.kind == kind][:4]:
                    if kind == "time_window" and privacy.key(variant.question) == ctx.case["pattern_key"]:
                        continue
                    experiments += 1
                    v = ctx.platform.verify(variant.question, turn["time"])
                    cost += v.cost
                    hit = bool(util.same_number(v.value, answer, tol))
                    out.append(trial(experiment, "supports" if hit else "refutes", sub, privacy.key(variant.question), ev, value=v.value, compared_with=answer))
                    if hit:
                        return Finding(self.name, "context_cause", {"sub_cause": sub, "asset": target, "experiment": experiment}, ev, 0.85, cost)
        # Experiment 4: does the ontology hold a definition at all?
        if context.has_definition_page is not None:
            out.append(trial("ontology_lookup", "supports", "missing_knowledge" if context.has_definition_page is False else "wrong_metric_definition", context.metric or target, ev))
        if context.has_definition_page is False:
            return Finding(self.name, "context_cause", {"sub_cause": "missing_knowledge", "asset": target, "experiment": "ontology_lookup"}, ev, 0.75, cost)
        if context.has_definition_page:
            return Finding(self.name, "context_cause", {"sub_cause": "wrong_metric_definition", "asset": target, "experiment": "ontology_lookup"}, ev, 0.6, cost)
        return Finding(self.name, "no_context_cause", {"experiments": experiments}, ev, 0.7, cost)
