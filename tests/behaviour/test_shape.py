"""What a statement is read as, held to a table a person can check: one line, one way of writing SQL, and what it means.

The statements that are run (test_statements_run.py) show that a figure is right. Here stand the ways of writing that SQLite does not
know, what must be called unknown instead of guessed, and the places where one sign more or less changes the meaning."""
from datetime import date
from fractions import Fraction

import pytest

from core import periods, sqlshape

AT = "2026-11-02T09:00:00Z"
AMOUNT, ROWS = ("col", "amount"), sqlshape.NONE
OCTOBER, EVER = (date(2026, 10, 1), date(2026, 11, 1)), "ever"


def col(name):
    return ("col", name)


def one_of(column, *values, any_case=False):
    return (column, "in", frozenset(values), any_case)


def but(column, *values, any_case=False):
    return (column, "not in", frozenset(values), any_case)


def limit(column, op, value):
    return (column, op, frozenset([value]), False)


def figure(v) -> dict:
    """One figure as plain values. A condition the reader only names, without following it, is kept without its text."""
    spans = [EVER if p == periods.ALL else (periods.as_interval(p).start, periods.as_interval(p).end) if periods.as_interval(p) else "open" for p in v.period]
    return {"aggregate": v.aggregate, "measure": v.measure, "tables": v.tables, "period": spans[0] if len(spans) == 1 else spans or None, "keys": [sqlshape.plain(k) for k in v.keys], "divisor": v.divisor, "mixed": v.mixed,
            "filters": {(f.column, f.op, frozenset() if f.op in ("other", "notother") else f.values, f.any_case) for f in v.filters}, "rows": {k: x for k, x in v.rows.items() if k != "distinct"} | ({"distinct": True} if "distinct" in v.rows else {}), "unknown": v.unknown}


PLAIN = {"aggregate": "sum", "measure": AMOUNT, "tables": ["s.orders"], "period": EVER, "keys": [], "divisor": 1, "mixed": False, "filters": set(), "rows": {}, "unknown": {}}


def reads(sql: str, said: dict, quality="exact"):
    """The statement has one figure, and it is the plain sum of the amount but for what is `said`."""
    shape = sqlshape.read(sql, AT)
    assert len(shape.values) == 1 and len(shape.values[0]) == 1, (shape.reasons, shape.values)
    assert figure(shape.values[0][0]) == PLAIN | said
    assert shape.quality == quality and bool(shape.reasons) == bool(said.get("unknown"))
    return shape


