"""When FRIDAY asks for a person. Each reason has boards that must raise it and near neighbours that must not."""
import random
from pathlib import Path

import pytest

from agents.friday import agent as friday
from agents.friday import holds
from board.schema import HOLD_REASONS, PROPOSED_SUB_CAUSES, SUB_CAUSES
from core import pipeline, reasoning
from core.log import set_setting
from fixtures.foundry import harness
from fixtures.foundry.platform import ScenarioPlatform
from fixtures.foundry.spec import Scenario
from rules import engine
from tests.reading import DEEP

T, RAW = "main.sales.orders", "main.sales.orders_raw"
RIGHT = ("answer_correct", {"answer_value": 100.0, "verified_value": 100.0}, 0.9)
WRONG = ("answer_incorrect", {"answer_value": 80.0, "verified_value": 100.0}, 0.92)
TABLE = ("sql_part", {"part": "source", "outcome": "same", "expected": T, "found": T}, 0.88)


def diff(kind="none", quality="exact", tables=(T,)):
    return ("sql_diff", {"kind": kind, "quality": quality, "tables": list(tables)}, 0.88)


def part(name, outcome="different", expected=None, found=None, **more):
    return ("sql_part", {"part": name, "outcome": outcome, "relation": "other" if outcome == "different" else "none", **({"expected": expected} if expected else {}), **({"found": found} if found else {}), **more}, 0.88)


def cause(sub, experiment="sql_forensics", c=0.88, asset=T, **more):
    return ("context_cause", {"sub_cause": sub, "asset": asset, "experiment": experiment, **more}, c)


def sick(material=None, asset=T, **more):
    return ("source_unhealthy", {"asset": asset, "check": "freshness", **({"material": material} if material else {}), **more}, 0.9)


def look(*claims, rules=None, **about):
    board = [{"agent": "x", "claim": c, "value": v, "confidence": k} for c, v, k in claims]
    v = engine.decide(board, rules)
    return v, set(holds.reasons(board, v, **about))


WINDOW = [WRONG, diff("window"), TABLE, part("window"), cause("wrong_time_window")]
SOURCE = [WRONG, diff("source", tables=[RAW]), part("source", expected=T, found=RAW), part("measure", "cannot_tell", "amount", "amount"), cause("wrong_source", asset=RAW)]
KNOWN = [WRONG, (WINDOW[1][0], {**WINDOW[1][1], "expected_source": T}, 0.88), *WINDOW[2:]]
UNDEFINED = [WRONG, diff("unclear"), TABLE, part("measure", "cannot_tell", found="gross"), part("aggregate", "cannot_tell", found="sum")]
BY_LABEL = ("sql_part", {"part": "window", "outcome": "cannot_tell", "relation": "other", "expected_start": "2025-07-01", "expected_end": "2025-08-01"}, 0.5)
NO_PAGE = cause("missing_knowledge", "ontology_lookup", 0.75)
SPLIT = ("rating_split", {"follows_team_lines": True, "ratings": 8}, 0.85)
OTHER = [("definition_match", {"definition": "b", "matches": True, "is_default": False}, 0.9), ("definition_match", {"definition": "a", "matches": False, "is_default": True}, 0.9)]
MATCH = ("experiment", {"name": "metric_match", "outcome": "supports"}, 0.9)
TWICE = ("answer_incorrect", {**WRONG[1], "routes_agree": 2}, 0.92)      # a second route gives the checked figure too
TRIED = ("experiment", {"name": "clause_repair", "outcome": "refutes", "subject": "window", "points_to": "wrong_time_window"}, 0.9)      # both readings of the period give one figure
THIRD = ("check_conflict", {"between": "second_route", "gap": 0.1}, 0.88)
FIXED = ("minimal_repair", {"clause": "window", "matches": True, "alternatives": 1}, 0.9)
HIDES = ("visibility_scoped", {"asset": T, "affects_measure": "unknown"}, 0.9)
DUAL = ("dual_definition", {"definitions": 2}, 0.9)
V2 = engine.load_rules(path=engine.RULES_PATH.with_name("challenger.yaml"))


def off(answer, verified):
    return ("answer_incorrect", {"answer_value": answer, "verified_value": verified}, 0.9)


def unread(name, **more):
    """A part of the statement that nobody could judge, as Forensic posts it."""
    return part(name, "cannot_tell", **more)



