"""Separation of duties: who may not do what because of what they did before, and which changes take two people.

Two rules that hold for every route, because the routes ask here and nowhere else:

  * nobody judges their own complaint, approves a fix after overturning its verdict, or checks their own review;
  * a change that lets Arbiter do more by itself (outbound, auto mode, an unlock, a lower threshold, a cleared
    compliance check, releasing the stop switch) is asked for by one admin and carried out by another.

Turning something off is never held up: it happens at once, for one person.

`duties.two_person` in the configuration file is the only switch, and the app cannot change it. Switched off, the same
person may do both parts; every time that happens it is logged and shown as an incident.
"""
from __future__ import annotations

from core import privacy, util
from core.log import activity, change_setting, digest_of, setting

REQUEST_DAYS = 7
MIN_REASON = 10
WAITING = "waiting"
REQUEST_STATES = [WAITING, "approved", "applied", "rejected", "expired", "stale", "failed"]


class NotAllowed(ValueError):
    """This person may not do this, because of what they did before."""


class Moved(ValueError):
    """Somebody else got there first, or what was decided on is no longer what is stored."""


_base = None


def _cfg(cfg=None):
    global _base
    if cfg is not None:
        return cfg
    if _base is None:
        from core.config import Config
        _base = Config.load()
    return _base


def two_person(cfg=None) -> bool:
    """On unless the file says exactly `false`."""
    return _cfg(cfg).get("duties.two_person", True) is not False


def same_person(a, b) -> bool:
    return bool(a) and bool(b) and str(a).strip().casefold() == str(b).strip().casefold()


# ---- what one person may not do ------------------------------------------------------------------------------------
def _complained(store, case_id: str, person: str, cfg) -> bool:
    case = store.get("cases", case_id)
    if not case:
        return False
    who = privacy.hash_person(person, _cfg(cfg))
    ids = list(dict.fromkeys((case["turn_ids"] or []) + [case["turn_id"]]))
    return any(t["person_hash"] == who for t in store.select("turns_redacted", {"turn_id": ("in", ids)}, columns=["person_hash"]))


def _overturned(store, case_id: str, person: str) -> bool:
    return any(same_person(v["reviewer"], person) and (v["review_outcome"] == "overturned" or v["rule"] == "human_review")
               for v in store.select("verdicts", {"case_id": case_id}, columns=["reviewer", "review_outcome", "rule"]))


def _decide_fix(store, fix_id, person, cfg):
    fix = store.get("fixes", fix_id)
    if not fix:
        return None
    if _complained(store, fix["case_id"], person, cfg):
        return "you raised one of the complaints in this case, so somebody else decides on its fix"
    if _overturned(store, fix["case_id"], person):
        return "you changed the verdict of this case, so somebody else approves the fix that follows from it"
    return None


def _judge(store, case_id, person, cfg):
    return "you raised one of the complaints in this case, so somebody else judges it" if _complained(store, case_id, person, cfg) else None


def _second_look(store, case_id, person, cfg):
    if any(same_person(v["reviewer"], person) for v in store.select("verdicts", {"case_id": case_id}, columns=["reviewer"])):
        return "you reviewed this verdict yourself: a second look needs a different person"
    if any(same_person(a["approver"], person) for a in store.select("approvals", {"case_id": case_id}, columns=["approver"])):
        return "you decided on a fix that rests on this verdict: a second look needs a different person"
    return _judge(store, case_id, person, cfg)


def _proposal(store, proposal_id, person, cfg):
    p = store.get("proposals", proposal_id)
    return "you made this proposal, so somebody else decides on it" if p and same_person(p["proposed_by"], person) else None


def _request(store, request_id, person, cfg):
    r = store.get("change_requests", request_id)
    return "you asked for this change, so a second admin approves it" if r and same_person(r["requested_by"], person) else None


RULES = {"fix.decide": _decide_fix, "case.review": _judge, "case.rule": _judge, "case.second_look": _second_look, "proposal.decide": _proposal, "change.approve": _request}