WEST, OPEN = one_of("region", "west"), one_of("status", "open")
TOTALS = {
    "SUM(amount)": {}, "TRY_SUM(amount)": {}, "AVG(amount)": {"aggregate": "avg"}, "mean(amount)": {"aggregate": "avg"}, "MIN(amount)": {"aggregate": "min"}, "MAX(amount)": {"aggregate": "max"}, "MIN(DISTINCT amount)": {"aggregate": "min"},
    "STDDEV(amount)": {"aggregate": "stddev"}, "ANY_VALUE(amount)": {"aggregate": "any_value"}, "FIRST(amount)": {"aggregate": "first"}, "MEASURE(net_revenue)": {"aggregate": "measure", "measure": col("net_revenue")}, "APPROX_COUNT_DISTINCT(customer_id)": {"aggregate": "approx_count_distinct", "measure": col("customer_id")},
    # how many rows, in every spelling; a count of a column leaves the empty ones out
    "COUNT(*)": {"aggregate": "count", "measure": ROWS}, "COUNT(1)": {"aggregate": "count", "measure": ROWS}, "SUM(1)": {"aggregate": "count", "measure": ROWS}, "COUNT(order_id)": {"aggregate": "count", "measure": col("order_id")},
    "SUM(2)": {"measure": ("lit", 2)}, "COUNT(DISTINCT order_id)": {"aggregate": "count_distinct", "measure": col("order_id")}, "SUM(DISTINCT amount)": {"aggregate": "sum_distinct"},
    "COUNT(DISTINCT order_id, line_no)": {"aggregate": "count_distinct", "measure": ("fn", "row", col("order_id"), col("line_no"))},
    # the same sum in another order is the same sum, a difference is not
    "SUM(amount * qty)": {"measure": ("fn", "*", AMOUNT, col("qty"))}, "SUM(qty * amount)": {"measure": ("fn", "*", AMOUNT, col("qty"))}, "SUM(amount * 1 * qty)": {"measure": ("fn", "*", AMOUNT, col("qty"))}, "SUM(tax + amount + 0)": {"measure": ("fn", "+", AMOUNT, col("tax"))},
    "SUM(amount - tax)": {"measure": ("fn", "-", AMOUNT, col("tax"))}, "SUM(tax - amount)": {"measure": ("fn", "-", col("tax"), AMOUNT)}, "SUM(amount * 1)": {}, "SUM(`Amount`)": {}, "SUM(amount * 2)": {"measure": ("fn", "*", AMOUNT, ("lit", 2))},
    "SUM(a + (b + c))": {"measure": ("fn", "+", col("a"), col("b"), col("c"))}, "SUM((c + a) + b)": {"measure": ("fn", "+", col("a"), col("b"), col("c"))}, "SUM(a - (b - c))": {"measure": ("fn", "-", col("a"), ("fn", "-", col("b"), col("c")))},
    # shown in thousands or cents
    "SUM(amount) / 1000": {"divisor": 1000}, "SUM(amount) / 1e6": {"divisor": 10**6}, "SUM(amount) * 100": {"divisor": Fraction(1, 100)}, "SUM(amount / 100)": {"divisor": 100}, "SUM(amount * 100)": {"divisor": Fraction(1, 100)}, "SUM(amount) * 0.001": {"divisor": 1000}, "0.001 * SUM(amount)": {"divisor": 1000},
    "100 * SUM(amount)": {"divisor": Fraction(1, 100)}, "SUM(amount) / 1000 / 1000": {"divisor": 10**6}, "SUM(amount / 100) / 1000": {"divisor": 10**5}, "AVG(amount / 100)": {"aggregate": "avg", "divisor": 100}, "SUM(CAST(amount AS DOUBLE) / 100)": {"divisor": 100},
    "SUM(amount) / 1": {}, "SUM(amount) / 1000000000000": {"divisor": 10**12},
    # rounded to where no reader sees a difference
    "ROUND(SUM(amount), 2)": {}, "ROUND(SUM(amount))": {}, "BROUND(SUM(amount), 2)": {}, "CEIL(SUM(amount)) ": {"unknown": {"measure": "arithmetic_on_total"}}, "format_number(SUM(amount), 2)": {}, "CAST(SUM(amount) AS DECIMAL(18, 2))": {}, "CAST(SUM(amount) AS DOUBLE)": {}, "CAST(SUM(amount) AS BIGINT)": {}, "CAST(SUM(amount) AS DECIMAL(18))": {}, "CAST(SUM(amount) AS DECIMAL(10, 2))": {}, "CAST(SUM(amount) AS DECIMAL(8))": {},
    "ROUND(SUM(amount) / 1000, 1)": {"divisor": 1000}, "ROUND(SUM(amount) / 1000000, 2)": {"divisor": 10**6}, "ROUND(SUM(amount) / 1000000000, 3)": {"divisor": 10**9}, "ROUND(SUM(amount)) / 1000": {"divisor": 1000}, "ROUND(AVG(amount), 1)": {"aggregate": "avg"}, "CAST(AVG(amount) AS DECIMAL(18, 2))": {"aggregate": "avg"},
    "COALESCE(SUM(amount), 0)": {}, "SUM(COALESCE(amount, 0))": {}, "SUM(COALESCE(amount, 1))": {"measure": ("fn", "coalesce", AMOUNT, ("lit", 1))}, "AVG(COALESCE(amount, 0))": {"aggregate": "avg", "measure": ("fn", "coalesce", AMOUNT, ("lit", 0))}, "SUM(ROUND(amount, 2))": {"measure": ("fn", "round", AMOUNT, ("lit", 2))},
    "SUM(amount) / COUNT(amount)": {"aggregate": "avg"}, "SUM(amount) / NULLIF(COUNT(amount), 0)": {"aggregate": "avg"}, "try_divide(SUM(amount), COUNT(amount))": {"aggregate": "avg"}, "SUM(amount) / 100 / COUNT(amount)": {"aggregate": "avg", "divisor": 100},
    # a condition inside the total is a condition
    "SUM(amount) FILTER (WHERE status = 'open')": {"filters": {OPEN}}, "SUM(CASE WHEN status = 'open' THEN amount END)": {"filters": {OPEN}}, "SUM(CASE WHEN status = 'open' THEN amount ELSE 0 END)": {"filters": {OPEN}}, "SUM(IF(status = 'open', amount, 0))": {"filters": {OPEN}},
    "SUM(CASE WHEN status = 'open' THEN amount END) FILTER (WHERE region = 'west')": {"filters": {OPEN, WEST}}, "COUNT_IF(status = 'open')": {"aggregate": "count", "measure": ROWS, "filters": {OPEN}}, "COUNT(*) FILTER (WHERE status = 'open')": {"aggregate": "count", "measure": ROWS, "filters": {OPEN}},
    "COUNT_IF(status = 'open') FILTER (WHERE region = 'west')": {"aggregate": "count", "measure": ROWS, "filters": {OPEN, WEST}}, "SUM(CASE WHEN status = 'open' THEN 1 ELSE 0 END)": {"aggregate": "count", "measure": ROWS, "filters": {OPEN}}, "COUNT(CASE WHEN status = 'open' THEN 1 END)": {"aggregate": "count", "measure": ROWS, "filters": {OPEN}},
    "COUNT(CASE WHEN status = 'open' THEN order_id END)": {"aggregate": "count", "measure": col("order_id"), "filters": {OPEN}}, "COUNT(DISTINCT CASE WHEN status = 'open' THEN order_id END)": {"aggregate": "count_distinct", "measure": col("order_id"), "filters": {OPEN}},
    "AVG(CASE WHEN status = 'open' THEN amount END)": {"aggregate": "avg", "filters": {OPEN}}, "MAX(CASE WHEN status = 'open' THEN amount END)": {"aggregate": "max", "filters": {OPEN}}, "MIN(IF(status = 'open', amount, NULL))": {"aggregate": "min", "filters": {OPEN}},
    # the share of rows
    "AVG(CASE WHEN status = 'open' THEN 1 ELSE 0 END)": {"aggregate": "rate", "measure": ("fn", "is", col("status"), ("lit", "open"))}, "COUNT_IF(status = 'open') / COUNT(*)": {"aggregate": "rate", "measure": ("fn", "is", col("status"), ("lit", "open"))},
    "SUM(CASE WHEN status = 'open' THEN 1 ELSE 0 END) * 100.0 / COUNT(*)": {"aggregate": "rate", "measure": ("fn", "is", col("status"), ("lit", "open")), "divisor": Fraction(1, 100)},
    "COUNT_IF(status IN ('open', 'new')) / COUNT(*)": {"aggregate": "rate", "measure": ("fn", "is", col("status"), ("lit", "new"), ("lit", "open"))},
    "COUNT_IF(status = 'open' AND region = 'west') / COUNT_IF(region = 'west')": {"aggregate": "rate", "measure": ("fn", "is", col("status"), ("lit", "open")), "filters": {WEST}},
    # the middle value, and no other
    "MEDIAN(amount)": {"aggregate": "median"}, "PERCENTILE(amount, 0.5)": {"aggregate": "median"}, "PERCENTILE(amount, 0.9)": {"aggregate": "percentile"}, "PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY amount)": {"aggregate": "median"}, "PERCENTILE_CONT(0.25) WITHIN GROUP (ORDER BY amount)": {"aggregate": "percentile"},
    "PERCENTILE_DISC(0.5) WITHIN GROUP (ORDER BY amount)": {"aggregate": "percentile"},
    # what the figure is made of is known, the figure is not that total
    **dict.fromkeys(["SUM(amount) / 3", "SUM(amount) + 5", "SUM(amount) * 1.2", "-SUM(amount)", "ABS(SUM(amount))", "SUM(amount) * 20", "SUM(amount) * 0", "SUM(amount) / 101"], {"unknown": {"measure": "arithmetic_on_total"}}),
    "ROUND(SUM(amount) / 1000)": {"divisor": 1000, "unknown": {"measure": "rounded"}}, "ROUND(SUM(amount) / 1000000, 1)": {"divisor": 10**6, "unknown": {"measure": "rounded"}}, "ROUND(SUM(amount) / 1000000000, 2)": {"divisor": 10**9, "unknown": {"measure": "rounded"}}, "ROUND(AVG(amount))": {"aggregate": "avg", "unknown": {"measure": "rounded"}},
    "CAST(AVG(amount) AS INT)": {"aggregate": "avg", "unknown": {"measure": "rounded"}}, "CAST(SUM(amount) / 1000 AS INT)": {"divisor": 1000, "unknown": {"measure": "rounded"}}, "CAST(AVG(amount) AS DECIMAL(18, 1))": {"aggregate": "avg", "unknown": {"measure": "rounded"}}, **dict.fromkeys(["CAST(SUM(amount) AS DECIMAL(9, 2))", "CAST(SUM(amount) AS DECIMAL(7))"], {"unknown": {"measure": "arithmetic_on_total", "aggregate": "narrow_cast"}}), "ROUND(MEDIAN(amount))": {"aggregate": "median", "unknown": {"measure": "rounded"}},
}


@pytest.mark.parametrize("total", TOTALS)
def test_how_a_figure_is_added_up(total):
    shape = reads(f"SELECT {total} FROM s.orders", TOTALS[total])
    assert shape.tables == ["s.orders"] and shape.aggregates == [(PLAIN | TOTALS[total])["aggregate"]]


NOT_FOLLOWED = {"my_udf(amount)": "unknown_function", "SUM(my_udf(amount))": "unknown_function", "SUM(amount) OVER (PARTITION BY region)": "window_function", "COUNT(CASE WHEN status = 'open' THEN 1 ELSE 0 END)": "conditional_value", "SUM(CASE WHEN status = 'open' THEN amount ELSE tax END)": "conditional_value",
                "SUM(CASE WHEN status = 'open' THEN amount WHEN status = 'new' THEN tax END)": "conditional_value", "SUM(CASE status WHEN 'open' THEN amount END)": "conditional_value", "MAX(CASE WHEN status = 'open' THEN amount ELSE 0 END)": "conditional_value", "AVG(CASE WHEN status = 'open' THEN amount ELSE 0 END)": "conditional_value",
                "MEDIAN(CASE WHEN status = 'open' THEN amount END)": "conditional_value", "SUM(:amount)": "bound_parameter", "SUM(CAST(amount AS DECIMAL(5, 2)))": "narrow_cast", "SUM(CAST(amount AS BOOLEAN))": "unknown_function", "SUM(SUM(amount))": "nested_aggregate", "SUM(COUNT(*) OVER ())": "window_function",
                **dict.fromkeys(["SKEWNESS(amount)", "CORR(amount, tax)", "COUNT(DISTINCT *)", "SUM(*)", "COUNT(* EXCEPT (region))"], "unknown_function")}


@pytest.mark.parametrize("total", NOT_FOLLOWED)
def test_a_total_that_is_not_followed_is_called_unknown(total):
    shape = sqlshape.read(f"SELECT {total} FROM s.orders", AT)
    v = shape.values[0][0]
    assert NOT_FOLLOWED[total] in shape.reasons and v.unknown["measure"] and v.tables == ["s.orders"] and v.period == (periods.ALL,)
    assert shape.quality == ("exact" if NOT_FOLLOWED[total] in sqlshape.DOUBTS else "partial")


