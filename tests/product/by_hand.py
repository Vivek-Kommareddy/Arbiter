"""What a text to a person claims, read by hand and held against the rows of the store. Written without core/truth.py: it
reads the words, never the claim names, and goes to the rows itself. A sentence this file has no rule for is a fault too:
nobody has said what it would take to make it true."""
from __future__ import annotations

import re
from datetime import datetime, timedelta

LEFT = {"handed_off", "watching", "confirmed"}
CHANGES = {"ontology_page", "agent_instruction", "clarification_rule"}
FIGURE = re.compile(r"-?\d[\d,]*(?:\.\d+)?")


class Case:
    """The rows about one case, however they were read."""

    def __init__(self, verdict, findings, fixes, thumb=None, question=None, recall=None, earlier=(), asked=None, cited=(), looked_at=None):
        """`asked` and `cited`: when this person asked, and what their own answer read. `looked_at`: finding -> when the question was asked that it was measured for."""
        self.asked, self.cited, self.looked_at = asked, set(cited or ()), looked_at
        self.v, self.findings, self.fixes, self.thumb, self.question, self.recall, self.earlier = verdict or {}, findings, fixes, thumb, question, recall, list(earlier)

    def values(self, claim):
        return [f["value"] or {} for f in self.findings if f["claim"] == claim]

    def causes(self):
        return {self.v.get("sub_cause") or self.v.get("verdict")} | {str(c.get("cause")).rsplit(":", 1)[-1] for c in self.v.get("contributing") or []}

    def left(self, kind, tool=None):
        rows = [f for f in self.fixes if f["type"] == kind and f["state"] in LEFT and f["handed_off_at"]]
        if tool is not None:
            rows = [f for f in rows if ((f.get("cause") or self.v.get("sub_cause")) == "tool_error") == tool]
        return rows

    def open_to_all(self):
        return any(f["claim"] == "visibility_full" for f in self.findings) and not any(f["claim"] in ("visibility_scoped", "visibility_unknown") for f in self.findings)

    def sick(self, check):
        rows = [f for f in self.findings if f["claim"] == "source_unhealthy" and f["value"].get("check") == check and f["value"].get("material") != "no"]
        return [f for f in rows if not self.recall or self.cited & {f["value"].get("asset"), f["value"].get("cited")}]

    def since(self, check):
        """How many hours before THIS person asked the table was last loaded, or changed. Worked out from the moment itself: a
        recall goes to somebody who asked at another time than the question the age was measured for."""
        out = []
        for f in self.sick(check):
            age = f["value"].get("age_hours")
            if age is None or not self.recall:
                out += [] if age is None else [age]
                continue
            measured, mine = when(self.looked_at(f)), when(self.asked)
            moment = measured - timedelta(hours=age)
            if moment < mine and (mine <= measured or check != "freshness"):        # after the measurement another load may have come
                out.append((mine - moment) / timedelta(hours=1))
        return out

    def every_owner_told(self):
        tables = {f["value"].get("asset") for c in ("freshness", "quality", "changed_just_before") for f in self.sick(c)} - {None}
        return len(tables) < 2 or all(any(f"`{t}`" in f["draft"] for f in self.left("data_incident", tool=False)) for t in tables)


def when(text):
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def close(text: str, value) -> bool:
    """The figure as it may be rounded for reading: within a thousandth of what it is, so 0.042 is never 0.0."""
    if not isinstance(value, (int, float)):
        return False
    m = FIGURE.search(text)
    return bool(m) and abs(float(m.group(0).replace(",", "")) - value) <= 0.001 * abs(value)


def about_hours(text: str, value) -> bool:
    """A length of time: right to the hour, or to six minutes where it is short."""
    m = FIGURE.search(text)
    return bool(m) and abs(float(m.group(0).replace(",", "")) - value) <= (0.501 if value >= 9.9 else 0.0501)


CAUSE_WORDS = {
    "not the certified one": "wrong_source", "another measure": "wrong_metric_definition", "another period than": "wrong_time_window", "not the right one for this subject": "wrong_agent",
    "was not written down": "missing_knowledge", "should have asked": "should_have_asked", "refused access": "access_gap", "tool stopped": "tool_error", "rows more than once": "wrong_join_grain",
    "filters of the answer": "wrong_filter", "calculated in another way": "wrong_aggregation", "wrong unit or scale": "presentation_error", "set earlier in the conversation": "lost_context"}


