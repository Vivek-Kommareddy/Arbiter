"""The routes of the screens people work on: the desk as pages, assignment and delegation, governance by metric, what
people say back about their own feedback, and the quality page's actions. The shapes are in docs/api-changes.md.

Names, states and lists that would otherwise be written twice come from GET /api/meta (app/backend/labels.py).

`main.py` imports this module, so the store and the configuration are reached through `_main()` when a request comes, and
the role check is main's own: `_main().need`.
"""
from __future__ import annotations

import hashlib
from datetime import timedelta
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Response

from app.backend import desk, governance, views
from app.backend.auth import current_user
from app.backend.enterprise import _main
from app.backend.guard import Body, Name, Text
from app.backend.labels import LABELS
from board.findings import CLAIMS
from board.schema import CASE_STATES, DECISIONS, FIX_STATES, HOLD_REASONS, SUB_CAUSES, VERDICTS, active_sub_causes
from core import approvals, duties, pipeline, privacy, util
from core.log import activity, setting

router = APIRouter(prefix="/api")

GROUP_MAX = 50              # fixes one decision may cover
DELEGATION_DAYS = 60
MAY_DELEGATE = ("reviewer", "approver", "admin")


@router.get("/meta")
def meta(user=Depends(current_user)):
    active = active_sub_causes(_main().STORE)
    return {"verdicts": list(VERDICTS), "sub_causes": [{"name": s, "active": s in active} for s in SUB_CAUSES], "claims": sorted(CLAIMS),
            "states": {"case": CASE_STATES, "fix": FIX_STATES}, "decisions": DECISIONS, "hold_reasons": HOLD_REASONS, "labels": LABELS}


# ---- the desk ----------------------------------------------------------------------------------------------------------
@router.get("/desk/items")
def desk_items(list: str = "waiting", type: str | None = None, verdict: str | None = None, cause: str | None = None, proof: str | None = None, asset: str | None = None, assignee: str | None = None,
               overdue: bool = False, order: str = "priority", page: int = 1, page_size: int = 25, user=Depends(current_user)):
    main = _main()
    main.need(user, *main.STAFF)
    page, page_size = main._page(page, page_size)
    return desk.items(main._seen(user), main.STORE, main.cfg(), user, list, page, page_size, order, assignee, overdue, type=type, verdict=verdict, cause=cause, proof=proof, asset=asset)


@router.get("/desk/items/{fix_id}")
def desk_item(fix_id: str, list: str | None = None, type: str | None = None, verdict: str | None = None, cause: str | None = None, proof: str | None = None, asset: str | None = None, assignee: str | None = None,
              overdue: bool = False, order: str = "priority", user=Depends(current_user)):
    main = _main()
    main.need(user, *main.STAFF)
    out = desk.item(main._seen(user), main.STORE, main.cfg(), user, fix_id, list, order, assignee, overdue, type=type, verdict=verdict, cause=cause, proof=proof, asset=asset)
    if out is None:
        raise HTTPException(404, "No such fix.")
    return out


class OneOf(Body):
    fix_id: Name
    digest: Name


class Together(Body):
    items: list[OneOf]
    decision: Literal["approved", "rejected"]
    reason: Text