# (what is on the board, the reasons a person is asked for)
BOARDS = {
    "one cause the statement shows": (WINDOW, set()),
    "another table, the same column": (SOURCE, set()),
    "another table and another column on it": (SOURCE[:3] + [part("measure", "cannot_tell", "amount", "fee"), SOURCE[-1]], {"compound_cause"}),
    "two differences, both approved causes": (WINDOW + [part("source", expected=T, found=RAW)], set()),
    "two differences, and a part the route does not describe": (WINDOW + [part("source", expected=T, found=RAW), part("aggregate", "cannot_tell", found="sum")], set()),
    "two differences, and a described part that could not be told": (WINDOW + [part("source", expected=T, found=RAW), part("filter", "cannot_tell", "region", "region")], {"compound_cause"}),
    "another metric's column and its way of adding up, and nothing that shows it is that metric": ([WRONG, diff("measure"), TABLE, part("measure", found="gross"), part("aggregate", found="sum"), cause("wrong_metric_definition")], {"compound_cause"}),
    "the same, and the answer is that metric's own figure": ([WRONG, diff("measure"), TABLE, part("measure", found="gross"), part("aggregate", found="sum"), cause("wrong_metric_definition"), MATCH], set()),
    "a difference no admin has approved a cause for": (WINDOW + [part("filter", expected="region")], {"compound_cause"}),
    "a period the route gives and nobody could place": (SOURCE + [unread("window", expected_start="2025-07-01", expected_end="2025-08-01")], {"compound_cause"}),
    "a second part that could not be told": (WINDOW + [part("filter", "cannot_tell", "region", "region")], {"compound_cause"}),
    "a part the route does not describe": (WINDOW + [part("aggregate", "cannot_tell", found="sum")], set()),
    "a measure nobody defined beside a wrong period": (WINDOW + [part("measure", "cannot_tell", found="gross")], {"compound_cause"}),
    "a named cause, and groups kept or left out by a HAVING": (SOURCE + [unread("rows")], {"compound_cause"}),
    "the wrong agent, and a join that may repeat rows": ([WRONG, diff("agent"), part("agent", expected="agent:a", found="agent:b"), unread("join", relation="fan_out_possible", found="main.sales.lines"), cause("wrong_agent", asset="agent:b")],
                                                         {"compound_cause"}),
    "a named cause, and a join nobody could follow": (SOURCE + [unread("join")], {"compound_cause"}),
    "a condition the route does not know, which may be the period": (SOURCE + [unread("filter", relation="extra", found="is_last_month")], {"compound_cause"}),
    "a condition, and a route that says nothing about conditions": (SOURCE + [unread("filter", found="region")], set()),
    "one table taken away puts it right, whatever could not be read": ([WRONG, diff("unclear"), unread("rows"), cause("wrong_source", "access_removed", asset=RAW)], set()),
    "rows counted on another table, and rows are to be counted": (SOURCE[:3] + [part("measure", "cannot_tell", "order_id", "all_rows"), part("aggregate", "same", "count", "count"), SOURCE[-1]], set()),
    "rows counted on another table, and nobody says what is to be counted": (SOURCE[:3] + [part("measure", "cannot_tell", "amount", "all_rows"), unread("aggregate", found="count"), SOURCE[-1]], {"compound_cause"}),
    "two wrong tables, nothing read": ([WRONG, cause("wrong_source", "access_removed", asset=RAW), cause("wrong_source", "access_removed", asset="main.x.z")], {"compound_cause"}),
    "a statement read only in part": ([WRONG, diff("unclear", "partial"), part("window"), cause("wrong_agent", asset="agent:b")], {"compound_cause"}),
    "another table, asked for the period by its label": (SOURCE + [BY_LABEL], {"compound_cause"}),      # nobody knows which days that label stands for there
    "the same, and a period named on top of that doubt": (SOURCE + [BY_LABEL, cause("wrong_time_window")], {"compound_cause"}),
    "the same, and without that table the answer came right": (SOURCE[:-1] + [BY_LABEL, cause("wrong_source", "access_removed", 0.9, RAW), cause("wrong_time_window")], set()),
    "the same, and the dates can be read in two ways": (SOURCE[:-1] + [part("window", "cannot_tell", expected_start="2025-07-01"), cause("wrong_source", "access_removed", 0.9, RAW), cause("wrong_time_window")], {"compound_cause"}),
    "a wrong period on a bad table, both proven": (WINDOW + [sick("yes")], {"check_conflict"}),      # the causes are clear, and the checked figure came from that table
    "the same, and the table that feeds it is the bad one": (KNOWN + [sick("yes", asset="main.land.feed", cited=T, depth=1)], {"check_conflict"}),
    "the same, and the bad table is a copy the check never read": (KNOWN + [sick("yes", asset=RAW)], set()),
    "the same, and the bad table did not move the figure": (KNOWN + [sick("no")], set()),
    "a bad table and a statement that departs": ([RIGHT, diff("window"), part("window"), sick("yes")], {"compound_cause", "check_conflict"}),
    "two parts of the gap": ([WRONG, cause("wrong_source", "access_removed")] + [("gap_part", {"part": p, "share": 0.5}, 0.9) for p in ("window", "source")], {"compound_cause"}),
    "two parts of the gap, and a proven cause for each": (WINDOW + [part("source", expected=T, found=RAW)] + [("gap_part", {"part": p, "share": 0.5}, 0.9) for p in ("window", "source")], set()),
    "all of the gap in a part nobody named": (WINDOW + [("gap_part", {"part": "source", "share": 1.0}, 0.9)], {"compound_cause"}),
    "the wrong agent, and all of the gap in its table": ([WRONG, cause("wrong_agent", "access_removed", asset="agent:b"), ("gap_part", {"part": "source", "share": 1.0}, 0.9)], set()),
    "one part of the gap": ([WRONG, cause("wrong_source", "access_removed"), ("gap_part", {"part": "source", "share": 1.0}, 0.9), ("gap_part", {"part": "window", "share": 0.01}, 0.9)], set()),
    "no page, and a statement clean wherever it can be compared": (UNDEFINED + [NO_PAGE], {"cause_by_elimination"}),      # a wrong check looks the same
    "the same, called an experiment": (UNDEFINED + [cause("missing_knowledge", "ontology_lookup", 0.85, basis="experiment")], {"cause_by_elimination"}),
    "the same, and the one route says how many it was": ([("answer_incorrect", {**WRONG[1], "routes_agree": 1}, 0.92), *UNDEFINED[1:], NO_PAGE], {"cause_by_elimination"}),
    "the same, and a second route to the checked figure": ([TWICE, *UNDEFINED[1:], NO_PAGE], set()),
    "the same, and the figure of another metric": (UNDEFINED + [NO_PAGE, MATCH], set()),
    "two routes, and a described part that could not be told": ([TWICE, *UNDEFINED[1:], unread("filter", expected="region"), NO_PAGE], {"cause_by_elimination"}),
    "two routes, and a HAVING": ([TWICE, *UNDEFINED[1:], unread("rows"), NO_PAGE], {"cause_by_elimination"}),
    "no page, and nothing read": ([WRONG, NO_PAGE], {"cause_by_elimination"}),
    "no page, another metric's figure, and a period that alone could not be told": (UNDEFINED + [unread("window", expected_start="2025-07-01", expected_end="2025-08-01"), NO_PAGE, MATCH], set()),
    "the same, and a period that is another one": (UNDEFINED + [part("window"), NO_PAGE, MATCH], {"cause_by_elimination", "compound_cause"}),
    "a day in doubt on another table": (SOURCE + [unread("window", expected_start="2025-07-01", expected_end="2025-08-01"), TRIED], set()),
    "a day in doubt on another table, and the day moves the figure": (SOURCE + [unread("window", expected_start="2025-07-01", expected_end="2025-08-01"), (TRIED[0], {**TRIED[1], "outcome": "supports"}, 0.9)], {"compound_cause"}),
    "a third figure from the check, and the cause shown by the certified route": (WINDOW + [THIRD, FIXED], {"check_conflict"}),      # the cause is clear, the figure a reply would state is not
    "a third figure from the check, and the certified route shows another cause": (WINDOW + [THIRD, (FIXED[0], {**FIXED[1], "clause": "filter"}, 0.9)], {"check_conflict"}),
    "a third figure from the check, and two changes that would each do": (WINDOW + [THIRD] + [(FIXED[0], {**FIXED[1], "clause": c, "alternatives": 2}, 0.9) for c in ("window", "filter")], {"check_conflict"}),
    "the check out by a thousand, and the certified route is not": ([off(80.0, 100_000.0), *WINDOW[1:], THIRD, (FIXED[0], {**FIXED[1], "target": 100.0}, 0.9)], {"check_conflict", "ambiguous_number"}),
    "both out by a thousand": ([off(80.0, 100_000.0), *WINDOW[1:], (FIXED[0], {**FIXED[1], "target": 100_000.0}, 0.9)], {"ambiguous_number"}),
    "a policy that may hide rows, and our own query gives the same answer": (WINDOW + [HIDES, ("gap_part", {"part": "unexplained", "share": 0.0, "value": 0.01}, 0.9)], set()),
    "a policy that may hide rows, and our own query is a little off": (WINDOW + [HIDES, ("gap_part", {"part": "unexplained", "share": 0.01, "value": 0.2}, 0.9)], {"visibility_scoped"}),
    "a policy that does hide rows, whatever else fits": (WINDOW + [(HIDES[0], {**HIDES[1], "affects_measure": "yes"}, 0.9), ("gap_part", {"part": "unexplained", "share": 0.0, "value": 0.0}, 0.9)], {"visibility_scoped"}),
    "what is left over": ([WRONG, cause("wrong_metric_definition", "ontology_lookup", 0.75)], {"cause_by_elimination"}),
    "a question with two readings, not compared": ([WRONG, cause("should_have_asked", "ambiguity")], {"cause_by_elimination"}),
    "a question with two readings, and the figure of the other one": ([WRONG, cause("should_have_asked", "ambiguity"), MATCH], set()),
    "a figure that matches another period": ([WRONG, cause("wrong_time_window", "window_match")], {"cause_by_coincidence"}),
    "the same match, and the statement shows that period": (WINDOW[:-1] + [cause("wrong_time_window", "window_match")], set()),
    "a match, and one change that puts it right": ([WRONG, cause("wrong_time_window", "window_match"), ("minimal_repair", {"clause": "window", "matches": True, "alternatives": 1}, 0.9)], set()),
    "a match, and two changes that each put it right": ([WRONG, cause("wrong_time_window", "window_match")] + [("minimal_repair", {"clause": c, "matches": True, "alternatives": 2}, 0.9) for c in ("window", "filter")],
                                                        {"cause_by_coincidence"}),
    "a match, and a repair that is one of two": ([WRONG, cause("wrong_time_window", "window_match"), ("minimal_repair", {"clause": "window", "matches": True, "alternatives": 2}, 0.9)], {"cause_by_coincidence"}),
    "a match, and two repairs that did not count each other": ([WRONG, cause("wrong_time_window", "window_match")] + [("minimal_repair", {"clause": c, "matches": True}, 0.9) for c in ("window", "filter")],
                                                                {"cause_by_coincidence"}),
    "said to be a coincidence by the Diagnoser": ([WRONG, cause("wrong_source", "access_removed", basis="coincidence")], {"cause_by_coincidence"}),
    "a wrong figure from a statement that follows the route": ([WRONG, diff(), TABLE, cause("wrong_metric_definition", "metric_match")], {"cause_by_coincidence", "check_conflict"}),
    "a right figure by another route": ([RIGHT, ("source_healthy", {}, 0.85), diff("source"), part("source")], {"check_conflict"}),
    "two checks that disagree": ([RIGHT, ("check_conflict", {"between": "second_route"}, 0.9)], {"check_conflict"}),
    "the check does not add up": (WINDOW + [("does_not_reconcile", {"side": "verified"}, 0.9)], {"check_conflict"}),
    "the answer does not add up": (WINDOW + [("does_not_reconcile", {"side": "answer"}, 0.9)], set()),
    "no telling which figure is the answer": ([("answer_unverifiable", {"reason": "ambiguous_number"}, 0.9), SPLIT], {"ambiguous_number", "unverified_split"}),
    "no route to check it by": ([("answer_unverifiable", {"reason": "no_route"}, 0.9)], set()),
    "a figure a million times too small": ([("answer_incorrect", {"answer_value": 13.4, "verified_value": 13_402_000.0}, 0.9), *WINDOW[1:]], {"ambiguous_number"}),
    "a missing million on another table": ([("answer_incorrect", {"answer_value": 13.4, "verified_value": 9_100_000.0}, 0.9), *SOURCE[1:]], {"ambiguous_number"}),
    "an average where a sum was asked for": ([("answer_incorrect", {"answer_value": 90.0, "verified_value": 900_000.0}, 0.9), diff("aggregate"), TABLE, part("aggregate", expected="sum", found="avg"),
                                              cause("wrong_aggregation", "access_removed")], set()),
    "a hundred times too small, exactly": ([off(1.0, 100.0), *WINDOW[1:]], {"ambiguous_number"}),
    "a hundred times too large, as it was rounded": ([off(10_000.0, 99.6), *WINDOW[1:]], {"ambiguous_number"}),
    "ninety times too small": ([off(1.0, 90.0), *WINDOW[1:]], set()),
    "nothing, where there was something": ([off(0.0, 100.0), *WINDOW[1:]], set()),
    "figures no ratio can be taken of": ([off(1e300, 1e-30), *WINDOW[1:]], {"ambiguous_number"}),
    "a figure ten times too small": ([("answer_incorrect", {"answer_value": 10.0, "verified_value": 100.0}, 0.9), *WINDOW[1:]], set()),
    "a wrong unit": ([RIGHT, ("source_healthy", {}, 0.85), ("unit_or_scale_mismatch", {"factor": 1000, "stated": "missing"}, 0.9)], {"ambiguous_number"}),
    "a bad table that moved the figure": ([RIGHT, sick("yes")], set()),
    "the same, and nobody wrote the metric down": ([RIGHT, *UNDEFINED[1:], sick("yes")], {"compound_cause"}),      # the checker may have taken the same wrong one
    "a bad table nobody tied to the figure": ([RIGHT, sick()], {"source_material_unknown"}),
    "a table that changed and did not matter": ([RIGHT, sick("no")], {"source_material_unknown"}),
    "a bad table the statement never read, and the data is blamed": ([RIGHT, diff(), sick(asset="main.hr.staff")], {"source_material_unknown"}),
    "a bad table that moved the figure, and one the statement never read": ([RIGHT, diff(), sick("yes"), sick(asset="main.hr.staff")], set()),
    "beside a proven cause, a bad table that did not matter": (WINDOW + [sick("no")], set()),
    "beside a proven cause, a bad table the statement never read": (WINDOW + [sick(asset="main.hr.staff")], set()),
    "beside a proven cause, a bad table above the one it read": (WINDOW + [sick("unknown", asset="main.hr.staff", depth=2)], {"source_material_unknown"}),
    "a policy that may hide rows": (WINDOW + [("visibility_scoped", {"asset": T, "affects_measure": "unknown"}, 0.9)], {"visibility_scoped"}),
    "a policy on another column": (WINDOW + [("visibility_scoped", {"asset": T, "affects_measure": "no"}, 0.9)], set()),
    "policies nobody could read": (WINDOW + [("visibility_unknown", {"assets": [T]}, 0.9)], set()),
    "an answer that comes and goes": (WINDOW + [("intermittent", {"passes": 1, "runs": 3}, 0.9)], {"intermittent"}),
    "rows left out": ([WRONG, diff("partial_rows"), TABLE, part("rows"), cause("wrong_metric_definition", "ontology_lookup", 0.75)], {"unmodelled_evidence", "cause_by_elimination"}),
    "no one change puts it right": (WINDOW + [("no_single_repair", {"tried": 6}, 0.9)], {"unmodelled_evidence"}),
    "a twentieth of the gap nobody can explain": (WINDOW + [("gap_part", {"part": "unexplained", "share": 0.05}, 0.9)], {"unmodelled_evidence"}),
    "next to nothing nobody can explain": (WINDOW + [("gap_part", {"part": "unexplained", "share": 0.049}, 0.9)], set()),
    "another table, and with the certified one the figure is right": (SOURCE + [("gap_part", {"part": "unexplained", "share": 1.0}, 0.9), ("minimal_repair", {"clause": "source", "matches": True, "alternatives": 1}, 0.9)], set()),
    "the wrong agent, and with its table changed for the certified one the figure is right": ([WRONG, diff("agent"), part("agent", expected="agent:a", found="agent:b"), part("source", expected=T, found=RAW), cause("wrong_agent", asset="agent:b"),
                                                                                           ("gap_part", {"part": "unexplained", "share": 1.0}, 0.9), ("minimal_repair", {"clause": "source", "matches": True, "alternatives": 1}, 0.9)], set()),
    "another table, and nobody could try the certified one": (SOURCE + [("gap_part", {"part": "unexplained", "share": 1.0}, 0.9)], {"unmodelled_evidence"}),
    "one of two changes would do, and a part unexplained": (SOURCE + [("gap_part", {"part": "unexplained", "share": 1.0}, 0.9), ("minimal_repair", {"clause": "source", "matches": True, "alternatives": 2}, 0.9)], {"unmodelled_evidence"}),
    "a named cause, and something seen that has no name": (WINDOW + [("no_context_cause", {"observation": "rows"}, 0.7)], {"unmodelled_evidence"}),
    "a named cause, and a part of the SQL nobody could read": (WINDOW + [("no_context_cause", {"observation": "unclear_sql"}, 0.7)], {"compound_cause"}),
    "a named cause, and nothing else seen": (WINDOW + [("no_context_cause", {"observation": "none"}, 0.7)], set()),
    "part of the gap nobody can explain": (WINDOW + [("gap_part", {"part": "unexplained", "share": 0.4}, 0.9)], {"unmodelled_evidence"}),
    "the figure of another certified definition": (WINDOW[:1] + [cause("wrong_metric_definition", "access_removed")] + OTHER, {"compound_cause", "answer_matches_other_definition"}),
    "two definitions, another measure, nothing compared": ([WRONG, diff("measure"), TABLE, part("measure", expected="net", found="gross"), cause("wrong_metric_definition"), ("dual_definition", {"definitions": 2}, 0.9)],
                                                           {"answer_matches_other_definition"}),
    "the Sceptic broke it": (WINDOW + [("sceptic_test", {"outcome": "broke", "test": "clause_repair"}, 0.9)], {"sceptic_broke_it"}),
    "the Sceptic could not": (WINDOW + [("sceptic_test", {"outcome": "survived", "test": "clause_repair"}, 0.9)], set()),
    "teams that disagree over a right answer": ([RIGHT, SPLIT], set()),
    "teams that disagree over an answer nobody checked": ([SPLIT], {"unverified_split"}),
    "a split read from four thumbs": ([RIGHT, ("rating_split", {"follows_team_lines": True, "ratings": 4}, 0.85)], {"unverified_split"}),
    "a split read from five": ([RIGHT, ("rating_split", {"follows_team_lines": True, "ratings": 5}, 0.85)], {"unverified_split"}),
    "a split read from six": ([RIGHT, ("rating_split", {"follows_team_lines": True, "ratings": 6}, 0.85)], set()),
    "two definitions, and nothing to check the answer by": ([("answer_unverifiable", {"reason": "no_number"}, 0.9), DUAL], {"cause_by_elimination"}),
    "two definitions, and a right answer": ([RIGHT, ("source_healthy", {}, 0.85), DUAL], {"cause_by_elimination"}),
    "two definitions, and teams that disagree over a right answer": ([RIGHT, DUAL, SPLIT], set()),
    "two definitions, teams that disagree, and no check": ([DUAL, SPLIT], {"unverified_split"}),
    "four thumbs apart, and the figure of the other definition": ([DUAL, ("rating_split", {"follows_team_lines": True, "ratings": 4}, 0.85), *OTHER], set()),
    "two definitions, and the figure of the other one": ([("answer_unverifiable", {"reason": "route_failed"}, 0.9), DUAL, *OTHER], set()),
    "a split that chance explains": ([RIGHT, ("rating_split", {"follows_team_lines": True, "ratings": 30, "strength": "unclear"}, 0.85)], {"unverified_split"}),
}


