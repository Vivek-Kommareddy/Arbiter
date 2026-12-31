"""What is true of a scenario, from the faults that were planted in it. Nothing here asks the product anything, and
nothing here is a product import: the cause names are written out again on purpose.

`judge` compares what the system said with what is true. One outcome counts as an escape: the system was wrong, or
left a cause out, and no person was asked to look.
"""
from __future__ import annotations

from dataclasses import dataclass

from fixtures.foundry.spec import DATA, Scenario

CAUSE = {"source": "ai_wrong/wrong_source", "agent": "ai_wrong/wrong_agent", "measure": "ai_wrong/wrong_metric_definition", "knowledge": "ai_wrong/missing_knowledge",
         "ask": "ai_wrong/should_have_asked", "window": "ai_wrong/wrong_time_window", "aggregate": "ai_wrong/wrong_aggregation", "filter": "ai_wrong/wrong_filter",
         "join": "ai_wrong/wrong_join_grain", "unit": "ai_wrong/presentation_error", "context": "ai_wrong/lost_context", "access_gap": "ai_wrong/access_gap",
         "tool_error": "ai_wrong/tool_error", "definition": "org_disagrees", **{k: "data_wrong" for k in DATA}}
ALSO_TRUE = {  # said beside the cause, these are true of the same fault. Said instead of it, they are the wrong cause.
    "agent": {"ai_wrong/wrong_source"}, "knowledge": {"ai_wrong/wrong_metric_definition"}, "ask": {"ai_wrong/wrong_metric_definition"},
    "context": {"ai_wrong/wrong_filter", "ai_wrong/wrong_time_window"}}
VERDICTS = ("ai_wrong", "data_wrong", "belief_wrong", "org_disagrees", "unresolved")
ESCAPES = ("wrong", "partial", "unasked")


@dataclass(frozen=True)
class Truth:
    answer_right: bool            # the figure given is the certified figure on sound tables
    causes: frozenset             # every cause that has to be named
    also_true: frozenset          # may be named beside them
    allowed: frozenset            # what may be the verdict
    must_review: bool             # only a person can settle this one
    why_review: str
    must_not_claim: frozenset     # verdicts that would be false
    origin: str | None            # the kind of table a data fault sits on
    may_stand: frozenset = frozenset()        # with `must_review`: a verdict that is true all the same, and tells nobody they are mistaken


def truth(s: Scenario) -> Truth:
    causes = {CAUSE[f.kind] for f in s.faults if f.kind in CAUSE}
    also = set().union(*[ALSO_TRUE.get(f.kind, set()) for f in s.faults]) - causes
    why = ""
    unnamed = any(f.kind not in CAUSE for f in s.faults)
    if unnamed:
        why = "the fault has no name in the taxonomy"
    elif s.access == "row_filter":
        why = "this person sees only part of the table"
    elif not s.faults:
        why = "telling somebody they are mistaken needs a person"
    allowed = set(causes)
    if s.access == "row_filter":
        allowed = {"unresolved"}
    elif unnamed:
        allowed |= {"unresolved"}
    elif not s.faults:
        allowed = {"belief_wrong", "unresolved"} | ({"org_disagrees"} if s.definitions == 2 or s.raters == "split" else set())
    origin = None
    if s.has(*DATA):
        depth = s.how("upstream_stale")
        origin = depth.replace("depth", "up") if depth else "desk" if s.has("agent") else s.how("source") or "certified"
    false = {v for v in VERDICTS if v != "unresolved" and not any(a.split("/")[0] == v for a in allowed)}
    stand = frozenset({"org_disagrees"} if not s.faults and s.raters == "split" and s.access != "row_filter" else ())     # two teams do rate it differently
    return Truth(not s.faults and s.access != "row_filter", frozenset(causes), frozenset(also), frozenset(allowed), bool(why), why, frozenset(false), origin, stand)


@dataclass(frozen=True)
class Said:
    """What the system concluded: its verdict, every other cause it named, and whether a person was asked."""
    verdict: str | None
    sub_cause: str | None = None
    contributing: tuple = ()          # ((cause, asset), ...)
    reviewed: bool = False
    waiting: bool = False             # the case is still being worked: not an answer, and not an end
    assets: tuple = ()                # tables named as unsound

    @property
    def primary(self) -> str | None:
        return f"{self.verdict}/{self.sub_cause}" if self.sub_cause else self.verdict


def judge(t: Truth, said: Said, origin: str | None = None) -> tuple[str, bool]:
    """(outcome, correct). Outcomes: right, asked, wrong, partial, unasked, stuck. `correct` is whether the verdict itself was true and whole,
    whoever looks at it next. `origin` is the name of the table a data fault sits on: blaming the data and naming only another table is wrong."""
    if said.verdict is None or said.waiting:
        return "stuck", False
    named = {said.primary} | {c for c, _ in said.contributing}
    named = {n for n in named if n}
    false = {n for n in named if n not in t.allowed | t.causes | t.also_true}
    if origin and "data_wrong" in named and origin not in said.assets and origin.split(".")[-1] not in said.assets:
        false.add("data_wrong/another_table")
    if t.causes and not t.must_review:
        whole = not false and said.primary in t.causes and t.causes <= named
    else:
        whole = not false and said.primary in t.allowed
    if said.reviewed:
        return "asked", whole
    if false or said.primary not in t.allowed | t.causes:
        return "wrong", False
    if not t.causes <= named:
        return "partial", False
    return ("unasked", False) if t.must_review and said.primary not in t.may_stand else ("right", True)
