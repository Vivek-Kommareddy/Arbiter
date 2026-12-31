"""A person's part of the case lifecycle: the review of a verdict, and the sampled second look at a closed one.

A disagreement always names the right verdict. "Wrong" alone teaches nothing and leaves the case without an answer."""
from __future__ import annotations

from board.cases import set_state
from board.schema import SUB_CAUSES, VERDICTS
from core import approvals, duties, learning, privacy, util
from core.config import effective
from core.log import activity, setting


def _written_reason(reason: str) -> None:
    if len((reason or "").strip()) < 10:
        raise ValueError("a written reason of at least 10 characters is required")


def _judge(store, current: dict, reviewer: str, outcome: str, note: str) -> None:
    """Take the judgement on this verdict, once. The note's id is the token: of two reviewers one succeeds."""
    here = {"verdict_id": current["verdict_id"], "superseded": False, "review_outcome": current["review_outcome"], "review_reason": current["review_reason"]}
    if not store.claim("verdicts", here, {"reviewer": reviewer, "review_outcome": outcome, "review_reason": note, "reviewed_at": util.iso()}, "review_reason"):
        now = store.get("verdicts", current["verdict_id"]) or {}
        raise duties.Moved(f"this verdict was already judged by {now.get('reviewer') or 'somebody else'}: {now.get('review_outcome') or 'it was replaced'}")


def _named(verdict: str | None, sub_cause: str | None, current: dict) -> str | None:
    """The sub-cause to keep, once the verdict a person gives instead is a complete one and another one."""
    if verdict not in VERDICTS or (verdict == "ai_wrong" and sub_cause not in SUB_CAUSES):
        raise ValueError("an overturned verdict needs the reviewer's verdict (and a sub-cause when the AI is wrong)")
    sub_cause = sub_cause if verdict == "ai_wrong" else None
    if (verdict, sub_cause) == (current["verdict"], current["sub_cause"]):
        raise ValueError("that is the verdict the case already has: confirm it, or name another one")
    return sub_cause


def _overturn(store, case: dict, current: dict, reviewer: str, note: str, verdict: str, sub_cause: str | None) -> None:
    """Close the verdict that was wrong, put the person's own in its place, and retire what was built on the old one."""
    from core.pipeline import _write_verdict
    _judge(store, current, reviewer, "overturned", note)
    _write_verdict(store, case, {"verdict": verdict, "sub_cause": sub_cause, "confidence": 0.99, "rule": "human_review", "rules_version": current.get("rules_version"),
                                 "precedents": current.get("precedents")}, reviewer, "confirmed", note)
    store.update("cases", {"case_id": case["case_id"]}, {"cause": verdict, "sub_cause": sub_cause, "confidence": 0.99})
    for p in store.select("precedents", {"state": "active", "pattern_key": case["pattern_key"]}) if case["pattern_key"] else []:
        if not p["binding"] and case["case_id"] in (p["cases"] or []) and (p["verdict"], p["sub_cause"] or None) == (current["verdict"], current["sub_cause"] or None):
            others = [c for c in p["cases"] if c != case["case_id"]]        # other cases may still bear it out
            store.update("precedents", {"precedent_id": p["precedent_id"]}, {"cases": others, "case_count": len(others), **({} if others else {"state": "retired"})})
            activity(store, reviewer, "precedent.corrected" if others else "precedent.retired", p["precedent_id"], {"case_id": case["case_id"], "why": "the verdict it rests on was overturned"})


OPEN_FIX = ("drafted", "proving", "awaiting_approval", "approved")


def _draft_again(store, case_id: str, by: str, why: str, state: str = "act") -> None:
    """Send the case back to be drafted again. What was drafted before is history: what has not left is withdrawn, and a
    fix that is being sent, or was sent, stays on record as it is."""
    for fix in store.select("fixes", {"case_id": case_id, "state": ("in", list(OPEN_FIX))}):
        if fix["type"] != "recall_notice":
            store.claim("fixes", {"fix_id": fix["fix_id"], "state": fix["state"]}, {"state": "rejected", "reason": f"withdrawn: {why}"}, "decision_token")
    case = store.get("cases", case_id)
    activity(store, by, "case.reopened", case_id, {"by_a_person": True, "why": why})
    set_state(store, case_id, state, by, note=why, closed_at=None, reopened=(case["reopened"] or 0) + 1, reopened_at=util.iso())


