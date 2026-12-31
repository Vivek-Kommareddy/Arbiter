"""The Arbiter app: the approval desk and the other surfaces. A Databricks App."""
from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))

from fastapi import Depends, FastAPI, HTTPException, Request  # noqa: E402
from fastapi.responses import FileResponse, JSONResponse  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402
from pydantic import BaseModel  # noqa: E402

from app.backend import agents_view, views  # noqa: E402
from app.backend import enterprise  # noqa: E402  (incidents, the audit trail and search)
from app.backend import product  # noqa: E402  (names and lists the screens read)
from app.backend.auth import current_user, need  # noqa: E402
from core import approvals, controls, gate, living, pipeline, recalls, util  # noqa: E402
from core.config import Config, effective  # noqa: E402
from core.log import activity, set_setting, setting  # noqa: E402
from core.platform import get_platform  # noqa: E402
from core.store import StoreError, check_location, open_store  # noqa: E402
from intake.extract import mapped, suggest_mapping  # noqa: E402
from jobs.run import job as run_job  # noqa: E402

approvals.LEAVE_SENDING_TO_WORKERS = os.environ.get("ARBITER_MODE", "databricks") != "sim"
from rules import engine, precedents  # noqa: E402

app = FastAPI(title="Arbiter", docs_url=None, redoc_url=None)
app.include_router(product.router)
app.include_router(enterprise.router)       # before the interface's catch-all route at the end of this file
BASE = Config.load()
views.FLOOR = int(BASE.get("privacy.min_group_size", 5) or 5)
STORE = open_store(BASE)
app.state.cfg = lambda: effective(BASE, STORE)
SOURCE_KINDS = ("traces", "annotations", "audit", "table_changes", "directory")
REQUIRED = {"traces": ["trace_id", "time", "question", "answer"], "annotations": ["trace_id", "value"], "audit": ["time", "action"],
            "table_changes": ["asset", "time"], "directory": ["person", "team"]}


def cfg() -> Config:
    return effective(BASE, STORE)


def platform():
    return get_platform(cfg(), STORE)


@app.on_event("startup")
def startup() -> None:
    if BASE.sim:
        STORE.ensure_schema()
        if STORE.count("cases") == 0 and os.environ.get("ARBITER_NO_SEED") != "1":
            demo_seed()


def demo_seed() -> None:
    """Local demo on invented data.

    By default it plays a history (fixtures/history.py): an invented company's first weeks with Arbiter, in which
    an admin turned outbound on in the third week, so the demo shows fixes that were sent, watched and rolled
    back. Auto mode stays off. ARBITER_DEMO_DAYS=0 gives the small labelled set instead, exactly as shipped:
    reruns on, outbound and auto mode off.
    """
    days = int(os.environ.get("ARBITER_DEMO_DAYS") or 60)
    if days > 0:
        from fixtures import history
        import logging
        history.play(STORE, BASE, days=days, log=logging.getLogger("arbiter.demo").warning)
        _loadtest_record()
        return
    from fixtures.generate import seed
    seed(STORE, BASE)
    set_setting(STORE, "features", {"reruns": True, "hosted_models": True}, "demo")
    set_setting(STORE, "budget", {"rerun_spend_cap_per_day": 5000}, "demo")
    run_job("all", STORE, BASE)
    # Simulated people, so the learning pages have something real to show: four reviews confirmed, two second looks disagreed.
    from core import learning, pipeline
    platform = get_platform(cfg(), STORE)
    for c in [c for c in STORE.select("cases", {"state": "review"}, order="opened_at asc")][:4]:
        pipeline.review(STORE, cfg(), platform, c["case_id"], "sim-reviewer", "confirmed", "Simulated review on invented data: the evidence supports this verdict.")
    close = sorted((c for c in STORE.select("cases", {"state": "prove"}) if c["sub_cause"] == "missing_knowledge"), key=lambda c: c["confidence"] or 0)[:2]
    for c in close:
        pipeline.second_look(STORE, cfg(), c["case_id"], "sim-reviewer", False, "Simulated second look on invented data: the definition page exists under another name.", "ai_wrong", "wrong_metric_definition")
    learning.sweep(STORE, cfg())
    from core import evals
    evals.nightly(STORE, cfg())
    _loadtest_record()