@router.post("/desk/decide-group")
def decide_group(body: Together, user=Depends(current_user)):
    """One decision on fixes that are the same in everything an approver weighs. Each is checked and recorded by itself."""
    main = _main()
    main.need(user, "approver", "admin")
    store = main.STORE
    privacy.reason_given(body.reason)
    digests = {x.fix_id: x.digest for x in body.items}
    if len(digests) != len(body.items) or not 2 <= len(digests) <= GROUP_MAX:
        raise HTTPException(400, f"Choose between 2 and {GROUP_MAX} different fixes.")
    rows = {r["fix_id"]: r for r in desk.short(main._seen(user), main.cfg(), "waiting") if r["fix_id"] in digests}
    groups = {r["group"] for r in rows.values()}
    if len(rows) != len(digests):
        raise HTTPException(400, "Not every one of these fixes is waiting for a decision any more. Nothing was decided: load the list again.")
    if None in groups or len(groups) != 1:
        raise HTTPException(400, "Only fixes with the same type, verdict, cause, table and proof can be decided together, and never a recall notice or an explanation. Nothing was decided.")
    group, out = groups.pop(), []
    for fix_id, seen in digests.items():
        try:        # the draft itself was not opened one by one, and the record says so
            fix = approvals.decide(store, main.BASE, main.platform(), fix_id, user["email"], body.decision, body.reason, seen, None, [f"group:{group}"])
            pipeline.carry_on(store, main.BASE, main.platform(), fix["case_id"])
            out.append({"fix_id": fix_id, "ok": True, "state": (store.get("fixes", fix_id) or fix)["state"], "detail": None})
        except ValueError as exc:
            said = str(exc)
            out.append({"fix_id": fix_id, "ok": False, "state": (store.get("fixes", fix_id) or {}).get("state"), "detail": said[:1].upper() + said[1:] + ("" if said.endswith(".") else ".")})
    done = sum(r["ok"] for r in out)
    return {"results": out, "decided": done, "refused": len(out) - done}


# ---- whose work it is ----------------------------------------------------------------------------------------------------
class Assign(Body):
    item_type: Literal["fix", "case"]
    item_id: Name
    assignee: Name | None
    due_at: Name | None = None


@router.post("/assignments")
def assign(body: Assign, user=Depends(current_user)):
    """Say whose work a fix or a case is. It gives that person no right they do not have."""
    main = _main()
    main.need(user, "reviewer", "approver", "admin")
    table, key = ("fixes", "fix_id") if body.item_type == "fix" else ("cases", "case_id")
    if main._seen(user).get(table, body.item_id) is None:
        raise HTTPException(404, f"No such {body.item_type}.")
    who = body.assignee and _address(body.assignee)
    row = {"assignment_id": "asg_" + hashlib.sha256(f"{body.item_type}|{body.item_id}".encode()).hexdigest()[:16], "item_type": body.item_type, "item_id": body.item_id, "assignee": who,
           "assigned_by": user["email"], "due_at": _moment(body.due_at) if who else None, "state": "open" if who else "released", "updated_at": util.iso()}
    main.STORE.upsert("assignments", row)
    activity(main.STORE, user["email"], "assignment.made" if who else "assignment.released", body.item_id, {"assignee": who, "due_at": row["due_at"]})
    return {"assignment": {k: v for k, v in row.items() if k != "assignment_id"}}


class Delegate(Body):
    delegate: Name
    role: Literal["reviewer", "approver"]
    ends_at: Name
    starts_at: Name | None = None
    person: Name | None = None


def _delegation(d: dict, user: dict) -> dict:
    now = util.iso()
    return {**d, "now": d["state"] == "open" and (d["starts_at"] or "") <= now < (d["ends_at"] or "9"), "yours": duties.same_person(d["person"], user["email"])}


@router.get("/delegations")
def delegations(user=Depends(current_user)):
    main = _main()
    main.need(user, "reviewer", "approver", "admin")
    return {"delegations": [_delegation(d, user) for d in main.STORE.select("delegations", order="starts_at desc", limit=200)]}


@router.post("/delegations")
def delegate(body: Delegate, user=Depends(current_user)):
    """Hand one's own work to somebody for a while. The work moves between lists; no right moves with it."""
    main = _main()
    main.need(user, "reviewer", "approver", "admin")
    person, other = _address(body.person) if body.person else user["email"], _address(body.delegate)
    own = duties.same_person(person, user["email"])
    if not own and "admin" not in user["roles"]:
        raise HTTPException(403, "You can hand over your own work. An admin can do it for somebody else.")
    if own and body.role not in user["roles"]:
        raise HTTPException(400, f"You are not a{'n' if body.role[0] in 'aeiou' else ''} {body.role}, so there is no such work of yours to hand over.")
    if duties.same_person(person, other):
        raise HTTPException(400, "Name somebody else: this is the same person.")
    start, end = _moment(body.starts_at) or util.iso(), _moment(body.ends_at)
    if end <= max(start, util.iso()) or util.parse_ts(end) - util.parse_ts(start) > timedelta(days=DELEGATION_DAYS):
        raise HTTPException(400, f"It ends after it starts, in the future, and lasts at most {DELEGATION_DAYS} days.")
    row = {"delegation_id": util.new_id("dlg"), "person": person, "delegate": other, "role": body.role, "starts_at": start, "ends_at": end, "granted_by": user["email"], "state": "open"}
    main.STORE.insert("delegations", row)
    activity(main.STORE, user["email"], "delegation.made", row["delegation_id"], {k: row[k] for k in ("person", "delegate", "role", "starts_at", "ends_at")})
    return {"delegation": _delegation(row, user)}


