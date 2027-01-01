"""Sceptic: takes the name of the leading explanation, not its evidence, and runs the cheapest test that could overturn it.
Invented data only."""
from datetime import timedelta

import pytest

from agents.sceptic.agent import CLAUSE, Sceptic
from core.platform import CertifiedRoute, QuestionContext, Unavailable, Variant
from tests.investigators.test_b2_figures import AT, JULY, OLD, OWN, RIGHT, STATEMENTS, T, ran, right, rows, scene, spec, total, values, wrong
from tests.investigators.test_b2_diagnoser import NO_PAGE, NOBODY, _again


def blames(sub, asset=T, confidence=0.88):
    return ("diagnoser", "context_cause", {"sub_cause": sub, "asset": asset, "experiment": "sql_forensics", "basis": "experiment", "derived_from": "sql_forensics"}, confidence)


UNWRITTEN = QuestionContext("net_sales", has_definition_page=False, variants=[Variant("neighbor_metric", "What was gross sales last month for north?")])


def verdicts(found):
    return [(v["against"], v["test"], v["outcome"]) for v in values(found, "sceptic_test")]


def test_a_cause_the_statement_does_not_show_is_broken_for_nothing(store, cfg):
    sql, change = STATEMENTS["gross"]
    told = total(rows(), spec(**change))
    ctx = scene(store, cfg, sql, told, [wrong(told), blames("wrong_time_window")])
    assert verdicts(ran(Sceptic(), ctx)) == [("wrong_time_window", "definition", "broke")] and not [a for a in ctx.platform.asked if a[0] == "recompute"]


def test_a_cause_that_moves_the_figure_survives_and_one_that_does_not_is_broken(store, cfg):
    sql, change = STATEMENTS["gross"]
    told = total(rows(), spec(**change))
    assert verdicts(ran(Sceptic(), scene(store, cfg, sql, told, [wrong(told), blames("wrong_metric_definition")]))) == [("wrong_metric_definition", "clause_repair", "survived")]
    _again(store)
    data = [{**r, "gross": r["net"]} for r in rows()]
    found = ran(Sceptic(), scene(store, cfg, sql, 5.0, [wrong(5.0), blames("wrong_metric_definition")], versions={T: [(AT.replace(month=1), "data_load", data)]}))
    assert verdicts(found) == [("wrong_metric_definition", "clause_repair", "broke")]


def test_what_the_repairer_settled_is_not_run_again(store, cfg):
    sql, change = STATEMENTS["gross"]
    told = total(rows(), spec(**change))
    settled = ("repairer", "minimal_repair", {"clause": "measure", "matches": True, "value": RIGHT, "target": RIGHT, "alternatives": 1}, 0.85)
    assert verdicts(ran(Sceptic(), scene(store, cfg, sql, told, [wrong(told), blames("wrong_metric_definition"), settled]))) == [("wrong_metric_definition", "second_route", "survived")]


def test_an_answer_the_certified_source_gives_back_was_not_wrong(store, cfg):
    found = ran(Sceptic(), scene(store, cfg, STATEMENTS["as certified"][0].replace(T, OLD), RIGHT, [wrong(RIGHT, RIGHT * 1.3), blames("wrong_source", OLD)]))
    assert verdicts(found) == [("wrong_source", "second_route", "broke")]


def test_two_meanings_with_one_figure_left_nothing_to_ask(store, cfg):
    context = QuestionContext("sales", ambiguous=True, variants=[Variant("neighbor_metric", "What was gross sales last month for north?"), Variant("neighbor_metric", "What was net sales last month for north?")])
    for data, outcome in ((rows(), "survived"), ([{**r, "gross": r["net"]} for r in rows()], "broke")):
        _again(store)
        told = total(data, spec(measure="gross"))
        ctx = scene(store, cfg, STATEMENTS["gross"][0], told, [wrong(told, 1.0), blames("should_have_asked", confidence=0.85)], context=context, versions={T: [(AT.replace(month=1), "data_load", data)]})
        assert verdicts(ran(Sceptic(), ctx)) == [("should_have_asked", "second_route", outcome)]


