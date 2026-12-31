"""The approval desk. Nothing leaves Arbiter without passing here.

Two modes, chosen by an admin for each fix type:

  manual  a named person reads the draft and its proof, then approves or
          rejects with a written reason. The default for every fix type.
  auto    the fix passes by itself when it meets the admin's thresholds.
          Six conditions hold, and one regression or one overturned verdict
          returns that fix type to manual.
"""
from __future__ import annotations

import hashlib
import json
import time

from datetime import timedelta

from core import controls, util
from core.config import effective
from core.store import WriteConflict
from core.log import activity, set_setting, setting

PROVABLE = ("ontology_page", "agent_instruction", "clarification_rule")
DONE = ("handed_off", "watching", "confirmed")
TERMINAL = DONE + ("rejected", "reverted", "failed")
MIN_REASON = 10


class ApprovalError(ValueError):
    pass


DIGESTED = ("fix_id", "type", "title", "target", "draft", "patch", "proof")


def digest(fix: dict) -> str:
    """A fingerprint of everything a person approves. Any later change to one of these fields gives another."""
    body = json.dumps({k: fix.get(k) for k in DIGESTED}, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)
    return hashlib.sha256(body.encode()).hexdigest()


def type_policy(cfg, ftype: str) -> dict:
    return dict(cfg.get(f"approval.types.{ftype}") or {"mode": "manual", "min_confidence": 1.0, "needs_proof": True, "undoable": False})


def current_verdict(store, case_id: str) -> dict | None:
    rows = [v for v in store.select("verdicts", {"case_id": case_id}, order="created_at desc") if not v["superseded"]]
    return rows[0] if rows else None


def did_not_hold(store, case_id: str) -> list[dict]:
    """Fixes for the cause (not replies) that were sent for this case before it last reopened."""
    back = store.select("activity_log", {"action": "case.reopened", "subject": case_id}, order="time desc", limit=1)
    if not back:
        return []
    return [f for f in store.select("fixes", {"case_id": case_id, "state": ("in", list(DONE))}, order="handed_off_at asc")
            if f["type"] not in ("follow_up", "recall_notice", "reply", "explanation") and f["handed_off_at"] and f["handed_off_at"] < back[0]["time"]]


