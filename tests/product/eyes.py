"""A second reader of everything people are sent or shown, apart from the code that writes it and from tests/product/by_hand.py.

It is given one sentence and the database file, and nothing else: plain SQL over the rows, and its own reading of the words.
It imports nothing of Arbiter. Where a claim can be checked at its source it is: how often a question was asked again is
counted in `reruns`, a thumb is read in `signals`, a figure in the answer itself. Only what an agent saw outside the store
(the state of a table, the certified figure) is taken from the finding that recorded it.

A sentence no rule covers is a fault: nobody has said what would make it true.
"""
from __future__ import annotations

import json
import re

OUT = ("handed_off", "watching", "confirmed")
TO_PEOPLE = ("reply", "explanation", "follow_up", "recall_notice")
NO_ANSWER = ("access_gap", "tool_error", "should_have_asked")
NUM = r"-?\d[\d,]*(?:\.\d+)?"
TITLE = {"ontology_page": "definition page", "agent_instruction": "agent instruction", "clarification_rule": "rule to ask first", "access_request": "access request", "data_incident": "data incident", "reply": "reply",
         "decision_brief": "decision brief", "follow_up": "question to the person", "explanation": "explanation", "recall_notice": "recall notice"}
STANDS = {"drafted": "drafted", "proving": "being tested", "awaiting_approval": "waiting for a decision", "approved": "approved, not sent yet", "handed_off": "sent", "watching": "sent, being watched", "confirmed": "sent, watch ended",
          "rejected": "refused", "reverted": "rolled back", "failed": "could not be sent"}
CALLED = {"wrong_source": "read from the wrong table", "wrong_metric_definition": "used another measure", "wrong_time_window": "covered another period", "wrong_agent": "answered by the wrong agent", "missing_knowledge": "no definition was written down",
          "should_have_asked": "should have asked which figure was meant", "access_gap": "refused access to the data", "tool_error": "a tool failed", "wrong_join_grain": "counted rows more than once", "wrong_filter": "used other filters",
          "wrong_aggregation": "calculated another way", "presentation_error": "wrong unit or scale", "lost_context": "lost what was said earlier", "data_wrong": "the data was wrong", "org_disagrees": "the definition is contested",
          "belief_wrong": "the answer was right", "unresolved": "not settled", "ai_wrong": "the answer was wrong"}
PART = {"table": "source", "measure": "measure", "calculation": "aggregate", "period": "window", "filters": "filter", "joins": "join", "grouping": "grain", "rows read": "rows", "agent": "agent", "unit": "unit"}
AS_TOLD = {"not the certified one for this figure": "wrong_source", "another measure than the certified one": "wrong_metric_definition", "covered another period": "wrong_time_window", "not the right one for this subject": "wrong_agent",
           "not written down where genie one looks": "missing_knowledge", "should have asked which": "should_have_asked", "refused access to the data": "access_gap", "a tool stopped or ran out of time": "tool_error",
           "counted rows more than once": "wrong_join_grain", "filters of the answer": "wrong_filter", "calculated in another way": "wrong_aggregation", "wrong unit or scale": "presentation_error", "set earlier in the conversation": "lost_context"}


def plain(x) -> str:
    """A name as it is read: no underscores, no quotes, no case, short forms written out."""
    return " ".join({"avg": "average", "pct": "percent", "rx": "prescription"}.get(w, w) for w in re.sub(r"[`_\"']", " ", str(x or "")).lower().split())


def figure(text: str) -> float | None:
    m = re.search(NUM, text or "")
    return float(m.group(0).replace(",", "")) if m else None


def near(shown, value, by: float = 0.001) -> bool:
    """A figure as it may be rounded for reading: within a thousandth, so 0.042 is never 0.0."""
    shown = figure(shown) if isinstance(shown, str) else shown
    return isinstance(value, (int, float)) and shown is not None and abs(shown - value) <= by * abs(value)


def span(shown: str, hours) -> bool:
    """A length of time: to the hour, to six minutes where it is short."""
    return isinstance(hours, (int, float)) and abs(figure(shown) - hours) <= (0.501 if hours >= 9.9 else 0.0501)


class Rows:
    """What the database holds about one case at this moment. `to`: the row of the text that is read, where it is one."""

    def __init__(self, db, case_id: str, to: dict | None = None):
        self.db, self.id, self.to = db, case_id, to or {}
        self.case = self.all("cases", "case_id = ?", case_id)[0]
        self.verdicts = self.all("verdicts", "case_id = ? order by created_at", case_id)
        self.v = next((v for v in reversed(self.verdicts) if not v["superseded"]), {})
        self.found = self.all("findings", "case_id = ?", case_id)
        self.fixes = self.all("fixes", "case_id = ? order by created_at", case_id)
        self.since = min((f["created_at"] for f in self.found if f["created_at"]), default="")
        self.runs = [r for r in self.all("reruns", "case_id = ?", case_id) if r["created_at"] >= self.since]
        undo = self.to.get("undo") or {}
        self.recall = (self.all("recalls", "recall_id = ?", undo["recall_id"]) or [None])[0] if undo.get("recall_id") else None
        self.turn = self.recall["turn_id"] if self.recall else self.case["turn_id"]
        self.asked = (self.all("turns_redacted", "turn_id = ?", self.turn) or [{}])[0]
        self.signal = (self.all("signals", "turn_id = ?", self.turn) or [{}])[0]

    def all(self, table: str, where: str, *args) -> list[dict]:
        cur = self.db.execute(f"select * from {table} where {where}", args)
        names, out = [d[0] for d in cur.description], []
        for row in cur.fetchall():
            r = dict(zip(names, tuple(row)))
            for k, x in r.items():
                if isinstance(x, str) and x[:1] in "[{":
                    try:
                        r[k] = json.loads(x)
                    except ValueError:
                        pass
            out.append(r)
        return out

    def claims(self, *names) -> list[dict]:
        return [f["value"] if isinstance(f["value"], dict) else {} for f in self.found if f["claim"] in names]

    def any(self, claim: str, ok=lambda v: True) -> bool:
        return any(ok(v) for v in self.claims(claim))

    @property
    def verdict(self) -> str | None:
        return self.v.get("verdict")

    def causes(self) -> set:
        return {self.v.get("sub_cause") or self.verdict} | {str(c.get("cause")).split(":")[-1] for c in self.v.get("contributing") or []}

    def left(self, *kinds) -> list[dict]:
        return [f for f in self.fixes if f["type"] in kinds and f["state"] in OUT and f["handed_off_at"] and f["fix_id"] != self.to.get("fix_id")]

    def for_all(self) -> bool:
        return self.any("visibility_full") and not self.claims("visibility_scoped", "visibility_unknown")

    def sick(self, *checks) -> list[dict]:
        return [v for v in self.claims("source_unhealthy") if v.get("check") in checks and v.get("material") != "no"]

    def variants(self) -> tuple[int, int]:
        """(asked, failed by the majority of their runs) among the related questions, counted in the reruns themselves."""
        by: dict = {}
        for r in self.runs:
            if r["purpose"] == "hunt":
                by.setdefault(r["question"], []).append(r["judge"] == "fail")
        return len(by), sum(sum(x) * 2 > len(x) for x in by.values())

    def reported(self) -> list[dict]:
        """The signals of the answers the case held when it was looked into. Others can have joined it since."""
        return [s for t in self.case["turn_ids"] or [self.turn] for x in self.all("turns_redacted", "turn_id = ?", t) if x["time"] <= (self.since or "9") for s in self.all("signals", "turn_id = ?", t)]

    def similar(self) -> int:
        return self.db.execute("select count(*) from turns_redacted where pattern_key = ?", (self.case["pattern_key"] or self.asked.get("pattern_key"),)).fetchone()[0]


