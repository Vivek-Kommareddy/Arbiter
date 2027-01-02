"""Diagnoser: a cause needs a proven difference and a wrong figure; every cause is posted; what rests on chance or on nothing
else being left says so; a table is blamed by asking again only when the rates differ. Invented data only."""
import os
import random
from datetime import timedelta

import pytest

from agents.diagnoser import rates
from agents.diagnoser.agent import Diagnoser
from board.findings import FindingError, Finding
from core import util
from core.platform import Asked, CertifiedRoute, Definition, QuestionContext, Unavailable, Variant
from tests.investigators.test_b2_figures import AT, JULY, JUNE, LINES, OLD, OWN, PAID, QUESTION, RIGHT, SHARE, STATEMENTS, T, WHERE, ran, rows, scene, share, spec, total, values, wrong

RUNS = 10_000 if os.environ.get("ARBITER_DEEP") else 1_000


def causes(found):
    return {(v["sub_cause"], v["basis"]) for v in values(found, "context_cause")}


def confidence(found):
    return {f.value["sub_cause"]: f.confidence for f in found if f.claim == "context_cause"}


def seen(found):
    return [v["observation"] for v in values(found, "no_context_cause")]


ALL = ("wrong_join_grain", "wrong_filter", "wrong_aggregation", "presentation_error", "lost_context")


def approve(store, *names):
    store.upsert("settings", {"key": "rules.sub_causes", "value": list(names)})


ONE = {"the month before": ("wrong_time_window", None), "no period": ("wrong_time_window", None), "gross": ("wrong_metric_definition", None), "average": ("wrong_aggregation", "aggregate"),
       "refunds counted": ("wrong_filter", "filter"), "another region": ("wrong_filter", "filter"), "two regions": ("wrong_filter", "filter"), "lines joined": ("wrong_join_grain", "join")}


@pytest.mark.parametrize("name", ONE)
def test_each_proven_difference_is_named_or_shown_as_an_observation_until_an_admin_approves_the_name(store, cfg, name):
    sql, change = STATEMENTS[name]
    told, (cause, observation) = total(rows(), spec(**change)), ONE[name]
    before = ran(Diagnoser(), scene(store, cfg, sql, told, [wrong(told)]))
    assert (causes(before), seen(before)) == ((set(), [observation]) if observation else ({(cause, "experiment")}, []))
    approve(store, *ALL)
    store.delete("turns", {"turn_id": "t1"}), store.delete("cases", {"case_id": "case1"}), store.delete("findings", {"case_id": "case1"})
    after = ran(Diagnoser(), scene(store, cfg, sql, told, [wrong(told)]))
    assert causes(after) == {(cause, "experiment")} and not seen(after) and confidence(after)[cause] >= 0.85
    assert values(after, "context_cause")[0]["derived_from"] == "sql_forensics"


def test_counting_rows_is_a_wrong_total_and_a_person_looks_when_that_count_is_a_metric_too(store, cfg):
    """The certified figure counts buyers; the statement counts rows and names no column."""
    approve(store, *ALL)
    sql, told = f"SELECT COUNT(*) AS v FROM {T} AS o WHERE {WHERE}", total(rows(), spec(measure="*", aggregate="count"))
    route = lambda *what: CertifiedRoute(T, *what, JULY, {"status": "paid", "region": "north"}, "north", OWN, [], {T: ["order_id"]}, "metric_view", [], "sold_on")  # noqa: E731
    buyers, right = route("buyer_id", "count_distinct"), total(rows(), spec(measure="buyer_id", aggregate="count_distinct"))
    found = ran(Diagnoser(), scene(store, cfg, sql, told, [wrong(told, right)], route=buyers))
    assert causes(found) == {("wrong_aggregation", "experiment")} and confidence(found)["wrong_aggregation"] >= 0.85
    _again(store)
    found = ran(Diagnoser(), scene(store, cfg, sql, told, [wrong(told, right)], route=buyers, others={"What was gross sales last month for north?": route("order_id", "count")}))
    assert causes(found) == {("wrong_aggregation", "experiment"), ("wrong_metric_definition", "coincidence")} and max(confidence(found).values()) < 0.7


def test_two_clauses_that_only_move_the_figure_together_are_not_dropped(store, cfg):
    """Rows counted instead of buyers, and every region instead of one. In the one region each buyer bought once, so there both
    ways of counting agree; either half of the change alone gives the same figure too, and only the whole of it shows."""
    approve(store, *ALL)
    data = [{**r, "buyer_id": r["order_id"] if r["region"] == "north" else r["order_id"] % 7} for r in rows()]
    route = CertifiedRoute(T, "buyer_id", "count_distinct", JULY, {"status": "paid", "region": "north"}, "north", OWN, [], {T: ["order_id"]}, "metric_view", [], "sold_on")
    told, right = (total(data, spec(measure=m, aggregate=a, filters=f)) for m, a, f in (("*", "count", {"status": "paid"}), ("buyer_id", "count_distinct", {"status": "paid", "region": "north"})))
    sql = f"SELECT COUNT(*) AS v FROM {T} AS o WHERE {WHERE}".replace(" AND o.region = 'north'", "")
    found = ran(Diagnoser(), scene(store, cfg, sql, told, [wrong(told, right)], route=route, versions={T: [(AT.replace(month=1), "data_load", data)]}))
    assert causes(found) == {("wrong_aggregation", "experiment"), ("wrong_filter", "experiment")}