@router.post("/delegations/{delegation_id}/end")
def end_delegation(delegation_id: str, user=Depends(current_user)):
    main = _main()
    main.need(user, "reviewer", "approver", "admin")
    row = main.STORE.get("delegations", delegation_id)
    if row is None:
        raise HTTPException(404, "No such delegation.")
    if "admin" not in user["roles"] and not duties.same_person(row["person"], user["email"]):
        raise HTTPException(403, "Only the person whose work it is, or an admin, ends a delegation.")
    if row["state"] == "open":
        main.STORE.update("delegations", {"delegation_id": delegation_id, "state": "open"}, {"state": "ended"})
        activity(main.STORE, user["email"], "delegation.ended", delegation_id, {"person": row["person"], "delegate": row["delegate"]})
    return {"delegation": _delegation({**row, "state": "ended"}, user)}


def _address(text: str) -> str:
    text = text.strip()
    if text.count("@") != 1 or any(ch.isspace() for ch in text) or not all(text.split("@")):
        raise HTTPException(400, "Give the person's address, as they sign in with it.")
    return text


def _moment(text: str | None) -> str | None:
    if not text:
        return None
    try:
        at = util.iso(text)
    except (ValueError, OverflowError):
        at = ""
    if not "2000" <= at[:4] < "2200":
        raise HTTPException(400, "A time is written like 2027-01-31T09:00:00Z.")
    return at