def auto_checks(store, cfg, fix: dict) -> list[dict]:
    """The six conditions of auto mode, each with what was measured."""
    policy = type_policy(cfg, fix["type"])
    verdict = current_verdict(store, fix["case_id"]) or {}
    proof = fix.get("proof") or {}
    checks = []

    on = cfg.flag("auto_mode") and policy.get("mode") == "auto" and not policy.get("suspended")
    if policy.get("unlock") and not policy.get("unlocked"):
        on = False
    why = ("auto mode is on for this fix type" if on else
           "suspended: " + str((policy.get("suspended") or {}).get("reason")) if policy.get("suspended") else
           "this fix type cannot be unsent and has not been unlocked by an admin" if policy.get("unlock") and not policy.get("unlocked") and policy.get("mode") == "auto" else
           "the auto mode master switch is off" if policy.get("mode") == "auto" else "this fix type is in manual mode")
    checks.append({"name": "policy", "ok": bool(on), "detail": why})

    if policy.get("needs_proof"):
        ok = proof.get("status") == "passed"
        f, bm = proof.get("failing") or {}, proof.get("benchmark") or {}
        detail = (f"failing questions {f.get('before_pass', 0)}→{f.get('after_pass', 0)} of {f.get('total', 0)} pass; "
                  f"benchmark regressions {bm.get('regressions', 0)}") if proof.get("status") in ("passed", "failed") else f"no proof: {proof.get('reason') or proof.get('status') or 'not run'}"
    elif fix["type"] == "reply":
        primaries = [x for x in store.select("fixes", {"case_id": fix["case_id"]}) if x["type"] in PROVABLE]
        ok = all((p.get("proof") or {}).get("status") == "passed" and p["state"] in DONE for p in primaries)
        detail = "the fix it reports has passed its proof and shipped" if ok else "the fix it reports has not passed its proof and shipped"
        if not primaries:
            ok, detail = True, "no behaviour-changing fix to wait for"
    else:
        ok, detail = True, "this type changes no behaviour, so no rerun applies"
    checks.append({"name": "proof_passed", "ok": bool(ok), "detail": detail})

    need = float(policy.get("min_confidence", 1.0))
    conf = float(verdict.get("confidence") or 0.0)
    settled = verdict.get("review_outcome") != "overturned" and bool(verdict)
    checks.append({"name": "confidence_met", "ok": conf >= need and settled,
                   "detail": f"verdict confidence {conf:.2f} against the admin's threshold {need:.2f}"})

    if policy.get("undoable"):
        tested = bool((setting(store, "rollback_tested", {}) or {}).get(fix["type"]))
        checks.append({"name": "undo_exists", "ok": tested, "detail": "rollback rehearsed for this fix type" if tested else "the rollback for this fix type has not been rehearsed"})
    else:
        unlocked = not policy.get("unlock") or bool(policy.get("unlocked"))
        checks.append({"name": "undo_exists", "ok": unlocked, "detail": "cannot be unsent; an admin unlocked it separately" if policy.get("unlock") and unlocked
                       else "cannot be unsent and is not unlocked" if not unlocked else "it informs and changes nothing, so there is nothing to roll back"})

    failed_before = did_not_hold(store, fix["case_id"])
    checks.append({"name": "first_attempt", "ok": not failed_before, "detail": f"{len(failed_before)} earlier fix(es) for this case did not hold, so a person decides" if failed_before
                   else "no earlier fix for this case failed"})
    checks.append({"name": "logged_like_a_person", "ok": True, "detail": "the policy, thresholds and evidence are written to the approvals table and the activity log"})
    return checks


def submit(store, cfg, platform, fix_id: str) -> dict:
    """Put a draft on the desk. In auto mode it may pass at once."""
    cfg = effective(cfg, store)
    fix = store.get("fixes", fix_id)
    policy = type_policy(cfg, fix["type"])
    checks = auto_checks(store, cfg, fix)
    mode = "auto" if checks[0]["ok"] else "manual"
    store.update("fixes", {"fix_id": fix_id}, {"state": "awaiting_approval", "mode": mode, "auto_checks": checks})
    fix = store.get("fixes", fix_id)
    activity(store, "desk", "fix.submitted", fix_id, {"type": fix["type"], "mode": mode})
    if mode == "auto" and all(c["ok"] for c in checks):
        _record(store, fix, "approved", "auto", "policy", None, {"thresholds": {"min_confidence": policy.get("min_confidence")}, "checks": checks})
        store.update("fixes", {"fix_id": fix_id}, {"state": "approved", "approver": "policy", "decided_at": util.iso(),
                                                   "reason": "Passed by admin policy: " + "; ".join(c["detail"] for c in checks[1:4])})
        activity(store, "desk", "fix.auto_approved", fix_id, {"type": fix["type"], "checks": checks})
        return handoff(store, cfg, platform, fix_id)
    return fix


def decide(store, cfg, platform, fix_id: str, approver: str, decision: str, reason: str) -> dict:
    """A named person approves or rejects, with a written reason."""
    cfg = effective(cfg, store)
    fix = store.get("fixes", fix_id)
    if fix is None:
        raise ApprovalError("no such fix")
    if fix["state"] != "awaiting_approval":
        raise ApprovalError(f"this draft is not waiting for approval (state: {fix['state']})")
    if decision not in ("approved", "rejected"):
        raise ApprovalError("decision must be approved or rejected")
    if not approver:
        raise ApprovalError("an approval needs a named person")
    if len((reason or "").strip()) < MIN_REASON:
        raise ApprovalError(f"a written reason of at least {MIN_REASON} characters is required")
    _record(store, fix, decision, "manual", approver, reason.strip(), None)
    store.update("fixes", {"fix_id": fix_id}, {"state": decision, "mode": "manual", "approver": approver,
                                               "reason": reason.strip(), "decided_at": util.iso()})
    activity(store, approver, f"fix.{decision}", fix_id, {"type": fix["type"], "reason": reason.strip()})
    if decision == "approved":
        return handoff(store, cfg, platform, fix_id)
    nudge(store, fix["case_id"])        # a rejection moves its case too: to a reviewer, or on to closing
    return store.get("fixes", fix_id)


