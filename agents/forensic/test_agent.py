"""forensic: it reads what a statement did and nothing else. Invented data only."""
import json

import pytest

from agents.base import Ctx
from agents.forensic.agent import Forensic
from board.findings import CLAIMS
from core import sqlscan
from core.platform import CertifiedRoute, Interval

ALLOWED = {"sql_diff", "sql_part", "sql_unavailable", "skipped"}


def test_forensic_writes_only_its_own_typed_claims_and_costs_nothing(stage3):
    rows = stage3.store.select("findings", {"agent": "forensic"})
    assert rows, "the agent ran on no case"
    assert {r["claim"] for r in rows} <= ALLOWED
    for r in rows:
        assert set(r["value"]) <= set(CLAIMS[r["claim"]]) and r["cost"] == 0


def test_forensic_names_the_wrong_measure_table_and_window_from_sql_alone(stage3):
    kinds = {r["value"]["kind"] for r in stage3.store.select("findings", {"agent": "forensic", "claim": "sql_diff"})}
    assert {"source", "measure", "window"} <= kinds


@pytest.fixture
def ask(stage2, monkeypatch):
    """Runs the agent on one statement against a full certified route, as a platform would give it."""
    from datetime import date
    w = stage2
    route = CertifiedRoute("main.sales.orders", "amount", "sum", Interval(date(2026, 11, 1), date(2026, 12, 1)), {"status": "paid", "region": "west"}, "west", "agent:sales", [], {"main.sales.orders": ["order_id"]}, "metric_view", [])
    route.time_column = "order_date"
    monkeypatch.setattr(type(w.platform), "certified_route", lambda self, question, at=None: route)
    case = next(c for c in w.store.select("cases") if (w.store.get("turns", c["turn_id"]) or {}).get("status") == "ok")

    def run(sql, answer="Sales were $5,000,000.", agent="agent:sales"):
        ctx = Ctx(w.store, w.cfg, w.platform, case)
        ctx.turn = {**ctx.turn, "status": "ok", "sql": sql, "agent": agent, "answer": answer, "time": "2026-12-15T10:00:00.000Z"}
        ctx.turn["question"] = "What were sales last month in the west?"
        return Forensic().run(ctx)
    return run


GOOD = "SELECT SUM(amount) FROM main.sales.orders WHERE order_date >= '2026-11-01' AND order_date < '2026-12-01' AND status = 'paid' AND region = 'west'"


def test_a_right_statement_is_cleared_and_every_part_is_on_the_board(ask):
    head, *parts = ask(GOOD)
    assert head.value["kind"] == "none" and head.value["quality"] == "exact" and head.value["differences"] == 0 and head.value["found_segment"] == "west"
    assert {p.value["part"] for p in parts} >= {"source", "measure", "aggregate", "window", "filter", "join", "grain", "rows", "agent"} and {p.value["outcome"] for p in parts} == {"same"}
    assert head.confidence == 0.8 and {p.confidence for p in parts} == {0.88}


def test_every_difference_is_reported_and_the_leading_one_is_named(ask):
    head, *parts = ask("SELECT AVG(amount) FROM main.sales.orders WHERE order_date BETWEEN '2026-10-01' AND '2026-10-31' AND status = 'paid' AND region = 'west'")
    found = {p.value["part"]: p.value for p in parts if p.value["outcome"] == "different"}
    assert set(found) == {"aggregate", "window"} and head.value["kind"] == "aggregate" and head.value["differences"] == 2
    assert found["window"]["relation"] == "shifted" and found["window"]["found_start"] == "2026-10-01" and found["window"]["found_end"] == "2026-11-01"


def test_a_statement_read_only_in_part_names_no_difference_as_the_kind(ask):
    head, *parts = ask(GOOD.replace("SUM(amount)", "SUM(cost)").replace("'2026-11-01'", ":start"))
    assert {p.confidence for p in parts if p.value["outcome"] == "cannot_tell"} == {0.5} and head.confidence == 0.5
    assert head.value["quality"] == "partial" and head.value["kind"] == "unclear" and any(p.value["part"] == "measure" and p.value["outcome"] == "different" for p in parts)


def test_another_agent_is_named_even_when_there_is_no_statement(ask):
    head, *_ = ask(None, agent="agent:other")
    assert head.claim == "sql_diff" and head.value["kind"] == "agent" and head.value["found"] == "agent:other"


@pytest.mark.parametrize("sql,reason", [(None, "no_sql"), ("", "no_sql"), ("DROP TABLE main.sales.orders", "not_a_query"), ("SELECT 'unterminated", "unknown_syntax"), ("SELECT 1; SELECT 2", "unknown_syntax"), ("SELECT " + "1," * 30_000 + "1", "too_large")], ids=["none", "empty", "drop", "broken", "two", "long"])
def test_what_cannot_be_read_is_said_with_a_reason(ask, sql, reason):
    found = ask(sql)
    assert [(f.claim, f.value) for f in found] == [("sql_unavailable", {"reason": reason})]


