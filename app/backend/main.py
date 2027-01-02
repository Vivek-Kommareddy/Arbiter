"""The Arbiter app: the approval desk and the other surfaces. A Databricks App."""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
sys.path.insert(0, str(ROOT))

from fastapi import Depends, FastAPI, HTTPException, Request, Response  # noqa: E402
from fastapi.responses import FileResponse, JSONResponse  # noqa: E402
from fastapi.staticfiles import StaticFiles  # noqa: E402

from app.backend import agents_view, governance, records, views  # noqa: E402
from app.backend import enterprise  # noqa: E402  (incidents, the audit trail and search)
from app.backend import product  # noqa: E402  (names and lists the screens read)
from app.backend.auth import current_user, need  # noqa: E402
from app.backend.guard import Body, Guard, Name, Text  # noqa: E402
from core import approvals, controls, duties, erasure, gate, living, pipeline, privacy, recalls, seal, util  # noqa: E402
from core import review as review_work  # noqa: E402
from core.config import Config, effective  # noqa: E402
from core import log as activity_log  # noqa: E402
from core.log import activity, set_setting, setting  # noqa: E402
from core.platform import get_platform  # noqa: E402
from core.store import StoreError, check_location, open_store  # noqa: E402
from intake.extract import mapped, suggest_mapping  # noqa: E402
from jobs.run import job as run_job  # noqa: E402

approvals.LEAVE_SENDING_TO_WORKERS = os.environ.get("ARBITER_MODE", "databricks") != "sim"
from rules import engine  # noqa: E402

app = FastAPI(title="Arbiter", docs_url=None, redoc_url=None, openapi_url=None)
app.include_router(product.router)
app.include_router(enterprise.router)       # before the interface's catch-all route at the end of this file
BASE = Config.load()
views.FLOOR = int(BASE.nonzero("privacy.min_group_size"))
STORE = open_store(BASE)
app.state.cfg = lambda: effective(BASE, STORE)
app.add_middleware(Guard, store=lambda: STORE, floor=lambda: views.FLOOR, dist=ROOT / "app" / "frontend" / "dist")
PAGE_MAX = 10_000
RAW_READS_PER_DAY = 40       # different cases whose raw question one reviewer opens in a day before an alert is raised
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
        _housekeeping()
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
    close = sorted((c for c in STORE.select("cases", {"state": "prove"}) if c["sub_cause"] == "wrong_time_window"), key=lambda c: c["confidence"] or 0)[:2]
    for c in close:
        pipeline.second_look(STORE, cfg(), c["case_id"], "sim-second-reviewer", False, "Simulated second look on invented data: the period is right, the table is a stale copy.", "ai_wrong", "wrong_source")
    learning.sweep(STORE, cfg())
    from core import evals
    evals.nightly(STORE, cfg())
    _loadtest_record()
    _housekeeping()


def _housekeeping() -> None:
    """The jobs that run every hour beside the others: do the tables agree, and is the log sealed."""
    for name in ("reconcile", "seal"):
        run_job(name, STORE, BASE)


def _loadtest_record() -> None:
    recorded = ROOT / "docs" / "loadtest-result.json"      # the last load test recorded in this repository, shown on System health
    if recorded.exists():
        import json
        set_setting(STORE, "loadtest.last", json.loads(recorded.read_text()), "demo")


@app.exception_handler(ValueError)
async def bad_request(_, exc: ValueError):
    """403: this person may not, because of what they did before. 409: somebody else was first, or it has changed. 400: the rest."""
    return JSONResponse({"detail": str(exc)}, status_code=403 if isinstance(exc, duties.NotAllowed) else 409 if isinstance(exc, (duties.Moved, erasure.Held)) else 400)


@app.exception_handler(StoreError)
async def store_error(_, exc: StoreError):
    return JSONResponse({"detail": str(exc)}, status_code=400)


class Decision(Body):
    decision: Name
    reason: Text
    digest: Name | None = None              # of the text the person read; needed to approve
    sent_back: Name | None = None           # why, from approvals.SENT_BACK, when the decision is `sent_back`
    opened: list[Name] | None = None        # what the person opened before deciding


class Choice(Body):
    decision: Name
    reason: Text


class Review(Body):
    outcome: Name
    reason: Text
    verdict: Name | None = None
    sub_cause: Name | None = None


class SecondLook(Body):
    agrees: bool
    reason: Text
    verdict: Name | None = None          # required when the person disagrees
    sub_cause: Name | None = None


class Reason(Body):
    reason: Text = ""


class Explained(Reason):
    check_id: Name = ""


class Stop(Body):
    on: bool
    reason: Text = ""


class AtTarget(Body):
    found: bool
    reason: Text


class Mode(Body):
    mode: Name | None = None
    min_confidence: float | None = None
    unlocked: bool | None = None
    reason: Text = ""


class Source(Body):
    kind: Name
    location: Name
    mapping: dict[Name, Name | None] | None = None
    reason: Text = ""                       # needed when a second admin has to agree