def _record(store, fix, decision, mode, approver, reason, policy) -> None:
    verdict = current_verdict(store, fix["case_id"]) or {}
    store.insert("approvals", {
        "approval_id": util.new_id("apr"), "fix_id": fix["fix_id"], "case_id": fix["case_id"], "decision": decision,
        "mode": mode, "approver": approver, "reason": reason, "policy": policy,
        "shown": {"title": fix["title"], "type": fix["type"], "target": fix["target"], "draft_chars": len(fix["draft"] or ""),
                  "proof": fix.get("proof"), "verdict": verdict.get("verdict"), "confidence": verdict.get("confidence")},
        "time": util.iso(), "digest": digest(fix), "opened": None})


def handoff(store, cfg, platform, fix_id: str) -> dict:
    """Send an approved fix to its target. Waits while outbound is off or the stop switch is on."""
    cfg = effective(cfg, store)
    fix = store.get("fixes", fix_id)
    if fix["state"] != "approved":
        return fix
    if not cfg.flag("outbound") or controls.halted(store):
        return fix    # approved and held: it leaves when outbound is switched on
    if LEAVE_SENDING_TO_WORKERS:
        nudge(store, fix["case_id"])
        return fix    # the workers hold the connector addresses and send it at their next run
    # Claim before sending. Several workers see the same approved fix; only the one whose token lands on the row
    # sends it. Without this, switching outbound on with three workers running sent every held fix three times.
    token = util.new_id("send")
    tries = int((fix.get("undo") or {}).get("handoff_tries") or 0) + 1
    try:
        store.update("fixes", {"fix_id": fix_id, "state": "approved"}, {"state": "sending", "handoff_ref": token})
    except WriteConflict:
        return store.get("fixes", fix_id)
    fix = store.get("fixes", fix_id)
    if fix["state"] != "sending" or fix["handoff_ref"] != token:
        return fix
    case = store.get("cases", fix["case_id"])
    try:
        sent = platform.send(fix, case)
    except Exception as e:  # the connector failed: keep the approval, report the failure
        if type(e).__name__ == "LostLease":     # nothing was sent: give the claim back and stop
            store.update("fixes", {"fix_id": fix_id, "state": "sending", "handoff_ref": token}, {"state": "approved", "handoff_ref": None})
            raise
        store.update("fixes", {"fix_id": fix_id}, {"state": "failed", "handoff_ref": f"error: {type(e).__name__}",
                                                   "undo": {**(fix.get("undo") or {}), "handoff_tries": tries}})
        activity(store, "outbound", "fix.handoff_failed", fix_id, {"error": type(e).__name__, "tries": tries})
        if tries >= MAX_HANDOFF_TRIES:
            alert(store, "handoff_failed", f"A fix could not be sent after {tries} tries. Check the target, then send it again from the approval desk.", fix_id)
        return store.get("fixes", fix_id)
    # The target has it. Say so in the append-only log before anything else, so that if the next write fails the
    # fix is finished from this record and never sent a second time.
    activity(store, "outbound", "fix.sent", fix_id, {"ref": sent.get("ref"), "undo": sent.get("undo") or {}, "token": token})
    return _sent(store, cfg, fix, sent)


