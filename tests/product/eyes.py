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
from copy import copy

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
          "wrong_aggregation": "calculated in another way", "presentation_error": "wrong unit or scale", "lost_context": "lost what was set earlier", "data_wrong": "the data was wrong", "org_disagrees": "the definition is contested",
          "belief_wrong": "the answer was right", "unresolved": "not settled", "ai_wrong": "the answer was wrong", "no_fault": "nobody was at fault", "unmodelled": "a cause on no list"}
PART = {"table": "source", "measure": "measure", "calculation": "aggregate", "period": "window", "filters": "filter", "joins": "join", "grouping": "grain", "rows read": "rows", "agent": "agent", "unit": "unit"}
# The cause as a person is told it: the whole sentence, in lower case, and each part of the SQL that would show it.
AS_TOLD = {"the answer was read from a table that is not the certified one for this figure.": "wrong_source", "the answer used another measure than the certified one.": "wrong_metric_definition",
           "the answer covered another period than the one you asked for.": "wrong_time_window", "the answer covered another period than the one asked for.": "wrong_time_window", "the answer came from an agent that is not the right one for this subject.": "wrong_agent",
           "the definition of this figure was not written down where genie one looks for it.": "missing_knowledge", "the question fits more than one certified figure, and genie one should have asked which one was meant.": "should_have_asked",
           "a question like yours fits more than one certified figure, and genie one should have asked which one was meant.": "should_have_asked", "genie one was refused access to the data, so it could not answer.": "access_gap",
           "a tool stopped or ran out of time, so genie one could not answer.": "tool_error", "the answer counted some rows more than once.": "wrong_join_grain", "the filters of the answer were not those of the certified figure.": "wrong_filter",
           "the answer was calculated in another way than the certified figure.": "wrong_aggregation", "the answer gave the figure in the wrong unit or scale.": "presentation_error",
           "the answer did not keep what was set earlier in the conversation.": "lost_context"}
SHOWS_IN = {"wrong_source": "source", "wrong_metric_definition": "measure", "wrong_time_window": "window", "wrong_agent": "agent", "wrong_join_grain": "join", "wrong_filter": "filter", "wrong_aggregation": "aggregate"}


def plain(x) -> str:
    """A name as it is read: no underscores, no quotes, no case, short forms written out."""
    return " ".join({"avg": "average", "pct": "percent", "rx": "prescription"}.get(w, w) for w in re.sub(r"[`_\"']", " ", str(x or "")).lower().split())


def figure(text: str) -> float | None:
    """The figure this text is, and nothing beside it."""
    m = re.fullmatch(rf"({NUM})%?", text or "")
    return float(m[1].replace(",", "")) if m else None


def near(shown, value, by: float = 0.001) -> bool:
    """A figure as it may be rounded for reading: within a thousandth, so 0.042 is never 0.0."""
    shown = figure(shown) if isinstance(shown, str) else shown
    return isinstance(value, (int, float)) and shown is not None and abs(shown - value) <= by * abs(value)


def span(shown: str, hours) -> bool:
    """A length of time: to the hour, to six minutes where it is short."""
    return isinstance(hours, (int, float)) and figure(shown) is not None and abs(figure(shown) - hours) <= (0.501 if hours >= 9.9 else 0.0501)


GONE = {"cited_assets": None, "agent": None}      # a question that was asked so long ago that it is not kept any more


class Rows:
    """What the database holds about one case at this moment. `to`: the row of the text that is read, where it is one."""

    def __init__(self, db, case_id: str, to: dict | None = None):
        self.db, self.id, self.to, self.msg = db, case_id, to or {}, None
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
        # A case one of Arbiter's own checks opened is about the question a person asked as well, once one joined it.
        own = [] if self.recall or not str(self.turn).startswith(("sentinel_", "planted_")) else self.case["turn_ids"] or []
        self.asked = next((t for i in [self.turn, *own] for t in self.all("turns_redacted", "turn_id = ?", i)), GONE)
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

    def conflicted(self) -> bool:
        return self.any("check_conflict")

    def rotten(self) -> bool:
        """The certified table was wrong by an amount that moves the figure, or a change moved it and nobody has said which figure is right. Where nothing names the certified table, any table may be it."""
        last = lambda t: str(t).split(".")[-1]      # noqa: E731
        certified = {last(v["expected_source"]) for v in self.claims("sql_diff") if v.get("expected_source")}
        return self.any("source_unhealthy", lambda v: (v.get("material") == "yes" or v.get("figure_before") is not None) and (not certified or last(v.get("cited") or v.get("asset")) in certified))

    def given(self) -> bool:
        """A certified figure may be written: everybody may see it, and nothing found speaks against it."""
        return self.for_all() and not self.conflicted() and not self.rotten()

    def sick(self, *checks) -> list[dict]:
        return [v for v in self.claims("source_unhealthy") if v.get("check") in checks and v.get("material") != "no"]

    def variants(self) -> tuple[int, int]:
        """(asked, failed) among the related questions, by the majority of their runs, counted in the reruns themselves. One whose answer
        could not be judged says nothing about the reach, unless this question itself had ended in an error."""
        by: dict = {}
        for x in self.runs:
            if x["purpose"] == "hunt":
                by.setdefault(x["question"], []).append(x["judge"])
        told = [q for q in by.values() if self.asked.get("status") == "error" or 2 * sum(j in ("pass", "fail") for j in q) > len(q)]
        return len(told), sum(2 * q.count("fail") > len(q) for q in told)

    def beside(self, message: dict) -> "Rows":
        """The same rows, read beside one message of the thread."""
        out = copy(self)
        out.msg = message
        return out

    def replied(self, outcome: str | None) -> bool:
        """How the exchange that `msg` opened ended, in the answer that is on record."""
        back = [x for x in self.talk() if x["reply_to"] == self.msg["message_id"]]
        return not back if outcome is None else bool(back) and back[0]["payload"].get("outcome") == outcome

    def first_verdict(self, said) -> bool:
        """Whether the rules did say this in some verdict of the case."""
        return any(v["rule"] != "human_review" and str(said).split(":")[-1] == (v["sub_cause"] or v["verdict"]) for v in self.verdicts)

    def talk(self) -> list[dict]:
        return self.all("messages", "case_id = ? order by seq", self.id)

    def halted(self, safe: bool = False) -> str | None:
        """What keeps an approved text from leaving, in the words of the desk."""
        have = {x["key"]: x["value"] for x in self.all("settings", "key in ('stop_switch', 'safe_mode', 'features')")}
        on = lambda k: k in have and (have[k] if not isinstance(have[k], dict) else have[k].get("on")) not in (False, "false")      # noqa: E731
        return "everything is stopped" if on("stop_switch") else "safe mode is on" if safe and on("safe_mode") else None if (have.get("features") or {}).get("outbound") is True else "sending is switched off"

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


# What a text asks or explains and does not claim: word for word, so that nothing else can hide behind it.
ADVICE = {
    "If you still think it is wrong, open My feedback in Arbiter and choose Still wrong.", "If it still cannot be answered, open My feedback in Arbiter and choose Still wrong.", "Until it is in place, the same question can go wrong in the same way.",
    "If you expected another figure, it may follow another definition or period.", "If you expected another figure, it may follow another definition or cover another period.", "If you say which one you mean, Genie One has less to choose from.",
    "Ask the question again before you use the figure.", "Ask the question again, and check the figure before you use it.", "Ask the question again.", "Please check anything you built or shared from this answer.",
    "Open My feedback in Arbiter and choose Still wrong to tell us which figure you expected.", "Say which definition you mean when you ask.", "You will find the outcome here.", "You will find what becomes of it here.",
    "Choose Still wrong below and say what you expected.", "Until then, check the figure before you use it.", "Check the figure before you use it.", "Check the figure before you use it. The same question can go wrong again.", "The same question can go wrong again.",
    "State the definition, its numerator and denominator, and how it differs from related metrics.", "Add the definition and name its certified source.",
    "Decide whether their group should be granted read access, or whether Genie One should say who to ask.", "Decision needed: which definition is the organisation's.", "What a ruling covers is stated on the governance page before it is made.",
    "If that was a correction made on purpose, say so to whoever sent you this.",
    "Check that the earlier change is still in place before approving this one.", "Say it in the page or instruction."}

# ---- what is sent to a person ------------------------------------------------------------------------------------------
_is(r'Thank you for flagging the answer to "(.*)"\.', lambda r, m: r.signal.get("thumb") == "down" and quoted(r, m[1]))
_is(r'You marked the answer to "(.*)" as unhelpful\.', lambda r, m: r.signal.get("thumb") == "down" and quoted(r, m[1]))
_is(r'(?:You asked|Your question:) "(.*)"\.', lambda r, m: quoted(r, m[1]))
_is(r"The answer was wrong\.", lambda r, m: r.verdict == "ai_wrong" and r.v["sub_cause"] not in NO_ANSWER)
_is(r"It said (.*)\.", lambda r, m: r.any("answer_incorrect", lambda v: near(m[1], v.get("answer_value"))) and said_so(r, m[1]))
_is(r"The certified figure is not shown here, because it was not established that everybody may see it\.", lambda r, m: bool(r.claims("answer_incorrect")) and not r.for_all())
TWICE, BAD = "because two checks (of it )?gave different figures( for a question like yours)?", "because a table it is worked out from may (not have been right when you asked|have been wrong when a question like yours was looked into)"
_is(rf"The certified figure is not shown here, ({TWICE}|{BAD})\.", lambda r, m: r.for_all() and r.any("answer_incorrect", lambda v: v.get("verified_value") is not None) and (r.conflicted() if "two checks" in m[1] else r.rotten()))
_is(rf"Corrected figure: not shown here, ({TWICE}|{BAD})\.", lambda r, m: bool(r.recall) and r.recall["corrected_value"] is not None and r.for_all() and (r.conflicted() if "two checks" in m[1] else r.rotten()))
_is(r"The certified figure is not given here: (two checks of it gave different figures|a table it is worked out from may not have been right at that time)\.", lambda r, m: r.any("answer_incorrect", lambda v: v.get("verified_value") is not None) and (r.conflicted() if m[1][:3] == "two" else r.rotten()))
_is(r"The certified figure is (?!not )(.*)\.", lambda r, m: r.given() and r.verdict != "data_wrong" and any(near(m[1], v.get("verified_value")) for v in r.claims("answer_incorrect", "answer_correct")))
_is(r"The certified figure is not repeated here: a policy limits who may see it\.", lambda r, m: bool(r.claims("visibility_scoped")) and r.any("answer_incorrect", lambda v: v.get("verified_value") is not None))
_is(r"The answer you received: (.*)\.", lambda r, m: bool(r.recall) and near(m[1], r.recall["wrong_value"]) and said_so(r, m[1]))
_is(r"Corrected figure: not known yet\.", lambda r, m: bool(r.recall) and r.recall["corrected_value"] is None)
_is(r"Corrected figure: not shown here, because it was not established that everybody may see it\.", lambda r, m: bool(r.recall) and r.recall["corrected_value"] is not None and not r.for_all())
_is(r"Corrected figure: (?!not )(.*)\.", lambda r, m: bool(r.recall) and r.given() and near(m[1], r.recall["corrected_value"]))
_is(r"An answer you received was wrong\.", lambda r, m: bool(r.recall) and r.recall["corrected_value"] is not None and not near(r.recall["wrong_value"], r.recall["corrected_value"]) and r.verdict in ("ai_wrong", "data_wrong"))
_is(r"An answer you received was read from data that was not right\.", lambda r, m: bool(r.recall) and r.verdict == "data_wrong")
_is(r"A correction to the (definition page has been sent to the people who keep it|instructions of the agent has been sent to its owner)\.", lambda r, m: bool(r.left("ontology_page" if m[1].startswith("def") else "agent_instruction")))
_is(r"A rule to ask first has been sent to the people who keep the instructions\.", lambda r, m: bool(r.left("clarification_rule")))
_is(r"The owner of the data has been asked to decide about access\.", lambda r, m: bool(r.left("access_request")))
_is(r"Data governance has been asked to settle which definition stands\.", lambda r, m: bool(r.left("decision_brief")))
_is(r"The team that runs the platform has been told\.", lambda r, m: any(f["cause"] == "tool_error" for f in r.left("data_incident")))
_is(r"The owner of the data has been told\.", lambda r, m: any(f["cause"] != "tool_error" for f in r.left("data_incident")) and all(any(f"`{t}`" in f["draft"] for f in r.left("data_incident")) for t in two_or_more({v.get("asset") for v in r.sick("freshness", "quality", "changed_just_before")} - {None})))
_is(r"The data behind the answer was not right\.", lambda r, m: "data_wrong" in r.causes())
_is(r"The answer matched what the table held\.", lambda r, m: r.verdict == "data_wrong" and bool(r.claims("answer_correct")) and not r.claims("answer_incorrect"))
_is(r"One table had not been updated for (.*) hours when you asked\.", lambda r, m: any(span(m[1], v.get("age_hours")) for v in r.sick("freshness")))
_is(r"One table had changed (.*) hours before you asked\.", lambda r, m: any(span(m[1], v.get("age_hours")) for v in r.sick("changed_just_before")))
_is(r"One table was out of date when you asked\.", lambda r, m: r.recall["reason"] == "source_was_stale" if r.recall else bool(r.sick("freshness")))
_is(r"One table failed a quality check\.", lambda r, m: bool(r.sick("quality")))
_is(r"The figure was right\.", lambda r, m: r.verdict == "belief_wrong" and not r.claims("answer_incorrect"))
_is(r"We calculated it again from the certified source and got the same result\.|We compared it with the certified figure, and they agree\.", lambda r, m: any(near(v.get("answer_value"), v.get("verified_value"), max(0.02, v.get("tolerance") or 0)) for v in r.claims("answer_correct")) and not r.claims("answer_incorrect"))
_is(r"We found nothing wrong with the data behind it\.", lambda r, m: bool(r.claims("source_healthy")) and not r.claims("source_unhealthy"))
_is(r"More than one certified definition of this figure exists\.", lambda r, m: r.verdict == "org_disagrees" and (r.any("dual_definition", lambda v: (v.get("definitions") or 0) > 1) or len({v.get("definition") for v in r.claims("definition_match")}) > 1))
_is(r"Teams rate the same answer differently\.", lambda r, m: r.verdict == "org_disagrees" and r.any("rating_split", lambda v: v.get("teams_up") and v.get("teams_down")))
_is(r"We could not establish what went wrong\.", lambda r, m: r.verdict == "unresolved")
_is(r"A person read the case\.", lambda r, m: bool(r.v.get("reviewer")))
_is(r"In a test, the questions that had failed went right more often with it than without it\.", lambda r, m: bool(r.left("ontology_page", "agent_instruction", "clarification_rule")) and all((f["proof"] or {}).get("status") == "passed" for f in r.left("ontology_page", "agent_instruction", "clarification_rule")))
_is(r"The same problem was reported before, and what was found was passed on on (\d{4}-\d\d-\d\d)\.", lambda r, m: m[1] in {f["handed_off_at"][:10] for c in r.case["related_cases"] or [] for f in r.all("fixes", "case_id = ?", c) if f["state"] in OUT and f["handed_off_at"] and f["type"] not in TO_PEOPLE})