RULES: list[tuple] = []


def rule(pattern: str):
    def keep(fn):
        RULES.append((re.compile(pattern, re.S), fn))
        return fn
    return keep


def _is(pattern: str, fn) -> None:
    RULES.append((re.compile(pattern, re.S), fn))


ADVICE = lambda r, m: None      # noqa: E731    it asserts nothing about the case

# ---- what is sent to a person ------------------------------------------------------------------------------------------
_is(r"(If you (still|expected|say)|If it still|Until it is in place|Ask the question again|Please check anything|Open My feedback|Say which|You will find|Choose Still wrong|The same question can go wrong|Until then, check|Check the figure).*", ADVICE)
_is(r'Thank you for flagging the answer to "(.*)"\.', lambda r, m: r.signal.get("thumb") == "down" and quoted(r, m[1]))
_is(r'You marked the answer to "(.*)" as unhelpful\.', lambda r, m: r.signal.get("thumb") == "down" and quoted(r, m[1]))
_is(r'(?:You asked|Your question:) "(.*)"\.', lambda r, m: quoted(r, m[1]))
_is(r"The answer was wrong\.", lambda r, m: r.verdict == "ai_wrong" and r.v["sub_cause"] not in NO_ANSWER)
_is(r"It said (.*)\.", lambda r, m: r.any("answer_incorrect", lambda v: near(m[1], v.get("answer_value"))) and said_so(r, m[1]))
_is(r"The certified figure is not shown here, because it was not established that everybody may see it\.", lambda r, m: bool(r.claims("answer_incorrect")) and not r.for_all())
_is(r"The certified figure is (.*)\.", lambda r, m: r.for_all() and r.verdict != "data_wrong" and any(near(m[1], v.get("verified_value")) for v in r.claims("answer_incorrect", "answer_correct")))
_is(r"The answer you received: (.*)\.", lambda r, m: bool(r.recall) and near(m[1], r.recall["wrong_value"]) and said_so(r, m[1]))
_is(r"Corrected figure: not known yet\.", lambda r, m: bool(r.recall) and r.recall["corrected_value"] is None)
_is(r"Corrected figure: not shown here.*", lambda r, m: bool(r.recall) and r.recall["corrected_value"] is not None and not r.for_all())
_is(r"Corrected figure: (.*)\.", lambda r, m: bool(r.recall) and r.for_all() and near(m[1], r.recall["corrected_value"]))
_is(r"An answer you received was wrong\.", lambda r, m: bool(r.recall) and r.recall["corrected_value"] is not None and not near(r.recall["wrong_value"], r.recall["corrected_value"]) and r.verdict in ("ai_wrong", "data_wrong"))
_is(r"An answer you received was read from data that was not right\.", lambda r, m: bool(r.recall) and r.verdict == "data_wrong")
_is(r"A correction to the (.*) has been sent to (?:the people who keep it|its owner)\.", lambda r, m: bool(r.left(next(k for k, t in {"ontology_page": "definition page", "agent_instruction": "instructions of the agent", "clarification_rule": "rule to ask first"}.items() if t == m[1]))))
_is(r"A rule to ask first has been sent.*", lambda r, m: bool(r.left("clarification_rule")))
_is(r"The owner of the data has been asked to decide about access\.", lambda r, m: bool(r.left("access_request")))
_is(r"Data governance has been asked to settle which definition stands\.", lambda r, m: bool(r.left("decision_brief")))
_is(r"The team that runs the platform has been told\.", lambda r, m: any(f["cause"] == "tool_error" for f in r.left("data_incident")))
_is(r"The owner of the data has been told\.", lambda r, m: any(f["cause"] != "tool_error" for f in r.left("data_incident")) and all(any(f"`{t}`" in f["draft"] for f in r.left("data_incident")) for t in two_or_more({v.get("asset") for v in r.sick("freshness", "quality", "changed_just_before")} - {None})))
_is(r"The data behind the answer was not right\.", lambda r, m: "data_wrong" in r.causes())
_is(r"The answer matched what the table held\.", lambda r, m: r.verdict == "data_wrong" and bool(r.claims("answer_correct")) and not r.claims("answer_incorrect"))
_is(r"One table had not been updated for (.*) hours when you asked\.", lambda r, m: any(span(m[1], v.get("age_hours")) for v in r.sick("freshness")))
_is(r"One table had changed (.*) hours before.*", lambda r, m: any(span(m[1], v.get("age_hours")) for v in r.sick("changed_just_before")))
_is(r"One table was out of date when you asked\.", lambda r, m: r.recall["reason"] == "source_was_stale" if r.recall else bool(r.sick("freshness")))
_is(r"One table failed a quality check.*", lambda r, m: bool(r.sick("quality")))
_is(r"The figure was right\.", lambda r, m: r.verdict == "belief_wrong" and not r.claims("answer_incorrect"))
_is(r"We calculated it again from the certified source and got the same result\.|We compared it with the certified figure, and they agree\.", lambda r, m: any(near(v.get("answer_value"), v.get("verified_value"), max(0.02, v.get("tolerance") or 0)) for v in r.claims("answer_correct")) and not r.claims("answer_incorrect"))
_is(r"We found nothing wrong with the data behind it\.", lambda r, m: bool(r.claims("source_healthy")) and not r.claims("source_unhealthy"))
_is(r"More than one certified definition of this figure exists\.", lambda r, m: r.verdict == "org_disagrees" and (r.any("dual_definition", lambda v: (v.get("definitions") or 0) > 1) or len({v.get("definition") for v in r.claims("definition_match")}) > 1))
_is(r"Teams rate the same answer differently\.", lambda r, m: r.verdict == "org_disagrees" and r.any("rating_split", lambda v: v.get("teams_up") and v.get("teams_down")))
_is(r"We could not establish what went wrong\.", lambda r, m: r.verdict == "unresolved")
_is(r"A person read the case\.", lambda r, m: bool(r.v.get("reviewer")))
_is(r"In a test, .*", lambda r, m: bool(r.left("ontology_page", "agent_instruction", "clarification_rule")) and all((f["proof"] or {}).get("status") == "passed" for f in r.left("ontology_page", "agent_instruction", "clarification_rule")))
_is(r"The same problem was reported before.*?(\d{4}-\d\d-\d\d).*", lambda r, m: m[1] in {f["handed_off_at"][:10] for c in r.case["related_cases"] or [] for f in r.all("fixes", "case_id = ?", c) if f["state"] in OUT and f["handed_off_at"] and f["type"] not in TO_PEOPLE})


