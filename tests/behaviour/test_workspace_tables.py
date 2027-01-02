"""What the workspace adapter says about a table, from commits, policies and lineage written out by hand. Each limit is tried on both
sides, and what could not be read is never taken for "there is nothing"."""
import re
from datetime import timedelta

import pytest

from core import certified, controls, databricks_platform as dp, util
from core.databricks_platform import NotConfigured
from core.log import set_setting
from core.platform import Edge, Health, Unavailable, Visibility
from tests.behaviour.desk import START, WHO
from tests.behaviour.test_workspace_calls import clock, failure, platform  # noqa: F401

T = "main.s.orders"
NOW = START


def ago(hours):
    return util.iso(NOW - timedelta(hours=hours))


class Warehouse:
    """The table metadata, answered by the first word in a statement that fits."""
    def __init__(self, p, **answers):
        self.real, self.answers, self.asked = p.store, answers, []
        p.store = self
        self.p = p

    def __getattr__(self, name):
        return getattr(self.real, name)

    def _run(self, sql, params):
        for word, rows in self.answers.items():
            if word in sql:
                self.asked.append((sql, params))
                rows = rows(sql, params) if callable(rows) else rows
                if isinstance(rows, Exception):
                    raise rows
                return rows
        return self.real._run(sql, params)


def commits(*rows):
    """(hours ago, operation, rows) or with a version to go back to; numbered from 10."""
    out = []
    for k, (h, op, *more) in enumerate(rows):
        n = more[0] if more else 100
        out.append({"version": 10 + k, "timestamp": ago(h), "operation": op, "operationMetrics": {} if n is None else {"numOutputRows": str(n)}, "operationParameters": {"version": str(more[1])} if len(more) > 1 else {}})
    return out


def health(*rows, at=True, over=None, first=10, **answers):
    util.set_now(NOW)
    p = platform(over)
    made = commits(*rows)
    for c in made:
        c["version"] += first - 10
    w = Warehouse(p, HISTORY=lambda sql, params: sorted(made, key=lambda c: -c["version"])[: int(sql.split("LIMIT ")[1])], **answers)
    return p.asset_health(T, util.iso(NOW) if at else None), p, w


# ---- fresh or stale ------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("rows, fresh, age", [
    ([(900, "WRITE"), (35.9, "WRITE")], True, 35.9), ([(900, "WRITE"), (36, "MERGE")], True, 36), ([(900, "WRITE"), (36.1, "WRITE")], False, 36.1), ([(900, "WRITE"), (1, "OPTIMIZE")], False, 900), ([(900, "WRITE"), (1, "DELETE")], False, 900), ([(900, "WRITE"), (1, "UPDATE")], False, 900),
    ([(900, "WRITE"), (1, "WRITE", 0)], None, 900), ([(900, "WRITE"), (37, "WRITE", 0)], False, 900), ([(900, "WRITE"), (1, "WRITE", None)], True, 1), ([(900, "WRITE"), (1, "SOMETHING NEW")], None, None), ([(900, "WRITE"), (40, "SOMETHING NEW")], False, None), ([(900, "WRITE"), (30, "WRITE"), (1, "SOMETHING NEW")], True, None),
    ([(900, "WRITE"), (1, "TRUNCATE")], None, None), ([(900, "WRITE"), (50, "TRUNCATE")], False, None), ([(900, "CREATE TABLE")], False, None), ([(900, "WRITE"), (1, "TRUNCATE"), (0.5, "streaming_update")], True, 0.5),
    ([(900, "WRITE"), (20, "WRITE"), (1, "RESTORE", None, 10)], False, 900), ([(900, "WRITE"), (20, "WRITE"), (1, "RESTORE", None, 11)], True, 20), ([(900, "WRITE"), (1, "RESTORE", None, 5)], None, None)])
def test_when_a_table_is_fresh(rows, fresh, age):
    h, *_ = health(*rows)
    assert (h.fresh, h.age_hours, h.asset_type) == (fresh, age, "table") and h.known is (fresh is not None or (h.changed_hours_before or 99) <= 24)


