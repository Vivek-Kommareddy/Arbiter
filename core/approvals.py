"""The approval desk. Nothing leaves Arbiter without passing here.

Two modes, chosen by an admin for each fix type:

  manual  a named person reads the draft and its proof, then approves or
          rejects with a written reason. The default for every fix type.
  auto    the fix passes by itself when it meets the admin's thresholds.
          Six conditions hold, and one regression or one overturned verdict
          returns that fix type to manual.

A decision is a claim on the row (`store.claim`): of two people who decide at the same moment one succeeds and the
other is told who did. The decision is about one exact text, by its digest. That digest is checked again just before
sending, so a text that differs from the one approved never leaves.
"""
from __future__ import annotations

import hashlib
import json
import time

from datetime import timedelta

from board.schema import DECISIONS
from core import controls, duties, privacy, truth, util
from core.config import effective
from core.store import WriteConflict
from core.log import activity, change_setting, setting

PROVABLE = ("ontology_page", "agent_instruction", "clarification_rule")
DONE = ("handed_off", "watching", "confirmed")
TERMINAL = DONE + ("rejected", "reverted", "failed")
MIN_REASON = 10


# Why a draft is sent back for another draft instead of being refused. Closed: the reason in words is written beside it.
SENT_BACK = ("wrong_target", "unclear_wording", "figure_not_supported", "too_broad", "proof_too_weak", "verdict_in_doubt", "overlaps_another_fix")


class ApprovalError(ValueError):
    pass