@rule(r"(With a question like yours, )?((?:[Tt]he|A|a|Genie One) .*)")
def _cause_told(r: Rows, m):
    """The cause, as a person is told it. Where the SQL was compared at that very part and is the same there, it is not it."""
    s = m[2].lower()
    name = AS_TOLD.get(s)
    if name is None:
        return NotImplemented
    others = bool(m[1]) or "like yours" in s        # somebody else's question was looked into, and this person had one like it
    if ("you asked" in s) is others and name == "wrong_time_window":
        return False
    looked = [v.get("outcome") for v in r.claims("sql_part") if v.get("part") == SHOWS_IN.get(name)]
    return name in r.causes() and (others or "different" in looked or "same" not in looked)


def two_or_more(names: set) -> set:
    return names if len(names) > 1 else set()


def quoted(r: Rows, text: str) -> bool:
    mine = " ".join(str(r.asked.get("question") or "").replace('"', "'").split())
    return bool(text) and (text == mine or text.endswith(("...", "…")) and mine.startswith(text.rstrip(".… ")))


def said_so(r: Rows, text: str) -> bool:
    """The figure stands in the answer that was given, as far as that was kept. It may be written short there (1.2 million)."""
    there = [float(x.replace(",", "")) for x in re.findall(NUM, str(r.asked.get("answer") or ""))]
    hidden = re.search(r"\[[A-Za-z ]+\]", str(r.asked.get("answer") or ""))          # a figure that was taken for an address or a number of a person was blacked out
    return not there or bool(hidden) or any(near(text, x * k, 0.006) for x in there for k in (1, 1e3, 1e6, 1e9, 0.01, 100))


# ---- what is sent to an owner ------------------------------------------------------------------------------------------
def _table(r: Rows, text: str, claim: str, key: str, **more) -> bool:
    return any(v.get(key) == text and all(v.get(k) == x for k, x in more.items()) for v in r.claims(claim))


ABOUT = r'(?:# (?:Authoritative source|Definition|New page|Contested definition): (?P<metric>\S.*))'
_is(ABOUT, lambda r, m: plain(m["metric"]) == plain(r.case["metric"]) or not r.case["metric"])
_is(r'Questions like "([^"]*)" must be answered from (?:`([^`]*)`|the certified source for this metric)\.', lambda r, m: quoted(r, m[1]) and "wrong_source" in r.causes() and (not m[2] or certified(r, "source", m[2])))
_is(r'Questions like "(.*)" were answered with another measure\.', lambda r, m: quoted(r, m[1]) and "wrong_metric_definition" in r.causes())
_is(r"The answer read `(.*?)`(?: and `(.*?)`)?, which (?:is|are) not certified for this metric\.", lambda r, m: m[1] != (r.to.get("patch") or {}).get("to") and m[1] in (r.asked["cited_assets"] or []) + [v.get("found") for v in r.claims("sql_part") if v.get("part") == "source"] + [v.get("asset") for v in r.claims("context_cause")])
_is(r'As far as is on record, the answer to "(.*)" came from (?:`(.*)`|a certified source) already, and it was wrong\.', lambda r, m: quoted(r, m[1]) and (not m[2] or m[2] in (r.asked["cited_assets"] or []) + [r.asked.get("agent")]))
_is(r"A page or instruction that names it would change nothing\.|Sending it again would change nothing\.", lambda r, m: r.to["type"] == "data_incident" and not r.to.get("patch"))
_is(r'The same change was sent (\d+) times for this case, last on (\S+), and "(.*)" still fails\.', lambda r, m: quoted(r, m[3]) and int(m[1]) >= 2 and sorted(f["title"] for f in altering(r)).count(next(f["title"] for f in altering(r) if f["handed_off_at"][:10] == m[2])) >= int(m[1]))
_is(r"Find out what Genie One read when it answered: whether the page or instruction was in front of it, and what else it can read for this metric that says something different\.", lambda r, m: r.to["type"] == "data_incident")
_is(r"This has been reported (?:once|(\d+) times) before, (?:last )?on (\S+), and the question came back\.", lambda r, m: (same := [f["handed_off_at"] for f in tried(r) if f["type"] == r.to["type"]]) and len(same) == int(m[1] or 1) and m[2] == max(same)[:10])
_is(r"No exact change is attached: what it should be is not known to Arbiter\.", lambda r, m: not r.to.get("patch"))
_is(r"The evidence is with case (\S+)\.", lambda r, m: m[1] == r.id)
_is(r'The ontology holds no definition for the metric behind "(.*)"\.', lambda r, m: quoted(r, m[1]) and "missing_knowledge" in r.causes() and not r.any("experiment", lambda v: v.get("name") == "ontology_lookup" and v.get("outcome") == "refutes"))
_is(r'Instruction for the agent: when a question names a period, as in "([^"]*)", filter to exactly that period\.', lambda r, m: quoted(r, m[1]) and "wrong_time_window" in r.causes())
_is(r'Agent description: questions like "([^"]*)" belong to (?:`([^`]*)`|the agent that owns (.*))\.', lambda r, m: quoted(r, m[1]) and "wrong_agent" in r.causes() and (certified(r, "agent", m[2]) if m[2] else m[3] in (r.case["domain"], "this subject")))
_is(r"They went to `([^`]*)`(?: and `([^`]*)`)?\.", lambda r, m: all(a in [r.asked.get("agent"), *(r.asked["cited_assets"] or []), *(v.get("asset") for v in r.claims("context_cause")), *(v.get("found") for v in r.claims("sql_part") if v.get("part") == "agent")] for a in m.groups() if a))
_is(r"Narrow the description of `([^`]*)`(?: and `([^`]*)`)? so that (?:it|they) no longer claims? this metric\.", lambda r, m: "wrong_agent" in r.causes() and m[1] in r.to["draft"].split("They went to")[1].split(".")[0])
_is(r'(Clarification rule|Unit rule for the agent|Instruction for the agent): (.*)', lambda r, m: told_to_agent(r, m[1], m[2]))
_is(r'Access request: a person asking "([^"]*)" was refused on (?:`([^`]*)`|a table it needs)\.', lambda r, m: quoted(r, m[1]) and "access_gap" in r.causes() and (not m[2] or m[2] in (r.asked["cited_assets"] or []) + [v.get("asset") for v in r.claims("context_cause")]))
_is(r'Incident: Genie One failed on "(.*)" with a tool error or timeout\.', lambda r, m: quoted(r, m[1]) and "tool_error" in r.causes())
_is(r"The answer cites (`.*`)\.", lambda r, m: all(a in (r.asked["cited_assets"] or []) for a in re.findall(r"`(.*?)`", m[1])))
_is(r"Asset involved: `(.*)`\.", lambda r, m: m[1] in [v.get("asset") for v in r.claims("context_cause")])
_is(r"Similar turns on record: (\d+)\.", lambda r, m: int(m[1]) <= r.similar() and r.any("impact", lambda v: v.get("similar_turns") == int(m[1])) or int(m[1]) == 1 and not r.claims("impact"))
_is(r"Impact tier: (\d)\.", lambda r, m: int(m[1]) == int((r.claims("impact") or [{}])[-1].get("tier") or 0))
_is(r"Answer given: (.*)\.", lambda r, m: any(near(m[1], v.get("answer_value")) for v in r.claims("answer_incorrect", "answer_correct")) and said_so(r, m[1]))
_is(r"Certified figure: (.*)\.", lambda r, m: any(near(m[1], v.get("verified_value")) for v in r.claims("answer_incorrect")) and not r.claims("visibility_scoped") and not r.conflicted() and not r.rotten())
_is(r"Reach: (\d+) of (\d+) question variants failed the same way\.", lambda r, m: (int(m[2]), int(m[1])) == r.variants() and m[1] != "")
_is(r"Reach was not measured\.", lambda r, m: r.variants()[0] == 0)
_is(r'The answer to "([^"]*)" rests on `([^`]*)`, and (.*)\.', lambda r, m: quoted(r, m[1]) and "data_wrong" in r.causes() and state_of(r, m[2], m[3]))
_is(r"Which (?:of these tables|table) is meant is not on record\.", lambda r, m: "data_wrong" in r.causes() and bool(r.v.get("reviewer")) and not [v for v in r.claims("source_unhealthy") if v.get("material") != "no"])
_is(r'The answer to "([^"]*)" rests on ((?:`[^`]*`(?:, | and )?)+), and a reviewer found that the data was not right\.', lambda r, m: quoted(r, m[1]) and "data_wrong" in r.causes() and bool(r.v.get("reviewer")) and set(re.findall(r"`(.*?)`", m[2])) == {a for a in r.asked["cited_assets"] or [] if not a.startswith("agent:")})
_is(r'The answer to "([^"]*)" rests on data that a reviewer found was not right\.', lambda r, m: quoted(r, m[1]) and "data_wrong" in r.causes() and bool(r.v.get("reviewer")) and not [a for a in r.asked["cited_assets"] or [] if not a.startswith("agent:")])
_is(r'The answer to "(.*)" follows a definition that not everybody shares\.', lambda r, m: quoted(r, m[1]) and r.verdict == "org_disagrees")
_is(r'The answer to "(.*)" is rated up by some teams and down by others\.', lambda r, m: quoted(r, m[1]) and r.any("rating_split", lambda v: v.get("teams_up") or v.get("teams_down")))
_is(r"- Teams that (accept the answer|reject it): (.*)", lambda r, m: r.any("rating_split", lambda v: teams_are(m[2], v.get("teams_up" if m[1][0] == "a" else "teams_down") or [])))
_is(r"- Certified definitions on record: (\d+)", lambda r, m: r.any("dual_definition", lambda v: v.get("definitions") == int(m[1])) or len(r.claims("definition_match")) == int(m[1]))
_is(r"- `(.*?)`( \(the default\))?(?:: (?:(.*?) of `(.*?)`)?(?:, )?(?:from `(.*?)`)?\.)?(?: gives (.*))?", lambda r, m: any(
    v.get("definition") == m[1] and bool(v.get("is_default")) == bool(m[2]) for v in r.claims("definition_match", "certified_definition")) and (not (m[4] or m[5]) or r.any("certified_definition", lambda v: v["definition"] == m[1] and (not m[4] or (plain(v["aggregate"]), v["measure"]) == (plain(m[3]), m[4])) and (not m[5] or v["source"] == m[5])))
    and (not m[6] or any(v.get("definition") == m[1] and near(m[6], v.get("value")) for v in r.claims("definition_match", "certified_definition"))))
_is(r"It gives (.*)\.", lambda r, m: any(near(m[1], v.get("value")) for v in r.claims("definition_match", "certified_definition")))
_is(r"- Which they are could not be read\. Look in the ontology for (.*): without them there is nothing to choose between\.", lambda r, m: not r.claims("definition_match", "certified_definition") and r.any("dual_definition", lambda v: v["definitions"] > 1) and (m[1] == "this figure" or plain(m[1]) == plain(r.case["metric"])))
_is(r"The answer that was given: (.*)\.", lambda r, m: any(near(m[1], v.get("answer_value")) for v in r.claims("answer_correct", "answer_incorrect")))
_is(r"Tried before: (\d+) earlier fix(?:es)? for this case, the last sent on (\S+), did not hold\.", lambda r, m: int(m[1]) == len(altering(r)) and m[2] == max(f["handed_off_at"] for f in altering(r))[:10])
_is(r"(It was|All of them were|Of these, (\d+) (?:was|were)) taken back\.", lambda r, m: (n := sum(f["state"] == "reverted" for f in altering(r))) > 0 and (int(m[2]) == n < len(altering(r)) if m[2] else n == len(altering(r)) and (n == 1) == (m[1] == "It was")))
_is(r"The same question failed again afterwards\.", lambda r, m: (r.case["reopened"] or 0) > 0)


def certified(r: Rows, part: str, name: str) -> bool:
    """What is named as right is what the change says, and nothing on record calls it what the answer wrongly used."""
    return (r.to.get("patch") or {}).get("to", name) == name and name not in [v.get("found") for v in r.claims("sql_part") if v.get("part") == part and v.get("outcome") == "different"]


