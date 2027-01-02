"""What the fixed rules cannot see for themselves, and a person has to.

The rules name the best evidenced cause. That is not enough to act on alone when the evidence carries a second cause,
when the leading one was only guessed at, or when two checks do not agree. Each reason below comes from the closed list
in `board/schema.py`, is a fixed check over typed findings, and changes no verdict: it only asks for a person.

A policy nobody could read (`visibility_unknown`) is not a reason: in a workspace that hides its policies it would
hold every case and say nothing about any of them.
"""
from __future__ import annotations

import math

from board.schema import CORE_SUB_CAUSES
from core import answer, util
from rules import engine

FAR = 100                   # two figures this many times apart
SHARE = 0.05                # a part of the gap smaller than this is not a cause of its own
# A cause that shows in another part than its own: the wrong agent reads its own table, an undefined metric is added up some other way,
# another definition of the metric adds up something else.
ALSO_IN = {"wrong_agent": ("source",), "missing_knowledge": ("measure", "aggregate"), "should_have_asked": ("measure", "aggregate"), "wrong_metric_definition": ("aggregate",),
           "wrong_aggregation": ("measure",), "lost_context": ("window", "filter", "measure"), "org_disagrees": ("measure", "aggregate")}
CLEAR_RATINGS = 6           # a team split read from fewer ratings than this is not clear, unless its test says so


def _names(cause: str) -> str:
    return cause.split(":")[-1]


def _scale_slip(answer, verified) -> bool:
    """Are two figures so far apart that a unit, not a query, is the likely reason? 13.4 against 13,400,000 is a missing "million"
    more often than another table, and the table that differs as well must not hide it."""
    if not answer or not verified:
        return False
    return abs(math.log10(abs(verified)) - math.log10(abs(answer))) >= math.log10(FAR) - 0.005      # a rounded figure is not exactly a power of ten away


def _compound(b, v: dict, approved) -> bool:
    """Is there, or could there be, a second cause that acting on this verdict would leave in place?"""
    named = {v["verdict"], v["sub_cause"], *(_names(c["cause"]) for c in v["contributing"])}
    gap = {p["part"] for p in b.lists.get("gap_part", []) if p.get("part") in engine.PART_CAUSES and abs(p.get("share") or 0) >= SHARE}
    if v["verdict"] != "unresolved" and any(engine.PART_CAUSES[p] not in named and not any(p in ALSO_IN.get(n, ()) for n in named) for p in gap):
        return True      # a part of the gap that none of the named causes accounts for
    beside, seen, doubts = v["contributing"], engine.departures(b), engine.doubts(b)
    if v["verdict"] == "unresolved":
        return len(beside) > 1
    if v["verdict"] == "data_wrong" and (seen or engine.undefined(b)):      # a metric nobody wrote down: the checker may have taken the same wrong one
        return True
    if engine.undefined(b) and v["sub_cause"] != "missing_knowledge":      # the wrong figure may come from there
        doubts.setdefault("measure", {})
    if {"source", "agent"} & set(seen) and "measure" in doubts:      # on another table a column has to be judged by its name
        m = doubts["measure"]
        counted = m.get("found") in engine.ROW_COUNT and any(p.get("part") == "aggregate" and p.get("outcome") == "same" for p in b.lists.get("sql_part", []))
        if m.get("expected") and (m.get("found") == m["expected"] or counted):      # a count of rows is right where rows are to be counted
            doubts = {p: d for p, d in doubts.items() if p != "measure"}
    if b.get("context_cause", {}).get("experiment") == "access_removed" and doubts.get("window", {}).get("relation") == "other":
        del doubts["window"]      # a label on another table: without that table the answer came right, so what the label stands for there holds nothing more
    if {"wrong_metric_definition", "wrong_aggregation"} <= named:
        return True      # another column, added up another way. Where that pair is no metric on record, one metric taken whole and two mistakes look the same
    if beside:
        settled = v["basis"] == "experiment" and all(c.get("basis") == "experiment" and _names(c["cause"]) in (*approved, "data_wrong") for c in beside)
        return not (settled and engine.read_whole(b) and not doubts)
    if v["verdict"] != "ai_wrong" or v["basis"] != "experiment" or "answer_incorrect" not in b:
        return False
    if v["sub_cause"] in engine.repaired(b) or v["sub_cause"] == "should_have_asked" or v["sub_cause"] == "missing_knowledge" and engine.metric_matched(b) or b.get("context_cause", {}).get("experiment") == "access_removed":
        return False                          # with this one thing put right the figure came right: nothing else is wrong
    if not engine.read_whole(b):              # what was not read may hold another
        return "sql_diff" in b
    return bool(doubts)


