"""What an admin certified, the one query built over it, and what is read from a question, a view and an ontology reply."""
import sqlite3
from datetime import date

import pytest

from core import certified as c
from core.config import Config
from core.platform import Interval, RecomputeSpec

NOV = Interval(date(2026, 11, 1), date(2026, 12, 1))
VIEW, ORDERS, LINES = "main.gold.revenue", "main.sales.orders", "main.sales.lines"


def cfg(views=None, sources=None, **more):
    return Config({"endpoints": {"verifier_metric_views": views or {}}, "verify": {"certified_sources": sources or {}}, **more})


# ---- names ------------------------------------------------------------------------------------------------
def test_names_that_may_stand_in_a_statement():
    assert all(map(c.is_table, ("a.b.c", "main.sales-eu.orders_2", "1a.b.c", "a" * 127 + ".b.c"))) and not any(map(c.is_table, ("a.b", "a.b.c.d", "a.b.c;", "a b.c.d", "a..c", "-a.b.c", "a" * 128 + ".b.c", None, 5, "a.b.c\n", "a.`b`.c")))
    assert all(map(c.is_column, ("a", "_x1", "a" * 127))) and not any(map(c.is_column, ("1a", "a-b", "a.b", "", "a" * 128, None, 5, "a ")))
    assert all(map(c.is_agent, ("finance", "agent:finance", "a.b.c", "a" * 127 + "." + "b" * 32))) and not any(map(c.is_agent, ("a.b.c.d", "agent:", "a b", None, "a" * 127 + "." + "b" * 33)))
    assert c.quoted("a.b-c.d") == "`a`.`b-c`.`d`"
    with pytest.raises(c.Refused):
        c.quoted("a.b")


def test_units_and_teams():
    assert [c.token(v) for v in ("%", " $ ", "US Dollars", "per-cent", "a" * 64, "a" * 65, "", "é", None, 5)] == ["percent", "usd", "us_dollars", "per_cent", "a" * 64, None, None, None, None, None]
    assert [c.group(v) for v in (" Finance & Ops ", "sales/eu", "a" * 80, "a" * 81, "ann@example.com", "", None, 5)] == ["Finance & Ops", "sales/eu", "a" * 80, None, None, None, None, None]


def test_what_an_admin_listed():
    got = c.metrics(cfg({"net_revenue": VIEW, "orders": {"view": VIEW, "measure": "n_orders", "time": "day", "words": ["Orders", "sales count"], "segments": {"region": ["EMEA", 7, True, None], "bad-name": ["x"], "tier": "gold"}, "unit": "US Dollars", "agent": "finance", "owner": "Sales Ops"},
                         "Bad Name": VIEW, "no_view": {}, "bad_view": "a.b", "bad_time": {"view": VIEW, "time": "a-b"}, "bad_measure": {"view": VIEW, "measure": "a-b"}, "odd": 5, "loose": {"view": VIEW, "segments": ["x"], "agent": "a b", "owner": "ann@example.com"}}))
    assert list(got) == ["net_revenue", "orders", "loose"]
    assert got["net_revenue"] == c.Metric("net_revenue", VIEW, "net_revenue", "measure", None, ["net revenue"], {}, None, None, None)
    assert got["orders"] == c.Metric("orders", VIEW, "n_orders", "measure", "day", ["orders", "sales count"], {"region": ["EMEA", "7"]}, "us_dollars", "finance", "Sales Ops")
    assert got["loose"] == c.Metric("loose", VIEW, "loose", "measure", None, ["loose"], {}, None, None, None)
    assert c.metrics(cfg(["x"])) == {} == c.metrics(Config({}))