@pytest.mark.parametrize("name", list(BOARDS))
def test_a_person_is_asked_for_these_reasons_and_no_others(name):
    board, want = BOARDS[name]
    assert look(*board)[1] == want
    assert look(*reversed(board))[1] == want, "the order of the findings"


def test_any_board_at_all_is_looked_at_in_any_order_and_says_the_same():
    """Boards nobody thought of, under both rule sets: what other boards hold, mixed. A scale that is wrong beside a wrong figure and no cause, for one."""
    rng, pool = random.Random(7), list({str(c): c for board, _ in BOARDS.values() for c in [*board, ("unit_or_scale_mismatch", {"stated": "wrong"}, 0.9)]}.values())
    second = engine.load_rules(Path(engine.__file__).with_name("challenger.yaml"))
    for n in range(30_000 if DEEP else 1500):
        mixed = rng.sample(pool, rng.randint(1, 6))
        if len({c for c, _, _ in mixed if c not in ("context_cause", "sql_part", "source_unhealthy", "definition_match", "experiment")}) != sum(c not in ("context_cause", "sql_part", "source_unhealthy", "definition_match", "experiment") for c, _, _ in mixed):
            continue            # two answers to one question: the later one stands, and that is meant
        for rules in (None, second):
            v, why = look(*mixed, rules=rules, approved=SUB_CAUSES)
            again, same = look(*rng.sample(mixed, len(mixed)), rules=rules, approved=SUB_CAUSES)
            assert why <= set(HOLD_REASONS) and (again["verdict"], again["sub_cause"], again["confidence"], same) == (v["verdict"], v["sub_cause"], v["confidence"], why), mixed