@rule(r"(?:With a question like yours, )?(?:The|the|A|a|Genie One|It|it) .*")
def _cause_told(r: Rows, m):
    """The cause, as a person is told it. Where the SQL was compared at that very part and is the same there, it is not it."""
    s = m[0].lower()
    name = next((c for words, c in AS_TOLD.items() if words in s), None)
    if name is None:
        return NotImplemented
    looked = [v.get("outcome") for v in r.claims("sql_part") if v.get("part") == {"wrong_source": "source", "wrong_metric_definition": "measure", "wrong_time_window": "window", "wrong_agent": "agent", "wrong_join_grain": "join",
                                                                                 "wrong_filter": "filter", "wrong_aggregation": "aggregate"}.get(name)]
    return name in r.causes() and ("like yours" in s or "different" in looked or "same" not in looked)


def two_or_more(names: set) -> set:
    return names if len(names) > 1 else set()


def quoted(r: Rows, text: str) -> bool:
    mine = " ".join(str(r.asked.get("question") or "").replace('"', "'").split())
    return bool(text) and (text == mine or text.endswith(("...", "…")) and mine.startswith(text.rstrip(".… ")))


def said_so(r: Rows, text: str) -> bool:
    """The figure stands in the answer that was given, as far as that was kept. It may be written short there (1.2 million)."""
    there = [float(x.replace(",", "")) for x in re.findall(NUM, str(r.asked.get("answer") or ""))]
    return not there or any(near(text, x * k, 0.006) for x in there for k in (1, 1e3, 1e6, 1e9, 0.01, 100))


# ---- what is sent to an owner ------------------------------------------------------------------------------------------
def _table(r: Rows, text: str, claim: str, key: str, **more) -> bool:
    return any(v.get(key) == text and all(v.get(k) == x for k, x in more.items()) for v in r.claims(claim))


ABOUT = r'(?:# (?:Authoritative source|Definition|New page|Contested definition): (?P<metric>\S.*))'
_is(ABOUT, lambda r, m: plain(m["metric"]) == plain(r.case["metric"]) or not r.case["metric"])
_is(r'Questions like "(.*)" must be answered from (?:`(.*)`|the certified source for this metric)\.', lambda r, m: quoted(r, m[1]) and "wrong_source" in r.causes() and (not m[2] or certified(r, "source", m[2])))
_is(r'Questions like "(.*)" were answered with another measure\.', lambda r, m: quoted(r, m[1]) and "wrong_metric_definition" in r.causes())
_is(r"State the definition, its numerator.*|Add the definition and name.*|Decide whether their group.*|Narrow the description.*|Decision needed:.*|What a ruling covers.*|No exact change is attached:.*|Check that the earlier change is still in place.*|The evidence is with case .*", ADVICE)
_is(r"The answer read `(.*?)`(?: and `(.*?)`)?, which (?:is|are) not certified for this metric\.", lambda r, m: m[1] != (r.to.get("patch") or {}).get("to") and m[1] in (r.asked["cited_assets"] or []) + [v.get("found") for v in r.claims("sql_part") if v.get("part") == "source"] + [v.get("asset") for v in r.claims("context_cause")])
_is(r"As far as is on record, the answer came from `(.*)` already\.", lambda r, m: m[1] in (r.asked["cited_assets"] or []) + [r.asked.get("agent")])
_is(r'The ontology holds no definition for the metric behind "(.*)"\.', lambda r, m: quoted(r, m[1]) and "missing_knowledge" in r.causes() and not r.any("experiment", lambda v: v.get("name") == "ontology_lookup" and v.get("outcome") == "refutes"))
_is(r'Instruction for the agent: .*?as in "(.*)", filter to exactly that period\.', lambda r, m: quoted(r, m[1]) and "wrong_time_window" in r.causes())
_is(r'Agent description: questions like "(.*)" belong to (?:`(.*)`|the agent that owns .*)\.', lambda r, m: quoted(r, m[1]) and "wrong_agent" in r.causes() and (not m[2] or certified(r, "agent", m[2])))
_is(r"They went to `(.*)`\.", lambda r, m: m[1] == r.asked.get("agent") or m[1] in (r.asked["cited_assets"] or []) + [v.get("asset") for v in r.claims("context_cause")])
_is(r'(?:Clarification rule|Unit rule for the agent|Instruction for the agent):.*', lambda r, m: bool(r.to) and r.to.get("cause") in r.causes())
_is(r'Access request: a person asking "(.*)" was refused on (?:`(.*)`|a table it needs)\.', lambda r, m: quoted(r, m[1]) and "access_gap" in r.causes() and (not m[2] or m[2] in (r.asked["cited_assets"] or []) + [v.get("asset") for v in r.claims("context_cause")]))
_is(r'Incident: Genie One failed on "(.*)" with a tool error or timeout\.', lambda r, m: quoted(r, m[1]) and "tool_error" in r.causes())
_is(r"The answer cites (`.*`)\.", lambda r, m: all(a in (r.asked["cited_assets"] or []) for a in re.findall(r"`(.*?)`", m[1])))
_is(r"Asset involved: `(.*)`\.", lambda r, m: m[1] in [v.get("asset") for v in r.claims("context_cause")])
_is(r"Similar turns on record: (\d+)\.", lambda r, m: int(m[1]) <= r.similar() and r.any("impact", lambda v: v.get("similar_turns") == int(m[1])) or int(m[1]) == 1 and not r.claims("impact"))
_is(r"Impact tier: (\d)\.", lambda r, m: int(m[1]) == int((r.claims("impact") or [{}])[-1].get("tier") or 0))
_is(r"Answer given: (.*)\.", lambda r, m: any(near(m[1], v.get("answer_value")) for v in r.claims("answer_incorrect", "answer_correct")) and said_so(r, m[1]))
_is(r"Certified figure: (.*)\.", lambda r, m: any(near(m[1], v.get("verified_value")) for v in r.claims("answer_incorrect")))
_is(r"Reach: (\d+) of (\d+) question variants failed the same way\.", lambda r, m: (int(m[2]), int(m[1])) == r.variants() and m[1] != "")
_is(r"Reach was not measured\.", lambda r, m: r.variants()[0] == 0)
_is(r'The answer to "(.*)" rests on `(.*)`, and (.*)\.', lambda r, m: quoted(r, m[1]) and "data_wrong" in r.causes() and state_of(r, m[2], m[3]))
_is(r'The answer to "(.*)" rests on .*not on record\.?', lambda r, m: quoted(r, m[1]) and "data_wrong" in r.causes() and bool(r.v.get("reviewer")))
_is(r'The answer to "(.*)" follows a definition that not everybody shares\.', lambda r, m: quoted(r, m[1]) and r.verdict == "org_disagrees")
_is(r'The answer to "(.*)" is rated up by some teams and down by others\.', lambda r, m: quoted(r, m[1]) and r.any("rating_split", lambda v: v.get("teams_up") or v.get("teams_down")))
_is(r"- Teams that (accept the answer|reject it): (.*)", lambda r, m: r.any("rating_split", lambda v: {plain(t) for t in m[2].split(", ")} - {"a small team", "small teams", "some small teams", "none on record"} <= {plain(t) for t in v.get("teams_up" if m[1][0] == "a" else "teams_down") or []}))
_is(r"- Certified definitions on record: (\d+)", lambda r, m: r.any("dual_definition", lambda v: v.get("definitions") == int(m[1])) or len(r.claims("definition_match")) == int(m[1]))
_is(r"- `(.*?)`( \(the default\))?(?: gives (.*))?", lambda r, m: r.any("definition_match", lambda v: v.get("definition") == m[1] and bool(v.get("is_default")) == bool(m[2]) and (not m[3] or near(m[3], v.get("value")))))
_is(r"The answer that was given: (.*)\.", lambda r, m: any(near(m[1], v.get("answer_value")) for v in r.claims("answer_correct", "answer_incorrect")))
_is(r"Tried before: (\d+) earlier fix(?:es)? for this case, the last sent on (\S+), did not hold\.", lambda r, m: int(m[1]) <= len([f for f in r.fixes if f["type"] not in TO_PEOPLE and f["handed_off_at"] and f["created_at"] < r.to.get("created_at", "")]) and m[2] in {f["handed_off_at"][:10] for f in r.fixes if f["handed_off_at"]})
_is(r"The same question failed again.*", lambda r, m: (r.case["reopened"] or 0) > 0)


