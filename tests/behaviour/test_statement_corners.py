"""Where a statement stops being one the reader can follow, and what it says then: files read by their path, tables joined by what
is written beside them, groups that split nothing, branches put together. One pair each time: the statement that is followed, and the
one a word away from it that is not, or that means something else."""
from datetime import date

import pytest

from core import sqlshape
from tests.behaviour.test_shape import AMOUNT, AT, OCTOBER, ROWS, but, col, figure, limit, one_of, reads

A = "SELECT SUM(amount) FROM s.orders"
OCT = "order_date >= '2026-10-01' AND order_date < '2026-11-01'"
ALL_LOST = {"source", "measure", "aggregate", "window", "filter", "join", "grain", "rows"}


def one(sql):
    """The only figure of a statement."""
    shape = sqlshape.read(sql, AT)
    assert len(shape.values) == 1 and len(shape.values[0]) == 1, (sql, shape.values)
    return figure(shape.values[0][0]), shape


# ---- what is read ------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("table, known", {"csv.`orders`": "csv.orders", "csv.orders_2": "csv.orders_2", "CSV.`a b`": None, "json.`2026-10`": None, "sales.`a b`": "sales.a b", "main.csv.`a b`": "main.csv.a b", "parquet.`/home/ann/pay.parquet`": None, "`s3://b/x`": None,
                                          "x.`a\\b`": None, "x.`a@b`": None}.items())
def test_a_file_read_by_its_path_is_kept_nowhere(table, known):
    got, shape = one(f"SELECT SUM(amount) FROM {table}")
    assert got["tables"] == [known] and (got["unknown"] == {} if known else got["unknown"] == {"source": "file_path"})
    asked, shape = one(f"{A} WHERE id IN (SELECT id FROM {table})")
    assert shape.tables == ["s.orders", *([known] if known else [])]


def test_the_tables_a_condition_looks_into():
    names = lambda sql: one(sql)[1].tables[1:]  # noqa: E731
    assert "c" not in names(f"WITH c AS (SELECT id FROM s.customers) {A} WHERE cid IN (SELECT id FROM c)") and names(f"WITH c AS (SELECT id FROM s.customers) {A} WHERE cid IN (SELECT id FROM s.c)") == ["s.c"] and names(f"{A} WHERE cid IN (SELECT id FROM c)") == ["c"] and names(A) == []


def test_a_table_behind_a_name_that_only_a_condition_uses():
    assert "s.customers" in one(f"WITH c AS (SELECT id FROM s.customers) {A} WHERE cid IN (SELECT id FROM c)")[1].tables
    assert one(f"WITH a AS (SELECT id FROM s.x), b AS (SELECT id FROM a JOIN s.y USING (id)) {A} WHERE EXISTS (SELECT 1 FROM b)")[1].tables == ["s.orders", "s.x", "s.y"]
    assert one(f"{A} WHERE cid IN (WITH c AS (SELECT id FROM s.customers) SELECT id FROM c)")[1].tables == ["s.orders", "s.customers"]


@pytest.mark.parametrize("sql", ["(SELECT SUM(amount) FROM s.orders) LIMIT 5", "SELECT 1 LATERAL VIEW explode(array(1)) t AS x", "SELECT SUM(a) FROM s.orders AS t(a, b)", "SELECT SUM(o.amount) FROM s.orders o JOIN (SELECT MAX(d) AS d FROM s.cal) m ON o.d = m.d"])
def test_rows_nobody_can_follow(sql):
    assert set(one(sql)[0]["unknown"]) == ALL_LOST and one(sql)[1].quality == "partial"


@pytest.mark.parametrize("sql", ["SELECT SUM(amount) FROM (SELECT z.* FROM s.orders o)", "SELECT SUM(amount) FROM (SELECT * EXCEPT (tax) FROM s.orders)"])
def test_columns_nobody_can_name(sql):
    got, _ = one(sql)
    assert got["tables"] == ["s.orders"] and set(got["unknown"]) == {"measure", "aggregate"} and got["measure"] != AMOUNT