@pytest.mark.parametrize("first,then", [("wrong_source", "wrong_filter"), ("wrong_time_window", "lost_context"), ("wrong_metric_definition", "wrong_aggregation")])
def test_of_two_causes_equally_sure_the_same_one_leads_whoever_posted_last(first, then):
    for a, b in ((cause(first), cause(then)), (cause(then), cause(first))):
        v, _ = look(WRONG, a, b)
        assert v["sub_cause"] == first and [c["cause"] for c in v["contributing"]] == ["ai_wrong:" + then]
        assert reasoning.observe([{"agent": "diagnoser", "claim": c, "value": {**x, "derived_from": "none"}, "confidence": k} for c, x, k in (a, b)])["cause"] == "cause:" + first
    shown, guessed = cause(then, basis="experiment"), cause(first, "metric_match", basis="coincidence")
    assert {look(WRONG, *pair)[0]["sub_cause"] for pair in ((shown, guessed), (guessed, shown))} == {then}, "what was shown, before what was guessed"


def test_these_boards_raise_every_reason_the_evidence_can_give():
    """The other six of the closed list come from the run itself: suspended or crashed agents, contradictions, belief."""
    raised = set().union(*[want for _, want in BOARDS.values()])
    assert raised == set(HOLD_REASONS[6:])


