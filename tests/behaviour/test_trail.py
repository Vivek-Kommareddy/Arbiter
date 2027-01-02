"""What the investigating agents leave on the board for a reviewer: each trial with its own figure beside the one it was held
against, what was paid, how sure it is, and in which order. The figures are worked out from the rows by `total`, not by the agents."""
import copy
from datetime import timedelta

import pytest

from agents.analyst.agent import PROBES, Analyst
from agents.diagnoser.agent import Diagnoser
from agents.forensic.agent import Forensic
from agents.hunter.agent import Hunter
from agents.lineage.agent import Lineage
from agents.repairer.agent import Repairer
from agents.sceptic.agent import Sceptic
from core import controls
from core.config import Config
from core.platform import Answer, Edge, Health, QuestionContext, Variant
from core.store import SqliteStore
from tests.behaviour.desk import BASE
from tests.investigators.test_b2_figures import AT, FEED, JUNE, LINES, OLD, OWN, RIGHT, STATEMENTS, T, ran, right, rows, scene, spec, total, values, wrong

NAMES = ["wrong_join_grain", "wrong_filter", "wrong_aggregation", "presentation_error", "lost_context"]
IN_JUNE = STATEMENTS["the month before"][0]
GROSS_JUNE = IN_JUNE.replace("o.net", "o.gross")
WINDOW, NEIGHBOUR = "What was net sales in June for north?", "What was gross sales last month for north?"


def figure(**change):
    return total(rows(), spec(**change))


def board(agent, *a, approved=True, flags=(), **kw):
    """What one agent posts about a fresh case."""
    st, cfg = SqliteStore(":memory:"), Config(copy.deepcopy(BASE.data))
    st.ensure_schema()
    cfg.data["features"].update({f: True for f in flags})
    if approved:
        st.upsert("settings", {"key": "rules.sub_causes", "value": NAMES})
    ctx = scene(st, cfg, *a, **kw)
    found = ran(agent(), ctx)
    return found, ctx


def trials(found, *keys):
    return [tuple(f.value[k] for k in keys) for f in found if f.claim == "experiment"]


def causes(found):
    return [(f.value["sub_cause"], f.value["asset"], f.value["experiment"], f.value["basis"], f.value["derived_from"], f.confidence) for f in found if f.claim == "context_cause"]


def spent(found):
    return round(sum(f.cost for f in found), 4)


# ---- the Diagnoser ---------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("name, sub, clause, shown, asked", [("the month before", "wrong_time_window", "window", T, 2), ("gross", "wrong_metric_definition", "measure", "gross", 2), ("average", "wrong_aggregation", "aggregate", T, 2), ("refunds counted", "wrong_filter", "filter", T, 2), ("another region", "wrong_filter", "filter", T, 2), ("lines joined", "wrong_join_grain", "join", T, 2)])
def test_one_difference_and_its_proof(name, sub, clause, shown, asked):
    sql, change = STATEMENTS[name]
    told = figure(**change)
    found, ctx = board(Diagnoser, sql, told, [wrong(told)])
    got = trials(found, "name", "outcome", "points_to", "subject", "value", "compared_with")
    assert got[:2] == [("sql_forensics", "supports", sub, shown, None, None), ("clause_repair", "supports", sub, clause, RIGHT, RIGHT)] and [x[:3] for x in got[2:]] == [("ontology_lookup", "refutes", "missing_knowledge")]
    assert causes(found) == [(sub, T, "sql_forensics", "experiment", "sql_forensics", 0.88)] and spent(found) == asked * 0.02 == 0.02 * sum(c[0] == "recompute" for c in ctx.platform.asked)


def test_two_differences_each_undone_alone():
    told = figure(window=JUNE, measure="gross")
    found, _ = board(Diagnoser, GROSS_JUNE, told, [wrong(told)])
    assert trials(found, "subject", "value", "compared_with")[1:3] == [("measure", figure(window=JUNE), RIGHT), ("window", figure(measure="gross"), RIGHT)] and {c[0] for c in causes(found)} == {"wrong_time_window", "wrong_metric_definition"} and {c[-1] for c in causes(found)} == {0.88} and spent(found) == 0.08


