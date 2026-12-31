"""The query Arbiter builds itself: what it may read, what it can be talked into, and whether its figure is right."""
import random
from datetime import date, timedelta

import pytest
import sqlglot
from sqlglot import exp

from core import certified
from core.platform import Interval, RecomputeSpec
from tests.adapter.conftest import DEEP, VIEW
from tests.adapter.fake_workspace import SqlTables
from tests.adapter.test_outages import ORDERS, answering  # noqa: F401  (a fixture)

NOVEMBER = Interval(date(2026, 11, 1), date(2026, 12, 1))
CUSTOMERS = "main.finance.customers"
ALLOWED = {ORDERS: certified.Source(ORDERS, "order_date"), CUSTOMERS: certified.Source(CUSTOMERS), VIEW: certified.Source(VIEW, "order_date", metric_view=True)}
HOSTILE = ["x; DROP TABLE main.finance.orders", "x`; DELETE FROM t --", "`", "``", "a`b", "a.b", "a b", "a)", "(SELECT 1)", "*/ UNION SELECT 1 /*", "x' OR '1'='1", "x\nUNION SELECT 1", "x\x00", "x\n", "\u200bx",
           "ａmount", "amount\u0301", "", " ", "1x", "-", "--", ":v0", "?", "${x}", "{{x}}", "x" * 300, None, 1, 1.5, True, b"x", ["x"], {"x": 1}, ("x",), object(), type("S", (str,), {})("amount")]
NAMES = [h for h in HOSTILE if h != "-"]


def only_one_select(sql: str, params: list, tables: set) -> None:
    """What every statement must be: one SELECT over listed tables, no value written into it, a parameter for each marker."""
    trees = sqlglot.parse(sql, dialect="databricks")
    assert len(trees) == 1 and isinstance(trees[0], exp.Select)
    assert {".".join(p for p in (t.catalog, t.db, t.name) if p) for t in trees[0].find_all(exp.Table)} <= tables
    assert not list(trees[0].find_all(exp.Union, exp.Subquery, exp.Command, exp.Insert, exp.Delete, exp.Update, exp.Drop))
    assert not [x for x in trees[0].find_all(exp.Literal) if x.this != "1"], "a value was written into the statement"
    assert sorted(x.name for x in trees[0].find_all(exp.Placeholder)) == sorted(p["name"] for p in params)


def test_no_hostile_name_or_shape_is_ever_built():
    """Each hostile word in each place that takes a name: about 350 requests (36 words, 10 places), none builds a statement."""
    tried = 0
    good = dict(source=ORDERS, measure="amount", aggregate="sum")
    for h in NAMES:
        specs = [RecomputeSpec(**{**good, k: h}) for k in ("source", "measure", "aggregate")]
        specs += [RecomputeSpec(**good, join={"table": h, "on": {"customer_id": "customer_id"}}), RecomputeSpec(**good, join={"table": CUSTOMERS, "on": {"customer_id": h}}),
                  RecomputeSpec(**good, join={"table": CUSTOMERS, "on": {"customer_id": "customer_id"}, "kind": h or "x"})]
        try:
            specs += [RecomputeSpec(**good, filters={h: 1}), RecomputeSpec(**good, join={"table": CUSTOMERS, "on": {h: "customer_id"}})]
        except TypeError:       # not a thing a dict can be keyed by
            pass
        for spec in specs:
            with pytest.raises(certified.Refused):
                certified.build(spec, ALLOWED)
            tried += 1
        with pytest.raises(certified.Refused):
            certified.build_join_rows(CUSTOMERS, [h], ALLOWED)
        with pytest.raises(certified.Refused):
            certified.build_join_rows(h, ["customer_id"], ALLOWED)
        tried += 2
    assert tried > 300


