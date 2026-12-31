"""Grants as code: one narrow identity per agent, as in the security table.

`statements(cfg)` returns the SQL the deploying account runs once. No agent
gets more than its row allows. Source tables are granted read-only.
"""
from __future__ import annotations

from board.schema import ANALYTICS, RESTRICTED, TABLES

# Restricted tables the app reads and writes, named one by one: a new one is a decision made here, never a side effect.
APP_RESTRICTED = ("activity_log", "benchmark", "deliberations", "eval_set", "findings", "recalls", "reruns", "spans", "staff_notes")


def statements(cfg) -> list[str]:
    cat, schemas, ids = cfg.get("catalog"), cfg.get("schemas"), cfg.get("identities") or {}
    r, a = f"`{cat}`.`{schemas[RESTRICTED]}`", f"`{cat}`.`{schemas[ANALYTICS]}`"
    q = lambda who: f"`{who}`"  # noqa: E731
    out = ["-- 1. Before the setup job: a catalog owner runs these two, so the setup job can create the schemas and tables.",
           f"GRANT USE CATALOG, CREATE SCHEMA ON CATALOG `{cat}` TO {q(ids.get('intake') or 'arbiter-intake')}",
           "-- 2. After the setup job has created the schemas, the rest.",
           f"CREATE SCHEMA IF NOT EXISTS {r}", f"CREATE SCHEMA IF NOT EXISTS {a}"]

    def use(who):
        return [f"GRANT USE CATALOG ON CATALOG `{cat}` TO {q(who)}", f"GRANT USE SCHEMA ON SCHEMA {r} TO {q(who)}", f"GRANT USE SCHEMA ON SCHEMA {a} TO {q(who)}"]

    intake, app, verifier = ids.get("intake"), ids.get("app"), ids.get("verifier")
    if intake:   # reads traces, annotations and audit logs; writes the board; cannot call Genie One
        out += use(intake) + [f"GRANT SELECT, MODIFY, CREATE TABLE ON SCHEMA {r} TO {q(intake)}", f"GRANT SELECT, MODIFY, CREATE TABLE ON SCHEMA {a} TO {q(intake)}"]
        for kind in ("traces", "annotations", "audit", "table_changes", "directory"):
            loc = (cfg.get(f"sources.{kind}.location") or "").strip()
            if loc:
                out.append(f"GRANT SELECT ON TABLE {loc} TO {q(intake)}")
    if app:
        # The app shows typed evidence to people who hold a role, so it reads those tables. It is never granted the
        # raw questions and answers (`turns`): a reviewer reads those with their own rights, and nobody else does.
        out.append(f"-- {app} is the app's own service principal. Databricks creates it with the app: take its id from the app's page.")
        out += use(app) + [f"GRANT SELECT, MODIFY ON SCHEMA {a} TO {q(app)}"]
        for t in APP_RESTRICTED:
            out.append(f"GRANT SELECT, MODIFY ON TABLE {r}.`{t}` TO {q(app)}")
    if verifier:  # read certified sources only: granted per source by the deploying account, never here
        out.append(f"-- {verifier}: grant SELECT on certified sources only. No MODIFY anywhere. No connectors.")
    seal = ids.get("seal")
    if seal:  # signs summaries of the log: it can add a seal and can never write the log it vouches for
        out += [f"-- {seal}: seals the log. Others hold MODIFY on the schema `seals` is in, so what makes a seal count is its signature, not its row.",
                *use(seal), f"GRANT SELECT ON TABLE {r}.`activity_log` TO {q(seal)}", f"GRANT SELECT, MODIFY ON TABLE {a}.`seals` TO {q(seal)}"]
    for t in cfg.get("identities.test") or []:
        out.append(f"-- {t['name']}: read-only test identity that must NOT hold access to {', '.join(t.get('lacks', []))}")
    for group in cfg.get("roles.reviewers") or []:   # named reviewers see restricted evidence
        out += [f"GRANT USE SCHEMA ON SCHEMA {r} TO {q(group)}", f"GRANT SELECT ON SCHEMA {r} TO {q(group)}"]
    fixed = ", ".join(f"`{t}`" for t, spec in sorted(TABLES.items()) if spec.get("append_only"))
    out.append(f"-- Append-only: {fixed} are created with delta.appendOnly = true ({len(TABLES)} tables in all).")
    return out