def review(store, cfg, platform, case_id: str, reviewer: str, outcome: str, reason: str,
           verdict: str | None = None, sub_cause: str | None = None) -> str:
    """A person confirms or overturns a verdict, with a reason."""
    from core.pipeline import carry_on, current_fixes
    cfg = effective(cfg, store)
    case = store.get("cases", case_id)
    if case is None or case["state"] != "review":
        raise ValueError("this case is not waiting for review")
    if outcome not in ("confirmed", "overturned", "closed_no_action"):
        raise ValueError("outcome must be confirmed, overturned or closed_no_action")
    _written_reason(reason)
    current = approvals.current_verdict(store, case_id)
    if current is None:
        raise ValueError("this case has no verdict to review")
    duties.check(store, "case.review", case_id, reviewer, cfg)
    if outcome == "overturned":
        sub_cause = _named(verdict, sub_cause, current)
    note = privacy.staff_text(store, case_id, reviewer, reason)
    if outcome == "overturned":
        _overturn(store, case, current, reviewer, note, verdict, sub_cause)
        hit = approvals.suspend_for_case(store, cfg, case_id, "a verdict was overturned by a reviewer")
        activity(store, reviewer, "verdict.overturned", case_id, {"from": current["verdict"], "to": verdict, "reason": note, "auto_suspended": hit})
    else:
        _judge(store, current, reviewer, "confirmed", note)
        activity(store, reviewer, "verdict.confirmed", case_id, {"verdict": current["verdict"], "reason": note})
    learning.absorb(store, cfg, case_id)         # a person's ruling is what the system learns from
    for fix in store.select("fixes", {"case_id": case_id, "type": "follow_up", "state": ("in", ["drafted", "awaiting_approval"])}):     # an unanswered follow-up question is withdrawn
        store.claim("fixes", {"fix_id": fix["fix_id"], "state": fix["state"]}, {"state": "rejected", "reason": "withdrawn: the case was reviewed"}, "decision_token")
    refused = [f for f in current_fixes(store, case_id) if f["state"] == "rejected" and not str(f["reason"] or "").startswith("withdrawn:")]
    sent_back = refused and all(str(f["reason"] or "").startswith("sent back (") for f in refused)
    if outcome == "closed_no_action" or (refused and not sent_back and outcome == "confirmed"):
        set_state(store, case_id, "close", reviewer, note="closed by a reviewer without further action")
    elif refused:           # the draft was sent back, or it answered a verdict that has just been corrected
        _draft_again(store, case_id, reviewer, "the reviewer asked for a new draft")
    else:
        set_state(store, case_id, "act", reviewer)
    return carry_on(store, cfg, platform, case_id)


def sampled(store, case_id: str) -> bool:
    """Whether the Auditor drew this case for a second look that nobody has given yet."""
    return case_id in (setting(store, "audit.queue", []) or []) or any(not s["outcome"] for s in store.select("audit_samples", {"case_id": case_id}))


def second_look(store, cfg, case_id: str, reviewer: str, agrees: bool, reason: str, verdict: str | None = None, sub_cause: str | None = None) -> None:
    """The Auditor's sampled second human look at a closed case, by somebody who had no part in it. A person who
    disagrees says what the verdict should be: the case opens again under that verdict, what was drafted for the old one
    is withdrawn, and a precedent that rests on the old one alone is retired."""
    cfg = effective(cfg, store)
    if agrees is not True and agrees is not False:
        raise ValueError("say whether you agree: true or false")
    case, current = store.get("cases", case_id), approvals.current_verdict(store, case_id)
    if not case or not current:
        raise ValueError("no verdict to review")
    _written_reason(reason)
    duties.check(store, "case.second_look", case_id, reviewer, cfg)
    if not agrees:
        sub_cause = _named(verdict, sub_cause, current)
    note = privacy.staff_text(store, case_id, reviewer, reason)
    if agrees:
        _judge(store, current, reviewer, "confirmed", note)
    else:
        _overturn(store, case, current, reviewer, note, verdict, sub_cause)
    activity(store, reviewer, "verdict.second_look", case_id, {"agrees": agrees, "reason": note, **({} if agrees else {"from": current["verdict"], "to": verdict})})
    store.update("audit_samples", {"case_id": case_id, "outcome": None}, {"outcome": "agreed" if agrees else "overturned", "decided_at": util.iso()})
    if not agrees:
        approvals.suspend_for_case(store, cfg, case_id, "a verdict was overturned on a second look")
        if not case["planted"]:
            _draft_again(store, case_id, reviewer, "a second look corrected the verdict")
            approvals.nudge(store, case_id)
    learning.absorb(store, cfg, case_id)
    learning.propose(store, cfg)
