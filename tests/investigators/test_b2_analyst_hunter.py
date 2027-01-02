"""Analyst: a model proposes and never sees a value from the SQL, probes run over the new evidence, and nothing settled counts
twice. Hunter: what cannot be checked is not counted, and the cap holds. Invented data only."""
import pytest

from agents.analyst.agent import PROBES, Analyst
from agents.hunter.agent import Hunter
from agents.sceptic.agent import Sceptic
from core import llm
from core.platform import CertifiedRoute, Definition, Health, QuestionContext, Unavailable, Variant
from tests.investigators.test_b2_diagnoser import _again, approve
from tests.investigators.test_b2_figures import JULY, OWN, RIGHT, STATEMENTS, T, WHERE, ran, right, rows, scene, spec, total, values, wrong


def dives(found):
    return {(v["hypothesis"], v["probe"]): v["outcome"] for v in values(found, "deep_dive")}


@pytest.fixture()
def propose(monkeypatch):
    """A model that proposes what the test says, and shows the facts it was given."""
    given = {}

    def ask(store, cfg, platform, agent, case_id, purpose, prompt, facts, schema):
        given["facts"] = facts
        return {"hypotheses": [{"hypothesis": h, "probe": p, "rationale": "x"} for h, p in given["said"]]}, {"model": "invented-model", "cost": 0.02, "status": "ok"}
    monkeypatch.setattr(llm, "ask", ask)
    return given


NAMES = {"the month before": "wrong_time_window", "gross": "wrong_metric_definition", "refunds counted": "wrong_filter", "another region": "wrong_filter", "lines joined": "wrong_join_grain", "average": "wrong_aggregation"}


@pytest.mark.parametrize("name", NAMES)
def test_each_hypothesis_is_supported_by_its_own_fault_and_by_no_other(store, cfg, propose, name):
    sql, change = STATEMENTS[name]
    told = total(rows(), spec(**change))
    propose["said"] = [(f"ai_wrong:{h}", "recompute") for h in dict.fromkeys(NAMES.values())][:4]
    first = dives(ran(Analyst(), scene(store, cfg, sql, told, [wrong(told)])))
    _again(store)
    propose["said"] = [("ai_wrong:wrong_aggregation", "recompute"), ("ai_wrong:wrong_source", "recompute"), ("ai_wrong:presentation_error", "recompute"), ("belief_wrong", "recompute")]
    got = {**first, **dives(ran(Analyst(), scene(store, cfg, sql, told, [wrong(told)])))}
    assert {h for (h, _), o in got.items() if o == "supports"} == {f"ai_wrong:{NAMES[name]}"}


def test_the_model_sees_no_value_from_the_statement(store, cfg, propose):
    propose["said"] = []
    ran(Analyst(), scene(store, cfg, f"SELECT SUM(o.net) AS v FROM {T} AS o WHERE {WHERE} AND o.buyer = 'maria okonkwo'", 5.0, [wrong(5.0)]))
    assert "okonkwo" not in str(propose["facts"]) and "north" not in str(propose["facts"]["sql"]) and propose["facts"]["sql"]["tables"] == [T]


def test_what_others_settled_is_not_tested_again(store, cfg, propose):
    propose["said"] = [("ai_wrong:wrong_time_window", "compare_window"), ("ai_wrong:wrong_filter", "recompute"), ("data_wrong", "lineage_freshness")]
    board = [wrong(5.0), ("diagnoser", "experiment", {"name": "window_match", "outcome": "refutes"}, 0.9), ("repairer", "minimal_repair", {"clause": "filter", "matches": False}, 0.85),
             ("lineage", "source_unhealthy", {"asset": T, "check": "quality", "material": "yes"}, 0.85)]
    found = ran(Analyst(), scene(store, cfg, None, 5.0, board))
    assert not set(dives(found)) & set(propose["said"])


def test_a_cause_it_proposes_waits_for_a_person_and_says_what_it_rests_on(store, cfg, propose):
    sql, change = STATEMENTS["gross"]
    told = total(rows(), spec(**change))
    propose["said"] = [("ai_wrong:wrong_metric_definition", "recompute")]
    found = ran(Analyst(), scene(store, cfg, sql, told, [wrong(told)]))
    cause = [f for f in found if f.claim == "context_cause"]
    assert [(f.value["sub_cause"], f.value["basis"], f.value["experiment"]) for f in cause] == [("wrong_metric_definition", "experiment", "deep_dive")] and cause[0].confidence < 0.7
    for board in ([wrong(told), ("diagnoser", "no_context_cause", {"experiments": 1, "observation": "filter"}, 0.7)], [right(told)]):
        _again(store)
        assert not values(ran(Analyst(), scene(store, cfg, sql, told, board)), "context_cause")          # something was seen that only lacks a name; or nothing is wrong