def certified(r: Rows, part: str, name: str) -> bool:
    """What is named as right is what the change says, and nothing on record calls it what the answer wrongly used."""
    return (r.to.get("patch") or {}).get("to", name) == name and name not in [v.get("found") for v in r.claims("sql_part") if v.get("part") == part and v.get("outcome") == "different"]


def state_of(r: Rows, table: str, said: str) -> bool:
    mine = [v for v in r.claims("source_unhealthy") if v.get("asset") == table and v.get("material") != "no"]
    if "a reviewer found" in said:
        return bool(r.v.get("reviewer"))
    hours = re.search(rf"({NUM}) hours", said)
    want = "freshness" if "updated" in said else "quality" if "quality check" in said else "changed_just_before" if said.startswith("it changed") else None
    return any((want is None or v.get("check") == want) and (not hours or span(hours[1], v.get("age_hours"))) for v in mine)


# ---- what My feedback says ---------------------------------------------------------------------------------------------
def _open(r, *states) -> bool:
    return r.case["state"] in states


_is(r"Thank you for telling us\.", lambda r, m: True)
_is(r"Arbiter is looking into what went wrong\.", lambda r, m: _open(r, "open", "enrich", "investigate", "verdict"))
_is(r"The case is open again, and Arbiter is looking into it once more\.", lambda r, m: _open(r, "open", "enrich", "investigate", "verdict") and r.case["reopened"] > 0)
_is(r"A person is reading your case\.", lambda r, m: _open(r, "review"))
_is(r"There is one question for you: which figure did you expect\?", lambda r, m: _open(r, "review") and any(f["type"] == "follow_up" and f["handed_off_at"] for f in r.fixes))
_is(r"What went wrong has been looked into\. What to do about it is being decided\.", lambda r, m: _open(r, "act", "prove") and bool(r.v))
_is(r"What was found has been sent to the people who can act on it\.(.*)", lambda r, m: _open(r, "close", "learn") and bool(corrections(r)) and (" watching " in m[1]) == any(f["state"] == "watching" for f in corrections(r)))
_is(r"A correction has been sent, and since then the question has gone wrong less often\.", lambda r, m: any((f["watch_result"] or {}).get("helped") is True for f in corrections(r)))
_is(r"(The data behind the answer was not right|People do not agree on what this figure should mean)\.( .*)?", lambda r, m: r.verdict == ("data_wrong" if m[1].startswith("The") else "org_disagrees") and _open(r, "close", "learn")
    and (not m[2] or bool(r.left("data_incident" if "owner" in m[2] else "decision_brief"))))
_is(r"It could not be established what went wrong\.", lambda r, m: r.verdict in (None, "unresolved") and _open(r, "close", "learn"))
_is(r"Something went wrong with this answer, and nothing has been sent about it\.", lambda r, m: r.verdict == "ai_wrong" and not any((f["watch_result"] or {}).get("helped") is not False for f in corrections(r)))
_is(r"A correction had been sent before you asked, and this answer still went wrong\.", lambda r, m: r.verdict == "ai_wrong" and any(f["handed_off_at"] < r.asked["time"] for f in corrections(r)) and not any((f["watch_result"] or {}).get("helped") is not False for f in mine_since(r)))
_is(r"The case was opened again after this was sent, so it may no longer be the last word\.", lambda r, m: bool(r.case["reopened_at"]) and any(f["type"] in ("reply", "explanation") and f["handed_off_at"] and f["handed_off_at"] < r.case["reopened_at"] for f in r.fixes))
_is(r"A reply to you was written and held back.*", lambda r, m: any(f["type"] in ("reply", "explanation") and f["state"] == "rejected" and str(f["reason"]).startswith("withdrawn") for f in r.fixes))
_is(r"The table behind this answer was out of date\. Whether the figure itself was wrong is not known\..*", lambda r, m: r.recall["reason"] == "source_was_stale" and r.recall["corrected_value"] is None)
_is(r"This answer was wrong\.(.*)", lambda r, m: r.recall["corrected_value"] is not None and not near(r.recall["wrong_value"], r.recall["corrected_value"]) and ("not shown" in m[1]) == (not r.for_all()))


def corrections(r: Rows) -> list[dict]:
    return [f for f in r.fixes if f["type"] not in TO_PEOPLE and f["state"] in OUT] + [f for c in (r.case["related_cases"] or [])[:1] if str(r.case["note"]).startswith("known pattern") for f in r.all("fixes", "case_id = ?", c) if f["type"] not in TO_PEOPLE and f["state"] in OUT]


def mine_since(r: Rows) -> list[dict]:
    """Corrections that left after this person asked. What was sent before cannot be about it."""
    return [f for f in corrections(r) if (f["handed_off_at"] or "") >= (r.asked.get("time") or "")]


# ---- what the case page and the desk show ------------------------------------------------------------------------------
@rule(r"(.+?)(?: \((.+?)\))?\. (Nothing to send for this|No explanation is drafted yet|No fix is drafted for it|[A-Z][a-z ]+: .+)\.")
def _cause_and_fix(r: Rows, m):
    name = next((k for k, x in CALLED.items() if x == m[1].lower()), None)
    if name is None:
        return NotImplemented
    mine = [f for f in r.fixes if str(f["cause"] or r.v.get("sub_cause") or r.verdict).split(":")[-1] == name and f["type"] not in ("reply", "follow_up", "recall_notice")]
    if ": " not in m[3]:
        return name in r.causes() and (name == "unresolved" if m[3].startswith("Nothing") else not mine)
    kind, state = m[3].split(": ", 1)
    return name in r.causes() and bool(mine) and (TITLE[mine[-1]["type"]], STANDS[mine[-1]["state"]]) == (kind.lower(), state)