def judge(sentence: str, c: Case) -> bool | None:
    """True or false of these rows. None: it asserts nothing. Raises where there is no rule for it."""
    s, wrong, right = sentence, c.values("answer_incorrect"), c.values("answer_correct")
    given, quote = re.sub(r'"[^"]*"', "", s), re.search(r'"([^"]*)"', s)
    if quote and quote.group(1) != " ".join(str(c.question or "").replace('"', "'").split()):
        return False
    if s.startswith(("If ", "Until ", "Ask the question", "Please check", "Open My feedback")):
        return None
    if "flagging" in s or "as unhelpful" in s:
        return c.thumb == "down"
    if s.startswith(("You asked", "Your question:")):
        return bool(quote)
    if s == "The answer was wrong.":
        return c.v.get("verdict") == "ai_wrong" and c.v.get("sub_cause") not in ("access_gap", "tool_error", "should_have_asked")
    if s.startswith("It said"):
        return any(close(given, v.get("answer_value")) for v in wrong)
    if s.startswith("The certified figure is not shown"):
        return bool(wrong) and not c.open_to_all()
    if s.startswith("The certified figure is"):
        return c.open_to_all() and c.v.get("verdict") != "data_wrong" and any(close(given, v.get("verified_value")) for v in (wrong if c.v.get("verdict") == "ai_wrong" else right))
    if s.startswith("The answer you received:"):
        return bool(c.recall) and close(given, c.recall["wrong_value"])
    if s.startswith("Corrected figure: not known"):
        return bool(c.recall) and c.recall["corrected_value"] is None
    if s.startswith("Corrected figure: not shown"):
        return bool(c.recall) and c.recall["corrected_value"] is not None and not c.open_to_all()
    if s.startswith("Corrected figure:"):
        return bool(c.recall) and c.open_to_all() and close(given, c.recall["corrected_value"])
    if s.startswith("An answer you received was wrong"):
        return bool(c.recall) and c.recall["corrected_value"] is not None and c.v.get("verdict") in ("ai_wrong", "data_wrong")
    if s.startswith("An answer you received was read from data"):
        return bool(c.recall) and c.v.get("verdict") == "data_wrong"
    for words, cause in CAUSE_WORDS.items():
        if words in s:
            return cause in c.causes() and ("question like yours" not in s or c.v.get("verdict") == "ai_wrong")
    for words, kind in (("definition page has been sent", "ontology_page"), ("instructions of the agent has been sent", "agent_instruction"), ("rule to ask first has been sent", "clarification_rule"),
                        ("asked to decide about access", "access_request"), ("asked to settle", "decision_brief")):
        if words in s:
            return bool(c.left(kind))
    if s.startswith("The owner of the data has been told"):
        return bool(c.left("data_incident", tool=False)) and c.every_owner_told()
    if s.startswith("The team that runs the platform has been told"):
        return bool(c.left("data_incident", tool=True))
    if s.startswith("In a test,"):
        sent = [f for k in CHANGES for f in c.left(k)]
        return bool(sent) and all((f["proof"] or {}).get("status") == "passed" for f in sent)
    if s.startswith("The same problem was reported before"):
        days = [f["handed_off_at"][:10] for f in c.earlier if f["state"] in LEFT and f["handed_off_at"] and f["type"] not in ("reply", "explanation", "follow_up", "recall_notice", "decision_brief")]
        return bool(days) and max(days) in s
    if s.startswith("The data behind the answer was not right"):
        return "data_wrong" in c.causes()
    if s.startswith("The answer matched what the table held"):
        return c.v.get("verdict") == "data_wrong" and bool(right) and not wrong
    if s.startswith("One table had not been updated"):
        return any(about_hours(given, n) for n in c.since("freshness"))
    if s.startswith("One table was out of date"):
        return c.recall["reason"] == "source_was_stale" if c.recall else bool(c.sick("freshness"))
    if s.startswith("One table failed a quality check"):
        return bool(c.sick("quality"))
    if s.startswith("One table had changed"):
        return any(about_hours(given, n) for n in c.since("changed_just_before"))
    if s == "The figure was right.":
        return c.v.get("verdict") == "belief_wrong"
    if s.startswith(("We calculated it again", "We compared it")):
        return bool(right) and not wrong
    if s.startswith("We found nothing wrong with the data"):
        return bool(c.values("source_healthy")) and not c.values("source_unhealthy")
    if s.startswith("More than one certified definition"):
        return c.v.get("verdict") == "org_disagrees" and (any(v.get("definitions", 0) >= 2 for v in c.values("dual_definition")) or len({v.get("definition") for v in c.values("definition_match")}) >= 2)
    if s.startswith("Teams rate"):
        return c.v.get("verdict") == "org_disagrees" and any(v.get("teams_up") and v.get("teams_down") for v in c.values("rating_split"))
    if s.startswith("People do not agree"):
        return c.v.get("verdict") == "org_disagrees"
    if s.startswith("We could not establish"):
        return c.v.get("verdict") == "unresolved"
    if s.startswith("A person read the case"):
        return bool(c.v.get("reviewer"))
    raise AssertionError(f"no rule says what makes this true: {s!r}")


