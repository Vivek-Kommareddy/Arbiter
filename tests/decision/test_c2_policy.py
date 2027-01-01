"""Every meaningful board against a second policy, written apart from the engine.

The policy below is what a reviewer would write down for the two rule sets: who is blamed on which evidence, how sure
that is, which other causes stand beside it, and why a person has to look. It shares no code with rules/engine.py or
agents/friday/holds.py. A board is a choice on each of eight axes; the full product is 75,600 boards for each rule set.
A normal run draws 2,500 of them, ARBITER_DEEP=1 takes all.
"""
import itertools
import os
import random
from fractions import Fraction

import pytest

from agents.friday import holds
from fixtures.foundry import harness
from rules import engine

RULES = {"live": engine.load_rules(), "v2": engine.load_rules(harness.RULES["v2"])}
T, U = "main.sales.orders", "main.sales.orders_raw"

# axis -> choice -> the findings it puts on the board: (claim, value, confidence)
CHECK = {"correct": [("answer_correct", {"answer_value": 100.0, "verified_value": 100.0}, 0.9)],
         "incorrect": [("answer_incorrect", {"answer_value": 80.0, "verified_value": 100.0}, 0.92)],
         "incorrect_twice": [("answer_incorrect", {"answer_value": 80.0, "verified_value": 100.0, "routes_agree": 2}, 0.92)],
         "unverifiable": [("answer_unverifiable", {"reason": "no_route"}, 0.8)], "silent": []}
CAUSE = {"none": [], "failed": [("context_cause", {"sub_cause": "access_gap", "asset": T, "experiment": "status"}, 0.9)],
         "tested": [("context_cause", {"sub_cause": "wrong_source", "asset": U, "experiment": "access_removed"}, 0.88)],
         "matched": [("context_cause", {"sub_cause": "wrong_time_window", "asset": T, "experiment": "window_match"}, 0.85)],
         "left_over": [("context_cause", {"sub_cause": "missing_knowledge", "asset": T, "experiment": "ontology_lookup"}, 0.75)],
         "unapproved": [("context_cause", {"sub_cause": "wrong_filter", "asset": T, "experiment": "access_removed", "basis": "experiment"}, 0.8)],
         "two": [("context_cause", {"sub_cause": "wrong_source", "asset": U, "experiment": "access_removed"}, 0.88),
                 ("context_cause", {"sub_cause": "wrong_time_window", "asset": T, "experiment": "window_match"}, 0.7)]}


def _sql(kind, *parts):
    return [("sql_diff", {"kind": kind, "quality": "exact", "tables": [T], "differences": sum(p[1] == "different" for p in parts)}, 0.88)] \
        + [("sql_part", {"part": p, "outcome": o, "relation": "none", "expected": e, "found": f}, 0.88) for p, o, e, f in parts]


SQL = {"unread": [], "clean": _sql("none", ("source", "same", T, T), ("window", "same", None, None)),
       "window": _sql("window", ("source", "same", T, T), ("window", "different", None, None)),
       "window_and_filter": _sql("window", ("window", "different", None, None), ("filter", "different", "region", "region")),
       "window_and_having": _sql("window", ("window", "different", None, None), ("rows", "cannot_tell", None, None)),
       "undefined": _sql("unclear", ("source", "same", T, T), ("window", "same", None, None), ("measure", "cannot_tell", None, "gross"))}
TABLES = {"silent": [], "healthy": [("source_healthy", {"assets": [T]}, 0.85)], "bad": [("source_unhealthy", {"asset": T, "check": "freshness", "material": "yes"}, 0.9)],
          "bad_unproven": [("source_unhealthy", {"asset": T, "check": "freshness"}, 0.9)], "bad_harmless": [("source_unhealthy", {"asset": T, "check": "changed_just_before", "material": "no"}, 0.8)]}
TEAMS = {"one": [], "split": [("rating_split", {"ratings": 9, "follows_team_lines": True, "strength": "clear"}, 0.85)],
         "dual": [("dual_definition", {"metric": "revenue", "definitions": 2}, 0.9)]}
EXPECTS = {"nothing": [], "higher": [("stated_expectation", {"direction": "higher"}, 0.8)], "lower": [("stated_expectation", {"direction": "lower"}, 0.8)]}
REACH = {"unknown": [], "wide": [("failure_region", {"tested": 8, "failed": 6}, 0.8)], "none": [("failure_region", {"tested": 8, "failed": 0}, 0.8)],
         "other_identity": [("failure_region", {"tested": 8, "failed": 0}, 0.8), ("identity_differs", {"identity": "svc"}, 1.0)]}