def test_what_the_statement_does_not_account_for():
    found, _ = board(Diagnoser, STATEMENTS["gross"][0], 123.0, [wrong(123.0)])
    assert causes(found) == [("wrong_metric_definition", T, "sql_forensics", "experiment", "sql_forensics", 0.6)], "true, and not the whole story"
    found, _ = board(Diagnoser, None, 123.0, [wrong(123.0)])
    assert values(found, "no_context_cause") == [{"experiments": 0, "observation": "none"}] and trials(found, "name", "outcome", "points_to") == [("sql_forensics", "refutes", ""), ("ontology_lookup", "refutes", "missing_knowledge")] and [f.confidence for f in found if f.claim == "no_context_cause"] == [0.7]
    found, _ = board(Diagnoser, None, RIGHT / 1000, [wrong(RIGHT / 1000)])
    assert causes(found) == [("presentation_error", T, "sql_forensics", "experiment", "none", 0.88)]
    found, _ = board(Diagnoser, None, RIGHT / 1000, [wrong(RIGHT / 1000)], approved=False)
    assert causes(found) == [] and values(found, "no_context_cause") == [{"experiments": 0, "observation": "unit"}]


def test_a_copy_of_the_table():
    found, _ = board(Diagnoser, STATEMENTS["as certified"][0].replace(T, OLD), 7.0, [wrong(7.0)])
    assert trials(found, "name", "outcome", "points_to", "subject", "value", "compared_with")[:2] == [("sql_forensics", "supports", "wrong_source", OLD, None, None), ("clause_repair", "supports", "wrong_source", "source", RIGHT, RIGHT)] and causes(found) == [("wrong_source", OLD, "sql_forensics", "experiment", "sql_forensics", 0.88)]


def test_a_statement_nobody_can_read_is_held_against_other_questions():
    june = figure(window=JUNE)
    found, ctx = board(Diagnoser, None, june, [wrong(june)], turn={"sql": None}, checker=lambda q: june if "June" in q else 55.0)
    assert trials(found, "name", "outcome", "points_to", "value", "compared_with")[2:] == [("window_match", "supports", "wrong_time_window", june, june), ("metric_match", "refutes", "wrong_metric_definition", 55.0, june)] and causes(found) == [("wrong_time_window", T, "window_match", "coincidence", "none", 0.6)]
    assert [w for c, w in ctx.platform.asked if c == "verify"] == [WINDOW, NEIGHBOUR] and spent(found) == pytest.approx(0.2, abs=0.05)
    found, _ = board(Diagnoser, None, june, [wrong(june)], turn={"sql": None}, checker=lambda q: june)
    assert causes(found) == [] and values(found, "no_context_cause") == [{"experiments": 2, "observation": "unclear_sql"}]


def test_no_more_than_four_of_a_kind_are_asked():
    near = [Variant(kind, f"{kind} number {n}") for kind in ("time_window", "neighbor_metric") for n in range(6)]
    found, ctx = board(Diagnoser, None, 7.0, [wrong(7.0)], turn={"sql": None}, checker=lambda q: 1.0, context=QuestionContext("net_sales", has_definition_page=True, variants=near))
    assert [w for c, w in ctx.platform.asked if c == "verify"] == [v.question for v in near if int(v.question[-1]) < 4]


@pytest.mark.parametrize("error, sub, asset", [("PERMISSION_DENIED on main.fin.secret", "access_gap", "main.fin.secret"), ("User is not authorized", "access_gap", T), ("not authorised to read", "access_gap", T), ("lacks a privilege", "access_gap", T), ("Forbidden", "access_gap", T), ("timed out on main.fin.secret", "tool_error", T), (None, "tool_error", T)])
def test_a_question_that_failed(error, sub, asset):
    found, _ = board(Diagnoser, None, 7.0, turn={"status": "error", "error": error})
    assert trials(found, "name", "outcome", "points_to", "subject") == [("status", "supports", sub, asset)] and causes(found) == [(sub, asset, "status", "experiment", "status", 0.9)]


