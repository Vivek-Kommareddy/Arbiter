"""When FRIDAY asks for a person. Each reason has boards that must raise it and near neighbours that must not."""
import pytest

from agents.friday import agent as friday
from agents.friday import holds
from board.schema import HOLD_REASONS, PROPOSED_SUB_CAUSES
from core import pipeline, reasoning
from rules import engine

T, RAW = "main.sales.orders", "main.sales.orders_raw"
RIGHT = ("answer_correct", {"answer_value": 100.0, "verified_value": 100.0}, 0.9)
WRONG = ("answer_incorrect", {"answer_value": 80.0, "verified_value": 100.0}, 0.92)
TABLE = ("sql_part", {"part": "source", "outcome": "same", "expected": T, "found": T}, 0.88)


def diff(kind="none", quality="exact", tables=(T,)):
    return ("sql_diff", {"kind": kind, "quality": quality, "tables": list(tables)}, 0.88)


def part(name, outcome="different", expected=None, found=None, **more):
    return ("sql_part", {"part": name, "outcome": outcome, "relation": "other", **({"expected": expected} if expected else {}), **({"found": found} if found else {}), **more}, 0.88)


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
UNDEFINED = [WRONG, diff("unclear"), TABLE, part("measure", "cannot_tell", found="gross"), part("aggregate", "cannot_tell", found="sum")]
NO_PAGE = cause("missing_knowledge", "ontology_lookup", 0.75)
SPLIT = ("rating_split", {"follows_team_lines": True, "ratings": 8}, 0.85)
OTHER = [("definition_match", {"definition": "b", "matches": True, "is_default": False}, 0.9), ("definition_match", {"definition": "a", "matches": False, "is_default": True}, 0.9)]
MATCH = ("experiment", {"name": "metric_match", "outcome": "supports"}, 0.9)

# (what is on the board, the reasons a person is asked for)
BOARDS = {
    "one cause the statement shows": (WINDOW, set()),
    "another table, the same column": (SOURCE, set()),
    "another table and another column on it": (SOURCE[:3] + [part("measure", "cannot_tell", "amount", "fee"), SOURCE[-1]], {"compound_cause"}),
    "two differences, both approved causes": (WINDOW + [part("source", expected=T, found=RAW)], set()),
    "two differences, and a part the route does not describe": (WINDOW + [part("source", expected=T, found=RAW), part("aggregate", "cannot_tell", found="sum")], set()),
    "two differences, and a described part that could not be told": (WINDOW + [part("source", expected=T, found=RAW), part("filter", "cannot_tell", "region", "region")], {"compound_cause"}),
    "a difference no admin has approved a cause for": (WINDOW + [part("filter", expected="region")], {"compound_cause"}),
    "a second part that could not be told": (WINDOW + [part("filter", "cannot_tell", "region", "region")], {"compound_cause"}),
    "a part the route does not describe": (WINDOW + [part("aggregate", "cannot_tell", found="sum")], set()),
    "a measure nobody defined beside a wrong period": (WINDOW + [part("measure", "cannot_tell", found="gross")], {"compound_cause"}),
    "a statement read only in part": ([WRONG, diff("unclear", "partial"), part("window"), cause("wrong_agent", asset="agent:b")], {"compound_cause"}),
    "a wrong period on a bad table, both proven": (WINDOW + [sick("yes")], set()),
    "a bad table and a statement that departs": ([RIGHT, diff("window"), part("window"), sick("yes")], {"compound_cause", "check_conflict"}),
    "two parts of the gap": ([WRONG, cause("wrong_source", "access_removed")] + [("gap_part", {"part": p, "share": 0.5}, 0.9) for p in ("window", "source")], {"compound_cause"}),
    "one part of the gap": ([WRONG, cause("wrong_source", "access_removed"), ("gap_part", {"part": "source", "share": 1.0}, 0.9), ("gap_part", {"part": "window", "share": 0.01}, 0.9)], set()),
    "no page, and a statement clean wherever it can be compared": (UNDEFINED + [NO_PAGE], set()),
    "no page, and nothing read": ([WRONG, NO_PAGE], {"cause_by_elimination"}),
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
    "a figure ten times too small": ([("answer_incorrect", {"answer_value": 10.0, "verified_value": 100.0}, 0.9), *WINDOW[1:]], set()),
    "a wrong unit": ([RIGHT, ("source_healthy", {}, 0.85), ("unit_or_scale_mismatch", {"factor": 1000, "stated": "missing"}, 0.9)], {"ambiguous_number"}),
    "a bad table that moved the figure": ([RIGHT, sick("yes")], set()),
    "a bad table nobody tied to the figure": ([RIGHT, sick()], {"source_material_unknown"}),
    "a table that changed and did not matter": ([RIGHT, sick("no")], {"source_material_unknown"}),
    "beside a proven cause, a bad table that did not matter": (WINDOW + [sick("no")], set()),
    "beside a proven cause, a bad table the statement never read": (WINDOW + [sick(asset="main.hr.staff")], set()),
    "beside a proven cause, a bad table above the one it read": (WINDOW + [sick("unknown", asset="main.hr.staff", depth=2)], {"source_material_unknown"}),
    "a policy that may hide rows": (WINDOW + [("visibility_scoped", {"asset": T, "affects_measure": "unknown"}, 0.9)], {"visibility_scoped"}),
    "a policy on another column": (WINDOW + [("visibility_scoped", {"asset": T, "affects_measure": "no"}, 0.9)], set()),
    "policies nobody could read": (WINDOW + [("visibility_unknown", {"assets": [T]}, 0.9)], set()),
    "an answer that comes and goes": (WINDOW + [("intermittent", {"passes": 1, "runs": 3}, 0.9)], {"intermittent"}),
    "rows left out": ([WRONG, diff("partial_rows"), TABLE, part("rows"), cause("wrong_metric_definition", "ontology_lookup", 0.75)], {"unmodelled_evidence", "cause_by_elimination"}),
    "no one change puts it right": (WINDOW + [("no_single_repair", {"tried": 6}, 0.9)], {"unmodelled_evidence"}),
    "part of the gap nobody can explain": (WINDOW + [("gap_part", {"part": "unexplained", "share": 0.4}, 0.9)], {"unmodelled_evidence"}),
    "the figure of another certified definition": (WINDOW[:1] + [cause("wrong_metric_definition", "access_removed")] + OTHER, {"compound_cause", "answer_matches_other_definition"}),
    "two definitions, another measure, nothing compared": ([WRONG, diff("measure"), TABLE, part("measure", expected="net", found="gross"), cause("wrong_metric_definition"), ("dual_definition", {"definitions": 2}, 0.9)],
                                                           {"answer_matches_other_definition"}),
    "the Sceptic broke it": (WINDOW + [("sceptic_test", {"outcome": "broke", "test": "clause_repair"}, 0.9)], {"sceptic_broke_it"}),
    "the Sceptic could not": (WINDOW + [("sceptic_test", {"outcome": "survived", "test": "clause_repair"}, 0.9)], set()),
    "teams that disagree over a right answer": ([RIGHT, SPLIT], set()),
    "teams that disagree over an answer nobody checked": ([SPLIT], {"unverified_split"}),
    "a split read from four thumbs": ([RIGHT, ("rating_split", {"follows_team_lines": True, "ratings": 4}, 0.85)], {"unverified_split"}),
    "a split that chance explains": ([RIGHT, ("rating_split", {"follows_team_lines": True, "ratings": 30, "strength": "unclear"}, 0.85)], {"unverified_split"}),
}