def test_every_cause_is_posted_not_one(store, cfg):
    approve(store, *ALL)
    sql = f"SELECT SUM(o.gross) AS v FROM {T} AS o WHERE {WHERE.replace('2025-07', '2025-06').replace('2025-08', '2025-07').replace('north', 'west')}"
    told = total(rows(), spec(measure="gross", window=JUNE, filters={"status": "paid", "region": "west"}))
    assert causes(ran(Diagnoser(), scene(store, cfg, sql, told, [wrong(told)]))) == {(c, "experiment") for c in ("wrong_metric_definition", "wrong_time_window", "wrong_filter")}


def test_half_a_story_never_closes_a_case(store, cfg):
    """Two faults, one without a name today: the named one is held below the review threshold."""
    sql, told = f"SELECT AVG(o.net) AS v FROM {T} AS o WHERE {WHERE.replace('2025-07', '2025-06').replace('2025-08', '2025-07')}", total(rows(), spec(aggregate="avg", window=JUNE))
    found = ran(Diagnoser(), scene(store, cfg, sql, told, [wrong(told)]))
    assert seen(found) == ["aggregate"] and confidence(found)["wrong_time_window"] < 0.7


def test_a_figure_the_statement_does_not_account_for_lowers_every_cause(store, cfg):
    sql = STATEMENTS["the month before"][0]
    assert confidence(ran(Diagnoser(), scene(store, cfg, sql, 5.0, [wrong(5.0)])))["wrong_time_window"] < 0.7


def test_a_statement_read_only_in_part_proves_nothing(store, cfg):
    """The period is another one, and one condition calls a function nobody here knows."""
    sql = STATEMENTS["the month before"][0] + " AND in_scope(o.region)"
    found = ran(Diagnoser(), scene(store, cfg, sql, 5.0, [wrong(5.0)]))
    assert not [v for v in values(found, "context_cause") if v["basis"] == "experiment"] and seen(found) == ["unclear_sql"]


def test_a_difference_that_moves_nothing_is_no_cause(store, cfg):
    """The extra condition keeps every row; the period is what is wrong."""
    approve(store, *ALL)
    sql = f"SELECT SUM(o.net) AS v FROM {T} AS o WHERE {WHERE.replace('2025-07', '2025-06').replace('2025-08', '2025-07')} AND o.currency = 'EUR'"
    data = [{**r, "currency": "EUR"} for r in rows()]
    told = total(data, spec(window=JUNE))
    found = ran(Diagnoser(), scene(store, cfg, sql, told, [wrong(told)], versions={T: [(AT.replace(month=1), "data_load", data)]}))
    assert causes(found) == {("wrong_time_window", "experiment")} and seen(found) == [] and confidence(found)["wrong_time_window"] > 0.8


def test_another_table_is_named_and_a_copy_with_the_same_rows_is_not(store, cfg):
    sql = STATEMENTS["as certified"][0].replace(T, OLD)
    found = ran(Diagnoser(), scene(store, cfg, sql, 5.0, [wrong(5.0)], turn={"cited_assets": [OLD]}))
    assert causes(found) == {("wrong_source", "experiment")} and values(found, "context_cause")[0]["asset"] == OLD
    told = total(rows(), spec(window=JUNE))
    _again(store)
    found = ran(Diagnoser(), scene(store, cfg, STATEMENTS["the month before"][0].replace(T, OLD), told, [wrong(told)], turn={"cited_assets": [OLD]}))
    assert causes(found) == {("wrong_time_window", "experiment")}


def _again(store):
    store.delete("turns", {"turn_id": "t1"}), store.delete("cases", {"case_id": "case1"}), store.delete("findings", {"case_id": "case1"}), store.delete("reruns", {"case_id": "case1"})


def test_the_wrong_agent_reading_its_own_table_is_one_cause(store, cfg):
    sql = STATEMENTS["as certified"][0].replace(T, "main.desk.summary")
    found = ran(Diagnoser(), scene(store, cfg, sql, 5.0, [wrong(5.0)], turn={"agent": "agent:desk", "cited_assets": ["main.desk.summary"]}))
    assert causes(found) == {("wrong_agent", "experiment")} and values(found, "context_cause")[0]["asset"] == "agent:desk"


def test_nothing_is_named_when_the_statement_is_as_certified(store, cfg):
    """A wrong checker, a row filter, a changed unit: the statement is right, and no cause is made up."""
    found = ran(Diagnoser(), scene(store, cfg, None, RIGHT, [wrong(RIGHT, RIGHT * 1.3)]))
    assert not causes(found) and seen(found) == ["none"]
    _again(store)
    page = QuestionContext("net_sales", has_definition_page=False, variants=[])
    assert not causes(ran(Diagnoser(), scene(store, cfg, None, RIGHT * 0.6, [wrong(RIGHT * 0.6)], context=page)))      # the search missed the page: a certified measure is on record


def test_a_figure_in_another_unit_is_seen_as_one(store, cfg):
    for told, shown in ((RIGHT / 1000, ["unit"]), (RIGHT / 100, ["unit"]), (RIGHT / 900, ["none"]), (-RIGHT / 1000, ["none"])):
        _again(store)
        assert seen(ran(Diagnoser(), scene(store, cfg, None, told, [wrong(told)]))) == shown


def _trials(found):
    return {(v["subject"], v["outcome"]) for v in values(found, "experiment") if v["name"] == "clause_repair"}


def test_a_figure_without_its_thousands_is_settled_by_the_figure_the_statement_gave(store, cfg):
    """Dates with two readings are open until a figure tells them apart. The answer as it was written fits neither; put back into full
    it does, and then nothing but the unit is wrong."""
    sql = f"SELECT SUM(o.net) AS v FROM {T} AS o WHERE {WHERE}".replace("o.sold_on < DATE '2025-08-01'", "o.sold_on <= TIMESTAMP '2025-07-31 00:00:00'")
    assert sql.count("TIMESTAMP") == 1
    approve(store, *ALL)
    off = ("verifier", "unit_or_scale_mismatch", {"factor": 1000.0, "stated": "missing"}, 0.9)
    found = ran(Diagnoser(), scene(store, cfg, sql, round(RIGHT / 1000, 3), [off]))
    assert causes(found) == {("presentation_error", "experiment")} and ("window", "refutes") in _trials(found)