class Flags(Body):
    flags: dict[Name, bool]
    reason: Text = ""


class GateUpdate(Body):
    dependencies: dict[Name, bool | None] | None = None
    other_checks: dict[Name, bool] | None = None
    reviewed_by: Name | None = None
    reviewed_on: Name | None = None
    reason: Text = ""


class Ruling(Body):
    decision: Text
    reason: Text
    expires_at: Name | None = None


class Hold(Body):
    on: bool
    reason: Text
    person: Name | None = None              # their address, or the hash Arbiter keeps; left out, the hold covers everyone
    confirm_none: bool = False              # the person knows that nothing is on record for this address, and means it


class Erase(Body):
    person: Name
    reason: Text
    confirm_none: bool = False


def _requested(out: dict, response: Response) -> dict:
    """What became of a change, as every route that can need a second admin says it: 202 while part of it waits."""
    if out["state"] == duties.WAITING:
        response.status_code = 202
    return {k: out[k] for k in ("state", "request_id", "applied", "waiting", "why", "result") if k in out}


def _follow(action: str, change: dict) -> None:
    """What comes after a change that lets fixes leave: the ones that waited are sent, and their cases move on."""
    if action == "stop_release" or (action == "features" and (change.get("flags") or {}).get("outbound") is True):
        approvals.release_held(STORE, BASE, platform())
        for c in STORE.select("cases", {"state": "prove"}):
            pipeline.carry_on(STORE, BASE, platform(), c["case_id"])


# ---- everyone ---------------------------------------------------------------------
STAFF = ("reviewer", "approver", "governance", "admin")      # a signed-in person with none of these sees only their own feedback


@app.get("/api/livez", include_in_schema=False)
def livez():
    """Liveness only: no data, no sign-in. Says the process is up and whether its store answers. While every connection is at
    work the process is alive and busy: it does not stand in the queue to say so, or the platform would restart it then."""
    if STORE.busy:
        return {"ok": True}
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
    out = views.overview(_seen(user), cfg(), platform())
    # What ships is one thing, and what somebody has switched on here is another: the page says both.
    return {**out, "demand": _at_least(out["demand"]), "controls": {**out["controls"], "shipped": {f: BASE.flag(f) for f in ("reruns", "outbound", "auto_mode")}, "demo": BASE.sim}}


def _at_least(demand: list[dict]) -> list[dict]:
    """How many people asked about an area is given as "at least five": the exact number moves with one person."""
    return [{**d, "people": min(d["people"], views.FLOOR)} for d in demand]


def _seen(user: dict):
    """The store to read from for this person. Every screen that lists, counts, filters or sorts reads here: a total that
    moves when one case closes, or a row that is there or not, would say what its verdict was."""
    return privacy.gate_for(STORE, user, views.FLOOR).view()