def _loadtest_record() -> None:
    recorded = ROOT / "docs" / "loadtest-result.json"      # the last load test recorded in this repository, shown on System health
    if recorded.exists():
        import json
        set_setting(STORE, "loadtest.last", json.loads(recorded.read_text()), "demo")


@app.exception_handler(ValueError)
async def bad_request(_, exc: ValueError):
    return JSONResponse({"detail": str(exc)}, status_code=400)


@app.exception_handler(StoreError)
async def store_error(_, exc: StoreError):
    return JSONResponse({"detail": str(exc)}, status_code=400)


class Decision(BaseModel):
    decision: str
    reason: str


class Review(BaseModel):
    outcome: str
    reason: str
    verdict: str | None = None
    sub_cause: str | None = None


class SecondLook(BaseModel):
    agrees: bool
    reason: str
    verdict: str | None = None          # required when the person disagrees
    sub_cause: str | None = None


class Reason(BaseModel):
    reason: str = ""
    on: bool | None = None


class Mode(BaseModel):
    mode: str | None = None
    min_confidence: float | None = None
    unlocked: bool | None = None


class Source(BaseModel):
    kind: str
    location: str
    mapping: dict | None = None


class Flags(BaseModel):
    flags: dict


class GateUpdate(BaseModel):
    dependencies: dict | None = None
    other_checks: dict | None = None
    reviewed_by: str | None = None
    reviewed_on: str | None = None


class Ruling(BaseModel):
    decision: str
    reason: str


# ---- everyone ---------------------------------------------------------------------
STAFF = ("reviewer", "approver", "governance", "admin")      # a signed-in person with none of these sees only their own feedback


@app.get("/api/livez", include_in_schema=False)
def livez():
    """Liveness only: no data, no sign-in. Says the process is up and whether its store answers."""
    try:
        version = (STORE.get("settings", "schema.version") or {}).get("value") or {}
    except Exception as exc:
        raise HTTPException(503, type(exc).__name__)
    if not BASE.sim and not version:
        raise HTTPException(503, "no Arbiter tables in this catalog: run the setup job, and check the app points at the same catalog as the jobs")
    return {"ok": True}


@app.get("/api/me")
def me(user=Depends(current_user)):
    c = cfg()
    return {"email": user["email"], "name": user["name"], "roles": user["roles"], "sim": c.sim, "cloud": c.cloud, "region": c.get("deployment.region"),
            "environment": c.get("deployment.environment"), "sources_attached": bool((c.get("sources.traces.location") or "").strip()),
            "stopped": controls.stopped(STORE), "safe_mode": controls.safe_mode(STORE)}


@app.get("/api/overview")
def overview(user=Depends(current_user)):
    need(user, *STAFF)
    return views.overview(STORE, cfg(), platform())