STEP = {"Looked into": lambda r: r.case["state"] not in ("open", "enrich", "investigate"), "Verdict": lambda r: bool(r.v), "Read by a person": lambda r: bool(r.v.get("reviewer")) and r.case["state"] != "review",
        "Fix approved": lambda r: all(f["state"] in (*OUT, "approved", "failed", "check_at_target") for f in current(r) if f["type"] not in TO_PEOPLE and f["state"] != "rejected"),
        "Fix sent": lambda r: all(f["state"] in OUT for f in current(r) if f["type"] not in TO_PEOPLE and f["state"] != "rejected"),
        "Person told": lambda r: any(f["state"] in OUT for f in current(r) if f["type"] in ("reply", "explanation")), "Closed": lambda r: r.case["state"] in ("close", "learn")}


def current(r: Rows) -> list[dict]:
    return [f for f in r.fixes if (f["created_at"] or "") >= (r.case["reopened_at"] or "")]


def step(r: Rows, name: str, done: bool) -> bool:
    """One step of the way of a case: whether it is done."""
    return bool(STEP[name](r)) is done


_is(r"Nothing more is planned\. The case opens again if the same question goes wrong\.", lambda r, m: _open(r, "close", "learn") and not any(f["state"] in ("awaiting_approval", "approved", "watching", "check_at_target", "failed") for f in current(r)))
_is(r"A reviewer reads the evidence and confirms the verdict or gives another one\.( One question to the person waits for approval first\.)?", lambda r, m: _open(r, "review") and bool(m[1]) == any(f["type"] == "follow_up" and f["state"] == "awaiting_approval" for f in current(r)))
_is(r"The fix has been sent\. Arbiter watches whether the question goes right until (\S+)\.", lambda r, m: m[1] == max((f["watch_until"] or "")[:10] for f in r.fixes if f["state"] == "watching"))
_is(r"The (.*?) waits for a decision(?:, and (\d+) more)?\.", lambda r, m: m[1] in {TITLE[f["type"]] for f in waiting(r)} and len(waiting(r)) == 1 + int(m[2] or 0))
_is(r"The (.*?) is approved and has not left(?:, because .*?\. An admin can change that| ?\. It is being sent)\.", lambda r, m: m[1] in {TITLE[f["type"]] for f in r.fixes if f["state"] == "approved"})
_is(r"Arbiter is drafting and testing what to send\.", lambda r, m: _open(r, "act", "prove") and not waiting(r))
_is(r"Arbiter is looking into it again: what was sent before did not hold\.", lambda r, m: _open(r, "open", "enrich", "investigate", "verdict") and r.case["reopened"] > 0)
_is(r"Arbiter is looking into it\. Nobody has to do anything yet\.", lambda r, m: _open(r, "open", "enrich", "investigate", "verdict"))


def waiting(r: Rows) -> list[dict]:
    return [f for f in r.fixes if f["state"] == "awaiting_approval" and (f["type"] == "recall_notice" or f in current(r))]


_is(r"(?:Whether a policy limits who sees this figure was not established|A policy on .* can limit what a person sees .*)\. ?.*A reply leaves the certified figure out\.", lambda r, m: not r.for_all())
_is(r"No policy limits who sees this figure, so a reply may give it\.", lambda r, m: r.for_all())
_is(r"No person has reviewed this verdict\.", lambda r, m: bool(r.v) and not r.v.get("reviewer"))
_is(r"No question was asked again: reruns were off or not needed, so reach is not measured\.", lambda r, m: not r.runs)
_is(r"Reruns use a service identity, and here the failure did not repeat under it: the access experiments could not be read\.", lambda r, m: service(r))
_is(r"The failure does not repeat under the service identity (.*): the person's own access or context matters\.", lambda r, m: service(r) and any(x["identity"] == m[1] for x in r.runs))
_is(r"The question of (.*) to (.*) stayed open: (.*)", lambda r, m: objection(r, m[3]))
_is(r"(.*) did not run: .*\.", lambda r, m: r.any("skipped"))


def objection(r: Rows, asks: str) -> bool:
    """What one agent held against another rests on figures, tables and counts that are on record."""
    n = [float(x.replace(",", "")) for x in re.findall(rf"(?<![\w.]){NUM}(?![\w])", re.sub(r'"[^"]*"', "", asks))]
    figures = [x for v in r.claims("answer_incorrect", "answer_correct", "stated_expectation", "failure_region") for x in v.values() if isinstance(x, (int, float))]
    tables = re.findall(r"\b(?:\w+\.){2}\w+", asks)
    return all(any(near(x, y) for y in figures) for x in n) and all(t in str(r.found) for t in tables)


def service(r: Rows) -> bool:
    """The question went right when it was asked again, and the answer the person had did not."""
    again = [x for x in r.runs if x["purpose"] not in ("hunt", "proof", "benchmark", "ablation")]
    if r.asked.get("status") == "error":        # it ended in an error for the person: under the service identity an answer came back
        return any(x["answer_value"] is not None or x["judge"] == "pass" for x in r.runs)
    return not r.claims("answer_correct") and sum(x["judge"] == "pass" for x in again) > 0


_is(r"Recomputed (.*) from the certified route; the answer said (.*?)(?:\. They agree|, (.*)% apart \(tolerance (.*)%\))?\.", lambda r, m: any(near(m[1], v.get("verified_value")) and near(m[2], v.get("answer_value")) and (not m[3] or abs(float(m[3]) / 100 - abs(v["answer_value"] - v["verified_value"]) / max(abs(v["answer_value"]), abs(v["verified_value"]))) < 0.0051 and abs(float(m[4]) / 100 - (v.get("tolerance") or 0)) < 0.0051)
    for v in r.claims("answer_incorrect" if "agree" not in m[0] else "answer_correct")) and said_so(r, m[2]))
_is(r"Could not recompute the answer: (.*)\.", lambda r, m: r.any("answer_unverifiable") and not r.claims("answer_correct", "answer_incorrect") and ("holds no figure" not in m[1] or not re.search(r"(?<![\w-])\d[\d,.]*(?![\w-])", str(r.asked.get("answer") or "")) or r.any("answer_unverifiable", lambda v: v.get("reason") == "no_number")))
_is(r"Sources healthy at the time of the answer: (.*)\.", lambda r, m: r.any("source_healthy", lambda v: m[1].split(", ") == v.get("assets")))
_is(r"(\S+) is stale: last loaded (.*) hours before the answer\.(.*)", lambda r, m: any(v.get("asset") == m[1] and v.get("check") == "freshness" and span(m[2], v.get("age_hours")) and moved(v, m[3]) for v in r.claims("source_unhealthy")))
_is(r"(\S+) changed (.*) hours before the answer\.(.*)", lambda r, m: any(v.get("asset") == m[1] and v.get("check") == "changed_just_before" and span(m[2], v.get("age_hours")) and moved(v, m[3]) for v in r.claims("source_unhealthy")))
_is(r"(\S+) (?:failed a quality check|had .*|was only partly loaded|holds .*)\.(.*)", lambda r, m: any(v.get("asset") == m[1] and v.get("check") not in ("changed_just_before",) and moved(v, m[2]) for v in r.claims("source_unhealthy")))
_is(r"(\S+) was changed \((.*)\) (.*) hours before the answer\.", lambda r, m: any(v.get("asset") == m[1] and span(m[3], v.get("hours_before")) and plain(v.get("operation")) == plain(m[2]) for v in r.claims("source_changed")))
_is(r"The state of (\S+) is not known: .*", lambda r, m: _table(r, m[1], "source_unknown", "asset"))