def _page(page: int, page_size: int) -> tuple[int, int]:
    return max(1, min(PAGE_MAX, page)), max(1, min(200, page_size))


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
    page, page_size = _page(page, page_size)
    gate = privacy.gate_for(STORE, user, views.FLOOR)
    seen, hidden = gate.view(), gate.closed_cases(where)
    if hidden:          # finding a case by a verdict this person may not see would be seeing it, and so would its place in the order: these stand last
        end = page * page_size
        found = STORE.select("cases", where, columns=["case_id"], order="priority desc, opened_at desc", limit=end + len(hidden))
        last = sorted((c["case_id"] for c in seen.select("cases", {**where, "case_id": ("in", sorted(hidden))}, columns=["case_id"])), key=lambda i: (hidden[i]["opened_at"] or "", i), reverse=True)
        open_to_all = STORE.count("cases", where) - len(hidden)
        found = [c["case_id"] for c in found if c["case_id"] not in hidden][:min(end, open_to_all)]
        total, some = open_to_all + len(last), (found + last[:max(0, end - open_to_all)])[end - page_size:end]
        rows = sorted(seen.select("cases", {"case_id": ("in", some)}), key=lambda c: some.index(c["case_id"]))
    else:
        total = STORE.count("cases", where)
        rows = STORE.select("cases", where, order="priority desc, opened_at desc", limit=page_size, offset=(page - 1) * page_size)
    return {"cases": views.case_rows(seen, rows), "total": total, "page": page, "page_size": page_size, "pages": max(1, -(-total // page_size)),
            "domains": sorted(c["domain"] for c in STORE.group("cases", ["domain"]) if c["domain"])}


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
        out = views.case_detail(_seen(user), cfg(), case_id, restricted, True)
        if out["restricted"] is not None:
            _raw_read(user, case_id)      # logged once the read has succeeded
        for f in out["fixes"]:
            f["digest"] = approvals.digest(f)       # of the text in this very answer, whatever the column says
        out["timeline"] = activity_log.visible(STORE, user, out["timeline"])
        may, note = (False, None) if out["case"].get("withheld") or not {"reviewer", "admin"} & set(user["roles"]) else review_work.standing(STORE, cfg(), STORE.get("cases", case_id), user["email"])
        out["case"] |= {"may_review": may, "review_note": note}
        return out
    finally:
        if restricted is not None and restricted is not STORE and hasattr(restricted, "close"):
            restricted.close()


def _raw_read(user: dict, case_id: str) -> None:
    """Log that a person read a raw question, and raise one alert when they read far more in a day than the work asks for."""
    activity(STORE, user["email"], "restricted.viewed", case_id, {})
    since = util.iso()[:10] + "T00:00:00.000Z"
    today = {a["subject"] for a in STORE.select("activity_log", {"actor": user["email"], "action": "restricted.viewed", "time": (">=", since)}, columns=["subject"])}
    if len(today) > RAW_READS_PER_DAY and not STORE.count("alerts", {"kind": "restricted_read_volume", "subject": user["email"], "time": (">=", since)}):
        approvals.alert(STORE, "restricted_read_volume", f"One person opened the raw questions of more than {RAW_READS_PER_DAY} cases today. The audit trail lists them under restricted.viewed.", user["email"])


@app.get("/api/my-feedback")
def my_feedback(user=Depends(current_user)):
    return views.my_feedback(STORE, user["person_hash"])


@app.post("/api/recalls/{recall_id}/acknowledge")
def acknowledge(recall_id: str, user=Depends(current_user)):
    return recalls.acknowledge(STORE, recall_id, user["person_hash"])


@app.get("/api/known-issues/lookup")
def known_issue(q: str, user=Depends(current_user)):
    # "No known issue" about a case that was settled would say, by elimination, that the asker was mistaken: a small group's case is not looked at.
    return living.known_issue(privacy.gate_for(STORE, user, views.FLOOR).without("cases"), cfg(), q[:2000])


@app.get("/api/ledger")
def ledger_view(user=Depends(current_user)):
    need(user, *STAFF)
    out = views.ledger_view(_seen(user), cfg(), platform())
    return {**out, "demand": _at_least(out["demand"])}


@app.get("/api/regions")
def regions(user=Depends(current_user)):
    need(user, *STAFF)
    return {"regions": views.regions(_seen(user))}


@app.get("/api/recalls")
def recall_register(page: int = 1, page_size: int = 50, state: str | None = None, user=Depends(current_user)):
    need(user, *STAFF)
    return views.recall_register(_seen(user), *_page(page, page_size), state)


@app.get("/api/beliefs")
def beliefs(user=Depends(current_user)):
    need(user, *STAFF)
    out = views.beliefs(_seen(user), cfg())
    step = max(1, views.FLOOR)
    for cell in out["cells"]:
        # Rounded down to the floor: an exact count that moves by one when one case closes says whose case it was.
        cell.update({k: cell[k] - cell[k] % step for k in ("count", "confirmed", "people")})
    out["hidden_small_groups"] = None       # how many are hidden is itself a count of a small group
    out["rounded_down_to"] = step
    return out


@app.get("/api/contested")
def contested(user=Depends(current_user)):
    need(user, *STAFF)
    out = views.contested(_seen(user), cfg())
    by_case = governance.raters_of(STORE, [i["case_id"] for i in out["items"]])
    for item in out["items"]:
        raters = by_case[item["case_id"]]
        for side, thumb in (("teams_accept", "up"), ("teams_reject", "down")):      # five people of a team must have said it, not five be in the team
            item[side] = [t for t in item[side] if len(raters.get((t, thumb), ())) >= views.FLOOR]
    return out


@app.get("/api/inbox")
def inbox(user=Depends(current_user)):
    need(user, *STAFF)
    out = views.inbox(_seen(user), cfg(), platform())
    closed = privacy.gate_for(STORE, user, views.FLOOR).closed_cases().values()
    unranked = {c["owner"] or c["domain"] or "unassigned" for c in closed}
    (out["digest"] or {}).pop("patterns", None)                 # one more or less would tell a verdict
    if closed and out["digest"]:
        out["digest"]["awaiting_approval"] = None               # so would the number of drafts, and an order by how many cases are open
        out["digest"]["owners"].sort(key=lambda d: d["owner"])
    for d in (out["digest"] or {}).get("owners") or []:         # ranked by what the verdict weighs: to be in it, or not, would tell the verdict
        if d["owner"] in unranked:
            d.update(top=[], **{k: None for k in ("open", "closed") if k in d})
    return out


# ---- reviewers and approvers ------------------------------------------------------------
@app.post("/api/cases/{case_id}/review")
def review(case_id: str, body: Review, user=Depends(current_user)):
    need(user, "reviewer", "admin")
    state = pipeline.review(STORE, BASE, platform(), case_id, user["email"], body.outcome, body.reason, body.verdict, body.sub_cause)
    return {"state": state}


@app.post("/api/cases/{case_id}/second-look")
def second_look(case_id: str, body: SecondLook, user=Depends(current_user)):
    need(user, "reviewer", "admin")
    if STORE.get("cases", case_id) is None:
        raise HTTPException(404, "No such case.")
    if not review_work.sampled(STORE, case_id):
        raise HTTPException(409, "This case was not drawn for a second look, or somebody has already taken it. The Auditor draws the cases, so nobody picks which verdicts are checked.")
    pipeline.second_look(STORE, BASE, case_id, user["email"], body.agrees, body.reason, body.verdict, body.sub_cause)
    STORE.update_setting("audit.queue", lambda queue: [c for c in queue or [] if c != case_id], user["email"])
    return {"ok": True}


@app.get("/api/desk")
def desk(user=Depends(current_user)):
    need(user, "approver", "admin", "reviewer", "governance")
    store = _seen(user)         # the drafts of a small group's case are not here: how many it has, and which stage they reached, tell the verdict
    out = {**views.desk(store, cfg()), "some_withheld": store is not STORE}
    for f in out["waiting"] + out["held"] + out["decided"]:
        f["digest"] = approvals.digest(f)           # of the text in this very answer: what the approver sends back
    unsure = store.select("fixes", {"state": "check_at_target"}, order="decided_at desc", limit=200)
    out["check_at_target"] = [{k: f[k] for k in ("fix_id", "case_id", "type", "title", "target", "decided_at", "state")} for f in unsure]
    out["counts"]["check_at_target"] = len(unsure)
    out["sent_back_reasons"] = list(approvals.SENT_BACK)
    return out


@app.post("/api/fixes/{fix_id}/decide")
def decide(fix_id: str, body: Decision, user=Depends(current_user)):
    need(user, "approver", "admin")
    if body.decision == "approved" and not body.digest:
        raise HTTPException(400, "Send the digest of the draft you read (`digest`), so that your approval is for that text and no other.")
    fix = approvals.decide(STORE, BASE, platform(), fix_id, user["email"], body.decision, body.reason, body.digest, body.sent_back, body.opened)
    state = pipeline.carry_on(STORE, BASE, platform(), fix["case_id"])
    return {"fix": fix, "case_state": state}


@app.post("/api/fixes/{fix_id}/retry-handoff")
def send_again(fix_id: str, user=Depends(current_user)):
    need(user, "approver", "admin")
    fix = STORE.get("fixes", fix_id)
    if fix and (fix["state"] == "check_at_target" or fix["handoff_ref"] == "interrupted"):
        raise HTTPException(409, "This fix may already be at its target. Look there first, then say what you found (at-target).")
    return retry_handoff(fix_id, user)


def retry_handoff(fix_id: str, user: dict, reason: str = ""):
    """Also called by the incident remedy, which asks for the reason and warns that the target may have the fix."""
    need(user, "approver", "admin")
    try:
        return approvals.retry_handoff(STORE, cfg(), platform(), fix_id, user["email"], reason)
    except ValueError as e:
        raise HTTPException(409, str(e))


@app.post("/api/fixes/{fix_id}/at-target")
def at_target(fix_id: str, body: AtTarget, user=Depends(current_user)):
    """A send ended without an answer. A person looked at the target and says whether the fix is there."""
    need(user, "approver", "admin")
    fix = approvals.at_target(STORE, BASE, platform(), fix_id, user["email"], body.found, body.reason)
    return {"fix": fix, "case_state": pipeline.carry_on(STORE, BASE, platform(), fix["case_id"])}


@app.post("/api/fixes/{fix_id}/rollback")
def rollback(fix_id: str, body: Reason, user=Depends(current_user)):
    need(user, "approver", "admin")
    privacy.reason_given(body.reason)
    return approvals.rollback(STORE, BASE, platform(), fix_id, user["email"], body.reason)


@app.post("/api/fixes/{fix_id}/undone-by-hand")
def undone_by_hand(fix_id: str, body: Reason, user=Depends(current_user)):
    """A fix was rolled back and Arbiter could not undo it at its target. A person did, and says what they did there."""
    need(user, "approver", "admin")
    return approvals.undone_by_hand(STORE, fix_id, user["email"], body.reason)


@app.post("/api/contested/{case_id}/decide")
def rule_on_definition(case_id: str, body: Ruling, user=Depends(current_user)):
    """Data governance says which definition answers this exact question. Like every ruling it decides nothing before it is approved."""
    need(user, "governance", "admin")
    c = _seen(user).get("cases", case_id)          # a refusal must not tell somebody the verdict they may not see
    if not c or c["cause"] != "org_disagrees":
        raise HTTPException(404, "No contested definition under that case.")
    pid = review_work.rule_on_definition(STORE, BASE, case_id, user["email"], body.decision, body.reason, product.governance._date(body.expires_at))
    return product.governance.waiting(STORE, BASE, pid, user)


# ---- operations -------------------------------------------------------------------
@app.get("/api/ops")
def ops(user=Depends(current_user)):
    need(user, "admin", "reviewer", "approver")
    out = views.ops(_seen(user), cfg(), platform())
    out["activity"] = activity_log.visible(STORE, user, out["activity"])
    out["patterns"] = privacy.gate_for(STORE, user, views.FLOOR).patterns(out["patterns"])
    return out


@app.get("/api/ops/records")
def ops_records(user=Depends(current_user)):
    """Whether the records agree, what of the log is sealed, and what is still being watched."""
    need(user, *STAFF)
    return records.governed(STORE, _seen(user))


@app.post("/api/ops/records/settle")
def settle_records(body: Explained, user=Depends(current_user)):
    """An admin writes down how the differences of one check came about, the one the page showed them. Nothing in the log is changed by it."""
    need(user, "admin")
    privacy.reason_given(body.reason)
    try:
        seal.settle(STORE, user["email"], body.reason, body.check_id)
    except ValueError as e:
        raise HTTPException(409, str(e))
    return records.governed(STORE, _seen(user))


@app.post("/api/ops/stop")
def stop(body: Stop, response: Response, user=Depends(current_user)):
    """Anyone on staff may press the stop switch, at once and without a reason. Releasing it takes two admins."""
    if body.on:
        need(user, *STAFF)
        controls.set_stop(STORE, True, user["email"], body.reason)
        return {"stopped": True, "state": "applied", "request_id": None}
    need(user, "admin")
    if not controls.stopped(STORE):
        return {"stopped": False, "state": "applied", "request_id": None}
    out = _requested(duties.request(STORE, "stop_release", "", {}, user["email"], body.reason, BASE), response)
    if out["state"] == "applied":
        _follow("stop_release", {})
    return {"stopped": controls.stopped(STORE), **out}


# ---- changes that take two admins ----------------------------------------------------
@app.get("/api/changes")
def changes(state: str | None = None, user=Depends(current_user)):
    need(user, "admin", "governance")
    if state and state not in duties.REQUEST_STATES:
        raise HTTPException(400, "state is one of: " + ", ".join(duties.REQUEST_STATES))
    rows = duties.waiting(STORE, state)
    behind = {r["subject"] for r in rows if r["action"] == "proposal"}          # the request holds only the id: nobody decides on what they cannot read
    learned = {p["proposal_id"]: agents_view.proposal_row(p) for p in _seen(user).select("proposals", {"proposal_id": ("in", sorted(behind))})} if behind else {}
    return {"requests": [{**r, "yours": duties.same_person(r["requested_by"], user["email"]), **({"proposal": learned.get(r["subject"])} if r["action"] == "proposal" else {})} for r in rows], "two_person": duties.two_person(BASE),
            "waiting": STORE.count("change_requests", {"state": duties.WAITING, "expires_at": (">", util.iso())})}


@app.post("/api/changes/{request_id}/decide")
def change_decide(request_id: str, body: Choice, user=Depends(current_user)):
    need(user, "admin")
    if body.decision not in ("approved", "rejected"):
        raise HTTPException(400, "decision must be approved or rejected")
    r = STORE.get("change_requests", request_id)
    if r is None:
        raise HTTPException(404, "No such request.")
    if r["action"] == "features" and body.decision == "approved":
        _cleared(r["change"]["flags"])
    done = duties.decide_request(STORE, request_id, user["email"], body.decision == "approved", body.reason, BASE)
    if done["state"] == "applied":
        _follow(done["action"], done["change"])
    return {"request": done}


# ---- a person's records ----------------------------------------------------------------
def _hash(person: str) -> str:
    person = person.strip()
    return person if re.fullmatch(r"p_[0-9a-f]{16}", person) else privacy.hash_person(person, BASE)


def _on_record(who: str, sure: bool) -> dict:
    """How much is on record for this person. From a hash nobody sees that an address was mistyped: a count of nothing shows it."""
    found = erasure.known(STORE, who)
    if not any(found.values()) and not sure:
        raise HTTPException(409, "Nothing is on record for this address. Check how it is written. If it is right, say that you want to go on although nothing was found.")
    return found


@app.get("/api/admin/privacy")
def privacy_view(user=Depends(current_user)):
    need(user, "admin", "governance")
    h = setting(STORE, erasure.HOLD, {}) or {}
    return {"hold_everyone": h.get("all") or None, "held_people": len(h.get("people") or {}), "to_erase": len(setting(STORE, "privacy.to_erase", []) or [])}


@app.post("/api/admin/privacy/hold")
def legal_hold(body: Hold, user=Depends(current_user)):
    """Governance or an admin places a hold at once. Lifting one is for governance only: it is not the admins' to lift before an erasure."""
    need(user, *(("governance", "admin") if body.on else ("governance",)))
    who, found = _hash(body.person) if body.person else None, {}
    if body.on and who:
        found = _on_record(who, body.confirm_none)
    elif not body.on:
        there = setting(STORE, erasure.HOLD, {}) or {}
        if not (who in (there.get("people") or {}) if who else there.get("all")):
            raise HTTPException(409, "No hold is in place for this address, so nothing was lifted. Check how it is written." if who else "There is no hold on everyone, so nothing was lifted.")
    erasure.hold(STORE, BASE, user["email"], body.on, body.reason, who)
    return {**privacy_view(user), **found}


@app.post("/api/admin/privacy/erase")
def erase(body: Erase, response: Response, user=Depends(current_user)):
    """Ask for one person's records to be removed for good. A second admin approves it under /api/changes."""
    need(user, "admin")
    who = _hash(body.person)
    if erasure.held(STORE, who):
        raise HTTPException(409, erasure.held(STORE, who).capitalize() + ".")
    found = _on_record(who, body.confirm_none)
    return {**_requested(duties.request(STORE, "erase", who, {"person": who, **found}, user["email"], body.reason, BASE), response), **found}


@app.post("/api/ops/jobs/{name}")
def run_one(name: str, user=Depends(current_user)):
    need(user, "admin")
    if name not in (*views.JOBS, "pulse", "all"):
        raise HTTPException(404, "No such job.")
    if not BASE.sim and name in ("intake", "investigate", "retention", "benchmark", "reconcile", "seal", "verify_audit", "all"):
        # These read the restricted tier, hold a key the app may not have, or run for minutes. They belong to the job identities, not to the app.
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
    return {"master": c.flag("auto_mode"), "outbound": c.flag("outbound"), "reruns": c.flag("reruns"), "types": approvals.earned_autonomy(_seen(user), BASE),
            "can_edit": "admin" in user["roles"]}


@app.put("/api/approval-modes/{ftype}")
def set_mode(ftype: str, body: Mode, response: Response, user=Depends(current_user)):
    need(user, "admin")
    change = {k: v for k, v in (("mode", body.mode), ("min_confidence", body.min_confidence), ("unlocked", body.unlocked)) if v is not None}
    if not change:
        raise HTTPException(400, "Nothing to change was given.")
    out = _requested(duties.request(STORE, "approval_mode", ftype, change, user["email"], body.reason, BASE), response)
    return {**approvals.type_policy(cfg(), ftype), **out}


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


def _source(call):
    """Ask something of a table somebody typed the name of. That it is not there, or may not be read, is the answer and no fault."""
    try:
        return call()
    except StoreError:
        raise
    except Exception as e:
        raise HTTPException(400, f"Could not read that table: {type(e).__name__}. Check the name and that the app's identity has SELECT on it.")


def _columns_of(location: str) -> list[dict]:
    columns = _source(lambda: STORE.describe_source(location))
    if not columns:
        raise HTTPException(400, "Could not read that table: it has no columns, or it is not there. Check the name and that the app's identity has SELECT on it.")
    return columns


@app.post("/api/admin/sources/inspect")
def inspect(body: Source, user=Depends(current_user)):
    """Read a table's columns (never its rows) and suggest how they map to Arbiter's fields."""
    need(user, "admin")
    if body.kind not in SOURCE_KINDS:
        raise HTTPException(400, "Unknown source kind.")
    check_location(body.location.strip())
    columns = _columns_of(body.location.strip())
    rows = _source(lambda: STORE.count_source(body.location.strip()))
    default = BASE.get(f"sources.{body.kind}.mapping") or {}
    return {"columns": columns, "rows": rows, "suggested": suggest_mapping(columns, default), "required": REQUIRED[body.kind]}


SAMPLE = 2000           # rows read to see what a mapping finds
ENOUGH = 200            # rows with a person from which on "nobody asked twice" cannot be chance any more


def _people(kind: str, mapping: dict, sample: list[dict]) -> int | None:
    """How many different people the sample has. Every figure about people is counted by this column, so one that says something
    else, such as the number of the row, is refused: each question would then come from somebody new, and no group would be small."""
    column = mapping.get("person")
    if not column:
        return None
    for other in ("trace_id", "conversation_id", "annotation_id"):
        pairs = [(r.get("person"), r.get(other)) for r in sample if r.get("person") not in (None, "") and r.get(other) not in (None, "")]
        if mapping.get(other) and (mapping[other] == column or (pairs and all(str(a) == str(b) for a, b in pairs))):
            raise HTTPException(400, f"The column for the person holds the same as the {other.replace('_', ' ')}. It has to say who asked.")
    who = [str(r["person"]) for r in sample if r.get("person") not in (None, "")]
    if kind != "directory" and len(who) >= ENOUGH and len(set(who)) == len(who):          # a directory has one row for each person
        raise HTTPException(400, f"The column for the person is different in each of the {len(who)} rows that were tried, so it does not say who asked. Map the column with the person's address or name.")
    return len(set(who))


@app.put("/api/admin/sources")
def attach(body: Source, response: Response, user=Depends(current_user)):
    """Say where a table is and which column holds what. A later change of the table, or of the columns people are counted by, waits for a second admin."""
    need(user, "admin")
    if body.kind not in SOURCE_KINDS:
        raise HTTPException(400, "Unknown source kind.")
    location = body.location.strip()
    mapping = {k: (v or "").strip() for k, v in (body.mapping or {}).items()}
    fields, coverage, found = list(BASE.get(f"sources.{body.kind}.mapping") or {}), {}, {}
    if any(k not in fields for k in mapping):           # a name nobody knows is not repeated: it is whatever was typed
        raise HTTPException(400, f"A field is named that this table does not have. The fields are: {', '.join(fields)}.")
    if any(v and not re.fullmatch(r"[A-Za-z0-9_$-]+(\.[A-Za-z0-9_$-]+)*", v) for v in mapping.values()):
        raise HTTPException(400, "A column is written as its name, and a part inside it with a dot, such as request.question.")
    if location:
        check_location(location)
        names = {c["name"] for c in _columns_of(location)}
        for field, path in mapping.items():
            if path and path.split(".")[0] not in names:
                raise HTTPException(400, f"Column {path.split('.')[0]!r} (for {field}) is not in {location}.")
        missing = [f for f in REQUIRED[body.kind] if not mapping.get(f)]
        if missing:
            raise HTTPException(400, "These fields need a column: " + ", ".join(missing))
        sample = [mapped(r, mapping) for r in _source(lambda: STORE.read_source(location, limit=SAMPLE))]
        coverage = {f: sum(1 for r in sample if r.get(f) not in (None, "", [])) for f in mapping if mapping[f]}
        coverage["_rows"], people = len(sample), _people(body.kind, mapping, sample)
        found = {"rows_tried": len(sample), **({"people": people} if people is not None else {})}
    out = _requested(duties.request(STORE, "source", body.kind, {"location": location, "mapping": mapping, **found}, user["email"], body.reason, BASE), response)
    return {"kind": body.kind, "location": location, "coverage": coverage, **found, **out}


@app.get("/api/admin/features")
def features(user=Depends(current_user)):
    need(user, "admin")
    c = cfg()
    g = gate.check(STORE, BASE)
    status = {d["flag"]: d for d in g["dependencies"] if d["flag"]}
    return {"flags": [{"name": k, "on": v is True, "gate": (status.get(k) or {}).get("status"), "cleared": (status.get(k) or {}).get("cleared"),
                       "fallback": (status.get(k) or {}).get("fallback")} for k, v in (c.get("features") or {}).items()], "sim": c.sim}


def _cleared(flags: dict) -> None:
    """A switch whose service is not cleared for this cloud cannot be turned on outside the simulator."""
    c, sheet = cfg(), gate.check(STORE, BASE)
    g = {d["flag"]: d for d in sheet["dependencies"] if d["flag"]}
    for name, on in flags.items():
        dep = g.get(name)
        if on is not False and dep and dep["cleared"] is not True and not c.sim and sheet["handles_phi"]:
            raise HTTPException(400, f"{name} is not cleared on the compliance checklist for {c.cloud}. Clear it under Admin → Gate first.")


@app.put("/api/admin/features")
def set_features(body: Flags, response: Response, user=Depends(current_user)):
    """Turning a switch off is at once. Turning on outbound or auto mode waits for a second admin."""
    need(user, "admin")
    if not body.flags:
        raise HTTPException(400, "No switch was named.")
    _cleared(body.flags)
    out = _requested(duties.request(STORE, "features", "", {"flags": body.flags}, user["email"], body.reason, BASE), response)
    _follow("features", out["applied"])
    return {**features(user), **out}


@app.get("/api/admin/gate")
def gate_view(user=Depends(current_user)):
    need(user, "admin", "reviewer", "approver", "governance")
    return gate.check(STORE, BASE)


@app.put("/api/admin/gate")
def gate_update(body: GateUpdate, response: Response, user=Depends(current_user)):
    """Taking a clearance back is at once. Giving one waits for a second admin."""
    need(user, "admin")
    change = {k: v for k, v in body.model_dump().items() if k != "reason" and v is not None}
    if not change:
        raise HTTPException(400, "Nothing to change was given.")
    out = _requested(duties.request(STORE, "gate", "", change, user["email"], body.reason, BASE), response)
    return {**gate.check(STORE, BASE), **out}


# ---- the agent board, FRIDAY and learning ----------------------------------------------
@app.get("/api/board")
def agent_board(case_id: str | None = None, user=Depends(current_user)):
    need(user, "reviewer", "approver", "governance", "admin")
    return agents_view.board(_seen(user), case_id)


@app.get("/api/cases/{case_id}/investigation")
def case_investigation(case_id: str, user=Depends(current_user)):
    need(user, "reviewer", "approver", "governance", "admin")
    restricted = None
    if "reviewer" in user["roles"]:
        restricted = STORE.with_token(user["token"]) if user.get("token") and hasattr(STORE, "with_token") else STORE if BASE.sim else None
    try:
        out = {"case_id": case_id, **agents_view.investigation(_seen(user), case_id, restricted)}
        if out["notes"] is not None:            # what a model wrote about the question, and not the question: counted apart
            activity(STORE, user["email"], "restricted.notes_viewed", case_id, {})
        return out
    finally:
        if restricted is not None and restricted is not STORE and hasattr(restricted, "close"):
            restricted.close()


@app.get("/api/friday")
def friday_console(user=Depends(current_user)):
    need(user, "reviewer", "approver", "governance", "admin")
    return agents_view.console(_seen(user), cfg())


@app.post("/api/friday/agents/{agent}/{action}")
def friday_agent(agent: str, action: str, body: Reason, user=Depends(current_user)):
    need(user, "admin")
    from agents.friday import agent as friday
    if action not in ("suspend", "reinstate"):
        raise HTTPException(404, "Not found.")
    if agent not in friday.ROSTER:
        raise HTTPException(400, "Unknown agent.")
    privacy.reason_given(body.reason)
    note = privacy.staff_text(STORE, agent, user["email"], body.reason)
    (friday.suspend if action == "suspend" else friday.reinstate)(STORE, agent, user["email"], note)
    return agents_view.console(STORE, cfg())


@app.get("/api/learning")
def learning_view(user=Depends(current_user)):
    need(user, "reviewer", "approver", "governance", "admin")
    return _learning(user)


def _learning(user: dict) -> dict:
    out = agents_view.learning(_seen(user), cfg())
    closed = privacy.gate_for(STORE, user, views.FLOOR).closed_cases()
    if closed:          # what was added up over many cases cannot be counted again without some of them: it is withheld where they are in it
        small = {c["domain"] for c in closed.values()} | {"*"}
        for p in out["playbooks"]:
            if str(p["key"]).split("|")[0] in small:
                p["truth"] = None
        out["lessons"] = [x for x in out["lessons"] if not {*(x.get("cases") or []), *(x.get("by_case") or [])} & set(closed)]      # `cases` names twenty at most
        out["learned"]["from"] = [x for x in out["learned"]["from"] if x["case_id"] not in closed]
        for p in out["priors"]:
            if p["domain"] in small:
                p.update(counts=None, shift=[], sentence=None)
        out["withheld"] = privacy.SMALL
    return out


@app.post("/api/learning/sweep")
def learning_sweep(user=Depends(current_user)):
    need(user, "admin")
    from core import learning
    return learning.sweep(STORE, cfg())


@app.post("/api/learning/proposals/{proposal_id}/decide")
def proposal_decide(proposal_id: str, body: Choice, response: Response, user=Depends(current_user)):
    """A change that sends more to a person takes one admin. One that sends less, such as a lower threshold, takes two."""
    need(user, "admin")
    if body.decision not in ("approved", "rejected"):
        raise HTTPException(400, "decision must be approved or rejected")
    privacy.reason_given(body.reason)
    duties.check(STORE, "proposal.decide", proposal_id, user["email"], BASE)
    out = _requested(duties.request(STORE, "proposal", proposal_id, {"approve": body.decision == "approved"}, user["email"], body.reason, BASE), response)
    return {**_learning(user), "change": out}


@app.get("/api/health")
def system_health(hours: int = 24, user=Depends(current_user)):
    need(user, "admin", "governance", "approver", "reviewer")
    from core import health
    return health.snapshot(_seen(user), cfg(), max(1, min(72, hours)))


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
    return agents_view.quality(_seen(user), cfg())


@app.post("/api/quality/run")
def quality_run(user=Depends(current_user)):
    need(user, "admin")
    from core import evals
    frozen = evals.freeze(STORE, cfg())
    result = evals.run(STORE, cfg(), "Run from the app", "current", by=user["email"])
    return {"set": frozen, "passed": result["passed"], "reasons": (_seen(user).get("eval_runs", result["run_id"]) or result)["reasons"]}         # as the page shows them


class WhatIf(Body):
    review_confidence: float


@app.post("/api/quality/what-if")
def quality_what_if(body: WhatIf, user=Depends(current_user)):
    """Score a different review threshold against the labelled set, without saving or changing anything."""
    need(user, "admin", "governance")
    from core import evals
    if not 0 < body.review_confidence <= 1:
        raise HTTPException(400, "The threshold must be between 0 and 1.")
    r = evals.run(_seen(user), cfg(), "What if", "what_if", threshold=body.review_confidence, by=user["email"], save=False)
    return {"candidate": r["candidate"], "metrics": {k: v for k, v in r["metrics"].items() if k != "wrong"}, "baseline": r["baseline"], "passed": r["passed"], "reasons": r["reasons"]}


@app.post("/api/sim/reset")
def sim_reset(user=Depends(current_user)):
    """Invented data only: rebuild the local demo."""
    if not BASE.sim:
        raise HTTPException(404, "Not available.")
    need(user, "admin")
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