def test_how_late_a_load_may_be_is_set_per_table():
    for hours, allowed, fresh in ((9, 6, True), (9.1, 6, False), (74, 50, True), (76, 50, False)):
        h, p, _ = health((900, "WRITE"), (hours, "WRITE"), over={"thresholds": {"expected_refresh_hours": {T: allowed}}})
        assert h.fresh is fresh
    assert health((900, "WRITE"), (1, "odd"))[1].gaps() == [{"what": "history", "reason": "malformed"}] and health((900, "WRITE"), (40, "odd"))[1].gaps() == [] and health((900, "WRITE"), (1, "WRITE", 0))[1].gaps() == []


def test_the_history_is_read_back_far_enough():
    """Fifty commits of housekeeping since the last load: it reads on, five hundred and then five thousand."""
    many = [(900, "WRITE")] + [(800 - k, "OPTIMIZE") for k in range(600)]
    h, p, w = health(*many)
    assert h.fresh is False and h.age_hours == 900 and [s.split("LIMIT ")[1] for s, _ in w.asked] == ["50", "500", "5000"] and "`main`.`s`.`orders`" in w.asked[0][0]
    h, p, w = health(*many[:30] + [(1, "WRITE")])
    assert h.fresh and len(w.asked) == 1
    h, p, w = health((20, "WRITE"), first=10)
    assert h.fresh and len(w.asked) == 1, "fewer commits than asked for: there are no more"
    short = [(20 - k / 10, "OPTIMIZE") for k in range(50)]
    assert health(*short, first=0)[0].fresh is None and len(health(*short, first=0)[2].asked) == 1 and len(health(*short, first=10)[2].asked) == 2, "version 0 is where it begins"


def test_as_of_a_time():
    p = platform()
    made = commits((100, "WRITE"), (10, "WRITE"), (1, "RENAME COLUMN"))
    Warehouse(p, HISTORY=made)
    util.set_now(NOW)
    assert p.asset_health(T, ago(50)).fresh is False and p.asset_health(T, ago(50)).age_hours == 50 and p.asset_health(T, ago(50)).changed_hours_before is None and p.asset_health(T, ago(5)).age_hours == 5 and p.asset_health(T, ago(200)) == Health()
    assert [(e.operation, e.rows, e.version) for e in p.history(T, ago(5))] == [("data_load", 100, 10), ("data_load", 100, 11)] and len(p.history(T)) == 3 and p.history(T)[0].at == ago(100) and p.history(T, ago(200)) is None and p.history("x") is None


@pytest.mark.parametrize("rows, changed", [([(900, "WRITE"), (20, "WRITE"), (5, "RENAME COLUMN")], 5), ([(900, "WRITE"), (20, "WRITE"), (5, "DROP COLUMNS")], 5), ([(900, "WRITE"), (20, "WRITE"), (5, "ADD COLUMNS")], None), ([(900, "WRITE"), (48, "RENAME COLUMN"), (20, "WRITE")], 48), ([(900, "WRITE"), (48.1, "RENAME COLUMN"), (20, "WRITE")], None),
                                           ([(900, "WRITE"), (30, "RENAME COLUMN"), (20, "REPLACE COLUMNS"), (10, "WRITE")], 20), ([(900, "WRITE"), (30, "REPLACE TABLE"), (20, "WRITE")], 30), ([(900, "WRITE"), (30, "REPLACE TABLE"), (20, "REPLACE TABLE"), (10, "WRITE")], None), ([(900, "WRITE"), (70, "REPLACE TABLE"), (20, "REPLACE TABLE"), (10, "WRITE")], 20), ([(900, "WRITE"), (20, "WRITE"), (1, "RESTORE", None, 11)], 1)])
def test_a_change_that_can_break_a_query(rows, changed):
    assert health(*rows)[0].changed_hours_before == changed and health(*rows, at=False)[0].changed_hours_before is None