def _sent(store, cfg, fix, sent) -> dict:
    """Record a delivered fix and let its case move on. Safe to run twice."""
    fix_id = fix["fix_id"]
    values = {"state": "handed_off", "handoff_ref": sent.get("ref"), "handed_off_at": util.iso(),
              "undo": {**(fix.get("undo") or {}), **(sent.get("undo") or {})}}
    if fix["type"] in PROVABLE:
        values["state"] = "watching"
        values["watch_until"] = util.iso(util.now() + _days(cfg.threshold("watch_days", 14)))
    for attempt in (1, 2, 3):
        try:
            store.update("fixes", {"fix_id": fix_id, "state": "sending"}, values)
            break
        except Exception:
            if attempt == 3:
                raise                   # stays `sending`; release_held finishes it from the `fix.sent` record
            time.sleep(0.3 * attempt)
    activity(store, "outbound", "fix.handed_off", fix_id, {"type": fix["type"], "target": fix["target"], "ref": sent.get("ref"), "mode": fix["mode"]})
    if fix["type"] == "recall_notice":
        rid = (fix.get("undo") or {}).get("recall_id")
        if rid:
            store.update("recalls", {"recall_id": rid}, {"state": "notified", "signed_off_by": fix["approver"], "notified_at": util.iso()})
    nudge(store, fix["case_id"])
    return store.get("fixes", fix_id)


def nudge(store, case_id: str | None) -> None:
    """Something outside the case's own worker changed what the case is waiting for: have it worked again."""
    if not case_id or not store.get("cases", case_id):
        return
    store.update("cases", {"case_id": case_id}, {"updated_at": util.iso()})
    from core import queue
    queue.enqueue(store, "advance", case_id)


# Set by the app in a workspace. The app's identity is given no connector address and no token for the targets, so
# it never sends: an approval is recorded at once and a worker sends it, once, at its next run (every 15 minutes).
LEAVE_SENDING_TO_WORKERS = False
MAX_HANDOFF_TRIES = 3
SENDING_TIMEOUT_MINUTES = 15


def retry_handoff(store, cfg, platform, fix_id: str, by: str) -> dict:
    """A person sends a failed or interrupted fix again."""
    fix = store.get("fixes", fix_id)
    if not fix or fix["state"] != "failed":
        raise ValueError("only a fix whose hand-off failed can be sent again")
    store.update("fixes", {"fix_id": fix_id, "state": "failed"}, {"state": "approved", "undo": {**(fix.get("undo") or {}), "handoff_tries": 0}})
    activity(store, by, "fix.handoff_retried", fix_id, {})
    return handoff(store, cfg, platform, fix_id)


def release_held(store, cfg, platform) -> int:
    """Approved fixes that waited for outbound to be switched on, and failed sends that may be tried again."""
    n, cfg = 0, effective(cfg, store)
    if cfg.flag("outbound") and not controls.halted(store):
        for fix in store.select("fixes", {"state": "failed"}):
            tries = int((fix.get("undo") or {}).get("handoff_tries") or 0)
            if str(fix["handoff_ref"] or "").startswith("error:") and 0 < tries < MAX_HANDOFF_TRIES:
                try:
                    store.update("fixes", {"fix_id": fix["fix_id"], "state": "failed"}, {"state": "approved"})
                except WriteConflict:
                    pass
        # A send that was claimed and never finished: the worker died in the middle. Whether the target received
        # it is unknown, so it is not sent again automatically. A person checks the target and retries.
        cutoff = util.iso(util.now() - timedelta(minutes=SENDING_TIMEOUT_MINUTES))
        for fix in store.select("fixes", {"state": "sending"}):
            claimed = (fix.get("undo") or {}).get("sending_since")
            if not claimed:
                store.update("fixes", {"fix_id": fix["fix_id"], "state": "sending"}, {"undo": {**(fix.get("undo") or {}), "sending_since": util.iso()}})
            elif claimed < cutoff:
                landed = [a for a in store.select("activity_log", {"action": "fix.sent", "subject": fix["fix_id"]}) if (a["detail"] or {}).get("token") == fix["handoff_ref"]]
                if landed:              # it was delivered and only the bookkeeping was lost: finish it, do not ask anyone to resend
                    _sent(store, cfg, fix, {"ref": landed[0]["detail"].get("ref"), "undo": landed[0]["detail"].get("undo") or {}})
                    continue
                store.update("fixes", {"fix_id": fix["fix_id"], "state": "sending"}, {"state": "failed", "handoff_ref": "interrupted"})
                activity(store, "outbound", "fix.handoff_interrupted", fix["fix_id"], {"since": claimed})
                alert(store, "handoff_interrupted", "A fix was being sent when its worker stopped. Check whether the target received it, then retry it from the case.", fix["fix_id"])
    for fix in store.select("fixes", {"state": "approved"}):
        if handoff(store, cfg, platform, fix["fix_id"])["state"] != "approved":
            n += 1
    return n