def test_rows_side_by_side():
    reads("SELECT SUM(o.amount) FROM s.customers c, s.orders o WHERE o.cid = c.id", {})
    reads("SELECT SUM(o.amount) FROM s.a a, s.b b, s.orders o WHERE o.cid = a.id AND a.x = b.x", {})
    reads("SELECT SUM(o.amount) FROM s.orders o CROSS JOIN (SELECT 1 AS x) m", {})
    reads("SELECT SUM(a.amount) FROM (SELECT * FROM s.orders) a JOIN (SELECT * FROM s.b) b USING (k)", {})
    shape = sqlshape.read("SELECT SUM(amount) FROM s.a JOIN s.b USING (k) JOIN s.c USING (k)", AT)
    assert [v.tables for v in shape.values[0]] == [["s.a"], ["s.b"], ["s.c"]], "without a name before it, the column may be anybody's"
    got = sqlshape.read("SELECT SUM(o.amount) FROM s.orders o JOIN s.customers c ON o.cid = c.id WHERE c.region LIKE 'we%' AND o.status NOT LIKE 'x%' AND o.kind = 'a'", AT).values[0][0]
    assert {(got.refs[f.ref], f.column) for f in got.filters} == {("s.customers", "region"), ("s.orders", "status"), ("s.orders", "kind")}


@pytest.mark.parametrize("on, edge", {"o.cid = c.id": ("cid", True, "id", True), "CAST(o.cid AS STRING) = c.id": ("cid", True, "id", True), "to_date(o.at) = c.d": ("at", "day", "d", True), "date_trunc('DAY', o.at) = c.d": ("at", "day", "d", True), "date_trunc('MONTH', o.at) = c.d": ("at", False, "d", True),
                                     "upper(o.cid) = c.id": ("cid", False, "id", True), "c.id = o.cid": ("id", True, "cid", True)}.items())
def test_what_joins_two_tables(on, edge):
    v = sqlshape.read(f"SELECT SUM(o.amount) FROM s.orders o JOIN s.c c ON {on}", AT).values[0][0]
    (a, b), = v.edges
    assert (a[1], a[2], b[1], b[2]) == edge and {v.refs[a[0]], v.refs[b[0]]} == {"s.orders", "s.c"} and "join" not in v.unknown


@pytest.mark.parametrize("on", ["o.cid > c.id", "o.cid = c.id + o.x", "region = status", "o.cid = foo(c.id)"])
def test_what_is_no_plain_join(on):
    assert all(v.unknown.get("join") == "join_condition" for v in sqlshape.read(f"SELECT SUM(o.amount) FROM s.orders o JOIN s.c c ON {on}", AT).values[0])


def test_what_is_added_up_when_it_cannot_be_told():
    tables = lambda total: [v.tables[0] for v in sqlshape.read(f"SELECT {total} FROM s.orders o JOIN s.c c ON o.cid = c.id", AT).values[0]]  # noqa: E731
    assert tables("COUNT(*)") == tables("SUM(amount + 1)") == tables("SUM(foo(amount))") == ["s.orders", "s.c"] and tables("SUM(c.amount)") == ["s.c"] and tables("SUM(o.amount)") == ["s.orders"]
    assert one("SELECT SUM(foo()) FROM s.orders o JOIN s.c c ON o.cid = c.id")[0]["unknown"]["source"] == "unknown_function" and "source" not in one("SELECT SUM(foo()) FROM s.orders")[0]["unknown"]


# ---- one total ---------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("total, said", {
    "SUM(CASE WHEN status <> 'open' THEN amount ELSE 0 END)": {"filters": {but("status", "open")}}, "SUM(CASE WHEN status = 'open' THEN amount ELSE NULL END)": {"filters": {one_of("status", "open")}},
    "SUM(COALESCE(amount, tax, 0))": {"measure": ("fn", "coalesce", AMOUNT, col("tax"), ("lit", 0))}, "AVG(CASE WHEN status = 'open' THEN 1 ELSE 0 END)": {"aggregate": "rate", "measure": ("fn", "is", col("status"), ("lit", "open"))},
    "COUNT_IF(status IN ('open', 'late')) / COUNT(*)": {"aggregate": "rate", "measure": ("fn", "is", col("status"), ("lit", "late"), ("lit", "open"))}, "COUNT_IF(status = 'closed') / COUNT(*)": {"aggregate": "rate", "measure": ("fn", "is", col("status"), ("lit", "closed"))}}.items())
def test_a_condition_inside_a_total(total, said):
    reads(f"SELECT {total} FROM s.orders", said)