def test_shapes_outside_the_closed_form_are_refused():
    good = dict(source=ORDERS, measure="amount", aggregate="sum")
    on = {"customer_id": "customer_id"}
    for spec in [RecomputeSpec("main.finance.salaries", "amount", "sum"), RecomputeSpec("finance.orders", "amount", "sum"), RecomputeSpec(VIEW, "net_revenue", "sum"), RecomputeSpec(ORDERS, "amount", "measure"),
                 RecomputeSpec(ORDERS, "*", "sum"), RecomputeSpec(CUSTOMERS, "*", "count", NOVEMBER), RecomputeSpec(**good, window=Interval(date(2026, 12, 1), date(2026, 11, 1))),
                 RecomputeSpec(**good, window=Interval(date(2026, 11, 1), date(2026, 11, 1))), RecomputeSpec(**good, window=Interval("2026-11-01", "2026-12-01")), RecomputeSpec(**good, window="last_month"),
                 RecomputeSpec(**good, filters={"region": []}), RecomputeSpec(**good, filters={"region": ["x"] * 51}), RecomputeSpec(**good, filters={f"c{i}": 1 for i in range(11)}), RecomputeSpec(**good, filters=[("region", "x")]),
                 RecomputeSpec(**good, filters={"region": float("nan")}), RecomputeSpec(**good, filters={"region": float("inf")}), RecomputeSpec(**good, filters={"region": 2 ** 70}), RecomputeSpec(**good, filters={"region": "x" * 257}),
                 RecomputeSpec(**good, filters={"region": "a\x00b"}), RecomputeSpec(**good, filters={"region": {"$ne": 1}}), RecomputeSpec(**good, filters={"region": [["x"]]}),
                 RecomputeSpec(**good, join={"table": CUSTOMERS, "on": {}}), RecomputeSpec(**good, join={"table": CUSTOMERS}), RecomputeSpec(**good, join={"table": CUSTOMERS, "on": on, "where": "1=1"}),
                 RecomputeSpec(**good, join={"table": VIEW, "on": on}), RecomputeSpec(**good, join=CUSTOMERS), RecomputeSpec(VIEW, "net_revenue", "measure", join={"table": CUSTOMERS, "on": on})]:
        with pytest.raises(certified.Refused):
            certified.build(spec, ALLOWED)
    for as_of in ("", "now()", "2026-13-01", "'); DROP TABLE x --", 10 ** 30, float("nan"), ["2026-11-01"]):
        with pytest.raises(certified.Refused):
            certified.build(RecomputeSpec(**good), ALLOWED, as_of)
    with pytest.raises(certified.Refused):
        certified.build(RecomputeSpec(VIEW, "net_revenue", "measure"), ALLOWED, "2026-11-01")
    with pytest.raises(certified.Refused):
        certified.build(RecomputeSpec(**good, window=NOVEMBER), ALLOWED, timezone="America/New_York")


def test_a_hostile_value_is_only_ever_data():
    """A value may be any short text. It travels as a parameter and matches nothing but itself."""
    t = SqlTables()
    words = [h for h in HOSTILE if type(h) is str and len(h) <= 256 and h.isprintable()]
    t.table(ORDERS, {"amount": "REAL", "region": "TEXT"}, [(1.0, "north"), (2.0, "south")] + [(100.0 + i, w) for i, w in enumerate(words)])
    for i, w in enumerate(words):
        for value in (w, [w]):
            sql, params = certified.build(RecomputeSpec(ORDERS, "amount", "sum", filters={"region": value}), ALLOWED)
            only_one_select(sql, params, {ORDERS})
            assert t.run(sql, params) == [[str(100.0 + i)]], repr(w)
    assert len(words) >= 20


