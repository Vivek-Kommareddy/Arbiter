"""Forensic — what did the SQL actually do?

Reads the statement a Genie agent ran (from the trace) and compares its shape
with the certified route for the question: the table it read, the measure it
aggregated, the time window it filtered on, the agent that answered. It runs no
SQL and costs nothing, so it can name a cause even while reruns are switched off.
"""
from __future__ import annotations

from agents.base import Agent, Ctx
from board.findings import Finding
from core import sqlscan

SUB_CAUSE = {"source": "wrong_source", "measure": "wrong_metric_definition", "window": "wrong_time_window", "agent": "wrong_agent"}


class Forensic(Agent):
    name, version = "forensic", "1"
    question = "What did the SQL actually do?"

    def run(self, ctx: Ctx) -> list[Finding]:
        turn = ctx.turn
        ev = [{"table": "turns", "id": turn.get("turn_id", "")}]
        if ctx.failed_turn():
            return [Finding(self.name, "skipped", {"reason": "not_applicable"})]
        route = ctx.context()
        if not (route.source or route.measure or route.agent):
            return [Finding(self.name, "sql_unavailable", {"reason": "no_definition"}, ev, 0.9)]
        expected = {"source": route.source, "measure": route.measure, "window": route.window, "segment": route.segment}
        if route.agent and turn.get("agent") and turn["agent"] != route.agent:
            return [Finding(self.name, "sql_diff", {"kind": "agent", "expected": route.agent, "found": turn["agent"], "tables": [], "joins": 0}, ev, 0.88)]
        shape = sqlscan.scan(turn.get("sql"))
        if not shape["parsed"]:
            return [Finding(self.name, "sql_unavailable", {"reason": "no_sql" if not turn.get("sql") else "unparsed"}, ev, 0.9)]
        d = sqlscan.diff(shape, expected)
        if d["kind"] == "segment":      # a missing segment filter is noted but is not one of the eight causes
            d = {"kind": "none", "expected": "", "found": ""}
        return [Finding(self.name, "sql_diff", {**d, "tables": shape["tables"][:6], "joins": shape["joins"]}, ev, 0.88 if d["kind"] != "none" else 0.8)]