@pytest.mark.parametrize("total", ["SUM(CASE WHEN status = 'open' THEN NULL ELSE 0 END)", "SUM(CASE WHEN status = 'open' THEN tax ELSE amount END)", "foo_sum(amount)", "my_sum(amount, 2)", "SUM(amount) RESPECT NULLS", "FIRST(amount) IGNORE NULLS", "SUM(SUM(amount))", "format_number(SUM(amount), '#.#')",
                                   "foo(SUM(amount), 2)", "floor(SUM(amount), 2)", "SUM(amount) + 1", "MEDIAN(CASE WHEN status = 'open' THEN amount END)"])
def test_a_total_that_cannot_be_followed(total):
    got, shape = one(f"SELECT {total} FROM s.orders")
    assert {"measure", "aggregate"} & set(got["unknown"])


@pytest.mark.parametrize("part", ["status = NULL", "status = region", "lower(status) = 'open'", "status <> 'open'", "order_date = '2026-10-01'", "amount > 5", "length(status) = 4", "status = 'open' AND region = 'west'", "month = '2026-10'"])
def test_what_is_no_share(part):
    """A share names one column and the values that count. Everything else is two totals, and no one of them."""
    assert one(f"SELECT COUNT_IF({part}) / COUNT(*) FROM s.orders")[0]["unknown"]["aggregate"] == "several_aggregates"


def test_a_total_of_totals():
    inner = lambda total, x="SUM": f"SELECT {x}(x) FROM (SELECT region, {total} AS x FROM s.orders GROUP BY region)"  # noqa: E731
    reads(inner("COUNT(*)"), {"aggregate": "count", "measure": ROWS}), reads(inner("MAX(amount)", "MAX"), {"aggregate": "max"}), reads(inner("SUM(amount) / 100"), {"divisor": 100}), reads(inner("SUM(amount)", "MAX"), {"aggregate": "max_of_sum"}), reads(inner("SUM(amount)", "AVG"), {"aggregate": "avg_of_sum"})


# ---- which rows ------------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("where, said", {
    "(region = 'west') = true": {one_of("region", "west")}, "(region = 'west') = false": {but("region", "west")}, "false = (region = 'west')": {but("region", "west")}, "true = (region = 'west')": {one_of("region", "west")}, "region LIKE 'west'": {one_of("region", "west")},
    "amount BETWEEN 1 AND 5": {limit("amount", ">=", 1), limit("amount", "<=", 5)}, "(region = 'west' AND status = 'open') OR (region = 'west' AND status = 'late')": {one_of("region", "west"), one_of("status", "open", "late")}, "(region = 'west' AND status = 'open') OR region = 'west'": {one_of("region", "west")},
    "region IS NULL OR region IS NOT NULL": set(), "region IN ('west') OR region NOT IN ('west', 'east')": {but("region", "east")}, "region = 'west' OR region <> 'west'": {("region", "notnull", frozenset(), False)}, "region NOT IN ('a', 'b') OR region NOT IN ('b', 'c')": {but("region", "b")},
    "region IS NULL OR region = 'west'": {("region", "other", frozenset(), False)}, "region IS NOT NULL OR region = 'west'": {("region", "other", frozenset(), False)}, "(region = 'west' AND status = 'open') OR (region = 'east' AND status = 'late')": {("region", "other", frozenset(), False)},
    "LEFT(region, 4) = 'west'": {("region", "other", frozenset(), False)}, "exists(tags, t -> t = 'x')": {("tags", "other", frozenset(), False)}}.items())
def test_what_two_conditions_keep_together(where, said):
    if where.startswith("(region = 'west' AND status = 'open') OR (region = 'east'"):
        got, _ = one(f"{A} WHERE {where}")
        assert {f[1] for f in got["filters"]} == {"other"} and got["unknown"] == {}
    else:
        reads(f"{A} WHERE {where}", {"filters": said})


@pytest.mark.parametrize("where, lost", {"amount BETWEEN SYMMETRIC 5 AND 1": {"window", "filter"}, "(region = 'west')::boolean": {"filter"}, "(status <> 'open') IS NOT TRUE": {"filter"}, "(order_date >= '2026-10-01') IS NOT TRUE": {"window"}, "order_date = foo(ship_date)": {"window"},
                                         "order_date = foo(region)": {"window", "filter"}, "LEFT(month, 7) = '2026-10'": {"window"}, "SUBSTRING(order_date, 2, 7) = '2026-10'": {"window"}, "SUBSTRING(order_date, 1, 5) = '2026-'": {"window"}, "period = 'last_30_days'": {"window"}, "SUBSTRING(order_date, 1, n) = '2026-10'": {"window"}}.items())