def sentences(text: str) -> list[str]:
    """Cut at a full stop that ends a sentence, never inside a quoted question."""
    out, start, inside = [], 0, False
    for i, ch in enumerate(text):
        inside ^= ch == '"'
        if not inside and (ch == "\n" or (ch in ".?!" and (i + 1 == len(text) or text[i + 1].isspace()))):
            out.append(text[start:i + 1].strip())
            start = i + 1
    return [s for s in out + [text[start:].strip()] if s]


def lies(text: str, c: Case) -> list[str]:
    """The untrue sentences. Two figures that differ and are shown as one are a lie too, whichever is read first."""
    said = sentences(text)
    given, right = (next((FIGURE.search(s).group(0) for s in said if s.startswith(w) and FIGURE.search(s)), None) for w in (("It said", "The answer you received:"), ("The certified figure is", "Corrected figure:")))
    return [s for s in said if judge(s, c) is False] + ([f"both figures are shown as {given}"] if given and given == right else [])


def blanks(text: str) -> list[str]:
    """Places where a figure or a name should stand and does not."""
    return re.findall(r"not available|\bNone\b|\bnull\b|\bnan\b|\(\s*\)|: \.|  +|\{\w*\}|\s\.", re.sub(r'"[^"]*"', '"q"', text))


def of(store, fix: dict) -> Case:
    """The rows behind one draft in the store."""
    case = store.get("cases", fix["case_id"])
    verdicts = [v for v in store.select("verdicts", {"case_id": fix["case_id"]}, order="created_at asc") if not v["superseded"]]
    rid = (fix["undo"] or {}).get("recall_id") if fix["type"] == "recall_notice" else None
    recall = store.get("recalls", rid) if rid else None
    turn = recall["turn_id"] if recall else case["turn_id"]
    row = store.get("turns_redacted", turn) or {}
    log = [a for a in store.select("activity_log", {"subject": case["case_id"]}, order="time asc") if a["action"] in ("case.opened", "case.reopened") and a["detail"].get("turn_id")]

    def looked_at(finding):         # the question the case was about when this was found
        before = [a for a in log if a["time"] <= (finding.get("created_at") or "9")] or log[:1]
        return store.get("turns_redacted", before[-1]["detail"]["turn_id"] if before else case["turn_id"])["time"]
    earlier = store.select("fixes", {"case_id": case["related_cases"][0]}) if (case["note"] or "").startswith("known pattern") and case["related_cases"] else []
    return Case(verdicts[-1] if verdicts else None, store.select("findings", {"case_id": fix["case_id"]}), [f for f in store.select("fixes", {"case_id": fix["case_id"]}) if f["fix_id"] != fix["fix_id"]],
                (store.get("signals", turn) or {}).get("thumb"), row.get("question"), recall, earlier, row.get("time"), row.get("cited_assets"), looked_at)
