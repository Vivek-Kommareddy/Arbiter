"""What Forensic may call clear, different or unclear: the question the holds rest on."""
from datetime import date

import pytest

from agents.forensic.agent import _told
from core import periods, sqldiff, sqlshape
from core.platform import CertifiedRoute, Interval
from fixtures.foundry import harness
from fixtures.foundry.spec import Scenario

T, AT = "main.sales.orders", "2025-07-31T16:52:00.000Z"
JULY = Interval(date(2025, 7, 1), date(2025, 7, 31))


def parts(sql, route, asked=None, fiscal=None):
    shape = sqlshape.read(sql, AT, "UTC", fiscal)
    found = sqldiff.compare(shape, route)
    sqldiff.by_name(shape, found, asked)
    return {p.part: p for p in _told(found)}


def test_a_ratio_whose_totals_were_not_read_is_no_other_measure():
    route = CertifiedRoute(T, "state", "rate", JULY, {}, time_column="day")
    where = f"FROM {T} WHERE day >= '2025-07-01' AND day < '2025-07-31'"
    ratio = parts(f"SELECT 100.0 * SUM(CASE WHEN state = 'settled' THEN amount ELSE 0 END) / SUM(amount) AS value {where}", route)
    assert ratio["aggregate"].outcome == ratio["measure"].outcome == "cannot_tell"
    other = parts(f"SELECT SUM(fee * 2) AS value {where}", CertifiedRoute(T, "amount", "sum", JULY, {}, time_column="day"))
    assert other["measure"].outcome == "different", "an expression that was read is still another measure"


RATES = ("100.0 * SUM(CASE WHEN state = 'settled' THEN 1 ELSE 0 END) / COUNT(*)", "COUNT_IF(state = 'settled') / NULLIF(COUNT(*), 0)", "100 * AVG(CASE WHEN state = 'settled' THEN 1 ELSE 0 END)",
         "ROUND(100 * AVG(IF(state IN ('settled'), 1, 0)), 2)", "100.0 * COUNT(*) FILTER (WHERE state = 'settled') / COUNT(*)", "COUNT(CASE WHEN state = 'settled' THEN 1 END) / COUNT(1)",
         "100.0 * SUM(CASE WHEN state = 'CLOSED' THEN 1 ELSE 0 END) / COUNT(*)")
NO_RATES = ("SUM(CASE WHEN state = 'settled' THEN amount END) / SUM(amount)", "SUM(CASE WHEN day >= '2025-07-10' THEN 1 ELSE 0 END) / COUNT(*)", "SUM(CASE WHEN state = 'settled' AND region = 'n' THEN 1 ELSE 0 END) / COUNT(*)",
            "COUNT_IF(state = 'settled') / COUNT_IF(region = 'n')", "COUNT_IF(lower(state) = 'settled') / COUNT(*)", "COUNT_IF(state = region) / COUNT(*)", "COUNT(*) / COUNT_IF(state = 'settled')",
            "COUNT_IF(period_state = 'closed') / COUNT(*)")


@pytest.mark.parametrize("sql", RATES)
def test_a_share_of_the_rows_is_read_as_a_rate_whatever_way_it_is_written(sql):
    """What it is a share of is told like any other figure. Which value the certified rate counts is not on record, and that stays open."""
    route = CertifiedRoute(T, "state", "rate", JULY, {"region": "n"}, time_column="day")
    found = parts(f"SELECT {sql} AS value FROM {T} WHERE day >= '2025-07-01' AND day < '2025-07-31' AND region = 'n'", route)
    assert {k: p.outcome for k, p in found.items() if k != "agent"} == {**dict.fromkeys(("source", "aggregate", "window", "filter", "join", "grain", "rows"), "same"), "measure": "cannot_tell"}
    june = parts(f"SELECT {sql} AS value FROM {T} WHERE day >= '2025-06-01' AND day < '2025-07-01' AND region = 'n'", route)
    assert june["window"].outcome == "different" and june["measure"].found == "state"


@pytest.mark.parametrize("sql", NO_RATES)
def test_any_other_division_is_not_called_a_rate(sql):
    shape = sqlshape.read(f"SELECT {sql} AS value FROM {T} WHERE day >= '2025-07-01'", AT, "UTC", None)
    assert [v.aggregate for alts in shape.values for v in alts] == [None] and "several_aggregates" in shape.reasons


