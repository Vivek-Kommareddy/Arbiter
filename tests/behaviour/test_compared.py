"""A statement against the certified route, one slip at a time. The route is the one of a small shop: net revenue of the west in
November, off `orders.amount`. Each line is a statement a person could have got, and what may be said of it."""
import random
from datetime import date, timedelta

import pytest

from core import periods, sqldiff, sqlshape
from core.platform import CertifiedRoute, Interval

ORDERS, CUSTOMERS, LINES = "main.sales.orders", "main.crm.customers", "main.sales.lines"
TODAY = date(2026, 12, 15)
AT = f"{TODAY}T10:00:00Z"
NOV = Interval(date(2026, 11, 1), date(2026, 12, 1))
IN_NOV = "order_date >= '2026-11-01' AND order_date < '2026-12-01'"


def route(**more) -> CertifiedRoute:
    return CertifiedRoute(**{"source": ORDERS, "measure": "amount", "aggregate": "sum", "window": NOV, "filters": {"region": "west"}, "time_column": "order_date", "unique_keys": {ORDERS: ["order_id"], LINES: ["order_id", "line_no"]},
                             "joins": [{"table": CUSTOMERS, "keys": ["customer_id"], "on": ["customer_id"], "optional": True}], **more})


def told(sql: str, r: CertifiedRoute | None = None, **kw) -> dict:
    """{part: (outcome, relation, why)} of every part that is not simply the same. A part told twice is a list."""
    out: dict = {}
    for p in sqldiff.compare(sqlshape.read(sql, AT), r or route(), **kw):
        if p.part != "agent" and p.outcome != "same":
            out.setdefault(p.part, []).append((p.outcome, p.relation, p.why))
    return {k: v[0] if len(v) == 1 else v for k, v in out.items()}


def statement(what="SUM(amount)", source=ORDERS, when=IN_NOV, where="region = 'west'", rest="") -> str:
    return f"SELECT {what} FROM {source} WHERE {' AND '.join(x for x in (when, where) if x) or '1 = 1'} {rest}"


def test_the_certified_statement_differs_in_nothing():
    assert told(statement()) == {} and sqldiff.headline(sqldiff.compare(sqlshape.read(statement(), AT), route())) == "none"


# ---- the period ------------------------------------------------------------------------------------------
def _days(a, b):
    return set(range((a or date(1970, 1, 1)).toordinal(), (b or date(2100, 1, 1)).toordinal()))


def expected_of(a, b, want: Interval) -> str:
    """The words for two periods, worked out on sets of days. None is no start, or no end."""
    got, all_ = _days(a, b), _days(want.start, want.end)
    if got == all_:
        return "same"
    past = _days(None, TODAY)
    if (got ^ all_).isdisjoint(past):
        return "future"
    if a is None and b is None:
        return "missing"
    if a is None or b is None:
        return "unbounded"
    if max(abs((a - want.start).days), abs((b - want.end).days)) <= 1:
        return "off_by_one_day"
    return "wider" if got > all_ else "narrower" if got < all_ else "shifted"


def test_a_period_is_named_by_how_it_lies_to_the_certified_one():
    rng, seen = random.Random(4), set()
    want = [NOV, Interval(date(2026, 12, 1), date(2027, 1, 1)), Interval(date(2026, 10, 1), date(2027, 1, 1)), Interval(date(2026, 12, 14), date(2026, 12, 15)), Interval(date(2026, 12, 14), date(2026, 12, 16))]
    cases = [(w, w.start + timedelta(days=i), w.end + timedelta(days=j)) for w in want for i in (-2, -1, 0, 1, 2) for j in (-2, -1, 0, 1, 2)] + [(w, None, None) for w in want]
    cases += [(w, *rng.choice([(None, w.end), (w.start, None), (None, w.start), (w.start - timedelta(days=rng.randrange(40)), w.end + timedelta(days=rng.randrange(40)))])) for w in want * 30]
    for w, a, b in cases:
        if a and b and a >= b:
            continue
        when = " AND ".join([*([f"order_date >= '{a}'"] if a else []), *([f"order_date < '{b}'"] if b else [])])
        sql = statement(when=when)
        want_ = expected_of(a, b, w)
        seen.add(want_)
        assert told(sql, route(window=w)).get("window") == {"same": None, "future": ("cannot_tell", "none", "future")}.get(want_, ("different", want_, None)), (w, sql)
    assert seen == {"same", "future", "missing", "unbounded", "off_by_one_day", "wider", "narrower", "shifted"}