def test_which_half_of_a_condition_is_not_known(where, lost):
    got, _ = one(f"{A} WHERE {where} AND kind = 'a'")
    assert set(got["unknown"]) == lost and one_of("kind", "a") in got["filters"]


def test_alternatives_where_only_the_date_is_not_known():
    got, _ = one(f"{A} WHERE {OCT} AND (region = 'a' AND order_date = :x OR region = 'b')")
    assert got["filters"] == {one_of("region", "a", "b")} and got["period"] is None and set(got["unknown"]) == {"window"}


@pytest.mark.parametrize("start", ["add_months(DATE '2026-11-01', -1)", "add_months(DATE '2026-11-01', 1 * -1)", "date_add(DATE '2026-11-01', -(31))", "date_sub(DATE '2026-11-01', 31)", "dateadd(MONTH, -1, DATE '2026-11-01')", "DATE '2026-11-01' - INTERVAL 1 MONTH", "DATE '2026-11-01' - INTERVAL '31' DAY",
                                   "add_months(DATE '2026-12-01', -2)", "date_add(DATE '2026-09-29', 2)"])
def test_a_date_moved_by_some_days_or_months(start):
    reads(f"{A} WHERE order_date >= {start} AND order_date < DATE '2026-11-01'", {"period": OCTOBER})


@pytest.mark.parametrize("where, start", {"LEFT(order_date, 7) = '2026-10'": OCTOBER, "LEFT(CAST(order_date AS STRING), 7) = '2026-10'": OCTOBER, "SUBSTRING(order_date, 0, 7) = '2026-10'": OCTOBER, "SUBSTRING(order_date, 1, 7) = '2026-10'": OCTOBER, "LEFT(order_date, 4) = '2026'": (date(2026, 1, 1), date(2027, 1, 1)),
                                          "LEFT(order_date, 10) = '2026-10-05'": (date(2026, 10, 5), date(2026, 10, 6)), "year(to_date(order_date)) = 2026": (date(2026, 1, 1), date(2027, 1, 1)), "year(to_date(to_timestamp(order_date))) = 2026": (date(2026, 1, 1), date(2027, 1, 1))}.items())
def test_the_first_letters_of_a_date(where, start):
    reads(f"{A} WHERE {where}", {"period": start})


# ---- groups ------------------------------------------------------------------------------------------------------------------------------
YEAR = ("2026-01-01", "2027-01-01")


@pytest.mark.parametrize("column, span, key, splits", [
    ("order_date", YEAR, "year(order_date)", False), ("order_date", YEAR, "quarter(order_date)", True), ("order_date", YEAR, "order_date", True), ("order_date", ("2026-10-01", "2026-11-01"), "month(order_date)", False), ("order_date", ("2026-10-01", "2026-11-02"), "month(order_date)", True),
    ("order_date", ("2026-10-05", "2026-10-06"), "order_date", False), ("order_ts", ("2026-10-05", "2026-10-06"), "order_ts", True), ("order_ts", ("2026-10-05", "2026-10-06"), "CAST(order_ts AS DATE)", False), ("order_date", ("2024-01-01", "2027-01-01"), "year(order_date)", True),
    ("order_date", ("2026-01-05", "2026-01-12"), "date_trunc('week', order_date)", False), ("order_date", ("2026-01-06", "2026-01-13"), "date_trunc('week', order_date)", True), ("order_date", ("2026-10-01", "2026-11-01"), "ship_date", True), ("order_date", ("2026-10-01", "2026-11-01"), "'all'", False)])
def test_a_group_that_splits_nothing(column, span, key, splits):
    got, _ = one(f"{A} WHERE {column} >= '{span[0]}' AND {column} < '{span[1]}' GROUP BY {key}")
    assert (len(got["keys"]) == 1) is splits and got["unknown"] == {} and len(one(f"{A} WHERE {column} >= '{span[0]}' AND {column} < '{span[1]}' GROUP BY {key}, region")[0]["keys"]) == 1 + splits