def test_which_sources_may_be_read():
    got = c.sources(cfg({"net": {"view": VIEW, "time": "day", "dates": True}, "other": "main.gold.Other"}, {ORDERS.upper(): "order_ts", LINES: {"time": "d", "dates": True, "keys": ["order_id", "line_no"]}, "main.a.b": {"dates": "yes", "keys": ["bad-key"]}, "main.a.c": {"keys": "id"}, "a.b": {}, "main.a.d": {"time": "a-b"}}))
    assert got == {ORDERS: c.Source(ORDERS.upper(), "order_ts"), LINES: c.Source(LINES, "d", True, False, ["order_id", "line_no"]), "main.a.b": c.Source("main.a.b"), "main.a.c": c.Source("main.a.c"), VIEW: c.Source(VIEW, "day", True, True), "main.gold.other": c.Source("main.gold.Other", None, False, True)}
    assert c.sources(cfg({}, [ORDERS, "a.b"])) == {ORDERS: c.Source(ORDERS)} and c.sources(cfg({}, "x")) == {}


# ---- the one query ------------------------------------------------------------------------------------------
ALLOWED = {ORDERS: c.Source(ORDERS, "order_date", True), LINES: c.Source(LINES), VIEW: c.Source(VIEW, "day", True, True), "main.a.ts": c.Source("main.a.ts", "at"), "main.a.none": c.Source("main.a.none")}


def build(source=ORDERS, measure="amount", aggregate="sum", window=None, filters=None, join=None, **kw):
    return c.build(RecomputeSpec(source, measure, aggregate, window, {} if filters is None else filters, join), ALLOWED, **kw)


def test_the_statement_is_the_closed_form_and_every_value_is_bound():
    assert build() == ("SELECT SUM(`amount`) AS `value` FROM `main`.`sales`.`orders`", [])
    assert build("MAIN.Sales.orders", window=NOV, filters={"region": "west'; DROP", "tier": None, "n": [1, 2.5, True], "d": date(2026, 1, 2), "off": False}) == (
        "SELECT SUM(`amount`) AS `value` FROM `main`.`sales`.`orders` WHERE `order_date` >= :v0 AND `order_date` < :v1 AND `region` = :v2 AND `tier` IS NULL AND `n` IN (:v3, :v4, :v5) AND `d` = :v6 AND `off` = :v7",
        [{"name": f"v{i}", "value": v, "type": t} for i, (v, t) in enumerate([("2026-11-01", "DATE"), ("2026-12-01", "DATE"), ("west'; DROP", "STRING"), ("1", "BIGINT"), ("2.5", "DOUBLE"), ("true", "BOOLEAN"), ("2026-01-02", "DATE"), ("false", "BOOLEAN")])])
    assert build(join={"table": LINES, "on": {"order_id": "order_id", "a": "b"}, "kind": "left"}, window=NOV, filters={"x": 1})[0] == (
        "SELECT SUM(`t`.`amount`) AS `value` FROM `main`.`sales`.`orders` AS `t` LEFT JOIN `main`.`sales`.`lines` AS `j` ON `t`.`order_id` = `j`.`order_id` AND `t`.`a` = `j`.`b` WHERE `t`.`order_date` >= :v0 AND `t`.`order_date` < :v1 AND `t`.`x` = :v2")
    assert " INNER JOIN " in build(join={"table": LINES, "on": {"a": "b"}})[0]
    assert build(as_of="2026-11-02T09:00:00Z", filters={"x": 1}) == ("SELECT SUM(`amount`) AS `value` FROM `main`.`sales`.`orders` TIMESTAMP AS OF CAST(:v0 AS TIMESTAMP) WHERE `x` = :v1", [{"name": "v0", "value": "2026-11-02T09:00:00.000Z", "type": "STRING"}, {"name": "v1", "value": "1", "type": "BIGINT"}])
    assert [build(aggregate=a)[0].split(" AS ")[0] for a in ("avg", "min", "max", "count", "count_distinct")] == ["SELECT AVG(`amount`)", "SELECT MIN(`amount`)", "SELECT MAX(`amount`)", "SELECT COUNT(`amount`)", "SELECT COUNT(DISTINCT `amount`)"]
    assert build(measure="*", aggregate="count")[0].startswith("SELECT COUNT(1)") and build(VIEW, aggregate="measure")[0].startswith("SELECT MEASURE(`amount`)")


