"""Verifier — is the answer right?

Recomputes the answer from certified sources without seeing the original SQL.
On Databricks the route is a Genie Code job task under a read-only service
principal, or a certified metric view.
"""
from __future__ import annotations

from agents.base import Agent, Ctx
from board.findings import Finding


class Verifier(Agent):
    name, version = "verifier", "1"
    question = "Is the answer right?"

    def run(self, ctx: Ctx) -> list[Finding]:
        ev = [{"table": "turns", "id": ctx.turn["turn_id"]}]
        if not ctx.cfg.sim and not (ctx.cfg.flag("genie_code_task") or ctx.cfg.flag("metric_view_verifier")):
            return [Finding(self.name, "answer_unverifiable", {"reason": "not_cleared"}, ev, 1.0)]
        answer = ctx.answer_value()
        if ctx.failed_turn() or answer is None:
            return [Finding(self.name, "answer_unverifiable", {"reason": "no_number"}, ev, 0.9)]
        asked = ctx.asked()
        v = ctx.platform.verify(asked.question, ctx.turn["time"], asked)   # what was asked only: never the original SQL
        if v.value is None:
            return [Finding(self.name, "answer_unverifiable", {"reason": v.reason or "route_failed"}, ev, 0.9, v.cost)]
        tol = ctx.cfg.threshold("judge_tolerance", 0.02)
        gap = abs(v.value - answer) / max(abs(v.value), abs(answer), 1e-9)
        return [Finding(self.name, "answer_correct" if gap <= tol else "answer_incorrect",
                        {"verified_value": v.value, "answer_value": answer, "route": v.route, "difference": round(gap, 4), "tolerance": tol}, ev, 0.9, v.cost)]