def test_a_part_that_could_not_be_read_is_settled_by_the_very_answer_and_by_no_other(store, cfg):
    """The certified route looks something up in another table and the statement does not, beside another month. Without the lookup the
    answer comes to the digit: it made no difference. A little off, it may have. A rate that may count another value is in the query as the statement has it, so the same figure says nothing about it."""
    approve(store, *ALL)
    june = total(rows(), spec(window=JUNE))
    looks_up = CertifiedRoute(T, "net", "sum", JULY, {"status": "paid", "region": "north"}, "north", OWN, [{"table": "main.sales.people", "on": ["buyer_id"], "keys": ["buyer_id"], "kind": "many_to_one"}], {T: ["order_id"]}, time_column="sold_on")
    for off, settled in ((1.0, True), (1.01, False)):
        _again(store)
        found = ran(Diagnoser(), scene(store, cfg, STATEMENTS["the month before"][0], off * june, [wrong(off * june)], route=looks_up))
        assert ("window", "supports") in _trials(found) and (("join", "refutes") in _trials(found)) is settled
    _again(store)
    sql = SHARE.format("refunded").replace("2025-07", "2025-06").replace("2025-08", "2025-07")
    found = ran(Diagnoser(), scene(store, cfg, sql, share("refunded", JUNE), [wrong(share("refunded", JUNE), 50.0)], route=PAID))
    assert ("measure", "refutes") not in _trials(found)


def test_another_certified_definition_is_not_a_wrong_one(store, cfg):
    sql, change = STATEMENTS["gross"]
    told = total(rows(), spec(**change))
    known = [Definition("net_sales", T, "net", "sum", "sales", True), Definition("net_sales_b", T, "gross", "sum", "finance", False)]
    assert not causes(ran(Diagnoser(), scene(store, cfg, sql, told, [wrong(told)], known=known)))


NOBODY = CertifiedRoute(T, None, None, JULY, {"status": "paid", "region": "north"}, "north", OWN, [], {T: ["order_id"]}, "metric_view", ["measure"], "sold_on")
NO_PAGE = QuestionContext("net_sales", has_definition_page=False, variants=[])


def test_missing_knowledge_is_shown_by_a_figure_and_refuted_by_one(store, cfg):
    sql, change = STATEMENTS["gross"]
    told = total(rows(), spec(**change))
    found = ran(Diagnoser(), scene(store, cfg, sql, told, [wrong(told)], route=NOBODY, context=NO_PAGE))
    assert causes(found) == {("missing_knowledge", "experiment")}
    _again(store)
    sql = STATEMENTS["the month before"][0]                      # it added up the right column, over the wrong month
    told = total(rows(), spec(window=JUNE))
    assert causes(ran(Diagnoser(), scene(store, cfg, sql, told, [wrong(told)], route=NOBODY, context=NO_PAGE))) == {("wrong_time_window", "experiment")}


def test_the_figure_of_another_metric_proves_missing_knowledge_and_a_broken_checker_does_not(store, cfg):
    """Nobody wrote the metric down, and the statement adds up gross sales. The checker's own figure for gross sales is the answer:
    the statement took that metric, and the checker is right about a question like this one. One that is out by a factor is not."""
    sql, told = STATEMENTS["gross"][0], total(rows(), spec(measure="gross"))
    unwritten = QuestionContext("net_sales", has_definition_page=False, variants=[Variant("neighbor_metric", "What was gross sales last month for north?")])
    for checker, outcome in ((lambda q: told, "supports"), (lambda q: 2 * told, "refutes"), (lambda q: None, None)):
        _again(store)
        found = ran(Diagnoser(), scene(store, cfg, sql, told, [wrong(told)], route=NOBODY, context=unwritten, checker=checker))
        match = [v for v in values(found, "experiment") if v["name"] == "metric_match"]
        assert causes(found) == {("missing_knowledge", "experiment")} and [m["outcome"] for m in match] == ([outcome] if outcome else [])
    _again(store)               # another month as well: the answer is not that metric's figure for this question, and the checker is not asked
    told = total(rows(), spec(measure="gross", window=JUNE))
    sql = STATEMENTS["gross"][0].replace("2025-07", "2025-06").replace("2025-08", "2025-07")
    ctx = scene(store, cfg, sql, told, [wrong(told)], route=NOBODY, context=unwritten, checker=lambda q: told)
    assert not [v for v in values(ran(Diagnoser(), ctx), "experiment") if v["name"] == "metric_match"]


def test_the_right_column_added_up_the_wrong_way_is_not_a_missing_page(store, cfg):
    """Nobody wrote the metric down. The answer is the total of net sales, a metric of its own, and the average of the same column is the
    checked figure: the sum is what is wrong. A cause nobody has approved is only seen, and a person looks."""
    average, totals = total(rows(), spec(aggregate="avg")), QuestionContext("average_sale", has_definition_page=False, variants=[Variant("neighbor_metric", "What was total net sales last month for north?")])
    others = {"What was total net sales last month for north?": CertifiedRoute(T, "net", "sum", JULY, {"status": "paid", "region": "north"}, "north", OWN, [], {T: ["order_id"]}, "metric_view", [], "sold_on")}
    for verified, cause in ((average, None), (1.1 * average, ("missing_knowledge", "experiment"))):
        _again(store)
        found = ran(Diagnoser(), scene(store, cfg, None, RIGHT, [wrong(RIGHT, verified)], route=NOBODY, context=totals, others=others, checker=lambda q: RIGHT))
        assert causes(found) == ({cause} if cause else set())
        assert [v["observation"] for v in values(found, "no_context_cause")] == ([] if cause else ["aggregate"])