def conflict(store, action: str, subject: str, person: str, cfg=None) -> str | None:
    """Why this person may not take this action on this subject, or None when they may."""
    if not str(person or "").strip():
        return "this needs a named person"
    if action not in RULES:
        return f"no rule says who may do {action!r}"
    why = RULES[action](store, subject, person, cfg)
    if why and not two_person(cfg):
        _alone(store, person, action, subject, why)
        return None
    return why


def check(store, action: str, subject: str, person: str, cfg=None) -> None:
    why = conflict(store, action, subject, person, cfg)
    if why:
        raise NotAllowed(why[0].upper() + why[1:] + ".")


def _alone(store, person: str, action: str, subject: str, why: str) -> None:
    """One person did both parts because two-person control is off. Logged each time, and shown as one open incident."""
    activity(store, person, "duties.one_person", subject, {"action": action, "rule": why})
    if not store.count("alerts", {"kind": "one_person_mode", "seen": False}):
        from core import approvals
        approvals.alert(store, "one_person_mode", "Two-person control is off (duties.two_person in the configuration file), and one person has carried out both parts of an action. "
                                                  "The activity log lists each one under duties.one_person.", "duties")


# ---- changes that take two people ----------------------------------------------------------------------------------
# For each action: `parts` splits a change into what happens at once and what needs a second admin, `now` reads what is
# in place (a request is void when that has moved on), `apply` carries it out.
def _flag_parts(store, cfg, subject, change):
    from core.config import effective
    have, flags = effective(cfg, store).get("features") or {}, change.get("flags")
    if not isinstance(flags, dict) or not flags:
        raise ValueError("no switch was named")
    for name, on in flags.items():
        if name not in have:
            raise ValueError(f"Unknown flag {name}.")
        if on is not True and on is not False:
            raise ValueError(f"{name} takes true or false and nothing else")
    held = {k: v for k, v in flags.items() if v and k in ("outbound", "auto_mode") and have[k] is not True}
    now = {k: v for k, v in flags.items() if k not in held}
    return {"flags": now} if now else {}, {"flags": held} if held else {}, [f"{k.replace('_', ' ')} would be turned on" for k in held]


def _flags_now(store, cfg, subject, change):
    from core.config import effective
    have = effective(cfg, store).get("features") or {}
    return {k: have.get(k) for k in sorted(change["flags"])}


def _flags_apply(store, cfg, subject, change, by):
    change_setting(store, "features", lambda old: {**(old or {}), **change["flags"]}, by)
    activity(store, by, "features.changed", "", dict(change["flags"]))


def _mode_parts(store, cfg, subject, change):
    from core import approvals
    from core.config import effective
    if subject not in (effective(cfg, store).get("approval.types") or {}):
        raise ValueError("unknown fix type")
    have = approvals.type_policy(effective(cfg, store), subject)
    change = {k: v for k, v in change.items() if v is not None}
    approvals.check_mode(have, change)
    held, why = {}, []
    if change.get("unlocked") is True and have.get("unlocked") is not True:
        held["unlocked"] = True
        why.append("a fix type that cannot be unsent would be unlocked")
    if "min_confidence" in change and float(change["min_confidence"]) < float(have.get("min_confidence", 1.0)):
        held["min_confidence"] = change["min_confidence"]
        why.append("its confidence threshold would be lowered")
    if change.get("mode") == "auto" and have.get("mode") != "auto":
        held["mode"] = "auto"
        why.append("its fixes would pass without a person")
    return {k: v for k, v in change.items() if k not in held}, held, why


def _mode_now(store, cfg, subject, change):
    from core import approvals
    from core.config import effective
    have = approvals.type_policy(effective(cfg, store), subject)
    return {k: have.get(k) for k in ("mode", "min_confidence", "unlocked", "suspended")}


def _mode_apply(store, cfg, subject, change, by):
    from core import approvals
    approvals.set_mode(store, cfg, subject, by, change.get("mode"), change.get("min_confidence"), change.get("unlocked"))


GATE_PARTS = ("dependencies", "other_checks")


