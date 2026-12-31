"""Reconciler: does more than one certified definition answer this question?

Counts the certified definitions of the metric. Checking a figure against its own
parts and against each definition is not built yet; until then it posts none of those claims.
"""
from __future__ import annotations

from agents.base import Agent, Ctx
from board.findings import Finding


class Reconciler(Agent):
    name, version = "reconciler", "1"
    question = "Does the figure agree with its own parts and definitions?"

    def run(self, ctx: Ctx) -> list[Finding]:
        context = ctx.context()
        if (context.certified_definitions or 1) >= 2 and context.metric:
            return [Finding(self.name, "dual_definition", {"metric": context.metric, "definitions": context.certified_definitions},
                            [{"table": "turns", "id": ctx.turn["turn_id"]}], 0.9)]
        return [Finding(self.name, "skipped", {"reason": "not_applicable"})]       # one definition: nothing to compare