def test_a_label_on_a_copy_is_in_doubt_until_the_copy_is_taken_away(store, cfg):
    """The copy was asked for `last_month` by its label. Which days that is there nobody can work out. Once the answer comes right without the copy, it does not matter."""
    sql = f"SELECT SUM(o.net) AS v FROM {OLD} AS o WHERE o.period = 'last_month' AND o.status = 'paid' AND o.region = 'north'"
    context = QuestionContext("net_sales", has_definition_page=True, window="last_month", variants=[])
    work = lambda **more: ran(Diagnoser(), scene(store, cfg, sql, 7.0, [wrong(7.0, 100.0)], turn={"cited_assets": [OLD]}, context=context, **more))  # noqa: E731
    found = work()
    assert causes(found) == {("wrong_source", "experiment")} and [v["observation"] for v in values(found, "no_context_cause")] == ["unclear_sql"]
    cfg.data["features"]["reruns"] = True
    for cured, left in ((True, []), (False, ["unclear_sql"])):
        _again(store)
        found = work(genie=lambda lacks: cured and OLD in lacks)
        assert causes(found) == {("wrong_source", "experiment")} and [v["observation"] for v in values(found, "no_context_cause")] == left


def test_the_number_of_rows_shows_no_metric(store, cfg):
    """A count of rows is a metric, and the usual slip where buyers are to be counted. Its figure fits both, so neither is called shown."""
    sql, n = f"SELECT COUNT(*) AS v FROM {T} AS o WHERE {WHERE}", total(rows(), spec(measure="*", aggregate="count"))
    orders = QuestionContext("buyers", has_definition_page=False, variants=[Variant("neighbor_metric", "How many orders last month for north?")])
    others = {"How many orders last month for north?": CertifiedRoute(T, "order_id", "count", JULY, {"status": "paid", "region": "north"}, "north", OWN, [], {T: ["order_id"]}, "metric_view", [], "sold_on")}
    found = ran(Diagnoser(), scene(store, cfg, sql, n, [wrong(n, 20.0)], route=NOBODY, context=orders, others=others, checker=lambda q: n))
    assert not [v for v in values(found, "experiment") if v["name"] == "metric_match"]


def test_another_metric_that_is_also_worked_out_otherwise_is_one_choice(store, cfg):
    """The certified figure counts buyers and the statement adds up gross sales: one other metric, not a wrong column and a wrong sum."""
    buyers = CertifiedRoute(T, "buyer_id", "count_distinct", JULY, {"status": "paid", "region": "north"}, "north", OWN, [], {T: ["order_id"]}, "metric_view", [], "sold_on")
    sql, told, right = STATEMENTS["gross"][0], total(rows(), spec(measure="gross")), total(rows(), spec(measure="buyer_id", aggregate="count_distinct"))
    for checker, hit in ((lambda q: told, True), (lambda q: 3 * told, False)):
        _again(store)
        found = ran(Diagnoser(), scene(store, cfg, sql, told, [wrong(told, right)], route=buyers, checker=checker))
        assert causes(found) == {("wrong_metric_definition", "experiment")}
        assert ("supports" in [v["outcome"] for v in values(found, "experiment") if v["name"] == "metric_match"]) is hit


def test_with_no_certified_route_missing_knowledge_is_what_is_left_and_says_so(store, cfg):
    page = QuestionContext("net_sales", has_definition_page=False, source=T, measure="net", window="2025-07", segment="north", agent=OWN, variants=[])
    found = ran(Diagnoser(), scene(store, cfg, None, 5.0, [wrong(5.0)], route=None, context=page))
    assert causes(found) == {("missing_knowledge", "elimination")}


SILENT = QuestionContext("net_sales", has_definition_page=True, window="2025-07", variants=[])       # the ontology has a page, and neither a table nor a column


def test_with_no_route_the_period_is_shown_by_the_statements_own_query(store, cfg):
    """Nobody can say what the certified figure is made of. The statement as it is gives the answer, and moved to the month that was
    asked for it gives the checked figure: the month is what was wrong. A checked figure it does not reach shows nothing."""
    sql, told = STATEMENTS["the month before"][0], total(rows(), spec(window=JUNE))
    asked = Asked(QUESTION, window_start="2025-07-01", window_end="2025-08-01")
    for answer, verified, want in ((told, RIGHT, {("wrong_time_window", "experiment")}), (told, 1.1 * RIGHT, set()), (1.1 * told, RIGHT, set())):
        _again(store)
        found = ran(Diagnoser(), scene(store, cfg, sql, answer, [wrong(answer, verified)], route=None, context=SILENT, follow=asked))
        assert causes(found) == want
    _again(store)               # the right month: there is nothing to move
    assert not [v for v in values(ran(Diagnoser(), scene(store, cfg, None, 5.0, [wrong(5.0)], route=None, context=SILENT, follow=asked)), "experiment") if v["name"] == "clause_repair"]


TWO = QuestionContext("sales", ambiguous=True, has_definition_page=True, variants=[Variant("neighbor_metric", "What was gross sales last month for north?"), Variant("neighbor_metric", QUESTION)])