def state_of(r: Rows, table: str, said: str) -> bool:
    mine = [v for v in r.claims("source_unhealthy") if v.get("asset") == table and v.get("material") != "no"]
    if said == "a reviewer found it was not right":
        return bool(r.v.get("reviewer")) and not mine and table in [*(r.asked["cited_assets"] or []), *(v.get("asset") for v in r.claims("source_unhealthy")), *(c.get("asset") for c in r.v.get("contributing") or [])]
    late = re.fullmatch(rf"it had not been updated(?: for ({NUM}) hours)? when the question was asked", said)
    changed = re.fullmatch(rf"it changed (?:({NUM}) hours|shortly) before the answer", said)
    check, hours = ("freshness", late[1]) if late else ("changed_just_before", changed[1]) if changed else (CHECKED.get(said), None)
    return any(v.get("check") == check and (span(hours, v.get("age_hours")) if hours else v.get("age_hours") is None or not (late or changed)) for v in mine)


CHECKED = {"it failed a quality check": "quality", "a load brought only part of its rows": "partial_load", "its columns changed before the answer": "schema_change", "far more of its values than usual are empty": "null_spike",
           "it holds the same key more than once": "duplicate_keys"}


def teams_are(said: str, names: list) -> bool:
    """The teams of this side, each that is not named said to be a small one. Nobody is named who is not on it."""
    unnamed = {"a small team", "small teams", "some small teams", "none on record"}
    shown = {plain(t) for t in said.split(", ")}
    return shown - unnamed <= {plain(t) for t in names} and (len(shown - unnamed) == len(names) or bool(shown & unnamed)) and ("none on record" in shown) == (not names)


def tried(r: Rows) -> list[dict]:
    return [f for f in r.fixes if f["type"] not in TO_PEOPLE and f["handed_off_at"] and f["created_at"] < r.to.get("created_at", "")]


def altering(r: Rows) -> list[dict]:
    """Of those, the ones that change what Genie One reads."""
    return [f for f in tried(r) if f["type"] in ("ontology_page", "agent_instruction", "clarification_rule")]


def told_to_agent(r: Rows, kind: str, said: str) -> bool:
    """A rule for the agent: whole sentences with the question of this person in them, each only for the cause it puts right."""
    q = re.search(r'"([^"]*)"', said)
    name = {"Clarification rule: when a question such as Q fits more than one certified metric, ask which one is meant before answering.": "should_have_asked",
            "Instruction for the agent: when a question like Q joins two tables, join on a key that is unique on one side, so that no row is counted twice.": "wrong_join_grain",
            "Instruction for the agent: for questions like Q, apply the filters of the certified definition, and no others unless the person asks for them.": "wrong_filter",
            "Instruction for the agent: for questions like Q, calculate the metric as its certified definition does (a sum, an average or a distinct count are not interchangeable).": "wrong_aggregation",
            "Unit rule for the agent: always state the unit and scale of a figure (thousands, millions, percent, currency), and convert before answering.": "presentation_error",
            "Instruction for the agent: in a follow-up such as Q, keep the metric, period and filters the person set earlier in the conversation, and drop only what they change.": "lost_context"}.get(
                f"{kind}: " + re.sub(r'"[^"]*"', "Q", said))
    return name is not None and name == str(r.to.get("cause")).split(":")[-1] and name in r.causes() and (q is None or quoted(r, q[1]))


_is(r'The answer to "([^"]*)" gave the figure in the wrong unit or scale\.', lambda r, m: quoted(r, m[1]) and "presentation_error" in r.causes())


# ---- what My feedback says ---------------------------------------------------------------------------------------------
def _open(r, *states) -> bool:
    return r.case["state"] in states


_is(r"Thank you for telling us\.", lambda r, m: True)
_is(r"Arbiter is looking into what went wrong\.", lambda r, m: _open(r, "open", "enrich", "investigate", "verdict"))
_is(r"The case is open again, and Arbiter is looking into it once more\.", lambda r, m: _open(r, "open", "enrich", "investigate", "verdict") and r.case["reopened"] > 0)
_is(r"A person decides on your case next\.", lambda r, m: _open(r, "review"))
_is(r"There is one question for you: which figure did you expect\?", lambda r, m: _open(r, "review") and any(f["type"] == "follow_up" and f["handed_off_at"] for f in r.fixes))
_is(r"What went wrong has been looked into\. What to do about it is being decided\.", lambda r, m: _open(r, "act", "prove") and bool(r.v))
_is(r"What was found has been sent to the people who can act on it\. (Arbiter is watching whether the question goes right|Whether it has helped is not known)\.", lambda r, m: _open(r, "close", "learn") and bool(corrections(r)) and (m[1][0] == "A") == any(f["state"] == "watching" for f in corrections(r)))
_is(r"A correction has been sent, and since then the question has gone wrong less often\.", lambda r, m: any((f["watch_result"] or {}).get("helped") is True for f in corrections(r)))
_is(r"(The data behind the answer was not right|People do not agree on what this figure should mean)\.( The owner of the data has been told\.| Data governance has been asked to settle which definition stands\.)?", lambda r, m: r.verdict == ("data_wrong" if m[1].startswith("The") else "org_disagrees") and _open(r, "close", "learn")
    and (not m[2] or ("owner" in m[2]) == m[1].startswith("The") and bool(r.left("data_incident" if "owner" in m[2] else "decision_brief"))))
_is(r"It could not be established what went wrong\.", lambda r, m: r.verdict in (None, "unresolved") and _open(r, "close", "learn"))
_is(r"Something went wrong with this answer, and nothing has been sent about it\.", lambda r, m: r.verdict == "ai_wrong" and not went(r))
_is(r"A correction had been sent before you asked, and this answer still went wrong\.", lambda r, m: r.verdict == "ai_wrong" and earlier(r, "ontology_page", "agent_instruction", "clarification_rule") and not went_since(r))
_is(r"The same problem had been passed on to the people who can act on it before you asked, and this answer still went wrong\.", lambda r, m: r.verdict == "ai_wrong" and earlier(r, "access_request", "data_incident", "decision_brief")
    and not earlier(r, "ontology_page", "agent_instruction", "clarification_rule") and not went_since(r))
_is(r"What was found was sent to the people who can act on it, but it did not help or was taken back again\.", lambda r, m: r.verdict == "ai_wrong" and bool(went_since(r)) and all(f["state"] not in OUT or (f["watch_result"] or {}).get("helped") is False for f in went_since(r)))
_is(r"The case was opened again after this was sent, so it may no longer be the last word\.", lambda r, m: bool(r.case["reopened_at"]) and any(f["type"] in ("reply", "explanation") and f["handed_off_at"] and f["handed_off_at"] < r.case["reopened_at"] for f in r.fixes))
_is(r"A reply to you was written and held back, because what it rested on had changed\. What stands now is shown here\.", lambda r, m: any(f["type"] in ("reply", "explanation") and f["state"] == "rejected" and str(f["reason"]).startswith("withdrawn") for f in r.fixes))
_is(r"(The table behind this answer was out of date|This answer was read from data that was not right)\. Whether the figure itself was wrong is not known\. Ask the question again before you use the figure\.", lambda r, m: (r.recall["reason"] == "source_was_stale") == (m[1][:9] == "The table") and r.recall["corrected_value"] is None)
_is(r"This answer was wrong\.( The certified figure for it is (.*)\.| The certified figure is not shown beside it, because it was not established that everybody may see it\.)", lambda r, m: r.recall["corrected_value"] is not None and not near(r.recall["wrong_value"], r.recall["corrected_value"]) and (r.given() and near(m[2], r.recall["corrected_value"]) if m[2] else not r.for_all()))
_is(rf"This answer was wrong\. The certified figure is not shown beside it, ({TWICE}|{BAD})\.", lambda r, m: r.recall["corrected_value"] is not None and not near(r.recall["wrong_value"], r.recall["corrected_value"]) and r.for_all() and (r.conflicted() if "two checks" in m[1] else r.rotten()))


def corrections(r: Rows) -> list[dict]:
    return [f for f in went(r) if f["state"] in OUT]


def went(r: Rows) -> list[dict]:
    """Everything that ever left for somebody who can act on it, whatever became of it: taken back or of no use, it was sent."""
    known = (r.case["related_cases"] or [])[:1] if str(r.case["note"]).startswith("known pattern") else []
    return [f for f in r.fixes + [f for c in known for f in r.all("fixes", "case_id = ?", c)] if f["type"] not in TO_PEOPLE and f["handed_off_at"]]


def went_since(r: Rows) -> list[dict]:
    """What left after this person asked. What was sent before cannot be about it."""
    return [f for f in went(r) if f["handed_off_at"] >= (r.asked.get("time") or "")]


def earlier(r: Rows, *kinds) -> bool:
    return any(f["type"] in kinds and f["handed_off_at"] < r.asked["time"] for f in went(r))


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
        "Fix approved": lambda r: all(f["state"] in (*OUT, "reverted", "approved", "failed", "check_at_target") for f in current(r) if f["type"] not in TO_PEOPLE and f["state"] != "rejected"),
        "Fix sent": lambda r: all(f["state"] in (*OUT, "reverted") for f in current(r) if f["type"] not in TO_PEOPLE and f["state"] != "rejected"),
        "Person told": lambda r: any(f["state"] in OUT for f in current(r) if f["type"] in ("reply", "explanation")), "Closed": lambda r: r.case["state"] in ("close", "learn")}


def current(r: Rows) -> list[dict]:
    return [f for f in r.fixes if (f["created_at"] or "") >= (r.case["reopened_at"] or "")]


def step(r: Rows, name: str, done: bool) -> bool:
    """One step of the way of a case: whether it is done."""
    return bool(STEP[name](r)) is done


_is(r"Nothing more is planned\. The case opens again if the same question goes wrong\.", lambda r, m: _open(r, "close", "learn") and not any(f["state"] in ("awaiting_approval", "approved", "watching", "check_at_target", "failed") for f in current(r)))
_is(r"A reviewer reads the evidence and confirms the verdict or gives another one\.( One question to the person waits for approval first\.)?", lambda r, m: _open(r, "review") and bool(m[1]) == any(f["type"] == "follow_up" and f["state"] == "awaiting_approval" for f in current(r)))
_is(r"The fix has been sent\. Arbiter watches whether the question goes right until (\S+)\.", lambda r, m: m[1] == max([(f["watch_until"] or "")[:10] for f in r.fixes if f["state"] == "watching"] or [""]))
def loose(r):
    """Taken back here, and nobody has said that it is gone where it went."""
    return [f for f in r.fixes if f["state"] == "reverted" and (f["undo"] or {}).get("undone_at_target") is not True]


_is(r"A fix that was taken back may still be live at its target: somebody has to look there\.", lambda r, m: bool(loose(r)))
_is(r"A fix was taken back here and may still be live at its target\. Somebody has to look there, undo it by hand, and say so\.", lambda r, m: bool(loose(r)) and not _open(r, "review") and not waiting(r))
_is(r"The (.*?) waits for a decision(?:, and (\d+) more)?\.", lambda r, m: m[1] in {TITLE[f["type"]] for f in waiting(r)} and len(waiting(r)) == 1 + int(m[2] or 0))
_is(r"The (.*?) is approved and has not left(?:, because (everything is stopped|sending is switched off)\. An admin can change that|\. It is being sent)\.", lambda r, m: m[1] in {TITLE[f["type"]] for f in r.fixes if f["state"] == "approved"} and m[2] == r.halted())
_is(r"Arbiter is drafting and testing what to send\.", lambda r, m: _open(r, "act", "prove") and not waiting(r))
_is(r"Arbiter is looking into it again: what was sent before did not hold\.", lambda r, m: _open(r, "open", "enrich", "investigate", "verdict") and r.case["reopened"] > 0)
_is(r"Arbiter is looking into it\.( Nobody has to do anything yet\.)?", lambda r, m: _open(r, "open", "enrich", "investigate", "verdict") and bool(m[1]) != bool(loose(r)))


def waiting(r: Rows) -> list[dict]:
    return [f for f in r.fixes if f["state"] == "awaiting_approval" and (f["type"] == "recall_notice" or f in current(r))]


_is(r"Whether a policy limits who sees this figure was not established\. A reply leaves the certified figure out\.", lambda r, m: not r.for_all() and not r.claims("visibility_scoped"))
_is(r"A policy on (\S+) can limit what a person sees \((.*)\)\. Whether it limited this person is not known\.(?: A reply leaves the certified figure out\.)?", lambda r, m: r.any("visibility_scoped", lambda v: v.get("asset") == m[1] and plain(v.get("mechanism") or "mechanism not known") == plain(m[2])))
_is(r"No policy limits who sees this figure, so a reply may give it\.", lambda r, m: r.given())
_is(r"No policy limits who sees this figure\. A reply leaves it out all the same, because (two checks of it gave different figures|a table it is worked out from may not have been right)\.", lambda r, m: r.for_all() and (r.conflicted() if m[1][:3] == "two" else r.rotten()))
_is(r"No person has reviewed this verdict\.", lambda r, m: bool(r.v) and not r.v.get("reviewer"))
_is(r"No question was asked again: reruns were off or not needed, so reach is not measured\.", lambda r, m: not r.runs)
_is(r"Reruns use a service identity, and here the failure did not repeat under it: the access experiments could not be read\.", lambda r, m: service(r))
_is(r"Asked again under the service identity (.*), it came right\. The person's access, chance, or a change since then may explain that\.", lambda r, m: service(r) and any(x["identity"] == m[1] for x in r.runs))
_is(r"The question of (the .*?|FRIDAY) to (the .*?|FRIDAY) stayed open: (.*)", lambda r, m: objection(r, m[3], m[1], m[2]) and any((x["kind"], x["sender"], x["recipient"]) == ("objection", agent_of(m[1]), agent_of(m[2])) and said_like(x["payload"], m[3]) for x in r.talk()) and not any(x["sender"] == agent_of(m[2]) and x["recipient"] == agent_of(m[1]) and (x["payload"] or {}).get("outcome") in ("conceded", "upheld") and said_like(asked_by(r, x), m[3]) for x in r.talk()))
_is(r"(The .*|FRIDAY) did not run: (.*)\.", lambda r, m: any(f["agent"] == agent_of(m[1]) and f["claim"] == "skipped" and idle(f["value"].get("reason"), m[2]) for f in r.found))


