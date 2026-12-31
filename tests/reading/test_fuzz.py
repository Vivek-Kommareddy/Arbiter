"""Damaged and unknown SQL: the reader never fails, and never says "the same" about a statement that gives another figure."""
import collections
import random
import re
import sqlite3
import time

import pytest

from core import sqldiff, sqlshape
from core.platform import CertifiedRoute, Interval
from tests.reading import DEEP
from tests.reading import generator as g
from tests.reading import golden
from tests.reading.test_golden import read as read_golden
from tests.reading.test_rewrites import AT, KEYS, _database, _equal, _figure, route

TOKENS = ("SELECT FROM WHERE GROUP BY ORDER HAVING LIMIT 1 5 DISTINCT ALL AND OR NOT IN IS NULL LIKE BETWEEN CASE WHEN THEN ELSE END UNION EXCEPT INTERSECT JOIN LEFT CROSS ON AS WITH ( ) , . ; = <> < > + - * / % || :: : ? :p 0 2 -1 1e3 1.5 '' 'west' "
          "'2026-01-01' `x` amount cost region order_date o SUM( AVG( COUNT( MAX( abs( zap( OVER QUALIFY PIVOT LATERAL VIEW EXPLODE FILTER USING VALUES INTERVAL DATE TRUE FALSE TABLESAMPLE OFFSET -- /* */ \\ @ # $ { } [ ] é ' ` \x00").split(" ")


def _broken(sql, rng):
    words = re.findall(r"'[^']*'|\w+|\s+|[^\w\s]", sql)
    for _ in range(rng.choice([1, 1, 1, 2, 3])):
        i, how = rng.randrange(len(words)), rng.random()
        if how < 0.6:
            words.insert(i, f" {rng.choice(TOKENS)} ")
        elif how < 0.8:
            words[i] = " "
        elif how < 0.9:
            words[i] = f" {rng.choice(TOKENS)} "
        else:
            j = rng.randrange(len(words))
            words[i], words[j] = words[j], words[i]
    return "".join(words)


def test_a_damaged_statement_is_never_a_failure_of_the_reader():
    rng = random.Random(51)
    good = [sql for _, _, sql in golden.statements()]
    seen = collections.Counter()
    for _ in range(30_000 if DEEP else 1_500):
        sql = _broken(rng.choice(good), rng)
        shape, _, _, _ = read_golden(sql)
        assert shape.reasons != ["reader_failed"], sql
        assert (shape.quality == "unreadable") == (not shape.values)
        seen[shape.quality] += 1
    print(dict(seen))
    assert min(seen[q] for q in sqlshape.QUALITY) > 0


def test_a_statement_with_words_put_in_or_taken_out_is_cleared_only_if_it_still_gives_the_same_figure():
    """The statement is run, in SQLite, before and after. `*_main_*` names are the same in both dialects."""
    rng = random.Random(52)
    db = _database(random.Random(43))
    db.setlimit(sqlite3.SQLITE_LIMIT_LENGTH, 1_000_000)
    cleared = ran = tried = 0
    keys = {t.replace(".", "_"): k for t, k in KEYS.items()}
    while tried < (12_000 if DEEP else 700):
        p = g.base(rng)
        sql = g.render(p, rng.choice(["plain", "alias", "nested", "case", "filter", "with", "two_steps", "one_group", "lookup"]), g.SQLite, rng)
        if not sql:
            continue
        r = route(p)
        r.source, r.unique_keys = r.source.replace(".", "_"), keys
        want = None
        for _ in range(12):
            tried += 1
            bad = _broken(sql, rng)
            if sqldiff.headline(sqldiff.compare(sqlshape.read(bad, AT, "UTC", 1), r)) != "none":
                continue
            cleared += 1
            stop = time.monotonic() + 5
            db.set_progress_handler(lambda: time.monotonic() > stop, 100_000)
            try:
                got = _figure(db, bad)
            except sqlite3.Error:
                continue          # SQLite does not know the syntax, or a needless join ran too long
            finally:
                db.set_progress_handler(None, 0)
            ran += 1
            want = _figure(db, sql) if want is None else want
            assert _equal(want, got), (sql, bad, want, got)
    print(f"{tried} damaged statements, {cleared} cleared, {ran} of them run and equal")
    assert ran > (300 if DEEP else 15)