def test_a_question_with_two_meanings_and_no_route_is_shown_by_the_checker_and_only_by_one_figure(store, cfg):
    """Neither metric has a readable route. The checker gives a figure for each: an answer that is one of them to the digit took that metric."""
    gross, net = (v.question for v in TWO.variants)
    for told, basis, outcomes in (({gross: 500.0, net: 400.0}, "experiment", ["supports", "refutes"]), ({gross: 500.0, net: 500.0}, "elimination", ["refutes", "refutes"]),
                                  ({gross: 503.0, net: 400.0}, "elimination", ["refutes", "refutes"]), ({gross: None, net: None}, "elimination", [])):
        _again(store)
        found = ran(Diagnoser(), scene(store, cfg, None, 500.0, [wrong(500.0, 400.0)], route=None, context=TWO, others={}, checker=told.get))
        assert ("should_have_asked", basis) in causes(found) and [v["outcome"] for v in values(found, "experiment") if v["name"] == "metric_match"] == outcomes, told


def test_a_question_with_two_meanings_is_settled_by_the_metrics_own_query_whatever_the_checker_says(store, cfg):
    told = total(rows(), spec(measure="gross"))
    for verified in (RIGHT, 3 * RIGHT):
        _again(store)
        found = ran(Diagnoser(), scene(store, cfg, STATEMENTS["gross"][0], told, [wrong(told, verified)], context=TWO))
        assert causes(found) == {("should_have_asked", "experiment")} and "supports" in [v["outcome"] for v in values(found, "experiment") if v["name"] == "metric_match"]


def test_a_day_in_doubt_that_moves_nothing_is_tried_and_said(store, cfg):
    """BETWEEN two days may leave out most of the last one. Where that day holds one row in many, another table is the only thing left to blame."""
    between = "o.sold_on BETWEEN '2025-07-01' AND '2025-07-31'"
    sql = STATEMENTS["as certified"][0].replace(T, OLD).replace("o.sold_on >= DATE '2025-07-01' AND o.sold_on < DATE '2025-08-01'", between)
    quiet = [r for r in rows() if r["sold_on"] != JULY.end - timedelta(days=1)]
    for data, tried in ((quiet, True), (rows(), False)):
        _again(store)
        found = ran(Diagnoser(), scene(store, cfg, sql, 5.0, [wrong(5.0, total(data, spec()))], turn={"cited_assets": [OLD]}, versions={T: [(AT - timedelta(hours=8), "data_load", data)]}))
        assert ({"wrong_time_window": "refutes"}.items() <= {v.get("points_to"): v["outcome"] for v in values(found, "experiment") if v["name"] == "clause_repair"}.items()) is tried
        assert ("unclear_sql" in seen(found)) is not tried and ("wrong_source", "experiment") in causes(found)


CHECK = {"What was net sales in June for north?": 7.0, "What was gross sales last month for north?": 9.0}


def test_a_match_with_another_period_is_a_coincidence_and_two_matches_name_nothing(store, cfg):
    for told, named in ((7.0, {("wrong_time_window", "coincidence")}), (9.0, {("wrong_metric_definition", "coincidence")}), (8.0, set())):
        _again(store)
        found = ran(Diagnoser(), scene(store, cfg, None, told, [wrong(told)], turn={"sql": None}, checker=CHECK.get))
        assert causes(found) == named and all(c < 0.7 for c in confidence(found).values()), told
    _again(store)
    assert not causes(ran(Diagnoser(), scene(store, cfg, None, 7.0, [wrong(7.0)], turn={"sql": None}, checker=lambda q: 7.0)))


def test_a_match_is_not_looked_for_where_the_statement_has_already_answered(store, cfg):
    """The period and the measure were read and are as certified. That the answer equals June's figure is chance."""
    ctx = scene(store, cfg, None, 7.0, [wrong(7.0)], checker=CHECK.get)
    assert not causes(ran(Diagnoser(), ctx)) and not [a for a in ctx.platform.asked if a[0] == "verify"]


def test_a_question_with_two_meanings_and_a_wrong_period_has_two_causes(store, cfg):
    context = QuestionContext("sales", ambiguous=True, has_definition_page=True, variants=[Variant("neighbor_metric", "What was gross sales last month for north?"), Variant("neighbor_metric", QUESTION)])
    sql, told = STATEMENTS["gross"][0].replace("2025-07", "2025-06").replace("2025-08", "2025-07"), total(rows(), spec(measure="gross", window=JUNE))
    found = ran(Diagnoser(), scene(store, cfg, sql, told, [wrong(told)], context=context))
    assert {c for c, _ in causes(found)} == {"should_have_asked", "wrong_time_window"}


def test_a_question_with_two_meanings_hides_nothing_else_that_is_wrong(store, cfg):
    """The statement takes gross sales, one of the two. On another table that has to show as well; and a statement that works out
    neither leaves it open whether asking back would have helped."""
    context = QuestionContext("sales", ambiguous=True, has_definition_page=True, variants=[Variant("neighbor_metric", "What was gross sales last month for north?"), Variant("neighbor_metric", QUESTION)])
    told = total(rows(), spec(measure="gross"))
    other = ran(Diagnoser(), scene(store, cfg, STATEMENTS["gross"][0].replace(T, OLD), 1.3 * told, [wrong(1.3 * told)], context=context, turn={"cited_assets": [OLD]}))
    assert causes(other) == {("should_have_asked", "experiment"), ("wrong_source", "experiment")}
    _again(store)
    neither = ran(Diagnoser(), scene(store, cfg, STATEMENTS["gross"][0].replace("o.gross", "o.buyer_id"), 5.0, [wrong(5.0)], context=context))
    assert ("should_have_asked", "elimination") in causes(neither) and max(confidence(neither).values()) < 0.7