def test_a_follow_up_is_held_until_somebody_has_read_the_earlier_turns():
    assert look(*WINDOW, turns_used=2)[1] == {"unmodelled_evidence"} and look(*WINDOW, turns_used=1)[1] == set()
    assert look(*WINDOW, ("resolved_request", {"turns_used": 2}, 0.9), turns_used=2)[1] == set()
    changed = ("resolved_request", {"turns_used": 2, "changed": True}, 0.9)
    assert look(*WINDOW, changed, turns_used=2)[1] == {"unmodelled_evidence"}, "the period may have come from the conversation, and nobody says that it did or did not"
    assert look(*WINDOW, changed, turns_used=2, turn={"question": "And for the west? I need it in March"})[1] == {"unmodelled_evidence"}, "a word of time alone settles nothing"
    assert look(*WINDOW, changed, turns_used=2, own_period=True)[1] == set(), "this turn is known to have named the period itself, so it was not lost on the way"
    assert look(*SOURCE, changed, turns_used=2)[1] == set(), "a table is not something the conversation sets"
    v, why = look(*WINDOW, ("context_lost", {"slot": "window"}, 0.9), turns_used=2)
    assert why == {"compound_cause"} and [c["cause"] for c in v["contributing"]] == ["ai_wrong:lost_context"], "the period is missing because it was dropped"