def moved(v: dict, said: str) -> bool:
    return {"yes": " That changed the figure.", "no": " That did not change the figure."}.get(v.get("material"), "") == said


@rule(r"(Table|Measure|Calculation|Period|Filters|Joins|Grouping|Rows read|Agent|Unit): (.*)\.")
def _part(r: Rows, m):
    mine = [v for v in r.claims("sql_part") if v.get("part") == PART[m[1].lower()]]
    if m[2].startswith("the same as"):
        return bool(mine) and all(v["outcome"] == "same" for v in mine)
    if "of the gap" in m[2]:
        return r.any("gap_part", lambda v: abs((v.get("share") or 0) * 100 - figure(m[2])) < 0.51 if v.get("share") is not None else "could not be measured" in m[2])
    if "not read" in m[2]:
        return any(v["outcome"] not in ("same", "different") for v in mine)
    both = re.match(r"(.*) instead of (.*?)(?: \(.*\))?$", m[2])
    side = lambda v, k: v.get(k) or " to ".join(x for x in (v.get(k + "_start"), v.get(k + "_end")) if x)      # noqa: E731
    return any(v["outcome"] == "different" and (not both or (side(v, "found"), side(v, "expected")) == (both[1], both[2])) for v in mine)


_is(r"The SQL matches the certified route: (.*) from (\S+)\.", lambda r, m: r.any("sql_diff", lambda v: v.get("kind") == "none" and m[2] in [v.get("found_source"), *(v.get("tables") or [])]) and not r.any("sql_part", lambda v: v.get("outcome") == "different" and v.get("part") in ("source", "measure")))
_is(r"The SQL used (.*?) (\S+); the certified route uses (\S+)\.", lambda r, m: r.any("sql_diff", lambda v: (v.get("found"), v.get("expected")) == (m[2], m[3]) and plain(v.get("kind")) == plain(m[1])))
_is(r"The question was answered by (\S+); the certified route sends it to (\S+)\.", lambda r, m: r.any("sql_diff", lambda v: (v.get("found"), v.get("expected")) == (m[1], m[2])) and m[1] in (r.asked.get("agent"), *(r.asked["cited_assets"] or [])))
_is(r"Part of the SQL could not be compared.*", lambda r, m: r.any("sql_diff", lambda v: v.get("kind") == "unclear"))
_is(r"The (?:trace holds no SQL for this turn|SQL (?:could not|uses syntax|holds a parameter|picks its table|is too long) .*|statement is not a query)\.|No certified route exists to compare.*|No SQL to read\.", lambda r, m: bool(r.claims("sql_unavailable", "sql_diff")))


def _depart(r, m):
    want = {"period": "window", "calculation": "aggregate"}.get(m[1], m[1])
    return r.any("sql_diff", lambda v: str(v.get("kind")).split("_")[0] in want or want in str(v.get("kind")))


_is(r"The SQL (?:covers|covered|reads|calculates|joins|filters|repeats|groups).*", lambda r, m: bool(r.claims("sql_diff")))
_is(r"(.+?)(?:: (\S+))?\. (?:Shown by|Hinted at by|Left over after) the trial \"(.*)\"\.", lambda r, m: r.any("context_cause", lambda v: CALLED.get(v.get("sub_cause")) == m[1].lower() and (v.get("asset") or None) == m[2]))
_is(r"No cause was found, and no trial could be run\.(.*)", lambda r, m: r.any("no_context_cause", lambda v: not v.get("experiments")))
_is(r"(\d+) trials? found no cause\.(.*)", lambda r, m: r.any("no_context_cause", lambda v: v.get("experiments") == int(m[1])))
_is(r"The answer is not the same every time: right in (\d+) of (\d+) runs?.*", lambda r, m: r.any("intermittent", lambda v: (v["passes"], v["runs"]) == (int(m[1]), int(m[2]))) and 0 < int(m[1]) < int(m[2]))
_is(r"(.+) has (\d+) certified definitions\.", lambda r, m: r.any("dual_definition", lambda v: v["definitions"] == int(m[2]) and plain(v["metric"]) == plain(m[1])))
_is(r"Under the (default )?definition (\S+) the figure is (.*): the answer (matches|does not match) it\.", lambda r, m: r.any("definition_match", lambda v: v["definition"] == m[2] and near(m[3], v["value"]) and bool(v.get("matches")) == (m[4] == "matches") and bool(v.get("is_default")) == bool(m[1])))
_is(r"No figure could be worked out under the (?:default )?definition (\S+)\.", lambda r, m: r.any("definition_match", lambda v: v["definition"] == m[1] and v.get("value") is None))
_is(r"Read (?:by itself|together with (\d+) earlier questions?)(?:: (.*?))?(?:, from (\S+) to (\S+))?\.", lambda r, m: r.any("resolved_request", lambda v: int(m[1] or 0) == max(0, (v.get("turns_used") or 1) - 1) and (not m[2] or plain(v.get("metric")) == plain(m[2])) and (not m[3] or (v["window_start"], v["window_end"]) == (m[3], m[4]))))
_is(r"Genie One (?:dropped|kept the earlier) .*", lambda r, m: bool(r.claims("context_lost" if "dropped" in m[0] else "context_overcarried")))
_is(r"The question leaves the (.*) open: (\S+) readings fit\.", lambda r, m: r.any("ambiguous_slot", lambda v: str(v.get("candidates") or "several") == m[2]))
_is(r"No policy limits what a person sees in the cited tables\.", lambda r, m: bool(r.claims("visibility_full")))
_is(r"A policy on (\S+) can limit what a person sees .*", lambda r, m: _table(r, m[1], "visibility_scoped", "asset"))
_is(r"Whether a policy limits what a person sees in the cited tables is not known\.", lambda r, m: bool(r.claims("visibility_unknown")))
_is(r"Changing only the (.*) gives (.*?), (not )?the certified (?:figure|(\S+?))(?:\. (\d+) different changes give it, so this names no cause)?\.", lambda r, m: r.any("minimal_repair", lambda v: near(m[2], v["value"]) and bool(v.get("matches")) != bool(m[3]) and plain(v["clause"]) == plain(m[1]) and (not m[5] or v["alternatives"] == int(m[5]))))
_is(r"No single change to the query gives the certified figure \((\d+) tried\)\.", lambda r, m: r.any("no_single_repair", lambda v: v["tried"] == int(m[1])))
_is(r"[A-Z][a-z ,]+: (\d+)% of the gap\.", lambda r, m: r.any("gap_part", lambda v: v.get("share") is not None and abs(v["share"] * 100 - float(m[1])) < 0.51))
_is(r"(The explanation held up against a test meant to break it|A test broke the explanation|The explanation could not be put to a test)(?:: .*)?\.", lambda r, m: r.any("sceptic_test", lambda v: v.get("outcome") == {"The explanation h": "survived", "A test broke the": "broke", "The explanation c": "could_not_test"}[m[1][:17].strip() if m[1][0] == "T" else "A test broke the"]))
_is(r"The fix touches (\d+) known questions?\. (?:(\d+) of them (?:was|were) not reported wrong and could change; the benchmark would notice (\d+) of those\.|It takes nothing away.*)", lambda r, m: r.any("blast_radius", lambda v: (v["questions"], v["at_risk"] or 0, v["covered"] or 0 if m[2] else 0) == (int(m[1]), int(m[2] or 0), int(m[3] or 0))))
_is(r"A fix here would contradict the definition .*", lambda r, m: bool(r.claims("fix_conflict")))
_is(r"No single change could be tried: .*|There is no certified route for this question that Arbiter could run itself\.|Could not check .*", lambda r, m: bool(r.claims("could_not_check")) and not ("no certified route" in m[0] and r.claims("answer_correct", "answer_incorrect") and not r.any("could_not_check", lambda v: v.get("what") == "route")))
_is(r"(?:(\d+) of (\d+) related questions? fails?|Not one of (\d+) related questions? fails) the same way(?: \(.*\))?, asked in (\d+) rounds?\.", lambda r, m: r.variants() == (int(m[2] or m[3]), int(m[1] or 0)) and r.any("failure_region", lambda v: v["rounds"] == int(m[4])))
_is(r"No related question was asked\.", lambda r, m: r.variants()[0] == 0)
_is(r"(No|\d+) follow-up questions? (?:was|were) asked\. (\d+) questions? like it on record\.(.*)", lambda r, m: int(m[2]) <= r.similar() and r.any("impact", lambda v: (v["follow_ups"] or 0, v["similar_turns"]) == (0 if m[1] == "No" else int(m[1]), int(m[2])))
    and all((w in m[3]) == any(s.get(k) for s in r.reported()) for w, k in (("shared", "share"), ("scheduled", "schedule"), ("artifact", "artifact"), ("notification", "notification"))))
