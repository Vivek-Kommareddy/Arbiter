"""Is a text Arbiter is about to send true of the facts on the case?

What Arbiter tells a person is made of whole sentences from one closed table, CLAIMS. Each row has the sentence and a
function that says, from the facts in the store, for which figures and dates it is true. So one table writes the text
(`sentence`, `compose`) and checks it (`check`, `report`), at the desk and again at the moment it would leave.

A sentence that is not in the table is not sent: nothing here can say that it is true. Some rows are advice ("Ask the
question again"). They state nothing about the case, so they are always allowed. Where the facts that were handed in do
not cover a claim, the answer is None: not checked, and never "true".

What it rests on: the findings and the verdict on record. It cannot tell whether those are right.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Callable

from rules.engine import same_table

SENT = ("handed_off", "watching", "confirmed")          # the states of a fix that has left and was not taken back
TELLING = ("follow_up", "recall_notice", "reply", "explanation")
NO_ANSWER = ("access_gap", "tool_error")
CORRECTIONS = ("ontology_page", "agent_instruction", "clarification_rule")


def num(v, beside=None) -> str:
    """A figure as every text shows it: whole from a thousand on, and below that to four digits that count, so that 0.042
    is not shown as 0.0. `beside` is the figure it is told apart from: two that differ are never shown as the same."""
    v = v + 0.0
    places = 0 if abs(v) >= 1000 or v == int(v) else max(2, 3 - math.floor(math.log10(abs(v))))
    while beside is not None and v != beside and places < 15 and _to(v, places) == _to(beside, places):
        places += 1
    return _to(v, places)


def _to(v, places: int) -> str:
    said = f"{v:,.{places}f}"
    said = said.rstrip("0").rstrip(".") if places else said
    return "0" if said == "-0" else said


def hours(v) -> str:
    """A length of time in hours: whole from ten on. The minutes behind it are not worth reading."""
    return f"{v:,.0f}" if v >= 9.95 else _to(v, 1)


def quoted(question: str | None) -> str | None:
    """A question as it stands inside a text: on one line, in double quotes, with none of its own."""
    q = " ".join(str(question or "").replace('"', "'").split())
    return f'"{q}"' if q else None


# ---- reading the facts ---------------------------------------------------------------------------------------------
def facts(store, fix: dict) -> dict:
    """Everything the table below may rest on, for one draft. The app asks this too, and it may not read the raw questions."""
    from core import approvals
    case = store.get("cases", fix["case_id"]) or {}
    turn_id, recall = case.get("turn_id"), None
    if fix["type"] == "recall_notice":
        rid = (fix.get("undo") or {}).get("recall_id") or fix.get("handoff_ref")
        recall = store.get("recalls", rid) if rid else None
        turn_id = (recall or {}).get("turn_id")
    turn = store.get("turns_redacted", turn_id) if turn_id else None
    earlier = []
    if (case.get("note") or "").startswith("known pattern") and case.get("related_cases"):
        earlier = store.select("fixes", {"case_id": case["related_cases"][0]}, order="created_at asc")
    return {**approvals.facts(store, fix), "findings": store.select("findings", {"case_id": fix["case_id"]}, order="created_at asc"), "recall": recall,
            "question": readable((turn or {}).get("question")), "asked_at": (turn or {}).get("time"),
            "thumb": (store.get("signals", turn_id) or {}).get("thumb") if turn_id else None, "earlier": earlier}


def about(case: dict, entries: list[dict], at: str | None) -> str | None:
    """Whose question a text of this moment was about. A case is about one question at a time: the one that
    opened it, or the one that opened it again. `entries` are its log entries for both, oldest first."""
    turn = None
    for a in entries:
        if (a["time"] or "") <= (at or "") or turn is None:
            turn = (a["detail"] or {}).get("turn_id") or turn
    return turn if entries and turn else case.get("turn_id")


def readable(question: str | None) -> str | None:
    """A question that may be quoted. One that was withheld is not: the text then speaks of "an answer"."""
    from core import privacy
    return question if question and question != privacy.WITHHELD else None


class Unknown(Exception):
    """The facts that were handed in do not cover this."""


def _need(f: dict, key: str):
    if key not in f:
        raise Unknown(key)
    return f[key]


def _verdict(f) -> dict:
    return _need(f, "verdict") or {}


def _says(f, verdict: str) -> bool:
    return _verdict(f).get("verdict") == verdict


def causes(v: dict) -> set[str]:
    """Every cause a verdict carries, the headline first in rank and none of them left out."""
    own = v.get("sub_cause") or v.get("verdict")
    return {c for c in [own, *(str(c.get("cause") or "").split(":")[-1] for c in v.get("contributing") or [])] if c}


def _found(f, claim: str) -> list[dict]:
    return [x["value"] or {} for x in _need(f, "findings") if x["claim"] == claim]


def _recall(f) -> dict:
    """The recall a notice is about: the one it is tied to, or the only one there is."""
    if f.get("recall"):
        return f["recall"]
    rid, rows = (_need(f, "fix").get("undo") or {}).get("recall_id") or f["fix"].get("handoff_ref"), _need(f, "recalls")
    return next((r for r in rows if r["recall_id"] == rid), {}) if rid else {}


def sees_all(f) -> bool:
    """Whether it is established that no policy limits who sees the figure. Anything less, and no certified figure is written."""
    return bool(_found(f, "visibility_full")) and not _found(f, "visibility_scoped") and not _found(f, "visibility_unknown")


DOUBTS = ("check_conflict", "source_unhealthy", "sql_diff")      # the findings `doubt` reads


def doubt(f) -> str | None:
    """Why the figure that was checked is not stated as the certified one, even where a person agreed with the verdict. `disputed`: two
    checks gave two figures, and nobody has said which is the certified one. `unsound`: the certified table it was read from is shown to
    have been wrong by an amount that moves it, or a change moved it and nobody has said which of the two figures is right. A table nobody can name counts as the certified one."""
    if _found(f, "check_conflict"):
        return "disputed"
    sources = {v.get("expected_source") for v in _found(f, "sql_diff")} - {None, ""}
    bad = [v for v in _found(f, "source_unhealthy") if v.get("material") == "yes" or v.get("figure_before") is not None]
    return "unsound" if any(not sources or not (v.get("cited") or v.get("asset")) or any(same_table(v.get("cited") or v["asset"], s) for s in sources) for v in bad) else None


def _sent(f, *types: str, rows: str = "fixes") -> list[dict]:
    return [x for x in _need(f, rows) if x["type"] in types and x["state"] in SENT and x.get("handed_off_at")]


def _sick(f, check: str) -> list[dict]:
    """The tables that failed this check. They were looked at for the question the case is about, as they were at that moment.
    A recall goes to somebody who asked something else at another time: nothing of it is said to them."""
    return [] if f.get("recall") else [v for v in _found(f, "source_unhealthy") if v.get("check") == check and v.get("material") != "no"]


def _hours(rows: list[dict]) -> list[dict]:
    return [{"n": hours(v["age_hours"])} for v in rows if _is(v.get("age_hours")) and v["age_hours"] >= 0.05]


def _yes(on) -> list[dict]:
    return [{}] if on else []


def _is(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _figures(pairs) -> list[str]:
    """Each figure as it is shown beside the one it is told apart from."""
    return [num(v, other if _is(other) else None) for v, other in pairs if _is(v)]


# ---- the table -------------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Claim:
    text: str                       # {q} a quoted question, {n} a figure, {d} a date
    holds: Callable | None          # facts -> the values for which the sentence is true, each a dict. None: advice, states nothing
    why: str = ""                   # shown beside the sentence when it is not true

    def say(self, **values) -> str:
        return self.text.format(**values)

    @property
    def shape(self) -> re.Pattern:
        parts = re.split(r"(\{[qnd]\})", self.text)
        return re.compile("".join({"{q}": r'"[^"]*"', "{n}": r"[^\s\"]+", "{d}": r"[^\s\"]+"}.get(p) or re.escape(p) for p in parts))


SEEN = {"wrong_source": "source", "wrong_metric_definition": "measure", "wrong_time_window": "window", "wrong_agent": "agent", "wrong_join_grain": "join", "wrong_filter": "filter", "wrong_aggregation": "aggregate"}


def _cause(name: str) -> Callable:
    """The verdict carries this cause, and the statement itself was not seen to have this very part right. A person can give a
    verdict the evidence does not bear out: then the cause is not told to anybody as a fact."""
    def holds(f):
        if name not in causes(_verdict(f)):
            return []
        seen = {v.get("outcome") for v in _found(f, "sql_part") if v.get("part") == SEEN[name]} if name in SEEN else set()
        return _yes("same" not in seen or "different" in seen)
    return holds


CAUSE_SAID = {
    "wrong_source": "The answer was read from a table that is not the certified one for this figure.",
    "wrong_metric_definition": "The answer used another measure than the certified one.",
    "wrong_time_window": "The answer covered another period than the one you asked for.",
    "wrong_agent": "The answer came from an agent that is not the right one for this subject.",
    "missing_knowledge": "The definition of this figure was not written down where Genie One looks for it.",
    "should_have_asked": "The question fits more than one certified figure, and Genie One should have asked which one was meant.",
    "access_gap": "Genie One was refused access to the data, so it could not answer.",
    "tool_error": "A tool stopped or ran out of time, so Genie One could not answer.",
    "wrong_join_grain": "The answer counted some rows more than once.",
    "wrong_filter": "The filters of the answer were not those of the certified figure.",
    "wrong_aggregation": "The answer was calculated in another way than the certified figure.",
    "presentation_error": "The answer gave the figure in the wrong unit or scale.",
    "lost_context": "The answer did not keep what was set earlier in the conversation.",
}
LIKE_YOURS = {**{s: "With a question like yours, " + (text if text.startswith("Genie") else text[0].lower() + text[1:]).replace(" you asked for", " asked for") for s, text in CAUSE_SAID.items()},
              "should_have_asked": "A question like yours fits more than one certified figure, and Genie One should have asked which one was meant."}
SENT_SAID = {
    "ontology_page": ("A correction to the definition page has been sent to the people who keep it.", "The correction to the definition page has not been sent, or was taken back."),
    "agent_instruction": ("A correction to the instructions of the agent has been sent to its owner.", "The correction to the agent's instructions has not been sent, or was taken back."),
    "clarification_rule": ("A rule to ask first has been sent to the people who keep the instructions.", "The rule to ask first has not been sent, or was taken back."),
    "access_request": ("The owner of the data has been asked to decide about access.", "The access request has not been sent, or was taken back."),
    "decision_brief": ("Data governance has been asked to settle which definition stands.", "The brief for data governance has not been sent, or was taken back."),
}


def _every_table(f, sent: list[dict]) -> bool:
    """Whether each table that was found wrong is named in an incident that went out. "The owner of the data has been told"
    would not be true while the owner of a second table has heard nothing."""
    tables = {v.get("asset") for check in ("freshness", "quality", "changed_just_before") for v in _sick(f, check)} - {None, ""}
    return len(tables) < 2 or all(any(str(x.get("title") or "").endswith(f": {t}") for x in sent) for t in tables)


def _told(f, team: bool) -> list[dict]:
    """The incident went out. One about the data goes to the owner of the data, and one about a tool that stopped, or a change that had no effect, to the platform team."""
    tool = lambda x: str(x.get("cause") or "").split(":")[-1] not in ("", "data_wrong") or (not x.get("cause") and _verdict(f).get("sub_cause") == "tool_error")      # noqa: E731
    sent = [x for x in _sent(f, "data_incident") if tool(x) == team]
    return _yes(sent and (team or _every_table(f, sent)))


def _proved(f) -> list[dict]:
    rows = _sent(f, *CORRECTIONS)
    return _yes(rows and all((x.get("proof") or {}).get("status") == "passed" for x in rows))


def _earlier(f) -> list[dict]:
    days = [x["handed_off_at"][:10] for x in _sent(f, *CORRECTIONS, "access_request", "data_incident", rows="earlier")]
    return [{"d": max(days)}] if days else []


def _before(f, one: bool) -> list[dict]:
    """How many were sent before for the same case, and when the last one was."""
    rows = [x for x in _need(f, "before") if x.get("handed_off_at")]
    return [{"n": len(rows), "d": max(x["handed_off_at"] for x in rows)[:10]}] if rows and (len(rows) == 1) is one else []


def _corrected(f) -> list[dict]:
    r = _recall(f)
    return [{"n": n} for n in _figures([(r.get("corrected_value"), r.get("wrong_value"))])] if sees_all(f) and not doubt(f) else []


def _held_back(why: str) -> Callable:
    """There is a figure, everybody may see it, and it is in doubt for this reason."""
    return lambda f: _yes(sees_all(f) and doubt(f) == why and (_recall(f).get("corrected_value") is not None if f.get("recall") else
                                                               any(v.get("verified_value") is not None for v in _found(f, "answer_incorrect"))))


CLAIMS: dict[str, Claim] = {
    # who it is written to
    "flagged": Claim("Thank you for flagging the answer to {q}.", lambda f: [{"q": quoted(_need(f, "question"))}] if _need(f, "thumb") == "down" and f["question"] else [], "This person did not rate the answer down, or asked something else."),
    "flagged_any": Claim("Thank you for flagging an answer.", lambda f: _yes(_need(f, "thumb") == "down"), "This person did not rate an answer down."),
    "asked": Claim("You asked {q}.", lambda f: [{"q": quoted(_need(f, "question"))}] if _need(f, "question") else [], "This person asked something else."),
    "marked": Claim("You marked the answer to {q} as unhelpful.", lambda f: [{"q": quoted(_need(f, "question"))}] if _need(f, "thumb") == "down" and f["question"] else [], "This person did not rate the answer down, or asked something else."),
    # the answer was wrong
    "answer_was_wrong": Claim("The answer was wrong.", lambda f: _yes(_says(f, "ai_wrong") and _verdict(f).get("sub_cause") not in (*NO_ANSWER, "should_have_asked")), "The verdict does not say that the answer was wrong."),
    **{"cause_" + s: Claim(text, _cause(s), "The verdict does not carry this cause, or the SQL was seen to have this part right.") for s, text in CAUSE_SAID.items()},
    "answer_said": Claim("It said {n}.", lambda f: [{"n": n} for n in _figures((v.get("answer_value"), v.get("verified_value")) for v in _found(f, "answer_incorrect"))], "No finding holds this figure as the answer that was given."),
    "certified_figure": Claim("The certified figure is {n}.", lambda f: [{"n": n} for n in _figures((v.get("verified_value"), v.get("answer_value")) for v in _found(f, "answer_incorrect" if _says(f, "ai_wrong") else "answer_correct"))]
                              if sees_all(f) and not doubt(f) and not _says(f, "data_wrong") else [],
                              "This is not the figure that was checked, it is in doubt, or it is not established that everybody may see it."),
    "figure_withheld": Claim("The certified figure is not shown here, because it was not established that everybody may see it.",
                             lambda f: _yes(not sees_all(f) and any(v.get("verified_value") is not None for v in _found(f, "answer_incorrect"))), "The figure may be shown, or there is none."),
    "figure_disputed": Claim("The certified figure is not shown here, because two checks of it gave different figures.", _held_back("disputed"), "The checks agree, or there is no figure to hold back."),
    "figure_unsound": Claim("The certified figure is not shown here, because a table it is worked out from may not have been right when you asked.", _held_back("unsound"), "No check found the certified table wrong, or there is no figure to hold back."),
    # what was done about it
    **{"sent_" + t: Claim(text, lambda f, t=t: _yes(_sent(f, t)), why) for t, (text, why) in SENT_SAID.items()},
    "owner_told": Claim("The owner of the data has been told.", lambda f: _told(f, False), "The incident for the owner of the data has not been sent, or was taken back."),
    "platform_told": Claim("The team that runs the platform has been told.", lambda f: _told(f, True), "The incident for the platform team has not been sent, or was taken back."),
    "proved": Claim("In a test, the questions that had failed went right more often with it than without it.", _proved, "No proof that passed is on record for what was sent."),
    "sent_before": Claim("The same problem was reported before, and what was found was passed on on {d}.", _earlier, "Nothing was sent on this date for the earlier case."),
    # what an approver reads under a draft, when a case has come back (`before`: what was sent for it)
    "tried_once": Claim("Tried before: 1 earlier fix for this case, the last sent on {d}, did not hold.", lambda f: _before(f, True), "No earlier fix is on record for this case."),
    "tried_often": Claim("Tried before: {n} earlier fixes for this case, the last sent on {d}, did not hold.", lambda f: _before(f, False), "This is not how many earlier fixes are on record."),
    "reported_once": Claim("This has been reported once before, on {d}, and the question came back.", lambda f: _before(f, True), "No earlier report is on record for this case."),
    "reported_often": Claim("This has been reported {n} times before, last on {d}, and the question came back.", lambda f: _before(f, False), "This is not how many earlier reports are on record."),
    # the data was wrong
    "data_was_wrong": Claim("The data behind the answer was not right.", lambda f: _yes("data_wrong" in causes(_verdict(f))), "The verdict does not say that the data was wrong."),
    "answer_matched_table": Claim("The answer matched what the table held.", lambda f: _yes(_says(f, "data_wrong") and _found(f, "answer_correct") and not _found(f, "answer_incorrect")), "No check found that the answer matched the table."),
    "table_late": Claim("One table had not been updated for {n} hours when you asked.", lambda f: _hours(_sick(f, "freshness")), "No check found a table that was this late when this person asked."),
    "table_out_of_date": Claim("One table was out of date when you asked.", lambda f: _yes(_recall(f).get("reason") == "source_was_stale" if f.get("recall") else _sick(f, "freshness")), "No check found a table that was late when this person asked."),
    "table_failed_check": Claim("One table failed a quality check.", lambda f: _yes(_sick(f, "quality")), "No quality check failed."),
    "table_changed": Claim("One table had changed {n} hours before you asked.", lambda f: _hours(_sick(f, "changed_just_before")), "No check found a change at this time."),
    # the answer was right
    "figure_was_right": Claim("The figure was right.", lambda f: _yes(_says(f, "belief_wrong")), "The verdict does not say that the figure was right."),
    "recomputed": Claim("We calculated it again from the certified source and got the same result.", lambda f: _yes(_found(f, "answer_correct") and not _found(f, "answer_incorrect")), "No check that agreed with the answer is on record."),
    "compared": Claim("We compared it with the certified figure, and they agree.", lambda f: _yes(_found(f, "answer_correct") and not _found(f, "answer_incorrect")), "No check that agreed with the answer is on record."),
    "source_sound": Claim("We found nothing wrong with the data behind it.", lambda f: _yes(_found(f, "source_healthy") and not _found(f, "source_unhealthy")), "The data was not checked, or something was wrong with it."),
    # nobody agrees
    "definitions_differ": Claim("More than one certified definition of this figure exists.", lambda f: _yes(_says(f, "org_disagrees") and (any((v.get("definitions") or 0) > 1 for v in _found(f, "dual_definition")) or len({v.get("definition") for v in _found(f, "definition_match")}) > 1)), "No second certified definition is on record."),
    "teams_differ": Claim("Teams rate the same answer differently.", lambda f: _yes(_says(f, "org_disagrees") and any(v.get("teams_up") and v.get("teams_down") for v in _found(f, "rating_split"))), "The ratings on record do not differ by team."),
    "definition_contested": Claim("People do not agree on what this figure should mean.", lambda f: _yes(_says(f, "org_disagrees")), "The verdict does not say that the definition is contested."),
    # nobody knows
    "not_settled": Claim("We could not establish what went wrong.", lambda f: _yes(_says(f, "unresolved")), "The verdict names a cause."),
    "person_read": Claim("A person read the case.", lambda f: _yes(_verdict(f).get("reviewer")), "No person has reviewed this case."),
    # a recall
    "recall_answer": Claim("An answer you received was wrong.", lambda f: _yes((_says(f, "ai_wrong") or _says(f, "data_wrong")) and _recall(f).get("corrected_value") is not None), "Nobody found that this answer was wrong, or no recall belongs to this notice."),
    "recall_data": Claim("An answer you received was read from data that was not right.", lambda f: _yes(_says(f, "data_wrong") and _recall(f)), "The verdict does not say that the data was wrong, or no recall belongs to this notice."),
    "recall_question": Claim("Your question: {q}.", lambda f: [{"q": quoted(_need(f, "question"))}] if _need(f, "question") else [], "This person asked something else."),
    "recall_said": Claim("The answer you received: {n}.", lambda f: [{"n": n} for n in _figures([(_recall(f).get("wrong_value"), _recall(f).get("corrected_value"))])], "The recall holds another figure."),
    "recall_figure": Claim("Corrected figure: {n}.", _corrected, "The recall holds another figure, it is in doubt, or it is not established that everybody may see it."),
    "recall_no_figure": Claim("Corrected figure: not known yet.", lambda f: _yes(_recall(f) and _recall(f).get("corrected_value") is None), "The recall holds a corrected figure."),
    "recall_figure_withheld": Claim("Corrected figure: not shown here, because it was not established that everybody may see it.",
                                    lambda f: _yes(_recall(f).get("corrected_value") is not None and not sees_all(f)), "The figure may be shown, or there is none."),
    "recall_figure_disputed": Claim("Corrected figure: not shown here, because two checks gave different figures for a question like yours.", _held_back("disputed"), "The checks agree, or there is no figure to hold back."),
    "recall_figure_unsound": Claim("Corrected figure: not shown here, because a table it is worked out from may have been wrong when a question like yours was looked into.", _held_back("unsound"), "No check found the certified table wrong, or there is no figure to hold back."),
    # what went wrong is known of the question the case is about. This person's answer was found wrong, not examined
    **{"like_" + s: Claim(text, lambda f, s=s: _yes(_says(f, "ai_wrong") and s in causes(_verdict(f))), "The verdict does not carry this cause.") for s, text in LIKE_YOURS.items()},
    # the same recall under My feedback
    "taken_back_wrong": Claim("This answer was wrong.", lambda f: _yes(_recall(f).get("corrected_value") is not None), "Nobody found that this answer was wrong."),
    "taken_back_stale": Claim("The table behind this answer was out of date.", lambda f: _yes(_recall(f).get("reason") == "source_was_stale"), "No check found that the table was late."),
    "taken_back_data": Claim("This answer was read from data that was not right.", lambda f: _yes(_recall(f) and _recall(f).get("corrected_value") is None and _recall(f).get("reason") != "source_was_stale"), "This answer was taken back for another reason."),
    "taken_back_unknown": Claim("Whether the figure itself was wrong is not known.", lambda f: _yes(_recall(f) and _recall(f).get("corrected_value") is None), "A corrected figure is on record."),
    "taken_back_withheld": Claim("The certified figure is not shown beside it, because it was not established that everybody may see it.",
                                 lambda f: _yes(_recall(f).get("corrected_value") is not None and not sees_all(f)), "The figure may be shown, or there is none."),
    "taken_back_disputed": Claim("The certified figure is not shown beside it, because two checks gave different figures for a question like yours.", _held_back("disputed"), "The checks agree, or there is no figure to hold back."),
    "taken_back_unsound": Claim("The certified figure is not shown beside it, because a table it is worked out from may have been wrong when a question like yours was looked into.", _held_back("unsound"), "No check found the certified table wrong, or there is no figure to hold back."),
    "taken_back_figure": Claim("The certified figure for it is {n}.", _corrected, "The recall holds another figure, it is in doubt, or it is not established that everybody may see it."),
    # advice: it states nothing about the case
    "may_repeat": Claim("Until it is in place, the same question can go wrong in the same way.", None),
    "ask_again_later": Claim("Ask the question again before you use the figure.", None),
    "other_definition": Claim("If you expected another figure, it may follow another definition or period.", None),
    "say_which": Claim("If you say which one you mean, Genie One has less to choose from.", None),
    "still_wrong": Claim("If you still think it is wrong, open My feedback in Arbiter and choose Still wrong.", None),
    "still_unanswered": Claim("If it still cannot be answered, open My feedback in Arbiter and choose Still wrong.", None),
    "check_what_you_built": Claim("Please check anything you built or shared from this answer.", None),
    "which_figure": Claim("Open My feedback in Arbiter and choose Still wrong to tell us which figure you expected.", None),
}
_SHAPES = {name: c.shape for name, c in CLAIMS.items()}


def _true(name: str, f: dict) -> list[str] | None:
    """Every form of this sentence that is true now, the latest finding last. None when the facts do not cover it."""
    c = CLAIMS[name]
    if c.holds is None:
        return [c.text]
    try:
        return [c.say(**v) for v in c.holds(f)]
    except Unknown:
        return None


def split(text: str) -> list[str]:
    """The sentences of a text. What stands in double quotes is never cut, whatever a question holds."""
    held: list[str] = []
    masked = re.sub(r'"[^"]*"', lambda m: held.append(m.group(0)) or f"\x00{len(held) - 1}\x00", str(text or ""))
    out = [re.sub(r"\x00(\d+)\x00", lambda m: held[int(m.group(1))], s.strip()) for s in re.split(r"(?<=[.!?])\s+|\n+", masked)]
    return [s for s in out if s]


def report(text: str, f: dict) -> list[dict]:
    """Each sentence of a text with whether it is true now: True, False, or None when it is advice or could not be checked."""
    out = []
    for s in split(text):
        name = next((n for n, shape in _SHAPES.items() if shape.fullmatch(s)), None)
        if name is None:
            out.append({"claim": None, "sentence": s, "true": False, "why": "Arbiter has no record that this sentence could be checked against."})
            continue
        true = _true(name, f)
        ok = None if true is None or CLAIMS[name].holds is None else s in true
        out.append({"claim": name, "sentence": s, "true": ok, "why": CLAIMS[name].why if ok is False else None})
    return out


def check(claim: str, f: dict) -> bool | None:
    """Whether a claim (its name in the table) or a whole text is true of these facts. For a text: False when one sentence is
    not true, True when every statement in it is, None when something in it could not be checked."""
    if not f:
        return None
    if claim in CLAIMS:
        true = _true(claim, f)
        return None if true is None or CLAIMS[claim].holds is None else bool(true)
    rows = report(claim, f)
    if any(r["true"] is False for r in rows):
        return False
    return None if not rows or any(r["true"] is None and CLAIMS[r["claim"]].holds for r in rows) else True


def sentence(outcome: str, f: dict) -> str | None:
    """The sentence for a claim, with its figures filled in, when it is true of these facts. None when it is not, or cannot be told."""
    true = _true(outcome, f) if outcome in CLAIMS and f else None
    return true[-1] if true else None


def compose(names: list, f: dict, sep: str = " ") -> str:
    """The sentences of these claims that are true, in this order. What is not true is left out, never reworded. Of claims
    given together in a tuple, the first true one is said."""
    return sep.join(s for n in names if (s := next((x for one in ([n] if isinstance(n, str) else n) if (x := sentence(one, f))), None)))


__all__ = ["CLAIMS", "about", "check", "compose", "doubt", "facts", "hours", "num", "report", "sentence", "split"]