@pytest.mark.parametrize("when, window", [
    (f"NOT ({IN_NOV})", ("different", "negated", None)), ("order_date >= '2026-11-01' AND order_date < '2026-11-01'", ("different", "other", None)),
    ("order_ts >= '2026-11-01' AND order_ts <= '2026-11-30 23:59:59'", None), ("order_ts >= '2026-11-01' AND order_ts <= '2026-11-30 12:00:00'", ("cannot_tell", "none", "date_or_timestamp")),
    ("order_ts >= '2026-11-01' AND order_ts <= '2026-11-30'", ("cannot_tell", "none", "date_or_timestamp")), ("order_ts >= '2026-10-01' AND order_ts <= '2026-10-31'", ("different", "shifted", None)),
    ("ship_date >= '2026-11-01' AND ship_date < '2026-12-01'", ("cannot_tell", "none", "other_date_column")), ("fiscal_month = '2026-11'", ("cannot_tell", "none", "fiscal_calendar")), ("month = '2026-11'", None),
    ("order_date IN ('2026-11-01', '2026-11-05')", ("different", "narrower", None)), ("order_date IN ('2026-10-01', '2026-11-05')", ("different", "other", None)),
    ("order_date >= '2026-10-01' AND order_date < '2026-12-01' AND is_last_month", ("cannot_tell", "none", "may_be_in_a_condition")), ("is_last_month", ("cannot_tell", "none", "may_be_in_a_condition")),
    ("order_date >= '2026-10-01' AND order_date < '2026-11-15' AND is_last_month", ("cannot_tell", "none", "may_be_in_a_condition")), ("", ("different", "missing", None))])
def test_a_period_that_cannot_be_placed_is_said_to_be_open(when, window):
    assert told(statement(when=when)).get("window") == window


def test_the_route_has_to_say_which_date_the_period_is_on():
    assert told(statement(), route(time_column=None))["window"] == ("cannot_tell", "none", "date_column_not_stated")
    assert told(statement(when="month = '2026-11'"), route(time_column=None)) == {}, "a column named for nothing but time needs no word"
    assert told(statement(when="order_date >= '2026-10-01' AND order_date < '2026-11-01'"), route(time_column=None))["window"][0] == "different", "another month is another month on any date"
    assert told(statement(when=""), route(window=None)).get("window") == ("cannot_tell", "none", "not_stated") and told(statement(), route(window=None))["window"][2] == "not_known" == told(statement(), route(unknown=["window"]))["window"][2]


@pytest.mark.parametrize("column, shown", [("order_date", True), ("ship_date", True), ("treatment_date", False)])
def test_the_dates_of_a_column_that_may_be_a_persons_are_not_shown(column, shown):
    when = f"{column} >= '2026-10-01' AND {column} < '2026-11-01'"
    parts = {p.part: p for p in sqldiff.compare(sqlshape.read(statement(when=when), AT), route())}
    assert parts["window"].found_window == (Interval(date(2026, 10, 1), date(2026, 11, 1)) if shown else None) and parts["window"].expected_window == NOV
    stated = {p.part: p for p in sqldiff.compare(sqlshape.read(statement(when=when), AT), route(time_column=column))}
    assert stated["window"].found_window is not None, "the route names it itself"