def test_asking_again_with_a_table_taken_away():
    kw = dict(flags=["reruns"], turn={"sql": None, "cited_assets": [OLD, LINES], "agent": None})
    found, ctx = board(Diagnoser, None, 7.0, [wrong(7.0, 100.0)], genie=lambda lacks: OLD in lacks, **kw)
    got = [t for t in trials(found, "name", "outcome", "subject", "runs", "passed", "compared_with") if t[0] in ("baseline", "access_removed", "rate_comparison")]
    assert got[0][1:2] + got[0][3:] == ("supports", 3, 0, 100.0) and got[1:] == [("access_removed", "refutes", LINES, 3, 0, 100.0), ("access_removed", "supports", OLD, 6, 6, 100.0), ("rate_comparison", "supports", OLD, 12, 6, 0.0)]
    assert causes(found) == [("wrong_source", OLD, "access_removed", "experiment", "none", 0.6)] and ctx.store.count("reruns") == 21 and {(r["phase"], r["purpose"], r["variant_kind"]) for r in ctx.store.select("reruns")} == {("baseline", "diagnose", "original"), ("access_removed", "diagnose", "original")}
    assert spent(found) >= 21 * 0.05 and controls.spent_today(ctx.store) == pytest.approx(21 * 0.05)
    found, _ = board(Diagnoser, None, 7.0, [wrong(7.0, 100.0)], genie=lambda lacks: True, **kw)
    assert [t[1] for t in trials(found, "name", "outcome") if t[0] == "baseline"] == ["refutes"] and values(found, "identity_differs") and not causes(found)
    found, _ = board(Diagnoser, None, 7.0, [wrong(7.0, 100.0)], genie=lambda lacks: "agent:other" in lacks, flags=["reruns"], turn={"sql": None, "cited_assets": [], "agent": "agent:other"})
    assert [c[:3] for c in causes(found)] == [("wrong_agent", "agent:other", "access_removed")]


# ---- the Repairer ---------------------------------------------------------------------------------------------------------------------------
def test_one_change_that_puts_it_right():
    june = figure(window=JUNE)
    found, _ = board(Repairer, IN_JUNE, june, [wrong(june)])
    assert values(found, "minimal_repair") == [{"clause": "window", "matches": True, "value": RIGHT, "target": RIGHT, "alternatives": 1}] and [(g["part"], g["share"], g["value"]) for g in values(found, "gap_part")] == [("window", 1.0, june - RIGHT), ("unexplained", 0.0, 0.0)] and not values(found, "no_single_repair") and {f.confidence for f in found} == {0.85}


@pytest.mark.parametrize("left", [0.0, 5000.0, 60.0])
def test_a_gap_with_two_parts_and_a_rest(left):
    both, june, gross = figure(window=JUNE, measure="gross"), figure(window=JUNE), figure(measure="gross")
    found, _ = board(Repairer, GROSS_JUNE, both + left, [wrong(both + left)])
    gap = both + left - RIGHT
    measure, window = ((gross - RIGHT) + (both - june)) / 2, ((june - RIGHT) + (both - gross)) / 2          # the average over both orders of putting them right
    assert [(v["clause"], v["value"], v["matches"], v["alternatives"]) for v in values(found, "minimal_repair")] == [("measure", june + left, False, 0), ("window", round(gross + left, 4), False, 0)]
    got = {g["part"]: (g["value"], g["share"]) for g in values(found, "gap_part")}
    assert got == {k: (pytest.approx(v, abs=1e-3), pytest.approx(v / gap, abs=1e-3)) for k, v in (("measure", measure), ("window", window), ("unexplained", left))}
    assert values(found, "no_single_repair") == ([{"tried": 2}] if left / gap > 0.05 else []) and spent(found) == 0.08


def test_where_there_is_no_gap_or_no_route():
    found, _ = board(Repairer, None, RIGHT, [wrong(RIGHT, 5.0)])
    assert trials(found, "name", "outcome", "points_to", "subject", "value", "compared_with") == [("clause_repair", "refutes", "", T, RIGHT, 5.0)] and len(found) == 1
    june = figure(window=JUNE)
    found, _ = board(Repairer, IN_JUNE, june, [wrong(june, 7.0)])
    assert trials(found, "outcome", "value", "compared_with") == [("inconclusive", RIGHT, 7.0)], "the checker's figure and the certified query's differ"
    found, _ = board(Repairer, None, 7.0, [wrong(7.0)], route=None)
    assert values(found, "could_not_check") == [{"what": "route", "reason": "not_configured"}]
    for turn, rows_ in (({"status": "error"}, [wrong(7.0)]), ({}, [right()]), ({}, [wrong(None)])):
        assert values(board(Repairer, None, 7.0, rows_, turn=turn)[0], "skipped") == [{"reason": "not_applicable"}]


# ---- the Sceptic ------------------------------------------------------------------------------------------------------------------------------
def cause(sub, asset=T, sure=0.88):
    return ("diagnoser", "context_cause", {"sub_cause": sub, "asset": asset, "basis": "experiment"}, sure)