def test_telling_somebody_they_are_mistaken_is_tested_first(store, cfg):
    assert verdicts(ran(Sceptic(), scene(store, cfg, None, RIGHT, [right()]))) == [("belief_wrong", "second_route", "survived")]
    _again(store)
    assert verdicts(ran(Sceptic(), scene(store, cfg, None, 50.0, [right(50.0)]))) == [("belief_wrong", "second_route", "broke")]


def test_a_figure_that_always_moves_like_that_was_not_moved_by_one_load(store, cfg):
    sick = ("lineage", "source_unhealthy", {"asset": T, "check": "changed_just_before", "material": "yes"}, 0.8)
    versions = lambda *f: {T: [(AT - timedelta(hours=3 + 24 * k), "data_load", [{**r, "net": r["net"] * x} for r in rows()]) for k, x in enumerate(f)]}  # noqa: E731
    for f, outcome in (((1.4, 1.0, 1.0), "survived"), ((1.4, 1.2, 1.0), "broke"), ((1.0, 1.0, 1.0), "could_not_test"), ((1.4,), "could_not_test")):
        _again(store)
        assert verdicts(ran(Sceptic(), scene(store, cfg, None, RIGHT, [right(), sick], versions=versions(*f)))) == [("data_wrong", "value_as_of", outcome)], f


def test_a_month_that_grows_by_a_day_with_every_load_has_not_moved(store, cfg):
    day = AT.date()
    route = CertifiedRoute(T, "net", "sum", type(JULY)(day.replace(day=1), day), {"status": "paid", "region": "north"}, "north", OWN)
    until = [(AT - timedelta(hours=3 + 24 * k), "data_load", [r for r in rows() if r["sold_on"] < day - timedelta(days=k)]) for k in range(4)]
    sick = ("lineage", "source_unhealthy", {"asset": T, "check": "changed_just_before", "material": "yes"}, 0.8)
    assert verdicts(ran(Sceptic(), scene(store, cfg, "SELECT", RIGHT, [right(), sick], route=route, versions={T: until}))) == [("data_wrong", "value_as_of", "could_not_test")]


def test_of_two_unhealthy_tables_the_one_that_was_shown_to_move_the_figure_leads(store, cfg):
    sick = [("lineage", "source_unhealthy", {"asset": a, "check": "changed_just_before", "material": m}, c) for a, m, c in ((T, "yes", 0.8), (OLD, "unknown", 0.9))]
    assert Sceptic._lead(scene(store, cfg, None, RIGHT, [right(), *sick])) == ("data_wrong", T)


def test_damage_from_the_load_before_is_not_what_usually_happens(store, cfg):
    """The table was damaged by one load and the next one corrected a little of the past. The small step after the big one clears nothing."""
    late = [{**r, "net": r["net"] * 2.1} for r in rows()]
    sick = ("lineage", "source_unhealthy", {"asset": T, "check": "changed_just_before", "material": "yes"}, 0.8)
    versions = {T: [(AT - timedelta(hours=1), "data_load", late), (AT - timedelta(hours=5), "data_load", [{**r, "net": r["net"] * 2} for r in rows()]), (AT - timedelta(hours=29), "data_load", rows()), (AT - timedelta(hours=53), "data_load", rows())]}
    assert verdicts(ran(Sceptic(), scene(store, cfg, None, RIGHT, [right(), sick], versions=versions))) == [("data_wrong", "value_as_of", "could_not_test")]


def test_a_missing_definition_that_is_there_breaks_the_explanation(store, cfg):
    assert verdicts(ran(Sceptic(), scene(store, cfg, None, RIGHT * 0.6, [wrong(RIGHT * 0.6), blames("missing_knowledge")]))) == [("missing_knowledge", "definition", "broke")]
    _again(store)
    assert verdicts(ran(Sceptic(), scene(store, cfg, STATEMENTS["gross"][0], 5.0, [wrong(5.0), blames("missing_knowledge")], route=NOBODY, context=NO_PAGE)))[0][2] == "could_not_test"