def test_a_period_goes_by_the_name_it_was_asked_for():
    labelled = lambda p, **kw: sqlshape.read(statement(when=p, **kw), AT)  # noqa: E731
    quarter = Interval(date(2026, 7, 1), date(2026, 10, 1))
    shape = labelled("period = 'last quarter'")
    assert sqldiff.names_period(shape, "last_quarter") and sqldiff.names_period(shape, "Last Quarter") and not any(sqldiff.names_period(shape, x) for x in ("this_quarter", None, ""))
    assert not sqldiff.names_period(labelled("period = 'the good days'"), "the good days") and not sqldiff.names_period(labelled("period = 'last quarter' AND order_date > '2026-07-04'"), "last_quarter")
    for name, asked, quality, outcome in (("last 30 days", "last_30_days", "exact", ("same", "none", None)), ("last 30 days", "last_quarter", "partial", ("cannot_tell", "none", "unknown_period")), ("this quarter", "last_quarter", "exact", ("different", "shifted", None))):
        s = labelled(f"period = '{name}'")
        parts = sqldiff.compare(s, route(window=quarter))
        assert sqldiff.by_name(s, parts, asked) == quality and [(p.outcome, p.relation, p.why) for p in parts if p.part == "window"] == [outcome], name
    other = labelled("period = 'last quarter'", source="main.sales.orders_raw")
    for asked in ("last_quarter", "ytd"):
        parts = sqldiff.compare(other, route(window=quarter))
        sqldiff.by_name(other, parts, asked)
        assert [(p.outcome, p.relation, p.why) for p in parts if p.part == "window"] == [("cannot_tell", "other", "label_of_another_table")], "nobody knows which days another table calls by that name"


# ---- what is added up, and where ---------------------------------------------------------------------------
@pytest.mark.parametrize("what, say", [
    ("SUM(net)", {"measure": ("different", "other", None)}), ("AVG(amount)", {"aggregate": ("different", "other", None)}), ("SUM(amount) / 1000", {}), ("SUM(amount) / 1000000", {}), ("SUM(amount) / 1e9", {}), ("SUM(amount) / 1e12", {}),
    ("SUM(amount) / 100", {"measure": ("cannot_tell", "none", "scaled")}), ("SUM(amount) * 1000", {"measure": ("cannot_tell", "none", "scaled")}), ("SUM(amount) / 10", {"measure": ("cannot_tell", "none", "scaled")}),
    ("SUM(amount * 2)", {"measure": ("cannot_tell", "none", "same_columns")}), ("SUM(amount - discount)", {"measure": ("different", "other", None)}), ("MEDIAN(amount)", {"aggregate": ("different", "other", None)}), ("SUM(DISTINCT amount)", {"aggregate": ("different", "other", None)}),
    ("COUNT(*)", {"measure": ("different", "other", None), "aggregate": ("different", "other", None)}), ("ROUND(SUM(amount))", {}), ("amount", {"aggregate": ("cannot_tell", "none", "no_aggregate")}),
    ("ROUND(SUM(net) / 1e9)", {"measure": ("different", "other", None)}), ("ROUND(SUM(amount) / 1e9)", {"measure": ("cannot_tell", "none", "rounded")}), ("stddev(amount)", {"aggregate": ("different", "other", None)})])
def test_what_is_added_up(what, say):
    assert told(statement(what)) == say


@pytest.mark.parametrize("wanted, what, say", [
    ("count_distinct", "approx_count_distinct(amount)", "near_aggregate"), ("approx_count_distinct", "COUNT(DISTINCT amount)", "near_aggregate"), ("first", "last(amount)", "near_aggregate"), ("any_value", "first(amount)", "near_aggregate"), ("last", "any_value(amount)", "near_aggregate"),
    ("median", "percentile_cont(0.9) WITHIN GROUP (ORDER BY amount)", "near_aggregate"), ("measure", "SUM(amount)", "near_aggregate"), ("sum", "MEASURE(amount)", None), ("mean", "AVG(amount)", None), ("average", "AVG(amount)", None), ("count distinct", "COUNT(DISTINCT amount)", None),
    ("any_value", "SUM(amount)", "different"), ("median", "first(amount)", "different"), (None, "SUM(amount)", "not_known")])
