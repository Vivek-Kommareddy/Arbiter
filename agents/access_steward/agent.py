"""Access Steward: Could a policy have limited what the person saw?

Reads policy metadata only: row filters, column masks and dynamic views on the tables behind the answer. It can say that a
policy exists. It can never say that this person was filtered, because only a hash of the person is stored, and it says
nothing about anyone. "No policy" is said only when it is known which tables the statement read and every one could be
looked up. A table that could not is named as unknown, and so is one that nobody can name: a statement that does not parse, a
name put together when it ran, a function that may read tables of its own.
"""
from __future__ import annotations

import re

import sqlglot
from sqlglot import exp

from agents.base import Agent, Ctx
from board.findings import Finding
from core import certified, sqlshape
from core.platform import MECHANISMS

ASSETS_MAX = 8
UNNAMED = "other_value"         # stands for a table that cannot be named, or whose name may not be repeated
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
        read = _read(ctx.turn["sql"]) if ctx.turn.get("sql") and ctx.cfg.get("features.sql_parser", True) else [UNNAMED] if ctx.turn.get("sql") else []
        named = [str(a).replace("`", "") for a in [*(ctx.turn.get("cited_assets") or []), *read] if a and not str(a).startswith("agent:") and a != ctx.turn.get("agent")]
        full: dict[str, str] = {}
        for t in named:
            if certified.is_table(t):
                full.setdefault(t.lower(), t)
        short = {t.lower(): t for t in named if not certified.is_table(t) and not any(f.endswith("." + t.lower()) for f in full)}
        tables = list(full.values())
        unread = dict.fromkeys(t if _NAME.fullmatch(t) else UNNAMED for t in short.values())
        return tables[:ASSETS_MAX], [*unread, *tables[ASSETS_MAX:]]


def _read(sql: str) -> list[str]:
    """Every table a text of SQL reads, wherever it stands in it, and UNNAMED once when there may be more. This asks less than
    `core/sqlshape.py` does: not what a statement works out, only which names stand in it."""
    try:
        trees = [t for t in sqlglot.parse(sql, read="databricks") if t is not None and not isinstance(t, exp.Semicolon)] if len(sql) <= sqlshape.MAX_CHARS else []
    except Exception:           # it quotes the statement, so nothing of it is kept
        trees = []
    out, more = [], not trees
    for tree in trees:
        own = {c.alias.lower() for c in tree.find_all(exp.CTE)}
        more |= any(isinstance(n, exp.Command) for n in tree.walk())
        for t in tree.find_all(exp.Table):
            parts = [p.name for p in t.parts] if isinstance(t.this, exp.Identifier) else []
            if not parts or sqlshape._is_path(parts):
                more = True                     # IDENTIFIER(...), read_files(...), a file by its path
            elif len(parts) > 1 or parts[0].lower() not in own:
                out.append(".".join(parts))
        more |= any(isinstance(d.expression, exp.Anonymous) for d in tree.find_all(exp.Dot))        # main.hr.pay(1): a function somebody wrote can read a table
    return [*dict.fromkeys(out), *([UNNAMED] if more else [])]