def test_a_second_reading_of_the_answer_that_finds_another_figure_is_held():
    turn = {"answer": "Net revenue was 80 last month."}
    assert look(*WINDOW, turn=turn, metric="net_revenue")[1] == set()
    assert look(*WINDOW, turn={"answer": "Net revenue was 95 last month."}, metric="net_revenue")[1] == {"ambiguous_number"}


def test_the_reading_of_a_verifier_that_knew_the_question_is_not_done_again():
    """Two figures in the answer: today's Verifier takes one without knowing the metric. One that did know it says how many routes agree."""
    turn = {"answer": "Across 12 branches and 340 accounts, active accounts for silver was 80."}
    assert look(*WINDOW, turn=turn, metric="active_accounts")[1] == {"ambiguous_number"}
    assert look(TWICE, *WINDOW[1:], turn=turn, metric="active_accounts")[1] == set()
    assert look(*WINDOW, turn={"answer": "| Measure | Value |\n|---|---|\n| Net revenue | 80 |"}, metric="net_revenue")[1] == set(), "one figure, and it is the checked one"


def test_an_approved_cause_may_stand_beside_another():
    board = WINDOW + [part("filter", expected="region")]
    assert look(*board, approved=engine.SUB_CAUSES)[1] == set() and PROPOSED_SUB_CAUSES


def test_every_cause_the_statement_shows_stands_beside_the_verdict_and_one_mistake_is_named_once():
    named = lambda *b: [c["cause"] for c in look(*b)[0]["contributing"]]  # noqa: E731
    assert named(*SOURCE, part("window"), part("join")) == ["ai_wrong:wrong_time_window", "ai_wrong:wrong_join_grain"]
    agent = [WRONG, diff("agent"), part("source", expected=T, found=RAW), part("agent", expected="agent:a", found="agent:b"), cause("wrong_agent", asset="agent:b")]
    assert named(*agent) == [], "the wrong agent brings its own table"
    count = [WRONG, diff("measure"), part("measure", expected="customer_id", found="all_rows"), part("aggregate", expected="count_distinct", found="count"), cause("wrong_metric_definition")]
    assert named(*count) == ["ai_wrong:wrong_aggregation"]
    v, _ = look(*WINDOW, sick("yes"), sick("yes", asset=RAW), sick("no", asset="main.hr.staff"))
    assert [(c["cause"], c["asset"]) for c in v["contributing"]] == [("data_wrong", T), ("data_wrong", RAW)] and v["basis"] == "experiment"
    assert named(RIGHT, sick("yes"), diff("window"), part("window")) == [], "a right figure has no cause in its statement"
    assert named(*WINDOW[:1], diff("unclear", "partial"), part("window"), cause("wrong_source", "access_removed")) == [], "a statement read in part accuses nobody"
    assert named(WRONG, diff("agent", "partial"), part("agent", expected="agent:a", found="agent:b"), cause("wrong_time_window", "access_removed")) == ["ai_wrong:wrong_agent"], "but which agent answered is known"
    assert named(DUAL, diff("measure"), part("measure", expected="net", found="gross"), part("aggregate", expected="sum", found="avg"), part("window")) == ["ai_wrong:wrong_time_window"], "by its own definition the measure is right"


def test_each_wrong_table_is_a_cause_of_its_own_and_one_table_under_two_names_is_one():
    v, _ = look(WRONG, cause("wrong_source", "access_removed", asset=RAW), cause("wrong_source", "access_removed", 0.8, asset="main.x.z"))
    assert [(c["cause"], c["asset"]) for c in v["contributing"]] == [("ai_wrong:wrong_source", "main.x.z")]
    short = [WRONG, diff("source", tables=[RAW]), part("source", expected=T, found="orders_raw"), cause("wrong_source", asset=RAW)]
    assert look(*short)[0]["contributing"] == [] and look(*short[:3], cause("wrong_source", asset="main.sales.other_orders_raw"))[0]["contributing"], "a name that only ends alike is another table"
    assert look(*short[:3], cause("wrong_source", asset=None))[0]["contributing"] == [], "which table is not known: no second one is made up"
    assert look(WRONG, cause("wrong_time_window", asset=T), cause("wrong_time_window", asset=RAW))[0]["contributing"] == [], "one period, whatever table it stands on"


def test_unclear_sql_is_not_a_difference_found():
    board = [WRONG, cause("wrong_source", "access_removed", 0.8)]
    alone, unclear, found = (look(*board, *more)[0] for more in ([], [diff("unclear")], [diff("window")]))
    assert unclear["confidence"] == alone["confidence"] < found["confidence"] and "sql_diff" not in unclear["support"]["for"]


# ---- through FRIDAY and the verdict ---------------------------------------------------------------------
class Says:
    """A stand-in for one agent that posts what it is told to."""
    built = True

    def __init__(self, real, *claims):
        self.real, self.claims = real, claims

    def __getattr__(self, name):
        return getattr(self.real, name)

    def execute(self, ctx):
        from board.findings import Finding
        rows = self.real.rows(ctx, [Finding(self.real.name, c, v, [], k) for c, v, k in self.claims])
        ctx.store.delete("findings", {"case_id": ctx.case["case_id"], "agent": self.real.name})
        ctx.store.insert("findings", rows)
        return rows


def _run(make_world, monkeypatch, agent, *claims):
    w = make_world(reruns=True)
    monkeypatch.setitem(friday.ROSTER, agent, Says(friday.ROSTER[agent], *claims))
    case = w.case_for("D1")
    state = pipeline.advance(w.store, w.base, w.platform, case["case_id"])
    return w, case["case_id"], state


def test_a_held_verdict_waits_for_a_person_and_says_why(make_world, monkeypatch):
    w, cid, state = _run(make_world, monkeypatch, "lineage", ("source_unhealthy", {"asset": "main.x.y", "check": "freshness", "material": "unknown", "depth": 1}, 0.9))
    v = w.verdict(cid)
    assert state == "review" and v["verdict"] == "ai_wrong" and v["skipped_review"] is False and "source_material_unknown" in v["review_reasons"]
    hold = w.store.select("messages", {"case_id": cid, "kind": "handoff"})[-1]["payload"]
    assert "source_material_unknown" in hold["hold"] and hold["next"] == "a person reviews"