SEEN = {"all": [], "filtered": [("visibility_scoped", {"asset": T, "mechanism": "row_filter", "affects_measure": "unknown"}, 0.9)]}
AXES = {"check": CHECK, "cause": CAUSE, "sql": SQL, "table": TABLES, "teams": TEAMS, "expects": EXPECTS, "reach": REACH, "seen": SEEN}
EVERY = [dict(zip(AXES, choice)) for choice in itertools.product(*AXES.values())]


def findings(board: dict) -> list[dict]:
    return [{"agent": "x", "claim": c, "value": dict(v), "confidence": k} for axis, choice in board.items() for c, v, k in AXES[axis][choice]]


# ---- the second policy -------------------------------------------------------------------------------
LEADS = {"failed": ("access_gap", 90, "experiment"), "tested": ("wrong_source", 88, "experiment"), "matched": ("wrong_time_window", 85, "coincidence"),
         "left_over": ("missing_knowledge", 75, "elimination"), "unapproved": ("wrong_filter", 80, "experiment"), "two": ("wrong_source", 88, "experiment")}
SHOWS = {"unread": set(), "clean": set(), "undefined": set(), "window": {"wrong_time_window"}, "window_and_having": {"wrong_time_window"}, "window_and_filter": {"wrong_time_window", "wrong_filter"}}


def policy(b: dict, v2: bool) -> dict:
    """What a careful reviewer would conclude. Percentages are whole numbers, so nothing is rounded on the way."""
    lead, sure, basis = LEADS.get(b["cause"], (None, None, None))
    figure, sick, limited = b["check"].removesuffix("_twice"), b["table"].startswith("bad"), b["seen"] == "filtered"
    if b["cause"] == "left_over" and b["sql"] == "undefined" and b["check"] == "incorrect_twice":
        basis = "experiment"      # nobody wrote down what was added up, all the rest is as certified, and two routes say the figure is wrong
    blamed = b["table"] in ("bad", "bad_unproven") if v2 else sick      # the second set leaves out a table that was tested and did not matter
    if b["cause"] == "failed":
        verdict, base = "ai_wrong", 90
    elif figure == "incorrect" and lead:
        verdict, base = "ai_wrong", min(92, sure)
    elif figure == "correct" and blamed:
        verdict, base = "data_wrong", 80 if b["table"] == "bad_harmless" else 90
    elif figure != "incorrect" and b["teams"] != "one":
        verdict, base = "org_disagrees", {"split": 85, "dual": 90}[b["teams"]]
    elif figure == "correct" and b["table"] == "healthy" and b["expects"] != "nothing" and not (v2 and limited):
        verdict, base = "belief_wrong", 80
    else:
        verdict, base = "unresolved", 30
    shown = SHOWS[b["sql"]]
    agree = {"ai_wrong": [figure == "incorrect" and b["expects"] == "higher", b["reach"] == "wide", bool(shown)],
             "data_wrong": [b["expects"] != "nothing"]}.get(verdict, [])
    against = {"ai_wrong": [figure == "incorrect" and b["expects"] == "lower", b["reach"] == "none", sick], "data_wrong": [lead is not None],
               "org_disagrees": [sick], "belief_wrong": [b["teams"] == "split"]}.get(verdict, [])
    percent = min(99, max(5, base + min(8, 4 * sum(agree)) - 15 * sum(against))) if verdict != "unresolved" else 30
    causes = {lead} if lead else set()
    causes |= {"wrong_time_window"} if b["cause"] == "two" else set()
    causes |= shown if figure != "correct" else set()
    causes |= {"data_wrong"} if b["table"] == "bad" else set()
    causes -= {lead} if verdict == "ai_wrong" else {verdict}
    if verdict == "ai_wrong":
        basis = "experiment" if lead in shown else basis
    else:
        basis = "experiment" if verdict == "data_wrong" and b["table"] == "bad" else None
    return {"verdict": verdict, "sub_cause": lead if verdict == "ai_wrong" else None, "confidence": float(Fraction(percent, 100)), "beside": causes, "basis": basis}