IDLE = {"flag_off": "it is switched off", "budget": "the budget is spent", "quiet_hours": "it is outside the hours set for it", "stopped": "everything is stopped", "no_identity": "no test identity is set up", "suspended": "it is suspended",
        "settled": "what it could test had been tested already", "not_built": "it is not part of this release", "not_applicable": "there was no work for it"}


def idle(reason, said: str) -> bool:
    return IDLE.get(reason, plain(reason)) == said


def agent_of(name: str | None) -> str:
    """"The Access Steward", "the Lineage agent", "FRIDAY": the code of an agent."""
    return re.sub(r"^the | agent$", "", str(name or "").strip(), flags=re.I).strip().lower().replace(" ", "_")


SQL_AT = {"aggregate": "calculation", "window": "period", "segment": "segment", "extra_filter": "filters", "missing_filter": "filters", "fan_out": "joins", "grain": "grouping", "partial_rows": "rows it reads", "source": "table", "measure": "measure", "agent": "agent"}
# What one agent holds against another: the sentence, with its parts, and what on record bears each of them out.
POINTS = [
    (r"You call the answer correct, but its SQL departs from the certified route at the (?P<kind>.*)\. How can both hold\?", "answer_correct"),
    (rf"The SQL follows the certified route, yet you call (?P<answered>{NUM}) wrong against (?P<verified>{NUM})\. Where does the error come from\?", "answer_incorrect"),
    (r"You call the answer correct, but (?P<asset>\S+) was unhealthy at the time\. Correct against what\?", "answer_correct"), (r"(?P<asset>\S+) was unhealthy at the time\. Is the answer wrong, or is the table\?", "answer_incorrect"),
    (rf"Asked again, Genie One gets it right\. Are you sure (?P<answered>{NUM}) was wrong\?", "answer_incorrect"), (rf"The person expected about (?P<expected>{NUM})\. Your figure is (?P<verified>{NUM})\. Why should they believe it\?", "stated_expectation"),
    (r"The ratings split along team lines\. Is there one correct figure here\?", "rating_split"), (r'You name "(?P<cause>.*)", but the SQL departs at the (?P<kind>.*), which points elsewhere\.', "context_cause"),
    (r'You name "(?P<cause>.*)" as the cause, but none of the (?P<tested>\d+) related questions fail\. A cause should reach further than one question\.', "context_cause")]


def holds(r: Rows, p: dict) -> bool:
    """Each part of what an agent says to another is on record."""
    figures = r.claims("answer_incorrect", "answer_correct")
    return all({"kind": lambda x: r.any("sql_diff", lambda v: SQL_AT.get(v.get("kind")) == x), "answered": lambda x: any(near(x, v.get("answer_value")) for v in figures), "verified": lambda x: any(near(x, v.get("verified_value")) for v in figures),
                "asset": lambda x: r.any("source_unhealthy", lambda v: v.get("asset") == x), "expected": lambda x: r.any("stated_expectation", lambda v: near(x, v.get("expected_value"))),
                "cause": lambda x: r.any("context_cause", lambda v: CALLED.get(v.get("sub_cause")) == x.lower()), "tested": lambda x: r.variants() == (int(x), 0) or r.any("failure_region", lambda v: (v.get("tested"), v.get("failed")) == (int(x), 0)),
                "definitions": lambda x: r.any("dual_definition", lambda v: v.get("definitions") == int(x))}[k](x) for k, x in p.items() if x is not None)


def objection(r: Rows, asks: str, by: str | None = None, to: str | None = None) -> bool:
    """What one agent held against another: one of the nine things they can hold, true in every part, and about what the other found."""
    m = next(((re.fullmatch(x, asks), claim) for x, claim in POINTS if re.fullmatch(x, asks)), None)
    if m is None or not holds(r, m[0].groupdict()) or not r.claims(m[1]):
        return False
    if "follows the certified route" in asks and not r.any("sql_diff", lambda v: v.get("kind") == "none"):
        return False
    mine = {f["agent"] for f in r.found}
    return all(agent_of(x) in mine for x in (by, to) if x) and (by is None or agent_of(by) != agent_of(to))


def said_like(p: dict | None, asks: str) -> bool:
    """Whether the objection on record is the one that is quoted, told by its point."""
    words = {"right_figure_wrong_route": "How can both hold", "clean_sql_wrong_figure": "Where does the error come from", "right_figure_bad_source": "Correct against what", "wrong_figure_bad_source": "or is the table", "right_when_asked_again": "Are you sure",
             "person_expected_otherwise": "Why should they believe it", "teams_disagree": "Is there one correct figure", "sql_shows_another_cause": "points elsewhere", "failure_does_not_spread": "reach further than one"}
    return bool(p) and words.get(p.get("point"), "\0") in asks


def asked_by(r: Rows, answer: dict) -> dict | None:
    return next((x["payload"] for x in r.talk() if x["message_id"] == answer["reply_to"]), None)


def service(r: Rows) -> bool:
    """The question went right when it was asked again, and the answer the person had did not."""
    again = [x for x in r.runs if x["purpose"] not in ("hunt", "proof", "benchmark", "ablation")]
    if r.asked.get("status") == "error":        # it ended in an error for the person: under the service identity an answer came back
        return any(x["answer_value"] is not None or x["judge"] == "pass" for x in r.runs)
    return not r.claims("answer_correct") and sum(x["judge"] == "pass" for x in again) > 0


_is(r"Recomputed (.*) from the certified route; the answer said (.*?)(?:(\. They agree)|, (.*)% apart \(tolerance (.*)%\))?\.", lambda r, m: any(near(m[1], v.get("verified_value")) and near(m[2], v.get("answer_value"))
    and (not m[4] or near_share(m[4], apart(v)) and near_share(m[5], v.get("tolerance") or 0)) for v in r.claims("answer_correct" if m[3] else "answer_incorrect")) and said_so(r, m[2]))
NOT_COMPARED = {"the answer holds no figure to compare": "no_number", "no certified route exists for this question": "no_route", "the verification route failed": "route_failed", "the verification route is not cleared for use": "not_cleared",
                "the answer holds several figures and it is not clear which one answers the question": "ambiguous_number", "the answer is a list or a table, not one figure": "shape", "the unit or scale of the answer is not clear": "scale",
                "the check covered a different period": "period_mismatch", "the check covered a different segment": "segment_mismatch"}
_is(r"Could not recompute the answer: (.*)\.", lambda r, m: m[1] in NOT_COMPARED and r.any("answer_unverifiable", lambda v: v.get("reason") == NOT_COMPARED[m[1]]))
_is(r"Sources healthy at the time of the answer: (.*)\.", lambda r, m: r.any("source_healthy", lambda v: m[1].split(", ") == v.get("assets")))
_is(r"(\S+) is stale: last loaded (.*) hours before the answer\.( That .*| The figure moved .*)?", lambda r, m: any(v.get("asset") == m[1] and v.get("check") == "freshness" and span(m[2], v.get("age_hours")) and moved(v, m[3]) for v in r.claims("source_unhealthy")))
_is(r"(\S+) changed (?:(.*) hours|shortly) before the answer\.( That .*| The figure moved .*)?", lambda r, m: any(v.get("asset") == m[1] and v.get("check") == "changed_just_before" and (span(m[2], v.get("age_hours")) if m[2] else v.get("age_hours") is None) and moved(v, m[3]) for v in r.claims("source_unhealthy")))
STATE = {"failed a quality check": "quality", "had its columns changed before the answer": "schema_change", "was only partly loaded": "partial_load", "holds far more empty values than usual": "null_spike", "holds the same key more than once": "duplicate_keys",
         "had not been updated when the answer was given": "freshness"}
_is(rf"(\S+) ({'|'.join(STATE)})\.( That .*| The figure moved .*)?", lambda r, m: any(v.get("asset") == m[1] and v.get("check") == STATE[m[2]] and (STATE[m[2]] != "freshness" or v.get("age_hours") is None) and moved(v, m[3]) for v in r.claims("source_unhealthy")))
_is(r"(\S+) was changed \((.*)\)(?: (.*) hours)? before the answer\.", lambda r, m: any(v.get("asset") == m[1] and (span(m[3], v.get("hours_before")) if m[3] else v.get("hours_before") is None) and plain(v.get("operation") or "unknown") == plain(m[2]) for v in r.claims("source_changed")))
_is(r"The state of (\S+) is not known: (.*)\.", lambda r, m: r.any("source_unknown", lambda v: v.get("asset") == m[1] and {"no_history": "it keeps no history", "no_access": "Arbiter may not read its history", "not_a_table": "it is not a table",
                                                                                                         "unreachable": "it did not answer"}.get(v.get("reason"), "no reason given") == m[2]))


_is(r"The figure was (.*) before that and (.*) after it\.", lambda r, m: r.any("source_unhealthy", lambda v: near(m[1], v.get("figure_before")) and near(m[2], v.get("figure_after"))))


def moved(v: dict, said: str | None) -> bool:
    if v.get("figure_before") is not None:
        m = re.fullmatch(r" The figure moved with it, from (.*) to (.*), and stayed\. It may be a fault or a correction: nothing on record says which figure is right\.", said or "")
        return bool(m) and v.get("material") == "unknown" and near(m[1], v["figure_before"]) and near(m[2], v["figure_after"])
    return {"yes": " That changed the figure.", "no": " That did not change the figure."}.get(v.get("material")) == said


def apart(v: dict) -> float:
    """How far the two figures are from each other, as a share of the larger one."""
    return abs(v["answer_value"] - v["verified_value"]) / max(abs(v["answer_value"]), abs(v["verified_value"]), 1e-9)


def near_share(shown: str, share) -> bool:
    return abs(figure(shown) / 100 - share) <= 0.0051


HOW = {"another one": "other", "missing": "missing", "one too many": "extra", "turned around": "negated", "moved in time": "shifted", "too wide": "wider", "too narrow": "narrower", "one day off": "off_by_one_day", "without an end": "unbounded",
       "repeats rows": "fan_out", "may repeat rows": "fan_out_possible"}
FILTERED = {"the certified route has it and the SQL does not": "missing", "the SQL has it and the certified route does not": "extra", "the SQL keeps the rows the certified route leaves out": "negated", "it keeps other rows than the certified route": "other",
            "it keeps more rows than the certified route": "wider", "it keeps fewer rows than the certified route": "narrower", "different from the certified route": None}


@rule(r"(Table|Measure|Calculation|Period|Joins|Grouping|Rows read|Agent|Filters|One of the filters|Filter on (?P<column>.+?)): (?P<said>.*)\.")
def _part(r: Rows, m):
    """One part of the SQL beside the certified route. Of several filters each is named by its column, so what is said has to hold of that one."""
    kind, said, mine = PART.get(m[1].lower(), "filter"), m["said"], [v for v in r.claims("sql_part")]
    mine = [v for v in mine if v.get("part") == kind]
    if "gap" in said:
        return share_of_gap(r, kind, said)
    if kind == "filter":
        named = lambda v: next((c for c in (v.get("expected"), v.get("found")) if c), None)      # noqa: E731
        if (m[1] == "Filters") != (len(mine) == 1 and (named(mine[0]) or "other_value") == "other_value"):
            return False
        mine = [v for v in mine if named(v) == m["column"]] if m["column"] else [v for v in mine if (named(v) or "other_value") == "other_value"]
    if said == "the same as in the certified route":
        return any(v.get("outcome") == "same" for v in mine)
    how = lambda v: None if v.get("relation") in (None, "none") else v["relation"]      # noqa: E731
    unread = re.fullmatch(r"not read\. Nothing is concluded from it(?: \((.*)\))?", said)
    if unread:
        return any(v.get("outcome") not in ("same", "different") and (how(v) in (None, "other") if not unread[1] else how(v) == HOW.get(unread[1])) for v in mine)
    mine = [v for v in mine if v.get("outcome") == "different"]
    if kind == "filter":
        return said in FILTERED and any(how(v) == FILTERED[said] for v in mine)
    both = re.fullmatch(r"(?:(.*) instead of (.*?)|different from the certified route)(?: \((.*)\))?", said)
    side = lambda v, k: v.get(k) or " to ".join(x for x in (v.get(k + "_start"), v.get(k + "_end")) if x)      # noqa: E731
    return bool(both) and any(((side(v, "found"), side(v, "expected")) == (both[1], both[2]) if both[1] else not (side(v, "found") and side(v, "expected"))) and how(v) == (HOW.get(both[3], "\0") if both[3] else None) for v in mine)


def share_of_gap(r: Rows, part: str, said: str) -> bool:
    """How much of the gap one part of the query accounts for. Parts can work against each other."""
    m = re.fullmatch(r"(?:(less than 1)|(\d+))% of the gap(, in the other direction)?", said)
    if not m:
        return said == "a part of the gap that could not be measured" and r.any("gap_part", lambda v: v.get("part") == part and v.get("share") is None)
    return r.any("gap_part", lambda v: v.get("part") == part and v.get("share") is not None and (abs(v["share"]) < 0.00501 if m[1] else abs(abs(v["share"]) * 100 - int(m[2])) < 0.51 and (v["share"] < 0) == bool(m[3])))


_is(r"Not explained: (.*)\.", lambda r, m: share_of_gap(r, "unexplained", m[1]))
_is(r"Part of a finding about (.*) is not on record, so it is not read out\.", lambda r, m: any(any(x in (None, "", []) for x in (f["value"] or {}).values()) or not f["value"] for f in r.found))