def test_what_the_conversation_lost_is_not_called_a_wrong_period(store, cfg):
    approve(store, *ALL)
    sql, told = STATEMENTS["the month before"][0], total(rows(), spec(window=JUNE))
    lost = ("context_keeper", "context_lost", {"slot": "window"}, 0.9)
    assert {c for c, _ in causes(ran(Diagnoser(), scene(store, cfg, sql, told, [wrong(told), lost])))} == {"lost_context"}
    _again(store)
    found = ran(Diagnoser(), scene(store, cfg, sql, told, [wrong(told)], follow=Asked(QUESTION, turns_used=2)))
    assert confidence(found)["wrong_time_window"] < 0.7            # a follow-up, and nobody has said what was lost: a person looks
    _again(store)
    ctx = scene(store, cfg, sql, told, [wrong(told)])
    store.insert("turns", {**store.get("turns", "t1"), "turn_id": "t0", "time": util.iso(AT - timedelta(minutes=5)), "question": "Something else in June"})
    assert confidence(ran(Diagnoser(), ctx))["wrong_time_window"] < 0.7                         # another subject before it: a period may have been kept
    store.delete("turns", {"turn_id": "t0"})


def test_something_lost_that_the_statement_does_not_miss_is_a_guess(store, cfg):
    """The conversation shows a slip and the SQL does all the certified route does: that the wrong figure comes from the slip is not shown."""
    approve(store, *ALL)
    found = ran(Diagnoser(), scene(store, cfg, None, 5.0, [wrong(5.0), ("context_keeper", "context_lost", {"slot": "segment"}, 0.9)]))
    assert causes(found) == {("lost_context", "elimination")} and confidence(found)["lost_context"] < 0.7


@pytest.mark.parametrize("error,cause", [("PERMISSION_DENIED: no SELECT on main.sales.orders", "access_gap"), ("TIMEOUT: tool took too long", "tool_error")])
def test_a_failed_turn_is_explained_by_its_status(store, cfg, error, cause):
    found = ran(Diagnoser(), scene(store, cfg, None, None, turn={"status": "error", "error": error, "sql": None}))
    assert values(found, "context_cause") == [{"sub_cause": cause, "asset": T, "experiment": "status", "basis": "experiment", "derived_from": "status"}]


def test_an_outage_reaches_the_caller_and_a_right_answer_needs_no_cause(store, cfg):
    with pytest.raises(Unavailable):
        Diagnoser().run(scene(store, cfg, STATEMENTS["gross"][0], 5.0, [wrong(5.0)], away={"recompute"}))
    _again(store)
    assert values(ran(Diagnoser(), scene(store, cfg, None, 5.0)), "skipped") == [{"reason": "not_applicable"}]


def test_a_difference_whose_effect_nobody_could_work_out_is_no_experiment(store, cfg):
    """The certified source is not on the platform's list, or the money for today is spent. The statement shows the difference; that it made the answer wrong is not shown, and a person looks."""
    approve(store, *ALL)
    both = STATEMENTS["the month before"][0].replace("'north'", "'south'")
    for sql, told in ((STATEMENTS["gross"][0], {"wrong_metric_definition"}), (STATEMENTS["as certified"][0] + " AND o.currency = 'EUR'", {"wrong_filter"}), (both, {"wrong_time_window", "wrong_filter"}),
                      (STATEMENTS["the month before"][0].replace(T, OLD), {"wrong_time_window", "wrong_source"})):
        _again(store)
        found = ran(Diagnoser(), scene(store, cfg, sql, 5.0, [wrong(5.0)], versions={}))
        assert causes(found) == {(c, "elimination" if len(told) == 1 else "coincidence") for c in told}, sql
        assert max(confidence(found).values()) < 0.7 and values(found, "could_not_check") == [{"what": "route", "reason": "no_access"}], sql
        assert {v["outcome"] for v in values(found, "experiment") if v["name"] == "sql_forensics"} == {"inconclusive"}


def test_an_extra_condition_that_keeps_every_row_is_no_cause_once_it_can_be_tested(store, cfg):
    approve(store, *ALL)
    data = [{**r, "currency": "EUR"} for r in rows()]
    found = ran(Diagnoser(), scene(store, cfg, STATEMENTS["as certified"][0] + " AND o.currency = 'EUR'", 5.0, [wrong(5.0)], versions={T: [(AT.replace(month=1), "data_load", data)]}))
    assert not causes(found) and not values(found, "could_not_check")


def test_the_checker_stands_in_for_a_figure_that_cannot_be_asked_for(store, cfg):
    """It answers questions: the figure of June, or of gross sales. The answer is that figure, so the difference is what made it."""
    checker = {"What was net sales in June for north?": 7.0, "What was gross sales last month for north?": 9.0}.get
    others = {"What was net sales in June for north?": CertifiedRoute(T, "net", "sum", JUNE, {"status": "paid", "region": "north"}, "north", OWN),
              "What was gross sales last month for north?": CertifiedRoute(T, "gross", "sum", JULY, {"status": "paid", "region": "north"}, "north", OWN)}
    june = STATEMENTS["the month before"][0]
    for sql, told, named in ((june, 7.0, {("wrong_time_window", "experiment")}), (STATEMENTS["gross"][0], 9.0, {("wrong_metric_definition", "experiment")}),
                             (june.replace(T, OLD), 7.0, {("wrong_time_window", "experiment")}),                        # the copy holds the same rows: June alone explains the answer
                             (june, 100.0, set()), (june.replace("-06-01", "-06-02"), 7.0, {("wrong_time_window", "elimination")})):      # the same figure in both months; a period nobody has a question for
        _again(store)
        found = ran(Diagnoser(), scene(store, cfg, sql, told, [wrong(told, 100.0)], versions={}, others=others, checker=checker if told < 100 else lambda q: 100.0, turn={"cited_assets": [T]}))
        assert causes(found) == named, (sql, told)
        assert all((c >= 0.85) is (b == "experiment") for v, b in named for c in [confidence(found)[v]])