@pytest.mark.parametrize("kw", [
    {"source": "main.x.y"}, {"source": "orders"}, {"source": None}, {"aggregate": "median"}, {"aggregate": None}, {"aggregate": ["sum"]}, {"aggregate": "measure"}, {"source": VIEW, "aggregate": "sum"}, {"measure": "*"}, {"measure": "a b"}, {"source": VIEW, "aggregate": "measure", "as_of": "2026-11-02"}, {"as_of": "yesterday"}, {"as_of": object()},
    {"source": "main.a.none", "window": NOV}, {"window": Interval(NOV.end, NOV.start)}, {"window": Interval(NOV.start, NOV.start)}, {"window": "last month"}, {"window": Interval("2026-11-01", "2026-12-01")}, {"source": "main.a.ts", "window": NOV, "timezone": "Europe/Berlin"},
    {"filters": {f"c{i}": 1 for i in range(11)}}, {"filters": [1]}, {"filters": {"a b": 1}}, {"filters": {"a": []}}, {"filters": {"a": list(range(51))}}, {"filters": {"a": "x" * 257}}, {"filters": {"a": "x\n"}}, {"filters": {"a": float("nan")}}, {"filters": {"a": 2 ** 63}}, {"filters": {"a": -2 ** 63}}, {"filters": {"a": {}}}, {"filters": {"a": [None]}},
    *[{"join": j} for j in ({}, {"table": LINES}, {"table": LINES, "on": {}}, {"table": LINES, "on": {"a": "b"}, "kind": "full"}, {"table": LINES, "on": {"a": "b"}, "where": "x"}, {"table": LINES, "on": {c_: "b" for c_ in "abcde"}}, {"table": "main.x.y", "on": {"a": "b"}}, {"table": VIEW, "on": {"a": "b"}}, {"table": LINES, "on": {"a b": "b"}}, {"table": LINES, "on": {"a": "b c"}}, [1])],
    {"source": VIEW, "aggregate": "measure", "join": {"table": LINES, "on": {"a": "b"}}}])
def test_what_is_outside_the_closed_form_is_refused(kw):
    with pytest.raises(c.Refused):
        build(**kw)


def test_what_is_just_inside():
    assert build(filters={f"c{i}": 1 for i in range(10)}) and build(filters={"a": list(range(50))}) and build(filters={"a": "x" * 256}) and build(filters={"a": 2 ** 63 - 1}) and build("main.a.ts", window=NOV) and build(window=NOV, timezone="Europe/Berlin")
    assert build(join={"table": LINES, "on": {x: "b" for x in "abcd"}})[0].count(" = ") == 4 and build(filters={"a": ("x",)})[0].endswith("`a` IN (:v0)")


def test_the_most_rows_one_key_has():
    db = sqlite3.connect(":memory:")
    db.execute("CREATE TABLE lines (a, b)")
    db.executemany("INSERT INTO lines VALUES (?, ?)", [(1, 1), (1, 1), (1, 2), (2, 1), (None, 9), (None, 9), (None, 9), (3, None), (3, None), (3, None)])
    of = lambda keys: db.execute(c.build_join_rows(LINES, keys, ALLOWED).replace("`main`.`sales`.`lines`", "lines")).fetchone()[0]  # noqa: E731
    assert of(["a"]) == 3 and of(["a", "b"]) == 2 == of(("b", "a"))
    for table, keys in ((LINES, []), (LINES, list("abcde")), (LINES, "a"), (LINES, ["a b"]), (VIEW, ["a"]), ("main.x.y", ["a"])):
        with pytest.raises(c.Refused):
            c.build_join_rows(table, keys, ALLOWED)
    assert c.build_join_rows(LINES, list("abcd"), ALLOWED)


# ---- a question ------------------------------------------------------------------------------------------------
KNOWN = c.metrics(cfg({"revenue": {"view": VIEW, "segments": {"region": ["EMEA", "North America"]}}, "net_revenue": {"view": VIEW, "segments": {"region": ["EMEA"], "tier": ["gold"]}}, "orders": {"view": VIEW, "words": ["orders", "order count"]}}))