@pytest.mark.parametrize("where, splits", {"month = '2026-10'": False, "month >= '2026-10'": True, "month IN ('2026-10', '2026-09')": True}.items())
def test_a_group_by_a_column_of_periods(where, splits):
    assert one(f"{A} WHERE {where} GROUP BY month")[0]["keys"] == [col("month")] * splits


def test_a_group_held_to_one_value():
    assert one(f"{A} WHERE region = 'west' GROUP BY region")[0]["keys"] == [] and one(f"{A} WHERE region IN ('west', 'east') GROUP BY region")[0]["keys"] == [col("region")] and one(f"{A} WHERE region = 'west' GROUP BY region, status")[0]["keys"] == [col("status")]
    assert one(f"{A} WHERE {OCT} GROUP BY foo(order_date)")[0]["unknown"] == {"grain": "unknown_function"}
    joined = "SELECT SUM(o.amount) FROM s.orders o {} JOIN s.customers c ON o.cid = c.id AND c.region = 'west' GROUP BY c.region"
    assert one(joined.format(""))[0]["keys"] == []


def test_a_group_by_a_column_of_an_optional_table():
    assert one("SELECT SUM(o.amount) FROM s.orders o LEFT JOIN s.customers c ON o.cid = c.id AND c.region = 'west' GROUP BY c.region")[0]["keys"] == [col("region")]


# ---- branches ------------------------------------------------------------------------------------------------------------------------------
def both(a, b, total="SUM(amount)", other=None, rows="s.orders"):
    return f"SELECT SUM(x) FROM (SELECT {total} AS x FROM {rows} WHERE {a} UNION ALL SELECT {other or total} AS x FROM {rows} WHERE {b})"


def test_branches_that_differ_in_one_condition():
    both_ = {"filters": {one_of("region", "west", "east")}}
    reads(both("region = 'west'", "region = 'east'"), both_), reads(both("region = 'west' AND status = 'open'", "region = 'east' AND status = 'open'"), {"filters": {*both_["filters"], one_of("status", "open")}})
    reads(both("region = 'west'", "region IN ('east', 'west')"), {**both_, "rows": {"repeated": True}}), reads(both("region = 'west' AND status = 'open'", "region IN ('east', 'west') AND status = 'open'"), {"filters": {*both_["filters"], one_of("status", "open")}, "rows": {"repeated": True}})
    three = "SELECT SUM(amount) FROM (" + " UNION ALL ".join(f"SELECT amount FROM s.orders WHERE region = '{r}'" for r in "abc") + ")"
    reads(three, {"filters": {one_of("region", *"abc")}})


@pytest.mark.parametrize("sql, lost", [(both("region = 'west'", "region = 'east'", other="SUM(amount) / 100"), {"measure"}), (both("region = 'west'", "region = 'east'", other="SUM(tax)"), {"measure"}), (both("region = 'west'", "region = 'east'", other="COUNT(amount)"), {"aggregate"}),
                                       (both("region = 'west' AND status = 'open'", "region = 'east' AND status = 'late'"), {"window", "filter", "rows"}), (both("region = 'west'", "status = 'late'"), {"window", "filter", "rows"}), (both("region = 'west'", "region <> 'east'"), {"window", "filter", "rows"}),
                                       (both("region = 'west'", "region = 'east' AND order_date >= '2026-10-01'"), {"window", "filter", "rows"})])
def test_branches_that_are_no_one_figure(sql, lost):
    assert set(one(sql)[0]["unknown"]) == lost


@pytest.mark.parametrize("second, same", [("JOIN s.c c ON o.cid = c.id", True), ("JOIN s.c c ON o.cid = c.other", False), ("LEFT JOIN s.c c ON o.cid = c.id", False), ("JOIN s.d c ON o.cid = c.id", False)])
def test_branches_joined_the_same_way(second, same):
    branch = lambda j, r: f"SELECT SUM(o.amount) AS x FROM s.orders o {j} WHERE o.region = '{r}'"  # noqa: E731
    got, _ = one(f"SELECT SUM(x) FROM ({branch('JOIN s.c c ON o.cid = c.id', 'west')} UNION ALL {branch(second, 'east')})")
    assert ("join" not in got["unknown"]) is same
