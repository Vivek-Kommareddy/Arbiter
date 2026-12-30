"""The approval desk. Nothing leaves Arbiter without passing here.

Two modes, chosen by an admin for each fix type:

  manual  a named person reads the draft and its proof, then approves or
          rejects with a written reason. The default for every fix type.
  auto    the fix passes by itself when it meets the admin's thresholds.
          Five conditions hold, and one regression or one overturned verdict
          returns that fix type to manual.
"""
from __future__ import annotations

from core import controls, util
from core.config import effective
from core.log import activity, set_setting, setting

PROVABLE = ("ontology_page", "agent_instruction", "clarification_rule")
DONE = ("handed_off", "watching", "confirmed")
TERMINAL = DONE + ("rejected", "reverted", "failed")
MIN_REASON = 10


class ApprovalError(ValueError):
    pass


def type_policy(cfg, ftype: str) -> dict:
    return dict(cfg.get(f"approval.types.{ftype}") or {"mode": "manual", "min_confidence": 1.0, "needs_proof": True, "undoable": False})


def current_verdict(store, case_id: str) -> dict | None:
    rows = [v for v in store.select("verdicts", {"case_id": case_id}, order="created_at desc") if not v["superseded"]]
    return rows[0] if rows else None


def auto_checks(store, cfg, fix: dict) -> list[dict]:
    """The five conditions of auto mode, each with what was measured."""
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
    return store.get("fixes", fix_id)


def _record(store, fix, decision, mode, approver, reason, policy) -> None:
    verdict = current_verdict(store, fix["case_id"]) or {}
    store.insert("approvals", {
        "approval_id": util.new_id("apr"), "fix_id": fix["fix_id"], "case_id": fix["case_id"], "decision": decision,
        "mode": mode, "approver": approver, "reason": reason, "policy": policy,
        "shown": {"title": fix["title"], "type": fix["type"], "target": fix["target"], "draft_chars": len(fix["draft"] or ""),
                  "proof": fix.get("proof"), "verdict": verdict.get("verdict"), "confidence": verdict.get("confidence")},
        "time": util.iso()})


def handoff(store, cfg, platform, fix_id: str) -> dict:
    """Send an approved fix to its target. Waits while outbound is off or the stop switch is on."""
    cfg = effective(cfg, store)
    fix = store.get("fixes", fix_id)
    if fix["state"] != "approved":
        return fix
    if not cfg.flag("outbound") or controls.halted(store):
        return fix    # approved and held: it leaves when outbound is switched on
    case = store.get("cases", fix["case_id"])
    try:
        sent = platform.send(fix, case)
    except Exception as e:  # the connector failed: keep the approval, report the failure
        store.update("fixes", {"fix_id": fix_id}, {"state": "failed", "handoff_ref": f"error: {type(e).__name__}"})
        activity(store, "outbound", "fix.handoff_failed", fix_id, {"error": type(e).__name__})
        return store.get("fixes", fix_id)
    values = {"state": "handed_off", "handoff_ref": sent.get("ref"), "handed_off_at": util.iso(),
              "undo": {**(fix.get("undo") or {}), **(sent.get("undo") or {})}}
    if fix["type"] in PROVABLE:
        values["state"] = "watching"
        values["watch_until"] = util.iso(util.now() + _days(cfg.threshold("watch_days", 14)))
    store.update("fixes", {"fix_id": fix_id}, values)
    activity(store, "outbound", "fix.handed_off", fix_id, {"type": fix["type"], "target": fix["target"], "ref": sent.get("ref"), "mode": fix["mode"]})
    if fix["type"] == "recall_notice":
        rid = (fix.get("undo") or {}).get("recall_id")
        if rid:
            store.update("recalls", {"recall_id": rid}, {"state": "notified", "signed_off_by": fix["approver"], "notified_at": util.iso()})
    return store.get("fixes", fix_id)


def release_held(store, cfg, platform) -> int:
    """Approved fixes that waited for outbound to be switched on."""
    n = 0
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
    platform.undo(fix)
    store.update("fixes", {"fix_id": fix_id}, {"state": "reverted"})
    activity(store, by, "fix.rolled_back", fix_id, {"reason": reason})
    return store.get("fixes", fix_id)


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
    alerts = setting(store, "alerts", []) or []
    alerts.insert(0, {"id": util.new_id("alert"), "kind": kind, "message": message, "subject": subject, "time": util.iso(), "seen": False})
    store.upsert("settings", {"key": "alerts", "value": alerts[:100], "updated_by": "arbiter", "updated_at": util.iso()})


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