def _touches(sick: dict, b) -> bool:
    """Could this table have moved the figure? Not when the whole statement was read and the table is not in it."""
    read, asset = b.get("sql_diff", {}).get("tables") or [], sick.get("asset")
    if not (engine.read_whole(b) and read and "other_value" not in read and asset) or sick.get("depth"):
        return True
    return any(engine.same_table(asset, t) for t in read)


def _misread(turn: dict, metric: str | None, checked: dict | None) -> bool:
    """Read again with the metric's name at hand, does the answer hold another figure than the one that was checked, or no single one?

    A Verifier that counts the routes that agree has read the answer with the whole question at hand: that is the better reading."""
    if not checked or checked.get("answer_value") is None or checked.get("routes_agree") or not turn.get("answer"):
        return False
    frame = answer.read(turn["answer"], metric, checked.get("unit"))
    figures = frame.candidates if frame.ambiguous else [frame.value]
    return any(x is not None and util.same_number(x, checked["answer_value"], 0.001) is False for x in figures)


def _unsound(b) -> bool:
    """Was the checked figure worked out from a table that is itself shown to have been unsound? Both causes may be proven, and the
    figure a reply would state as certified is still not the right one."""
    source = b.get("sql_diff", {}).get("expected_source")
    return any(s.get("material") == "yes" and (not source or engine.same_table(s.get("cited") or s.get("asset") or source, source)) for s in b.lists.get("source_unhealthy", []))


def _unexplained(b, v: dict) -> bool:
    """Is a part of the gap left that nobody can explain? What another table adds cannot be worked out, so the Repairer reports it as
    unexplained. When the same statement on the certified table gives the certified figure, that table is the explanation."""
    whole = engine.repaired(b) & {v["sub_cause"], "wrong_source" if v["sub_cause"] == "wrong_agent" else None}
    return not whole and any(p.get("part") == "unexplained" and abs(p.get("share") or 0) >= SHARE for p in b.lists.get("gap_part", []))


def _by_unit(b, v: dict, text: str | None, metric: str | None, segment: str | None) -> bool:
    """Is the unit all that is wrong? The statement does what the certified route does, two routes agree on the figure, and the answer gives
    it exactly so many times too small or too large. An answer that may have said so, in a word nobody here knows, may have said it right.
    A currency is another matter: the figures agree, and that the checker names another one is its word alone."""
    off = b["unit_or_scale_mismatch"]
    if v["sub_cause"] != "presentation_error" or off.get("factor") in (None, 1) or not engine.as_certified(b) or not text:
        return False
    return answer.scales_named(text) == bool(answer.read(text, metric, off.get("unit")).scale) and answer.says_no_more(text, (metric, segment))