def rollback(store, cfg, platform, fix_id: str, by: str, reason: str) -> dict:
    fix = store.get("fixes", fix_id)
    if fix["state"] not in DONE:
        raise ApprovalError("only a shipped fix can be rolled back")
    if not type_policy(effective(cfg, store), fix["type"]).get("undoable"):
        raise ApprovalError("this fix type cannot be undone once sent")
    try:
        undone = bool(platform.undo(fix))
    except Exception:
        undone = False
    # Arbiter can only undo what its connector can undo. Where it cannot, the rollback is still recorded, and the
    # person is told plainly that the change must be undone at the target by hand.
    store.update("fixes", {"fix_id": fix_id}, {"state": "reverted", "undo": {**(fix.get("undo") or {}), "undone_at_target": undone}})
    activity(store, by, "fix.rolled_back", fix_id, {"reason": reason, "undone_at_target": undone})
    case = store.get("cases", fix["case_id"])
    if case and case["state"] in ("prove", "close", "learn"):       # the problem is open again: a person decides what follows
        from board.cases import set_state
        set_state(store, case["case_id"], "review", by, note="a shipped fix was rolled back", closed_at=None)
    return {**store.get("fixes", fix_id), "undone_at_target": undone}


# ---- admin: modes, thresholds, suspension ----------------------------------------
def set_mode(store, cfg, ftype: str, by: str, mode: str | None = None, min_confidence: float | None = None,
             unlocked: bool | None = None) -> dict:
    """An admin sets the mode for one fix type. Recorded in the activity log."""
    cfg = effective(cfg, store)
    if ftype not in (cfg.get("approval.types") or {}):
        raise ApprovalError("unknown fix type")
    policy = type_policy(cfg, ftype)
    if unlocked is not None:
        if not policy.get("unlock"):
            raise ApprovalError("this fix type needs no unlock")
        policy["unlocked"] = bool(unlocked)
        if not unlocked:
            policy["mode"] = "manual"
    if min_confidence is not None:
        if not 0.5 <= float(min_confidence) <= 1.0:
            raise ApprovalError("the confidence threshold must be between 0.5 and 1.0")
        policy["min_confidence"] = float(min_confidence)
    if mode is not None:
        if mode not in ("manual", "auto"):
            raise ApprovalError("mode must be manual or auto")
        if mode == "auto" and policy.get("unlock") and not policy.get("unlocked"):
            raise ApprovalError("this fix type cannot be unsent: unlock it separately before choosing auto")
        policy["mode"] = mode
        if mode == "auto":
            policy.pop("suspended", None)
    over = setting(store, "approval", {}) or {}
    over.setdefault("types", {})[ftype] = policy
    set_setting(store, "approval", over, by)
    activity(store, by, "approval.mode_set", ftype, {"mode": policy["mode"], "min_confidence": policy["min_confidence"], "unlocked": policy.get("unlocked")})
    return policy


def suspend(store, cfg, ftype: str, reason: str, subject: str = "") -> bool:
    """Self-suspension: one regression or one overturned verdict returns a fix type to manual."""
    cfg = effective(cfg, store)
    policy = type_policy(cfg, ftype)
    if policy.get("mode") != "auto":
        return False
    policy["mode"] = "manual"
    policy["suspended"] = {"reason": reason, "at": util.iso(), "subject": subject}
    over = setting(store, "approval", {}) or {}
    over.setdefault("types", {})[ftype] = policy
    set_setting(store, "approval", over, "arbiter")
    alert(store, "auto_suspended", f"Auto mode for {ftype.replace('_', ' ')} returned to manual: {reason}", subject)
    activity(store, "arbiter", "approval.auto_suspended", ftype, {"reason": reason, "subject": subject})
    return True