def _gate_parts(store, cfg, subject, change):
    from core import gate
    sheet = gate.check(store, cfg)
    have = {"dependencies": {d["dependency"]: d["cleared"] for d in sheet["dependencies"]}, "other_checks": {o["check"]: o["done"] for o in sheet["other_checks"]}}
    now, held, why = {}, {}, []
    for part in GATE_PARTS:
        for name, value in (change.get(part) or {}).items():
            if name not in have[part]:
                raise ValueError(f"{name} is not on the checklist")
            if value is not True and value is not False and not (value is None and part == "dependencies"):
                raise ValueError(f"{name} takes true or false and nothing else")
            guarded = value is True and have[part][name] is not True
            (held if guarded else now).setdefault(part, {})[name] = value
            if guarded:
                why.append(f"{name.replace('_', ' ')} would be marked as cleared")
    for k in ("reviewed_by", "reviewed_on"):
        if change.get(k) is not None:
            (held if held else now)[k] = change[k]
    return now, held, why


def _gate_now(store, cfg, subject, change):
    from core import gate
    sheet = gate.check(store, cfg)
    return {"dependencies": {d["dependency"]: d["cleared"] for d in sheet["dependencies"] if d["dependency"] in (change.get("dependencies") or {})},
            "other_checks": {o["check"]: o["done"] for o in sheet["other_checks"] if o["check"] in (change.get("other_checks") or {})}}


def _gate_apply(store, cfg, subject, change, by):
    def put(old):
        new = dict(old or {})
        for part in GATE_PARTS:
            if change.get(part):
                new[part] = {**(new.get(part) or {}), **change[part]}
        for k in ("reviewed_by", "reviewed_on"):
            if change.get(k) is not None:
                new[k] = change[k]
        # `reviewed_by` names the compliance owner who did the review. Who recorded it here, and when, is not typed.
        return {**new, "recorded_by": by, "recorded_at": util.iso()}
    change_setting(store, "compliance", put, by)
    activity(store, by, "gate.changed", "", {k: change.get(k) for k in ("dependencies", "other_checks", "reviewed_by")})


def _stop_parts(store, cfg, subject, change):
    from core import controls
    if not controls.stopped(store):
        raise ValueError("the stop switch is not on")
    return {}, {"on": False}, ["fixes could leave Arbiter again"]


def _stop_apply(store, cfg, subject, change, by):
    from core import controls
    controls.set_stop(store, False, by, change.get("reason") or "")


def _proposal_parts(store, cfg, subject, change):
    p = store.get("proposals", subject)
    if not p or p["state"] != "proposed":
        raise Moved("this proposal is not waiting for a decision")
    c = p["change"] or {}
    if change.get("approve") is not True:
        return {"approve": False}, {}, []
    # A rule that sends more cases to a person makes Arbiter more careful, and so does a higher threshold. The rest does not.
    stricter = p["kind"] == "rule_review" or (p["kind"] == "threshold" and all(isinstance(c.get(k), (int, float)) and not isinstance(c.get(k), bool) for k in ("from", "to")) and c["to"] >= c["from"])
    return ({"approve": True}, {}, []) if stricter else ({}, {"approve": True}, ["fewer verdicts would be checked by a person"])


def _proposal_apply(store, cfg, subject, change, by):
    decide_proposal(store, cfg, subject, by, change["approve"], change["reason"])


def _setting_apply(store, cfg, subject, change, by):
    change_setting(store, subject, lambda _: change["value"], by)


def _erase_apply(store, cfg, subject, change, by):
    from core import erasure
    erasure.approved(store, cfg, subject, by)


# A setting that has its own action above is never changed by name, so that the rule cannot be walked around.
OWN_ACTION = {"features": "features", "approval": "approval_mode", "compliance": "gate", "stop_switch": "stop_release", "thresholds": "proposal"}


def _setting_parts(store, cfg, subject, change):
    if subject in OWN_ACTION:
        raise ValueError(f"use the action {OWN_ACTION[subject]} for this setting")
    if "value" not in change:
        raise ValueError("no value was given")
    return (change, {}, []) if subject not in ("roles", "duties") else ({}, change, ["who may do what would change"])