_is(r"The SQL matches the certified route: (.*) from (\S+)\.", lambda r, m: r.any("sql_diff", lambda v: v.get("kind") == "none" and plain(v.get("found_measure") or "the measure") == plain(m[1]) and m[2] in [v.get("found_source"), *(v.get("tables") or [])]) and not r.any("sql_part", lambda v: v.get("outcome") == "different" and v.get("part") in ("source", "measure")))
_is(r"The SQL (reads the table|uses the measure) (\S+); the certified route (?:reads|uses) (\S+)\.", lambda r, m: r.any("sql_diff", lambda v: (v.get("found"), v.get("expected"), v.get("kind")) == (m[2], m[3], "source" if m[1][0] == "r" else "measure")))
_is(r"The SQL (reads another table|uses another measure), which could not be named; the certified route (?:reads|uses) (\S+)\.", lambda r, m: r.any("sql_diff", lambda v: v.get("found") in (None, "", "other_value", "missing") and (v.get("expected"), v.get("kind")) == (m[2], "source" if m[1][0] == "r" else "measure")))
_is(r"The SQL (?:(sets no period)|covers (another period, which could not be named|.*?)); the certified route covers (.*)\.", lambda r, m: r.any("sql_diff", lambda v: v.get("kind") == "window" and plain(v.get("expected") or "another one") == plain(m[3])
    and (v.get("found") == "missing" if m[1] else v.get("found") in (None, "", "other_value") if "could not be named" in m[2] else plain(v.get("found")) == plain(m[2]) and v.get("found") not in ("missing", "other_value"))))
_is(r"The question was answered by (\S+); the certified route sends it to (\S+)\.", lambda r, m: r.any("sql_diff", lambda v: (v.get("found"), v.get("expected")) == (m[1], m[2])) and m[1] in (r.asked.get("agent"), *(r.asked["cited_assets"] or [])))
_is(r"Part of the SQL could not be compared with the certified route, so nothing is concluded from it\.", lambda r, m: r.any("sql_diff", lambda v: v.get("kind") == "unclear"))
NO_SQL = {"The trace holds no SQL for this turn": "no_sql", "No certified route exists to compare the SQL with": "no_definition", "The SQL could not be read": "unparsed", "The SQL uses syntax that could not be read, so it was not compared": "unknown_syntax",
          "The SQL holds a parameter whose value is not in the trace": "bound_parameter", "The SQL picks its table while it runs, so the table is not known": "dynamic_table", "The statement is not a query": "not_a_query", "The SQL is too long to be read": "too_large"}
_is("(" + "|".join(NO_SQL) + r"|No SQL to read)\.", lambda r, m: r.any("sql_unavailable", lambda v: v.get("reason") == NO_SQL[m[1]] if m[1] in NO_SQL else v.get("reason") not in NO_SQL.values()))


KINDS = {"calculates the figure in another way than the certified route": "aggregate", "filters out rows the certified route keeps": "extra_filter", "leaves out a filter of the certified route": "missing_filter",
         "covers another segment than the certified route": "segment", "joins tables in a way that counts rows more than once": "fan_out", "groups the rows differently from the certified route": "grain", "reads only part of the rows": "partial_rows"}


_is("The SQL (" + "|".join(KINDS) + r")\.", lambda r, m: r.any("sql_diff", lambda v: v.get("kind") == KINDS[m[1]]))
TRIAL = {"Source health": "source_health", "Run status": "status", "Ambiguity": "ambiguity", "Reproduce": "baseline", "Remove access": "access_removed", "Read the SQL": "sql_forensics", "Other time windows": "window_match",
         "Neighbouring metrics": "metric_match", "Definition lookup": "ontology_lookup", "Repair one clause": "clause_repair", "The table as it stood": "value_as_of", "Compare two rates": "rate_comparison"}
_is(r"(.+?)(?:: (\S+))?\. (Shown by|Hinted at by|Left over after) the trial \"(.*)\"\.", lambda r, m: r.any("context_cause", lambda v: CALLED.get(v.get("sub_cause")) == m[1].lower() and (v.get("asset") or None) == m[2] and plain(TRIAL.get(m[4], m[4])) == plain(v.get("experiment") or "not named")
    and {"coincidence": "Hinted at by", "elimination": "Left over after"}.get(v.get("basis"), "Shown by") == m[3]))
OBSERVED = {" The SQL filters differently from the certified route.": "filter", " The SQL joins differently from the certified route.": "join", " The SQL calculates differently from the certified route.": "aggregate", " The SQL reads only part of the rows.": "rows",
            " The unit or scale of the answer is off.": "unit", " Part of the SQL could not be read.": "unclear_sql"}
observed = lambda v, said: v.get("observation") == OBSERVED.get(said, "\0") if said else v.get("observation") not in OBSERVED.values()      # noqa: E731
_is(r"No cause was found, and no trial could be run\.( .*)?", lambda r, m: not r.claims("context_cause") and r.any("no_context_cause", lambda v: not v.get("experiments") and observed(v, m[1])))
def open_beside(r, m) -> bool:
    """A named cause, and what the SQL kept to itself: exactly the parts that could not be told."""
    unread = [p for p in PART_WORDS if any(v.get("part") == p and v.get("outcome") == "cannot_tell" for v in r.claims("sql_part"))]
    said = {w for w in re.split(r", the | and the |^the ", m[1].lower()) if w} if not m[1].startswith("Part of") else set()
    return bool(r.claims("context_cause")) and r.any("no_context_cause", lambda v: v.get("observation") == "unclear_sql") and said == {PART_WORDS[p] for p in unread}


PART_WORDS = {"source": "table", "measure": "measure", "aggregate": "calculation", "window": "period", "filter": "filters", "join": "joins", "grain": "grouping", "rows": "rows read", "agent": "agent"}
_is(r"(The .*) could not be read from the SQL, so a second cause cannot be ruled out\.", open_beside)
_is(r"(Part of the SQL) could not be read, so a second cause cannot be ruled out\.", open_beside)
_is(r"(.*\.) The cause that was found does not cover that\.", lambda r, m: bool(r.claims("context_cause")) and r.any("no_context_cause", lambda v: observed(v, None) if m[1] == "Part of the difference has no name." else observed(v, " " + m[1])))
_is(r"(\d+) trials? found no cause\.( .*)?", lambda r, m: not r.claims("context_cause") and r.any("no_context_cause", lambda v: v.get("experiments") == int(m[1]) and observed(v, m[2])))
_is(r"The answer is not the same every time: right in (\d+) of (\d+) runs?\.(?: In the long run that fits a rate between (\d+)% and (\d+)%\.)?", lambda r, m: r.any("intermittent", lambda v: (v["passes"], v["runs"]) == (int(m[1]), int(m[2])) and (near_share(m[3], v["low"]) and near_share(m[4], v["high"]) if m[3] else None in (v.get("low"), v.get("high")))) and 0 < int(m[1]) < int(m[2]))
_is(r"(The default|A) certified definition is (\S+?)(?:: (?:(.*?) of (\S+?))?(?:, )?(?:from (\S+))?\.|\.)(?: It gives (.*)\.)?", lambda r, m: r.any("certified_definition", lambda v: v["definition"] == m[2] and bool(v.get("is_default")) == (m[1] == "The default")
    and (not m[4] or (plain(v.get("aggregate")), v.get("measure")) == (plain(m[3]), m[4])) and (not m[5] or v.get("source") == m[5]) and (near(m[6], v.get("value")) if m[6] else v.get("value") is None)))
_is(r"(.+) has (\d+) certified definitions\.", lambda r, m: r.any("dual_definition", lambda v: v["definitions"] == int(m[2]) and plain(v["metric"]) == plain(m[1])))
_is(r"Under the (default )?definition (\S+) the figure is (.*): the answer (matches|does not match) it\.", lambda r, m: r.any("definition_match", lambda v: v["definition"] == m[2] and near(m[3], v["value"]) and bool(v.get("matches")) == (m[4] == "matches") and bool(v.get("is_default")) == bool(m[1])))
_is(r"No figure could be worked out under the (?:default )?definition (\S+)\.", lambda r, m: r.any("definition_match", lambda v: v["definition"] == m[1] and v.get("value") is None))
_is(r"Read (?:by itself|together with (\d+) earlier questions?)(?:: (.*?))?(?:, from (\S+) to (\S+))?\.", lambda r, m: r.any("resolved_request", lambda v: int(m[1] or 0) == max(0, (v.get("turns_used") or 1) - 1) and (not m[2] or plain(v.get("metric")) == plain(m[2])) and (not m[3] or (v["window_start"], v["window_end"]) == (m[3], m[4]))))
_is(r"Genie One (?:dropped the (.*) the person had set earlier|kept the earlier (.*) after the person had changed it)\.", lambda r, m: r.any("context_lost" if m[1] else "context_overcarried", lambda v: plain(v.get("slot") or "setting") == plain(m[1] or m[2])))
_is(r"The question leaves the (.*) open: (\S+) readings fit\.", lambda r, m: r.any("ambiguous_slot", lambda v: str(v.get("candidates") or "several") == m[2] and plain(v.get("slot") or "request") == plain(m[1])))
_is(r"No policy limits what a person sees in the cited tables\.", lambda r, m: bool(r.claims("visibility_full")))
_is(r"Whether a policy limits what a person sees in the cited tables is not known\.", lambda r, m: bool(r.claims("visibility_unknown")))
_is(r"Changing only the (.*?) gives (.*?), (?:the certified figure|not the certified (\S+?))(?:\. (\d+) different changes give it, so this names no cause)?\.", lambda r, m: r.any("minimal_repair", lambda v: near(m[2], v["value"]) and bool(v.get("matches")) == (m[3] is None) and (m[3] is None or near(m[3], v.get("target")))
    and plain(v["clause"]) == plain(m[1]) and (v.get("alternatives") == int(m[4]) if m[4] else (v.get("alternatives") or 0) <= 1)))
_is(r"No single change to the query gives the certified figure \((\d+) tried\)\.", lambda r, m: r.any("no_single_repair", lambda v: v["tried"] == int(m[1])))
TESTED = {"putting the blamed part of the query right": "clause_repair", "a second way to the figure": "second_route", "the table as it stood before the change": "value_as_of", "asking the question again": "repeat_baseline", "the statement read against the definition": "definition"}
_is(r"(The explanation held up against a test meant to break it|A test broke the explanation|The explanation could not be put to a test)(?:: (.*))?\.", lambda r, m: r.any("sceptic_test", lambda v: v.get("outcome") == {"held": "survived", "broke": "broke", "put": "could_not_test"}[re.search("held|broke|put", m[1])[0]]
    and (plain(TESTED.get(m[2], m[2])) == plain(v.get("test")) if m[2] else not v.get("test"))))
_is(r"The fix touches (\d+) known questions?\. (?:(\d+) of them (?:was|were) not reported wrong and could change; the benchmark would notice (\d+) of those\.|It takes nothing away from a question that is right today\.)", lambda r, m: r.any("blast_radius", lambda v: (v["questions"], v["at_risk"] or 0, v["covered"] or 0 if m[2] else 0) == (int(m[1]), int(m[2] or 0), int(m[3] or 0))))
_is(r"A fix here would contradict the definition (\S+) of (\S+)\.", lambda r, m: r.any("fix_conflict", lambda v: (str(v.get("with_definition")), str(v.get("asset"))) == (m[1], m[2])))
UNCHECKED = {"the model": "model", "the ontology": "ontology", "the history of the table": "history", "where the table comes from": "lineage", "who may see the table": "visibility", "the certified route": "route", "the quality checks": "quality"}
WHY_NOT = {"no answer came back": "unreachable", "Arbiter may not read it": "no_access", "that is not set up": "not_configured", "what came back could not be read": "malformed"}
_is(r"(No single change could be tried: the certified route gives no query that Arbiter can change part by part|There is no certified route for this question that Arbiter could run itself)\.", lambda r, m: any(f["claim"] == "could_not_check" and (f["value"].get("what"), f["value"].get("reason")) == ("route", "not_configured") and (f["agent"] == "repairer") == (m[1][0] == "N") for f in r.found))
_is(r"Could not check (.*): (.*)\.", lambda r, m: r.any("could_not_check", lambda v: UNCHECKED.get(m[1], "\0" if m[1] != "the source" else v.get("what")) == v.get("what") and (WHY_NOT[m[2]] == v.get("reason") if m[2] in WHY_NOT else m[2] == "no reason given" and v.get("reason") not in WHY_NOT.values())))
_is(r"(?:(\d+) of (\d+) related questions? fails?|Not one of (\d+) related questions? fails) the same way(?: \((.*)\))?, asked in (\d+) rounds?\.", lambda r, m: r.variants() == (int(m[2] or m[3]), int(m[1] or 0)) and r.any("failure_region", lambda v: v["rounds"] == int(m[5]) and (m[4] or "").split(", ") == ([k.replace("_", " ") for k in v.get("failing_kinds") or []] if m[1] and v.get("failing_kinds") else [""])))
_is(r"No related question was asked\.", lambda r, m: r.variants()[0] == 0)
_is(r"(No|\d+) follow-up questions? (?:was|were) asked\. (\d+) questions? like it on record\.(?: An answer in this case was (.*)\.)?", lambda r, m: int(m[2]) <= r.similar() and r.any("impact", lambda v: (v["follow_ups"] or 0, v["similar_turns"]) == (0 if m[1] == "No" else int(m[1]), int(m[2])))
    and (m[3] or "").split(" and ") == ([w for w, k in (("shared", "share"), ("scheduled", "schedule"), ("saved as an artifact", "artifact"), ("sent as a notification", "notification")) if any(s.get(k) for s in r.reported())] or [""]))
