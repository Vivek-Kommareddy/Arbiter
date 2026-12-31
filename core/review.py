"""A person's part of the case lifecycle: the review of a verdict, and the sampled second look at a closed one.

A disagreement always names the right verdict. "Wrong" alone teaches nothing and leaves the case without an answer."""
from __future__ import annotations

from board.cases import set_state
from board.schema import SUB_CAUSES, VERDICTS
from core import approvals, learning, util
from core.config import effective
from core.log import activity


def _written_reason(reason: str) -> None:
    if len((reason or "").strip()) < 10:
        raise ValueError("a written reason of at least 10 characters is required")


def _overturn(store, case: dict, current: dict, reviewer: str, reason: str, verdict: str | None, sub_cause: str | None) -> None:
    """Close the verdict that was wrong and put the person's own in its place."""
    from core.pipeline import _write_verdict
    if verdict not in VERDICTS or (verdict == "ai_wrong" and sub_cause not in SUB_CAUSES):
        raise ValueError("an overturned verdict needs the reviewer's verdict (and a sub-cause when the AI is wrong)")
    sub_cause = sub_cause if verdict == "ai_wrong" else None
    store.update("verdicts", {"verdict_id": current["verdict_id"]}, {"reviewer": reviewer, "review_outcome": "overturned", "review_reason": reason, "reviewed_at": util.iso()})
    _write_verdict(store, case, {"verdict": verdict, "sub_cause": sub_cause, "confidence": 0.99, "rule": "human_review", "rules_version": current.get("rules_version"),
                                 "precedents": current.get("precedents")}, reviewer, "confirmed", reason)
    store.update("cases", {"case_id": case["case_id"]}, {"cause": verdict, "sub_cause": sub_cause, "confidence": 0.99})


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
    if outcome == "overturned":
        _overturn(store, case, current, reviewer, reason, verdict, sub_cause)
        hit = approvals.suspend_for_case(store, cfg, case_id, "a verdict was overturned by a reviewer")
        activity(store, reviewer, "verdict.overturned", case_id, {"from": current["verdict"], "to": verdict, "reason": reason, "auto_suspended": hit})
    else:
        store.update("verdicts", {"verdict_id": current["verdict_id"]}, {"reviewer": reviewer, "review_outcome": "confirmed", "review_reason": reason, "reviewed_at": util.iso()})
        activity(store, reviewer, "verdict.confirmed", case_id, {"verdict": current["verdict"], "reason": reason})
    learning.absorb(store, cfg, case_id)         # a person's ruling is what the system learns from
    for fix in store.select("fixes", {"case_id": case_id}):     # an unanswered follow-up question is withdrawn
        if fix["type"] == "follow_up" and fix["state"] in ("drafted", "awaiting_approval"):
            store.update("fixes", {"fix_id": fix["fix_id"]}, {"state": "rejected", "reason": "withdrawn: the case was reviewed"})
    if outcome == "closed_no_action" or any(f["state"] == "rejected" and not str(f["reason"] or "").startswith("withdrawn:")
                                            for f in current_fixes(store, case_id)):
        set_state(store, case_id, "close", reviewer, note="closed by a reviewer without further action")
    else:
        set_state(store, case_id, "act", reviewer)
    return carry_on(store, cfg, platform, case_id)


def second_look(store, cfg, case_id: str, reviewer: str, agrees: bool, reason: str, verdict: str | None = None, sub_cause: str | None = None) -> None:
    """The Auditor's sampled second human look at a closed case. A person who disagrees says what the verdict should be."""
    cfg = effective(cfg, store)
    current = approvals.current_verdict(store, case_id)
    if not current:
        raise ValueError("no verdict to review")
    _written_reason(reason)
    if agrees:
        store.update("verdicts", {"verdict_id": current["verdict_id"]}, {"reviewer": reviewer, "review_outcome": "confirmed", "review_reason": reason, "reviewed_at": util.iso()})
    else:
        _overturn(store, store.get("cases", case_id), current, reviewer, reason, verdict, sub_cause)
    activity(store, reviewer, "verdict.second_look", case_id, {"agrees": agrees, "reason": reason, **({} if agrees else {"from": current["verdict"], "to": verdict})})
    if not agrees:
        approvals.suspend_for_case(store, cfg, case_id, "a verdict was overturned on a second look")
    learning.absorb(store, cfg, case_id)
    learning.propose(store, cfg)