@pytest.mark.parametrize("total", ["SUM(amount) - SUM(tax)", "SUM(amount) / COUNT(*)", "SUM(amount) / COUNT(DISTINCT customer_id)", "SUM(amount) / COUNT(tax)", "COUNT(*) / COUNT(*)", "MAX(amount) / COUNT(amount)", "SUM(amount) + COUNT(amount)"])
def test_a_figure_of_two_totals_names_neither(total):
    v = sqlshape.read(f"SELECT {total} FROM s.orders WHERE region = 'west'", AT).values[0][0]
    assert (v.aggregate is None and v.unknown["aggregate"] == "several_aggregates") or total == "COUNT(*) / COUNT(*)"
    assert [f.column for f in v.filters] == ["region"]


def test_what_only_one_of_two_totals_is_held_to_is_not_the_condition_of_the_figure():
    both = sqlshape.read("SELECT SUM(amount) FILTER (WHERE region = 'west' AND status = 'open') / COUNT(*) FILTER (WHERE region = 'west') FROM s.orders", AT).values[0][0]
    assert [f.column for f in both.filters] == ["region"] and both.unknown["filter"] == "several_aggregates" and "window" not in both.unknown
    dated = sqlshape.read("SELECT SUM(amount) FILTER (WHERE order_date >= '2026-10-01') / SUM(amount) FILTER (WHERE order_date < '2026-10-01') FROM s.orders", AT).values[0][0]
    assert dated.unknown["window"] == dated.unknown["filter"] == "several_aggregates"


CONDITIONS = {
    "region = 'west'": {WEST}, "'west' = region": {WEST}, "region <=> 'west'": {WEST}, "region IN ('west')": {WEST}, "NOT (region <> 'west')": {WEST}, "NOT NOT region = 'west'": {WEST}, "region LIKE 'west'": {WEST}, "trim(region) = 'west'": {WEST}, "region = trim(' west ')": {WEST}, "region = lower('WEST')": {WEST}, "region = upper('west')": {one_of("region", "WEST")},
    "region <> 'west'": {but("region", "west")}, "NOT region = 'west'": {but("region", "west")}, "region NOT IN ('west', 'east')": {but("region", "west", "east")}, "region <> 'west' AND region <> 'east'": {but("region", "west", "east")}, "NOT (region = 'west' OR region = 'east')": {but("region", "west", "east")},
    "region = 'west' OR region = 'east'": {one_of("region", "west", "east")}, "region IN ('west', 'east')": {one_of("region", "west", "east")}, "region IN ('west', 'east') AND region IN ('east', 'north')": {one_of("region", "east")}, "region IN ('west', 'east') AND region <> 'west'": {one_of("region", "east")}, "region <> 'west' AND region IN ('west', 'east')": {one_of("region", "east")},
    "region NOT IN ('west', 'east') OR region = 'west'": {but("region", "east")}, "region = 'west' OR region NOT IN ('west', 'east')": {but("region", "east")}, "region <> 'west' OR region = 'east'": {but("region", "west")}, "region NOT IN ('a', 'b') OR region NOT IN ('b', 'c')": {but("region", "b")},
    "region <> 'west' OR region = 'west'": {("region", "notnull", frozenset(), False)}, "region IS NOT NULL": {("region", "notnull", frozenset(), False)}, "NOT region IS NULL": {("region", "notnull", frozenset(), False)}, "region IS NULL": {("region", "null", frozenset(), False)}, "region IS NULL OR region IS NOT NULL": set(),
    "region = 'west' OR (region = 'west' AND status = 'open')": {WEST}, "(region = 'west' AND status = 'open') OR region = 'west'": {WEST}, "region = 'west' AND (status = 'open' OR status = 'new')": {WEST, one_of("status", "open", "new")}, "NOT (region = 'west' OR status = 'open')": {but("region", "west"), but("status", "open")},
    "lower(region) = 'west'": {one_of("region", "west", any_case=True)}, "upper(trim(region)) = 'WEST'": {one_of("region", "WEST", any_case=True)}, "region ILIKE 'west'": {one_of("region", "west", any_case=True)}, "lower(region) <> 'west'": {but("region", "west", any_case=True)},
    "region LIKE 'we%'": {("region", "like", frozenset(["we%"]), False)}, "region LIKE 'w_st'": {("region", "like", frozenset(["w_st"]), False)}, "region ILIKE 'we%'": {("region", "like", frozenset(["we%"]), True)},
    "qty > 5": {limit("qty", ">", 5)}, "5 < qty": {limit("qty", ">", 5)}, "qty >= 5": {limit("qty", ">=", 5)}, "5 <= qty": {limit("qty", ">=", 5)}, "5 > qty": {limit("qty", "<", 5)}, "5 >= qty": {limit("qty", "<=", 5)}, "NOT qty > 5": {limit("qty", "<=", 5)}, "NOT qty <= 5": {limit("qty", ">", 5)}, "NOT qty < 5": {limit("qty", ">=", 5)}, "NOT qty >= 5": {limit("qty", "<", 5)},
    "qty BETWEEN 5 AND 10": {limit("qty", ">=", 5), limit("qty", "<=", 10)}, "qty > -5": {limit("qty", ">", -5)}, "qty > 2 + 3": {limit("qty", ">", 5)}, "qty > 8 - 3": {limit("qty", ">", 5)}, "qty > 2 * 3": {limit("qty", ">", 6)}, "qty > 1.5": {limit("qty", ">", 1.5)}, "qty > (SELECT 5)": {limit("qty", ">", 5)},
    "is_web": {one_of("is_web", True)}, "is_web = true": {one_of("is_web", True)}, "is_web IS TRUE": {one_of("is_web", True)}, "NOT is_web": {one_of("is_web", False)}, "is_web = false": {one_of("is_web", False)}, "is_web <> true": {one_of("is_web", False)}, "is_web IS FALSE": {one_of("is_web", False)}, "true = is_web": {one_of("is_web", True)},
    "true": set(), "1 = 1": set(), "NOT false": set(), "'a' <> 'b'": set(), "2 > 1": set(), "1 = 2 OR region = 'west'": {WEST}, "1 = 1 AND region = 'west'": {WEST},
    # a value put in for an empty one lets no empty row in
    "coalesce(qty, 0) <> 0": {but("qty", 0)}, "coalesce(qty, 0) > 5": {limit("qty", ">", 5)}, "coalesce(region, 'none') = 'west'": {WEST}, "coalesce(region, 'none') IN ('west', 'east')": {one_of("region", "west", "east")},
    "region IN (SELECT region FROM s.stores)": {("region", "semi", frozenset(), False)}, "region NOT IN (SELECT region FROM s.stores)": {("region", "anti", frozenset(), False)}, "EXISTS (SELECT 1 FROM s.stores)": {("", "semi", frozenset(), False)}, "NOT EXISTS (SELECT 1 FROM s.stores)": {("", "anti", frozenset(), False)},
    **dict.fromkeys(["qty > tax", "qty + tax > 5", "qty * 2 = 10"], {("qty", "other", frozenset(), False)}), "NOT qty > tax": {("qty", "notother", frozenset(), False)}, "length(region) > 3": {("region", "other", frozenset(), False)}, "qty NOT BETWEEN 5 AND 10": {("qty", "other", frozenset(), False)},
    "exists(tags, t -> t = 'a')": {("tags", "other", frozenset(), False)}, "NOT exists(tags, t -> t = 'a')": {("tags", "notother", frozenset(), False)}, "upper(region) LIKE 'WEST'": {one_of("region", "WEST", any_case=True)}, "qty > 5 OR qty > 7": {("qty", "other", frozenset(), False)}, "qty > 5 AND qty > 7": {limit("qty", ">", 5), limit("qty", ">", 7)},
}


