"""One entry point for every scheduled job.

    python -m jobs.run intake | investigate | sentinel | ledger | librarian | auditor | benchmark | watch | retention | setup | gate | all
"""
from __future__ import annotations

import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from agents.auditor import agent as auditor  # noqa: E402
from agents.librarian import agent as librarian  # noqa: E402
from agents.sentinel import agent as sentinel  # noqa: E402
from board import grants  # noqa: E402
from core import benchmark, fixes, gate, ledger, living, pipeline  # noqa: E402
from core.config import Config, effective  # noqa: E402
from core.platform import get_platform  # noqa: E402
from core.store import open_store  # noqa: E402
from intake import pipeline as intake  # noqa: E402


def job(name: str, store, cfg) -> dict:
    eff = effective(cfg, store)
    platform = get_platform(eff, store)
    if name == "setup":
        store.ensure_schema()
        return {"tables": "ready", "installed": install_settings(store, cfg), "grants": grants.statements(eff)}
    if name == "gate":
        return gate.check(store, cfg)
    if name == "intake":
        return intake.run(store, cfg)
    if name in ("investigate", "worker"):       # several `worker` tasks may run side by side: the queue's leases keep them apart
        return pipeline.run(store, cfg, platform, limit=int(os.environ.get("ARBITER_WORK_LIMIT") or 200))
    if name == "benchmark":
        return {"harvest": benchmark.harvest(store, eff, platform), "reverify": benchmark.reverify(store, eff, platform)}
    if name == "sentinel":
        return sentinel.run(store, cfg, platform)
    if name == "ledger":
        return ledger.compute(store, eff, platform)
    if name == "watch":
        return {"watched": fixes.watch(store, eff, platform)}
    if name == "librarian":
        return librarian.run(store, cfg, platform)
    if name == "auditor":
        planted = auditor.plant(store, cfg, platform)
        if planted:
            pipeline.advance(store, cfg, platform, planted)
        return {"planted": planted, **auditor.run(store, cfg, platform)}
    if name == "health":
        from core import health
        return health.check(store, eff)
    if name == "evals":
        from core import evals
        return evals.nightly(store, eff)
    if name == "learning":
        from core import judge, learning
        out = learning.sweep(store, eff)
        if eff.flag("hosted_models"):
            out["judge"] = judge.calibrate(store, eff, platform)
        return out
    if name == "retention":
        return intake.retention(store, cfg)
    if name == "pulse":
        return living.pulse(store, cfg, platform)
    if name == "all":
        return {n: job(n, store, cfg) for n in ("intake", "benchmark", "investigate", "sentinel", "ledger", "watch", "librarian", "auditor", "learning", "evals", "health", "pulse")}
    raise SystemExit(f"unknown job {name!r}")


def install_settings(store, cfg) -> list[str]:
    """Keep what the installer gave (source tables, roles, model endpoints) where the app and every job read it.

    Values come from bundle variables as ARBITER_* names (see Config.load). A value an admin has since
    changed in the app is left alone: install never overwrites a later decision.
    """
    from core.log import set_setting, setting
    written = []
    for section in ("sources", "roles", "models"):
        given = cfg.get(section) or {}
        if section == "sources":
            given = {k: v for k, v in given.items() if (v or {}).get("location")}
        else:
            given = {k: v for k, v in given.items() if v}
        if not given:
            continue
        current = setting(store, section, None) or {}
        merged = {**given, **current} if section != "sources" else {**given, **{k: v for k, v in current.items() if (v or {}).get("location")}}
        if merged != current:
            set_setting(store, section, merged, "install")
            written.append(section)
    return written


def main() -> None:
    name = sys.argv[1] if len(sys.argv) > 1 else "all"
    for pair in sys.argv[2:]:       # a deployment target passes its few settings as KEY=VALUE
        key, _, value = pair.partition("=")
        if key.startswith(("ARBITER_", "DATABRICKS_WAREHOUSE_ID")) and value:
            os.environ[key] = value
    cfg = Config.load()
    store = open_store(cfg)
    if cfg.sim:
        store.ensure_schema()
    print(json.dumps(job(name, store, cfg), indent=2, default=str))


if __name__ == "__main__":
    main()