TWO = QuestionContext("sales", ambiguous=True, has_definition_page=True, variants=[Variant("neighbor_metric", "What was gross sales last month for north?"), Variant("neighbor_metric", "What was net sales last month for north, refunds left out?")])
UNWRITTEN = QuestionContext("net_sales", has_definition_page=False, variants=TWO.variants[:1])
SILENT = ("verifier", "answer_unverifiable", {"reason": "no_route"}, 0.9)


def test_with_no_check_at_all_two_certified_queries_can_show_what_was_taken(store, cfg, propose):
    """The answer is gross sales to the digit. The question fitted two metrics, or nobody has written down the one it names."""
    propose["said"] = []
    sql, told = STATEMENTS["gross"][0], total(rows(), spec(measure="gross"))
    asked = lambda **change: [(v["sub_cause"], v["experiment"], v["basis"]) for v in values(ran(Analyst(), scene(store, cfg, sql, change.pop("told", told), change.pop("board", [SILENT]), **change)), "context_cause")]  # noqa: E731
    shown = lambda sub, basis="experiment": [(sub, "metric_match", basis)]  # noqa: E731
    both = {v.question: CertifiedRoute(T, m, "sum", JULY, {"status": "paid", "region": "north"}, "north", OWN, [], {T: ["order_id"]}, "metric_view", [], "sold_on") for v, m in zip(TWO.variants, ("gross", "net"))}
    for want, change in ((shown("should_have_asked"), {"context": TWO, "route": None}), (shown("missing_knowledge", "coincidence"), {"context": UNWRITTEN, "route": None}),      # two names nobody wrote down may mean one metric: then the answer is right
                         ([], {"context": UNWRITTEN, "route": None, "told": 1.1 * told}),                 # not that metric's figure
                         ([], {"context": UNWRITTEN}),                                                    # what was asked for has a certified route
                         ([], {"context": TWO, "route": None, "board": [right(told)]}),                   # it was checked, and is right
                         ([], {"context": QuestionContext("net_sales", has_definition_page=None, variants=TWO.variants[:1]), "route": None})):      # nobody could tell whether there is a page
        _again(store)
        assert asked(others=both, **change) == want, change
    _again(store)               # both metrics give one figure: there was nothing to ask
    assert asked(context=TWO, route=None, others={q: both[TWO.variants[0].question] for q in both}) == []


def test_a_cause_nobody_approved_is_not_named_and_a_match_is_a_coincidence(store, cfg, propose):
    sql, change = STATEMENTS["average"]
    told = total(rows(), spec(**change))
    propose["said"] = [("ai_wrong:wrong_aggregation", "recompute")]
    assert not values(ran(Analyst(), scene(store, cfg, sql, told, [wrong(told)])), "context_cause")
    approve(store, "wrong_aggregation")
    _again(store)
    assert values(ran(Analyst(), scene(store, cfg, sql, told, [wrong(told)])), "context_cause")[0]["sub_cause"] == "wrong_aggregation"
    _again(store)
    propose["said"] = [("ai_wrong:wrong_time_window", "compare_window")]
    found = ran(Analyst(), scene(store, cfg, None, 7.0, [wrong(7.0)], turn={"sql": None}, checker=lambda q: 7.0 if "June" in q else 1.0))
    assert values(found, "context_cause")[0]["basis"] == "coincidence"
    _again(store)
    assert dives(ran(Analyst(), scene(store, cfg, None, 7.0, [wrong(7.0)], checker=lambda q: 7.0))) == {("ai_wrong:wrong_time_window", "compare_window"): "refutes"}      # the period was read


def test_two_periods_that_both_match_support_neither(store, cfg, propose):
    propose["said"] = [("ai_wrong:wrong_time_window", "compare_window")]
    context = QuestionContext("net_sales", has_definition_page=True, variants=[Variant("time_window", f"What was net sales in {m} for north?") for m in ("June", "May", "April")])
    for matching, outcome in (("June",), "supports"), (("June", "May"), "inconclusive"), ((), "refutes"):
        _again(store)
        found = ran(Analyst(), scene(store, cfg, None, 7.0, [wrong(7.0)], turn={"sql": None}, context=context, checker=lambda q: 7.0 if any(m in q for m in matching) else 1.0))
        assert dives(found) == {("ai_wrong:wrong_time_window", "compare_window"): outcome} and bool(values(found, "context_cause")) is (outcome == "supports")


def test_another_certified_definition_is_not_a_wrong_one_whatever_it_equals(store, cfg, propose):
    """The answer is the gross figure, and gross is certified for this metric too: whichever probe looks, that is no fault of the assistant's."""
    sql, change = STATEMENTS["gross"]
    told = total(rows(), spec(**change))
    known = [Definition("net_sales", T, "net", "sum", "sales_team", True), Definition("net_sales", T, "gross", "sum", "finance_team", False)]
    for probe in PROBES["ai_wrong:wrong_metric_definition"]:
        _again(store)
        propose["said"] = [("ai_wrong:wrong_metric_definition", probe)]
        found = ran(Analyst(), scene(store, cfg, sql, told, [wrong(told)], known=known, checker=lambda q: told if "gross" in q else 1.0))
        assert dives(found) == {("ai_wrong:wrong_metric_definition", probe): "refutes"} and not values(found, "context_cause")
    _again(store)
    ctx = scene(store, cfg, sql, told, [wrong(told), ("analyst", "context_cause", {"sub_cause": "wrong_metric_definition", "asset": T}, 0.6)], known=known)
    assert values(ran(Sceptic(), ctx), "sceptic_test") == [{"against": "wrong_metric_definition", "test": "definition", "outcome": "broke"}]