ACTIONS = {
    "features": (_flag_parts, _flags_now, _flags_apply),
    "approval_mode": (_mode_parts, _mode_now, _mode_apply),
    "gate": (_gate_parts, _gate_now, _gate_apply),
    "stop_release": (_stop_parts, lambda store, cfg, subject, change: setting(store, "stop_switch"), _stop_apply),
    "proposal": (_proposal_parts, lambda store, cfg, subject, change: (store.get("proposals", subject) or {}).get("state"), _proposal_apply),
    "setting": (_setting_parts, lambda store, cfg, subject, change: setting(store, subject), _setting_apply),
    "erase": (lambda store, cfg, subject, change: ({}, dict(change), ["a person's records would be removed for good"]), lambda store, cfg, subject, change: None, _erase_apply),
}


def _written(reason: str) -> str:
    if len(str(reason or "").strip()) < MIN_REASON:
        raise ValueError(f"a written reason of at least {MIN_REASON} characters is required")
    return reason.strip()


def request(store, action: str, subject: str, change: dict, by: str, reason: str, cfg=None) -> dict:
    """Make a change, or ask for it.

    What makes Arbiter do less, or nothing riskier, is carried out at once. The rest waits for a second admin.
    Returns {"state", "request_id", "applied", "waiting", "why"}: `applied` when nothing waits, `waiting` when something
    does, `unknown_action` when nothing was done."""
    if action not in ACTIONS:
        return {"state": "unknown_action", "request_id": None}
    if not str(by or "").strip():
        raise ValueError("a change needs a named person")
    cfg = _cfg(cfg)
    parts, now, apply = ACTIONS[action]
    at_once, held, why = parts(store, cfg, subject, dict(change or {}))
    if held:
        _written(reason)
    note = {"reason": reason} if action in ("stop_release", "proposal") else {}
    if at_once:
        apply(store, cfg, subject, {**at_once, **note}, by)
    if not held:
        return {"state": "applied", "request_id": None, "applied": at_once, "waiting": {}, "why": []}
    if not two_person(cfg):
        _alone(store, by, "change.approve", f"{action}:{subject}".rstrip(":"), "; ".join(why))
        apply(store, cfg, subject, {**held, **note}, by)
        return {"state": "applied", "request_id": None, "applied": {**at_once, **held}, "waiting": {}, "why": why}
    rid, before = util.new_id("chg"), digest_of(now(store, cfg, subject, held))
    for r in store.select("change_requests", {"action": action, "subject": subject or "", "state": WAITING}):
        if r["change"] == held and r["before_digest"] == before and r["expires_at"] > util.iso():
            return {"state": WAITING, "request_id": r["request_id"], "applied": at_once, "waiting": held, "why": why}       # already asked for
    from datetime import timedelta
    store.insert("change_requests", {"request_id": rid, "action": action, "subject": subject or "", "change": held, "before_digest": before, "requested_by": by,
                                     "reason": privacy.staff_text(store, rid, by, reason), "state": WAITING, "decided_by": None, "decision_reason": None,
                                     "created_at": util.iso(), "expires_at": util.iso(util.now() + timedelta(days=REQUEST_DAYS)), "decided_at": None})
    activity(store, by, "change.requested", rid, {"action": action, "subject": subject or "", "change": held, "why": why})
    return {"state": WAITING, "request_id": rid, "applied": at_once, "waiting": held, "why": why}


def waiting(store, state: str | None = WAITING, limit: int = 100) -> list[dict]:
    """Requests, newest first. One that nobody decided in time is shown as expired."""
    rows = store.select("change_requests", {"state": state} if state else None, order="created_at desc", limit=limit)
    late = util.iso()
    return [{**r, "state": "expired" if r["state"] == WAITING and r["expires_at"] <= late else r["state"]} for r in rows]