@pytest.mark.parametrize("outcome", ["broke", "survived"])
def test_what_the_sceptic_breaks_is_not_ruled_out_by_anything_else(make_world, monkeypatch, outcome):
    told, real = [], friday._challenge
    monkeypatch.setattr(friday, "_challenge", lambda *a: told.append(a[-1]) or real(*a))
    w, cid, state = _run(make_world, monkeypatch, "sceptic", ("sceptic_test", {"against": "wrong_source", "test": "second_route", "outcome": outcome}, 0.9))
    assert told == [outcome == "broke"], "FRIDAY argues with what the Sceptic found at hand"
    belief = reasoning.Belief()
    belief.p = reasoning._normal({h: {"ai_wrong:wrong_source": 0.8, "ai_wrong:wrong_agent": 0.1}.get(h, 0.001) for h in reasoning.HYPOTHESES})
    belief.seen = {"forensic": "source"}
    real(w.store, "case_x", belief, [], outcome == "broke")
    said = [m["payload"]["outcome"] for m in w.store.select("messages", {"case_id": "case_x", "kind": "rebuttal"})]
    assert said and set(said) == ({"stands"} if outcome == "broke" else {"refuted"})
    assert (state == "review" and "sceptic_broke_it" in w.verdict(cid)["review_reasons"]) == (outcome == "broke")


def test_a_cause_that_does_not_say_how_it_was_established_is_held_and_crashes_nothing():
    v = {**look(*WINDOW)[0], "contributing": [{"cause": "ai_wrong:wrong_source"}]}
    board = [{"agent": "x", "claim": c, "value": value, "confidence": k} for c, value, k in WINDOW]
    assert holds.reasons(board, v) == ["compound_cause"]
    v["contributing"] = [{"cause": "ai_wrong:wrong_source", "basis": "experiment"}]
    assert holds.reasons(board, v) == []


def _worked(monkeypatch, scenario=None, says=None, rows=None, prepare=None, reruns=False):
    """One invented complaint through intake, FRIDAY and the verdict. `says` replaces agents by stand-ins: {name: [claims]}."""
    for name, claims in (says or {}).items():
        monkeypatch.setitem(friday.ROSTER, name, Says(friday.ROSTER[name], *claims))
    r = harness.run(Scenario.from_json({"faults": [["window", "previous"]], **(scenario or {})}), reruns, change=rows, prepare=prepare)
    return r.said, set(r.reasons)


STATED = {"verifier": [WRONG], "context_keeper": [], "lineage": [("source_healthy", {}, 0.85)]}


def test_friday_tells_the_holds_how_much_conversation_came_before(monkeypatch):
    for conversation, want in (("single", False), ("follow_up", True)):
        said, why = _worked(monkeypatch, {"conversation": conversation, "segment": "region"}, {"context_keeper": []})
        assert said.primary == "ai_wrong/wrong_time_window" and ("unmodelled_evidence" in why) == want, conversation


def test_friday_tells_the_holds_what_was_asked_for_and_what_was_said(monkeypatch):
    def answers(text):
        def rows(d):
            next(t for t in d["traces"] if t["trace_id"] == "t1")["response"]["answer"] = text
        return rows
    asked = Scenario.from_json({"faults": [["window", "previous"]]})
    name = ScenarioPlatform(harness.base(), None, asked).c.token["net_amount"].replace("_", " ")
    assert "ambiguous_number" not in _worked(monkeypatch, says=STATED, rows=answers(f"Gross churn was 95 and {name} was 80."))[1], "the metric's name tells which figure it is"
    assert "ambiguous_number" in _worked(monkeypatch, says=STATED, rows=answers(f"Gross churn was 80 and {name} was 95."))[1]


def test_friday_tells_the_holds_which_causes_an_admin_approved(monkeypatch):
    two = {"faults": [["filter", "extra_region"], ["window", "previous"]]}
    approve = lambda st, p: set_setting(st, "rules.sub_causes", ["wrong_filter"], "admin@example.invalid")  # noqa: E731
    said, why = _worked(monkeypatch, two)
    assert "compound_cause" in why and {c for c, _ in said.contributing} == {"ai_wrong/wrong_filter"}
    assert "compound_cause" not in _worked(monkeypatch, two, prepare=approve)[1]


def test_a_ruling_on_definitions_says_nothing_about_a_wrong_period(monkeypatch):
    from rules import precedents
    ruling = [{"precedent_id": "p1", "binding": True, "state": "active", "verdict": "org_disagrees", "sub_cause": None, "decided_at": "2020-01-01T00:00:00Z"}]
    monkeypatch.setattr(precedents, "for_case", lambda store, case: ruling)
    said, why = _worked(monkeypatch)
    assert said.verdict == "ai_wrong" and said.sub_cause == "wrong_time_window"


def test_an_answer_on_the_other_definition_may_be_the_wrong_column_or_a_team_that_means_it():
    """The second policy lets the figure of the other definition decide. With the asked one checked and another column proven, only people who rate apart show a disagreement."""
    board = [WRONG, diff("measure"), TABLE, part("measure", expected="net", found="gross"), DUAL, *OTHER]
    v2 = V2
    v, why = look(*board, rules=v2)
    assert v["verdict"] == "org_disagrees" and why == {"answer_matches_other_definition"}
    assert look(*board, SPLIT, rules=v2)[1] == set()
    unchecked = [("answer_unverifiable", {"reason": "route_failed"}, 0.9), *board[1:]]
    assert "answer_matches_other_definition" not in look(*unchecked, rules=v2)[1], "nobody showed the figure to be wrong"
    assert "answer_matches_other_definition" not in look(WRONG, diff("none"), TABLE, DUAL, *OTHER, rules=v2)[1], "no other column in the statement"