@pytest.mark.parametrize("name", list(BOARDS))
def test_a_person_is_asked_for_these_reasons_and_no_others(name):
    board, want = BOARDS[name]
    assert look(*board)[1] == want
    assert look(*reversed(board))[1] == want, "the order of the findings"


def test_these_boards_raise_every_reason_the_evidence_can_give():
    """The other six of the closed list come from the run itself: suspended or crashed agents, contradictions, belief."""
    raised = set().union(*[want for _, want in BOARDS.values()])
    assert raised == set(HOLD_REASONS[6:])


def test_a_follow_up_is_held_until_somebody_has_read_the_earlier_turns():
    assert look(*WINDOW, turns_used=2)[1] == {"unmodelled_evidence"} and look(*WINDOW, turns_used=1)[1] == set()
    assert look(*WINDOW, ("resolved_request", {"turns_used": 2}, 0.9), turns_used=2)[1] == set()
    v, why = look(*WINDOW, ("context_lost", {"slot": "window"}, 0.9), turns_used=2)
    assert why == {"compound_cause"} and [c["cause"] for c in v["contributing"]] == ["ai_wrong:lost_context"], "the period is missing because it was dropped"


def test_a_second_reading_of_the_answer_that_finds_another_figure_is_held():
    turn = {"answer": "Net revenue was 80 last month."}
    assert look(*WINDOW, turn=turn, metric="net_revenue")[1] == set()
    assert look(*WINDOW, turn={"answer": "Net revenue was 95 last month."}, metric="net_revenue")[1] == {"ambiguous_number"}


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
    w, cid, state = _run(make_world, monkeypatch, "sceptic", ("sceptic_test", {"against": "wrong_source", "test": "second_route", "outcome": outcome}, 0.9))
    belief = reasoning.Belief()
    belief.p = reasoning._normal({h: {"ai_wrong:wrong_source": 0.8, "ai_wrong:wrong_agent": 0.1}.get(h, 0.001) for h in reasoning.HYPOTHESES})
    belief.seen = {"forensic": "source"}
    friday._challenge(w.store, "case_x", belief, [], outcome == "broke")
    said = [m["payload"]["outcome"] for m in w.store.select("messages", {"case_id": "case_x", "kind": "rebuttal"})]
    assert said and set(said) == ({"stands"} if outcome == "broke" else {"refuted"})
    assert (state == "review" and "sceptic_broke_it" in w.verdict(cid)["review_reasons"]) == (outcome == "broke")


def test_a_cause_that_does_not_say_how_it_was_established_is_held_and_crashes_nothing():
    v = {**look(*WINDOW)[0], "contributing": [{"cause": "ai_wrong:wrong_source"}]}
    board = [{"agent": "x", "claim": c, "value": value, "confidence": k} for c, value, k in WINDOW]
    assert holds.reasons(board, v) == ["compound_cause"]
    v["contributing"] = [{"cause": "ai_wrong:wrong_source", "basis": "experiment"}]
    assert holds.reasons(board, v) == []