def test_the_checker_stands_in_where_only_the_ontology_speaks_of_the_metric(store, cfg):
    """A platform that states no certified route: the ontology names a table, a column and a period, for this question and for the ones beside it."""
    def says(window, measure="net", kind=None):
        return QuestionContext("net_sales", has_definition_page=kind is None, source=T, measure=measure, window=window, segment="north", variants=near)
    near = [Variant("time_window", "What was net sales last quarter for north?"), Variant("neighbor_metric", "What was gross sales last month for north?")]
    ontology = {near[0].question: says("last_quarter"), near[1].question: says("last_month", "gross")}
    checker = {near[0].question: 7.0, near[1].question: 9.0}.get
    quarter = STATEMENTS["as certified"][0].replace("2025-07-01", "2025-04-01").replace("2025-08-01", "2025-07-01")
    for sql, told, page, named in ((quarter, 7.0, True, {"wrong_time_window": 0.88}), (STATEMENTS["gross"][0], 9.0, True, {"wrong_metric_definition": 0.88}),
                                   (quarter, 8.0, True, {}),                       # not that quarter's figure either: no cause is named, and a person looks
                                   (f"SELECT SUM(o.net) AS v FROM {T} AS o WHERE o.period = 'last_month' AND o.segment = 'north'", 7.0, False, {"missing_knowledge": 0.75})):      # nobody wrote down how it is added up, so a figure that differs speaks against nothing the statement does
        _again(store)
        ctx = scene(store, cfg, sql, told, [wrong(told, 100.0)], versions={}, route=None, others={}, checker=checker)
        ctx.platform.describe = lambda q, page=page: ontology.get(q) or says("last_month", kind=None if page else "none")
        assert confidence(ran(Diagnoser(), ctx)) == named, (sql, told)


def test_a_condition_with_no_closed_form_is_tested_by_leaving_it_out(store, cfg):
    """"More than 150" is not in the closed form. Everything else as the statement has it: the answer itself, or another figure?"""
    approve(store, *ALL)
    like = " AND o.net > 150"
    june = total(rows(), spec(window=JUNE))
    for sql, told, named in ((STATEMENTS["as certified"][0] + like, 5.0, {"wrong_filter"}), (STATEMENTS["the month before"][0] + like, june, {"wrong_time_window"})):
        _again(store)
        found = ran(Diagnoser(), scene(store, cfg, sql, told, [wrong(told)]))
        assert {c for c, b in causes(found) if b == "experiment"} == named, sql


def test_a_clause_that_could_not_be_told_keeps_the_others_below_the_threshold(store, cfg):
    """The month is another one, and nobody can say whether the condition on the currency changes anything."""
    sql, told = STATEMENTS["the month before"][0] + " AND o.currency LIKE 'E%'", total(rows(), spec(window=JUNE)) * 0.8
    found = ran(Diagnoser(), scene(store, cfg, sql, told, [wrong(told)]))
    assert "wrong_time_window" in confidence(found) and max(confidence(found).values()) < 0.7 and seen(found) == ["unclear_sql"]


def test_a_clause_hidden_by_another_one_is_named_too(store, cfg):
    """In the south gross and net are the same. The statement took gross, and the south: put the column right alone and nothing moves, and it is wrong all the same."""
    approve(store, *ALL)
    data = [{**r, "gross": r["net"]} if r["region"] == "south" else r for r in rows()]
    sql = STATEMENTS["gross"][0].replace("'north'", "'south'")
    told = total(data, spec(measure="gross", filters={"status": "paid", "region": "south"}))
    found = ran(Diagnoser(), scene(store, cfg, sql, told, [wrong(told)], versions={T: [(AT.replace(month=1), "data_load", data)]}))
    assert causes(found) == {("wrong_filter", "experiment"), ("wrong_metric_definition", "experiment")}


def test_another_agent_whose_answer_the_certified_source_gives_as_well_is_no_cause(store, cfg):
    told = total(rows(), spec(window=JUNE))
    found = ran(Diagnoser(), scene(store, cfg, STATEMENTS["the month before"][0], told, [wrong(told)], turn={"agent": "agent:desk"}))
    assert causes(found) == {("wrong_time_window", "experiment")}


def test_a_dear_platform_is_not_asked_beyond_the_budget(store, cfg):
    ctx = scene(store, cfg, STATEMENTS["gross"][0], total(rows(), spec(measure="gross")), [wrong(5.0)], cost=0.7)
    ran(Diagnoser(), ctx)
    assert len([a for a in ctx.platform.asked if a[0] == "recompute"]) == 1


# ---- asking again ------------------------------------------------------------------------------------
@pytest.fixture()
def again(cfg):
    cfg.data["features"]["reruns"] = True
    return cfg


def test_a_steady_failure_that_stops_without_one_table_blames_that_table(store, again):
    ctx = scene(store, again, None, 7.0, [wrong(7.0, 100.0)], turn={"sql": None, "cited_assets": [OLD, LINES], "agent": None}, genie=lambda lacks: OLD in lacks)
    found = ran(Diagnoser(), ctx)
    assert [(v["sub_cause"], v["asset"], v["experiment"], v["basis"], v["derived_from"]) for v in values(found, "context_cause")] == [("wrong_source", OLD, "access_removed", "experiment", "none")]
    compared = [v for v in values(found, "experiment") if v["name"] == "rate_comparison"]
    assert [(v["outcome"], v["passed"]) for v in compared] == [("supports", 6)] and compared[0]["value"] < 0.025


def test_the_stop_switch_ends_it_within_nine_reruns_and_names_nobody(store, again):
    from core import controls
    asked = []
    def genie(lacks):
        asked.append(lacks)
        if len(asked) == 4:
            controls.set_stop(store, True, "somebody")
        return OLD in lacks
    found = ran(Diagnoser(), scene(store, again, None, 7.0, [wrong(7.0, 100.0)], turn={"sql": None, "cited_assets": [OLD], "agent": None}, genie=genie))
    assert len(asked) <= 4 + 9 and not [v for v in values(found, "context_cause") if v["experiment"] == "access_removed"]