def test_two_ways_to_add_up_that_may_give_one_figure(wanted, what, say):
    got = told(statement(what), route(aggregate=wanted)).get("aggregate")
    assert got == (None if say is None else ("different", "other", None) if say == "different" else ("cannot_tell", "none", say))


def test_the_route_may_write_its_measure_as_an_expression():
    r = route(measure="SUM(amount - discount)", aggregate=None)
    assert told(statement("SUM(amount - discount)"), r) == {} and told(statement("AVG(amount - discount)"), r)["aggregate"][0] == "different" and told(statement("SUM(amount)"), r)["measure"][0] == "different"
    assert told(statement(), route(unknown=["measure"]))["measure"][2] == "not_known" and told(statement(), route(unknown=["aggregate"]))["aggregate"][2] == "not_known"
    assert told(statement("SUM(amount) AS net_revenue"), route(measure="net_revenue"))["measure"][2] == "renamed" and told(statement("SUM(amount) AS gross"), route(measure="net_revenue"))["measure"][0] == "different"
    assert told(statement("SUM(amount) / COUNT(*)"), route(aggregate="rate_of_return"))["measure"][2] == "several_aggregates"


@pytest.mark.parametrize("measure, what, say", [
    ("*", "COUNT(*)", {}), ("*", "COUNT(order_id)", {}), ("*", "COUNT(DISTINCT order_id)", {}), ("order_id", "COUNT(*)", {}), (None, "COUNT(*)", {}), ("*", "COUNT(DISTINCT order_id, region)", {}),
    ("*", "COUNT(customer_id)", {"measure": ("cannot_tell", "none", "may_skip_empty_rows")}), ("*", "COUNT(DISTINCT customer_id)", {"measure": ("different", "other", None), "aggregate": ("different", "other", None)}), ("customer_id", "COUNT(order_id)", {"measure": ("different", "other", None)})])
def test_rows_and_what_identifies_a_row_are_one_count(measure, what, say):
    assert told(statement(what), route(measure=measure, aggregate="count")) == say
    if what != "COUNT(*)" and "," not in what and measure == "*":
        silent = told(statement(what), route(measure=measure, aggregate="count", unique_keys={}))
        assert silent["measure"][0] == "cannot_tell", "nobody says what identifies a row"


@pytest.mark.parametrize("source, say", [
    ("sales.orders", {}), ("orders", {}), ("MAIN.Sales.ORDERS", {}), ("main.sales.orders_raw", ("different", "other", None)), ("dev.sales.orders", ("different", "other", None)),
    ("(SELECT amount, region, order_date FROM main.sales.orders UNION ALL SELECT amount, region, order_date FROM main.sales.returns) t", ("different", "extra", None))])
def test_where_the_figure_comes_from(source, say):
    got = told(statement(source=source))
    assert got.get("source", {}) == say
    if say:
        assert got.get("measure", ("cannot_tell", "none", "other_source")) == ("cannot_tell", "none", "other_source"), "a column of another table proves nothing by its name"
        assert sqldiff.headline(sqldiff.compare(sqlshape.read(statement(source=source), AT), route())) == "source"
    assert told(statement(source=source), route(source=None))["source"][2] == "not_known" == told(statement(source=source), route(unknown=["source"]))["source"][2]


