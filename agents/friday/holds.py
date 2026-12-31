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
CLEAR_RATINGS = 6           # a team split read from fewer ratings than this is not clear, unless its test says so


def _names(cause: str) -> str:
    return cause.split(":")[-1]


def _scale_slip(answer, verified) -> bool:
    """Are two figures so far apart that a unit, not a query, is the likely reason? 13.4 against 13,400,000 is a missing "million"
    more often than another table, and the table that differs as well must not hide it."""
    if not answer or not verified:
        return False
    return abs(math.log10(abs(verified / answer))) >= math.log10(FAR) - 0.005      # a rounded figure is not exactly a power of ten away


def _compound(b, v: dict, approved) -> bool:
    """Is there, or could there be, a second cause that acting on this verdict would leave in place?"""
    if len({p["part"] for p in b.lists.get("gap_part", []) if p.get("part") != "unexplained" and abs(p.get("share") or 0) >= SHARE}) > 1:
        return v["verdict"] != "unresolved"
    beside, seen, doubts = v["contributing"], engine.departures(b), engine.doubts(b)
    if v["verdict"] == "unresolved":
        return len(beside) > 1
    if v["verdict"] == "data_wrong" and seen:
        return True
    # A part the route says nothing about cannot be compared in any case of this workspace: it is no doubt about this one. A
    # measure nobody defined is: the wrong figure may come from there.
    doubts = {p: d for p, d in doubts.items() if d.get("expected") or d.get("expected_start") or p == "measure" and v["sub_cause"] != "missing_knowledge"}
    if {"source", "agent"} & set(seen) and "measure" in doubts:      # on another table a column has to be judged by its name
        m = doubts["measure"]
        if m.get("expected") and m.get("found") in (m["expected"], *engine.ROW_COUNT):
            doubts = {p: d for p, d in doubts.items() if p != "measure"}
    if beside:
        settled = v["basis"] == "experiment" and all(c.get("basis") == "experiment" and _names(c["cause"]) in (*approved, "data_wrong") for c in beside)
        return not (settled and engine.read_whole(b) and not doubts)
    if v["verdict"] != "ai_wrong" or v["basis"] != "experiment" or "answer_incorrect" not in b:
        return False
    if v["sub_cause"] in engine.repaired(b) or v["sub_cause"] == "should_have_asked" or b["context_cause"].get("experiment") == "access_removed":
        return False                          # with this one thing put right the figure came right: nothing else is wrong
    if not engine.read_whole(b):              # what was not read may hold another
        return "sql_diff" in b
    return bool(doubts)


def _touches(sick: dict, b) -> bool:
    """Could this table have moved the figure? Not when the whole statement was read and the table is not in it."""
    read, asset = [t.lower() for t in b.get("sql_diff", {}).get("tables") or []], (sick.get("asset") or "").lower()
    if not (engine.read_whole(b) and read and "other_value" not in read and asset) or sick.get("depth"):
        return True
    return any(asset == t or asset.endswith("." + t) or t.endswith("." + asset) for t in read)      # a statement may leave the catalog or schema out


def _misread(turn: dict, metric: str | None, checked: dict | None) -> bool:
    """Read again with the metric's name at hand, does the answer hold another figure than the one that was checked, or no single one?"""
    if not checked or checked.get("answer_value") is None or not turn.get("answer"):
        return False
    frame = answer.read(turn["answer"], metric, checked.get("unit"))
    return bool(frame.ambiguous) or frame.value is not None and util.same_number(frame.value, checked["answer_value"], 0.001) is False


def reasons(findings: list[dict], v: dict, approved=CORE_SUB_CAUSES, turn: dict | None = None, metric: str | None = None, turns_used: int = 1) -> list[str]:
    """Why a person should look at this verdict, from the evidence alone. `v` is what the engine decided, `approved` the
    sub-causes an admin accepted, `metric` the name of what was asked for, `turns_used` how many turns of the conversation the question rests on."""
    b = engine.board(findings)
    seen, verdict = engine.departures(b), v["verdict"]
    right, wrong = b.get("answer_correct"), b.get("answer_incorrect")
    hold = []
    if _compound(b, v, approved):
        hold.append("compound_cause")
    if verdict == "ai_wrong" and v["basis"] == "elimination":
        hold.append("cause_by_elimination")
    if verdict == "ai_wrong" and v["basis"] == "coincidence":
        hold.append("cause_by_coincidence")
    follows = b.get("sql_diff", {}).get("kind") == "none" and engine.read_whole(b)
    if "check_conflict" in b or wrong and follows or right and seen and engine.read_whole(b) or any(r.get("side") != "answer" for r in b.lists.get("does_not_reconcile", [])):
        hold.append("check_conflict")
    if b.get("answer_unverifiable", {}).get("reason") in ("ambiguous_number", "scale") or "unit_or_scale_mismatch" in b \
            or _misread(turn or {}, metric, right or wrong) or wrong and "aggregate" not in seen and _scale_slip(wrong.get("answer_value"), wrong.get("verified_value")):
        hold.append("ambiguous_number")
    sick = b.lists.get("source_unhealthy", [])
    if any(s.get("material") not in ("yes", "no") and (verdict == "data_wrong" or _touches(s, b)) for s in sick) or verdict == "data_wrong" and "source_unhealthy.material" not in b:
        hold.append("source_material_unknown")
    if "visibility_scoped.affects" in b:
        hold.append("visibility_scoped")
    if "intermittent" in b:
        hold.append("intermittent")
    dropped = turns_used > 1 and wrong and set(seen) & {"measure", "window", "filter"} and not {"resolved_request", "context_lost", "context_overcarried"} & set(b)
    if set(seen) & {"grain", "rows"} or dropped or verdict == "ai_wrong" and (
            "no_single_repair" in b or any(p.get("part") == "unexplained" and abs(p.get("share") or 0) >= SHARE for p in b.lists.get("gap_part", []))):
        hold.append("unmodelled_evidence")
    if "definition_match.other" in b and verdict != "org_disagrees" or "dual_definition" in b and "measure" in seen and not b.lists.get("definition_match"):
        hold.append("answer_matches_other_definition")
    if any(t.get("outcome") == "broke" for t in b.lists.get("sceptic_test", [])):
        hold.append("sceptic_broke_it")
    split = b.get("rating_split.team_lines")
    if verdict == "org_disagrees" and split and not (right and (split.get("strength") or ("clear" if (split.get("ratings") or 0) >= CLEAR_RATINGS else "unclear")) == "clear"):
        hold.append("unverified_split")
    return hold