def test_when_nothing_is_known_of_a_table():
    for name in (None, "", "orders", "s.orders", "a.b.c d", 5):
        assert platform().asset_health(name) == Health()
    p = platform()
    Warehouse(p, HISTORY=RuntimeError("[NOT_A_DELTA_TABLE] x"))
    assert p.asset_health(T) == Health(asset_type="view") and p.history(T) is None and p.gaps() == []
    p = platform({"endpoints": {"verifier_metric_views": {"net_revenue": {"view": T, "measure": "m", "time": "d", "owner": "finance"}}}})
    Warehouse(p, HISTORY=RuntimeError("[INSUFFICIENT_PERMISSIONS] permission denied"))
    assert p.asset_health(T.upper()) == Health(owner="finance") and p.gaps() == [{"what": "history", "reason": "no_access"}]
    Warehouse(p, HISTORY=RuntimeError("what is this"))
    p._memory = {}
    assert p.asset_health(T) == Health(owner="finance") and p.gaps() == [{"what": "history", "reason": "malformed"}]
    for out in (OSError("x"), RuntimeError("Connection reset by peer"), RuntimeError("[TEMPORARILY_UNAVAILABLE]")):
        p._memory, p.store.answers["HISTORY"] = {}, out
        assert failure(lambda: p.asset_health(T)).dependency == "warehouse"
    p.store.answers["HISTORY"] = Unavailable("as it is")
    assert str(failure(lambda: p.asset_health(T))) == "as it is"


@pytest.mark.parametrize("word, ok", [("pass", True), ("Passed", True), ("ok", True), ("healthy", True), ("true", True), ("success", True), ("fail", False), ("FAILED", False), ("unhealthy", False), ("false", False), ("error", False), ("violated", False), ("running", None), (None, None)])
def test_the_last_quality_result(word, ok):
    over = {"sources": {"table_quality": {"location": "main.q.results", "mapping": {"asset": "tab", "time": "at", "status": "st"}}}}
    h, p, w = health((900, "WRITE"), (1, "odd"), over=over, **{"main.q.results": [{"status": word}]})
    assert h.quality_ok is ok and h.known is (ok is not None) and w.asked[-1][1][0] == T and [str(x)[:13].replace("T", " ") for x in w.asked[-1][1][1:]] == ["2026-11-02 09", "2026-10-31 09"]
    assert health((900, "WRITE"), (1, "odd"), over=over, **{"main.q.results": []})[0].quality_ok is None
    for broken in ({"location": "main.q.results", "mapping": {"asset": "tab", "time": "at", "status": "st; x"}}, {"location": " ", "mapping": {"asset": "tab", "time": "at", "status": "st"}}):
        assert health((900, "WRITE"), over={"sources": {"table_quality": broken}})[0].quality_ok is None


@pytest.mark.parametrize("name, kind", [("write", "data_load"), ("STREAMING_UPDATE", "data_load"), ("create  or replace table as select", "data_load"), ("DELETE", "data_load"), ("Add Columns", "schema_change"), ("REPLACE TABLE", "schema_change"), ("OPTIMIZE", "metadata"), ("restore", "restore"), ("", "unknown"), (None, "unknown"), ("WRITES", "unknown")])
def test_the_kinds_of_commit(name, kind):
    assert dp.operation(name) == kind


@pytest.mark.parametrize("metrics, n", [({"numOutputRows": "5"}, 5), ('{"numOutputRows": 5}', 5), ([("numOutputRows", 5)], 5), ({"numTargetRowsInserted": 2, "numTargetRowsUpdated": "3", "numTargetRowsDeleted": 9, "numOutputRows": 70}, 5), ({"numTargetRowsDeleted": 9}, 0), ({"numUpdatedRows": 4, "numDeletedRows": 1}, 4), ({"numDeletedRows": 1}, 1), ({"numCopiedRows": 8}, 8), ({"numOutputRows": "x", "numDeletedRows": 2}, 2), ({}, None), (None, None), ("x", None), (5, None), ({"numOutputRows": True}, None), ({"numOutputRows": 0, "numDeletedRows": 2}, 0)])
def test_how_many_rows_a_commit_brought(metrics, n):
    assert dp._rows({"operationMetrics": metrics}) == n