@pytest.mark.parametrize("where", CONDITIONS)
def test_which_rows_a_condition_keeps(where):
    reads(f"SELECT SUM(amount) FROM s.orders WHERE ({where})", {"filters": CONDITIONS[where]})


@pytest.mark.parametrize("where", ["region = 'west' AND region = 'east'", "1 = 2", "false", "NULL", "region IN ('west') AND region <> 'west'", "region = 'west' AND 1 > 2"])
def test_a_condition_no_row_meets_is_said_to_be_one(where):
    v = reads(f"SELECT SUM(amount) FROM s.orders WHERE ({where})", {"period": None, "unknown": {"window": "always_false", "filter": "always_false"}}).values[0][0]
    assert not v.filters


@pytest.mark.parametrize("where, why", {"region = NULL": "null_comparison", "region IN ('west', NULL)": "null_comparison", "region = :region": "bound_parameter", "region = ?": "bound_parameter", "qty > (SELECT MAX(qty) FROM s.orders)": "subquery", "my_udf(region)": "unknown_function", "my_udf(region) = 'west'": "unknown_function",
                                        "CASE WHEN region = 'west' THEN true ELSE false END": "conditional_value", "coalesce(qty, 0) = 0": "conditional_nulls", "coalesce(region, 'none') <> 'west'": "conditional_nulls", "is_web IS NOT TRUE": "conditional_nulls", "region LIKE 'a\\\\_b'": "unknown_syntax"}.items())
def test_a_condition_that_is_not_followed_leaves_the_rest_standing(where, why):
    reads(f"SELECT SUM(amount) FROM s.orders WHERE {where} AND status = 'open'", {"filters": {OPEN}, "unknown": {"filter": why}}, quality="partial")


PERIODS = ["order_date >= '2026-10-01' AND order_date < '2026-11-01'", "order_date BETWEEN '2026-10-01' AND '2026-10-31'", "order_date > '2026-09-30' AND order_date <= '2026-10-31'", "'2026-10-01' <= order_date AND '2026-11-01' > order_date", "date(order_ts) BETWEEN '2026-10-01' AND '2026-10-31'", "order_ts >= '2026-10-01' AND order_ts < '2026-11-01'",
           "date_format(order_date, 'yyyy-MM') = '2026-10'", "date_format(order_date, 'MMM yyyy') = 'Oct 2026'", "date_format(order_date, 'yyyyMM') = '202610'", "year(order_date) = 2026 AND month(order_date) = 10", "extract(MONTH FROM order_date) = 10 AND extract(YEAR FROM order_date) = 2026",
           "date_part('year', order_date) = 2026 AND date_part('months', order_date) = 10", "date_trunc('month', order_date) = '2026-10-01'", "trunc(order_date, 'MM') = '2026-10-01'", "date_trunc('month', order_date) = date_trunc('month', add_months(current_date(), -1))",
           "order_date >= date_trunc('month', current_date()) - INTERVAL 1 MONTH AND order_date < date_trunc('month', current_date())", "order_date >= date_trunc('month', current_date() - INTERVAL 5 DAYS) AND order_date < date_trunc('month', current_date())",
           "order_date > last_day(add_months(current_date(), -2)) AND order_date <= last_day(add_months(current_date(), -1))", "order_date >= dateadd(MONTH, -1, DATE '2026-11-01') AND order_date < DATE '2026-11-01'", "order_date >= date_sub('2026-10-02', 1) AND order_date < date_add('2026-10-31', 1)",
           "order_date >= current_date() - 32 AND order_date < current_date() - INTERVAL 1 DAY", "order_date LIKE '2026-10%'", "CAST(order_date AS STRING) LIKE '2026-10-%'", "left(CAST(order_date AS STRING), 7) = '2026-10'", "substring(CAST(order_date AS STRING), 1, 7) = '2026-10'", "order_date >= make_date(2026, 10, 1) AND order_date < make_date(2026, 11, 1)",
           "order_date >= CAST('2026-10-01' AS DATE) AND order_date < to_date('2026-11-01')", "period = '2026-10'", "period = 'last_month'", "year = 2026 AND month = 10", "NOT (order_date < '2026-10-01' OR order_date >= '2026-11-01')", "order_date >= '2026-10-01' AND order_date < '2026-11-01' AND order_date < '2026-12-01'",
           "order_date >= '2026-10-01' AND order_date < '2026-10-11' OR order_date >= '2026-10-11' AND order_date < '2026-11-01'", "order_date >= (SELECT DATE '2026-10-01') AND order_date < '2026-11-01'", "order_date >= '2026-10-01' AND order_date < DATE '2026-10-01' + INTERVAL 1 MONTH", "order_date >= current_date() - INTERVAL 32 DAYS AND datediff(current_date(), order_date) > 1"]


@pytest.mark.parametrize("where", PERIODS)
def test_the_same_month_in_every_spelling(where):
    shape = reads(f"SELECT SUM(amount) FROM s.orders WHERE region = 'west' AND ({where})", {"period": OCTOBER, "filters": {WEST}})
    assert (shape.window.start, shape.window.end) == OCTOBER and "unbounded" not in shape.flags and shape.today == date(2026, 11, 2)


@pytest.mark.parametrize("where, span", {"order_date LIKE '2026%'": ("2026-01-01", "2027-01-01"), "order_date LIKE '2026-10-05%'": ("2026-10-05", "2026-10-06"), "extract(YEAR FROM order_date) = 2026": ("2026-01-01", "2027-01-01"), "year(order_date) = 2026 AND quarter(order_date) = 3": ("2026-07-01", "2026-10-01"), "left(CAST(order_date AS STRING), 4) = '2026'": ("2026-01-01", "2027-01-01"),
                                         "left(CAST(order_date AS STRING), 10) = '2026-10-05'": ("2026-10-05", "2026-10-06"), "order_date = '2026-10-05'": ("2026-10-05", "2026-10-06"), "order_date IN ('2026-10-06', '2026-10-05')": ("2026-10-05", "2026-10-07"), "order_date >= date_sub(current_date(), 7) AND order_date < current_date()": ("2026-10-26", "2026-11-02"),
                                         "order_date >= '2026-10-05' AND order_date < DATE '2026-10-05' + INTERVAL 2 WEEKS": ("2026-10-05", "2026-10-19"), "order_date >= DATE '2026-10-05' - INTERVAL 1 YEAR AND order_date < '2026-10-05'": ("2025-10-05", "2026-10-05"), "order_date >= DATE '2026-10-05' + INTERVAL 1 MONTH - INTERVAL 1 DAY AND order_date < '2026-12-01'": ("2026-11-04", "2026-12-01")}.items())
def test_other_spans(where, span):
    reads(f"SELECT SUM(amount) FROM s.orders WHERE ({where})", {"period": tuple(map(date.fromisoformat, span))})


@pytest.mark.parametrize("where, why", {"order_date >= :start": "bound_parameter", "date_format(order_date, 'hh') = '10'": "unknown_format", "order_date = to_date('05/10/2026', 'dd/MM/yyyy')": "unknown_format", "order_date >= from_utc_timestamp(current_timestamp(), 'PST')": "unknown_function", "date_trunc('month', order_date) = my_udf(1)": "unknown_function",
                                        "order_date >= date_trunc('fortnight', current_date())": "unknown_unit", "datediff(MONTH, order_date, current_date()) = 1": "unknown_unit", "order_date >= current_date('PST')": "time_zone"}.items())
def test_a_period_that_is_not_followed_is_unknown_and_the_rest_stands(where, why):
    v = reads(f"SELECT SUM(amount) FROM s.orders WHERE region = 'west' AND {where}", {"period": None, "filters": {WEST}, "unknown": {"window": why}}, quality="partial")
    assert v.window is None