def decide_request(store, request_id: str, by: str, approve: bool, reason: str, cfg=None) -> dict:
    """A second admin carries out a change or turns it down. The admin who asked may withdraw it, never approve it."""
    if approve is not True and approve is not False:
        raise ValueError("the decision must be approved or rejected")
    cfg = _cfg(cfg)
    r = store.get("change_requests", request_id)
    if r is None:
        raise ValueError("no such request")
    if r["state"] != WAITING:
        raise Moved(f"this request was already decided: {r['state']}" + (f" by {r['decided_by']}" if r["decided_by"] else ""))
    _written(reason)
    if approve:
        check(store, "change.approve", request_id, by, cfg)
    _, now, apply = ACTIONS[r["action"]]
    here = {"request_id": request_id, "state": WAITING}
    if r["expires_at"] <= util.iso():
        store.update("change_requests", here, {"state": "expired"})
        raise Moved("this request has expired: ask for the change again")
    if approve and digest_of(now(store, cfg, r["subject"], r["change"])) != r["before_digest"]:
        store.update("change_requests", here, {"state": "stale"})
        activity(store, by, "change.stale", request_id, {"action": r["action"]})
        raise Moved("what this request would change has changed since it was asked for: ask for it again")
    note = privacy.staff_text(store, request_id, by, reason)
    if not store.claim("change_requests", here, {"state": "approved" if approve else "rejected", "decided_by": by, "decision_reason": note, "decided_at": util.iso()}, "decision_reason"):
        r = store.get("change_requests", request_id)
        raise Moved(f"this request was already decided: {r['state']} by {r['decided_by']}")
    said = {"action": r["action"], "subject": r["subject"], "requested_by": r["requested_by"], "reason": note}
    activity(store, by, "change.approved" if approve else "change.rejected", request_id, said)
    if approve:
        try:
            apply(store, cfg, r["subject"], {**r["change"], **({"reason": note} if r["action"] in ("stop_release", "proposal") else {})}, by)
        except Exception as exc:
            store.update("change_requests", {"request_id": request_id}, {"state": "failed"})
            activity(store, by, "change.failed", request_id, {"action": r["action"], "error": type(exc).__name__})
            raise
        store.update("change_requests", {"request_id": request_id}, {"state": "applied"})
        activity(store, by, "change.applied", request_id, {"action": r["action"], "subject": r["subject"], "change": r["change"]})
    return store.get("change_requests", request_id)


# ---- proposals -----------------------------------------------------------------------------------------------------
def decide_proposal(store, cfg, proposal_id: str, by: str, approve: bool, reason: str) -> dict:
    """One decision per proposal, through a claim. `core/learning.py` runs the evaluation and carries the change out."""
    from core import learning
    if approve is not True and approve is not False:
        raise ValueError("the decision must be approved or rejected")
    if not privacy.NOTE.fullmatch(reason or ""):
        _written(reason)
    check(store, "proposal.decide", proposal_id, by, cfg)
    p = store.get("proposals", proposal_id)
    if not p or p["state"] != "proposed":
        raise Moved("this proposal is not waiting for a decision" + (f": {p['state']} by {p['decided_by']}" if p and p["decided_by"] else ""))
    note = privacy.staff_text(store, proposal_id, by, reason)
    token = util.new_id("dec")
    free = {"decided_by": None}
    if p["decided_by"] and (p["decided_at"] or "") < util.ago(minutes=15):
        free = {"decided_by": p["decided_by"], "reason": p["reason"]}       # whoever took it stopped half-way: it may be taken again
    if not store.claim("proposals", {"proposal_id": proposal_id, "state": "proposed", **free}, {"decided_by": by, "reason": token, "decided_at": util.iso()}, "reason"):
        p = store.get("proposals", proposal_id)
        raise Moved(f"this proposal was already decided by {p['decided_by']}")
    try:
        return learning.decide_proposal(store, cfg, proposal_id, by, approve, note)
    except BaseException:       # it failed its evaluation, or the store did: it waits again
        store.update("proposals", {"proposal_id": proposal_id, "state": "proposed", "reason": token}, {"decided_by": None, "reason": None, "decided_at": None})
        raise
