"""The Access Steward: what a policy could do to a table, never what it did to a person."""
from __future__ import annotations

import itertools

import pytest

from agents.access_steward.agent import ASSETS_MAX, AccessSteward
from core.platform import Unavailable, Visibility
from tests.investigators.b1_desk import SQL, TABLE, desk, run

A, OTHER = AccessSteward(), "main.sales.accounts"
STATES = {"open": Visibility("", None, "no", True), "filtered": Visibility("", "row_filter", "yes", True), "masked": Visibility("", "column_mask", "no", True), "view": Visibility("", "dynamic_view", "unknown", True),
          "dark": Visibility("", None, "unknown", False), "odd": Visibility("", "row_filter", "yes", False)}


def policy(table, state):
    v = STATES[state]
    return Visibility(table, v.mechanism, v.affects_measure, v.known)


@pytest.mark.parametrize("one, two", list(itertools.product(STATES, STATES)))
def test_every_pair_of_tables(one, two):
    """36 different inputs."""
    found = run(A, desk(cited=[TABLE, OTHER], policies={TABLE: policy(TABLE, one), OTHER: policy(OTHER, two)}))
    limited = {t for t, s in ((TABLE, one), (OTHER, two)) if s in ("filtered", "masked", "view")}
    dark = {t for t, s in ((TABLE, one), (OTHER, two)) if s in ("dark", "odd")}
    assert {v["asset"] for v in found.get("visibility_scoped", [])} == limited
    assert {a for v in found.get("visibility_unknown", []) for a in v["assets"]} == dark
    assert ("visibility_full" in found) == (not limited and not dark) and found["_cost"] == 0
    assert all(v["affects_measure"] == STATES[s].affects_measure for v in found.get("visibility_scoped", []) for t, s in ((TABLE, one), (OTHER, two)) if v["asset"] == t)


def test_the_tables_the_sql_reads_count_beside_the_cited_ones_and_an_agent_is_no_table():
    c = desk(cited=["agent:sales", "agent:finance", "`main`.`sales`.`ORDERS_certified`"], sql=SQL.replace(" WHERE", f" JOIN {OTHER} a ON a.id = o.account_id WHERE"),
             policies={t: policy(t, "open") for t in (TABLE, OTHER, "main.sales.ORDERS_certified")})
    assert "visibility_unknown" not in run(A, c)
    assert [[t.lower() for t in s] for n, s in c.platform.calls if n == "visibility"] == [[TABLE, OTHER]]


@pytest.mark.parametrize("cited, sql, dark", [([TABLE, "accounts"], None, ["accounts"]), (["orders_certified", TABLE], None, []), (["sales.orders_certified", TABLE], None, []), (["orders for Dana"], None, ["other_value"]),
                                              ([TABLE], "SELECT 1 FROM accounts", ["accounts"]), ([f"main.sales.t{k}" for k in range(ASSETS_MAX + 2)], None, [f"main.sales.t{ASSETS_MAX}", f"main.sales.t{ASSETS_MAX + 1}"])])
def test_a_name_that_leads_to_no_one_table_is_never_called_open(cited, sql, dark):
    class Open(dict):
        def get(self, t, _=None):
            return policy(t, "open")
    found = run(A, desk(cited=cited, sql=sql, policies=Open()))
    assert found.get("visibility_unknown", []) == ([{"assets": dark}] if dark else []) and ("visibility_full" in found) == (not dark)


PAY = "main.hr.pay"


@pytest.mark.parametrize("sql", ["SELECT ### FROM main.hr.pay WHERE", "SELECT SUM(x) FROM IDENTIFIER(:t)", "SELECT SUM(x) FROM main.hr.pay_fn(1)", "SELECT SUM(x) FROM delta.`/mnt/x`", "SELECT SUM(x) FROM json.`sales.data`", "SELECT SUM(x) FROM read_files('/v')", "SELECT main.hr.pay_fn(x) FROM " + TABLE,
                                 f"SELECT SUM(x) FROM {TABLE} WHERE k IN (SELECT k FROM IDENTIFIER(:t))", "x" * 50_000])
def test_no_policy_is_never_said_of_a_statement_whose_tables_are_not_all_known(sql):
    found = run(A, desk(sql=sql, policies={TABLE: policy(TABLE, "open")}))
    assert "visibility_full" not in found and found["visibility_unknown"] == [{"assets": ["other_value"]}] and "/mnt" not in str(found)


@pytest.mark.parametrize("sql", [f"SELECT 1; SELECT SUM(x) FROM {PAY}", f"SELECT SUM(x) FROM {TABLE} WHERE k IN (SELECT k FROM {PAY})", f"WITH q AS (SELECT * FROM {PAY}) SELECT my_fn(SUM(x)) FROM q", f"SELECT * FROM {TABLE} PIVOT (SUM(y) FOR z IN (1)) CROSS JOIN {PAY}",
                                 f"SELECT 1 UNION SELECT x FROM {PAY}"])
def test_a_table_is_found_wherever_the_statement_reads_it(sql):
    found = run(A, desk(sql=sql, policies={TABLE: policy(TABLE, "open"), PAY: policy(PAY, "filtered")}))
    assert [v["asset"] for v in found["visibility_scoped"]] == [PAY] and "visibility_unknown" not in found


def test_with_the_sql_reader_off_a_statement_is_not_read_and_that_is_said():
    found = run(A, desk(policies={TABLE: policy(TABLE, "open")}, config={"features": {"sql_parser": False}}))
    assert "visibility_full" not in found and found["visibility_unknown"] == [{"assets": ["other_value"]}]


def test_nothing_named_nothing_looked_for():
    c = desk(cited=[], sql=None)
    assert run(A, c)["skipped"] == [{"reason": "not_applicable"}] and not any(n == "visibility" for n, _ in c.platform.calls)


def test_a_place_that_could_not_be_read_is_said():
    gap = {"what": "visibility", "reason": "no_access"}
    found = run(A, desk(policies={TABLE: policy(TABLE, "dark")}, gap={"visibility": [gap, gap]}))
    assert found["could_not_check"] == [gap] and found["visibility_unknown"] == [{"assets": [TABLE]}]


def test_it_never_asks_about_a_person():
    c = desk(policies={TABLE: policy(TABLE, "filtered")})
    found = run(A, c)
    assert "p1" not in str(found) and all("p1" not in str(s) for _, s in c.platform.calls)
    with pytest.raises(Unavailable):
        A.execute(desk(gone=("visibility",)))