def read(q):
    s = c.read(q, KNOWN)
    return s.metric and s.metric.name, s.window, s.segment, s.whole, s.grain, s.left, s.unclear


@pytest.mark.parametrize("q, want", [
    ("What was net revenue last month?", ("net_revenue", "last_month", None, False, None, [], False)), ("Revenue for EMEA, this quarter", ("revenue", "this_quarter", ("region", "EMEA"), False, None, [], False)), ("revenue in north america ytd", ("revenue", "ytd", ("region", "North America"), False, None, [], False)),
    ("month to date orders by week", ("orders", "mtd", None, False, "week", [], False)), ("total order count overall", ("orders", None, None, True, None, [], False)), ("revenue and orders last year", (None, "last_year", None, False, None, [], True)), ("revenue today or yesterday", ("revenue", None, None, False, None, ["or"], True)),
    ("revenue EMEA north america", ("revenue", None, None, False, None, [], True)), ("revenue for EMEA overall", ("revenue", None, ("region", "EMEA"), True, None, [], True)), ("revenue for bakers", ("revenue", None, None, False, None, ["bakers"], False)), ("revenue < 5", ("revenue", None, None, False, None, ["5", "<"], False)), ("revenue != north", ("revenue", None, None, False, None, ["north", "!", "="], False)),
    ("And for gold?", (None, None, ("tier", "gold"), False, None, [], False)), ("", (None, None, None, False, None, [], False)), (None, (None, None, None, False, None, [], False)), ("previous week revenue per day", ("revenue", "last_week", None, False, "day", [], False)), ("revenue!", ("revenue", None, None, False, None, [], False))])
def test_a_question_is_read_with_the_configured_words(q, want):
    assert read(q) == want


@pytest.mark.parametrize("turns, want, used", [
    (["revenue for EMEA last month", "and this month?"], ("revenue", "this_month", ("region", "EMEA")), 2), (["revenue for EMEA last month", "this month?", "and overall?"], ("revenue", "this_month", None), 3), (["net revenue last month", "for EMEA", "for gold"], ("net_revenue", "last_month", ("tier", "gold")), 3),
    (["net revenue last month", "orders this month?"], ("orders", "this_month", None), 1), (["revenue for north america", "who won the cup?", "this month?"], (None, "this_month", None), 1), (["orders last month", "for EMEA?"], (None, None, ("region", "EMEA")), 1), (["revenue and orders", "this month?"], (None, "this_month", None), 1),
    (["this month?"], (None, "this_month", None), 1), (["revenue last month", "thanks"], (None, None, None), 1), (["revenue last month", "and for the bakers this month"], (None, "this_month", None), 1), (["revenue last month", "today or yesterday"], (None, None, None), 1)])
def test_a_follow_up_keeps_what_was_set(turns, want, used):
    s, n = c.follow([{"question": q} for q in turns], KNOWN)
    assert ((s.metric and s.metric.name, s.window, s.segment), n) == (want, used)


def test_a_question_written_from_the_configured_words_is_read_back():
    for window in (None, *c._WINDOWS):
        for segment in (None, ("region", "EMEA")):
            s = c.read(c.phrase(KNOWN["net_revenue"], window, segment), KNOWN)
            assert (s.metric.name, s.window, s.segment, s.left, s.unclear) == ("net_revenue", window, segment, [], False)
    assert c.phrase(KNOWN["orders"], "ytd", ("region", "EMEA")) == "What was orders year to date for EMEA?"


def test_the_dates_of_a_period_follow_the_configured_calendar():
    at = "2026-11-15T23:30:00Z"
    of = lambda w, **cal: (lambda i: i and (str(i.start), str(i.end)))(c.dates(Config({"calendar": cal}), w, at))  # noqa: E731
    assert of("last_month") == ("2026-10-01", "2026-11-01") == of("last_month", fiscal_year_start_month=1) and of(None) is None is of("")
    assert of("last_year", fiscal_year_start_month=2) != of("last_year") == ("2025-01-01", "2026-01-01")
    assert of("yesterday", timezone="Asia/Tokyo") in (("2026-11-15", "2026-11-16"), None) and of("yesterday", timezone="UTC") == ("2026-11-14", "2026-11-15")