@app.get("/api/cases")
def cases(state: str | None = None, cause: str | None = None, domain: str | None = None, q: str | None = None, planted: bool = False,
          page: int = 1, page_size: int = 50, user=Depends(current_user)):
    need(user, *STAFF)
    """One page of cases, filtered and searched in the store, never in the app: the list stays fast at any size."""
    where: dict = {"planted": planted}
    if state == "open":
        where["state"] = ("in", list(views.OPEN))
    elif state:
        where["state"] = state
    if cause:
        where["cause"] = cause
    if domain:
        where["domain"] = domain
    q = (q or "").strip().lower()
    if q.startswith("case_") or q.startswith("case-"):
        where["case_id"] = ("like", q + "%")
    elif q:
        where["search"] = ("like", "%" + q.replace("%", "").replace("_", " ") + "%")
    page, page_size = max(1, page), max(1, min(200, page_size))
    total = STORE.count("cases", where)
    rows = STORE.select("cases", where, order="priority desc, opened_at desc", limit=page_size, offset=(page - 1) * page_size)
    return {"cases": views.case_rows(STORE, rows), "total": total, "page": page, "page_size": page_size, "pages": max(1, -(-total // page_size)),
            "domains": sorted({c["domain"] for c in STORE.select("cases", columns=["domain"]) if c["domain"]})}


@app.get("/api/cases/{case_id}")
def case(case_id: str, request: Request, user=Depends(current_user)):
    need(user, *STAFF)
    if STORE.get("cases", case_id) is None:
        raise HTTPException(404, "No such case.")
    restricted = None
    try:
        if "reviewer" in user["roles"]:
            # The raw question and answer are read with the reviewer's own rights, not the app's.
            restricted = STORE.with_token(user["token"]) if user.get("token") and hasattr(STORE, "with_token") else STORE if BASE.sim else None
        out = views.case_detail(STORE, cfg(), case_id, restricted, True)
        if restricted is not None:
            activity(STORE, user["email"], "restricted.viewed", case_id, {})      # logged once the read has succeeded
        return out
    finally:
        if restricted is not None and restricted is not STORE and hasattr(restricted, "close"):
            restricted.close()


@app.get("/api/my-feedback")
def my_feedback(user=Depends(current_user)):
    return views.my_feedback(STORE, user["person_hash"])


@app.post("/api/recalls/{recall_id}/acknowledge")
def acknowledge(recall_id: str, user=Depends(current_user)):
    return recalls.acknowledge(STORE, recall_id, user["person_hash"])


@app.get("/api/known-issues/lookup")
def known_issue(q: str, user=Depends(current_user)):
    return living.known_issue(STORE, cfg(), q)


@app.get("/api/ledger")
def ledger_view(user=Depends(current_user)):
    need(user, *STAFF)
    return views.ledger_view(STORE, cfg(), platform())


@app.get("/api/regions")
def regions(user=Depends(current_user)):
    need(user, *STAFF)
    return {"regions": views.regions(STORE)}


@app.get("/api/recalls")
def recall_register(page: int = 1, page_size: int = 50, state: str | None = None, user=Depends(current_user)):
    need(user, *STAFF)
    return views.recall_register(STORE, max(1, page), max(1, min(200, page_size)), state)


@app.get("/api/beliefs")
def beliefs(user=Depends(current_user)):
    need(user, *STAFF)
    return views.beliefs(STORE, cfg())


@app.get("/api/contested")
def contested(user=Depends(current_user)):
    need(user, *STAFF)
    return views.contested(STORE, cfg())


@app.get("/api/inbox")
def inbox(user=Depends(current_user)):
    need(user, *STAFF)
    return views.inbox(STORE, cfg(), platform())


# ---- reviewers and approvers ------------------------------------------------------------
@app.post("/api/cases/{case_id}/review")
def review(case_id: str, body: Review, user=Depends(current_user)):
    need(user, "reviewer", "admin")
    state = pipeline.review(STORE, BASE, platform(), case_id, user["email"], body.outcome, body.reason, body.verdict, body.sub_cause)
    return {"state": state}


@app.post("/api/cases/{case_id}/second-look")
def second_look(case_id: str, body: SecondLook, user=Depends(current_user)):
    need(user, "reviewer", "admin")
    pipeline.second_look(STORE, BASE, case_id, user["email"], body.agrees, body.reason, body.verdict, body.sub_cause)
    STORE.update_setting("audit.queue", lambda queue: [c for c in queue or [] if c != case_id], user["email"])
    return {"ok": True}


@app.get("/api/desk")
def desk(user=Depends(current_user)):
    need(user, "approver", "admin", "reviewer", "governance")
    return views.desk(STORE, cfg())


@app.post("/api/fixes/{fix_id}/decide")
def decide(fix_id: str, body: Decision, user=Depends(current_user)):
    need(user, "approver", "admin")
    try:
        fix = approvals.decide(STORE, BASE, platform(), fix_id, user["email"], body.decision, body.reason)
    except approvals.ApprovalError as e:
        raise HTTPException(400, str(e))
    state = pipeline.carry_on(STORE, BASE, platform(), fix["case_id"])
    return {"fix": fix, "case_state": state}


@app.post("/api/fixes/{fix_id}/retry-handoff")
def retry_handoff(fix_id: str, user=Depends(current_user)):
    need(user, "approver", "admin")
    try:
        return approvals.retry_handoff(STORE, cfg(), platform(), fix_id, user["email"])
    except ValueError as e:
        raise HTTPException(409, str(e))


@app.post("/api/fixes/{fix_id}/rollback")
def rollback(fix_id: str, body: Reason, user=Depends(current_user)):
    need(user, "approver", "admin")
    if len(body.reason.strip()) < 10:
        raise HTTPException(400, "A written reason of at least 10 characters is required.")
    try:
        return approvals.rollback(STORE, BASE, platform(), fix_id, user["email"], body.reason)
    except approvals.ApprovalError as e:
        raise HTTPException(400, str(e))


@app.post("/api/contested/{case_id}/decide")
def rule_on_definition(case_id: str, body: Ruling, user=Depends(current_user)):
    """Data governance settles a contested definition. The decision binds later cases."""
    need(user, "governance", "admin")
    if len(body.decision.strip()) < 10 or len(body.reason.strip()) < 10:
        raise HTTPException(400, "A decision and a reason of at least 10 characters each are required.")
    c = STORE.get("cases", case_id)
    if not c or c["cause"] != "org_disagrees":
        raise HTTPException(404, "No contested definition under that case.")
    pid = precedents.record(STORE, c, {"verdict": "org_disagrees", "sub_cause": None}, body.decision.strip(), binding=True, actor=user["email"])
    activity(STORE, user["email"], "governance.decided", case_id, {"precedent": pid, "reason": body.reason.strip()})
    return {"precedent_id": pid}


# ---- operations -------------------------------------------------------------------
@app.get("/api/ops")
def ops(user=Depends(current_user)):
    need(user, "admin", "reviewer", "approver")
    return views.ops(STORE, cfg(), platform())


@app.post("/api/ops/stop")
def stop(body: Reason, user=Depends(current_user)):
    need(user, "admin")
    controls.set_stop(STORE, bool(body.on), user["email"], body.reason)
    if not body.on:
        approvals.release_held(STORE, BASE, platform())
    return {"stopped": controls.stopped(STORE)}


@app.post("/api/ops/jobs/{name}")
def run_one(name: str, user=Depends(current_user)):
    need(user, "admin")
    if name not in ("intake", "benchmark", "investigate", "sentinel", "ledger", "watch", "librarian", "auditor", "retention", "pulse", "all"):
        raise HTTPException(404, "No such job.")
    if not BASE.sim and name in ("intake", "investigate", "retention", "benchmark", "all"):
        # These read the restricted tier or run for minutes. They belong to the job identities, not to the app.
        raise HTTPException(409, "Run this job from the workspace's Jobs screen. The app's own identity is not allowed to do this work.")
    activity(STORE, user["email"], "job.started", name, {})
    return {"job": name, "result": run_job(name, STORE, BASE)}


@app.post("/api/ops/challenger")
def challenger(user=Depends(current_user)):
    need(user, "admin")
    path = ROOT / "rules" / "challenger.yaml"
    if not path.exists():
        raise HTTPException(404, "No challenger rule set (rules/challenger.yaml) is present.")
    return living.champion_challenger(STORE, engine.load_rules(path))


@app.post("/api/ops/alerts/seen")
def alerts_seen(user=Depends(current_user)):
    need(user, "admin")
    return {"ok": True, "marked": approvals.alerts_seen(STORE, user["email"])}


# ---- admin: approval modes -------------------------------------------------------------
@app.get("/api/approval-modes")
def approval_modes(user=Depends(current_user)):
    need(user, *STAFF)
    c = cfg()
    return {"master": c.flag("auto_mode"), "outbound": c.flag("outbound"), "reruns": c.flag("reruns"), "types": approvals.earned_autonomy(STORE, BASE),
            "can_edit": "admin" in user["roles"]}


@app.put("/api/approval-modes/{ftype}")
def set_mode(ftype: str, body: Mode, user=Depends(current_user)):
    need(user, "admin")
    try:
        return approvals.set_mode(STORE, BASE, ftype, user["email"], body.mode, body.min_confidence, body.unlocked)
    except approvals.ApprovalError as e:
        raise HTTPException(400, str(e))


@app.post("/api/approval-modes/{ftype}/rehearse-rollback")
def rehearse(ftype: str, user=Depends(current_user)):
    need(user, "admin")
    return {"type": ftype, "rollback_tested": approvals.rehearse_rollback(STORE, BASE, platform(), ftype, user["email"])}


# ---- admin: sources, flags, gate ----------------------------------------------------------
@app.get("/api/admin/sources")
def sources(user=Depends(current_user)):
    need(user, "admin")
    c = cfg()
    out = []
    for kind in SOURCE_KINDS:
        s = c.get(f"sources.{kind}") or {}
        default = BASE.get(f"sources.{kind}.mapping") or {}
        out.append({"kind": kind, "location": s.get("location") or "", "mapping": s.get("mapping") or default, "fields": list(default),
                    "required": REQUIRED[kind], "optional": kind in ("table_changes", "directory", "audit"),
                    "watermark": setting(STORE, f"intake.watermark.{kind}")})
    return {"sources": out}


@app.post("/api/admin/sources/inspect")
def inspect(body: Source, user=Depends(current_user)):
    """Read a table's columns (never its rows) and suggest how they map to Arbiter's fields."""
    need(user, "admin")
    if body.kind not in SOURCE_KINDS:
        raise HTTPException(400, "Unknown source kind.")
    check_location(body.location.strip())
    try:
        columns = STORE.describe_source(body.location.strip())
        rows = STORE.count_source(body.location.strip())
    except StoreError:
        raise
    except Exception as e:
        raise HTTPException(400, f"Could not read that table: {type(e).__name__}. Check the name and that the app's identity has SELECT on it.")
    default = BASE.get(f"sources.{body.kind}.mapping") or {}
    return {"columns": columns, "rows": rows, "suggested": suggest_mapping(columns, default), "required": REQUIRED[body.kind]}


@app.put("/api/admin/sources")
def attach(body: Source, user=Depends(current_user)):
    need(user, "admin")
    if body.kind not in SOURCE_KINDS:
        raise HTTPException(400, "Unknown source kind.")
    location = body.location.strip()
    mapping = {k: (v or "").strip() for k, v in (body.mapping or {}).items()}
    coverage = {}
    if location:
        check_location(location)
        names = {c["name"] for c in STORE.describe_source(location)}
        for field, path in mapping.items():
            if path and path.split(".")[0] not in names:
                raise HTTPException(400, f"Column {path.split('.')[0]!r} (for {field}) is not in {location}.")
        missing = [f for f in REQUIRED[body.kind] if not mapping.get(f)]
        if missing:
            raise HTTPException(400, "These fields need a column: " + ", ".join(missing))
        sample = [mapped(r, mapping) for r in STORE.read_source(location, limit=50)]
        coverage = {f: sum(1 for r in sample if r.get(f) not in (None, "", [])) for f in mapping if mapping[f]}
        coverage["_rows"] = len(sample)
    over = setting(STORE, "sources", {}) or {}
    over[body.kind] = {"location": location, "mapping": mapping}
    set_setting(STORE, "sources", over, user["email"])
    activity(STORE, user["email"], "source.attached" if location else "source.detached", body.kind, {"location": location})
    return {"kind": body.kind, "location": location, "coverage": coverage}


@app.get("/api/admin/features")
def features(user=Depends(current_user)):
    need(user, "admin")
    c = cfg()
    g = gate.check(STORE, BASE)
    status = {d["flag"]: d for d in g["dependencies"] if d["flag"]}
    return {"flags": [{"name": k, "on": bool(v), "gate": (status.get(k) or {}).get("status"), "cleared": (status.get(k) or {}).get("cleared"),
                       "fallback": (status.get(k) or {}).get("fallback")} for k, v in (c.get("features") or {}).items()], "sim": c.sim}


@app.put("/api/admin/features")
def set_features(body: Flags, user=Depends(current_user)):
    need(user, "admin")
    c = cfg()
    known = c.get("features") or {}
    g = {d["flag"]: d for d in gate.check(STORE, BASE)["dependencies"] if d["flag"]}
    for name, on in body.flags.items():
        if name not in known:
            raise HTTPException(400, f"Unknown flag {name}.")
        dep = g.get(name)
        if on and dep and dep["cleared"] is not True and not c.sim and gate.check(STORE, BASE)["handles_phi"]:
            raise HTTPException(400, f"{name} is not cleared on the compliance checklist for {c.cloud}. Clear it under Admin → Gate first.")
    over = setting(STORE, "features", {}) or {}
    over.update({k: bool(v) for k, v in body.flags.items()})
    set_setting(STORE, "features", over, user["email"])
    if body.flags.get("outbound"):
        approvals.release_held(STORE, BASE, platform())
        for c2 in STORE.select("cases", {"state": "prove"}):
            pipeline.carry_on(STORE, BASE, platform(), c2["case_id"])
    return features(user)


@app.get("/api/admin/gate")
def gate_view(user=Depends(current_user)):
    need(user, "admin", "reviewer", "approver", "governance")
    return gate.check(STORE, BASE)


@app.put("/api/admin/gate")
def gate_update(body: GateUpdate, user=Depends(current_user)):
    need(user, "admin")
    over = setting(STORE, "compliance", {}) or {}
    for part in ("dependencies", "other_checks"):
        if getattr(body, part):
            over.setdefault(part, {}).update(getattr(body, part))
    if body.reviewed_by is not None:
        over["reviewed_by"] = body.reviewed_by
    if body.reviewed_on is not None:
        over["reviewed_on"] = body.reviewed_on
    # `reviewed_by` names the compliance owner who did the review. Who recorded it here, and when, is not typed.
    over["recorded_by"], over["recorded_at"] = user["email"], util.iso()
    set_setting(STORE, "compliance", over, user["email"])
    activity(STORE, user["email"], "gate.changed", "", {"dependencies": body.dependencies, "other_checks": body.other_checks, "reviewed_by": body.reviewed_by})
    return gate.check(STORE, BASE)


# ---- the agent board, FRIDAY and learning ----------------------------------------------
@app.get("/api/board")
def agent_board(case_id: str | None = None, user=Depends(current_user)):
    need(user, "reviewer", "approver", "governance", "admin")
    return agents_view.board(STORE, case_id)


@app.get("/api/cases/{case_id}/investigation")
def case_investigation(case_id: str, user=Depends(current_user)):
    need(user, "reviewer", "approver", "governance", "admin")
    restricted = None
    if "reviewer" in user["roles"]:
        restricted = STORE.with_token(user["token"]) if user.get("token") and hasattr(STORE, "with_token") else STORE if BASE.sim else None
    try:
        out = agents_view.investigation(STORE, case_id, restricted)
        if restricted is not None:
            activity(STORE, user["email"], "restricted.viewed", case_id, {"what": "model notes"})
        return out
    finally:
        if restricted is not None and restricted is not STORE and hasattr(restricted, "close"):
            restricted.close()


@app.get("/api/friday")
def friday_console(user=Depends(current_user)):
    need(user, "reviewer", "approver", "governance", "admin")
    return agents_view.console(STORE, cfg())


@app.post("/api/friday/agents/{agent}/{action}")
def friday_agent(agent: str, action: str, body: Reason, user=Depends(current_user)):
    need(user, "admin")
    from agents.friday import agent as friday
    if action not in ("suspend", "reinstate"):
        raise HTTPException(404, "Not found.")
    (friday.suspend if action == "suspend" else friday.reinstate)(STORE, agent, user["email"], body.reason)
    return agents_view.console(STORE, cfg())


@app.get("/api/learning")
def learning_view(user=Depends(current_user)):
    need(user, "reviewer", "approver", "governance", "admin")
    return agents_view.learning(STORE, cfg())


@app.post("/api/learning/sweep")
def learning_sweep(user=Depends(current_user)):
    need(user, "admin")
    from core import learning
    return learning.sweep(STORE, cfg())


@app.post("/api/learning/proposals/{proposal_id}/decide")
def proposal_decide(proposal_id: str, body: Decision, user=Depends(current_user)):
    need(user, "admin")
    from core import learning
    if body.decision not in ("approved", "rejected"):
        raise HTTPException(400, "decision must be approved or rejected")
    learning.decide_proposal(STORE, cfg(), proposal_id, user["email"], body.decision == "approved", body.reason)
    return agents_view.learning(STORE, cfg())


@app.get("/api/health")
def system_health(hours: int = 24, user=Depends(current_user)):
    need(user, "admin", "governance", "approver", "reviewer")
    from core import health
    return health.snapshot(STORE, cfg(), max(1, min(72, hours)))


@app.post("/api/health/work/{work_id}/retry")
def retry_work(work_id: str, user=Depends(current_user)):
    need(user, "admin")
    from core import queue
    try:
        queue.retry(STORE, work_id, user["email"])
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    return {"ok": True}


@app.get("/api/quality")
def quality(user=Depends(current_user)):
    need(user, "admin", "governance", "approver", "reviewer")
    return agents_view.quality(STORE, cfg())


@app.post("/api/quality/run")
def quality_run(user=Depends(current_user)):
    need(user, "admin")
    from core import evals
    frozen = evals.freeze(STORE, cfg())
    result = evals.run(STORE, cfg(), "Run from the app", "current", by=user["email"])
    return {"set": frozen, "passed": result["passed"], "reasons": result["reasons"]}


class WhatIf(BaseModel):
    review_confidence: float


@app.post("/api/quality/what-if")
def quality_what_if(body: WhatIf, user=Depends(current_user)):
    """Score a different review threshold against the labelled set, without saving or changing anything."""
    need(user, "admin", "governance")
    from core import evals
    if not 0 < body.review_confidence <= 1:
        raise HTTPException(400, "The threshold must be between 0 and 1.")
    r = evals.run(STORE, cfg(), "What if", "what_if", threshold=body.review_confidence, by=user["email"], save=False)
    return {"candidate": r["candidate"], "metrics": {k: v for k, v in r["metrics"].items() if k != "wrong"}, "baseline": r["baseline"], "passed": r["passed"], "reasons": r["reasons"]}


@app.post("/api/sim/reset")
def sim_reset(user=Depends(current_user)):
    """Invented data only: rebuild the local demo."""
    if not BASE.sim:
        raise HTTPException(404, "Not available.")
    need(user, "admin")
    import sqlite3
    from board.schema import TABLES
    for t in TABLES:
        STORE._run(f"DROP TABLE IF EXISTS {t}", [])
    STORE.ensure_schema()
    demo_seed()
    return {"ok": True}


# ---- the interface --------------------------------------------------------------------
DIST = ROOT / "app" / "frontend" / "dist"
if not DIST.exists() and not BASE.sim:
    # Deployed without the interface: fail loudly at start instead of serving an API nobody can see.
    raise RuntimeError("app/frontend/dist is missing: run `npm ci && npm run build` in app/frontend before `databricks bundle deploy`")
if DIST.exists():
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")

    @app.get("/{path:path}")
    def spa(path: str):
        if path.startswith("api/"):
            raise HTTPException(404, "Not found.")
        f = DIST / path
        return FileResponse(f if path and f.is_file() and DIST in f.resolve().parents else DIST / "index.html")