@pytest.mark.parametrize("name, sub, test, outcome", [("the month before", "wrong_time_window", "clause_repair", "survived"), ("gross", "wrong_metric_definition", "clause_repair", "survived"), ("average", "wrong_aggregation", "clause_repair", "survived"), ("lines joined", "wrong_join_grain", "clause_repair", "survived"), ("another region", "wrong_filter", "clause_repair", "survived"),
                                                      ("the month before", "wrong_metric_definition", "definition", "broke"), ("the month before", "wrong_filter", "definition", "broke"), ("the month before", "wrong_source", "definition", "broke"), ("the month before", "wrong_agent", "definition", "broke"), ("the month before", "missing_knowledge", "definition", "broke"), ("gross", "missing_knowledge", "second_route", "survived")])
def test_an_explanation_put_to_a_test(name, sub, test, outcome):
    sql, change = STATEMENTS[name]
    told = figure(**change)
    found, _ = board(Sceptic, sql, told, [wrong(told), cause("tool_error", sure=0.5), cause(sub)])
    assert values(found, "sceptic_test") == [{"against": sub, "test": test, "outcome": outcome}] and found[0].confidence == 0.85


def test_what_the_sceptic_tests_when_the_answer_was_right():
    sick = lambda asset, material, sure: ("lineage", "source_unhealthy", {"asset": asset, "check": "freshness", "material": material}, sure)  # noqa: E731
    assert values(board(Sceptic, None, RIGHT, [right()])[0], "sceptic_test") == [{"against": "belief_wrong", "test": "second_route", "outcome": "survived"}] and values(board(Sceptic, None, 5.0, [right(5.0)])[0], "sceptic_test") == [{"against": "belief_wrong", "test": "second_route", "outcome": "broke"}]
    found, ctx = board(Sceptic, None, RIGHT, [right(), sick(OLD, "unknown", 0.9), sick(T, "yes", 0.8)])
    assert values(found, "sceptic_test")[0]["against"] == "data_wrong" and [w for c, w in ctx.platform.asked if c == "history"] == [T], "the table that was shown to matter"
    for turn, rows_ in (({"status": "error"}, [wrong(7.0), cause("tool_error")]), ({}, []), ({}, [cause("wrong_source")]), ({}, [wrong(7.0)])):
        assert values(board(Sceptic, None, 7.0, rows_, turn=turn)[0], "skipped") == [{"reason": "not_applicable"}]


@pytest.mark.parametrize("drop, outcome", [(0.0, "could_not_test"), (0.5, "survived")])
def test_a_load_that_moved_the_figure(drop, outcome):
    """The last load lost half of the rows, or none. The ones before it changed nothing."""
    versions = [(AT - timedelta(hours=8 + 24 * k), "data_load", rows()) for k in range(6)]
    versions[0] = (*versions[0][:2], [r for r in rows() if r["order_id"] % 2 or not drop])
    sick = ("lineage", "source_unhealthy", {"asset": T, "check": "partial_load", "material": "yes"}, 0.85)
    found, _ = board(Sceptic, None, 5.0, [right(5.0), sick], versions={T: versions})
    assert values(found, "sceptic_test") == [{"against": "data_wrong", "test": "value_as_of", "outcome": outcome}]


def test_the_sceptic_asks_again_only_where_nobody_has():
    kw = dict(flags=["reruns"], turn={"sql": None}, route=None)
    for base, n in (((), 3), ((("diagnoser", "experiment", {"name": "baseline", "outcome": "supports"}, 0.9),), 0)):
        for genie, outcome in ((lambda lacks: False, "survived"), (lambda lacks: True, "broke")):
            found, ctx = board(Sceptic, None, 7.0, [wrong(7.0, 100.0), cause("tool_error"), *base], genie=genie, **kw)
            assert ctx.store.count("reruns") == n and values(found, "sceptic_test")[0]["outcome"] == (outcome if n else "could_not_test") and spent(found) == pytest.approx(n * 0.05)


# ---- Lineage ------------------------------------------------------------------------------------------------------------------------------------------
def test_tables_that_are_sound_and_tables_that_moved_nothing():
    found, _ = board(Lineage, None, RIGHT)
    assert values(found, "source_healthy") == [{"assets": [T], "depth": 0, "complete": True}] and trials(found, "name", "outcome", "subject") == [("source_health", "refutes", T)]
    for health, changed in ((Health(True, False, 30.0, True), None), (Health(True, True, 8.0, True, 8.0), 8.0), (Health(True, True, 8.0, False), 8.0), (Health(True, True, 8.0, True, 24.1), None)):
        found, _ = board(Lineage, None, RIGHT, health={T: health})
        assert [v["hours_before"] for v in values(found, "source_changed")] == ([changed] if changed else []) and [v["assets"] for v in values(found, "source_healthy")] == [[T]] and not values(found, "source_unhealthy")
    daily = {T: [(AT - timedelta(hours=24 * k), "data_load", rows()) for k in range(1, 6)]}
    assert [[v["hours_before"] for v in values(board(Lineage, None, RIGHT, versions=daily, health={T: Health(True, True, h, True, h)})[0], "source_changed")] for h in (24.0, 24.1)] == [[24.0], []]
    assert values(board(Lineage, None, RIGHT, health={T: Health()})[0], "source_unknown") == [{"asset": T, "reason": "no_history"}]


