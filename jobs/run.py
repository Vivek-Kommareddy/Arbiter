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
        return {"tables": "ready", "grants": grants.statements(eff)}
    if name == "gate":
        return gate.check(store, cfg)
    if name == "intake":
        return intake.run(store, cfg)
    if name == "investigate":
        return pipeline.run(store, cfg, platform)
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
    if name == "retention":
        return intake.retention(store, cfg)
    if name == "pulse":
        return living.pulse(store, cfg, platform)
    if name == "all":
        return {n: job(n, store, cfg) for n in ("intake", "benchmark", "investigate", "sentinel", "ledger", "watch", "librarian", "auditor", "pulse")}
    raise SystemExit(f"unknown job {name!r}")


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
