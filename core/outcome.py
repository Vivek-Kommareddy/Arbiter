"""What somebody who gave feedback is told about it: one plain status, one sentence and what they can do.

Worked out from the case, its verdict and what was really sent, and from nothing else. A status says no more than that:
a fix that was sent is `watching` until the watch ends, `fixed` only when the watch measured that it helped, and otherwise
`fix_sent`. tests/product/test_feedback.py reads every combination against rules written apart from these.
"""
from __future__ import annotations

from core import truth

WORKING = {"open": "looking", "enrich": "looking", "investigate": "looking", "verdict": "looking", "review": "with_person", "act": "fixing", "prove": "fixing"}
CLOSED = ("close", "learn")

# status -> (sentence, what comes next or what to do)
SAID = {
    "thanks": ("Thank you for telling us.", None),
    "received": ("Your feedback has been read. No case is open for it yet.", "You will find what becomes of it here."),
    "looking": ("Arbiter is looking into what went wrong.", "You will find the outcome here."),
    "looking_again": ("The case is open again, and Arbiter is looking into it once more.", "You will find the outcome here."),
    "with_person": ("A person decides on your case next.", "You will find the outcome here."),
    "question_for_you": ("There is one question for you: which figure did you expect?", "Choose Still wrong below and say what you expected."),
    "fixing": ("What went wrong has been looked into. What to do about it is being decided.", "You will find the outcome here."),
    "watching": ("What was found has been sent to the people who can act on it. Arbiter is watching whether the question goes right.", "Until then, check the figure before you use it."),
    "fix_sent": ("What was found has been sent to the people who can act on it. Whether it has helped is not known.", "Ask the question again, and check the figure before you use it."),
    "fixed": ("A correction has been sent, and since then the question has gone wrong less often.", "Ask the question again."),
    "answer_was_right": ("The figure was right.", "If you expected another figure, it may follow another definition or cover another period."),
    "table_was_wrong": ("The data behind the answer was not right.", "Ask the question again before you use the figure."),
    "definitions_differ": ("People do not agree on what this figure should mean.", "Say which definition you mean when you ask."),
    "not_settled": ("It could not be established what went wrong.", None),
    "wrong_again": ("A correction had been sent before you asked, and this answer still went wrong.", "Check the figure before you use it. The same question can go wrong again."),
    "known_before": ("The same problem had been passed on to the people who can act on it before you asked, and this answer still went wrong.", "Check the figure before you use it. The same question can go wrong again."),
    "not_fixed": ("What was found was sent to the people who can act on it, but it did not help or was taken back again.", "Check the figure before you use it. The same question can go wrong again."),
    "no_action": ("Something went wrong with this answer, and nothing has been sent about it.", "The same question can go wrong again."),
}
OWNER_TOLD = "The owner of the data has been told."
OLDER = "The case was opened again after this was sent, so it may no longer be the last word."
HELD_BACK = "A reply to you was written and held back, because what it rested on had changed. What stands now is shown here."
GOVERNANCE_TOLD = "Data governance has been asked to settle which definition stands."


def status(thumb: str | None, case: dict | None, verdict: dict | None, fixes: list[dict], asked: bool = False, before: str | None = None) -> str:
    """The one word for where a piece of feedback stands. `fixes` are those made since it was given. `asked`: one question to
    this very person has been sent and not answered. `before`: what had left already when this person asked (`left_before`)."""
    if case is None:
        return "received" if thumb == "down" else "thanks"
    if case["state"] not in CLOSED:
        if asked and case["state"] == "review":
            return "question_for_you"
        now = WORKING.get(case["state"], "looking")
        return "looking_again" if now == "looking" and case.get("reopened") else now
    v = (verdict or {}).get("verdict")
    if v in ("belief_wrong", "data_wrong", "org_disagrees"):
        return {"belief_wrong": "answer_was_right", "data_wrong": "table_was_wrong", "org_disagrees": "definitions_differ"}[v]
    if v != "ai_wrong":
        return "not_settled"
    sent = [f for f in fixes if f["type"] not in truth.TELLING and f["state"] in truth.SENT and (f.get("watch_result") or {}).get("helped") is not False]
    if not sent:            # "nothing has been sent" is true only where nothing ever was: one that was taken back did go out
        return "not_fixed" if any(f["type"] not in truth.TELLING and f.get("handed_off_at") for f in fixes) else before or "no_action"
    if any(f["state"] == "watching" for f in sent):
        return "watching"
    judged = [f for f in sent if f["type"] in truth.CORRECTIONS]
    held = all((f.get("watch_result") or {}).get("helped") is True and (f["handed_off_at"] or "") >= (case.get("reopened_at") or "") for f in judged)
    return "fixed" if judged and held else "fix_sent"


def left_before(fixes: list[dict]) -> str | None:
    """The status of somebody who asked after these fixes had gone out, where nothing was sent since. Only a change to what Genie
    One reads or is told is a correction: a request for access and an incident ask somebody to decide or to look."""
    gone = {f["type"] for f in fixes if f["type"] not in truth.TELLING and f.get("handed_off_at")}
    return "wrong_again" if gone & set(truth.CORRECTIONS) else "known_before" if gone else None


def say(name: str, fixes: list[dict] = ()) -> tuple[str, str | None]:
    """(what to show, what to do next). Who was told is added only when that was really sent."""
    sentence, then = SAID[name]
    sent = {f["type"] for f in fixes if f["state"] in truth.SENT}
    if name == "table_was_wrong" and "data_incident" in sent:
        sentence += " " + OWNER_TOLD
    if name == "definitions_differ" and "decision_brief" in sent:
        sentence += " " + GOVERNANCE_TOLD
    return sentence, then


TAKEN_BACK = ("taken_back_stale", "taken_back_wrong", "taken_back_data", "taken_back_unknown", "taken_back_figure", "taken_back_withheld", "taken_back_disputed", "taken_back_unsound")


def recalled(recall: dict, findings: list[dict]) -> tuple[float | None, str]:
    """(the corrected figure where it may be shown, the sentences beside it) for an answer that was taken back. "Wrong" is said
    only where a check gave another figure. `findings` say who may see it and whether it is in doubt."""
    f, value = {"recall": recall, "findings": findings}, recall.get("corrected_value")
    said = truth.compose(TAKEN_BACK, f)
    return (value if truth.sees_all(f) and not truth.doubt(f) else None), said + ("" if value is not None else " " + truth.CLAIMS["ask_again_later"].text)