@pytest.mark.parametrize("keep, material, check", [(0.4, "unknown", "partial_load"), (0.7, "unknown", "quality"), (1.0, None, None)])
def test_a_load_that_lost_rows(keep, material, check):
    """The figure moved at the load and stayed. A correction leaves the same record, so both figures are posted and a person decides."""
    data = [r for r in rows() if (r["order_id"] * 7) % 10 < keep * 10]
    versions = {T: [(AT - timedelta(hours=8 + 24 * k), "data_load", rows() if k else data) for k in range(6)]}
    found, _ = board(Lineage, None, RIGHT, versions=versions, health={T: Health(True, True, 8.0, False)})
    got = values(found, "source_unhealthy")
    assert all(v["figure_after"] < v["figure_before"] for v in got)
    assert [(v["asset"], v["check"], v["material"], v["depth"], v["cited"]) for v in got] == ([(T, check, material, 0, T)] if material else []) and ([f.confidence for f in found if f.claim == "source_unhealthy"] == [0.6] if material else values(found, "source_healthy"))


def test_a_feed_far_up_that_stopped():
    """Two tables above the one that was read. The one furthest up that stopped is named; a feed of a column not used here is not looked at."""
    stale = lambda hours: Health(True, False, hours, True)  # noqa: E731
    edges = [Edge(FEED, T), Edge("main.land.landing", FEED), Edge("main.x.other", T, ["gross"]), Edge("main.sales.memo", "main.x.elsewhere")]
    found, ctx = board(Lineage, None, RIGHT, edges=edges, health={T: stale(90.0), FEED: stale(91.0), "main.land.landing": stale(92.0)})
    assert [w for c, w in ctx.platform.asked if c == "asset_health"] == [T, FEED, "main.land.landing"]
    assert all(v["asset"] == "main.land.landing" and v["depth"] == 2 for v in values(found, "source_unhealthy")) and [v["depth"] for v in values(found, "source_healthy")] in ([], [2])
    assert values(board(Lineage, None, RIGHT, edges=None)[0], "source_healthy")[0]["complete"] is False, "nobody knows what feeds it"


def test_a_table_that_was_cited_and_not_read():
    found, _ = board(Lineage, None, RIGHT, turn={"cited_assets": [T, OLD, LINES, "agent:x"]}, health={OLD: Health(True, False, 50.0, True)})
    assert trials(found, "outcome", "subject", "value") == [("refutes", OLD, 50.0), ("refutes", T, None)] and not values(found, "source_unhealthy")


# ---- the Forensic agent ---------------------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("name, kind, expected, found_, n", [("as certified", "none", "", "", 0), ("the month before", "window", "2025-07-01 to 2025-07-31", "2025-06-01 to 2025-06-30", 1), ("gross", "measure", "net", "gross", 1), ("average", "aggregate", "sum", "avg", 1), ("no period", "window", "2025-07-01 to 2025-07-31", "missing", 1), ("another region", "segment", "north", "region", 1), ("refunds counted", "missing_filter", "status", "missing", 1), ("lines joined", "fan_out", "", LINES, 1)])
def test_the_headline_of_a_statement(name, kind, expected, found_, n):
    found, _ = board(Forensic, STATEMENTS[name][0], 7.0, join_max_rows=lambda table, keys: 3)
    v = values(found, "sql_diff")[0]
    assert (v["kind"], v["differences"], v["quality"], v["found_source"], v["expected_segment"], v["found_agent"], v["joins"]) == (kind, n, "exact", T, "north", OWN, int(name == "lines joined")) and (v["expected"], v["found"]) == (expected, found_) and found[0].confidence == (0.8 if kind == "none" else 0.88)
    assert sum(p["outcome"] == "different" for p in values(found, "sql_part")) == n and v["found_segment"] == ("missing" if name == "another region" else "north") and v["filters"] == (1 if name == "refunds counted" else 2)