# ---- conditions ---------------------------------------------------------------------------------------------
@pytest.mark.parametrize("where, say", [
    ("region = 'east'", ("different", "other", "value")), ("region IN ('west', 'east')", ("different", "wider", "value")), ("region <> 'west'", ("different", "negated", "value")), ("region NOT IN ('east', 'north')", ("cannot_tell", "none", "may_change_nothing")), ("", ("different", "missing", None)),
    ("region = 'WEST'", ("cannot_tell", "none", "spelling")), ("region = 'w'", ("cannot_tell", "none", "spelling")), ("lower(region) = 'west'", None), ("region LIKE 'we%'", ("cannot_tell", "none", "spelling")), ("area = 'west'", ("cannot_tell", "none", "other_column")),
    ("region = 'west' AND status = 'paid'", ("different", "extra", None)), ("region = 'west' AND status <> 'void'", ("different", "extra", None)), ("region = 'west' AND status IS NOT NULL", ("cannot_tell", "none", "may_change_nothing")), ("region = 'west' AND status IS NULL", ("different", "extra", None)),
    ("region = 'west' AND amount IS NOT NULL", None), ("region = 'west' AND amount <> 0", None), ("region = 'west' AND amount > 0", ("different", "extra", None)), ("region = 'west' AND order_date IS NOT NULL", None), ("region = 'west' AND ship_date IS NOT NULL", ("cannot_tell", "none", "may_change_nothing")),
    ("region = 'west' AND status LIKE 'p%'", ("cannot_tell", "none", "may_change_nothing")), ("(region = 'west' OR status = 'paid')", ("cannot_tell", "none", "spelling")), ("region = 'west' AND some_fn(status) = 1", ("cannot_tell", "none", "unknown_function")),
    ("region = 'west' AND reporting_cycle = 3", ("cannot_tell", "none", "may_be_the_period"))])
def test_what_is_kept_and_left_out(where, say):
    assert told(statement(where=where)).get("filter") == say


def test_several_values_are_kept_together():
    two = route(filters={"region": ["west", "east"]})
    says = {"region IN ('west', 'east')": None, "region IN ('east', 'west', 'north')": ("different", "wider", "value"), "region = 'west'": ("different", "narrower", "value"), "region = 'north'": ("different", "other", "value"), "region IN ('west', 'EAST')": ("cannot_tell", "none", "spelling")}
    assert {w: told(statement(where=w), two).get("filter") for w in says} == says
    for kind in (tuple, set, frozenset):
        assert told(statement(where="region IN ('west', 'east')"), route(filters={"region": kind(["west", "east"])})) == {}


@pytest.mark.parametrize("where, say", [
    ("region = 'west'", ("cannot_tell", "none", "segment_column_not_stated")), ("region = 'east'", ("different", "other", "segment")), ("region <> 'west'", ("different", "negated", "segment")), ("region IN ('west', 'east')", ("different", "wider", "segment")),
    ("region = 'WEST'", ("cannot_tell", "none", "segment")), ("", ("different", "missing", "segment")), ("status LIKE 'we%'", [("cannot_tell", "none", "condition_not_compared"), ("cannot_tell", "none", "may_change_nothing")]),
    ("region = 'east' AND status = 'paid'", [("different", "missing", "segment"), ("different", "extra", None), ("different", "extra", None)]), ("amount = 7", ("cannot_tell", "none", "segment"))])
def test_a_segment_without_a_column(where, say):
    assert told(statement(where=where), route(filters={}, segment="west")).get("filter") == say
    headline = sqldiff.headline(sqldiff.compare(sqlshape.read(statement(where=where), AT), route(filters={}, segment="west")))
    first = say if isinstance(say, tuple) else say[0]
    assert headline == ("unclear" if first[0] == "cannot_tell" else "segment"), where


def test_a_segment_that_the_conditions_name_is_looked_for_there():
    r = route(segment="west")
    assert told(statement(), r) == {} and told(statement(where="region = 'east'"), r)["filter"] == ("different", "other", "segment") and told(statement(where=""), r)["filter"] == ("different", "missing", "segment")
    assert sqldiff.headline(sqldiff.compare(sqlshape.read(statement(where=""), AT), route())) == "missing_filter" and sqldiff.headline(sqldiff.compare(sqlshape.read(statement(where="region = 'west' AND status = 'paid'"), AT), route())) == "extra_filter"


def test_what_the_route_does_not_say_of_its_conditions_is_not_held_against_a_statement():
    for silent in ("filters", "segment"):
        r = route(filters={}, unknown=[silent])
        assert told(statement(where=""), r)["filter"] == ("cannot_tell", "none", "not_known") == told(statement(), r)["filter"]
    known = route(unknown=["filters"])
    assert told(statement(where="region = 'east'"), known)["filter"] == [("different", "other", "value"), ("cannot_tell", "none", "not_known")]