_is(r"(\d+) ratings? of questions like this one\. (Some teams accept the answer and others do not|Teams do not differ in how they rate them)\.", lambda r, m: r.any("rating_split", lambda v: v["ratings"] == int(m[1]) and bool(v.get("follows_team_lines")) == (m[2][0] == "S")))
_is(r"The person expected (a higher|a lower|another) figure(?:, about (.*))?\.", lambda r, m: r.any("stated_expectation", lambda v: {"higher": "a higher", "lower": "a lower", "different": "another"}.get(v["direction"]) == m[1] and (v.get("expected_value") is None) == (m[2] is None) and (m[2] is None or near(m[2], v["expected_value"]))))
_is(r"What the person said next was about the (.*) and not about the figure they expected\.", lambda r, m: r.any("stated_expectation", lambda v: v.get("direction") == "none" and plain(v.get("about") or "answer") == plain(m[1]) and v.get("expected_value") is None))
_is(r"The person did not say what they expected\.", lambda r, m: bool(r.claims("no_expectation")) and not r.claims("stated_expectation"))
PROBED = {"working the figure out again": "recompute", "comparing it with other periods": "compare_window", "comparing it with related metrics": "compare_neighbor", "looking at the state of the tables": "lineage_freshness", "looking the definition up": "definition_lookup",
          "reading how others rated it": "rating_review"}
_is(r"Another explanation was tried, \"(.*)\", by (.*): (that bears it out|that rules it out|that could not tell)\.", lambda r, m: r.any("deep_dive", lambda v: CALLED.get(str(v["hypothesis"]).split(":")[-1]) == m[1].lower() and {"supports": "that bears it out", "refutes": "that rules it out"}.get(v.get("outcome"), "that could not tell") == m[3]
    and (v.get("probe") == PROBED[m[2]] if m[2] in PROBED else m[2] == "no test" and v.get("probe") not in PROBED.values())))
ADDS_UP = {"the parts add up to the whole": "sum_of_parts", "numerator over denominator": "numerator_over_denominator", "opening balance plus movements": "roll_forward", "the shorter periods add up": "sub_periods"}
adds = lambda v, said: v.get("identity") == ADDS_UP.get(said) if said in ADDS_UP else said == "the declared check" and v.get("identity") not in ADDS_UP.values()      # noqa: E731
_is(r"The figure is right and its unit or scale is (not stated|wrong)(?:: the right figure is (.*) times the number in the answer|: the number in the answer is (.*) times the right figure|: the figure is (a percentage|in (?:.*)))?\.", lambda r, m: r.any("unit_or_scale_mismatch", lambda v: (v.get("stated") == "missing") == (m[1] == "not stated")
    and (near(m[2], v.get("factor")) if m[2] else near(m[3], 1 / v["factor"]) if m[3] and v.get("factor") else v.get("factor") in (None, 1) and {"a percentage": "percent"}.get(m[4], (m[4] or "")[3:].lower()) == (v.get("unit") or ""))))
_is(r"The answer gives the digits its query comes to, in another unit or scale: comparing the figures shows it\.", lambda r, m: r.any("context_cause", lambda v: (v["sub_cause"], v.get("basis")) == ("presentation_error", "experiment")))
_is(r"The figure agrees with its own parts \((.*)\)\.", lambda r, m: r.any("reconciles", lambda v: adds(v, m[1])))
_is(r"(The answer does|The certified figure does|One of the two figures does) not agree with its own parts \((.*)\)\.", lambda r, m: r.any("does_not_reconcile", lambda v: adds(v, m[2]) and {"answer": "The answer does", "verified": "The certified figure does"}.get(v.get("side"), "One of the two figures does") == m[1]))
_is(r"(The SQL follows the certified route, yet the check gives another figure|Two independent checks give different figures|The certified figure does not agree with its own parts|Two checks disagree)\. A person should settle which is right\.",
    lambda r, m: r.any("check_conflict", lambda v: {"sql_matches_route": "The SQL follows", "second_route": "Two independent", "reconciliation": "The certified fi"}.get(v.get("between"), "Two checks disag")[:14] == m[1][:14]))
_is(r"Did not run: (.*)\.", lambda r, m: r.any("skipped", lambda v: idle(v.get("reason"), m[1])))


def no_work(r: Rows, *agents) -> bool:
    return any(f["claim"] == "skipped" and f["agent"] in agents and f["value"].get("reason") == "not_applicable" for f in r.found)


def wrong_figure(r: Rows) -> bool:
    return bool(r.claims("answer_incorrect"))


def failed_early(r: Rows) -> bool:
    return r.any("experiment", lambda v: v.get("name") == "status")


# an agent that had nothing to do, and why that is so
_is(r"No figure was found wrong, so there was no (cause|pattern) to look for\.", lambda r, m: no_work(r, "diagnoser" if m[1] == "cause" else "hunter") and not wrong_figure(r))
_is(r"There is no wrong figure to put right\.", lambda r, m: no_work(r, "repairer") and not wrong_figure(r))
_is(r"No cause was named for a wrong figure and no figure was found right, so there was nothing to put to a test\.", lambda r, m: no_work(r, "sceptic") and not failed_early(r) and not r.claims("answer_correct") and not (wrong_figure(r) and r.claims("context_cause")))
_is(r"The question failed before it gave an answer, so there was no (?:figure to (?:put to a test|compare|put right)|statement to compare)\.", lambda r, m: no_work(r, "sceptic", "reconciler", "repairer", "forensic") and (failed_early(r) or r.asked.get("status") == "error") and not r.claims("answer_correct", "answer_incorrect"))
_is(r"Neither the answer nor its statement names a table, so there was no access policy to look for\.", lambda r, m: no_work(r, "access_steward") and not [a for a in r.asked["cited_assets"] or [] if not a.startswith("agent:")] and not r.any("sql_diff", lambda v: bool(v.get("tables"))))
_is(r"No second definition, no second route and no parts of the figure were found to compare it with\.", lambda r, m: no_work(r, "reconciler") and not r.claims("reconciles", "does_not_reconcile", "dual_definition", "definition_match", "check_conflict"))
_is(r"No explanation was left that could still be tested\.", lambda r, m: no_work(r, "analyst") and not r.claims("deep_dive"))
_is(r"No table behind the answer has a state that is on record\.", lambda r, m: no_work(r, "lineage") and not r.claims("source_healthy", "source_unhealthy", "source_changed"))
_is(r"Something changed between two questions, but the statement could not be read, so whether it was followed is not known\.", lambda r, m: no_work(r, "context_keeper") and not r.claims("context_lost", "context_overcarried"))

# the trials
_is(r"Asked again under the service identity, it (goes wrong again|does not go wrong|goes wrong some of the time)(?: \((\d+) of (\d+) runs? gave the right figure\))?\.", lambda r, m: r.any("experiment", lambda v: v.get("name") == "baseline" and {"supports": "goes wrong again", "refutes": "does not go wrong"}.get(v["outcome"], "goes wrong some of the time") == m[1]
    and (not m[3] or (v["passed"] or 0, v["runs"]) == (int(m[2]), int(m[3])) and counted(r, int(m[2]), int(m[3])) and (int(m[2]) < int(m[3]) or "goes wrong" not in m[1]) and (int(m[2]) > 0 or "not go" not in m[1]))))
_is(r"Without (\S+|one source) the answer (comes right|is still wrong)(?: \((\d+) of (\d+) runs? gave the right figure\))?: (that is where it goes wrong|not the cause)\.", lambda r, m: (m[2][0] == "c") == (m[5][0] == "t") and r.any("experiment", lambda v: v.get("name") == "access_removed" and (v.get("subject") or "one source") == m[1]
    and {"supports": "comes right", "refutes": "is still wrong"}.get(v["outcome"]) == m[2] and (not m[4] or (v["passed"] or 0, v["runs"]) == (int(m[3]), int(m[4])))))
_is(r"Whether the answer comes right without (\S+|one source) could not be told\.", lambda r, m: r.any("experiment", lambda v: v.get("name") == "access_removed" and v["outcome"] == "inconclusive" and (v.get("subject") or "one source") == m[1] and not v.get("runs")))
_is(r"Without (\S+|one source) (\d+) of (\d+) runs? gave the right figure\. That does not settle whether it is the cause\.", lambda r, m: r.any("experiment", lambda v: v.get("name") == "access_removed" and v["outcome"] == "inconclusive" and (v.get("subject") or "one source") == m[1] and (v["passed"] or 0, v["runs"]) == (int(m[2]), int(m[3]))))
_is(r"Asked with and without (\S+|one source)(?: \((\d+) right answers? without it, (\d+) runs? on both sides together\))?: (.*)", lambda r, m: r.any("experiment", lambda v: v.get("name") == "rate_comparison" and (v.get("subject") or "one source") == m[1] and ((v["passed"], v["runs"]) == (int(m[2]), int(m[3])) if m[3] else None in (v.get("passed"), v.get("runs"))) and {"supports": "without it the answer is right more often.", "refutes": "without it the answer is right no more often."}.get(v["outcome"], "the difference is too small to prove anything.") == m[4]))
_is(r"The statement departs from the certified route(?: \((.*)\))?, and that changes the figure\.", lambda r, m: trial(r, "sql_forensics", "supports", m[1]) and (r.any("sql_part", lambda v: v["outcome"] == "different") or r.any("sql_diff", lambda v: v.get("kind") not in (None, "none"))))
_is(r"Nothing in the statement departs from the certified route in a way that changes the figure\.", lambda r, m: trial(r, "sql_forensics", "refutes"))
_is(r"Whether the statement departs from the certified route in a way that matters could not be told\.", lambda r, m: trial(r, "sql_forensics", "inconclusive"))
_is(r"The state of (\S+|the table) does not explain the figure\.", lambda r, m: trial(r, "source_health", "refutes", "" if " " in m[1] else m[1]))
_is(r"(\S+|A table) (?:was not sound when the answer was given(, and that changed the figure)\.|may not have been sound when the answer was given\. Whether it made the figure wrong is not known\.)", lambda r, m: trial(r, "source_health", "supports" if m[2] else "inconclusive", "" if " " in m[1] else m[1]))
_is(r"The ontology holds (?:no definition of (.*)|a definition of (.*), so a missing one is not the cause)\.", lambda r, m: any(v.get("name") == "ontology_lookup" and v["outcome"] == ("supports" if m[1] else "refutes") and plain(v.get("subject") or "this metric") == plain(m[1] or m[2]) for v in r.claims("experiment")))
_is(r"Whether the ontology holds a definition of (.*) could not be told\.", lambda r, m: r.any("experiment", lambda v: v.get("name") == "ontology_lookup" and v["outcome"] == "inconclusive" and plain(v.get("subject") or "this metric") == plain(m[1])))
_is(r"The question ended in an error before it gave an answer(?:: (.*))?\.", lambda r, m: r.any("experiment", lambda v: v.get("name") == "status" and plain(v.get("subject")) == plain(m[1])) and not r.claims("answer_correct", "answer_incorrect"))
_is(r"With only the (.*?) put right the figure changes(?:, to (.*?)|(\. Which figure it then gives is not known))\.", lambda r, m: r.any("experiment", lambda v: v.get("name") == "clause_repair" and v["outcome"] == "supports" and part_is(m[1], v.get("subject")) and (near(m[2], v.get("value")) if m[2] else v.get("value") is None)))
_is(r"Putting the certified (.*?) in its place does not change the figure, so this is not the cause\.", lambda r, m: r.any("experiment", lambda v: v.get("name") == "clause_repair" and v["outcome"] == "refutes" and part_is(m[1], v.get("subject"))))
_is(r"With only the (.*?) put right the figure is (.*?), against the certified (.*?)\. That does not show whether this is the cause\.", lambda r, m: r.any("experiment", lambda v: v.get("name") == "clause_repair" and v["outcome"] == "inconclusive" and part_is(m[1], v.get("subject")) and near(m[2], v.get("value")) and near(m[3], v.get("compared_with"))))
_is(r"Whether putting the (.*?) right changes the figure could not be told\.", lambda r, m: r.any("experiment", lambda v: v.get("name") == "clause_repair" and v["outcome"] == "inconclusive" and part_is(m[1], v.get("subject"))))
_is(r"(The measure the statement used, on the certified table,|The certified query, run as it is written,) (?:could not be run|gives (.*?)(?:\. The check gave (.*))?)\.", lambda r, m: r.any("experiment", lambda v: v.get("name") == "clause_repair" and (v.get("points_to") == "missing_knowledge") == (m[1][4] == "m")
    and (near(m[2], v.get("value")) if m[2] else v.get("value") is None) and (not m[3] or near(m[3], v.get("compared_with")))))
_is(r"The answer (?:could not be compared with|(is)) the figure for another (period|metric)\.", lambda r, m: r.any("experiment", lambda v: v.get("name") == BY[m[2]] and (v["outcome"] == "supports") == bool(m[1]) and None in (v.get("value"), v.get("compared_with"))))
_is(r"The figure for another (period|metric) is (.*?)\. The answer, (.*), is not that\.", lambda r, m: r.any("experiment", lambda v: v.get("name") == BY[m[1]] and v["outcome"] == "refutes" and near(m[2], v.get("value")) and near(m[3], v.get("compared_with")) and not near(m[2], v["compared_with"])))
_is(r"The answer, (.*), is also the figure for another (period|metric)\.", lambda r, m: r.any("experiment", lambda v: v.get("name") == BY[m[2]] and v["outcome"] == "supports" and near(m[1], v.get("compared_with") if v.get("compared_with") is not None else v.get("value"))))
_is(r"On (.*?) as it stood at the time (?:the figure is (.*?)(?:, against (.*) today)?|no figure could be worked out)\.", lambda r, m: r.any("experiment", lambda v: v.get("name") == "value_as_of" and plain(v.get("subject") or "the table") == plain(m[1]) and (near(m[2], v.get("value")) if m[2] else v.get("value") is None) and (not m[3] or near(m[3], v.get("compared_with")))))
_is(r"(?:\"(.*)\"|The question) has more than one meaning, and no question was asked about which one was meant\.", lambda r, m: trial(r, "ambiguity", None, m[1] or "") and not r.signal.get("clarifying_question"))