def test_a_count_over_a_table_that_only_looks_something_up_counts_the_other_one():
    """`COUNT(*)` names no table. The certified route joins the accounts to look up their class, one row each."""
    route = CertifiedRoute(T, "order_id", "count", JULY, {}, joins=[{"table": "main.sales.accounts", "keys": ["account_id"], "on": ["account_id"], "kind": "many_to_one"}],
                           unique_keys={T: ["order_id"], "main.sales.accounts": ["account_id"]}, time_column="day")
    sql = "SELECT COUNT(*) AS v FROM {} AS o JOIN {} AS a ON a.account_id = o.account_id WHERE o.day >= '2025-07-01' AND o.day < '2025-07-31'"
    copy = parts(sql.format("main.old.orders", "main.sales.accounts"), route)
    assert (copy["source"].outcome, copy["source"].found) == ("different", "main.old.orders") and copy["window"].outcome == "same"
    assert parts(sql.format("main.old.orders", "main.old.returns"), route)["source"].outcome == "cannot_tell", "nothing is known of that table: either may be what is counted"


def test_a_period_asked_for_by_name_and_named_so_in_the_statement_is_the_same_period():
    """Whose fiscal year? The certified route starts it in April and the settings in January: the statement is not at fault."""
    route = CertifiedRoute(T, "amount", "sum", Interval(date(2025, 4, 1), date(2025, 7, 1)), {}, time_column="period")
    sql = f"SELECT SUM(amount) FROM {T} WHERE period = '{{}}'"
    named = periods.spell("last_fiscal_quarter")
    plain = sqldiff.compare(sqlshape.read(sql.format(named), AT, "UTC", 2), route)
    assert next(p for p in plain if p.part == "window").outcome == "different", "the dates alone would accuse it"
    assert parts(sql.format(named), route, "last_fiscal_quarter", 2)["window"].outcome == "same"
    assert parts(sql.format("last_month"), route, "last_fiscal_quarter", 2)["window"].outcome == "different", "another name is another period"


@pytest.mark.parametrize("where,same", [("period = 'last_30_days'", True), ("'last_30_days' = o.period AND state = 'settled'", True), ("period <> 'last_30_days'", False), ("NOT (period = 'last_30_days')", False),
                                        ("period IN ('last_30_days', 'last_month')", False), ("(period = 'last_30_days' OR state = 'settled')", False), ("period = 'last_30_days' AND day >= '2025-07-09'", False),
                                        ("period = 'last_30_days' AND worked_out(state) > 2", False), ("period = 'last_month'", False), ("state = 'settled'", False)])
def test_a_label_is_the_period_only_when_it_alone_sets_it(where, same):
    """Nobody can turn `last_30_days` into dates without the table. It is what was asked for by name, when nothing else is said of any time."""
    route = CertifiedRoute(T, "amount", "sum", Interval(date(2025, 7, 2), date(2025, 8, 1)), {"state": "settled"}, time_column="day", unknown=["filters"])
    shape = sqlshape.read(f"SELECT SUM(amount) FROM {T} AS o WHERE {where}", AT, "UTC", 2)
    found = sqldiff.compare(shape, route)
    quality = sqldiff.by_name(shape, found, "last_30_days")
    assert (next(p for p in found if p.part == "window").outcome == "same") is same and (not same or quality == "exact")


@pytest.mark.parametrize("column", ["shipped", "loaded", "booked", "approved", "ordered_on"])
@pytest.mark.parametrize("says", ["{} >= current_date() - 7", "{} < DATE '2025-07-20'", "{} = '2025-07-20'", "year({}) = 2025", "NOT ({} < DATE '2025-07-20')", "{} BETWEEN '2025-07-03' AND '2025-07-09'"])
def test_a_label_does_not_excuse_a_date_in_a_column_that_is_not_called_one(column, says):
    """What is said of `shipped` shows that it holds dates. The label is then not all that sets the period."""
    route = CertifiedRoute(T, "amount", "sum", Interval(date(2025, 6, 1), date(2025, 7, 1)), {"state": "settled"}, time_column="day")
    read = lambda more: parts(f"SELECT SUM(amount) FROM {T} WHERE period = 'last_month' AND state = 'settled'{more}", route, "last_month")  # noqa: E731
    assert read("")["window"].outcome == "same" and read(" AND " + says.format(column))["window"].outcome == "cannot_tell"


def test_nobody_knows_which_days_a_label_stands_for_on_another_table():
    """On the certified table a label that is kept wrong shows in the figure. No figure can be worked out on the copy."""
    route = CertifiedRoute(T, "amount", "sum", Interval(date(2025, 6, 1), date(2025, 7, 1)), {}, time_column="day")
    sql = "SELECT SUM(amount) FROM {} WHERE {}"
    for where, here, there in (("period = 'last_month'", "same", "cannot_tell"), ("period = 'last_week'", "different", "different"), ("day >= '2025-06-01' AND day < '2025-07-01'", "same", "same")):
        for table, outcome in ((T, here), ("main.old.orders_copy", there)):
            assert parts(sql.format(table, where), route, "last_month")["window"].outcome == outcome, (table, where)
    year = CertifiedRoute(T, "amount", "sum", Interval(date(2025, 4, 1), date(2025, 7, 1)), {}, time_column="day")      # asked for by name, and the settings give that name other days
    copy = parts(sql.format("main.old.orders_copy", "period = 'last_fiscal_quarter'"), year, "last_fiscal_quarter", 2)
    assert copy["window"].outcome == "cannot_tell" and copy["window"].found_window is None