def test_a_statement_that_cannot_be_held_against_anything():
    for sql, reason in ((None, "no_sql"), ("", "no_sql"), ("DROP TABLE x", "not_a_query")):
        assert values(board(Forensic, None, 7.0, turn={"sql": sql})[0], "sql_unavailable") == [{"reason": reason}]
    found, _ = board(Forensic, "SELECT SUM(net) AS v FROM :t", 7.0)
    assert (values(found, "sql_diff")[0]["kind"], found[0].confidence, values(found, "sql_part")[0]["outcome"]) == ("unclear", 0.5, "cannot_tell")
    alone, _ = board(Forensic, STATEMENTS["lines joined"][0], 7.0)
    assert values(alone, "sql_diff")[0]["kind"] == "unclear", "nobody knows how often a key repeats"
    assert values(board(Forensic, None, 7.0, route=None, context=QuestionContext())[0], "sql_unavailable") == [{"reason": "no_definition"}] and values(board(Forensic, None, 7.0, turn={"status": "error"})[0], "skipped") == [{"reason": "not_applicable"}]
    found, _ = board(Forensic, None, 7.0, turn={"sql": None, "agent": "agent:other"})
    assert values(found, "sql_diff")[0]["kind"] == "agent" and (values(found, "sql_diff")[0]["expected"], values(found, "sql_diff")[0]["found"]) == (OWN, "agent:other"), "the agent can be told without a statement"


# ---- the Hunter --------------------------------------------------------------------------------------------------------------------------------------------
def near(*kinds):
    return QuestionContext("net_sales", has_definition_page=True, variants=[Variant(k, f"{k.replace('_', ' ')} {w}") for k, w in kinds])


def test_how_far_a_failure_reaches():
    kw = dict(flags=["reruns"], checker=lambda q: 100.0)
    found, ctx = board(Hunter, None, 7.0, [wrong(7.0, 100.0)], genie=lambda lacks: False, **kw)
    v = values(found, "failure_region")[0]
    assert (v["tested"], v["failed"], v["rounds"], v["failing_kinds"], v["passing_keys"], v["assets"], len(v["failing_keys"])) == (3, 3, 1, ["neighbor_metric", "rewording", "time_window"], [], [OWN, T], 4) and found[-1].confidence == 0.8 and spent(found) == pytest.approx(3 * (0.1 + 3 * 0.05)) and {r["purpose"] for r in ctx.store.select("reruns")} == {"hunt"}
    found, _ = board(Hunter, None, 7.0, [wrong(7.0, 100.0)], genie=lambda lacks: True, **kw)
    v = values(found, "failure_region")[0]
    assert found[0].claim == "identity_differs" and (v["tested"], v["failed"], v["failing_keys"], v["assets"], len(v["passing_keys"])) == (3, 0, ["k"], [], 3)
    found, _ = board(Hunter, None, 7.0, [wrong(7.0, 100.0), ("diagnoser", "experiment", {"name": "baseline", "outcome": "supports"}, 0.9)], genie=lambda lacks: True, **kw)
    assert not values(found, "identity_differs"), "the question itself was seen to fail under that identity"
    found, _ = board(Hunter, None, 7.0, [wrong(7.0, 100.0)], flags=["reruns"], checker=lambda q: None)
    assert (values(found, "failure_region")[0]["tested"], found[0].confidence) == (0, 0.4)
    for turn, rows_, flags, reason in (({}, [right()], ["reruns"], "not_applicable"), ({}, [wrong(7.0)], [], "flag_off")):
        assert values(board(Hunter, None, 7.0, rows_, flags=flags, turn=turn)[0], "skipped") == [{"reason": reason}]


@pytest.mark.parametrize("cause, works, failed, claimed", [("access_gap", True, 0, True), ("access_gap", False, 1, False), ("tool_error", True, 0, False), ("tool_error", False, 1, False)])
def test_a_question_that_failed_is_only_asked_again(cause, works, failed, claimed):
    """There is no wrong figure that could spread. That a broken tool works again says nothing about who asks."""
    rows_ = [("diagnoser", "context_cause", {"sub_cause": cause, "experiment": "status"}, 0.9)]
    found, ctx = board(Hunter, None, 7.0, rows_, flags=["reruns"], turn={"status": "error", "error": "it failed"}, context=near(*[(k, "x") for k in Hunter.KINDS]), genie=lambda lacks: works)
    if not works:
        ctx.platform.ask = lambda *a, **k: Answer("", None, [], None, "error", None, False, 0.05)
        found = Hunter().run(ctx)
    v = values(found, "failure_region")[0]
    assert (v["tested"], v["failed"], v["rounds"]) == (1, failed, 1) and bool(values(found, "identity_differs")) is claimed