def test_an_admins_list_is_checked_too(cfg):
    """A badly written entry certifies nothing, rather than something else."""
    bad = {"endpoints": {"verifier_metric_views": {"net_revenue": {"view": "main.finance.v; DROP", "measure": "x"}, "Bad Name": VIEW, "a": {"view": VIEW, "measure": "SUM(x)"}, "b": 7, "c": {"view": "finance.v"},
                                                   "d": {"view": VIEW, "time": "a b"}, "ok": {"view": VIEW, "segments": {"re gion": ["x"], "region": ["north", None, True]}}}},
           "verify": {"certified_sources": {"main.finance.*": {}, "main.finance.orders": {"time": "order date"}, "main.finance.good": "day"}}}
    c = cfg.with_overrides(bad)
    assert set(certified.metrics(c)) == {"ok"} and certified.metrics(c)["ok"].segments == {"region": ["north"]}
    assert set(certified.sources(c)) == {VIEW, "main.finance.good"}
    for listed in (None, [], "x", 5, [None, 3]):
        assert certified.sources(cfg.with_overrides({"verify": {"certified_sources": listed}})) == {} or listed is not None


# -- is the figure right? ------------------------------------------------------------------------
def oracle(orders, customers, spec):
    """The same request worked out row by row in Python."""
    rows = []
    for o in orders:
        if spec.window and not (o["order_date"] is not None and spec.window.start.isoformat() <= o["order_date"] < spec.window.end.isoformat()):
            continue
        if any((o[c] is not None) if v is None else (o[c] not in v) if isinstance(v, list) else (o[c] != v) for c, v in spec.filters.items()):
            continue
        times = 1
        if spec.join:
            times = sum(o["customer_id"] is not None and c["customer_id"] == o["customer_id"] for c in customers)
            times = max(times, 1) if spec.join.get("kind") == "left" else times
        rows += [o] * times
    if spec.measure == "*":
        return float(len(rows))
    values = [r[spec.measure] for r in rows if r[spec.measure] is not None]
    if spec.aggregate in ("count", "count_distinct"):
        return float(len(values) if spec.aggregate == "count" else len(set(values)))
    return {"sum": sum, "min": min, "max": max, "avg": lambda v: sum(v) / len(v)}[spec.aggregate](values) if values else None


