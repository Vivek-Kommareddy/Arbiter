"""One entry point for every scheduled job.

    python -m jobs.run intake | investigate | sentinel | ledger | librarian | auditor | benchmark | watch | reconcile | retention | backup | setup | gate | all
    python -m jobs.run seal | verify_audit                     # under the identity that seals the activity log, and no other
    python -m jobs.run erasure                                 # removes the records of people whose erasure two admins approved
    python -m jobs.run accept_evidence                         # keeps the new reading of the stored turns that an admin asked for in the app
    python -m jobs.run restore                                 # lists the copies that can be put back and changes nothing
    python -m jobs.run restore ARBITER_BACKUP_ID=<id>          # by hand only: puts a copy back and stops Arbiter until an admin has checked

A job that fails logs one line with a reference, the kind of error and the code it went through, and exits with 1.
The text of an error is never printed: it can quote a question or a statement.
"""
from __future__ import annotations

import json
import logging
import os
import sys


def _here() -> str:
    """This file. A `spark_python_task` runs the text of a file in a notebook process, where `__file__` may not be set: then the code
    itself knows what it was compiled from, and the first argument is the path the task was started with."""
    named = [globals().get("__file__"), sys._getframe().f_code.co_filename, sys.argv[0] if sys.argv else None]
    return next((os.path.abspath(p) for p in named if p and os.path.isfile(p)), os.path.join(os.getcwd(), "jobs", "run.py"))


sys.path.insert(0, os.path.dirname(os.path.dirname(_here())))

from agents.auditor import agent as auditor  # noqa: E402
from agents.librarian import agent as librarian  # noqa: E402
from agents.sentinel import agent as sentinel  # noqa: E402
from board import grants  # noqa: E402
from board.schema import SCHEMA_VERSION  # noqa: E402
from core import benchmark, breaker, fixes, gate, ledger, living, obs, pipeline  # noqa: E402
from core.config import Config, effective  # noqa: E402
from core.platform import get_platform  # noqa: E402
from core.store import open_store  # noqa: E402
from intake import pipeline as intake  # noqa: E402


log = logging.getLogger("arbiter")


def load_secrets(name: str = "") -> list[str]:
    """Jobs get their secrets from a secret scope, by name, at start. Nothing secret is ever a job parameter.

    UNTESTED in a workspace (docs/untested.md U32). `ARBITER_SECRET_SCOPE` names the scope; each key in it whose
    name starts with `ARBITER_` becomes an environment variable for this process only."""
    scope = os.environ.get("ARBITER_SECRET_SCOPE", "")
    if not scope:
        return []
    import base64

    from databricks.sdk import WorkspaceClient  # type: ignore
    client, loaded = WorkspaceClient(), []
    # Only the names the configuration says hold a secret. A scope key can never steer the program (mode, catalog, clock).
    cfg = Config.load()
    allowed = {str(v).upper() for k, v in (cfg.get("endpoints") or {}).items() if k.endswith("_env") and v}
    allowed |= {str(cfg.get("privacy.hash_salt_env", "ARBITER_HASH_SALT")).upper()}
    allowed |= {str(v).upper() for v in (cfg.get("identities") or {}).values() if str(v).upper().startswith("ARBITER_SP_")}
    if name in ("seal", "verify_audit"):        # the sealing key reaches the two jobs that need it and no other
        allowed |= {"ARBITER_SEAL_KEY", "ARBITER_EXPLAIN_KEY"}
    for item in client.secrets.list_secrets(scope=scope):
        if (item.key.upper() in allowed or item.key.upper().startswith("ARBITER_SP_")) and not os.environ.get(item.key.upper()):
            os.environ[item.key.upper()] = base64.b64decode(client.secrets.get_secret(scope=scope, key=item.key).value).decode()
            loaded.append(item.key.upper())
    return loaded


def redaction_audit(store, cfg, sample: int = 2000) -> dict:
    """How much text that still looks like an identifier is left after redaction, on the newest stored turns.

    It counts and it names turn ids for a reviewer to open; it never prints the text. Run it on the first day of
    real data, and again after any change to `core/privacy.py` or `privacy.known_terms`."""
    from core import privacy
    rows = store.select("turns_redacted", columns=["turn_id", "question", "answer"], order="time desc", limit=sample)
    hits = [r["turn_id"] for r in rows if privacy.leftovers(r["question"]) or privacy.leftovers(r["answer"])]
    withheld = sum(1 for r in rows if privacy.WITHHELD in (r["question"], r["answer"]))
    share = round(len(hits) / len(rows), 4) if rows else None
    return {"turns_checked": len(rows), "with_something_left": len(hits), "share": share, "withheld_by_second_pass": withheld,
            "open_these_as_a_reviewer": hits[:25],
            "meaning": "capitalised words that are not ordinary words, or long digit runs, survived redaction. Many are harmless "
                       "(product or place names); a reviewer decides. Add harmless ones to privacy.known_terms."}