def test_a_round_in_which_nothing_can_be_checked_ends_the_hunt():
    found, ctx = board(Hunter, None, 7.0, [wrong(7.0, 100.0)], flags=["reruns"], checker=lambda q: None, context=near(*[(k, w) for k in Hunter.KINDS for w in ("a", "b", "c")]))
    assert (values(found, "failure_region")[0]["rounds"], values(found, "failure_region")[0]["tested"]) == (1, 0)


def test_the_hunt_ends_when_the_boundary_stands_still():
    words = [chr(97 + n) * 4 for n in range(12)]
    found, _ = board(Hunter, None, 7.0, [wrong(7.0, 100.0)], flags=["reruns"], checker=lambda q: 100.0, genie=lambda lacks: True, context=near(*[(k, w) for k in Hunter.KINDS for w in words]))
    v = values(found, "failure_region")[0]
    assert (v["rounds"], v["tested"]) == (int(BASE.threshold("hunter_stable_rounds", 2)), 4 * int(BASE.threshold("hunter_stable_rounds", 2)))
    found, _ = board(Hunter, None, 7.0, [wrong(7.0, 100.0)], flags=["reruns"], checker=lambda q: 100.0, genie=lambda lacks: False, context=near(*[(k, w) for k in Hunter.KINDS for w in words]))
    v = values(found, "failure_region")[0]
    assert v["tested"] <= BASE.threshold("hunter_max_variants", 24) and 1.75 < found[-1].cost <= BASE.get("budget.reach_cost_cap"), "every round moved it: the money ends it"


# ---- the Analyst ----------------------------------------------------------------------------------------------------------------------------------------------
def probe(hyp, name, sql=None, told=None, board_=(), **kw):
    """One probe by itself, asked of a fresh case."""
    from agents.repairer import figures
    st, cfg = SqliteStore(":memory:"), Config(copy.deepcopy(BASE.data))
    st.ensure_schema()
    told = RIGHT if told is None else told
    ctx = figures.Board(scene(st, cfg, sql, told, list(board_) or [wrong(told)], **kw))
    r = figures.read(ctx)
    return Analyst()._probe(ctx, hyp, name, r, figures.Bench(ctx, r, 1.0))


@pytest.mark.parametrize("name, hyp, outcome", [("the month before", "wrong_time_window", "supports"), ("the month before", "wrong_metric_definition", "refutes"), ("the month before", "wrong_filter", "refutes"), ("gross", "wrong_metric_definition", "supports"), ("average", "wrong_aggregation", "supports"), ("lines joined", "wrong_join_grain", "supports"), ("another region", "wrong_filter", "supports"), ("the month before", "wrong_agent", "refutes"), ("the month before", "presentation_error", "refutes"), ("the month before", "wrong_source", "refutes")])
def test_the_certified_source_asked_about_one_idea(name, hyp, outcome):
    sql, change = STATEMENTS[name]
    told = figure(**change)
    assert probe("ai_wrong:" + hyp, "recompute", sql, told) == (outcome, 0.0)


def test_ideas_about_the_figure_itself():
    assert probe("belief_wrong", "recompute")[0] == "supports" and probe("belief_wrong", "recompute", told=5.0)[0] == "refutes" and probe("ai_wrong:presentation_error", "recompute", told=RIGHT / 1000)[0] == "supports" and probe("ai_wrong:wrong_time_window", "recompute")[0] == "refutes" and probe("ai_wrong:wrong_time_window", "recompute", told=5.0, route=None)[0] == "inconclusive"
    assert probe("ai_wrong:wrong_agent", "recompute", told=5.0, turn={"agent": "agent:other"})[0] == "supports"


def test_ideas_held_against_other_questions():
    q = lambda **says: dict(checker=lambda x: says["w"] if x == WINDOW else says.get("m"), turn={"sql": None})  # noqa: E731
    ask = lambda hyp, name, **says: probe("ai_wrong:" + hyp, name, told=7.0, **q(**says))  # noqa: E731
    assert ask("wrong_time_window", "compare_window", w=7.0) == ("supports", 0.1) and ask("wrong_time_window", "compare_window", w=8.0) == ("refutes", 0.1) and ask("wrong_time_window", "compare_window", w=None) == ("inconclusive", 0.1) and ask("wrong_metric_definition", "compare_neighbor", w=7.0, m=7.0) == ("supports", 0.1)
    assert probe("ai_wrong:wrong_time_window", "compare_window") == ("refutes", 0.0), "the period was read, and it is the right one"
    many = QuestionContext("net_sales", has_definition_page=True, variants=[Variant("time_window", f"number {n}") for n in range(6)])
    assert probe("ai_wrong:wrong_time_window", "compare_window", told=7.0, turn={"sql": None}, context=many, checker=lambda x: 7.0) == ("inconclusive", pytest.approx(0.4)), "two matches show chance"