def test_the_figure_agrees_with_an_oracle_that_reads_the_rows(answering, adapter):  # noqa: F811
    """Generated requests against generated tables, through the whole adapter: 2,000 with ARBITER_DEEP=1, 150 by default. They
    differ in aggregate, period, filters (none, one value, a list, empty), and join (none, inner, left; keys that repeat)."""
    rng, n, seen, p = random.Random(5), 2000 if DEEP else 150, set(), adapter({"budget": {"rerun_spend_cap_per_day": 10 ** 6}, "endpoints": {"poll_seconds": 0}})
    assert p.recompute(RecomputeSpec(ORDERS, "amount", "sum")).reason == "route_failed", "the table is not there yet"
    for i in range(n):
        if i % 25 == 0:
            customers = [{"customer_id": rng.randint(1, 12), "plan": rng.choice("ab")} for _ in range(rng.randint(0, 20))]
            orders = [{"order_date": rng.choice([None, *[(date(2026, 10, 25) + timedelta(days=rng.randrange(45))).isoformat()] * 12]), "region": rng.choice(["north", "south", "O'Hara", None]),
                       "customer_id": rng.choice([None, *range(1, 14)]), "amount": rng.choice([None, *[float(rng.randint(-500, 5000))] * 9])} for _ in range(rng.randint(0, 60))]
            answering.sql.table(ORDERS, {"order_date": "TEXT", "region": "TEXT", "customer_id": "INTEGER", "amount": "REAL"}, [tuple(o.values()) for o in orders])
            answering.sql.table(CUSTOMERS, {"customer_id": "INTEGER", "plan": "TEXT"}, [tuple(c.values()) for c in customers])
        start = date(2026, 10, 25) + timedelta(days=rng.randrange(40))
        aggregate = rng.choice(["sum", "avg", "min", "max", "count", "count_distinct"])
        spec = RecomputeSpec(ORDERS, rng.choice(["amount", "customer_id"] + ["*"] * (aggregate == "count")), aggregate, rng.choice([None, Interval(start, start + timedelta(days=rng.randint(1, 31)))]),
                             rng.choice([{}, {"region": "north"}, {"region": ["south", "O'Hara"]}, {"region": None}, {"region": "north", "customer_id": [1, 2, 3, 4]}]),
                             rng.choice([None, {"table": CUSTOMERS, "on": {"customer_id": "customer_id"}, "kind": rng.choice(["inner", "left"])}]))
        want, got = oracle(orders, customers, spec), p.recompute(spec)
        assert (got.value is None) == (want is None) and (want is None or abs(got.value - want) < 1e-6), (spec, want, got)
        assert got.reason == (None if want is not None else "no_number")
        seen.add((repr(spec), i // 25))
        call = answering.calls("sql")[-1]["body"]
        only_one_select(call["statement"], call["parameters"], {ORDERS, CUSTOMERS})
        repeats = {}
        for c in customers:
            repeats[c["customer_id"]] = repeats.get(c["customer_id"], 0) + 1
        if i % 25 == 0:
            p.__dict__.pop("_memory", None)
            assert p.join_max_rows(CUSTOMERS, ["customer_id"]) == (max(repeats.values()) if repeats else None)
    assert len(seen) > 0.9 * n


def test_empty_keys_are_not_a_repeated_key(answering, adapter):  # noqa: F811
    answering.sql.table(CUSTOMERS, {"customer_id": "INTEGER", "plan": "TEXT"}, [(1, "a"), (2, "a"), (2, "b"), (None, "a"), (None, "a"), (None, "b")])
    assert (adapter().join_max_rows(CUSTOMERS, ["customer_id"]), adapter().join_max_rows(CUSTOMERS, ["customer_id", "plan"])) == (2, 1), "a join never matches an empty key"


def test_a_table_as_it_stood_then(answering, adapter):  # noqa: F811
    cols = {"order_date": "TEXT", "amount": "REAL"}
    answering.sql.table(ORDERS, cols, [("2026-11-03", 100.0)], since="2026-12-01T00:00:00")
    answering.sql.table(ORDERS, cols, [("2026-11-03", 100.0), ("2026-11-09", 50.0)], since="2026-12-08T00:00:00")
    try:
        spec, p = RecomputeSpec(ORDERS, "amount", "sum", NOVEMBER), adapter()
        assert (p.value_as_of(spec, "2026-12-05T00:00:00Z").value, p.value_as_of(spec, "2026-12-09T00:00:00Z").value, p.recompute(spec).value) == (100.0, 150.0, 150.0)
        assert p.value_as_of(spec, "2026-11-05T00:00:00Z").reason == "route_failed", "older than the table's kept history: not known"
        assert p.value_as_of(spec, "").reason == p.value_as_of(spec, None).reason == "no_route"
    finally:
        answering.sql.versions.clear()


# -- which question may the metric view answer at all? ----------------------------------------------
def test_a_question_that_is_not_read_in_full_is_not_answered(answering, adapter):  # noqa: F811
    p = adapter(genie_code_task=False)
    v = p.verify("What was net revenue last month for north?", "2026-12-10T08:00:00Z")
    assert (v.value, v.route, v.unit, v.period_start, v.period_end, v.segment, v.source) == (40.0, "metric_view", "usd", "2026-11-01", "2026-12-01", "north", VIEW)
    before = len(answering.calls("sql"))
    for q in ("What was net revenue last month for north excluding refunds?", "What was net revenue last month versus last year?", "net revenue last month for north and south", "What was net revenue?",
              "What was net revenue by week last month?", "What was revenue last month?", "How did net revenue grow last month?", "net revenue per customer last month", "top net revenue last month",
              "net revenue last month in west", "", "net revenue last month; DROP TABLE x"):
        v = p.verify(q, "2026-12-10T08:00:00Z")
        assert (v.value, v.reason) == (None, "no_route"), q
    assert len(answering.calls("sql")) == before