# ---- what an error says -------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("text, kind, why", [("[TABLE_OR_VIEW_NOT_FOUND] the table sessions timed out", "", None), ("[TEMPORARILY_UNAVAILABLE] x", "", "down"), ("no such table: sessions", "OperationalError", None), ("x", "OperationalError", "down"), ("x", "KeyError", None), ("HTTP 503", "", "down"), ("error 403: forbidden", "", "denied"), ("`unavailable` is wrong", "", None), ("'timeout' is wrong", "", None), ("the table rate_limits.x.y is odd", "", None), ("is a view", "", "not_table"), ("a view: permission denied", "", "denied"), ("unsupported: permission denied", "", "not_table"), ("max retries", "", "down"), ("session closed", "", "down"), ("sessions closed", "", None), ("too many requests", "", "down")])
def test_what_kind_of_trouble(text, kind, why):
    assert dp._trouble(text, kind) == why


# ---- lineage ---------------------------------------------------------------------------------------------------------------------------------
def fed(edges, columns=(), **over):
    p = platform({"lineage": over} if over else None)
    def tables(sql, params):
        return [{"up": u, "down": d} for u, d in edges if d.lower() in params[1:]] if "target_column_name" not in sql else columns if isinstance(columns, Exception) else [{"up": u, "down": d, "col": c} for u, d, c in columns]
    w = Warehouse(p, _lineage=tables)
    util.set_now(NOW)
    return p, w


def test_what_feeds_a_table():
    chain = [("M.S.B", "main.s.orders"), ("m.s.c", "m.s.b"), ("m.s.d", "m.s.c"), ("m.s.e", "m.s.d"), ("m.s.b", "m.s.b"), ("bad name", "main.s.orders"), ("m.s.b", "m.s.c")]
    p, w = fed(chain, [("m.s.b", T, "z"), ("m.s.b", T, "a"), ("m.s.b", T, "a"), ("m.s.b", T, "x y"), ("m.s.q", T, "a")])
    got = p.lineage(T)
    assert set((e.upstream, e.downstream) if hasattr(e, "upstream") else tuple(vars(e).values())[:2] for e in got) == {("m.s.b", T), ("m.s.c", "m.s.b"), ("m.s.d", "m.s.c"), ("m.s.b", "m.s.c")}
    assert next(e for e in got if T in vars(e).values()) == Edge("m.s.b", T, ["a", "z"]) and next(e for e in got if "m.s.d" in vars(e).values()) == Edge("m.s.d", "m.s.c", None)
    sql, params = w.asked[0]
    assert "system.access.table_lineage" in sql and params[1:] == [T] and str(params[0])[:10] == "2026-08-04" and len(w.asked) == 4
    assert len(fed(chain)[0].lineage(T, 1)) == 1 and len(fed(chain)[0].lineage(T, 2)) == 2 and len(fed(chain)[0].lineage(T, 0)) == 1 and len(fed(chain)[0].lineage(T, 9)) == 4 and len(fed(chain, max_depth=4)[0].lineage(T, 9)) == 5 and len(p.lineage(T)) == 4 and len(w.asked) == 4, "read once"
    assert [e for e in fed(chain, RuntimeError("no"))[0].lineage(T) if tuple(vars(e).values())[2]] == []


def test_when_lineage_says_nothing():
    for edges, reason in (([], "no_access"), ([(f"m.s.t{k}", T) for k in range(500)], "no_access"), ([(f"m.s.t{k}", T) for k in range(201)], "no_access")):
        p, _ = fed(edges)
        assert p.lineage(T) is None and p.gaps() == [{"what": "lineage", "reason": reason}]
    assert len(fed([(f"m.s.t{k}", T) for k in range(200)])[0].lineage(T)) == 200
    p, w = fed([])
    w.answers["_lineage"] = RuntimeError("permission denied")
    assert p.lineage(T) is None and p.gaps() == [{"what": "lineage", "reason": "no_access"}] and p.lineage("x") is None