def test_open_ends_and_two_columns_of_time():
    for where in ("order_date >= '2026-10-01'", "order_date < '2026-10-01'", "order_date >= current_date() - 30", "NOT (order_date >= '2026-10-01')"):
        assert "unbounded" in reads(f"SELECT SUM(amount) FROM s.orders WHERE {where}", {"period": "open"}).flags
    reads("SELECT SUM(amount) FROM s.orders WHERE order_date >= '2026-10-01' AND ship_date < '2026-11-01'", {"period": None, "unknown": {"window": "several_time_columns"}})
    shape = reads("SELECT SUM(amount) FROM s.orders WHERE order_date >= '2026-10-01' AND order_date < '2026-11-01' OR region = 'west'", {"mixed": True})
    assert shape.window is None and {"mixed", "unbounded"} <= set(shape.flags)
    reads("SELECT SUM(amount) FROM s.orders WHERE birth_date > '1980-01-01'", {"filters": {limit("birth_date", ">", "1980-01-01")}})
    assert len(sqlshape.read("SELECT SUM(amount) FROM s.orders WHERE order_ts BETWEEN '2026-10-01' AND '2026-10-31'", AT).values[0][0].period) == 2      # the last day whole, or its first moment


SPLIT = {"SELECT region, SUM(amount) FROM s.orders GROUP BY region": {"keys": [col("region")]}, "SELECT region, SUM(amount) FROM s.orders GROUP BY 1": {"keys": [col("region")]}, "SELECT SUM(amount), region FROM s.orders GROUP BY 2": {"keys": [col("region")]}, "SELECT region AS r, SUM(amount) FROM s.orders GROUP BY r": {"keys": [col("region")]},
         "SELECT region, SUM(amount) FROM s.orders GROUP BY ALL": {"keys": [col("region")]}, "SELECT region, status, SUM(amount) FROM s.orders GROUP BY (region, status)": {"keys": [col("region"), col("status")]}, "SELECT lower(region) AS r, SUM(amount) FROM s.orders GROUP BY r": {"keys": [("fn", "lower", col("region"))]},
         "SELECT region, SUM(amount) FROM s.orders WHERE region = 'west' GROUP BY region": {"filters": {WEST}}, "SELECT region, SUM(amount) FROM s.orders WHERE region IN ('west', 'east') GROUP BY region": {"filters": {one_of("region", "west", "east")}, "keys": [col("region")]}, "SELECT 'all', SUM(amount) FROM s.orders GROUP BY 1": {},
         "SELECT date_trunc('month', order_date), SUM(amount) FROM s.orders WHERE order_date >= '2026-10-01' AND order_date < '2026-11-01' GROUP BY 1": {"period": OCTOBER}, "SELECT date_trunc('quarter', order_date), SUM(amount) FROM s.orders WHERE order_date >= '2026-10-01' AND order_date < '2026-11-01' GROUP BY 1": {"period": OCTOBER},
         "SELECT date_trunc('month', order_date), SUM(amount) FROM s.orders WHERE order_date >= '2026-10-01' AND order_date < '2026-11-02' GROUP BY 1": {"period": (date(2026, 10, 1), date(2026, 11, 2)), "keys": [("fn", "trunc", "month", col("order_date"))]},
         "SELECT order_date, SUM(amount) FROM s.orders WHERE order_date = '2026-10-01' GROUP BY 1": {"period": (date(2026, 10, 1), date(2026, 10, 2))}, "SELECT order_date, SUM(amount) FROM s.orders WHERE order_date >= '2026-10-01' AND order_date < '2026-11-01' GROUP BY 1": {"period": OCTOBER, "keys": [col("order_date")]},
         "SELECT region, SUM(amount) FROM s.orders GROUP BY region HAVING region = 'west'": {"filters": {WEST}}, "SELECT region, SUM(amount) FROM s.orders GROUP BY region HAVING SUM(amount) > 5": {"keys": [col("region")], "rows": {"having": True}}, "SELECT region, SUM(amount) AS t FROM s.orders GROUP BY region HAVING t > 5": {"keys": [col("region")], "rows": {"having": True}},
         "SELECT region, SUM(amount) FROM s.orders GROUP BY region ORDER BY 2 DESC LIMIT 5": {"keys": [col("region")], "rows": {"top": 5}}, "SELECT region, SUM(amount) FROM s.orders GROUP BY region LIMIT 5 OFFSET 2": {"keys": [col("region")], "rows": {"top": 5, "offset": True}},
         "SELECT region, SUM(amount) FROM (SELECT region, amount FROM s.orders) GROUP BY region": {"keys": [col("region")]}, "SELECT year(order_date), SUM(amount) FROM s.orders WHERE order_date >= '2026-01-01' AND order_date < '2027-01-01' GROUP BY 1": {"period": (date(2026, 1, 1), date(2027, 1, 1))},
         # some rows only
         "SELECT SUM(amount) FROM s.orders LIMIT 1": {}, "SELECT DISTINCT SUM(amount) FROM s.orders": {}, "SELECT SUM(amount) FROM s.orders ORDER BY 1": {}, "SELECT SUM(amount) FROM s.orders LIMIT 0": {"rows": {"offset": True}}, "SELECT SUM(amount) FROM s.orders OFFSET 1": {"rows": {"offset": True}},
         "SELECT SUM(amount) FROM (SELECT amount FROM s.orders LIMIT 100)": {"rows": {"limit": 100}}, "SELECT SUM(amount) FROM (SELECT amount FROM s.orders LIMIT 100 OFFSET 5)": {"rows": {"limit": 100, "offset": True}}, "SELECT SUM(amount) FROM (SELECT amount FROM s.orders LIMIT :n)": {"rows": {"limit": 0}},
         "SELECT SUM(amount) FROM s.orders TABLESAMPLE (10 PERCENT)": {"rows": {"sample": True}}, "SELECT SUM(amount) FROM (SELECT * FROM s.orders) TABLESAMPLE (10 PERCENT)": {"rows": {"sample": True}}, "SELECT SUM(amount) FROM (SELECT * FROM s.orders QUALIFY ROW_NUMBER() OVER (PARTITION BY order_id ORDER BY order_date) = 1)": {"rows": {"qualify": True}},
         "SELECT SUM(amount) FROM (SELECT DISTINCT amount FROM s.orders)": {"aggregate": "sum_distinct"}, "SELECT MAX(amount) FROM (SELECT DISTINCT amount FROM s.orders)": {"aggregate": "max"}, "SELECT SUM(amount) FROM (SELECT DISTINCT amount, region FROM s.orders)": {"rows": {"distinct": True}},
         "SELECT COUNT(customer_id) FROM (SELECT DISTINCT customer_id FROM s.orders)": {"aggregate": "count_distinct", "measure": col("customer_id")}, "SELECT COUNT(*) FROM (SELECT DISTINCT customer_id FROM s.orders WHERE customer_id IS NOT NULL)": {"aggregate": "count_distinct", "measure": col("customer_id")},
         "SELECT COUNT(*) FROM (SELECT DISTINCT customer_id FROM s.orders)": {"aggregate": "count", "measure": ROWS, "rows": {"distinct": True}, "unknown": {"measure": "distinct_rows", "aggregate": "distinct_rows"}},
         "SELECT SUM(amount) FROM s.orders VERSION AS OF 3": {"unknown": {"source": "older_version"}},
         # through names
         "WITH a AS (SELECT amount AS x FROM s.orders WHERE region = 'west') SELECT SUM(x) FROM a": {"filters": {WEST}}, "WITH a(x, r) AS (SELECT amount, region FROM s.orders) SELECT SUM(x) FROM a WHERE r = 'west'": {"filters": {WEST}}, "WITH a AS (SELECT * FROM s.orders), b AS (SELECT * FROM a WHERE region = 'west') SELECT SUM(amount) FROM b": {"filters": {WEST}},
         "SELECT SUM(y) FROM (SELECT tax, amount FROM s.orders) AS t(x, y)": {}, "SELECT SUM(t.x) FROM (SELECT amount AS x, tax AS amount FROM s.orders) t": {}, "SELECT SUM(orders.amount) FROM s.orders": {}, "SELECT SUM(s.orders.amount) FROM s.orders": {}, "SELECT SUM(o.amount) FROM s.orders AS o": {}, "(SELECT SUM(amount) FROM s.orders)": {},
         "SELECT SUM(o.amount.value) FROM s.orders o": {"measure": ("fn", "path", AMOUNT, ("lit", "value"))},
         # a total of totals
         "SELECT SUM(t) FROM (SELECT SUM(amount) AS t FROM s.orders GROUP BY region)": {}, "SELECT MAX(t) FROM (SELECT MAX(amount) AS t FROM s.orders GROUP BY region)": {"aggregate": "max"}, "SELECT MIN(t) FROM (SELECT MIN(amount) AS t FROM s.orders GROUP BY region)": {"aggregate": "min"}, "SELECT SUM(t) FROM (SELECT COUNT(*) AS t FROM s.orders GROUP BY region)": {"aggregate": "count", "measure": ROWS},
         "SELECT MAX(t) FROM (SELECT SUM(amount) AS t FROM s.orders GROUP BY region)": {"aggregate": "max_of_sum"}, "SELECT AVG(t) FROM (SELECT SUM(amount) AS t FROM s.orders GROUP BY region)": {"aggregate": "avg_of_sum"}, "SELECT MAX(t) FROM (SELECT MIN(amount) AS t FROM s.orders GROUP BY region)": {"aggregate": "max_of_min"}, "SELECT t FROM (SELECT SUM(amount) AS t FROM s.orders)": {},
         "SELECT AVG(t) FROM (SELECT SUM(amount) AS t FROM s.orders)": {}, "SELECT SUM(t) FROM (SELECT SUM(amount) / 1000 AS t FROM s.orders GROUP BY region)": {"divisor": 1000}, "SELECT SUM(t) FROM (SELECT SUM(amount) AS t FROM s.orders GROUP BY region) WHERE t > 5": {"rows": {"having": True}},
         "SELECT AVG(t) FROM (SELECT SUM(amount) AS t FROM s.orders WHERE region = 'west' GROUP BY region)": {"filters": {WEST}}, "SELECT SUM(t) FROM (SELECT SUM(amount) AS t, region FROM s.orders GROUP BY region) WHERE region = 'west'": {"filters": {WEST}}, "SELECT SUM(t) FROM (SELECT SUM(amount) AS t FROM s.orders GROUP BY region LIMIT 3)": {"rows": {"top": 3}},
         "SELECT a.t FROM (SELECT SUM(amount) AS t FROM s.orders) a CROSS JOIN (SELECT COUNT(*) AS n FROM s.orders) b": {}}


