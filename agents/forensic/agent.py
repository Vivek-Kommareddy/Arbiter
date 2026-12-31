"""Forensic — what did the SQL actually do?

Reads the statement a Genie agent ran (from the trace) and compares its shape
with the certified route for the question: the table it read, the measure it
aggregated, the time window it filtered on, the agent that answered. It runs no
SQL and costs nothing, so it can name a cause even while reruns are switched off.
"""
from __future__ import annotations

import re

from agents.base import Agent, Ctx
from board.findings import Finding
from core import sqlscan

_ID_SAFE = re.compile(r"[^A-Za-z0-9_.:\-/ ]")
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
        shape = sqlscan.scan(turn.get("sql"))
        elsewhere = bool(route.agent and turn.get("agent") and turn["agent"] != route.agent)
        if elsewhere and not shape["parsed"]:
            return [Finding(self.name, "sql_diff", {"kind": "agent", "expected": route.agent, "found": turn["agent"], "tables": [], "joins": 0}, ev, 0.88)]
        if not shape["parsed"]:
            return [Finding(self.name, "sql_unavailable", {"reason": "no_sql" if not turn.get("sql") else "unparsed"}, ev, 0.9)]
        d = {"kind": "agent", "expected": route.agent, "found": turn["agent"]} if elsewhere else sqlscan.diff(shape, expected)
        if d["kind"] == "segment":      # a missing segment filter is noted but is not one of the eight causes
            d = {"kind": "none", "expected": "", "found": ""}
        word = lambda v: _ID_SAFE.sub("", str(v or ""))[:160]  # noqa: E731
        filters = shape.get("filters") or {}
        whole = {"expected_source": word(route.source), "found_source": word((shape["tables"] or [""])[0]),
                 "expected_measure": word(route.measure), "found_measure": word((shape["measures"] or [""])[0]),
                 "expected_window": word(route.window), "found_window": word(shape.get("window")),
                 "expected_segment": word(route.segment), "found_segment": word(next((v for v in filters.values() if route.segment and str(v).lower() == str(route.segment).lower()), "") or ("" if not route.segment else "missing")),
                 "expected_agent": word(route.agent), "found_agent": word(turn.get("agent")),
                 "aggregates": [word(a) for a in (shape.get("aggregates") or [])][:6], "filters": len(filters)}
        return [Finding(self.name, "sql_diff", {**d, "tables": shape["tables"][:6], "joins": shape["joins"], **whole}, ev, 0.88 if d["kind"] != "none" else 0.8)]