class AlreadyDecided(ApprovalError, duties.Moved):
    """Somebody else decided first, or the text is no longer the one that was read."""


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
    back = [a for a in store.select("activity_log", {"action": "case.reopened", "subject": case_id}, order="time desc") if not (a["detail"] or {}).get("by_a_person")]
    if not back:        # a person who reopened it corrected the verdict or the draft: that says nothing about whether a fix held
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
    unlocked = policy.get("unlocked") is True
    if policy.get("unlock") and not unlocked:
        on = False
    why = ("auto mode is on for this fix type" if on else
           "suspended: " + str((policy.get("suspended") or {}).get("reason")) if policy.get("suspended") else
           "this fix type cannot be unsent and has not been unlocked by an admin" if policy.get("unlock") and not unlocked and policy.get("mode") == "auto" else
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
        tested = (setting(store, "rollback_tested", {}) or {}).get(fix["type"]) is True
        checks.append({"name": "undo_exists", "ok": tested, "detail": "rollback rehearsed for this fix type" if tested else "the rollback for this fix type has not been rehearsed"})
    else:
        unlocked = not policy.get("unlock") or unlocked
        checks.append({"name": "undo_exists", "ok": unlocked, "detail": "cannot be unsent; an admin unlocked it separately" if policy.get("unlock") and unlocked
                       else "cannot be unsent and is not unlocked" if not unlocked else "it informs and changes nothing, so there is nothing to roll back"})

    failed_before = did_not_hold(store, fix["case_id"])
    checks.append({"name": "first_attempt", "ok": not failed_before, "detail": f"{len(failed_before)} earlier fix(es) for this case did not hold, so a person decides" if failed_before
                   else "no earlier fix for this case failed"})
    checks.append({"name": "logged_like_a_person", "ok": True, "detail": "the policy, thresholds and evidence are written to the approvals table and the activity log"})
    return checks


HARD = {"EMAIL", "IP", "CARD", "SSN", "IBAN", "DOB", "ID", "PHONE", "ADDRESS", "POSTCODE", "NAME", "NUMBER"}


def identifiers(text: str | None) -> list[str]:
    """What in a draft identifies a person. Unknown capitalised words are not counted: asset and metric names look like that."""
    return [label for _, _, label in privacy._spans(text or "") if label in HARD]


def submit(store, cfg, platform, fix_id: str) -> dict:
    """Put a draft on the desk. In auto mode it may pass at once."""
    cfg = effective(cfg, store)
    fix = store.get("fixes", fix_id)
    if fix["state"] not in ("drafted", "awaiting_approval"):
        return fix                  # somebody has decided on it already: it does not come back to the desk
    policy = type_policy(cfg, fix["type"])
    clean = {k: privacy.redact(fix[k]) for k in ("title", "draft") if identifiers(fix[k])}      # before anyone reads it, so what is approved is what is sent
    fix = {**fix, **clean}
    checks = auto_checks(store, cfg, fix)
    # A text that changed under Arbiter's hands is read by a person: the policy never passes it a second time.
    changed = (fix["state"] == "awaiting_approval" and fix["digest"] and fix["digest"] != digest(fix)) or store.count("activity_log", {"action": "fix.not_sent", "subject": fix_id})
    mode = "auto" if checks[0]["ok"] and not changed else "manual"
    store.update("fixes", {"fix_id": fix_id, "state": fix["state"]}, {**clean, "state": "awaiting_approval", "mode": mode, "auto_checks": checks, "digest": digest(fix)})
    fix = store.get("fixes", fix_id)
    if fix["state"] != "awaiting_approval":
        return fix
    activity(store, "desk", "fix.submitted", fix_id, {"type": fix["type"], "mode": mode, "digest": fix["digest"]})
    if mode == "auto" and all(c["ok"] for c in checks):
        if _settle(store, fix, "approved", "auto", "policy", "Passed by admin policy: " + "; ".join(c["detail"] for c in checks[1:4]),
                   {"thresholds": {"min_confidence": policy.get("min_confidence")}, "checks": checks}):
            activity(store, "desk", "fix.auto_approved", fix_id, {"type": fix["type"], "checks": checks})
        return handoff(store, cfg, platform, fix_id)
    return fix


def decide(store, cfg, platform, fix_id: str, approver: str, decision: str, reason: str, digest_seen: str | None = None,
           sent_back: str | None = None, opened: list | None = None) -> dict:
    """A named person approves a draft, refuses it, or sends it back for another draft, with a written reason.

    `digest_seen` is the digest of the text the person had in front of them. When it is not the digest of the draft as
    it is stored now, nothing is decided. `sent_back` is why it goes back, from SENT_BACK."""
    cfg = effective(cfg, store)
    fix = store.get("fixes", fix_id)
    if fix is None:
        raise ApprovalError("no such fix")
    if fix["state"] != "awaiting_approval":
        raise AlreadyDecided(f"this draft is not waiting for approval (state: {fix['state']})" + (f": decided by {fix['approver']}" if fix["approver"] else ""))
    if decision not in DECISIONS:
        raise ApprovalError("decision must be " + ", ".join(DECISIONS[:-1]) + " or " + DECISIONS[-1])
    if (decision == "sent_back") != (sent_back is not None) or (sent_back is not None and sent_back not in SENT_BACK):
        raise ApprovalError("a draft is sent back for one of these reasons: " + ", ".join(SENT_BACK))
    if not str(approver or "").strip():
        raise ApprovalError("an approval needs a named person")
    if len((reason or "").strip()) < MIN_REASON:
        raise ApprovalError(f"a written reason of at least {MIN_REASON} characters is required")
    if digest_seen is not None and digest_seen != digest(fix):
        raise AlreadyDecided("the draft has changed since you opened it: read it again before you decide")
    duties.check(store, "fix.decide", fix_id, approver, cfg)
    note = privacy.staff_text(store, fix_id, approver, reason)
    if not _settle(store, fix, decision, "manual", approver, note, {"sent_back": sent_back} if sent_back else None, opened):
        now = store.get("fixes", fix_id)
        if now["state"] == "awaiting_approval":
            raise AlreadyDecided("the draft changed while you were deciding: read it again before you decide")
        raise AlreadyDecided(f"this draft was already decided by {now['approver'] or 'somebody else'} (state: {now['state']})")
    activity(store, approver, f"fix.{decision}", fix_id, {"type": fix["type"], "reason": note, "digest": digest(fix), "approval_id": store.get("fixes", fix_id)["decision_token"],
                                                          **({"sent_back": sent_back} if sent_back else {})})
    if decision == "approved":
        return handoff(store, cfg, platform, fix_id)
    if decision == "sent_back":
        from board.cases import set_state
        case = store.get("cases", fix["case_id"])
        if case and case["state"] in ("act", "prove"):          # a reviewer confirms or corrects the verdict, and the case is drafted again
            set_state(store, fix["case_id"], "review", approver, note=f"a draft was sent back: {sent_back.replace('_', ' ')}")
    nudge(store, fix["case_id"])        # a refusal moves its case too: to a reviewer, or on to closing
    return store.get("fixes", fix_id)


def _settle(store, fix, decision, mode, approver, reason, policy=None, opened=None) -> bool:
    """Take the decision for exactly this text, once. False when somebody else decided, or the text moved, first."""
    token = util.new_id("apr")
    state = "approved" if decision == "approved" else "rejected"
    said = reason if decision != "sent_back" else f"sent back ({policy['sent_back']}): {reason}"
    here = {"fix_id": fix["fix_id"], "state": "awaiting_approval", **{k: fix[k] for k in ("type", "title", "target", "draft", "patch", "proof")}}
    if not store.claim("fixes", here, {"state": state, "mode": mode, "approver": approver, "reason": said, "decided_at": util.iso(), "decision_token": token,
                                       "digest": digest(fix)}, "decision_token"):
        return False
    _record(store, fix, decision, mode, approver, reason, policy, token, opened)
    return True


def _record(store, fix, decision, mode, approver, reason, policy, approval_id, opened=None) -> None:
    """What was decided, by whom, on which text. The row's id is the token on the fix, so it is written once."""
    verdict = current_verdict(store, fix["case_id"]) or {}
    store.insert_absent("approvals", [{
        "approval_id": approval_id, "fix_id": fix["fix_id"], "case_id": fix["case_id"], "decision": decision,
        "mode": mode, "approver": approver, "reason": reason, "policy": policy,
        # The digest stands for the text. The text itself stays on the fix: this table can never be erased from.
        "shown": {"type": fix["type"], "target": fix["target"], "draft_chars": len(fix["draft"] or ""),
                  "proof": {k: v for k, v in (fix.get("proof") or {}).items() if k in ("status", "reason", "failing", "benchmark")}, "verdict": verdict.get("verdict"), "confidence": verdict.get("confidence")},
        "time": util.iso(), "digest": digest(fix), "opened": opened}])


def may_leave(store, fix: dict) -> str | None:
    """Why an approved fix may not be sent after all, or None. The text must be the approved one, letter for letter."""
    token = fix.get("decision_token")
    row = store.get("approvals", token) if token else None
    if row is None:
        if not token or not fix.get("digest"):
            return "no approval is on record for it"
        if fix["digest"] != digest(fix):
            return "its text is not the text that was approved"
        # The decision was taken and its record was lost on the way: the fix's own row says who, when and on which text.
        _record(store, fix, "approved", fix["mode"], fix["approver"], fix["reason"], {"written_later": True}, token)
    elif row["fix_id"] != fix["fix_id"] or row["decision"] != "approved":
        return "no approval is on record for it"
    elif row["digest"] != digest(fix):
        return "its text is not the text that was approved"
    if identifiers(fix["title"]) or identifiers(fix["draft"]):
        return "its text holds something that identifies a person"
    if fix["type"] in ("reply", "explanation") and truth.check(fix["draft"], facts(store, fix)) is False:
        return "what it says is not true now"
    return None


def facts(store, fix: dict) -> dict:
    """What a reply may be checked against at the moment it would be sent."""
    others = store.select("fixes", {"case_id": fix["case_id"]}, order="created_at asc")
    return {"fix": fix, "case": store.get("cases", fix["case_id"]), "verdict": current_verdict(store, fix["case_id"]), "fixes": [f for f in others if f["fix_id"] != fix["fix_id"]],
            "recalls": store.select("recalls", {"case_id": fix["case_id"]})}


def _back_to_the_desk(store, fix: dict, state: str, why: str) -> dict:
    """An approved fix that may not leave. Its approval no longer counts: a person reads it again and decides again."""
    here = {"fix_id": fix["fix_id"], "state": state, "decision_token": fix["decision_token"]}
    if store.claim("fixes", here, {"state": "awaiting_approval", "mode": "manual", "decision_token": None, "approver": None, "reason": None, "decided_at": None, "handoff_ref": None,
                                   "digest": digest(fix)}, "handoff_ref"):
        activity(store, "outbound", "fix.not_sent", fix["fix_id"], {"why": why, "digest": digest(fix)})
        alert(store, "approval_text_changed", f"An approved fix was not sent: {why}. It is back at the approval desk and needs a new decision.", fix["fix_id"])
        nudge(store, fix["case_id"])
    return store.get("fixes", fix["fix_id"])


SURE = ("NotConfigured", "ConnectionRefusedError", "ConnectionError", "gaierror")


def _never_arrived(exc: BaseException) -> bool:
    """Whether a failed send is known not to have reached its target. Anything else, a timeout above all, may have been
    delivered: nobody but a person who looks at the target can tell."""
    if hasattr(exc, "code") and isinstance(exc.code, int):              # the target answered, and refused
        return 400 <= exc.code < 500 and exc.code != 408
    if type(exc).__name__ == "Unavailable":
        return str(exc) in ("HTTP 429", "HTTP 503")                     # turned away at the door
    return type(exc).__name__ in SURE


def handoff(store, cfg, platform, fix_id: str) -> dict:
    """Send an approved fix to its target. Waits while outbound is off or the stop switch is on."""
    cfg = effective(cfg, store)
    fix = store.get("fixes", fix_id)
    if fix["state"] != "approved":
        return fix
    if not cfg.flag("outbound") or controls.halted(store):
        return fix    # approved and held: it leaves when outbound is switched on
    why = may_leave(store, fix)
    if why:
        return _back_to_the_desk(store, fix, "approved", why)
    if LEAVE_SENDING_TO_WORKERS:
        nudge(store, fix["case_id"])
        return fix    # the workers hold the connector addresses and send it at their next run
    # Claim before sending. Several workers see the same approved fix; only the one whose token lands on the row
    # sends it. Without this, switching outbound on with three workers running sent every held fix three times.
    token = util.new_id("send")
    tries = int((fix.get("undo") or {}).get("handoff_tries") or 0) + 1
    try:
        mine = store.claim("fixes", {"fix_id": fix_id, "state": "approved", "decision_token": fix["decision_token"]}, {"state": "sending", "handoff_ref": token}, "handoff_ref")
    except WriteConflict:
        mine = False
    fix = store.get("fixes", fix_id)
    if not mine:
        return fix
    # The row is read again after the claim, and this copy is what is sent: a change made in between is found here.
    why = may_leave(store, fix) if fix["state"] == "sending" else None
    if why:
        return _back_to_the_desk(store, fix, "sending", why)
    if controls.halted(store):          # the stop switch was pressed while this fix was being claimed
        store.update("fixes", {"fix_id": fix_id, "state": "sending", "handoff_ref": token}, {"state": "approved", "handoff_ref": None})
        return store.get("fixes", fix_id)
    case = store.get("cases", fix["case_id"])
    try:
        sent = platform.send(fix, case)
    except Exception as e:  # the connector failed: keep the approval, report the failure
        if type(e).__name__ == "LostLease":     # nothing was sent: give the claim back and stop
            store.update("fixes", {"fix_id": fix_id, "state": "sending", "handoff_ref": token}, {"state": "approved", "handoff_ref": None})
            raise
        if not _never_arrived(e):
            return _look_at_the_target(store, fix, type(e).__name__)
        store.update("fixes", {"fix_id": fix_id, "state": "sending", "handoff_ref": token}, {"state": "failed", "handoff_ref": f"error: {type(e).__name__}",
                                                                                             "undo": {**(fix.get("undo") or {}), "handoff_tries": tries}})
        activity(store, "outbound", "fix.handoff_failed", fix_id, {"error": type(e).__name__, "tries": tries})
        if tries >= MAX_HANDOFF_TRIES:
            alert(store, "handoff_failed", f"A fix could not be sent after {tries} tries. Check the target, then send it again from the approval desk.", fix_id)
        return store.get("fixes", fix_id)
    # The target has it. Say so in the append-only log before anything else, so that if the next write fails the
    # fix is finished from this record and never sent a second time.
    activity(store, "outbound", "fix.sent", fix_id, {"ref": sent.get("ref"), "undo": sent.get("undo") or {}, "token": token, "digest": digest(fix), "approval_id": fix["decision_token"]})
    return _sent(store, cfg, fix, sent)


def _look_at_the_target(store, fix: dict, error: str) -> dict:
    """The send ended without an answer. It may have arrived, so nothing sends it again: a person looks and says."""
    fix_id = fix["fix_id"]
    store.update("fixes", {"fix_id": fix_id, "state": "sending", "handoff_ref": fix["handoff_ref"]}, {"state": "check_at_target"})
    activity(store, "outbound", "fix.handoff_interrupted", fix_id, {"error": error, "token": fix["handoff_ref"]})
    alert(store, "handoff_interrupted", "A fix was sent and no answer came back. Check whether the target received it, then say so on the fix.", fix_id)
    return store.get("fixes", fix_id)


def at_target(store, cfg, platform, fix_id: str, by: str, found: bool, reason: str) -> dict:
    """A person looked at the target. Found: the fix is finished as sent. Not found: it is sent again, by their decision."""
    fix = store.get("fixes", fix_id)
    if found is not True and found is not False:
        raise ApprovalError("say whether the fix is at the target: true or false")
    if len((reason or "").strip()) < MIN_REASON:
        raise ApprovalError(f"a written reason of at least {MIN_REASON} characters is required")
    if not fix or not (fix["state"] == "check_at_target" or (fix["state"] == "failed" and fix["handoff_ref"] == "interrupted")):
        raise AlreadyDecided("only a fix whose delivery is in doubt can be settled this way")
    note, was = privacy.staff_text(store, fix_id, by, reason), fix["state"]
    if not found:
        return retry_handoff(store, cfg, platform, fix_id, by, note)
    token = util.new_id("send")
    if not store.claim("fixes", {"fix_id": fix_id, "state": was}, {"state": "sending", "handoff_ref": token}, "handoff_ref"):
        raise AlreadyDecided("somebody else settled this fix first")
    activity(store, by, "fix.found_at_target", fix_id, {"reason": note})
    return _sent(store, effective(cfg, store), store.get("fixes", fix_id), {"ref": "found at the target by a person", "undo": {}})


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


def retry_handoff(store, cfg, platform, fix_id: str, by: str, reason: str = "") -> dict:
    """A person sends a failed or interrupted fix again."""
    fix = store.get("fixes", fix_id)
    if not fix or fix["state"] not in ("failed", "check_at_target"):
        raise ValueError("only a fix whose hand-off failed can be sent again")
    undo = {k: v for k, v in (fix.get("undo") or {}).items() if k != "sending_since"}
    if not store.claim("fixes", {"fix_id": fix_id, "state": fix["state"], "handoff_ref": fix["handoff_ref"]}, {"state": "approved", "undo": {**undo, "handoff_tries": 0}}, "handoff_ref"):
        raise AlreadyDecided("somebody else sent this fix again first")
    activity(store, by, "fix.handoff_retried", fix_id, {"reason": privacy.staff_text(store, fix_id, by, reason)} if reason else {})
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
    if not fix or fix["state"] not in DONE:
        raise ApprovalError("only a shipped fix can be rolled back")
    if not type_policy(effective(cfg, store), fix["type"]).get("undoable"):
        raise ApprovalError("this fix type cannot be undone once sent")
    try:
        undone = bool(platform.undo(fix))
    except Exception:
        undone = False
    reason = privacy.staff_text(store, fix_id, by, reason)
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
def check_mode(policy: dict, change: dict) -> None:
    """Refuse a change that makes no sense for this fix type, or whose values are not plain ones."""
    unlocked, floor, mode = change.get("unlocked"), change.get("min_confidence"), change.get("mode")
    if unlocked is not None:
        if unlocked is not True and unlocked is not False:
            raise ApprovalError("unlocked takes true or false and nothing else")
        if not policy.get("unlock"):
            raise ApprovalError("this fix type needs no unlock")
    if floor is not None and (isinstance(floor, bool) or not isinstance(floor, (int, float)) or not 0.5 <= floor <= 1.0):
        raise ApprovalError("the confidence threshold must be between 0.5 and 1.0")
    if mode is not None and mode not in ("manual", "auto"):
        raise ApprovalError("mode must be manual or auto")
    if mode == "auto" and policy.get("unlock") and (unlocked is False or (unlocked is None and policy.get("unlocked") is not True)):
        raise ApprovalError("this fix type cannot be unsent: unlock it separately before choosing auto")


def _change_policy(store, cfg, ftype: str, change, by: str) -> dict:
    """Change one fix type's policy from its present value, so that two changes at once both land."""
    out = {}

    def put(old):
        old = dict(old or {})
        policy = {**(cfg.get(f"approval.types.{ftype}") or {}), **((old.get("types") or {}).get(ftype) or {})}
        out["policy"] = change(policy)
        return {**old, "types": {**(old.get("types") or {}), ftype: out["policy"]}}
    change_setting(store, "approval", put, by)
    return out["policy"]


def set_mode(store, cfg, ftype: str, by: str, mode: str | None = None, min_confidence: float | None = None,
             unlocked: bool | None = None) -> dict:
    """Set the mode for one fix type. Recorded in the activity log. Which changes need a second admin is decided
    before this, in core/duties.py."""
    cfg = effective(cfg, store)
    if ftype not in (cfg.get("approval.types") or {}):
        raise ApprovalError("unknown fix type")

    def change(policy):
        check_mode(policy, {"mode": mode, "min_confidence": min_confidence, "unlocked": unlocked})
        if unlocked is not None:
            policy["unlocked"] = unlocked
            if not unlocked:
                policy["mode"] = "manual"
        if min_confidence is not None:
            policy["min_confidence"] = float(min_confidence)
        if mode is not None:
            policy["mode"] = mode
            if mode == "auto":
                policy.pop("suspended", None)
        return policy
    policy = _change_policy(store, cfg, ftype, change, by)
    activity(store, by, "approval.mode_set", ftype, {"mode": policy["mode"], "min_confidence": policy["min_confidence"], "unlocked": policy.get("unlocked")})
    return policy


def suspend(store, cfg, ftype: str, reason: str, subject: str = "") -> bool:
    """Self-suspension: one regression or one overturned verdict returns a fix type to manual."""
    cfg = effective(cfg, store)
    if type_policy(cfg, ftype).get("mode") != "auto":
        return False
    _change_policy(store, cfg, ftype, lambda policy: {**policy, "mode": "manual", "suspended": {"reason": reason, "at": util.iso(), "subject": subject}}, "arbiter")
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
    change_setting(store, "rollback_tested", lambda old: {**(old or {}), ftype: ok}, by)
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
                    "unlock": bool(policy.get("unlock")), "unlocked": policy.get("unlocked") is True, "suspended": policy.get("suspended"),
                    "rollback_tested": (setting(store, "rollback_tested", {}) or {}).get(ftype) is True,
                    "recommended": policy.get("mode") == "manual" and clean >= need and not policy.get("suspended")})
    return out


def _days(n):
    from datetime import timedelta
    return timedelta(days=float(n))
