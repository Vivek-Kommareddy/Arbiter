"""Access Steward: Could a policy have limited what the person saw?

Reads policy metadata only: row filters, column masks and dynamic views on the tables behind the answer. It can say that a
policy exists. It can never say that this person was filtered, because only a hash of the person is stored, and it says
nothing about anyone. "No policy" is said only when every table could be read; one that could not is named as unknown.
"""
from __future__ import annotations

import re

from agents.base import Agent, Ctx
from board.findings import Finding
from core import certified, sqlshape
from core.platform import MECHANISMS

ASSETS_MAX = 8
_NAME = re.compile(r"[A-Za-z0-9_$\-]{1,80}(\.[A-Za-z0-9_$\-]{1,80}){0,1}")


class AccessSteward(Agent):
    name, version = "access_steward", "1"
    question = "Could a policy have limited what the person saw?"

    def run(self, ctx: Ctx) -> list[Finding]:
        ev = [{"table": "turns", "id": ctx.turn["turn_id"]}]
        tables, unread = self._tables(ctx)
        if not tables and not unread:
            return [Finding(self.name, "skipped", {"reason": "not_applicable"})]       # nothing names a table: there is no policy to look for
        seen = {v.asset: v for v in ctx.platform.visibility(tables)} if tables else {}
        found = [seen[t] for t in tables if t in seen and seen[t].known and seen[t].mechanism in MECHANISMS]
        dark = [t for t in tables if t not in seen or not seen[t].known] + unread
        out = [Finding(self.name, "visibility_scoped", {"asset": v.asset, "mechanism": v.mechanism,
                                                        "affects_measure": v.affects_measure if v.affects_measure in ("yes", "no") else "unknown"}, ev, 0.9) for v in found]
        if dark:
            out.append(Finding(self.name, "visibility_unknown", {"assets": dark}, ev, 0.9))
        return out or [Finding(self.name, "visibility_full", {"assets": tables}, ev, 0.9)]

    @staticmethod
    def _tables(ctx: Ctx) -> tuple[list[str], list[str]]:
        """(the tables the answer cites and those its SQL reads, each once, and names that lead to no one table). An agent is
        no table. A short name depends on where the statement ran, so it counts only as the end of a full name seen beside it."""
        read = sqlshape.read(ctx.turn.get("sql"), ctx.turn.get("time")).tables if ctx.turn.get("sql") and ctx.cfg.get("features.sql_parser", True) else []
        named = [str(a).replace("`", "") for a in [*(ctx.turn.get("cited_assets") or []), *read] if a and not str(a).startswith("agent:") and a != ctx.turn.get("agent")]
        full: dict[str, str] = {}
        for t in named:
            if certified.is_table(t):
                full.setdefault(t.lower(), t)
        short = {t.lower(): t for t in named if not certified.is_table(t) and not any(f.endswith("." + t.lower()) for f in full)}
        tables = list(full.values())
        return tables[:ASSETS_MAX], [t if _NAME.fullmatch(t) else "other_value" for t in short.values()] + tables[ASSETS_MAX:]