_is(r"(\d+) ratings? of questions like this one\. (Some teams|Teams do not).*", lambda r, m: r.any("rating_split", lambda v: v["ratings"] == int(m[1]) and bool(v.get("follows_team_lines")) == (m[2] == "Some teams")))
_is(r"The person expected (a higher|a lower|another) figure(?:, about (.*))?\.", lambda r, m: r.any("stated_expectation", lambda v: {"higher": "a higher", "lower": "a lower"}.get(v["direction"], "another") == m[1] and (v.get("expected_value") is None) == (m[2] is None) and (m[2] is None or near(m[2], v["expected_value"]))))
_is(r"The person did not say what they expected\.", lambda r, m: bool(r.claims("no_expectation")) and not r.claims("stated_expectation"))
_is(r"Another explanation was tried, \"(.*)\", by .*: (that bears it out|that rules it out|that could not tell)\.", lambda r, m: r.any("deep_dive", lambda v: CALLED.get(str(v["hypothesis"]).split(":")[-1]) == m[1].lower() and {"supports": "that bears it out", "refutes": "that rules it out"}.get(v.get("outcome"), "that could not tell") == m[2]))
_is(r"The figure (?:is right and its unit|agrees with its own parts).*|(?:The answer does|The certified figure does|One of the two figures does) not agree with its own parts.*|The SQL follows the certified route, yet the check gives another figure\..*|Two (?:independent )?checks .*|The certified figure does not agree.*",
    lambda r, m: bool(r.claims("unit_or_scale_mismatch", "reconciles", "does_not_reconcile", "check_conflict")))
_is(r"Did not run: .*\.", lambda r, m: bool(r.claims("skipped")))

# the trials
_is(r"Asked again under the service identity, it (goes wrong again|does not go wrong|goes wrong some of the time)(?: \((\d+) of (\d+) runs? gave the right figure\))?\.", lambda r, m: r.any("experiment", lambda v: v.get("name") == "baseline" and {"supports": "goes wrong again", "refutes": "does not go wrong"}.get(v["outcome"], "goes wrong some of the time") == m[1]
    and (not m[3] or (v["passed"] or 0, v["runs"]) == (int(m[2]), int(m[3])) and counted(r, int(m[2]), int(m[3])) and (int(m[2]) < int(m[3]) or "goes wrong" not in m[1]) and (int(m[2]) > 0 or "not go" not in m[1]))))