def failed(name: str, result: dict) -> str | None:
    """Why a job that ran to the end should still show red in the Jobs screen, so its failure notice goes out."""
    if name == "gate" and result.get("passed") is False:
        return "the compliance gate is not passed"
    refused = result if name == "accept_evidence" else result.get("accepted") if name == "evals" else None
    if isinstance(refused, dict) and refused.get("accepted") is None and refused.get("why") != NOBODY:
        return f"the new reading of the evidence was not accepted: {refused.get('why')}"
    if name == "evals" and result.get("passed") is False:
        return "the nightly evaluation did not pass: " + "; ".join(result.get("reasons") or [])
    if name == "health" and result.get("breached"):
        return "service targets missed: " + ", ".join(result["breached"])
    if name in ("worker", "investigate"):
        if result.get("failed_dead") or result.get("set_aside_by_reaper"):
            checks = result.get("checks_set_aside", 0)
            cases = result.get("failed_dead", 0) + result.get("set_aside_by_reaper", 0) > checks
            what = ["a case"] * cases + ["a check of a benchmark question"] * bool(checks)
            return f"{' and '.join(what)} {'were' if len(what) > 1 else 'was'} set aside after every retry failed"
        if result.get("store_away") or result.get("left_leased") or result.get("failed_unrecorded"):
            return "Arbiter's own tables could not be reached. Nothing is lost: the next run goes on from here"
        if result.get("trouble"):
            return "part of the run failed before the queue was worked (activity log, pipeline.run)"
    if name == "reconcile" and result.get("broken"):
        return "records that do not agree and could not be repaired: " + ", ".join(sorted(result["broken"]))
    if name == "restore" and "copies" in result:
        return "no backup_id was given, so nothing was changed. The copies that can be put back are listed above"
    if name == "verify_audit" and result.get("ok") is False and not result.get("settled"):      # settled: an admin wrote down how exactly these came about
        n = result.get("problem_count", len(result.get("problems") or [])) + len((result.get("decisions") or {}).get("problems") or [])
        return f"the activity log does not match its seals, or the approvals do not match the log ({n} problems)"
    if name == "verify_audit" and (result.get("decisions") or {}).get("why_not"):
        return "the approvals could not be compared with the log: the seal identity needs SELECT on `approvals` (board/grants.py)"
    if name == "intake" and result.get("skipped"):
        return f"intake did not read anything: {result['skipped']}"
    if name == "intake" and result.get("directory_error"):
        return "the directory table could not be read, so every team reads as unknown"
    return None


ACCEPT = "evals.accept_asked"       # a setting that `ask_for_evidence` writes for an admin: {"by": who, "reason": the note's id, "at": when}

NOBODY = "no admin has asked for it in the app"


def ask_for_evidence(store, by: str, note: str) -> None:
    """What the button of an admin leaves behind for the job (`accept_evidence`). `note` is the id of the written reason."""
    from core import util
    from core.log import set_setting
    set_setting(store, ACCEPT, {"by": by, "reason": note, "at": util.iso()}, by)


def accept_evidence(store, cfg, platform) -> dict:
    """Keep the agents' new reading of the stored turns as what later runs are compared with, when an admin asked for it.

    The reading runs over every labelled turn, which is too long for a click. So the click leaves who asked and why, and a job
    does the work. Without a request nothing is accepted: whoever may start a job is not by that an admin of Arbiter."""
    from core import evals, util
    from core.log import setting
    asked = setting(store, ACCEPT, None) or {}
    if not asked.get("by"):
        return {"accepted": None, "why": NOBODY}
    if (asked.get("at") or "") < util.ago(days=2):
        said = {"accepted": None, "why": "the request is older than two days: ask again after another look at the difference"}
    else:
        try:
            said = {"accepted": evals.accept_evidence(store, cfg, platform, asked["by"], asked["reason"])}
        except ValueError as exc:
            said = {"accepted": None, "why": str(exc)}
    store.update_setting(ACCEPT, lambda now: {} if (now or {}) == asked else now, "evals")       # one asked for meanwhile stays
    return said


def _seconds(cfg) -> float:
    """How long a worker may go on starting cases. The bundle sets it below the schedule, so runs do not skip each other."""
    return float(os.environ.get("ARBITER_RUN_SECONDS") or cfg.setting("queue.run_seconds"))


