"""forensic: it reads SQL shapes and nothing else. Invented data only."""
from board.findings import CLAIMS
from core import sqlscan

ALLOWED = {"sql_diff", "sql_unavailable", "skipped"}


def test_forensic_writes_only_its_own_typed_claims_and_costs_nothing(stage3):
    rows = stage3.store.select("findings", {"agent": "forensic"})
    assert rows, "the agent ran on no case"
    assert {r["claim"] for r in rows} <= ALLOWED
    for r in rows:
        assert set(r["value"]) <= set(CLAIMS[r["claim"]]) and r["cost"] == 0


def test_forensic_names_the_wrong_measure_table_and_window_from_sql_alone(stage3):
    kinds = {r["value"]["kind"] for r in stage3.store.select("findings", {"agent": "forensic", "claim": "sql_diff"})}
    assert {"source", "measure", "window"} <= kinds


def test_the_sql_reader_refuses_what_it_cannot_read():
    assert sqlscan.scan("DROP TABLE main.finance.revenue")["parsed"] is False
    assert sqlscan.scan("select 'unterminated")["parsed"] is False
    assert sqlscan.scan(None)["parsed"] is False


def test_the_sql_reader_handles_joins_ctes_quotes_and_comments():
    s = sqlscan.scan("WITH x AS (SELECT a FROM `c`.`s`.`t1` t JOIN c.s.t2 u ON t.id = u.id WHERE region = 'west' -- note\n) SELECT SUM(a) /* total */ FROM x")
    assert s["tables"] == ["c.s.t1", "c.s.t2"] and s["joins"] == 1 and s["measures"] == ["a"] and s["filters"] == {"region": "west"}