def test_a_join_key_the_route_does_not_know_is_counted_once_and_named_only_then(ask, stage2, monkeypatch):
    joined = GOOD.replace("FROM main.sales.orders WHERE", "FROM main.sales.orders o LEFT JOIN main.sales.lines l ON o.order_id = l.order_id WHERE").replace("order_date", "o.order_date")
    assert ask(joined)[0].value["kind"] == "unclear"
    calls = []
    monkeypatch.setattr(type(stage2.platform), "join_max_rows", lambda self, table, keys: calls.append((table, tuple(keys))) or 7)
    head, *_ = ask(joined)
    assert head.value["kind"] == "fan_out" and head.value["found"] == "main.sales.lines" and calls == [("main.sales.lines", ("order_id",))]
    monkeypatch.setattr(type(stage2.platform), "join_max_rows", lambda self, table, keys: 1)
    assert ask(joined)[0].value["kind"] == "none"


def test_a_breakdown_that_was_given_is_no_wrong_grain(ask):
    grouped = GOOD.replace("SELECT SUM(amount)", "SELECT channel, SUM(amount)") + " GROUP BY channel"
    assert ask(grouped)[0].value["kind"] == "grain"
    assert ask(grouped, answer="Sales by channel:\n- web: $3,000,000\n- store: $2,000,000")[0].value["kind"] == "unclear"


def test_the_switch_turns_the_reader_off(ask, monkeypatch):
    from core.config import Config
    kept = Config.get
    monkeypatch.setattr(Config, "get", lambda self, key, default=None: False if key == "features.sql_parser" else kept(self, key, default))
    assert ask(GOOD)[0].value == {"reason": "unparsed"}


CANARY = ["Dana Whitfield", "4111 1111 1111 1111", "dana.whitfield@example.invalid", "MRN-0099123"]


def test_no_text_written_in_a_statement_reaches_a_finding(ask):
    places = ["order_date = '{}'", "period = '{}'", "region = '{}'", "region IN ('west', '{}')", "note LIKE '%{}%'", "lower(status) = '{}'", "order_id IN (SELECT id FROM main.sales.people WHERE name = '{}')", "CASE WHEN note = '{}' THEN true ELSE false END",
              "concat(note, '{}') = 'x'", "unknown_fn(note, '{}') > 1", "month = '{}'", "order_date > to_date('{}', 'dd/MM/yyyy')", "\"{}\" = note"]
    tried = 0
    for text in CANARY:
        for place in places:
            for sql in (GOOD + " AND " + place.format(text), "SELECT SUM(amount), '" + text + "' AS label FROM main.sales.orders -- " + text, "SELECT SUM(CASE WHEN " + place.format(text) + " THEN amount END) FROM main.sales.orders", GOOD + " AND " + place.format(text) + " ) broken"):
                out = json.dumps([[f.claim, f.value, f.evidence] for f in ask(sql)]).lower()
                assert not any(piece in out for piece in ("dana", "whitfield", "1111", "0099123")), (sql, out)
                tried += 1
    assert tried == 4 * 13 * 4


PATHS = ["csv.`/Volumes/main/up/Dana Whitfield MRN 4471/claims.csv`", "csv.`/Users/dana.whitfield@example.invalid/claims.csv`", "parquet.`s3://lake/dana_whitfield`", "json.`dana whitfield`", "delta.`dbfs:/x/whitfield`", "read_files('/x/Whitfield')", "main.sales.`Dana Whitfield`"]
OWN_DATES = ["mbr_brth_dt", "bth_date", "brthdt", "bdate", "patient_dob", "date_of_birth", "member_birthday", "death_dt", "dod", "wedding_date", "reviewed_by_dana"]


@pytest.mark.parametrize("sql", [*(GOOD.replace("main.sales.orders", path) for path in PATHS), *(f"SELECT SUM(o.amount) FROM main.sales.orders o JOIN {path} x ON o.id = x.id" for path in PATHS),
                                 *(f"SELECT SUM(amount) FROM main.sales.orders WHERE {c} = '1980-05-17'" for c in OWN_DATES), *(GOOD + f" AND {c} >= '1980-05-17' AND {c} < '1980-05-18'" for c in OWN_DATES)])
def test_no_file_path_and_no_persons_own_date_reaches_a_finding(ask, sql):
    """A path can hold a name, and a date column that is not known to date something the business did may date a person."""
    out = json.dumps([[f.claim, f.value, f.evidence] for f in ask(sql)]).lower()
    assert not any(piece in out for piece in ("whitfield", "4471", "volumes", "s3:", "1980", "05-17", "05-18")) and ("reviewed_by_dana" in sql or "dana" not in out), (sql, out)


def test_the_small_reader_refuses_what_it_cannot_read():
    assert sqlscan.scan("DROP TABLE main.finance.revenue")["parsed"] is False
    assert sqlscan.scan("select 'unterminated")["parsed"] is False
    assert sqlscan.scan(None)["parsed"] is False


def test_the_small_reader_handles_joins_ctes_quotes_and_comments():
    s = sqlscan.scan("WITH x AS (SELECT a FROM `c`.`s`.`t1` t JOIN c.s.t2 u ON t.id = u.id WHERE region = 'west' -- note\n) SELECT SUM(a) /* total */ FROM x")
    assert s["tables"] == ["c.s.t1", "c.s.t2"] and s["joins"] == 1 and s["measures"] == ["a"] and s["filters"] == {"region": "west"}


def test_the_small_reader_repeats_a_period_only_by_a_closed_name():
    of = lambda where: sqlscan.scan(f"SELECT SUM(a) FROM t WHERE {where}")["window"]  # noqa: E731
    assert of("period = 'last_month'") == "last_month" and of("period = 'Dana Whitfield'") == "other_value" and of("order_date >= 'Dana Whitfield'") == "date_range" and of("region = 'x'") is None
