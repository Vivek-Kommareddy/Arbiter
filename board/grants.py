"""Grants as code: one narrow identity per agent, as in the security table.

`statements(cfg)` returns the SQL the deploying account runs once. No agent
gets more than its row allows. Source tables are granted read-only.
"""
from __future__ import annotations

from board.schema import ANALYTICS, RESTRICTED, TABLES


def statements(cfg) -> list[str]:
    cat, schemas, ids = cfg.get("catalog"), cfg.get("schemas"), cfg.get("identities") or {}
    r, a = f"`{cat}`.`{schemas[RESTRICTED]}`", f"`{cat}`.`{schemas[ANALYTICS]}`"
    q = lambda who: f"`{who}`"  # noqa: E731
    out = [f"CREATE SCHEMA IF NOT EXISTS {r}", f"CREATE SCHEMA IF NOT EXISTS {a}"]

    def use(who):
        return [f"GRANT USE CATALOG ON CATALOG `{cat}` TO {q(who)}", f"GRANT USE SCHEMA ON SCHEMA {r} TO {q(who)}", f"GRANT USE SCHEMA ON SCHEMA {a} TO {q(who)}"]

    intake, app, verifier = ids.get("intake"), ids.get("app"), ids.get("verifier")
    if intake:   # reads traces, annotations and audit logs; writes the board; cannot call Genie One
        out += use(intake) + [f"GRANT SELECT, MODIFY ON SCHEMA {r} TO {q(intake)}", f"GRANT SELECT, MODIFY ON SCHEMA {a} TO {q(intake)}"]
        for kind in ("traces", "annotations", "audit", "table_changes", "directory"):
            loc = (cfg.get(f"sources.{kind}.location") or "").strip()
            if loc:
                out.append(f"GRANT SELECT ON TABLE {loc} TO {q(intake)}")
    if app:      # reads the board and records approvals; reads the restricted tier only with a reviewer's own rights
        out += use(app) + [f"GRANT SELECT, MODIFY ON SCHEMA {a} TO {q(app)}"]
        out += [f"GRANT MODIFY ON TABLE {r}.`activity_log` TO {q(app)}", f"GRANT SELECT ON TABLE {r}.`activity_log` TO {q(app)}"]
    if verifier:  # read certified sources only: granted per source by the deploying account, never here
        out.append(f"-- {verifier}: grant SELECT on certified sources only. No MODIFY anywhere. No connectors.")
    for t in cfg.get("identities.test") or []:
        out.append(f"-- {t['name']}: read-only test identity that must NOT hold access to {', '.join(t.get('lacks', []))}")
    for group in cfg.get("roles.reviewers") or []:   # named reviewers see restricted evidence
        out += [f"GRANT USE SCHEMA ON SCHEMA {r} TO {q(group)}", f"GRANT SELECT ON SCHEMA {r} TO {q(group)}"]
    out.append(f"-- Append-only: {r}.`activity_log` is created with delta.appendOnly = true ({len(TABLES)} tables in all).")
    return out
