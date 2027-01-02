"""A person's part of the case lifecycle: the review of a verdict, and the sampled second look at a closed one.

A disagreement always names the right verdict. "Wrong" alone teaches nothing and leaves the case without an answer."""
from __future__ import annotations

from board.cases import set_state
from board.schema import SUB_CAUSES, VERDICTS
from core import approvals, duties, intents, learning, privacy, util
from core.config import effective
from core.log import activity, setting


def _written_reason(reason: str) -> None:
    privacy.reason_given(reason)


def _judge(store, current: dict, reviewer: str, outcome: str, note: str) -> str:
    """Take the judgement on this verdict, once, and say when. The note's id is the token: of two reviewers one succeeds."""
    at = util.iso()
    here = {"verdict_id": current["verdict_id"], "superseded": False, "review_outcome": current["review_outcome"], "review_reason": current["review_reason"]}
    if not store.claim("verdicts", here, {"reviewer": reviewer, "review_outcome": outcome, "review_reason": note, "reviewed_at": at}, "review_reason"):
        now = store.get("verdicts", current["verdict_id"]) or {}
        raise duties.Moved(f"This verdict was already judged by {now.get('reviewer') or 'somebody else'}: {now.get('review_outcome') or 'it was replaced'}")
    return at


def _put_again(store, case_id: str, current: dict, reviewer: str, reason: str) -> str:
    """The words a person gives when they repeat a ruling that was cut short. The same words are the same note. Other words
    replace them, and the log names both notes: nothing a person typed is dropped without a trace."""
    was = current["review_reason"]
    if privacy.same_words(store, was, reason):
        return was
    note = privacy.staff_text(store, case_id, reviewer, reason)
    intents.run(store, "verdict.reason", case_id, None, [
        {"do": "update", "table": "verdicts", "where": {"verdict_id": current["verdict_id"], "review_reason": was}, "values": {"review_reason": note}},
        intents.log(reviewer, "verdict.reason_corrected", case_id, {"from": was, "reason": note})])
    return note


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


def _draft_again(store, case_id: str, by: str, why: str, state: str = "act") -> None:
    """Send the case back to be drafted again. What was drafted before is history: what has not left is withdrawn, approved
    or not, and a fix that is being sent, or was sent, stays on record as it is. A notice that takes an answer back stays
    for as long as the verdict says that the answer was wrong."""
    now = approvals.current_verdict(store, case_id) or {}
    approvals.withdraw_unsent(store, case_id, by, why, keep=("recall_notice",) if now.get("verdict") in approvals.WRONG else ())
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
    # The same person ruling the same way on a case that has not moved since: their first click was cut short. It is one
    # ruling, and if they give other words this time, those are its reason.
    again = outcome != "overturned" and (current["reviewer"], current["review_outcome"]) == (reviewer, outcome) and (current["reviewed_at"] or "") >= (case["updated_at"] or "")
    note = _put_again(store, case_id, current, reviewer, reason) if again else privacy.staff_text(store, case_id, reviewer, reason)
    if outcome == "overturned":
        _overturn(store, case, current, reviewer, note, verdict, sub_cause)
        hit = approvals.suspend_for_case(store, cfg, case_id, "a verdict was overturned by a reviewer")
        activity(store, reviewer, "verdict.overturned", case_id, {"from": current["verdict"], "to": verdict, "reason": note, "auto_suspended": hit})
    else:
        at = current["reviewed_at"] if again else _judge(store, current, reviewer, outcome, note)
        intents.run(store, "verdict.confirm", case_id, None, [
            intents.log(reviewer, "verdict.confirmed", case_id, {"verdict": current["verdict"], "reason": note, **({} if outcome == "confirmed" else {"outcome": outcome})}, once=f"{current['verdict_id']} {at}")])
    learning.absorb(store, cfg, case_id)         # a person's ruling is what the system learns from
    approvals.withdraw_unsent(store, case_id, reviewer, "the case was reviewed", types=("follow_up",))      # an unanswered follow-up question
    current_ones = current_fixes(store, case_id)
    refused = [f for f in current_ones if f["state"] == "rejected" and not str(f["reason"] or "").startswith("withdrawn:")]
    sent_back = refused and all(str(f["reason"] or "").startswith("sent back (") for f in refused)
    if outcome == "closed_no_action" or (refused and not sent_back and outcome == "confirmed"):
        if outcome == "closed_no_action":
            approvals.withdraw_unsent(store, case_id, reviewer, "the case was closed without further action", keep=("recall_notice",))
            note = "closed by a reviewer without further action"
        else:       # the person did name the cause: core/learning.py learns it, so the words must not be those of a dismissal
            note = "the verdict was confirmed and its fix was rejected: closed without a fix"
        set_state(store, case_id, "close", reviewer, note=note)
    elif refused or (outcome == "overturned" and current_ones):           # the draft was sent back, or it answered a verdict that has just been corrected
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