# ---- who sees what -----------------------------------------------------------------------------------------------------------------------------
def seen(asset=T, over=None, kind="TABLE", **answers):
    p = platform(over)
    w = Warehouse(p, **{".tables ": [{"table_type": kind}] if kind else [], ".row_filters ": [], ".column_masks ": [], "EFFECTIVE POLICIES": [], ".views ": [], **answers})
    return p.visibility([asset])[0], p, w


def test_which_policies_limit_a_table():
    assert seen()[0] == Visibility(T, None, "no", True) and seen(kind=None)[0] == Visibility(T) and seen("x")[0] == Visibility("x")
    assert seen(**{".row_filters ": [{"filter_name": "f"}]})[0] == Visibility(T, "row_filter", "unknown", True) and seen(**{".column_masks ": [{"column_name": "email"}]})[0] == Visibility(T, "column_mask", "unknown", True)
    for rows, what in (([{"a": "COLUMN_MASK"}], "column_mask"), ([{"a": "row_filter"}], "row_filter"), ([{"a": "mask"}, {"b": "row"}], "row_filter"), ([{"a": 5}], "row_filter")):
        assert seen(**{"EFFECTIVE POLICIES": rows})[0] == Visibility(T, what, "unknown", True)
    for word in (".row_filters ", ".column_masks ", "EFFECTIVE POLICIES"):
        v, p, _ = seen(**{word: RuntimeError("permission denied")})
        assert v == Visibility(T) and p.gaps() == [{"what": "visibility", "reason": "no_access"}]
    assert seen(**{"EFFECTIVE POLICIES": RuntimeError("[PARSE_SYNTAX_ERROR]")})[0].known is False and seen(over={"visibility": {"policies": "none"}}, **{"EFFECTIVE POLICIES": RuntimeError("x")})[0].known is True
    assert seen(**{"EFFECTIVE POLICIES": RuntimeError("[EXPECT_TABLE_NOT_VIEW]")})[0] == Visibility(T)
    sql, params = seen()[2].asked[0]
    assert "`main`.information_schema.tables" in sql and params == ["s", "orders"]


def view(body, **under):
    """A view whose text is `body`, over tables of their own. `under`: table -> whether it has a row filter."""
    def about(sql, params):
        return [{"table_type": "VIEW" if params[1] == "orders" else "TABLE"}]
    return seen(**{".tables ": about, ".views ": [{"view_definition": body}], ".row_filters ": lambda sql, params: [{"filter_name": "f"}] if under.get(params[1]) else []})[0]


@pytest.mark.parametrize("body, under, want", [("SELECT a FROM m.s.x", {}, Visibility(T, None, "no", True)), ("SELECT a FROM m.s.x JOIN m.s.y ON x.i = y.i", {"y": True}, Visibility(T, "row_filter", "unknown", True)), ("SELECT a FROM m.s.x WHERE who = current_user()", {}, Visibility(T, "dynamic_view", "unknown", True)), ("SELECT IF(is_member('a'), a, NULL) FROM m.s.x", {}, Visibility(T, "dynamic_view", "unknown", True)), ("SELECT user() FROM m.s.x", {}, Visibility(T, "dynamic_view", "unknown", True)),
                                               ("SELECT a FROM x", {}, Visibility(T)), ("SELECT my_rule(a) FROM m.s.x", {}, Visibility(T)), ("not sql at all (", {}, Visibility(T)), ("", {}, Visibility(T)), ("WITH c AS (SELECT a FROM m.s.x) SELECT a FROM c", {}, Visibility(T, None, "no", True)), ("WITH c AS (SELECT a FROM m.s.x) SELECT a FROM c", {"x": 1}, Visibility(T, "row_filter", "unknown", True)), ("SELECT COUNT(*), SUM(a) FROM m.s.x WHERE a IN (1, 2)", {}, Visibility(T, None, "no", True)), ("SELECT 1", {}, Visibility(T))])
def test_a_view_shows_no_more_than_what_it_reads(body, under, want):
    assert view(body, **under) == want