# ---- a view's own text ---------------------------------------------------------------------------------------------
TEXT = f"""
version: 0.1
source: {ORDERS}
filter: status = 'paid' AND region = 'west'
joins:
  - {{name: customers, source: main.crm.customers, using: [customer_id], rely: {{at_most_one_match: true}}}}
  - {{name: lines, source: {LINES}, using: [order_id, x]}}
dimensions:
  - {{name: Area, expr: source.region}}
  - {{name: status, expr: upper(state)}}
  - {{name: mixed, expr: "concat(status, 'region')"}}
  - {{name: day, expr: order_date}}
measures:
  - {{name: net, expr: SUM(amount)}}
  - {{name: people, expr: COUNT(DISTINCT source.`customer_id`)}}
  - {{name: rows_, expr: count(*)}}
  - {{name: rate, expr: SUM(a) / SUM(b)}}
"""


def test_a_view_is_read_from_its_own_text():
    v = c.view(TEXT)
    assert (v.source, v.measures, v.filters, v.foreign) == (ORDERS, {"net": ("sum", "amount"), "people": ("count_distinct", "customer_id"), "rows_": ("count", "*"), "rate": None}, {"status": "paid", "region": "west"}, False)
    assert v.joins == [{"table": "main.crm.customers", "keys": ["customer_id"], "on": ["customer_id"], "kind": "left"}, {"table": LINES, "keys": ["order_id", "x"], "on": ["order_id", "x"], "kind": "left"}] and v.unique_keys == {"main.crm.customers": ["customer_id"]}
    assert v.columns == {"area": "region", "status": None, "mixed": None, "day": "order_date"} and v.already == {"area": "west", "mixed": None, "region": "west"} and {"amount", "paid"} <= v.words
    assert c.view("$$" + TEXT + "$$").source == ORDERS


@pytest.mark.parametrize("old, new, check", [
    ("SUM(amount)", "SUM(customers.amount)", lambda v: v.foreign and v.measures["net"] == ("sum", "amount")), ("status = 'paid'", "customers.tier = 'gold'", lambda v: v.foreign), ("using: [order_id, x]", "'on': a = b", lambda v: v.joins is None), ("using: [order_id, x]", "using: []", lambda v: v.joins is None),
    ("at_most_one_match: true", "at_most_one_match: 'yes'", lambda v: v.unique_keys == {}), ("filter: status = 'paid' AND region = 'west'\n", "", lambda v: v.filters == {} == v.already), ("status = 'paid'", "status <> 'void'", lambda v: v.filters is None and {"area", "region"} <= set(v.already) and not any(v.already.values())),
    ("status = 'paid'", "region = 'east'", lambda v: v.filters is None)])
def test_what_a_view_says_another_way(old, new, check):
    assert old in TEXT and check(c.view(TEXT.replace(old, new)))


@pytest.mark.parametrize("text", [None, 5, "", "a: [", "- x", "source: a.b\nmeasures: []", f"source: {ORDERS}", f"source: {ORDERS}\nmeasures: x", TEXT + " " * 200_001, "[" * 5000])
def test_what_is_no_view(text):
    assert c.view(text) is None


@pytest.mark.parametrize("expr, want", [("SUM(amount)", ("sum", "amount")), (" sum( `a` ) ", ("sum", "a")), ("COUNT(1)", ("count", "*")), ("COUNT(distinct x)", ("count_distinct", "x")), ("t.a", None), ("SUM(DISTINCT a)", None), ("SUM(*)", None), ("SUM(1)", None), ("SUM(a) + 1", None), (None, None), ("MEDIAN(a)", None)])
def test_a_plain_call(expr, want):
    assert c.call(expr) == want