def rule_on_definition(store, cfg, case_id: str, by: str, decision: str, reason: str, expires_at: str | None = None) -> str:
    """Data governance says which definition answers the exact question of a case. It waits for an admin like a ruling on a whole
    metric, and until then it decides nothing. Returns the precedent's id.

    The log hears of it first, as of every decision: cut short after that, the ruling is taken again by the same click, and no
    ruling is ever in force that the log does not name."""
    from rules import precedents
    _written_reason(decision)
    _written_reason(reason)
    case = store.get("cases", case_id)
    if not case or case["cause"] != "org_disagrees":
        raise ValueError("there is no contested definition under that case")
    if not case["pattern_key"]:
        raise ValueError("this case has no question a ruling could be tied to")
    duties.check(store, "case.rule", case_id, by, cfg)
    if store.select("proposals", {"kind": "metric_ruling", "target": precedents.about_question(case["pattern_key"]), "state": "proposed"}, limit=1):
        raise ValueError("a ruling on this question is already waiting for an admin")
    precedents.starts(None, expires_at)          # before the log hears of a ruling that cannot be made
    said = privacy.staff_text(store, case_id, by, decision)
    why = privacy.staff_text(store, case_id, by, reason)
    activity(store, by, "governance.decided", case_id, {"decision": said, "reason": why})
    return precedents.record_ruling(store, case["metric"], case["domain"], said, by, why, expires_at=expires_at, question=case, seen=privacy.Gate(store, {}, cfg.setting("privacy.min_group_size")).view())


def standing(store, cfg, case: dict, person: str) -> tuple[bool, str | None]:
    """Whether this reviewer could rule on the verdict of a case now, and if not, the sentence that says why and what would bring it
    back. The same questions as `review` asks, so a page never offers what would be refused."""
    state, current = case["state"], approvals.current_verdict(store, case["case_id"])
    if current is None:
        return False, None              # the page says that there is no verdict yet
    if state in ("act", "prove"):
        way = "To bring the case back to a reviewer, an approver sends the draft back from the approval desk." if store.count("fixes", {"case_id": case["case_id"], "state": "awaiting_approval"}) else \
            "The case opens again by itself when the question fails again after the fix."
        return False, "The verdict is settled and its fix is under way. " + way
    if state == "watch":
        return False, "The fix has been sent and its effect is being watched. The case opens again by itself when the question fails again."
    if state in ("close", "learn"):
        return False, "This case is closed. It opens again when the person says under My feedback that the answer is still wrong, when the question fails again after its fix, or when a second look disagrees with the verdict."
    if state != "review":
        return False, "The agents are still at work on this case. It comes to a reviewer when the rules hold it for a person."
    # Asked only while two people are needed: with that switched off the check itself is logged as an exception, and looking is none.
    why = duties.conflict(store, "case.review", case["case_id"], person, cfg) if duties.two_person(cfg) else None
    return why is None, why and why[0].upper() + why[1:] + "."