@pytest.mark.parametrize("sql", SPLIT)
def test_what_a_figure_is_split_by_and_which_rows_are_left(sql):
    shape = reads(sql, SPLIT[sql])
    assert ("grouped" in shape.flags) == bool(SPLIT[sql].get("keys"))


@pytest.mark.parametrize("sql, field, why", [
    ("SELECT region, status, SUM(amount) FROM s.orders GROUP BY ROLLUP(region, status)", "grain", "grouping_sets"), ("SELECT region, SUM(amount) FROM s.orders GROUP BY CUBE(region)", "grain", "grouping_sets"), ("SELECT region, SUM(amount) FROM s.orders GROUP BY GROUPING SETS ((region), ())", "grain", "grouping_sets"),
    ("SELECT region, SUM(amount) FROM s.orders GROUP BY 3", "grain", "unknown_syntax"), ("SELECT region, SUM(amount) FROM s.orders GROUP BY 0", "grain", "unknown_syntax"), ("SELECT my_udf(region), SUM(amount) FROM s.orders GROUP BY 1", "grain", "unknown_function"), ("SELECT SUM(amount), * FROM s.orders", "measure", "unknown_syntax"),
    ("SELECT SUM(amount) FROM IDENTIFIER('s.orders')", "source", "dynamic_table"), ("SELECT SUM(amount) FROM range(10)", "source", "table_function"), ("SELECT SUM(amount) FROM parquet.`/mnt/x/a.parquet`", "source", "file_path"), ("SELECT SUM(amount) FROM `dbfs:/x/y`", "source", "file_path"), ("SELECT SUM(a) FROM VALUES (1), (2) AS t(a)", "join", "values"),
    ("SELECT SUM(amount) FROM s.orders LATERAL VIEW explode(items) t AS item", "join", "explode"), ("SELECT SUM(o.amount) FROM s.orders o FULL JOIN s.customers c ON o.customer_id = c.customer_id", "join", "full_join"), ("SELECT SUM(o.amount) FROM s.orders o JOIN s.customers c ON o.customer_id > c.customer_id", "join", "join_condition"),
    ("SELECT SUM(o.amount) FROM s.orders o JOIN s.customers c ON o.customer_id = c.customer_id OR o.region = c.region", "join", "join_condition"), ("SELECT amount FROM s.orders", "aggregate", "no_aggregate"), ("SELECT * FROM s.orders", "measure", "no_figure"), ("SELECT 1", "measure", "no_figure"),
    ("SELECT COUNT(*) FROM (SELECT SUM(amount) AS t FROM s.orders GROUP BY region)", "measure", "nested_aggregate"), ("SELECT SUM(t) FROM (SELECT AVG(amount) AS t FROM s.orders GROUP BY region) WHERE t > 5", None, None), ("SELECT SUM(t) FROM (SELECT ROUND(SUM(amount) / 1000) AS t FROM s.orders GROUP BY region)", "measure", "rounded")])
def test_what_is_not_told_by_the_statement_is_named(sql, field, why):
    shape = sqlshape.read(sql, AT)
    for v in (v for alts in shape.values for v in alts):
        assert v.unknown.get(field) == why and set(v.unknown) <= {*sqlshape.FIELDS}
    assert (why in shape.reasons or why is None) and shape.quality == ("exact" if set(shape.reasons) <= sqlshape.DOUBTS else "partial")


@pytest.mark.parametrize("sql", ["SELECT SUM(amount) FROM (SELECT amount FROM s.orders UNION SELECT amount FROM s.b)", "SELECT SUM(amount) FROM (SELECT amount, region FROM s.orders UNION ALL SELECT amount FROM s.b)", "SELECT SUM(amount) FROM s.orders PIVOT (SUM(amount) FOR region IN ('west'))", "SELECT SUM(o.amount) FROM s.orders o NATURAL JOIN s.customers c",
                                 "SELECT SUM(y) FROM (SELECT amount, tax FROM s.orders) AS t(y)", "SELECT SUM(a.t) FROM (SELECT SUM(amount) AS t, region FROM s.orders GROUP BY region) a JOIN s.b ON a.region = b.region"])
def test_rows_that_are_not_followed_leave_every_field_unknown_and_the_tables_known(sql):
    shape = sqlshape.read(sql, AT)
    assert shape.quality == "partial" and "s.orders" in shape.tables
    for v in (v for alts in shape.values for v in alts):
        assert set(v.unknown) == set(sqlshape.FIELDS) and v.period == () and not v.filters


@pytest.mark.parametrize("sql, why", {None: "no_sql", "": "no_sql", " \n": "no_sql", ";": "not_a_query", "-- nothing": "not_a_query", "DELETE FROM s.orders": "not_a_query", "SHOW TABLES": "not_a_query", "SELECT 1; SELECT 2": "several_statements", "SELECT SUM( FROM": "unknown_syntax", "SELECT 'a": "unknown_syntax",
                                      "SELECT " + "1," * 20_000 + "1": "too_large"}.items(), ids=lambda x: str(x)[:30])