def test_what_a_view_keeps_by_itself_may_be_said_again():
    r = route(filters={}, already={"status": "paid", "region": None})
    says = {"": None, "status = 'paid'": None, "status IN ('paid', 'open')": None, "status IS NOT NULL": None, "status <> 'void'": None, "status <> 'paid'": ("different", "extra", None), "status = 'open'": ("different", "extra", None), "status = 'PAID'": ("cannot_tell", "none", "may_change_nothing"), "region = 'west'": ("cannot_tell", "none", "may_change_nothing")}
    assert {w: told(statement(where=w), r).get("filter") for w in says} == says
    asked = route(filters={"status": "paid"}, already={"status": "paid"})
    assert told(statement(where=""), asked) == {} and told(statement(where=""), route(filters={"status": "open"}, already={"status": "paid"}))["filter"] == ("cannot_tell", "none", "the_view_may_apply_it") == told(statement(where=""), route(filters={"status": "paid"}, already={"status": None}))["filter"]


# ---- joins, groups, rows -----------------------------------------------------------------------------------
JOIN = f"{ORDERS} o {{}} JOIN {{}} c ON {{}}"


def joined(table=CUSTOMERS, on="o.customer_id = c.customer_id", how="", what="SUM(o.amount)", where="o.region = 'west'") -> str:
    return statement(what, JOIN.format(how, table, on), IN_NOV.replace("order_date", "o.order_date"), where)


@pytest.mark.parametrize("sql, say", [
    (joined(), None), (joined(how="LEFT"), None), (joined(on="o.ship_to = c.customer_id"), ("cannot_tell", "extra", "other_join_key")), (joined(on="o.ship_to = c.customer_id", how="LEFT"), None), (joined(on="o.customer_id = c.region_id"), ("cannot_tell", "fan_out_possible", "key_not_known")),
    (joined(on="o.customer_id = c.customer_id AND o.region = c.region"), ("cannot_tell", "extra", "other_join_key")), (joined(LINES, "o.order_id = c.order_id"), ("different", "fan_out", None)), (joined(LINES, "o.order_id = c.order_id", "LEFT"), ("different", "fan_out", None)),
    (joined(LINES, "o.order_id = c.order_id", what="MAX(o.amount)"), ("cannot_tell", "extra", "may_drop_rows")), (joined(LINES, "o.order_id = c.order_id", "LEFT", what="MAX(o.amount)"), None), (joined(LINES, "o.order_id = c.order_id", "LEFT", what="COUNT(DISTINCT o.amount)"), None),
    (joined(LINES, "o.order_id = c.order_id AND c.line_no = 1", "LEFT"), None), (joined(LINES, "o.order_id = c.order_id AND c.line_no = 1"), None), (joined("main.x.y"), ("cannot_tell", "fan_out_possible", "key_not_known")),
    (joined(on="o.customer_id > c.customer_id"), ("cannot_tell", "fan_out_possible", "join_condition")), (joined(how="FULL"), ("cannot_tell", "fan_out_possible", "full_join"))])
def test_what_a_join_does_to_the_rows(sql, say):
    assert told(sql).get("join") == say