@pytest.mark.parametrize("expr, want", [("", {}), (None, {}), ("a = 'x' AND b = 2", {"a": "x", "b": 2}), ("(t.a = -2.5) and `b` = ''", {"a": -2.5, "b": ""}), ("a = 'x' OR b = 2", None), ("a = 'x' AND a = 'y'", None), ("a > 2", None), ("a = b", None), ("a = 'x", None)])
def test_plain_equalities(expr, want):
    got = c.equalities(expr)
    assert got == want and (not got or [type(v) for v in got.values()] == [type(v) for v in want.values()])


# ---- an ontology reply ------------------------------------------------------------------------------------------------
def test_a_definition_is_taken_field_by_field():
    full = {"id": "net", "source": ORDERS, "measure": "amount", "aggregate": "SUM", "owner": "Finance", "is_default": True, "agent": "finance", "filters": {"region": "west"}, "time_column": "day", "unique_keys": {ORDERS: ["id"], "a.b": ["x"], LINES: []}}
    d, = c.certified({"definitions": [full]})
    assert d == {**full, "aggregate": "sum", "unique_keys": {ORDERS: ["id"]}, "unread": []}
    other, = c.certified({"certified_definitions": [{"name": "Net Revenue", "table": ORDERS, "expression": "COUNT(DISTINCT id)", "aggregation": "sum", "default": "yes", "date_column": "day"}], "definitions": [full]})
    assert (other["id"], other["source"], other["measure"], other["aggregate"], other["is_default"], other["time_column"], other["filters"], other["unique_keys"], other["agent"], other["owner"]) == ("net_revenue", ORDERS, "id", "count_distinct", False, "day", None, {}, None, None) and other["unread"] == []
    bad, = c.certified({"definitions": [{"id": "é", "source": "orders", "measure": "a + b", "aggregate": "median", "agent": "a b", "filters": {"a b": 1}, "unique_keys": [1]}]})
    assert bad["id"] == "definition_1" and bad["unread"] == ["source", "measure", "aggregate", "agent", "filters"] and bad["source"] is None is bad["measure"] is bad["filters"] and bad["unique_keys"] == {}
    assert c.certified({"definitions": [{"filters": {"a": [1]}}]})[0]["filters"] is None and c.certified({"definitions": [{"filters": {}}]})[0]["filters"] == {} and c.certified({"definitions": [{"measure": "*"}]})[0]["measure"] == "*"
    assert c.certified({"definitions": "x"}) == [] == c.certified({}) and len(c.certified({"definitions": [{}] * 25})) == 20 and [x["id"] for x in c.certified({"definitions": ["x", {}]})] == ["definition_2"]
    assert c.definition(d).__dict__ == {"id": "net", "source": ORDERS, "measure": "amount", "aggregate": "sum", "owner": "Finance", "is_default": True}


# ---- one route ------------------------------------------------------------------------------------------------------------
def one(**kw):
    return {"id": "d", "source": None, "measure": None, "aggregate": None, "owner": None, "is_default": False, "agent": None, "filters": None, "time_column": None, "unique_keys": {}, "unread": [], **kw}


NET = c.Metric("net", VIEW, "net", "measure", "day", ["net"], {"Area": ["west"]}, agent="finance")


def slots(**kw):
    return c.Slots(**{"metric": NET, **kw})


def test_a_route_needs_one_definition():
    assert c.route(c.Slots(), NOV, [], None) is None and c.route(slots(), NOV, [one(id="a"), one(id="b")], None) is None and c.route(slots(), NOV, [one(is_default=True), one(is_default=True)], None) is None
    r = c.route(c.Slots(), NOV, [one(source=LINES), one(source=ORDERS, is_default=True)], None)
    assert r.source == ORDERS and r.provenance == "ontology" and c.route(c.Slots(), NOV, [one(source=LINES)], None).source == LINES
    r = c.route(slots(), NOV, [], None)
    assert (r.source, r.measure, r.aggregate, r.window, r.agent, r.time_column, r.provenance, r.unknown, r.base, r.segment) == (VIEW, "net", "measure", NOV, "finance", "day", "configured", ["filters", "joins"], None, None)