_is(r"Without (\S+) the answer (comes right|is still wrong)(?: \((\d+) of (\d+) runs? gave the right figure\))?.*", lambda r, m: r.any("experiment", lambda v: v.get("name") == "access_removed" and v.get("subject") == m[1] and {"supports": "comes right", "refutes": "is still wrong"}.get(v["outcome"]) == m[2] and (not m[4] or (v["passed"] or 0, v["runs"]) == (int(m[3]), int(m[4])))))
_is(r"Without (\S+) (\d+) of (\d+) runs? gave the right figure\. That does not settle whether it is the cause\.", lambda r, m: r.any("experiment", lambda v: v.get("name") == "access_removed" and v["outcome"] == "inconclusive" and v.get("subject") == m[1] and (v["passed"] or 0, v["runs"]) == (int(m[2]), int(m[3]))))
_is(r"Asked with and without (\S+) \((\d+) right answers? without it, (\d+) runs? on both sides together\): (.*)", lambda r, m: r.any("experiment", lambda v: v.get("name") == "rate_comparison" and v.get("subject") == m[1] and (v["passed"], v["runs"]) == (int(m[2]), int(m[3])) and {"supports": "without it the answer is right more often.", "refutes": "without it the answer is right no more often."}.get(v["outcome"], "the difference is too small to prove anything.") == m[4]))
_is(r"The statement departs from the certified route(?: \((.*)\))?, and that changes the figure\.", lambda r, m: trial(r, "sql_forensics", "supports", m[1]) and r.any("sql_part", lambda v: v["outcome"] == "different"))
_is(r"Nothing in the statement departs from the certified route in a way that changes the figure\.", lambda r, m: trial(r, "sql_forensics", "refutes"))
_is(r"Whether the statement departs from the certified route in a way that matters could not be told\.", lambda r, m: trial(r, "sql_forensics", "inconclusive"))
_is(r"The state of (\S+) does not explain the figure\.", lambda r, m: trial(r, "source_health", "refutes", m[1]))
_is(r"(\S+) was not sound when the answer was given(, and that changed the figure)?\.(?: Whether that changed the figure is not known\.)?", lambda r, m: trial(r, "source_health", "supports" if m[2] else "inconclusive", m[1]))
_is(r"The ontology holds (no|a) definition of (.*?)(?:, so a missing one is not the cause)?\.", lambda r, m: any(v.get("name") == "ontology_lookup" and v["outcome"] == ("supports" if m[1] == "no" else "refutes") and plain(v.get("subject")) in (plain(m[2]), "") for v in r.claims("experiment")))
_is(r"The question ended in an error before it gave an answer(?:: (.*))?\.", lambda r, m: trial(r, "status", None, m[1]) and not r.claims("answer_correct", "answer_incorrect"))
_is(r"With only the (.*?) put right the figure changes(?:, to (.*?)|(\. Which figure it then gives is not known))\.", lambda r, m: r.any("experiment", lambda v: v.get("name") == "clause_repair" and v["outcome"] == "supports" and part_is(m[1], v.get("subject")) and (near(m[2], v.get("value")) if m[2] else v.get("value") is None)))
_is(r"Putting the (.*?) right does not change the figure\.", lambda r, m: r.any("experiment", lambda v: v.get("name") == "clause_repair" and v["outcome"] == "refutes" and part_is(m[1], v.get("subject"))))
_is(r"Whether putting the (.*?) right changes the figure could not be told\.", lambda r, m: r.any("experiment", lambda v: v.get("name") == "clause_repair" and v["outcome"] == "inconclusive" and part_is(m[1], v.get("subject"))))
_is(r"(?:The measure the statement used, on the certified table,|The certified query, run as it is written,) (?:could not be run|gives (.*?)(?:\. The check gave (.*))?)\.", lambda r, m: r.any("experiment", lambda v: v.get("name") == "clause_repair" and (near(m[1], v.get("value")) if m[1] else v.get("value") is None) and (not m[2] or near(m[2], v.get("compared_with")))))
_is(r"The figure for another (period|metric) is (.*?)\. The answer, (.*), is not that\.", lambda r, m: r.any("experiment", lambda v: v.get("name") == BY[m[1]] and v["outcome"] == "refutes" and near(m[2], v.get("value")) and near(m[3], v.get("compared_with")) and not near(m[2], v["compared_with"])))
_is(r"The answer, (.*), is also the figure for another (period|metric)\.", lambda r, m: r.any("experiment", lambda v: v.get("name") == BY[m[2]] and v["outcome"] == "supports" and near(m[1], v.get("compared_with") if v.get("compared_with") is not None else v.get("value"))))
_is(r"On (.*?) as it stood at the time (?:the figure is (.*?)(?:, against (.*) today)?|no figure could be worked out)\.", lambda r, m: r.any("experiment", lambda v: v.get("name") == "value_as_of" and (near(m[2], v.get("value")) if m[2] else v.get("value") is None)))
_is(r"(?:\"(.*)\"|The question) has more than one meaning, and no question was asked about which one was meant\.", lambda r, m: trial(r, "ambiguity") and not r.signal.get("clarifying_question"))


BY = {"period": "window_match", "metric": "metric_match"}


def trial(r: Rows, name: str, outcome: str | None = None, subject: str | None = None) -> bool:
    return r.any("experiment", lambda v: v.get("name") == name and outcome in (None, v.get("outcome")) and (subject is None or plain(subject) in (plain(v.get("subject")), "")))


def part_is(said: str, part) -> bool:
    return PART.get(said, said) == part


def counted(r: Rows, right: int, runs: int) -> bool:
    """The same question, asked again: as many runs on record as are said, and as many of them right."""
    mine = [x for x in r.runs if x["purpose"] not in ("hunt", "proof", "benchmark")]
    return not mine or len(mine) >= runs and sum(x["judge"] == "pass" for x in mine) >= right


# the desk
_is(r"If you approve, (.*)", lambda r, m: {"reply": "the reply goes to the person who gave the feedback", "follow_up": "the question goes to the person who gave the feedback", "explanation": "the explanation goes to the person who gave the feedback",
                                         "recall_notice": "the notice goes to the person who used the answer"}.get(r.to["type"], r.to["target"]) in m[1] and ("watches whether" in m[1]) == (r.to["type"] in ("ontology_page", "agent_instruction", "clarification_rule")))
_is(r"(The questions that had failed went right more often with the fix|The fix did not pass its test|The test did not settle whether the fix works|The fix was not tested)(?:: (\d+) of (\d+) runs were right with it, (\d+) of (\d+) without it)?(?: \(.*\))?\.(?: Of (\d+) benchmark questions, (\d+) got worse.*)?", lambda r, m: proven(r, m))


def proven(r: Rows, m) -> bool:
    p = r.to.get("proof") or {}
    if {"passed": "The q", "failed": "The f", "inconclusive": "The t", "skipped": "The f"}.get(p.get("status")) != m[1][:5] or ("not tested" in m[1]) != (p.get("status") == "skipped"):
        return False
    runs = [x for x in r.all("reruns", "fix_id = ?", r.to["fix_id"])]
    seen = {k: [x["judge"] == "pass" for x in runs if x["phase"] == k and x["purpose"] != "benchmark"] for k in ("after", "before")}
    had = (p.get("failing") or {}).get("runs") or {}
    return (not m[3] or [[int(m[2]), int(m[3])], [int(m[4]), int(m[5])]] == [list(had["after"]), list(had["before"])] and (not seen["after"] or len(seen["after"]) >= int(m[3]) and sum(seen["after"]) >= int(m[2]))) and \
        (not m[6] or (int(m[6]), int(m[7])) == (p["benchmark"]["total"], p["benchmark"].get("regressions") or 0))


_is(r"Answers about (.*?) (read|come from|use its certified measure|cover the period|follow a definition|are calculated|begin with|join on|use the filters|state the unit|keep what).*", lambda r, m: plain((r.to.get("patch") or {}).get("metric")) == plain(m[1]) and (m[2] not in ("read", "come from") or str(r.to["patch"]["to"]) in m[0]))


class NoRule(AssertionError):
    """Nobody has said what would make this sentence true."""


def judge(sentence: str, r: Rows) -> bool | None:
    """True or false of these rows. None: it asserts nothing about them."""
    known = False
    for pattern, fn in RULES:
        m = pattern.fullmatch(sentence)
        if not m:
            continue
        got = fn(r, m)
        if got is NotImplemented:
            continue
        if got is None or got:          # a sentence two rules can read is true where one of them bears it out
            return None if got is None else True
        known = True
    if known:
        return False
    raise NoRule(sentence)


def cut(text: str) -> list[str]:
    """Into sentences, at the end of a line or at a full stop before a space, never inside a quoted question or a list."""
    out = []
    for line in re.split(r"\n+", text):
        held = re.split(r'(?<=[.?])\s+(?=[A-Z])', re.sub(r'"[^"]*"', lambda q: q[0].replace(" ", "\x00"), line.strip()))
        out += [s.replace("\x00", " ") for s in held if s]
    return out