def test_a_join_is_judged_by_what_is_known_of_the_key():
    plain = route(joins=[], unique_keys={})
    for rows, say in ((1, ("cannot_tell", "extra", "may_drop_rows")), (3, ("different", "fan_out", None)), (None, ("cannot_tell", "fan_out_possible", "key_not_known"))):
        assert told(joined(), plain, repeats={(CUSTOMERS, ("customer_id",)): rows})["join"] == say
    assert told(joined(how="LEFT"), plain, repeats={(CUSTOMERS, ("customer_id",)): 1}) == {} and told(joined(how="LEFT"), plain, repeats={(CUSTOMERS, ("other_id",)): 3})["join"][1] == "fan_out_possible"
    for keys, say in ((["customer_id"], {}), ([["customer_id"], ["tax_no"]], {}), (["customer_id", "valid_from"], {"join": ("different", "fan_out", None)}), ([["tax_no"]], {"join": ("cannot_tell", "fan_out_possible", "key_not_known")}), ([], {"join": ("cannot_tell", "fan_out_possible", "key_not_known")})):
        assert told(joined(how="LEFT"), route(joins=[], unique_keys={CUSTOMERS: keys})) == say, keys
    version = joined(how="LEFT", on="o.customer_id = c.customer_id AND c.is_current = true")
    assert told(version, route(joins=[], unique_keys={CUSTOMERS: ["customer_id", "valid_from"]}))["join"] in (("cannot_tell", "fan_out_possible", "key_not_known"), ("different", "fan_out", None))


def test_a_join_the_certified_figure_makes_must_be_there():
    must = route(joins=[{"table": CUSTOMERS, "keys": ["customer_id"], "on": ["customer_id"]}])
    assert told(statement(), must)["join"] == ("cannot_tell", "none", "certified_join_left_out") and told(joined(), must) == {} and told(joined(how="LEFT"), must)["join"] == ("cannot_tell", "extra", "may_keep_more_rows")
    left = route(joins=[{"table": CUSTOMERS, "keys": ["customer_id"], "on": ["customer_id"], "kind": "left"}])
    assert told(joined(how="LEFT"), left) == {} and told(statement(), route(joins=[CUSTOMERS]))["join"][2] == "certified_join_left_out"


@pytest.mark.parametrize("column, key, table, same", [("customer_id", "id", "a.customers", True), ("customer_id", "customer_id", "a.customers", True), ("id", "id", "a.customers", False), ("order_id", "id", "a.customers", False), ("parent_customer_id", "id", "a.customers", False),
                                                      ("company_key", "company_sk", "a.dim_companies", True), ("company_id", "id", "a.dim_companies", True), ("country_code", "id", "a.ref_country_lookup", True)])
def test_a_key_leads_to_the_table_it_is_named_for(column, key, table, same):
    r = route(joins=[{"table": table, "keys": [key], "optional": True}])
    assert (told(joined(table, f"o.{column} = c.{key}"), r) == {}) is same


@pytest.mark.parametrize("rest, what, say", [
    ("GROUP BY region", "SUM(amount)", {}), ("GROUP BY status", "SUM(amount)", {"grain": ("different", "extra", None)}), ("GROUP BY order_date", "SUM(amount)", {"grain": ("different", "extra", None)}), ("GROUP BY date_trunc('MONTH', order_date)", "SUM(amount)", {}), ("GROUP BY year(order_date)", "SUM(amount)", {}),
    ("GROUP BY ROLLUP (region)", "SUM(amount)", {"grain": ("cannot_tell", "none", "grouping_sets")}), ("HAVING COUNT(*) > 5", "SUM(amount)", {"rows": ("cannot_tell", "none", "having")}), ("LIMIT 5", "SUM(amount)", {}), ("GROUP BY status LIMIT 1", "SUM(amount)", {"grain": ("different", "extra", None), "rows": ("cannot_tell", "none", "top")})])
def test_what_the_figure_is_split_by(rest, what, say):
    assert told(statement(what, rest=rest)) == say
    if "grain" in say and say["grain"][0] == "different":
        assert told(statement(what, rest=rest), route(unknown=["grain"]))["grain"] == ("cannot_tell", "none", "not_known")


@pytest.mark.parametrize("n, say", [(1, ("different", "narrower", None)), (1000, ("different", "narrower", None)), (1001, ("cannot_tell", "none", "limit")), (0, ("cannot_tell", "none", "limit"))])
def test_a_figure_over_the_first_rows_only(n, say):
    part = f"(SELECT * FROM {ORDERS} LIMIT {n}) t"
    assert told(statement(source=part)).get("rows") == say
    assert told(statement(source=f"{ORDERS} TABLESAMPLE (10 PERCENT)"))["rows"] == ("different", "narrower", None)
    twice = f"(SELECT amount, region, order_date FROM {ORDERS} UNION ALL SELECT amount, region, order_date FROM {ORDERS}) t"
    assert told(statement(source=twice))["rows"] == ("different", "fan_out", None) and sqldiff.headline(sqldiff.compare(sqlshape.read(statement(source=twice), AT), route())) == "fan_out"