# ---- the second look -------------------------------------------------------------------------------------------------------
@router.get("/second-looks")
def second_looks(page: int = 1, page_size: int = 10, user=Depends(current_user)):
    """The cases drawn for a second look, and what the second looks so far say about the verdicts nobody read. Each case is a row
    of the case list: reading the queue is not reading a case."""
    from agents.auditor import agent as auditor
    main = _main()
    main.need(user, *main.STAFF)
    page, page_size = main._page(page, page_size)
    store = main._seen(user)
    queue = [c for c in setting(main.STORE, "audit.queue", []) or [] if store.get("cases", c)]
    some = queue[(page - 1) * page_size:page * page_size]
    rows = {r["case_id"]: r for r in views.case_rows(store, [store.get("cases", c) for c in some])}
    done = auditor.report(store, main.cfg())
    return {"cases": [rows[c] for c in some], "total": len(queue), "page": page, "page_size": page_size, "pages": max(1, -(-len(queue) // page_size)), "escapes": views._escapes(done["escapes"]),
            "may_look": bool(set(user["roles"]) & {"reviewer", "admin"})}


# ---- definitions people do not agree on -----------------------------------------------------------------------------------
@router.get("/governance/metrics")
def governance_metrics(user=Depends(current_user)):
    main = _main()
    main.need(user, *main.STAFF)
    store = main._seen(user)
    return governance.metrics(store, main.cfg(), main.platform(), store is not main.STORE)


class MetricRuling(Body):
    metric: Name
    domain: Name | None = None
    decision: Text
    reason: Text
    effective_from: Name | None = None
    expires_at: Name | None = None


@router.post("/governance/rulings", status_code=202)
def governance_ruling(body: MetricRuling, user=Depends(current_user)):
    main = _main()
    main.need(user, "governance", "admin")
    try:
        return governance.rule(main.STORE, main._seen(user), main.BASE, user, body.metric, body.domain, body.decision, body.reason, body.effective_from, body.expires_at)
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from None


class EndRuling(Body):
    reason: Text


@router.post("/governance/rulings/{precedent_id}/end")
def governance_ruling_end(precedent_id: str, body: EndRuling, user=Depends(current_user)):
    """Take a ruling on a metric or on a question out of force. The disputes it settled go to a person again."""
    main = _main()
    main.need(user, "admin")
    return governance.end(main.STORE, user, precedent_id, body.reason)


# ---- what people say back -------------------------------------------------------------------------------------------------
class StillWrong(Body):
    about: Literal["period", "filter", "source", "definition", "figure", "unanswered"]
    direction: Literal["higher", "lower"] | None = None
    expected_value: float | None = None


@router.post("/my-feedback/{turn_id}/still-wrong")
def still_wrong(turn_id: str, body: StillWrong, user=Depends(current_user)):
    """Everyone, about their own question: the outcome does not settle it. The case opens again."""
    try:
        entry = views.still_wrong(_main().STORE, user["person_hash"], turn_id, body.about, body.direction, body.expected_value)
    except ValueError as exc:
        raise HTTPException(400 if isinstance(exc, views.NoFigure) else 409, str(exc)) from None
    if entry is None:
        raise HTTPException(404, "No such question of yours.")
    return entry


# ---- the rules that decide --------------------------------------------------------------------------------------------------
class Version(Body):
    version: Name


class Why(Body):
    reason: Text


def rule_sets(store) -> list[dict]:
    """The rule sets that come with this version of Arbiter, by their own version, and which one decides."""
    from rules import engine
    now, out = engine.active_rules(store).get("version"), []
    for path in sorted((_main().ROOT / "rules").glob("*.yaml")):
        version = engine.load_rules(path).get("version")
        if version:
            out.append({"version": str(version), "file": path.stem, "in_use": version == now})
    return out


@router.post("/quality/rule-set")
def propose_rules(body: Version, response: Response, user=Depends(current_user)):
    """Score another set of rules and put it before an admin. Nothing changes until that is approved."""
    main = _main()
    main.need(user, "admin")
    from core import learning
    from rules import engine
    found = next((r for r in rule_sets(main.STORE) if r["version"] == body.version), None)
    if found is None:
        raise HTTPException(404, "No such rule set.")
    made = learning.propose_rule_set(main.STORE, main.cfg(), engine.load_rules(main.ROOT / "rules" / f"{found['file']}.yaml"), user["email"])
    _first_of_two(main.STORE, user)
    response.status_code = 202
    return _proposed(made)


@router.post("/quality/rule-set/back")
def propose_rules_back(response: Response, user=Depends(current_user)):
    main = _main()
    main.need(user, "admin")
    from core import learning
    made = learning.propose_rollback(main.STORE, main.cfg(), user["email"])
    _first_of_two(main.STORE, user)
    response.status_code = 202
    return _proposed(made)


def _first_of_two(store, user: dict) -> None:
    from core import duties
    for p in store.select("proposals", {"kind": "rule_set", "state": "proposed", "proposed_by": user["email"]}):
        duties.asked_by_admin(store, p["proposal_id"], user)


def _proposed(made: int) -> dict:
    return {"proposed": bool(made), "sentence": "It was scored on the labelled cases and waits for an admin on the learning page. Nothing has changed yet." if made else "This change is waiting for an admin already."}


@router.post("/quality/accept-evidence")
def accept_evidence(body: Why, response: Response, user=Depends(current_user)):
    """After the agents changed: keep their new reading of the labelled cases as what later runs are compared with."""
    main = _main()
    main.need(user, "admin")
    from core import evals
    privacy.reason_given(body.reason)
    note = privacy.staff_text(main.STORE, "eval_set", user["email"], body.reason)
    if not main.BASE.sim:       # it reads the raw questions again: that belongs to the job's identity, not to the app's
        from jobs.run import ask_for_evidence
        ask_for_evidence(main.STORE, user["email"], note)
        response.status_code = 202
        return {"cases": None, "sentence": "Your request is written down. The nightly evaluation carries it out, or the job arbiter_accept_evidence at once if somebody starts it. Nothing has changed yet."}
    n = evals.accept_evidence(main.STORE, main.cfg(), main.platform(), user["email"], note)
    return {"cases": n, "sentence": f"{n or 'No'} labelled case{'' if n == 1 else 's'} read{'s' if n == 1 else ''} differently now, and the new reading was kept. No label changed."}