def test_what_is_no_readable_statement_is_refused_by_name(sql, why):
    shape = sqlshape.read(sql, AT)
    assert (shape.quality, shape.reasons, shape.values, shape.tables) == ("unreadable", [why], [], [])


def test_a_statement_up_to_the_longest_and_the_deepest_is_read():
    short = "SELECT SUM(amount) FROM s.orders"
    assert sqlshape.read(short + " " * (sqlshape.MAX_CHARS - len(short)), AT).quality == "exact"
    assert sqlshape.read(short + " " * (sqlshape.MAX_CHARS - len(short) + 1), AT).reasons == ["too_large"]
    branches = lambda n: " UNION ALL ".join(f"SELECT SUM(amount) FROM s.t{i}" for i in range(n))  # noqa: E731
    assert len(sqlshape.read(branches(100), AT).values) == 100 and sqlshape.read(branches(102), AT).reasons == ["too_large"]


def test_too_many_alternatives_are_not_followed():
    some = lambda n: " AND ".join(f"(a{i} = 1 OR b{i} = 1)" for i in range(n))  # noqa: E731
    assert sqlshape.read(f"SELECT SUM(amount) FROM s.orders WHERE {some(6)}", AT).reasons == []
    many = sqlshape.read(f"SELECT SUM(amount) FROM s.orders WHERE {some(7)}", AT)
    assert many.reasons == ["too_many_conditions"] and set(many.values[0][0].unknown) == {"window", "filter"} and not many.values[0][0].filters


JOINED = "SELECT SUM(o.amount) FROM s.orders o {} s.customers c ON o.customer_id = c.customer_id"


def test_which_rows_a_join_can_remove():
    inner, left = (sqlshape.read(JOINED.format(j), AT).values[0][0] for j in ("JOIN", "LEFT JOIN"))
    o, c = inner.owner, next(r for r in inner.refs if r != inner.owner)
    assert figure(inner) == figure(left) == PLAIN and inner.edges == left.edges == [((o, "customer_id", True), (c, "customer_id", True))]
    assert (inner.optional, left.optional) == (set(), {c})
    assert sqlshape.read(JOINED.format("JOIN"), AT).joins == [{"table": "s.customers", "kind": "inner"}] and sqlshape.read(JOINED.format("LEFT JOIN"), AT).joins == [{"table": "s.customers", "kind": "left"}]
    turned = sqlshape.read("SELECT SUM(o.amount) FROM s.customers c RIGHT JOIN s.orders o ON o.customer_id = c.customer_id", AT)
    assert turned.joins == [{"table": "s.customers", "kind": "left"}] and turned.values[0][0].tables == ["s.orders"]
    other = sqlshape.read("SELECT SUM(c.credit) FROM s.orders o LEFT JOIN s.customers c ON o.customer_id = c.customer_id", AT).values[0][0]
    assert other.tables == ["s.customers"] and other.edges
    assert sqlshape.read("SELECT SUM(o.amount) FROM s.orders o JOIN s.customers c USING (customer_id)", AT).values[0][0].edges[0][0][1:] == ("customer_id", True)
    assert sqlshape.read("SELECT SUM(o.amount) FROM s.orders o CROSS JOIN s.customers c", AT).values[0][0].edges == []


def test_a_condition_on_the_joined_table_counts_only_where_it_can_remove_rows():
    gold = one_of("tier", "gold")
    assert figure(sqlshape.read(JOINED.format("JOIN") + " AND c.tier = 'gold'", AT).values[0][0]) == PLAIN | {"filters": {gold}}
    kept = sqlshape.read(JOINED.format("LEFT JOIN") + " AND c.tier = 'gold'", AT).values[0][0]
    assert figure(kept) == PLAIN and {name for _, name in kept.pinned} == {"tier"}
    assert figure(sqlshape.read(JOINED.format("LEFT JOIN") + " WHERE c.tier = 'gold'", AT).values[0][0]) == PLAIN | {"filters": {gold}}


def test_rows_kept_because_another_table_has_them():
    for word, op in (("LEFT SEMI JOIN", "semi"), ("LEFT ANTI JOIN", "anti")):
        shape = sqlshape.read(JOINED.format(word), AT)
        v = shape.values[0][0]
        assert figure(v) == PLAIN | {"filters": {("customer_id", op, frozenset(), False)}} and shape.tables == ["s.orders", "s.customers"] and v.filters[0].ref == v.owner
    other = sqlshape.read("SELECT SUM(o.amount) FROM s.orders o LEFT SEMI JOIN s.customers c ON c.id = o.customer_id", AT).values[0][0]
    assert [(f.ref, f.column) for f in other.filters] == [(other.owner, "customer_id")]


@pytest.mark.parametrize("sql", ["SELECT SUM(amount) FROM s.orders, s.customers", "SELECT SUM(amount) FROM s.orders o JOIN s.customers c ON o.customer_id = c.customer_id", "SELECT SUM(amount) FROM s.orders CROSS JOIN s.customers",
                                 "SELECT COUNT(*) FROM s.orders o JOIN s.customers c ON o.customer_id = c.customer_id", "SELECT AVG(CASE WHEN o.status = 'open' THEN 1 ELSE 0 END) FROM s.orders o JOIN s.customers c ON o.customer_id = c.customer_id"])
def test_a_column_without_a_table_may_belong_to_either(sql):
    shape = sqlshape.read(sql, AT)
    assert [[v.tables for v in alts] for alts in shape.values] == [[["s.orders"], ["s.customers"]]] and shape.quality == "exact"


def test_a_condition_without_a_table_holds_and_two_columns_without_one_join():
    assert figure(sqlshape.read(JOINED.format("JOIN") + " WHERE region = 'west'", AT).values[0][0]) == PLAIN | {"filters": {WEST}}
    assert sqlshape.read(JOINED.format("JOIN") + " WHERE region = tier", AT).values[0][0].unknown == {"join": "join_condition"}


def test_branches_joined_in_two_ways():
    branch = "SELECT o.amount FROM {} o {} s.customers c ON o.customer_id = c.{}"
    both = lambda *second: sqlshape.read(f"SELECT SUM(amount) FROM ({branch.format('s.orders', 'JOIN', 'customer_id')} UNION ALL {branch.format(*second)})", AT).values[0][0].unknown  # noqa: E731
    assert both("s.orders", "JOIN", "customer_id") == {} and both("s.orders", "LEFT JOIN", "customer_id") == both("s.orders", "JOIN", "old_id") == {"join": "union_branches"}


CALENDAR = "SELECT SUM(o.amount) FROM s.orders o JOIN s.cal c ON {} WHERE c.cal_date >= '2026-10-01' AND c.cal_date < '2026-11-01'"


def test_a_period_on_a_calendar_is_the_period_of_the_rows_joined_to_it_on_the_day():
    v = sqlshape.read(CALENDAR.format("o.order_date = c.cal_date"), AT).values[0][0]
    assert figure(v) == PLAIN | {"period": OCTOBER} and (v.dated_on, v.dated_as) == ("order_date", "cal_date")
    assert figure(sqlshape.read(CALENDAR.format("to_date(o.order_ts) = c.cal_date"), AT).values[0][0]) == PLAIN | {"period": OCTOBER}
    for on, why in (("o.order_date = add_months(c.cal_date, 1)", "date_moved"), ("o.order_date = c.cal_date AND o.ship_date = c.cal_date", "date_moved"), ("o.cal_id = c.cal_id", "date_of_another_table")):
        moved = sqlshape.read(CALENDAR.format(on), AT)
        assert moved.values[0][0].unknown == {"window": why} and moved.values[0][0].period == () and moved.quality == "exact", on


BRANCH = "SELECT {} FROM (SELECT amount FROM s.orders{} UNION ALL SELECT {} FROM {}{})"