# ---- the view and the table under it -------------------------------------------------------------------------
def test_a_statement_is_held_against_the_side_it_reads():
    under = CertifiedRoute(ORDERS, "amount", "sum", NOV, {"region": "west", "status": "paid"}, time_column="order_date", unique_keys={ORDERS: ["order_id"]})
    r = route(source="main.gold.revenue", measure="net_revenue", aggregate="measure", base=ORDERS, on_base=under, already={"status": "paid"}, joins=[], unknown=["joins"])
    assert told(statement("MEASURE(net_revenue)", "main.gold.revenue"), r) == {} and told(statement(where="region = 'west' AND status = 'paid'"), r) == {}
    assert told(statement(), r)["filter"] == ("different", "missing", None), "the view adds a condition that the table does not"
    third = told(statement(source="main.sales.copy"), r)
    assert third["source"] == ("different", "other", None) and third["filter"] == ("different", "missing", None)
    bare = route(source="main.gold.revenue", measure="net_revenue", aggregate="measure", base=ORDERS, already={"status": "paid"}, joins=[])
    got = told(statement(), bare)
    assert got["measure"][2] == got["aggregate"][2] == "not_known" and "source" not in got, "nobody wrote down how the view is worked out"


def test_every_part_is_answered_and_the_agent_by_its_name():
    parts = sqldiff.compare(sqlshape.read(statement(), AT), route(agent="Finance Space"), agent="finance  space")
    assert [p.part for p in parts] == list(sqldiff.PARTS) and parts[-1].outcome == "same"
    assert sqldiff.compare(sqlshape.read(statement(), AT), route(agent="finance"), agent="sales")[-1].outcome == "different"
    for agent, why in ((None, "not_read"), ("x", "not_stated")):
        last = sqldiff.compare(sqlshape.read(statement(), AT), route(agent="finance" if agent is None else None), agent=agent)[-1]
        assert (last.outcome, last.why) == ("cannot_tell", why)
    for sql, r, why in ((statement(), None, "no_route"), ("DELETE FROM t", route(), "not_read")):
        parts = sqldiff.compare(sqlshape.read(sql, AT), r)
        assert {p.outcome for p in parts} == {"cannot_tell"} and {p.why for p in parts[:-1]} == {why} and sqldiff.headline(parts) == "unclear"


def test_two_figures_in_one_statement_are_told_only_where_they_agree():
    got = told(statement("SUM(amount), SUM(net)"))
    assert got == {"measure": ("cannot_tell", "none", "several_figures")} and told(statement("SUM(amount), SUM(amount) / 1000")) == {}
    assert told(statement("SUM(net), SUM(net)", when="order_date = '2026-11-01'"))["window"] == ("different", "narrower", None)


def test_the_headline_is_the_leading_difference():
    head = lambda sql: sqldiff.headline(sqldiff.compare(sqlshape.read(sql, AT), route(agent="a"), agent="a"))  # noqa: E731
    assert head(statement("AVG(net)", when="", where="", rest="GROUP BY status")) == "measure" and head(statement("AVG(amount)", when="")) == "aggregate" and head(statement(when="", where="")) == "window" and head(statement(where="", rest="GROUP BY status")) == "missing_filter"
    assert head(joined(LINES, "o.order_id = c.order_id") + " GROUP BY status") == "fan_out" and head(statement(rest="GROUP BY status")) == "grain" and head(statement(source=f"(SELECT * FROM {ORDERS} LIMIT 5) t")) == "partial_rows"
    assert sqldiff.headline([]) == "unclear" and periods.as_interval(periods.of(NOV)) == NOV