def test_where_two_sources_disagree_the_field_is_not_known():
    same = one(source=VIEW.upper(), measure="NET", aggregate="measure", agent="finance", time_column="day", filters={})
    r = c.route(slots(), None, [same], None)
    assert (r.source, r.measure, r.unknown, r.provenance) == (VIEW, "net", ["window", "joins"], "configured+ontology")
    for field, other in (("source", ORDERS), ("measure", "x"), ("aggregate", "sum"), ("agent", "sales")):
        assert field in c.route(slots(), NOV, [{**same, field: other}], None).unknown and field not in c.route(slots(), NOV, [{**same, field: None}], None).unknown
    assert c.route(slots(), NOV, [{**same, "time_column": "x"}], None).time_column is None and c.route(slots(), NOV, [{**same, "unread": ["measure"]}], None).unknown == ["measure", "joins"]


def test_the_conditions_a_statement_has_to_carry():
    route = lambda s=None, f=None, shape=None: c.route(slots(segment=s), NOV, [one(filters=f)], shape)  # noqa: E731
    r = route(("Area", "west"), {"Tier": "gold"})
    assert r.filters == {"tier": "gold", "area": "west"} and r.segment == "west" and "filters" not in r.unknown
    assert route(("Area", "west"), {"area": "east"}).filters == {} and "filters" in route(("Area", "west"), {"area": "east"}).unknown and "filters" in route(f=None).unknown
    for s in (slots(unclear=True), slots(left=["x"])):
        assert "filters" in c.route(s, NOV, [one(filters={})], None).unknown
    v = c.view(TEXT)
    r = route(("Area", "west"), {"status": "open"}, v)
    assert r.filters == {"area": "west", "status": "open"} and r.already == v.already and "filters" not in r.unknown, "a person's own segment stays, though the view keeps it already"
    assert route(None, {"area": "west"}, v).filters == {} and "filters" in route(None, {"area": "east"}, v).unknown


def test_the_same_figure_on_the_table_under_a_view():
    v = c.view(TEXT)
    r = c.route(slots(segment=("Area", "west")), NOV, [], v, {LINES: c.Source(LINES, keys=["order_id", "line_no"]), ORDERS: c.Source(ORDERS, keys=["order_id"]), "main.crm.customers": c.Source("main.crm.customers", keys=["other"])})
    assert r.base == ORDERS and r.unknown == [] and r.provenance == "configured+metric_view" and r.unique_keys == {"main.crm.customers": ["customer_id"], LINES: ["order_id", "line_no"], ORDERS: ["order_id"]} and len(r.joins) == 2
    b = r.on_base
    assert (b.source, b.measure, b.aggregate, b.window, b.filters, b.segment, b.time_column, b.unknown, b.agent) == (ORDERS, "amount", "sum", NOV, {"status": "paid", "region": "west"}, "west", "order_date", [], "finance")
    rate = c.route(slots(metric=c.Metric("rate", VIEW, "rate")), NOV, [], v).on_base
    assert rate.measure is None and rate.unknown == ["agent", "measure", "aggregate"] and rate.time_column is None
    assert c.route(slots(segment=("tier", "gold")), NOV, [], v).on_base.unknown == ["filters"] and c.route(slots(segment=("status", "open")), NOV, [], v).on_base.unknown == ["filters"]
    foreign = c.route(slots(), NOV, [], c.view(TEXT.replace("SUM(amount)", "SUM(customers.amount)"))).on_base
    assert foreign.measure is None and foreign.unknown == ["measure", "aggregate", "filters"]
    unread = c.route(slots(), NOV, [], c.view(TEXT.replace("status = 'paid'", "status <> 'void'")))
    assert unread.on_base.filters == {} and unread.on_base.unknown == ["filters"] and "joins" in c.route(slots(), NOV, [], c.view(TEXT.replace("using: [order_id, x]", "'on': a = b"))).unknown
    bare = c.View(ORDERS, {"net": ("sum", "amount")}, {}, [])
    assert c.route(slots(), NOV, [], bare).on_base.time_column == "day" and c.route(slots(metric=None), NOV, [one(measure="net")], bare).base is None