@pytest.mark.parametrize("parts, said", [
    (("SUM(amount)", "", "amount", "s.old", ""), {"tables": ["s.orders", "s.old"]}), (("AVG(amount)", "", "amount", "s.old", ""), {"tables": ["s.orders", "s.old"], "aggregate": "avg"}),
    (("SUM(amount)", " WHERE region = 'west'", "amount", "s.orders", " WHERE region = 'east'"), {"filters": {one_of("region", "west", "east")}}), (("SUM(amount)", " WHERE region = 'west'", "amount", "s.old", " WHERE region = 'west'"), {"tables": ["s.orders", "s.old"], "filters": {WEST}}),
    (("SUM(amount)", " WHERE region = 'west'", "amount", "s.orders", " WHERE region IN ('west', 'east')"), {"filters": {one_of("region", "west", "east")}, "rows": {"repeated": True}}), (("MAX(amount)", " WHERE region = 'west'", "amount", "s.orders", " WHERE region IN ('west', 'east')"), {"aggregate": "max", "filters": {one_of("region", "west", "east")}}),
    (("SUM(amount)", "", "amount", "s.orders", ""), {"rows": {"repeated": True}}), (("SUM(amount)", " WHERE region = 'west' AND status = 'open'", "amount", "s.orders", " WHERE region = 'east' AND status = 'open'"), {"filters": {one_of("region", "west", "east"), OPEN}}),
    (("SUM(amount)", " WHERE order_date >= '2026-10-01' AND order_date < '2026-10-11'", "amount", "s.orders", " WHERE order_date >= '2026-10-11' AND order_date < '2026-11-01'"), {"period": OCTOBER}),
    (("SUM(amount)", " WHERE order_date >= '2026-10-01' AND order_date < '2026-10-12'", "amount", "s.orders", " WHERE order_date >= '2026-10-11' AND order_date < '2026-11-01'"), {"period": OCTOBER, "rows": {"repeated": True}}),
    (("SUM(amount)", "", "tax", "s.old", ""), {"tables": ["s.orders", "s.old"], "unknown": {"measure": "union_branches"}}), (("SUM(amount)", "", "amount / 100", "s.old", ""), {"tables": ["s.orders", "s.old"], "unknown": {"measure": "union_branches"}}),
    *[((f"{f}(amount)", "", "amount", "s.old", ""), {"tables": ["s.orders", "s.old"], "aggregate": name, "unknown": {"aggregate": "union_branches"}}) for f, name in (("MEDIAN", "median"),)], (("COUNT(DISTINCT amount)", "", "amount", "s.old", ""), {"tables": ["s.orders", "s.old"], "aggregate": "count_distinct", "unknown": {"aggregate": "union_branches"}}),
    (("SUM(amount)", " WHERE order_date >= '2026-10-01'", "amount", "s.old", " WHERE ship_date >= '2026-10-01'"), {"tables": ["s.orders", "s.old"], "period": "open", "unknown": {"window": "union_branches"}}),
    (("SUM(amount)", " WHERE region = 'west'", "amount", "s.old", ""), {"tables": ["s.orders", "s.old"], "filters": {WEST}, "unknown": {"filter": "union_branches"}})])
def test_one_figure_over_several_branches(parts, said):
    reads(BRANCH.format(*parts), said)


def test_branches_that_are_cut_in_two_ways_are_not_put_together():
    shape = sqlshape.read(BRANCH.format("SUM(amount)", " WHERE region = 'west'", "amount", "s.orders", " WHERE status = 'open'"), AT)
    assert shape.values[0][0].unknown == dict.fromkeys(("window", "filter", "rows"), "union_branches")
    two = sqlshape.read("SELECT SUM(amount) FROM s.orders UNION ALL SELECT SUM(amount) FROM s.old", AT)
    assert [[v.tables for v in alts] for alts in two.values] == [[["s.orders"]], [["s.old"]]]
    stars = sqlshape.read("SELECT SUM(amount) FROM (SELECT * FROM s.orders UNION ALL SELECT * FROM s.old)", AT)
    assert figure(stars.values[0][0]) == PLAIN | {"tables": ["s.orders", "s.old"]}


@pytest.mark.parametrize("text, meant", {"amount": (None, AMOUNT, 1), "Amount": (None, AMOUNT, 1), "SUM(amount)": ("sum", AMOUNT, 1), "SUM(amount) / 100": ("sum", AMOUNT, 100), "SUM(amount / 100) / 10": ("sum", AMOUNT, 1000), "amount / 100": (None, AMOUNT, 100), "qty * amount": (None, ("fn", "*", AMOUNT, col("qty")), 1),
                                         "COUNT(*)": ("count", ROWS, 1), "SUM(amount) FILTER (WHERE region = 'west')": None, "SUM(amount) + 1": None, "my_udf(amount)": None, "amount, tax": None, "SUM(": None, "": None, "*": None, "1; DROP TABLE t": None}.items())
def test_a_measure_given_as_text(text, meant):
    assert sqlshape.expression(text) == meant


def test_date_conditions_given_as_text():
    ck = periods.clock(AT)
    month = sqlshape.moments(["order_date >= '2026-10-01'", "order_date < '2026-11-01'"], ck)
    assert [(periods.as_interval(p).start, periods.as_interval(p).end) for p in month] == [OCTOBER]
    assert sqlshape.moments(["order_date >= '2026-10-01' AND order_date < '2026-11-01'", "order_date IS NOT NULL"], ck) == month
    for text in ([], ["region = 'west'"], ["order_date >= '2026-10-01'", "region = 'west'"], ["order_date >= '2026-10-01' OR region = 'west'"], ["order_date >= :start"], ["order_date >= "], ["region IS NOT NULL", "order_date >= '2026-10-01'"]):
        assert sqlshape.moments(text, ck) == (), text


def test_what_else_a_shape_tells():
    shape = sqlshape.read("SELECT o.region AS place, SUM(o.amount * o.qty) AS total, MAX(c.`first name`) FROM s.orders o JOIN s.customers c ON o.customer_id = c.customer_id WHERE o.region IN ('west', 'east') AND o.status = 'open' AND o.period = 'last_month' GROUP BY 1", AT)
    assert shape.lineage["place"] == ["s.orders.region"] and shape.lineage["total"] == ["s.orders.amount", "s.orders.qty"]
    assert shape.filters == {"region": ["east", "west"], "status": "open"} and shape.periods == ["last_month"] and shape.aggregates == ["sum", "max"]
    assert [n for n, _ in shape.renames] == ["place", "total"] and shape.odd == {"first_name"} and shape.flags == ["grouped"]
    assert shape.values[0][0].label is None or shape.values[0][0].label[1] == "last_month"
    assert sqlshape.read("SELECT SUM(amount) FROM s.orders WHERE period = 'last_30_days'", AT).values[0][0].label[1] == "last_30_days"
    assert sqlshape.read("SELECT SUM(amount) FROM s.orders WHERE period = 'last_30_days' AND order_date > '2026-10-01'", AT).values[0][0].label is None
    assert sqlshape.read("SELECT SUM(amount) FROM s.orders WHERE region = 'last_30_days'", AT).values[0][0].label is None and sqlshape.read("SELECT SUM(amount) FROM s.orders WHERE period = 30", AT).values[0][0].label is None


def test_a_relative_date_needs_to_know_when_it_was_asked():
    q = "SELECT SUM(amount) FROM s.orders WHERE order_date >= current_date() - 7 AND order_date < current_date()"
    unknown = sqlshape.read(q, None)
    assert "window" in unknown.values[0][0].unknown and unknown.today is None
    fixed = sqlshape.read("SELECT SUM(amount) FROM s.orders WHERE order_date >= '2026-10-01' AND order_date < '2026-11-01'", None)
    assert fixed.quality == "exact" and (fixed.window.start, fixed.window.end) == OCTOBER
    late = sqlshape.read(q, "2026-11-02T23:30:00Z", tz="Europe/Berlin")
    assert late.window.end == date(2026, 11, 3) == late.today