def job(name: str, store, cfg) -> dict:
    if name == "setup":     # before anything is read: a first install has no settings table, and an older one lacks the new columns
        added = store.ensure_schema()       # creates what is missing and adds new columns; never drops or rewrites
    if name in ("seal", "verify_audit"):        # their own identity: it reads the log and may not read the settings
        from core import seal
        return getattr(seal, name)(store, cfg)
    if name == "erasure":       # its own identity too: no platform, no budget, no model
        from core import erasure
        return erasure.run(store, cfg)
    eff = effective(cfg, store)
    platform = get_platform(eff, store)
    breaker.use(store, eff)
    if name == "setup":
        import migrations
        from core.log import set_setting
        migrated = migrations.run(store)        # before the version is raised: other jobs refuse to start until the rows are ready too
        set_setting(store, "schema.version", {"version": SCHEMA_VERSION, "columns_added": added}, "install")
        from core import learning
        return {"tables": "ready", "schema_version": SCHEMA_VERSION, "columns_added": added, "migrated": migrated, "memory_rebuilt": learning.upgrade(store, eff), "installed": install_settings(store, cfg), "grants": grants.statements(eff)}
    if name == "gate":
        return gate.check(store, cfg)
    if name == "intake":
        return intake.run(store, cfg)
    if name in ("investigate", "worker"):       # several `worker` tasks may run side by side: the queue's leases keep them apart
        return pipeline.run(store, cfg, platform, limit=int(os.environ.get("ARBITER_WORK_LIMIT") or 200), seconds=_seconds(eff))
    if name == "benchmark":
        return {"harvest": benchmark.harvest(store, eff, platform), "reverify": benchmark.reverify(store, eff, platform)}
    if name == "sentinel":
        return sentinel.run(store, cfg, platform)
    if name == "ledger":
        return ledger.compute(store, eff, platform)
    if name == "watch":
        return {"watched": fixes.watch(store, eff, platform)}
    if name == "reconcile":
        from core import reconcile
        return reconcile.run(store, cfg, platform)
    if name == "backup":
        from core import backup
        return backup.backup(store, eff)
    if name == "restore":
        from core import backup
        wanted = os.environ.get("ARBITER_BACKUP_ID", "").strip()
        if not wanted:
            return {"restored": None, "copies": [{k: b.get(k) for k in ("backup_id", "started", "schema_version")} | {"rows": sum(b["rows"].values())} for b in backup.listing(store)]}
        return backup.restore(store, cfg, wanted, by=os.environ.get("ARBITER_RESTORED_BY") or "recovery")
    if name == "librarian":
        return librarian.run(store, cfg, platform)
    if name == "auditor":
        planted = auditor.plant(store, cfg, platform)
        if planted:
            pipeline.carry_on(store, cfg, platform, planted)
        return {"planted": planted, **auditor.run(store, cfg, platform)}
    if name == "health":
        from core import health
        return health.check(store, eff)
    if name == "accept_evidence":
        return accept_evidence(store, eff, platform)
    if name == "evals":
        from core import evals
        took = accept_evidence(store, eff, platform)        # before the comparison: what an admin accepted is no regression tonight
        return {**evals.nightly(store, eff, platform), **({"accepted": took} if took.get("why") != NOBODY else {})}
    if name == "learning":
        from core import judge, learning
        out = learning.sweep(store, eff)
        if eff.flag("hosted_models"):
            out["judge"] = judge.calibrate(store, eff, platform)
        return out
    if name == "redaction_audit":
        return redaction_audit(store, eff)
    if name == "retention":
        return intake.retention(store, cfg)
    if name == "pulse":
        return living.pulse(store, cfg, platform)
    if name == "all":
        return {n: job(n, store, cfg) for n in ("intake", "benchmark", "investigate", "sentinel", "ledger", "watch", "librarian", "auditor", "learning", "evals", "reconcile", "health", "pulse")}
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
        # Roles follow the deploy: taking someone out of a bundle variable and deploying takes the role away.
        merged = dict(given) if section == "roles" else {**given, **current} if section != "sources" else {**given, **{k: v for k, v in current.items() if (v or {}).get("location")}}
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
    logging.basicConfig(level=os.environ.get("ARBITER_LOG_LEVEL", "INFO"), format="%(asctime)s %(levelname)s %(name)s %(message)s")
    cfg = Config.load()
    if not cfg.sim:
        log.info("secrets loaded from the scope: %s", ", ".join(load_secrets(name)) or "none")
    store = open_store(cfg)
    if cfg.sim:
        store.ensure_schema()
        import migrations
        migrations.run(store)
    elif name not in ("setup", "seal", "verify_audit"):
        try:
            have = (store.get("settings", "schema.version") or {}).get("value") or {}
        except Exception as exc:        # no tables yet (the very first deploy), or tables without the columns this code reads
            raise SystemExit(f"Arbiter's tables are not there yet, or are older than this code ({type(exc).__name__}): run the setup job first")
        if (have.get("version") or 0) < SCHEMA_VERSION:     # older code on a newer schema is fine: nothing is ever removed
            raise SystemExit(f"the tables are at schema version {have.get('version')} and this code needs {SCHEMA_VERSION}: run the setup job first")
    log.info("job %s starting", name)
    try:
        result = job(name, store, cfg)
    except Exception as exc:
        log.error("job %s failed: %s", name, obs.failure(exc))
        raise SystemExit(1) from None
    print(json.dumps(result, indent=2, default=str))
    why = failed(name, result) if not cfg.sim or os.environ.get("ARBITER_STRICT") else None
    if why:
        log.error("job %s finished but needs attention: %s", name, why)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