def test_a_view_over_itself_is_not_known():
    p = platform()
    w = Warehouse(p, **{".tables ": [{"table_type": "VIEW"}], ".row_filters ": [], ".column_masks ": [], "EFFECTIVE POLICIES": [], ".views ": lambda sql, params: [{"view_definition": f"SELECT a FROM m.s.v{int(re.sub(r'[^0-9]', '', params[1]) or 0) + 1}"}]})
    assert p.visibility([T]) == [Visibility(T)] and sum(".tables " in s for s, _ in w.asked) == 6


def test_a_mask_on_a_column_the_figure_never_reads():
    over = {"endpoints": {"verifier_metric_views": {"net_revenue": {"view": T, "measure": "m", "time": "d"}}}}
    for masked, flag, shape, want in (("Email", True, "email", "unknown"), ("phone", True, "email", "no"), ("phone", False, "email", "unknown"), ("phone", True, None, "unknown")):
        p = platform(over, metric_view_verifier=flag)
        p._view = lambda a, shape=shape: type("V", (), {"words": {shape}})() if shape else None
        assert p._touches(T.upper(), [masked]) == want and p._touches("m.s.other", [masked]) == "unknown"


# ---- one certified figure ------------------------------------------------------------------------------------------------------------------------------
LISTED = {"verify": {"certified_sources": {T: {"time": "order_date"}}, "recompute_seconds": 20}, "endpoints": {"poll_seconds": 10}, "budget": {"rerun_spend_cap_per_day": 1.0, "cost_per_recompute": 0.25}}
SPEC = certified.RecomputeSpec(T, "amount", "sum", None, {})


def paid(rows, over=None, **flags):
    p = platform({**LISTED, **(over or {})}, **flags)
    p._statement = lambda sql, params: p.__dict__.setdefault("ran", []).append((sql, params)) or (_ for _ in ()).throw(rows) if isinstance(rows, Exception) else p.__dict__.setdefault("ran", []).append((sql, params)) or rows
    return p


@pytest.mark.parametrize("rows, value", [([["5.5"]], 5.5), ([[5]], 5), ([["5", "6"]], None), ([["5"], ["6"]], None), ([], None), ([[None]], None), ([["x"]], None), ([[True]], None), ([["inf"]], None), ([["nan"]], None), ([[0]], 0)])
def test_the_one_figure_of_a_result(rows, value):
    p = paid(rows)
    v = p.recompute(SPEC)
    assert (v.value, v.reason, v.cost, v.source) == ((value, None, 0.25, T) if value is not None else (None, "no_number", 0.25, None)) and controls.spent_today(p.store) == 0.25 and v.route == "metric_view"


def test_when_a_figure_is_not_computed():
    import dataclasses
    say = lambda p, spec=SPEC: (lambda v: (v.value, v.reason, v.cost, controls.spent_today(p.store)))(p.recompute(spec))  # noqa: E731
    assert say(paid([["5"]]), dataclasses.replace(SPEC, source="main.s.other")) == (None, "no_route", 0, 0) and say(paid(dp._Failed("x"))) == (None, "route_failed", 0.25, 0.25)
    p = paid(NotConfigured("x"))
    assert say(p) == (None, "not_cleared", 0, 0) and p.gaps() == [{"what": "route", "reason": "not_configured"}]
    p = paid([["5"]])
    assert [say(p)[1] for _ in range(5)] == [None] * 4 + ["not_cleared"] and len(p.ran) == 4, "the day's cap may be reached and not passed"
    p = paid([["5"]])
    set_setting(p.store, "stop_switch", {"on": True}, WHO)
    assert say(p) == (None, "not_cleared", 0, 0) and "ran" not in p.__dict__
    assert "TIMESTAMP AS OF" in (q := paid([["5"]]), q.value_as_of(SPEC, ago(5)))[0].ran[0][0] and paid([["5"]]).value_as_of(SPEC, None).reason == "no_route"