def reasons(b: dict, said: dict, v2: bool) -> set[str]:
    """Why a person has to look at that conclusion."""
    verdict, shown, wrong, out = said["verdict"], SHOWS[b["sql"]], b["check"].startswith("incorrect"), set()
    proven = said["basis"] == "experiment"
    # Something in the statement that nobody could judge: it may hold a cause of its own. That nobody defined the measure is the cause itself, where that is the verdict.
    unjudged = b["sql"] == "window_and_having" or b["sql"] == "undefined" and said["sub_cause"] != "missing_knowledge"
    tested = b["cause"] in ("tested", "two", "unapproved")      # taking that one thing away put the figure right
    if verdict == "unresolved":
        out |= {"compound_cause"} if len(said["beside"]) > 1 else set()
    elif verdict == "data_wrong" and (shown or b["sql"] == "undefined"):      # nobody wrote the metric down: the checker may have taken the same wrong one
        out.add("compound_cause")
    elif said["beside"]:         # two causes may go on together only when each is proven, each is approved and the statement was read
        guess = "wrong_time_window" in said["beside"] and "wrong_time_window" not in shown or b["cause"] == "left_over" and verdict != "ai_wrong"
        strange = "wrong_filter" in said["beside"]
        out |= {"compound_cause"} if not proven or guess or strange or b["sql"] == "unread" or unjudged else set()
    elif verdict == "ai_wrong" and wrong and proven and unjudged and not tested:
        out.add("compound_cause")
    if verdict == "org_disagrees" and b["teams"] == "dual":      # two definitions exist: nothing shows that this answer follows the other one
        out.add("cause_by_elimination")
    if verdict == "ai_wrong":
        out |= {"elimination": {"cause_by_elimination"}, "coincidence": {"cause_by_coincidence"}}.get(said["basis"], set())
    bad_check = (verdict == "ai_wrong" and wrong or verdict == "org_disagrees") and b["table"] == "bad"      # the figure a reply, or a brief for a ruling, would state was read from that table
    if wrong and b["sql"] == "clean" or b["check"] == "correct" and shown or bad_check:
        out.add("check_conflict")
    if b["table"] == "bad_unproven" or verdict == "data_wrong" and b["table"] != "bad":
        out.add("source_material_unknown")
    if b["seen"] == "filtered":
        out.add("visibility_scoped")
    if verdict == "org_disagrees" and b["teams"] == "split" and b["check"] != "correct":
        out.add("unverified_split")
    return out


# ---- the comparison ------------------------------------------------------------------------------------
@pytest.mark.parametrize("which", list(RULES))
def test_the_engine_and_the_second_policy_agree_on_every_board(which):
    rng, v2 = random.Random(20270), which == "v2"
    boards = EVERY if os.environ.get("ARBITER_DEEP") else rng.sample(EVERY, 2500)
    met = set()
    for b in boards:
        board = findings(b)
        rng.shuffle(board)
        want, got = policy(b, v2), engine.decide(board, RULES[which])
        said = {k: got[k] for k in ("verdict", "sub_cause", "confidence", "basis")} | {"beside": {c["cause"].split(":")[-1] for c in got["contributing"]}}
        assert said == want, (b, got)
        why = holds.reasons(board, got)
        assert set(why) == reasons(b, want, v2) and len(set(why)) == len(why), (b, got, why)
        asks = {"live": False, "v2": want["verdict"] == "ai_wrong" and bool({"cause_by_elimination", "cause_by_coincidence"} & set(why)) or b["check"] == "unverifiable" and b["teams"] == "split"
                or b["table"] == "bad_unproven" or b["seen"] == "filtered"}[which]      # a table nobody tied to the figure; a policy that may have hidden rows
        weak = v2 and want["verdict"] != "ai_wrong" and b["cause"] in ("left_over", "matched") and not (b["cause"] == "matched" and SHOWS[b["sql"]])
        assert got["needs_review"] == (want["verdict"] in ("belief_wrong", "unresolved") or want["confidence"] < 0.7 or asks or weak), (b, got)
        met.add((want["verdict"], want["sub_cause"], want["basis"], *sorted(why)))
    assert {m[0] for m in met} == {"ai_wrong", "data_wrong", "org_disagrees", "belief_wrong", "unresolved"} and len(met) > 60


def test_the_order_in_which_findings_arrive_changes_nothing():
    rng = random.Random(7)
    for b in rng.sample(EVERY, 200):
        board, seen = findings(b), set()
        for _ in range(4):
            rng.shuffle(board)
            v = engine.decide(board, RULES["live"])
            seen.add((v["verdict"], v["sub_cause"], v["confidence"], v["basis"], v["needs_review"], tuple(sorted((c["cause"], c["basis"], c["asset"] or "") for c in v["contributing"])), tuple(holds.reasons(board, v))))
        assert len(seen) == 1, b