def suspend_for_case(store, cfg, case_id: str, reason: str) -> list[str]:
    hit = []
    for fix in store.select("fixes", {"case_id": case_id}):
        if fix["mode"] == "auto" and suspend(store, cfg, fix["type"], reason, case_id):
            hit.append(fix["type"])
    return hit


def alert(store, kind: str, message: str, subject: str = "") -> None:
    """One row per alert, so alerts raised at the same moment by different workers are all kept."""
    store.insert("alerts", {"alert_id": util.new_id("alert"), "kind": kind, "message": message, "subject": subject, "time": util.iso(), "seen": False, "seen_by": None})
    import logging
    logging.getLogger("arbiter").warning("alert %s: %s [%s]", kind, message, subject)


def alerts(store, limit: int = 100, unseen: bool = False) -> list[dict]:
    rows = store.select("alerts", {"seen": False} if unseen else None, order="time desc", limit=limit)
    return [{"id": a["alert_id"], **{k: a[k] for k in ("kind", "message", "subject", "time", "seen")}} for a in rows]


def alerts_seen(store, by: str) -> int:
    rows = store.select("alerts", {"seen": False}, columns=["alert_id"])
    if rows:
        store.update("alerts", {"seen": False}, {"seen": True, "seen_by": by})
        activity(store, by, "alerts.seen", "", {"count": len(rows)})
    return len(rows)


def rehearse_rollback(store, cfg, platform, ftype: str, by: str) -> bool:
    """Prove that a fix type can be undone, on a throw-away fix. Condition three of auto mode."""
    probe = {"fix_id": util.new_id("probe"), "type": ftype, "undo": {}, "title": "rollback rehearsal", "draft": "", "target": ""}
    ok = bool(type_policy(effective(cfg, store), ftype).get("undoable")) and bool(platform.undo(probe))
    tested = setting(store, "rollback_tested", {}) or {}
    tested[ftype] = ok
    set_setting(store, "rollback_tested", tested, by)
    activity(store, by, "approval.rollback_rehearsed", ftype, {"ok": ok})
    return ok


def earned_autonomy(store, cfg) -> list[dict]:
    """Which fix types have a long clean record. A recommendation only: the admin decides."""
    cfg = effective(cfg, store)
    need = int(cfg.threshold("earned_autonomy_clean_runs", 20))
    overturned = {v["case_id"] for v in store.select("verdicts", {"review_outcome": "overturned"})}
    out = []
    for ftype in cfg.get("approval.types") or {}:
        policy = type_policy(cfg, ftype)
        fixes = sorted(store.select("fixes", {"type": ftype}), key=lambda f: f["decided_at"] or "", reverse=True)
        clean = 0
        for f in fixes:
            if f["state"] in ("rejected", "reverted", "failed") or f["case_id"] in overturned or (f.get("watch_result") or {}).get("helped") is False:
                break
            if f["state"] in DONE or f["state"] == "approved":
                clean += 1
        out.append({"type": ftype, "mode": policy.get("mode"), "clean_run": clean, "needed": need, "min_confidence": policy.get("min_confidence"),
                    "needs_proof": bool(policy.get("needs_proof")), "undoable": bool(policy.get("undoable")),
                    "unlock": bool(policy.get("unlock")), "unlocked": bool(policy.get("unlocked")), "suspended": policy.get("suspended"),
                    "rollback_tested": bool((setting(store, "rollback_tested", {}) or {}).get(ftype)),
                    "recommended": policy.get("mode") == "manual" and clean >= need and not policy.get("suspended")})
    return out


def _days(n):
    from datetime import timedelta
    return timedelta(days=float(n))