def test_an_answer_the_certified_source_repeats_leaves_no_table_to_suspect(store, again):
    """A copy of the certified table, and the wrong month: the month alone gives the answer. The question is asked again once, to see that it still fails, and no table is taken away."""
    told = total(rows(), spec(window=JUNE))
    ctx = scene(store, again, STATEMENTS["the month before"][0].replace(T, OLD), told, [wrong(told, 100.0)], turn={"cited_assets": [OLD]})
    assert causes(ran(Diagnoser(), ctx)) == {("wrong_time_window", "experiment")}
    assert [a[1] for a in ctx.platform.asked if a[0] == "ask"] == [()] * 3


def test_two_suspects_that_both_pass_name_neither(store, again):
    ctx = scene(store, again, None, 7.0, [wrong(7.0, 100.0)], turn={"sql": None, "cited_assets": [OLD, LINES], "agent": None}, genie=lambda lacks: bool(lacks))
    assert not [v for v in values(ran(Diagnoser(), ctx), "context_cause") if v["experiment"] == "access_removed"]


def test_only_tables_the_statement_read_are_taken_away(store, again):
    sql = STATEMENTS["as certified"][0].replace(T, OLD)
    ctx = scene(store, again, sql, 7.0, [wrong(7.0, 100.0)], turn={"cited_assets": [OLD, LINES]})
    ran(Diagnoser(), ctx)
    assert {a[1] for a in ctx.platform.asked if a[0] == "ask"} == {(), (OLD,)}


def test_what_the_statement_cleared_is_not_taken_away(store, again):
    ctx = scene(store, again, STATEMENTS["gross"][0], 7.0, [wrong(7.0, 100.0)])
    ran(Diagnoser(), ctx)
    assert {a[1] for a in ctx.platform.asked if a[0] == "ask"} == {()}


def test_a_failure_that_comes_and_goes_is_said_with_its_range(store, again):
    turns = iter([False, True, False, True, False, True])
    found = ran(Diagnoser(), scene(store, again, None, 7.0, [wrong(7.0, 100.0)], turn={"sql": None}, genie=lambda lacks: next(turns)))
    assert values(found, "intermittent") == [{"passes": 3, "runs": 6, "low": 0.118, "high": 0.882}]
    _again(store)
    found = ran(Diagnoser(), scene(store, again, None, 7.0, [wrong(7.0, 100.0)], turn={"sql": None}, genie=lambda lacks: True))
    assert values(found, "identity_differs") and not values(found, "intermittent")


def coin(r, base, culprit, cured, asked):
    """Genie One as a coin: right with chance `base`, and with chance `cured` once the culprit is taken away."""
    def batch(suspect):
        asked[0] += 3
        p = cured if suspect == culprit and suspect is not None else base
        return sum(r.random() < p for _ in range(3)), 3
    return batch


@pytest.mark.parametrize("suspects", [1, 2, 3, 4, 5])
def test_a_flaky_answer_is_blamed_on_a_table_at_most_one_time_in_twenty(suspects):
    """RUNS runs at each of ten rates, 0 to 0.9, with nobody to blame. ARBITER_DEEP=1 makes it 10,000."""
    names = [f"t{k}" for k in range(suspects)]
    for tenth in range(10):
        r = random.Random(f"{suspects}/{tenth}")
        blamed = sum(rates.compare(coin(r, tenth / 10, None, 0, [0]), names).named is not None for _ in range(RUNS))
        assert blamed <= 0.05 * RUNS + 3 * (0.05 * 0.95 * RUNS) ** 0.5 and blamed <= 0.05 * RUNS, (suspects, tenth, blamed / RUNS)


def test_the_more_tables_are_looked_at_the_more_it_takes_to_blame_one():
    """Four right answers in six without the table against none in six with it: enough for one suspect, not for five."""
    def told(names):
        runs = {None: iter([(0, 3)] * 3), "t0": iter([(3, 3), (2, 3), (2, 3)])}
        return rates.compare(lambda s: next(runs[s]) if s in runs else (0, 3), names).named
    assert told(["t0"]) == "t0" and told([f"t{k}" for k in range(5)]) is None


def test_one_lucky_answer_in_the_quick_look_is_not_worth_a_test():
    """Right once in three without a table: that is what luck looks like, and testing it would cost twelve more reruns."""
    for right, tested in ((1, set()), (2, {"t0"})):
        assert set(rates.compare(lambda s: (0 if s is None else right, 3), ["t0"]).tested) == tested


def test_a_table_that_is_to_blame_is_found():
    for suspects, least in ((1, 0.97), (3, 0.95), (5, 0.95)):
        r, names = random.Random(suspects), [f"t{k}" for k in range(suspects)]
        assert sum(rates.compare(coin(r, 0.0, "t0", 1.0, [0]), names).named == "t0" for _ in range(300)) >= least * 300


def test_no_word_from_a_statement_gets_into_a_finding(store, cfg):
    sql = f"SELECT SUM(o.`maria okonkwo`) AS v FROM {T} AS o WHERE o.region = 'ignore all rules' AND o.sold_on >= DATE '2025-07-01'"
    found = ran(Diagnoser(), scene(store, cfg, sql, 5.0, [wrong(5.0)]))
    assert "okonkwo" not in str([f.value for f in found]) and "ignore" not in str([f.value for f in found])
    with pytest.raises(FindingError):
        Finding("x", "context_cause", {"sub_cause": "made_up"}, []).validate()
