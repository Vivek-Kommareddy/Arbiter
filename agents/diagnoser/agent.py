"""Diagnoser — if it is wrong, what caused it?

Proves a cause by experiment where it can: it reruns the question under test
identities that each lack one table or agent, and checks whether the answer
matches a different time window or a neighbouring metric. It also checks every
cited source for freshness, quality and a change just before the turn.
"""
from __future__ import annotations

import re

from agents.base import Agent, Ctx, rerun
from board.findings import Finding
from core import controls, privacy, util


_ID_SAFE = re.compile(r"[^A-Za-z0-9_.:\-/ ]")


class Diagnoser(Agent):
    name, version = "diagnoser", "1"
    question = "If it is wrong, what caused it?"

    def run(self, ctx: Ctx) -> list[Finding]:
        out: list[Finding] = []
        turn, cfg = ctx.turn, ctx.cfg
        ev = [{"table": "turns", "id": turn["turn_id"]}]
        context = ctx.context()

        # -- source health: every cited table --------------------------------------
        healthy, unhealthy = [], False
        for asset in turn.get("cited_assets") or []:
            h = ctx.platform.asset_health(asset, turn["time"])
            if not h.known or h.asset_type == "agent":
                continue
            if h.fresh is False:
                out.append(Finding(self.name, "source_unhealthy", {"asset": asset, "check": "freshness", "age_hours": h.age_hours}, ev, 0.9))
            elif h.quality_ok is False:
                out.append(Finding(self.name, "source_unhealthy", {"asset": asset, "check": "quality", "age_hours": h.age_hours}, ev, 0.85))
            elif h.changed_hours_before is not None and h.changed_hours_before <= cfg.threshold("changed_just_before_hours", 24):
                out.append(Finding(self.name, "source_unhealthy", {"asset": asset, "check": "changed_just_before", "age_hours": h.changed_hours_before}, ev, 0.8))
            else:
                healthy.append(asset)
                continue
            unhealthy = True
        if healthy and not unhealthy:
            out.append(Finding(self.name, "source_healthy", {"assets": healthy}, ev, 0.85))
        if (context.certified_definitions or 1) >= 2 and context.metric:
            out.append(Finding(self.name, "dual_definition", {"metric": context.metric, "definitions": context.certified_definitions}, ev, 0.9))

        # -- context cause: only when there is a failure to explain -------------------
        incorrect = ctx.first("answer_incorrect")
        if not incorrect and not ctx.failed_turn():
            return out
        health = [f for f in out if f.claim in ("source_unhealthy", "source_healthy")]
        if health:
            bad = next((f for f in health if f.claim == "source_unhealthy"), None)
            out.append(self._trial("source_health", "supports" if bad else "refutes", "data_wrong", (bad.value["asset"] if bad else (healthy or [""])[0]), ev,
                                   value=bad.value.get("age_hours") if bad else None))
        cause = self._cause(ctx, context, incorrect, ev, out)
        out.append(cause)
        return out

    def _trial(self, name, outcome, points_to, subject, ev, runs=None, passed=None, value=None, compared_with=None) -> Finding:
        """One experiment, written down whatever it showed. A reviewer reads the trail; the rules read only the cause."""
        return Finding(self.name, "experiment", {"name": name, "outcome": outcome, "points_to": points_to or "", "subject": _ID_SAFE.sub("", str(subject or ""))[:160],
                                                 "runs": runs, "passed": passed, "value": value, "compared_with": compared_with}, ev, 0.9)

    def _cause(self, ctx: Ctx, context, incorrect, ev, out) -> Finding:
        turn, cfg, experiments = ctx.turn, ctx.cfg, 0
        target = (turn.get("cited_assets") or [""])[0]
        if ctx.failed_turn():
            error = (turn.get("error") or "").lower()
            access = re.search(r"permission|denied|not authori[sz]ed|access|forbidden|privilege", error)
            asset = (re.search(r"\b([a-z_][\w]*\.[a-z_][\w]*\.[a-z_][\w]*)\b", error) or [None, ""])[1] if access else ""
            out.append(self._trial("status", "supports", "access_gap" if access else "tool_error", asset or target, ev))
            return Finding(self.name, "context_cause", {"sub_cause": "access_gap" if access else "tool_error", "asset": asset or target, "experiment": "status"}, ev, 0.9)
        if context.ambiguous and not ctx.signals.get("clarifying_question"):
            out.append(self._trial("ambiguity", "supports", "should_have_asked", context.metric or target, ev))
            return Finding(self.name, "context_cause", {"sub_cause": "should_have_asked", "asset": target, "experiment": "ambiguity"}, ev, 0.85)

        verified, answer, tol = incorrect["verified_value"], incorrect["answer_value"], cfg.threshold("judge_tolerance", 0.02)
        cost = 0.0
        # Experiment 1: remove access to one table or agent at a time.
        blocked = controls.reruns_allowed(ctx.store, cfg)
        suspects = list(turn.get("cited_assets") or []) + ([turn["agent"]] if turn.get("agent") else [])
        reproduced = True
        if blocked is None and suspects:
            base = rerun(ctx, turn["question"], verified, "diagnose", "original", phase="baseline")
            cost += base["cost"]
            votes = base["votes"]
            out.append(self._trial("baseline", "refutes" if base["judge"] == "pass" else "supports", "", cfg.get("identities.hunter", "test"), ev,
                                   runs=sum(votes.values()), passed=votes.get("pass", 0), compared_with=verified))
            if base["judge"] == "pass":
                # The failure does not reproduce under a service identity. No access experiment can be read.
                reproduced = False
                out.append(Finding(self.name, "identity_differs", {"identity": cfg.get("identities.hunter", "test")}, ev, 1.0))
        if blocked is None and suspects and reproduced:
            for identity in ctx.platform.test_identities(suspects):
                experiments += 1
                r = rerun(ctx, turn["question"], verified, "diagnose", "original", identity, phase="access_removed")
                cost += r["cost"]
                lacked_now = identity["lacks"][0]
                points = "wrong_agent" if lacked_now.startswith("agent:") or lacked_now == turn.get("agent") else "wrong_source"
                if r["judge"] != "pass":
                    out.append(self._trial("access_removed", "refutes", points, lacked_now, ev, runs=sum(r["votes"].values()), passed=r["votes"].get("pass", 0), compared_with=verified))
                if r["judge"] == "pass":
                    # Genie's answers vary from run to run. One passing set could be chance, and this finding names
                    # a cause, so it must repeat before it is posted.
                    again = rerun(ctx, turn["question"], verified, "diagnose", "original", identity, phase="access_removed_repeat")
                    cost += again["cost"]
                    both = {k: r["votes"].get(k, 0) + again["votes"].get(k, 0) for k in set(r["votes"]) | set(again["votes"])}
                    out.append(self._trial("access_removed", "supports" if again["judge"] == "pass" else "inconclusive", points, lacked_now, ev,
                                           runs=sum(both.values()), passed=both.get("pass", 0), compared_with=verified))
                    if again["judge"] != "pass":
                        continue
                    lacked = identity["lacks"][0]
                    sub = "wrong_agent" if lacked.startswith("agent:") or lacked == turn.get("agent") else "wrong_source"
                    return Finding(self.name, "context_cause", {"sub_cause": sub, "asset": lacked, "experiment": "access_removed"}, ev, 0.9, cost)
        # The SQL itself: Forensic has already read what the statement did. Free, and needs no rerun.
        seen = ctx.first("sql_diff") or {}
        sub = {"source": "wrong_source", "measure": "wrong_metric_definition", "window": "wrong_time_window", "agent": "wrong_agent"}.get(seen.get("kind"))
        if seen:
            out.append(self._trial("sql_forensics", "supports" if sub else "refutes", sub or "", seen.get("found") or target, ev))
        if sub:
            return Finding(self.name, "context_cause", {"sub_cause": sub, "asset": seen.get("found") or target, "experiment": "sql_forensics"}, ev, 0.88, cost)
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
                    out.append(self._trial(experiment, "supports" if hit else "refutes", sub, privacy.key(variant.question), ev, value=v.value, compared_with=answer))
                    if hit:
                        return Finding(self.name, "context_cause", {"sub_cause": sub, "asset": target, "experiment": experiment}, ev, 0.85, cost)
        # Experiment 4: does the ontology hold a definition at all?
        if context.has_definition_page is not None:
            out.append(self._trial("ontology_lookup", "supports", "missing_knowledge" if context.has_definition_page is False else "wrong_metric_definition", context.metric or target, ev))
        if context.has_definition_page is False:
            return Finding(self.name, "context_cause", {"sub_cause": "missing_knowledge", "asset": target, "experiment": "ontology_lookup"}, ev, 0.75, cost)
        if context.has_definition_page:
            return Finding(self.name, "context_cause", {"sub_cause": "wrong_metric_definition", "asset": target, "experiment": "ontology_lookup"}, ev, 0.6, cost)
        return Finding(self.name, "no_context_cause", {"experiments": experiments}, ev, 0.7, cost)