def test_the_most_rows_of_one_key():
    p = paid([["3.0"]])
    assert p.join_max_rows(T, ["id"]) == 3 == p.join_max_rows(T, ["id"]) and len(p.ran) == 1 and p.join_max_rows(T, ["a b"]) is None and p.join_max_rows("main.s.other", ["id"]) is None and paid([[None]]).join_max_rows(T, ["id"]) is None
    p = paid(dp._Failed("x"))
    assert p.join_max_rows(T, ["id"]) is None and p.gaps() == [{"what": "route", "reason": "no_access"}]


# ---- one statement ----------------------------------------------------------------------------------------------------------------------------------------
def statement(monkeypatch, *replies, over=None, **flags):
    monkeypatch.setenv("DATABRICKS_WAREHOUSE_ID", "abc")
    p, left = platform({**LISTED, **(over or {})}, **flags), list(replies)
    p.calls = []
    def call(method, path, body=None, identity=None, **kw):
        p.calls.append((method, path, body, identity, kw))
        return {} if path.endswith("/cancel") else left.pop(0) if len(left) > 1 else left[0]
    p._call = call
    return p


def state(s, **more):
    return {"statement_id": "st-1", "status": {"state": s, **more}}


ROWS = {**state("SUCCEEDED"), "result": {"data_array": [["5"]]}, "manifest": {"truncated": False}}


def test_a_statement_is_started_and_watched(monkeypatch, clock):  # noqa: F811
    p = statement(monkeypatch, state("PENDING"), state("RUNNING"), ROWS)
    assert p._statement("SELECT 1", [{"name": "a"}]) == [["5"]] and clock.slept == [2, 2] and [c[:2] for c in p.calls] == [("POST", "/api/2.0/sql/statements")] + [("GET", "/api/2.0/sql/statements/st-1")] * 2
    body = p.calls[0][2]
    assert body["statement"] == "SELECT 1" and body["parameters"] == [{"name": "a"}] and body["warehouse_id"] == "abc" and body["row_limit"] == 10 and body["on_wait_timeout"] == "CONTINUE" and p.calls[0][3] == {"name": "arbiter-verifier"} and p.calls[0][4] == {"dependency": "warehouse", "budget": 20} and p.calls[2][4]["budget"] == 16


def test_a_statement_past_its_time_is_cancelled(monkeypatch, clock):  # noqa: F811
    p = statement(monkeypatch, state("RUNNING"))
    failure(lambda: p._statement("S", []), dp._Failed)
    assert sum(clock.slept) == 20 and p.calls[-1][:2] == ("POST", "/api/2.0/sql/statements/st-1/cancel")
    p = statement(monkeypatch, state("PENDING"))
    assert "did not run" in str(failure(lambda: p._statement("S", []))) and p.calls[-1][1].endswith("/cancel"), "it still waits for a warehouse: that is an outage"
    for seconds, slept in ((0, 1), (900, 600)):
        clock.slept.clear()
        p = statement(monkeypatch, state("RUNNING"), over={"verify": {"recompute_seconds": seconds}})
        failure(lambda: p._statement("S", []), dp._Failed)
        assert sum(clock.slept) == slept


@pytest.mark.parametrize("reply, kind", [({**ROWS, "manifest": {"truncated": True}}, Unavailable), ({**ROWS, "result": None}, Unavailable), ({**ROWS, "result": {"data_array": [5]}}, Unavailable), ({**ROWS, "manifest": None}, None), ({"status": {"state": "SUCCEEDED"}}, Unavailable), ({"statement_id": "a/b"}, Unavailable), ({"statement_id": 5}, Unavailable),
                                         (state("FAILED", error={"error_code": "BAD_REQUEST", "message": "[TABLE_OR_VIEW_NOT_FOUND] x"}), dp._Failed), (state("FAILED", error={"error_code": "BAD_REQUEST", "message": ""}), dp._Failed), (state("FAILED", error={"error_code": "INTERNAL_ERROR"}), Unavailable), (state("FAILED", error={"message": "[INTERNAL_ERROR] x"}), Unavailable), (state("FAILED", error={"message": "odd"}), Unavailable), (state("FAILED"), Unavailable), (state("FAILED", error="x"), Unavailable),
                                         (state("FAILED", error={"error_code": "PERMISSION_DENIED"}), NotConfigured), (state("FAILED", error={"message": "not authorized"}), NotConfigured), (state("CANCELED"), Unavailable), (state("CANCELED", error={"error_code": "BAD_REQUEST", "message": "[X_Y]"}), Unavailable), (state("CLOSED"), Unavailable)])