def test_the_ontologys_name_of_the_period_goes_before_the_conversations(store, cfg):
    """Both name the period, and the certified route was worked out from the ontology's."""
    from agents.forensic.agent import Forensic
    from core.platform import Asked, QuestionContext
    from tests.investigators.test_b2_figures import JULY as THEIRS, QUESTION, T as TABLE, ran, scene, values
    sql = f"SELECT SUM(o.net) AS v FROM {TABLE} AS o WHERE o.period = 'last_30_days' AND o.status = 'paid' AND o.region = 'north'"
    context = QuestionContext("net_sales", has_definition_page=True, window="last_30_days", variants=[])
    found = ran(Forensic(), scene(store, cfg, sql, 5.0, context=context, follow=Asked(QUESTION, window="last_month")))
    window = next(v for v in values(found, "sql_part") if v["part"] == "window")
    assert (window["outcome"], window["found_start"]) == ("same", THEIRS.start.isoformat()) and values(found, "sql_diff")[0]["expected_window"] == "last_30_days"


def test_a_period_asked_for_by_name_does_not_make_up_for_anything_else_that_was_not_read():
    route = CertifiedRoute(T, "amount", "sum", Interval(date(2025, 7, 2), date(2025, 8, 1)), {"state": "settled"}, time_column="day", unknown=["filters"])
    for what, quality in (("SUM(amount)", "exact"), ("SUM(my_rule(amount))", "partial"), ("MAX_BY(amount, day)", "partial")):
        shape = sqlshape.read(f"SELECT {what} FROM {T} AS o WHERE period = 'last_30_days'", AT, "UTC", 2)
        assert sqldiff.by_name(shape, sqldiff.compare(shape, route), "last_30_days") == quality, (shape.reasons, shape.quality)


def test_a_label_counts_on_the_table_that_is_counted_and_on_no_other():
    """`COUNT(*)` over a join names no table: the label is on one of the two that may be counted. On a table that is only looked up it says nothing."""
    sql = "SELECT {} AS v FROM main.sales.orders AS o JOIN main.sales.accounts AS a ON a.account_id = o.account_id WHERE {}.period = 'last_30_days'"
    for what, where, named in (("COUNT(*)", "o", True), ("SUM(o.amount)", "o", True), ("SUM(o.amount)", "a", False)):
        assert sqldiff.names_period(sqlshape.read(sql.format(what, where), AT, "UTC", 2), "last_30_days") is named, (what, where)


@pytest.mark.parametrize("faults,kind", [((), "none"), ((("window", "previous"),), "window"), ((("filter", "other_segment"),), "segment")])
def test_a_plain_total_is_no_breakdown_so_a_clean_statement_can_be_called_clean(faults, kind):
    s = Scenario.from_json({"faults": [list(f) for f in faults], "segment": "region"})
    r = harness.run(s, keep=True)
    store = r.detail["store"]
    diff = [f["value"] for f in store.select("findings", {"claim": "sql_diff"})]
    store._db.close()
    assert diff and diff[0]["kind"] == kind and diff[0]["quality"] == "exact"


def test_what_the_statement_leaves_in_doubt_is_told_apart_from_what_the_route_does_not_say():
    """Both read `cannot_tell`. Only the first is a doubt about this case, and only its `relation` says so."""
    route = CertifiedRoute(T, "amount", "sum", JULY, {}, time_column="day")
    july = "day >= '2025-07-01' AND day < '2025-07-31'"
    may_be = parts(f"SELECT SUM(amount) FROM {T} WHERE {july} AND is_last_month = true", route)["filter"]
    assert (may_be.outcome, may_be.relation) == ("cannot_tell", "extra")
    two = parts(f"SELECT SUM(amount) AS a, SUM(CASE WHEN region = 'west' THEN amount END) AS b FROM {T} WHERE {july}", route)["filter"]
    assert (two.outcome, two.why, two.relation) == ("cannot_tell", "several_figures", "other")
    route.unknown = ["filters"]
    for more in ("", " AND region = 'west'"):
        silent = parts(f"SELECT SUM(amount) FROM {T} WHERE {july}{more}", route)["filter"]
        assert (silent.outcome, silent.relation) == ("cannot_tell", "none")