GROSS = [WRONG, diff("measure"), TABLE, part("measure", expected="net", found="gross"), DUAL, *[(c, {**v, "value": 80.0 if v["matches"] else 100.0}, k) for c, v, k in OTHER]]


@pytest.mark.parametrize("more, settled", [
    ([], False),                                                                            # a column taken by mistake looks the same to the digit
    ([("rating_split", {"follows_team_lines": False, "ratings": 6, "strength": "unclear"}, 0.5)], False),
    ([SPLIT], True),
    ([SPLIT, sick("yes")], False),                                                          # the figure of each definition comes from a table that is itself wrong
], ids=["one person", "too few ratings to tell", "teams apart", "a broken table"])
def test_the_other_definitions_very_figure_is_a_disagreement_only_where_teams_rate_apart(more, settled):
    v, why = look(*GROSS, *more, rules=V2, approved=SUB_CAUSES)
    assert (v["verdict"] == "org_disagrees" and not why) == settled


SAME = [diff(), TABLE, part("measure", "same", "net", "net"), part("filter", "same", "region", "region")]


@pytest.mark.parametrize("text, board, settled", [
    ("Net sales were 4,812.", SAME, True),
    ("In thousands of dollars:\n\n| Net sales |\n|---|\n| 4,812 |", SAME, False),          # it may have said so, out of our reach
    ("Net sales were 4,812.", [diff("window"), TABLE, part("window")], False),
    ("Net sales were 4,812.", [*SAME, unread("window", expected_start="2025-07-01")], False),
    ("Net sales were 4,812.", [diff("none", "partial"), *SAME[1:]], False),
    ("Net sales for the West in March 2025 were $4,812, up 3% on the month before. This comes from main.sales.orders.", SAME, True),
    ("Across 12 branches, net sales were 4,812.", SAME, True),
    *[(f"Net sales were {x}.", SAME, False) for x in ("4,812 (in 1000s)", "$4,812 grand", "$4,812 zorkmids", "4,812 milliers de dollars", "USDm 4,812", "4,812 (x 10³)", "4,812 in units of 1,000 dollars", "4,812 ktusd")],
    *[(f"Net sales were 4,812. {x}", SAME, False) for x in ("All amounts are in zorks.", "Unit: 1,000 USD.", "Figures were divided by 1,000.", "(kilo)", "Everything here is in kilodollars.")],
])
def test_a_figure_without_its_thousands_is_settled_where_the_statement_gives_the_right_one(text, board, settled):
    """And where no word of the answer could be a scale that nobody here knows. Whether a unit is called wrong or missing makes no difference."""
    for stated in ("missing", "wrong"):
        v, why = look(("unit_or_scale_mismatch", {"factor": 1000, "stated": stated}, 0.9), *board, rules=V2, approved=SUB_CAUSES, turn={"answer": text}, metric="net sales", segment="West")
        assert (v["sub_cause"] == "presentation_error" and not why) == settled
        assert settled or why or v["verdict"] == "unresolved"


def test_a_currency_that_only_the_checker_gives_the_figure_accuses_nobody_alone():
    for stated in ("wrong", "missing"):
        _, why = look(("unit_or_scale_mismatch", {"factor": 1.0, "unit": "usd", "stated": stated}, 0.9), *SAME, rules=V2, approved=SUB_CAUSES, turn={"answer": "Net sales were €4,812."}, metric="net sales")
        assert "ambiguous_number" in why


def test_the_belief_asks_for_a_person_over_another_cause_it_holds_likely_or_an_open_alternative():
    cfg = harness.base()
    sure = reasoning.Belief().update({"verifier": "incorrect", "forensic": "source"})
    leader, (second, _) = sure.ranked()[0][0], sure.ranked()[1]
    verdict, sub = reasoning.verdict_of(leader)
    v = {"verdict": verdict, "sub_cause": sub}
    even = reasoning.Belief()
    even.p = {h: 0.0 for h in even.p} | {leader: 0.6, second: 0.4}
    assert friday._agrees(cfg, even, v) and friday._doubted(cfg, even, v, False), "an alternative at 40% that nothing rules out"
    alone = reasoning.Belief()
    alone.p = {h: 0.0 for h in alone.p} | {leader: 0.9, second: 0.1}
    assert not friday._doubted(cfg, alone, v, False) and friday._doubted(cfg, alone, {"verdict": "belief_wrong", "sub_cause": None}, False)
    alone.p = {h: 0.0 for h in alone.p} | {"ai_wrong:wrong_source": 0.9, "ai_wrong:wrong_time_window": 0.1}      # the wrong agent reads its own table: that is no other cause
    assert friday._agrees(cfg, alone, {"verdict": "ai_wrong", "sub_cause": "wrong_agent"}) and not friday._agrees(cfg, alone, {"verdict": "ai_wrong", "sub_cause": "wrong_time_window"})


def test_another_column_added_up_another_way_is_one_mistake_or_two_and_a_person_says_which():
    """Both parts are shown by the statement and both causes are approved: what is open is whether there are two of them."""
    pair = [WRONG, diff("measure"), TABLE, part("measure", expected="net", found="gross"), part("aggregate", expected="avg", found="sum"), cause("wrong_metric_definition"), cause("wrong_aggregation")]
    v, held = look(*pair, approved=SUB_CAUSES)
    assert {v["sub_cause"], *(c["cause"].split(":")[-1] for c in v["contributing"])} == {"wrong_metric_definition", "wrong_aggregation"} and "compound_cause" in held
    one, free = look(*pair[:-1], MATCH, approved=SUB_CAUSES)          # the answer is the other metric's own figure: one metric, taken whole
    assert (one["sub_cause"], one["contributing"]) == ("wrong_metric_definition", []) and "compound_cause" not in free