BY = {"period": "window_match", "metric": "metric_match"}


def trial(r: Rows, name: str, outcome: str | None = None, subject: str | None = None) -> bool:
    return r.any("experiment", lambda v: v.get("name") == name and outcome in (None, v.get("outcome")) and (subject is None or plain(subject) == plain(v.get("subject"))))


def part_is(said: str, part) -> bool:
    return PART.get(said, said) == part


def counted(r: Rows, right: int, runs: int) -> bool:
    """The same question, asked again: as many runs on record as are said, and as many of them right."""
    mine = [x for x in r.runs if x["purpose"] not in ("hunt", "proof", "benchmark")]
    return not mine or len(mine) >= runs and sum(x["judge"] == "pass" for x in mine) >= right


# the desk
GOES = {"reply": "the reply goes to the person who gave the feedback", "follow_up": "the question goes to the person who gave the feedback", "explanation": "the explanation goes to the person who gave the feedback", "recall_notice": "the notice goes to the person who used the answer"}
_is(r"If you approve, (?:nothing leaves yet\. (Everything is stopped|Safe mode is on|Sending is switched off): once that changes, )?(.*?)\.( Arbiter then watches whether the question goes right\.)?( The reply to the person waits until every correction has been sent\.)?", lambda r, m:
    m[2] == GOES.get(r.to["type"], f"it goes to: {r.to['target']}") and bool(m[3]) == (r.to["type"] in ("ontology_page", "agent_instruction", "clarification_rule")) and (m[1] or "").lower() == (r.halted(True) or "") and bool(m[4]) == (not m[1] and r.to["type"] not in TO_PEOPLE))
_is(r"(The questions that had failed went right more often with the fix|The fix did not pass its test|The test did not settle whether the fix works|The fix was not tested)(?:: (\d+) of (\d+) runs were right with it, (\d+) of (\d+) without it)?(?: \((.*)\))?\.(?: Of (\d+) benchmark questions, (\d+) got worse(?: and (\d+) could not be judged)?\.(?: For (\d+) of them the answers vary so much that the runs did not settle whether (?:it|they) got worse\.)?)?", lambda r, m: proven(r, m))


def proven(r: Rows, m) -> bool:
    p = r.to.get("proof") or {}
    if {"passed": "The q", "failed": "The fix d", "inconclusive": "The t", "skipped": "The fix w"}.get(p.get("status"), "\0") != m[1][:9 if p.get("status") in ("failed", "skipped") else 5] or (m[6] or "") != (p.get("reason") or ""):
        return False
    runs = [x for x in r.all("reruns", "fix_id = ?", r.to["fix_id"])]
    seen = {k: [x["judge"] == "pass" for x in runs if x["phase"] == k and x["purpose"] != "benchmark"] for k in ("after", "before")}
    had, marks = (p.get("failing") or {}).get("runs") or {}, p.get("benchmark") or {}
    return (not m[3] or [[int(m[2]), int(m[3])], [int(m[4]), int(m[5])]] == [list(had["after"]), list(had["before"])] and (not seen["after"] or len(seen["after"]) >= int(m[3]) and sum(seen["after"]) >= int(m[2]))) and \
        ((int(m[7]), int(m[8]), int(m[9] or 0), int(m[10] or 0)) == (marks.get("total"), marks.get("regressions") or 0, marks.get("unclear") or 0, marks.get("unsettled") or 0) if m[7] else not marks.get("total"))


CHANGES = {"follow a definition that is written down": "page", "begin with a question when more than one figure fits": "ask", "join on a key that is unique on one side": "join", "use the filters of the certified definition": "filter",
           "state the unit and scale as they are measured": "unit", "keep what was set earlier in the conversation": "context"}
_is(rf"Answers about (.*?) (?:({'|'.join(CHANGES)})|(read|come from|are calculated as) (.*)|(use its certified measure|cover the period asked for) \((.*)\))\.", lambda r, m: changes(r.to.get("patch") or {}, m))


def changes(p: dict, m) -> bool:
    part, to = (CHANGES[m[2]], None) if m[2] else ({"read": "source", "come from": "agent", "are calculated as": "aggregate"}[m[3]], m[4]) if m[3] else ("measure" if m[5].startswith("use") else "window", m[6])
    return plain(p.get("metric")) == plain(m[1]) and p.get("part") == part and (to is None or plain(to) in (plain(p.get("to")), plain(p.get("window"))))


# ---- what the agents said to each other --------------------------------------------------------------------------------
# These are read beside the message they belong to (`Rows.beside`): r.msg is the message, or the report that a step ends with.
WHO = r"the .*?|The .*?|FRIDAY"
Q = r'(?:"(.*?)"|nothing yet)'


def cause(said: str | None, code) -> bool:
    """A cause or a verdict in quotes is the one whose code is on record."""
    return (code in (None, "")) if said is None else CALLED.get(str(code).split(":")[-1]) == said.lower()


def says_p(shown: str, p) -> bool:
    return abs(figure(shown) / 100 - (p or 0)) <= 0.00551          # it is kept to three places before it is written in full per cent


def ranked(b: dict) -> list:
    return sorted((b.get("posterior") or {}).items(), key=lambda kv: -kv[1])


def step_of(r: Rows, agent: str) -> tuple[dict, dict] | None:
    """The belief before and after this agent had reported."""
    rows = r.all("beliefs", "case_id = ? order by step", r.id)
    return next(((a, b) for a, b in reversed(list(zip(rows, rows[1:]))) if b["after"] == agent), None)


def _plan(r, m):
    p, why = r.msg["payload"], {"playbook": "what settled earlier cases like this one comes first", "precedent": "a ruling covers this case, so only what the record needs is run", "known_pattern": "a fix for this was sent before, so only what the record needs is run"}
    first = (r.all("beliefs", "case_id = ? order by step", r.id) or [{}])[0]
    return len(p["steps"]) == int(m[1]) and agent_of(m[2]) == p["steps"][0] and why.get(p["reason"], "the test that should settle most for its cost comes first") == m[3] and cause(m[4], p["top"]) and says_p(m[5], (first.get("posterior") or {}).get(p["top"], p["p"]))


def _belief(r, m):
    """Two explanations with their shares: as the message has it, and as it stood in the belief at some step."""
    p = r.msg["payload"]
    return cause(m[1], p["top"]) and says_p(m[2], p["p"]) and cause(m[3], p["runner_up"]) and says_p(m[4], p["p2"]) and any(len(t) > 1 and t[0][0] == p["top"] and says_p(m[2], t[0][1]) and says_p(m[4], t[1][1]) for t in map(ranked, r.all("beliefs", "case_id = ?", r.id)))


_is(rf"(\d+) agents? in the plan, ({WHO}) first: (.*)\. At the start {Q} is the likeliest, with (\d+)%\.", _plan)
_is(rf"Goes to ({WHO})\. The verdict stands, and it is to find out how far the fault reaches\.", lambda r, m: agent_of(m[1]) == r.msg["recipient"] and r.msg["payload"].get("after") == "verdict"
    and any(v["verdict"] == "ai_wrong" and v["created_at"] <= r.msg["time"] for v in r.verdicts))
_is(rf"Goes to ({WHO})\. (?:(No change to the explanation in front is expected from it, and the record needs what it finds)|Its test should remove some of the doubt)\.", lambda r, m: agent_of(m[1]) == r.msg["recipient"] and bool(m[2]) == ((r.msg["payload"].get("gain") or 0) < 0.005))
_is(rf"In front: {Q} with (\d+)%, then {Q} with (\d+)%\.", _belief)
_is(rf"({WHO}) is not sent: (.*)\.", lambda r, m: agent_of(m[1]) == r.msg["payload"]["agent"] and m[2] == {"cannot_change_the_outcome": "nothing it could find would change the outcome", "agent_suspended": "it is suspended", "case_budget_reached": "the budget for this case is spent", "stop_switch_on": "everything is stopped",
    "nothing_to_map": "the answer was not found wrong, so there is no reach to map", "cause_already_settled": "the cause is settled", "no_model_or_genie_code": "it has neither a model nor a checker to work with"}.get(r.msg["payload"]["reason"])
    and not (r.msg["payload"]["reason"] == "nothing_to_map" and (r.claims("answer_incorrect") or r.asked.get("status") == "error")))

CAUSES_AT = {"table": "source", "measure": "measure", "period": "window", "calculation": "aggregate", "filters": "filter", "joins": "join"}
DIFFS = {"source": ("source",), "measure": ("measure",), "window": ("window",), "aggregate": ("aggregate", "grain"), "filter": ("extra_filter", "missing_filter", "segment", "partial_rows", "filter"), "join": ("fan_out", "join")}
# One observation in words -> what on record is that observation. A message that says it was seen has to have it behind it.
OBSERVATION = {
    "the question had been refused for lack of access": ("status: failed_access", lambda r: r.asked.get("status") == "error"), "the question had ended in an error": ("status: failed_other", lambda r: r.asked.get("status") not in ("ok", None)),
    "the question was answered without an error": ("status: ok", lambda r: r.asked.get("status") == "ok"), "something set earlier had been dropped": ("context: lost", lambda r: bool(r.claims("context_lost"))),
    "something changed earlier had been kept": ("context: overcarried", lambda r: bool(r.claims("context_overcarried"))), "the question had more than one reading": ("context: ambiguous", lambda r: bool(r.claims("ambiguous_slot"))),
    "nothing set earlier was dropped": ("context: clear", lambda r: bool(r.claims("resolved_request")) and not r.claims("context_lost", "context_overcarried")), "a policy limited what a person sees": ("visibility: scoped", lambda r: bool(r.claims("visibility_scoped"))),
    "no policy limits what a person sees": ("visibility: full", lambda r: r.for_all()), "it is not known who may see the tables": ("visibility: unknown", lambda r: bool(r.claims("visibility_unknown"))),
    "the independent check gave another figure": ("verifier: incorrect", lambda r: bool(r.claims("answer_incorrect"))), "the independent check gave the same figure": ("verifier: correct", lambda r: bool(r.claims("answer_correct"))),
    "the figure could not be checked": ("verifier: unverifiable", lambda r: bool(r.claims("answer_unverifiable"))), "the figure was right and its unit or scale wrong": ("units: scale", lambda r: bool(r.claims("unit_or_scale_mismatch"))), "the unit was right": ("units: none", lambda r: not r.claims("unit_or_scale_mismatch")),
    **{f"the statement had departed from the certified route in its {w}": (f"forensic: {k}", lambda r, k=k: r.any("sql_diff", lambda v: v.get("kind") in DIFFS[k])) for w, k in CAUSES_AT.items()}, "another agent had answered": ("forensic: agent", lambda r: r.any("sql_diff", lambda v: v.get("kind") == "agent")),
    "the statement could be read only in part": ("forensic: unclear", lambda r: r.any("sql_diff", lambda v: v.get("kind") == "unclear")), "the statement follows the certified route": ("forensic: none", lambda r: r.any("sql_diff", lambda v: v.get("kind") == "none")),
    "there was no statement to read": ("forensic: unavailable", lambda r: not r.claims("sql_diff")), "a table behind the answer had not been sound": ("source: unhealthy", lambda r: bool(r.claims("source_unhealthy"))), "the tables behind the answer were sound": ("source: healthy", lambda r: bool(r.claims("source_healthy")) and not r.claims("source_unhealthy")),
    "the state of the tables is not known": ("source: unknown", lambda r: not r.claims("source_healthy", "source_unhealthy")), "the metric had more than one certified definition": ("definitions: dual", lambda r: bool(r.claims("dual_definition"))), "there is one certified definition": ("definitions: single", lambda r: not r.claims("dual_definition")),
    "the figure followed another certified definition": ("definition: other", lambda r: r.any("definition_match", lambda v: v.get("matches") and not v.get("is_default"))), "no other definition gives the answer's figure": ("definition: default_or_none", lambda r: not r.any("definition_match", lambda v: v.get("matches") and not v.get("is_default")) or r.any("definition_match", lambda v: v.get("matches") and v.get("is_default"))),
    "the answer did not agree with its own parts": ("reconcile: answer_side", lambda r: r.any("does_not_reconcile", lambda v: v.get("side") == "answer")), "the certified figure did not agree with its own parts": ("reconcile: check_side", lambda r: r.any("does_not_reconcile", lambda v: v.get("side") == "verified")),
    "the figure agrees with its own parts": ("reconcile: holds", lambda r: bool(r.claims("reconciles"))), "the parts were not added up": ("reconcile: untested", lambda r: not r.claims("reconciles")), "the person had said what they expected": ("expectation: stated", lambda r: r.any("stated_expectation", lambda v: v.get("direction") != "none")),
    "the person did not say what they expected": ("expectation: none", lambda r: not r.any("stated_expectation", lambda v: v.get("direction") != "none")), "some teams accepted the answer and others did not": ("split: team_lines", lambda r: r.any("rating_split", lambda v: v.get("follows_team_lines"))),
    "the teams do not differ": ("split: none", lambda r: not r.any("rating_split", lambda v: v.get("follows_team_lines"))), "many related questions had failed": ("region: wide", lambda r: r.variants()[1] >= 3), "a few related questions had failed": ("region: narrow", lambda r: r.variants()[1] > 0),
    "no related question fails": ("region: clean", lambda r: r.variants()[0] > 0 and r.variants()[1] == 0), **{f"putting only the {w} right had given the certified figure": (f"repair: supports:{k}", lambda r, k=k: r.any("minimal_repair", lambda v: v.get("clause") == k and v.get("matches"))) for w, k in CAUSES_AT.items()},
    "no single change gives the certified figure": ("repair: none_match", lambda r: bool(r.claims("no_single_repair"))), "no change to the query was tried": ("repair: untested", lambda r: not r.claims("minimal_repair", "no_single_repair")), "the answer had varied from run to run": ("variation: intermittent", lambda r: bool(r.claims("intermittent"))),
    "the answer is the same every time": ("variation: steady", lambda r: not r.claims("intermittent")), "no trial showed a cause": ("cause: none", lambda r: not r.claims("context_cause")),
    "no other explanation that was tried could be borne out": ("deep: inconclusive", lambda r: bool(r.claims("deep_dive")) and not r.any("deep_dive", lambda v: v.get("outcome") == "supports" and v.get("probe") != "recompute"))}