UNKNOWN = [("SELECT zap(net_revenue) FROM {R} WHERE {NOV}", {"measure", "aggregate"}), ("SELECT SUM(zap(net_revenue)) FROM {R} WHERE {NOV}", {"measure"}), ("SELECT zap(SUM(net_revenue)) FROM {R} WHERE {NOV}", {"measure"}),
           ("SELECT SUM(net_revenue) FROM {R} WHERE zap(order_date) = 11", {"window"}), ("SELECT SUM(net_revenue) FROM {R} WHERE order_date >= zap('2026-11-01') AND order_date < '2026-12-01'", {"window"}),
           ("SELECT SUM(net_revenue) FROM {R} WHERE {NOV} AND zap(region)", {"filter"}), ("SELECT SUM(net_revenue) FROM {R} WHERE {NOV} AND zap(region) = 'west'", {"filter"}), ("SELECT SUM(net_revenue) FROM zap('x') WHERE {NOV}", {"source"}),
           ("SELECT SUM(net_revenue) FROM {R} PIVOT (SUM(x) FOR y IN ('a')) WHERE {NOV}", {"source", "measure"}), ("SELECT SUM(net_revenue) FROM {R} VERSION AS OF 3 WHERE {NOV}", {"source"}), ("SELECT SUM(net_revenue) FROM {R} r, zap(r.id) z WHERE r.order_date >= '2026-11-01' AND r.order_date < '2026-12-01'", {"join"}),
           ("SELECT SUM(net_revenue) FROM {R} WHERE {NOV} GROUP BY zap(region)", {"grain"}), ("SELECT SUM(net_revenue) FROM {R} WHERE {NOV} GROUP BY CUBE (region)", {"grain"}), ("SELECT SUM(net_revenue) FROM {R} WHERE {NOV} AND region = :r", {"filter"}),
           ("SELECT SUM(net_revenue) FROM {R} WHERE order_date >= :a AND order_date < :b", {"window"}), ("SELECT SUM(CASE region WHEN 'west' THEN net_revenue WHEN 'east' THEN 2 * net_revenue END) FROM {R} WHERE {NOV}", {"measure"}),
           ("WITH RECURSIVE a AS (SELECT * FROM {R}) SELECT SUM(net_revenue) FROM a WHERE {NOV}", {"source", "measure"}), ("SELECT SUM(net_revenue) FROM (SELECT * FROM {R} EXCEPT SELECT * FROM {G}) WHERE {NOV}", {"rows"})]


@pytest.mark.parametrize("sql,fields", UNKNOWN)
def test_what_the_reader_does_not_know_makes_its_field_unknown_and_never_exact(sql, fields):
    sql = sql.format(R=golden.R, G=golden.G, NOV=golden.NOV)
    shape = sqlshape.read(sql, "2026-12-15T10:00:00Z", "UTC", 1)
    assert shape.quality == "partial" or shape.reasons == ["older_version"], shape
    assert fields <= {f for alts in shape.values for v in alts for f in v.unknown}, [v.unknown for alts in shape.values for v in alts]
    parts = sqldiff.compare(shape, CertifiedRoute(golden.R, "net_revenue", "sum", Interval(*(__import__("datetime").date.fromisoformat(d) for d in ("2026-11-01", "2026-12-01"))), unique_keys={golden.R: ["id"]}))
    assert sqldiff.headline(parts) != "none" and all(p.outcome != "same" for p in parts if p.part in fields)


@pytest.mark.parametrize("sql,reason", [("SELECT " + "(" * 3_000 + "1" + ")" * 3_000, "unknown_syntax"), ("SELECT 1 FROM t WHERE " + " AND ".join(["(a = 1 OR b = 2)"] * 60), None), ("WITH a0 AS (SELECT 1 AS x), " + ", ".join(f"a{i} AS (SELECT * FROM a{i - 1} UNION ALL SELECT * FROM a{i - 1})" for i in range(1, 25)) + " SELECT SUM(x) FROM a24", "too_large"),
                                        ("x" * 50_000, "too_large"), ("SELECT SUM(a) FROM t WHERE " + " OR ".join(f"datediff(current_date(), order_date) = {i}" for i in range(400)), "too_many_conditions"), ("EXPLAIN SELECT 1", "not_a_query"), ("INSERT INTO t SELECT 1", "not_a_query"), ("SELECT 1; DROP TABLE t", "several_statements"), ("\x00", "not_a_query"), ("--", "not_a_query")], ids=range(10))
def test_a_statement_made_to_exhaust_the_reader_is_refused_quickly(sql, reason):
    start = time.monotonic()
    shape = sqlshape.read(sql, "2026-12-15T10:00:00Z")
    assert time.monotonic() - start < 20 and (reason is None or shape.reasons == [reason]), shape.reasons