def test_an_explanation_by_elimination_is_shown_or_stays_what_it_was(store, cfg):
    """Nobody wrote the metric down. The Sceptic asks the certified source for gross sales by its own query: the answer to the digit, or not."""
    gross = total(rows(), spec(measure="gross"))
    guess = ("diagnoser", "context_cause", {"sub_cause": "missing_knowledge", "asset": T, "experiment": "ontology_lookup", "basis": "elimination", "derived_from": "none"}, 0.6)
    for told, shown in ((gross, True), (1.1 * gross, False)):
        _again(store)
        ctx = scene(store, cfg, STATEMENTS["gross"][0], told, [wrong(told, 2 * RIGHT), guess], route=NOBODY, context=UNWRITTEN)
        found = ran(Sceptic(), ctx)
        assert [(v["name"], v["outcome"], v["value"]) for v in values(found, "experiment")] == ([("metric_match", "supports", gross)] if shown else []) and bool(verdicts(found)) is not shown
    _again(store)               # another explanation is not one by elimination: the same figure says nothing for it
    assert not values(ran(Sceptic(), scene(store, cfg, STATEMENTS["gross"][0], gross, [wrong(gross, 2 * RIGHT), blames("wrong_source")], route=NOBODY, context=UNWRITTEN)), "experiment")
    _again(store)               # the Diagnoser had that figure already
    known = ("diagnoser", "experiment", {"name": "metric_match", "outcome": "supports"}, 0.9)
    assert not values(ran(Sceptic(), scene(store, cfg, STATEMENTS["gross"][0], gross, [wrong(gross, 2 * RIGHT), known, guess], route=NOBODY, context=UNWRITTEN)), "experiment")


def test_asked_again_only_when_reruns_are_on_and_nobody_did(store, cfg):
    blind = CertifiedRoute(None, "net", "sum", JULY, {}, None, OWN)
    ctx = scene(store, cfg, None, 7.0, [wrong(7.0, 100.0), blames("tool_error")], route=blind)
    assert verdicts(ran(Sceptic(), ctx)) == [("tool_error", "second_route", "could_not_test")] and not [a for a in ctx.platform.asked if a[0] == "ask"]
    cfg.data["features"]["reruns"] = True
    for luck, outcome in ((False, "survived"), (True, "broke")):
        _again(store)
        assert verdicts(ran(Sceptic(), scene(store, cfg, None, 7.0, [wrong(7.0, 100.0), blames("tool_error")], route=blind, genie=lambda lacks: luck))) == [("tool_error", "repeat_baseline", outcome)]


def test_nothing_to_break_no_reach_and_no_money(store, cfg):
    assert values(ran(Sceptic(), scene(store, cfg, None, 5.0)), "skipped") == [{"reason": "not_applicable"}]
    _again(store)
    with pytest.raises(Unavailable):
        Sceptic().run(scene(store, cfg, None, RIGHT, [right()], away={"recompute"}))
    _again(store)
    sick = ("lineage", "source_unhealthy", {"asset": T, "check": "changed_just_before", "material": "yes"}, 0.8)
    ctx = scene(store, cfg, None, RIGHT, [right(), sick], cost=0.2)          # the test needs three figures, and there is money for one
    assert verdicts(ran(Sceptic(), ctx)) == [("data_wrong", "value_as_of", "could_not_test")] and len([a for a in ctx.platform.asked if a[0] == "value_as_of"]) == 1


SINGLE = {"the month before": "wrong_time_window", "gross": "wrong_metric_definition", "average": "wrong_aggregation", "refunds counted": "wrong_filter", "another region": "wrong_filter", "lines joined": "wrong_join_grain"}


def test_blind_with_as_many_right_as_wrong_explanations(store, cfg):
    """Each statement with its true cause and with a false one: 6 true ones, each beside a different false one, 36 pairs in all.
    A true explanation is never broken; every false one that the statement can speak to is."""
    caught = kept = n = 0
    for name, true in SINGLE.items():
        sql, change = STATEMENTS[name]
        told = total(rows(), spec(**change))
        for false in [s for s in (*CLAUSE, "missing_knowledge") if s != true]:
            for sub in (true, false):
                _again(store)
                outcome = verdicts(ran(Sceptic(), scene(store, cfg, sql, told, [wrong(told), blames(sub)])))[0][2]
                kept += sub == true and outcome == "survived"
                caught += sub == false and outcome == "broke"
            n += 1
    assert n == 36 and kept == n and caught >= 0.85 * n, (kept, caught, n)