def test_ideas_about_what_is_written_down():
    page = lambda **kw: QuestionContext("net_sales", **{"has_definition_page": True, **kw})  # noqa: E731
    look = lambda hyp, ctx, **kw: probe(hyp, "definition_lookup", told=5.0, context=ctx, **kw)[0]  # noqa: E731
    bare = dict(route=None, turn={"sql": None})
    assert [look("ai_wrong:missing_knowledge", page(has_definition_page=p), **bare) for p in (True, False, None)] == ["refutes", "supports", "inconclusive"] and look("ai_wrong:missing_knowledge", page(has_definition_page=False)) == "refutes", "a certified measure is on record"
    assert [look("org_disagrees", page(certified_definitions=n)) for n in (None, 1, 2)] == ["refutes", "refutes", "supports"] and [look("ai_wrong:should_have_asked", page(ambiguous=a)) for a in (True, False)] == ["supports", "refutes"]


def test_ideas_about_tables_and_ratings():
    sound = lambda h: probe("data_wrong", "lineage_freshness", told=5.0, health={T: h})[0]  # noqa: E731
    assert [sound(Health(True, *x)) for x in ((True, 8.0, True), (False, 8.0, True), (True, 8.0, False), (None, None, None), (None, None, False))] == ["refutes", "supports", "supports", "inconclusive", "supports"]
    split = lambda lines: ("auditor", "rating_split", {"ratings": 4, "follows_team_lines": lines}, 0.9)  # noqa: E731
    said = ("reader", "stated_expectation", {"direction": "higher"}, 0.9)
    assert [probe("org_disagrees", "rating_review", board_=b)[0] for b in ([split(True)], [split(False)], [right()])] == ["supports", "refutes", "refutes"] and [probe("belief_wrong", "rating_review", board_=b)[0] for b in ([right(), said], [right()], [said])] == ["supports", "inconclusive", "inconclusive"]


def test_what_the_analyst_makes_of_its_ideas():
    june = figure(window=JUNE)
    found, _ = board(Analyst, IN_JUNE, june, [wrong(june)], checker=lambda q: june if q == WINDOW else 55.0)
    dives = values(found, "deep_dive")
    assert [d["rank"] for d in dives] == [1, 2, 3] and {d["model"] for d in dives} == {"none"} and all(d["probe"] in PROBES[d["hypothesis"]] for d in dives) and [d["outcome"] for d in dives if d["hypothesis"] == "ai_wrong:wrong_time_window"] == ["supports"] and causes(found) == [("wrong_time_window", T, "deep_dive", "coincidence", "none", 0.6)] and {f.confidence for f in found if f.claim == "deep_dive"} == {0.65}
    def nameable(*rows_, hyp="ai_wrong:wrong_time_window"):
        return Analyst._nameable(board(Analyst, IN_JUNE, june, list(rows_), approved=False)[1], hyp)
    unnamed = lambda seen: ("diagnoser", "no_context_cause", {"experiments": 1, "observation": seen}, 0.7)  # noqa: E731
    assert nameable(wrong(june)) and nameable(wrong(june), unnamed("none")) and nameable(wrong(june), unnamed("unclear_sql")) and not nameable(wrong(june), unnamed("filter")) and not nameable(wrong(june), unnamed("none"), unnamed("rows"))
    assert not nameable(right()) and not nameable(wrong(june), cause("wrong_source")) and not nameable(wrong(june), hyp="data_wrong") and not nameable(wrong(june), hyp="ai_wrong:wrong_filter"), "nobody has approved that name"
    tried = ("diagnoser", "experiment", {"name": "window_match", "outcome": "refutes"}, 0.9)
    found, ctx = board(Analyst, None, june, [wrong(june), tried], turn={"sql": None}, checker=lambda q: june if q == WINDOW else 55.0)
    assert WINDOW not in [w for c, w in ctx.platform.asked if c == "verify"] and not any(d["probe"] == "compare_window" for d in values(found, "deep_dive")), "what another agent has tried is not tried again"