def test_how_a_statement_ends(monkeypatch, clock, reply, kind):  # noqa: F811
    p = statement(monkeypatch, reply)
    if kind is None:
        assert p._statement("S", []) == [["5"]]
    else:
        assert type(failure(lambda: p._statement("S", []), kind)) is kind and not any(c[1].endswith("/cancel") for c in p.calls)


def test_when_no_statement_is_sent(monkeypatch):
    for kw, words in (({"metric_view_verifier": False, "certified_route": False}, "switched off"), ({"over": {"identities": {"verifier": ""}}}, "no verifier")):
        p = statement(monkeypatch, ROWS, **kw)
        assert words in str(failure(lambda: p._statement("S", []), NotConfigured)) and p.calls == []
    assert statement(monkeypatch, ROWS, metric_view_verifier=False)._statement("S", []) and statement(monkeypatch, ROWS, certified_route=False)._statement("S", [])
    p = statement(monkeypatch, ROWS)
    monkeypatch.setenv("DATABRICKS_WAREHOUSE_ID", "a/b")
    assert "no warehouse" in str(failure(lambda: p._statement("S", []), NotConfigured))
    p = statement(monkeypatch, ROWS)
    set_setting(p.store, "safe_mode", {"on": True}, WHO)
    assert "stop switch" in str(failure(lambda: p._statement("S", []), NotConfigured))


# ---- the change feed ----------------------------------------------------------------------------------------------------------------------------------------------
def test_the_change_feed():
    over = {"sources": {"table_changes": {"location": "main.a.feed", "mapping": {"asset": "tab", "time": "at", "change_type": "op"}}}}
    p, asked = platform(over), []
    rows = [{"tab": "b", "at": ago(1), "op": "X"}, {"tab": "a", "at": ago(3), "op": "Y"}, {"tab": "", "at": ago(1), "op": "Z"}, {"tab": "c", "at": "never", "op": "Z"}, {"tab": "d", "at": ago(5), "op": "W"}]
    p.store = type("S", (), {"read_source": lambda self, where, column, since: asked.append((where, column, since)) or [dict(r) for r in rows]})()
    assert [(c["asset"], c["change_type"]) for c in p.changes(ago(5))] == [("a", "Y"), ("b", "X")] and asked == [("main.a.feed", "at", ago(5))] and [c["asset"] for c in p.changes(None)] == ["d", "a", "b"] and platform().changes(None) == []
    p.cfg = p.cfg.with_overrides({"sources": {"table_changes": {"mapping": {"time": "info.at"}}}})
    p.changes(ago(5))
    assert asked[-1] == ("main.a.feed", None, None)


@pytest.mark.xfail(strict=True, reason="core/databricks_platform.changes reads a missing time as now: a change without a time looks like one of this minute")
def test_a_change_without_a_time_is_left_out():
    p = platform({"sources": {"table_changes": {"location": "main.a.feed", "mapping": {"asset": "tab", "time": "at"}}}})
    p.store = type("S", (), {"read_source": lambda self, *a: [{"tab": "a"}, {"tab": "b", "at": None}]})()
    assert p.changes(None) == []


def test_identities_that_can_sign_in(monkeypatch):
    p = platform({"identities": {"test": [{"name": "r1", "lacks": [T]}, {"name": "r2", "lacks": [T]}, {"name": "r3", "lacks": ["x"]}]}})
    for k, v in {"R1_CLIENT_ID": "a", "R1_CLIENT_SECRET": "b", "R2_CLIENT_ID": "a", "R3_CLIENT_ID": "a", "R3_CLIENT_SECRET": "b"}.items():
        monkeypatch.setenv(f"ARBITER_SP_{k}", v)
    assert [i["name"] for i in p.test_identities([T])] == ["r1"]