def observation(r: Rows, said: str, code: str, seen: bool) -> bool:
    """`code` is what the message holds. `seen`: it is said to have been seen, and not only to be what one would expect."""
    m = re.fullmatch(r'a (trial had shown|test had borne out) "(.*)"', said)
    if m:
        here = [v.get("sub_cause") for v in r.claims("context_cause")] if m[1][0:5] == "trial" else [str(v.get("hypothesis")).split(":")[-1] for v in r.claims("deep_dive") if v.get("outcome") == "supports"]
        return code.startswith("cause: cause:" if m[1][0:5] == "trial" else "deep: supports:") and cause(m[2], code) and (not seen or code.split(":")[-1] in here)
    if said not in OBSERVATION:
        return False
    want, so = OBSERVATION[said]
    return want == code and (not seen or bool(so(r)))


_is(rf"If it were {Q} and not {Q}, one would expect that (.*)\. Is that so\?", lambda r, m: cause(m[1], r.msg["payload"]["alternative"]) and cause(m[2], r.msg["payload"]["against"]) and m[1] != m[2] and observation(r, m[3], r.msg["payload"]["would_show"], False))
_is(rf"No: (.*)\. That speaks against {Q}\.", lambda r, m: r.msg["payload"]["outcome"] == "refuted" and cause(m[2], r.msg["payload"]["alternative"]) and observation(r, m[1], r.msg["payload"]["by"], True))
_is(rf"Nothing on the board tells the two apart\. {Q} stays possible\.", lambda r, m: r.msg["payload"]["outcome"] == "stands" and cause(m[1], r.msg["payload"]["alternative"]))
_is(rf"({WHO}) has not settled it, so {Q} stays possible\.", lambda r, m: r.msg["payload"]["outcome"] == "untestable" and cause(m[2], r.msg["payload"]["alternative"]) and agent_of(m[1]) == (r.msg["payload"].get("needs") or "agent_that_could_tell"))

# What an agent answers when it is questioned -> (the code of it, what on record it rests on). The parts are checked by `holds`.
ANSWERS = [
    (r"The figure matches within tolerance here\. The route is still wrong and may not match next time\.", "same_figure_by_another_route", lambda r: bool(r.claims("answer_correct"))),
    (r"From missing knowledge: no definition page exists for this metric, so clean SQL was written against the wrong idea of it\.", "no_definition_to_follow", lambda r: r.any("context_cause", lambda v: v.get("sub_cause") == "missing_knowledge")),
    (r"Correct against the table as it stood\. I read the same table, so this only shows the answer was faithful to it, not that the table was right\.", "faithful_to_a_bad_source", lambda r: bool(r.claims("answer_correct")) and bool(r.claims("source_unhealthy"))),
    (r"The answer: its SQL also departs at the (?P<kind>.*), which explains the gap whatever the state of the table\.", "sql_departs_anyway", lambda r: bool(r.claims("answer_incorrect"))),
    (rf"Yes\. The person was given (?P<answered>{NUM}) and the certified route gives (?P<verified>{NUM})\. A later pass means it varies, or was since fixed\.", "the_recorded_answer_was_wrong", lambda r: bool(r.claims("answer_incorrect"))),
    (rf"(?P<verified>{NUM}) was recomputed from the certified route without seeing the original SQL\. The gap is with the expectation\.", "recomputed_independently", lambda r: bool(r.claims("stated_expectation"))),
    (r"No\. There are (?P<definitions>\d+) certified definitions, and I checked only one of them\.", "one_of_several_definitions", lambda r: bool(r.claims("dual_definition"))),
    (r"An experiment showed it directly; the difference in the SQL follows from that\.", "an_experiment_showed_it", lambda r: r.any("context_cause", lambda v: v.get("basis") not in ("coincidence", "elimination")) and r.any("experiment", lambda v: v.get("outcome") == "supports")),
    (r"An experiment points to it as well\. It is a hint and no proof\.", "an_experiment_showed_it", lambda r: r.any("context_cause", lambda v: v.get("basis") in ("coincidence", "elimination")) and r.any("experiment", lambda v: v.get("outcome") == "supports")),
    (r"It fails again on this question under a service identity, so the cause holds\. It is a narrow one\.", "it_repeats_on_this_question", lambda r: r.any("experiment", lambda v: v.get("name") == "baseline" and v.get("outcome") == "supports")),
    (r"It did not fail again when asked under a service identity either\. I cannot settle this from the board\.", "it_did_not_repeat", lambda r: not r.any("experiment", lambda v: v.get("name") == "baseline" and v.get("outcome") == "supports")),
    (r"Nothing on the board settles that\. It goes in the case file as an open question\.", "not_explained", lambda r: True)]


def _replied(r, m):
    p = r.msg["payload"]
    if {"I stand by it": "upheld", "Fair": "conceded", "Open": "open"}[m[1]] != p["outcome"]:
        return False
    hit = next(((re.fullmatch(x, m[2]), code, so) for x, code, so in ANSWERS if re.fullmatch(x, m[2])), None)
    return hit is not None and hit[1] == p["because"] and holds(r, hit[0].groupdict()) and bool(hit[2](r))


_is(r"(I stand by it|Fair|Open)\. (.*)", _replied)
_is("(" + "|".join(x.replace("?P<kind>", "").replace("?P<answered>", "").replace("?P<verified>", "").replace("?P<asset>", "").replace("?P<expected>", "").replace("?P<cause>", "").replace("?P<tested>", "") for x, _ in POINTS) + ")",
    lambda r, m: objection(r, m[0], r.msg["sender"], r.msg["recipient"]) and said_like(r.msg["payload"], m[0]))

# how an exchange ended
_is(rf"The doubt was answered: {Q} is ruled out\.", lambda r, m: r.replied("refuted") and cause(m[1], r.msg["payload"]["alternative"]))
_is(rf"The doubt stands: {Q} is still possible\.", lambda r, m: r.replied("stands") and cause(m[1], r.msg["payload"]["alternative"]))
_is(rf"The doubt stands: nothing that ran could rule out {Q}\.", lambda r, m: r.replied("untestable") and cause(m[1], r.msg["payload"]["alternative"]))
_is(r"Nobody answered\.", lambda r, m: r.replied(None))
_is(rf"({WHO}) gave way\.", lambda r, m: r.replied("conceded") and agent_of(m[1]) == r.msg["recipient"])
_is(rf"({WHO}) stood by it and showed why\.", lambda r, m: r.replied("upheld") and agent_of(m[1]) == r.msg["recipient"])
_is(rf"It stayed open\. Nothing on the board settles it between ({WHO}) and ({WHO})\.", lambda r, m: r.replied("open") and (agent_of(m[1]), agent_of(m[2])) == (r.msg["recipient"], r.msg["sender"]))


# how far a report moved the belief
def clear_lead(b: dict) -> bool:
    first, *rest = sorted(b["posterior"].values(), reverse=True)
    return first > 0.30 and first - (rest[0] if rest else 0) >= 0.10 - 1e-9


def _in_front(r, m):
    a, b = step_of(r, r.msg["sender"]) or (None, None)
    return b is not None and clear_lead(b) and cause(m[1], b["top"]) and says_p(m[2], b["posterior"][b["top"]]) and \
        (a["top"] != b["top"] and clear_lead(a) and cause(m[3], a["top"]) and says_p(m[4], a["posterior"][a["top"]]) if m[3] else not clear_lead(a))


def _still_open(r, m):
    a, b = step_of(r, r.msg["sender"]) or (None, None)
    return b is not None and not clear_lead(b) and cause(m[1], b["top"]) and says_p(m[2], b["posterior"][b["top"]])


def _again(r, m):
    a, b = step_of(r, r.msg["sender"]) or (None, None)
    return b is not None and not clear_lead(a) and a["top"] != b["top"] and clear_lead(b) and cause(m[1], b["top"]) and says_p(m[2], b["posterior"][b["top"]])


def _moved(r, m):
    a, b = step_of(r, r.msg["sender"]) or (None, None)
    if b is None or a["top"] != b["top"] or not cause(m[1], b["top"]):
        return False
    was, now = a["posterior"][a["top"]], b["posterior"][b["top"]]
    return says_p(m[3], was) and says_p(m[4], now) and (now > was) == (m[2] == "more") if m[2] else says_p(m[5], now) and abs(now - was) < 0.0111 and moved_by(a, b) >= 0.0294


def moved_by(a: dict, b: dict) -> float:
    return sum(abs(b["posterior"].get(h, 0) - a["posterior"].get(h, 0)) for h in {*a["posterior"], *b["posterior"]}) / 2


_is(rf"This put {Q} in front, with (\d+)%\. (?:Before it was {Q}, with (\d+)%|Before that no explanation stood out)\.", _in_front)
_is(rf"Still open: no explanation stands out\. The likeliest is {Q}, with (\d+)%\.", _still_open)
_is(rf"{Q} is in front again, with (\d+)%\.", _again)
_is(rf"(?:This made )?{Q} (?:(more|less) likely: from (\d+)% to (\d+)%|stays in front with (\d+)%\. What changed is the order behind it)\.", _moved)
_is(r"This did not move the belief\.", lambda r, m: r.msg["payload"].get("after") == "verdict" and not step_of(r, r.msg["sender"])
    or (step_of(r, r.msg["sender"]) or [0])[0] != 0 and moved_by(*step_of(r, r.msg["sender"])) < 0.03)

# how it ended
_is(rf"To a person: a verdict like this one was corrected before\. The cause then was {Q}\.", lambda r, m: cause(m[1], r.msg["payload"]["truth_then"]))
_is(r"To a person: (.*)\.", lambda r, m: not r.msg["payload"].get("truth_then") and plain(r.msg["payload"]["reason"]) == plain(m[1]))
_is(r"From what was found the rules settle nothing, and nothing in the belief speaks strongly against that\.", lambda r, m: r.msg["payload"]["verdict"] == "unresolved" and any(v["verdict"] == "unresolved" or v["rule"] in ("known_pattern", "human_review") or v["precedents"] for v in r.verdicts))
_is(rf"From what was found the rules settle nothing, and the belief says {Q}, with (\d+)%\. A person decides\.", lambda r, m: r.msg["payload"]["rule"] == "none" and cause(m[1], r.msg["payload"]["belief"]) and says_p(m[2], r.msg["payload"]["p"]) and any(v["verdict"] == "unresolved" or v["rule"] == "human_review" for v in r.verdicts))
_is(rf"The rules say {Q}, and nothing in the belief speaks strongly against it\.", lambda r, m: cause(m[1], r.msg["payload"].get("sub_cause") or r.msg["payload"]["verdict"]) and r.first_verdict(r.msg["payload"].get("sub_cause") or r.msg["payload"]["verdict"]))
_is(rf"The rules say {Q} and the belief says {Q}, with (\d+)%\. A person decides\.", lambda r, m: cause(m[1], r.msg["payload"]["rules"]) and cause(m[2], r.msg["payload"]["belief"]) and says_p(m[3], r.msg["payload"]["p"]) and m[1] != m[2] and r.first_verdict(r.msg["payload"]["rules"]))
_is(rf"({WHO}) was held to its charter: (.*)\.", lambda r, m: agent_of(m[1]) == r.msg["payload"]["agent"] and m[2] == {"confidence_above_record": "it was surer than its record allows, so its confidence was lowered", "out_of_charter_claim": "it posted a kind of finding it may not post, and that was removed",
    "evidence_points_nowhere": "its evidence points at nothing that exists, so the finding was removed", "over_budget": "it spent more than it may on one case, which was noted", "crashed": "it failed during the run, and what it wrote was removed",
    "contradiction": "two findings contradict each other, so a person reads the case"}.get(r.msg["payload"]["rule"]))
_is(rf"(A person corrected the verdict|The cause is confirmed): {Q}(?:, in (.*?))?\. (\d+) confirmed cases? in memory\.", lambda r, m: (r.msg["payload"]["what"] == "overturned verdict") == m[1].startswith("A person") and cause(m[2], r.msg["payload"]["truth"]) and int(m[4]) == (r.msg["payload"]["n"] or 0)
    and (plain(r.msg["payload"].get("scope")) == plain(m[3]) if m[3] else r.msg["payload"].get("scope") in (None, "", "*", "all domains")) and (not m[1].startswith("A person") or any(v["review_outcome"] == "overturned" or v["rule"] == "human_review" for v in r.verdicts)))
_is(r"Closed after (\d+) steps?\. (A person reads it before anything is drafted|The fixed rules give the verdict)\.", lambda r, m: int(m[1]) == r.msg["payload"]["steps"] == len([x for x in r.talk() if x["kind"] == "dispatch" and x["seq"] < r.msg["seq"] and x["seq"] > max([y["seq"] for y in r.talk() if y["kind"] == "handoff" and y["seq"] < r.msg["seq"]] or [0])])
    and bool(r.msg["payload"]["hold"]) == m[2].startswith("A person"))


class NoRule(AssertionError):
    """Nobody has said what would make this sentence true."""


def judge(sentence: str, r: Rows) -> bool | None:
    """True or false of these rows. None: it asserts nothing about them."""
    if sentence in ADVICE:
        return None
    known = False
    for pattern, fn in RULES:
        m = pattern.fullmatch(sentence)
        if not m:
            continue
        got = fn(r, m)
        if got is NotImplemented:
            continue
        if got:                         # a sentence two rules can read is true where one of them bears it out
            return True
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