def reasons(findings: list[dict], v: dict, approved=CORE_SUB_CAUSES, turn: dict | None = None, metric: str | None = None, turns_used: int = 1,
            segment: str | None = None, own_period: bool = False) -> list[str]:
    """Why a person should look at this verdict, from the evidence alone. `v` is what the engine decided, `approved` the
    sub-causes an admin accepted, `metric` the name of what was asked for, `segment` the part of it, `turns_used` how many turns of the conversation the
    question rests on, `own_period` whether this turn is known to have named the period itself."""
    b = engine.board(findings)
    seen, verdict = engine.departures(b), v["verdict"]
    right, wrong = b.get("answer_correct"), b.get("answer_incorrect")
    hold = []
    open_ = {c.get("observation") for c in b.lists.get("no_context_cause", [])} - {None, "none"}
    if _compound(b, v, approved) or verdict == "ai_wrong" and "unclear_sql" in open_:      # what could not be read may hold a second cause. It is not evidence of an unknown one
        hold.append("compound_cause")
    split = b.get("rating_split.team_lines")
    clear = split and right and (split.get("strength") or ("clear" if (split.get("ratings") or 0) >= CLEAR_RATINGS else "unclear")) == "clear"
    follows_other = "definition_match.other" in b
    # That a second definition exists does not show that this answer follows it, or that anybody disagrees. One that took the other column by
    # mistake gives that definition's very figure: in the SQL and in every figure the two look the same, and only ratings by team tell them apart.
    if verdict == "ai_wrong" and v["basis"] == "elimination" or verdict == "org_disagrees" and not split and not follows_other:
        hold.append("cause_by_elimination")
    if verdict == "ai_wrong" and v["basis"] == "coincidence":
        hold.append("cause_by_coincidence")
    # A question that fits two metrics: the statement follows one of them and the check may have taken the other.
    follows = b.get("sql_diff", {}).get("kind") == "none" and engine.read_whole(b) and v["sub_cause"] != "should_have_asked"
    # A checker and a certified route that differ: whatever the cause, nobody can say yet which of the two figures is the certified one, and a reply states it.
    # A brief on two definitions states a figure for each, and a table that moved the figure makes them no basis for a ruling.
    if "check_conflict" in b or verdict == "ai_wrong" and wrong and _unsound(b) or verdict == "org_disagrees" and "source_unhealthy.material" in b or wrong and follows or right and seen and engine.read_whole(b) or any(r.get("side") != "answer" for r in b.lists.get("does_not_reconcile", [])):
        hold.append("check_conflict")
    if b.get("answer_unverifiable", {}).get("reason") in ("ambiguous_number", "scale") or "unit_or_scale_mismatch" in b and not _by_unit(b, v, (turn or {}).get("answer"), metric, segment) \
            or _misread(turn or {}, metric, right or wrong) or wrong and "aggregate" not in seen and not (v["sub_cause"] in ("should_have_asked", "missing_knowledge") and engine.metric_matched(b)) and _scale_slip(wrong.get("answer_value"), wrong.get("verified_value")):
        hold.append("ambiguous_number")
    sick = b.lists.get("source_unhealthy", [])
    if any(s.get("material") not in ("yes", "no") and _touches(s, b) for s in sick) or verdict == "data_wrong" and "source_unhealthy.material" not in b:
        hold.append("source_material_unknown")
    if "visibility_scoped.open" in b:
        hold.append("visibility_scoped")
    if "intermittent" in b:
        hold.append("intermittent")
    # Part of the request came from earlier turns. A period the conversation may have set is a slip of the query or a lost context,
    # and the Context Keeper says which only when it can: `changed` alone leaves both open. One that this turn named itself was not lost.
    said = {"context_lost", "context_overcarried"} & set(b)
    dropped = wrong and not said and (turns_used > 1 and set(seen) & {"measure", "window", "filter"} and "resolved_request" not in b
                                      or b.get("resolved_request", {}).get("changed") and "window" in seen and not own_period)
    if set(seen) & {"grain", "rows"} or dropped or verdict == "ai_wrong" and (
            "no_single_repair" in b or _unexplained(b, v) or open_ - {"unclear_sql"}):
        hold.append("unmodelled_evidence")
    if follows_other and (verdict != "org_disagrees" or wrong and "measure" in seen and not split) or "dual_definition" in b and "measure" in seen and not b.lists.get("definition_match"):
        hold.append("answer_matches_other_definition")
    if any(t.get("outcome") == "broke" for t in b.lists.get("sceptic_test", [])):
        hold.append("sceptic_broke_it")
    if verdict == "org_disagrees" and split and not clear and not follows_other:
        hold.append("unverified_split")
    return hold