def test_every_hypothesis_has_probes_and_an_outage_is_not_an_answer(store, cfg, propose):
    assert all(PROBES.values())
    propose["said"] = [("ai_wrong:wrong_filter", "recompute")]
    with pytest.raises(Unavailable):
        Analyst().run(scene(store, cfg, None, 5.0, [wrong(5.0)], away={"recompute"}))


def test_a_table_as_old_as_any_other_is_seen_through_its_health(store, cfg, propose):
    propose["said"] = [("data_wrong", "lineage_freshness")]
    assert dives(ran(Analyst(), scene(store, cfg, None, RIGHT, [right()], health={T: Health(True, False, 90.0)}))) == {("data_wrong", "lineage_freshness"): "supports"}


# ---- Hunter ------------------------------------------------------------------------------------------
@pytest.fixture()
def again(cfg):
    cfg.data["features"]["reruns"] = True
    return cfg


def context(n, kinds=("rewording", "time_window", "segment", "neighbor_metric")):
    return QuestionContext("net_sales", has_definition_page=True, variants=[Variant(k, f"{k} question number {j}") for j in range(n) for k in kinds])


def region(found):
    return values(found, "failure_region")[0]


def test_a_variant_nobody_can_check_is_not_counted_and_costs_no_rerun(store, again):
    ctx = scene(store, again, None, 7.0, [wrong(7.0, 100.0)], context=context(2), checker=lambda q: None if "segment" in q else 100.0)
    got = region(ran(Hunter(), ctx))
    assert (got["tested"], got["failed"]) == (6, 6) and len([a for a in ctx.platform.asked if a[0] == "ask"]) == 18


def test_a_question_back_is_right_when_any_of_several_causes_says_it_should_have_asked(store, again):
    from core.platform import Answer
    causes = [("diagnoser", "context_cause", {"sub_cause": s, "asset": T}, c) for s, c in (("should_have_asked", 0.85), ("wrong_time_window", 0.88))]
    ctx = scene(store, again, None, 7.0, [wrong(7.0, 100.0), *causes], context=context(1), checker=lambda q: 100.0)
    ctx.platform.ask = lambda *a, **k: Answer("Net or gross?", None, [], None, "ok", None, True, 0.05)
    assert region(ran(Hunter(), ctx))["failed"] == 0


def test_the_cap_holds_on_a_dear_platform(store, again):
    from core.platform import Verified
    ctx = scene(store, again, None, 7.0, [wrong(7.0, 100.0)], context=context(6))
    ctx.platform.verify = lambda *a: Verified(100.0, cost=1.0)
    assert 1 <= region(ran(Hunter(), ctx))["tested"] <= 2


def test_the_switch_is_looked_at_once_a_round_and_stops_the_next_one(store, again, monkeypatch):
    from core import controls
    looks, allowed = [], controls.reruns_allowed
    monkeypatch.setattr(controls, "reruns_allowed", lambda *a: looks.append(1) or allowed(*a))
    assert region(ran(Hunter(), scene(store, again, None, 7.0, [wrong(7.0, 100.0)], context=context(2), checker=lambda q: 100.0)))["rounds"] == len(looks) == 2
    _again(store)
    stop = lambda q: controls.set_stop(store, True, "somebody") or 100.0  # noqa: E731
    assert region(ran(Hunter(), scene(store, again, None, 7.0, [wrong(7.0, 100.0)], context=context(2), checker=stop)))["rounds"] == 1


def test_no_difference_of_identity_is_claimed_when_the_question_itself_fails_again(store, again):
    base = ("diagnoser", "experiment", {"name": "baseline", "outcome": "supports", "runs": 3, "passed": 0}, 0.9)
    for board, claimed in (([wrong(7.0, 100.0)], True), ([wrong(7.0, 100.0), base], False)):
        _again(store)
        found = ran(Hunter(), scene(store, again, None, 7.0, board, context=context(1), checker=lambda q: 100.0, genie=lambda lacks: True))
        assert bool(values(found, "identity_differs")) is claimed


def test_the_hunter_waits_for_reruns_and_for_something_wrong(store, cfg):
    assert values(ran(Hunter(), scene(store, cfg, None, 7.0, [wrong(7.0)])), "skipped") == [{"reason": "flag_off"}]
    _again(store)
    assert values(ran(Hunter(), scene(store, cfg, None, 7.0)), "skipped") == [{"reason": "not_applicable"}]
