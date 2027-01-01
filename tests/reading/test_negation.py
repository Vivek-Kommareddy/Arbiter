"""A condition and its opposite must never be read as one. Thousands of conditions with a NOT somewhere in them are written at random,
read, and run on a small invented table that holds every combination of values, the empty ones included.

Two readings that say the same must let the same rows through. What is called the certified condition must be it, and what is called
another one must be another one. ARBITER_DEEP=1 writes twenty times as many."""
import collections
import itertools
import random
import re
import sqlite3
from datetime import date

from core import sqldiff, sqlshape
from core.platform import CertifiedRoute, Interval
from tests.reading import DEEP

AT, N = "2026-12-10T10:00:00Z", 40_000 if DEEP else 2_000
STATUS, REGION, UNITS, PAID = (None, "paid", "open", "Paid", "payable"), (None, "west", "east"), (None, 0, 1, 5, 9), (None, 1, 0)
DAYS = ("2026-10-31", "2026-11-01", "2026-11-15", "2026-11-30", "2026-12-01")
Q = "'{}'".format


def _tables() -> list[sqlite3.Connection]:
    """The same orders beside three contents of the other table: what a subquery lets through depends on it."""
    return [_table(gone) for gone in ("east", "west", None)]


def _table(gone) -> sqlite3.Connection:
    db = sqlite3.connect(":memory:")
    db.execute("PRAGMA case_sensitive_like = ON")
    db.create_function("REGEXP", 2, lambda pattern, x: None if x is None else re.search(pattern, x) is not None)
    db.execute("CREATE TABLE orders (id INTEGER PRIMARY KEY, status, region, units, is_paid, order_date)")
    db.execute("CREATE TABLE gone (region)")
    db.execute("INSERT INTO gone SELECT ? WHERE ? IS NOT NULL", (gone, gone))
    db.executemany("INSERT INTO orders (status, region, units, is_paid, order_date) VALUES (?, ?, ?, ?, ?)", itertools.product(STATUS, REGION, UNITS, PAID, DAYS))
    return db


def leaf(r: random.Random) -> tuple[str, str]:
    """(the condition for Databricks, the same for SQLite)."""
    col, values = r.choice((("status", STATUS[1:]), ("region", REGION[1:])))
    some = r.sample(values, r.randint(1, 2))
    word = r.choice(("LIKE", "NOT LIKE"))
    both = lambda s: (s, s)  # noqa: E731
    return r.choice((
        lambda: both(f"{col} {word} {Q(r.choice([*values, 'pa%', 'P%', '%e%', 'w_st']))}"),
        lambda: (f"{col} {word.replace('LIKE', 'ILIKE')} {Q(p := r.choice(['PAID', 'pa%', 'WEST']))}", f"lower({col}) {word} {Q(p.lower())}"),
        lambda: both(f"{col} {r.choice(('IN', 'NOT IN'))} ({', '.join(map(Q, some))})"),
        lambda: both(f"{col} {r.choice(('=', '<>', '!='))} {Q(some[0])}"),
        lambda: both(f"{Q(some[0])} {r.choice(('=', '<>'))} {col}"),
        lambda: both(f"{r.choice((col, 'units', 'is_paid', 'order_date'))} {r.choice(('IS NULL', 'IS NOT NULL'))}"),
        lambda: both(f"units {r.choice(('BETWEEN', 'NOT BETWEEN'))} {r.randint(0, 2)} AND {r.randint(3, 9)}"),
        lambda: both(f"units {r.choice(('<', '<=', '>', '>=', '=', '<>'))} {r.choice(UNITS[1:])}"),
        lambda: both(r.choice(("is_paid", "NOT is_paid", "is_paid = true", "is_paid <> true", "is_paid IS TRUE", "is_paid IS NOT TRUE", "is_paid IS FALSE", "is_paid IS NOT FALSE"))),
        lambda: (f"{col} {(op := r.choice(('<=>', 'IS DISTINCT FROM', 'IS NOT DISTINCT FROM')))} {Q(some[0])}", f"{col} {'IS NOT' if op == 'IS DISTINCT FROM' else 'IS'} {Q(some[0])}"),
        lambda: (f"{col} {'NOT ' * (n := r.randint(0, 1))}RLIKE '{some[0][:2]}'", f"{col} {'NOT ' * n}REGEXP '{some[0][:2]}'"),
        lambda: both(f"order_date {word} {Q(r.choice(('2026-11%', '2026-11-01', '2026-1%')))}"),
        lambda: (f"CAST(order_date AS STRING) {word} '2026-11-%'", f"order_date {word} '2026-11-%'"),
        lambda: both(f"order_date {r.choice(('BETWEEN', 'NOT BETWEEN'))} '2026-11-01' AND '2026-11-30'"),
        lambda: both(f"order_date {r.choice(('<', '>=', '=', '<>'))} {Q(r.choice(DAYS[1:]))}"),
        lambda: both(f"{r.choice(('EXISTS', 'NOT EXISTS'))} (SELECT 1 FROM gone g WHERE g.region = orders.region)"),
        lambda: both(f"region {r.choice(('IN', 'NOT IN'))} (SELECT region FROM gone)"),
        lambda: both(f"coalesce({col}, {Q(r.choice(('x', some[0])))}) {r.choice(('=', '<>'))} {Q(some[0])}"),
    ))()


def condition(r: random.Random, depth: int) -> tuple[str, str]:
    """A tree of conditions, with a NOT on any of its groups."""
    if not depth or r.random() < 0.3:
        return leaf(r)
    a, b, word, no = condition(r, depth - 1), condition(r, depth - 1), r.choice((" AND ", " OR ")), r.choice(("", "NOT "))
    return tuple(f"{no}({x}{word}{y})" for x, y in zip(a, b))


def written(seed: int, n: int):
    r, seen = random.Random(seed), set()
    while len(seen) < n:
        text, run = condition(r, r.randint(0, 2))
        if text not in seen:
            seen.add(text)
            yield text, run


def rows(dbs, where: str) -> frozenset:
    return frozenset((k, i) for k, db in enumerate(dbs) for (i,) in db.execute(f"SELECT id FROM orders WHERE {where}"))


def read(text: str):
    return sqlshape.read(f"SELECT SUM(amount) FROM main.sales.orders WHERE {text}", AT, "UTC", 1)


def test_two_conditions_read_as_one_let_the_same_rows_through():
    db, said, exact, wrong = _tables(), {}, 0, []
    for text, run in written(1, N):
        shape = read(text)
        v = shape.values[0][0]
        if shape.quality != "exact" or v.unknown:
            continue
        exact += 1
        if v.mixed:                      # a part of an OR is not said in full, and the comparison calls nothing the same by it
            continue
        key = (v.period, tuple(sorted((f.op, f.column, tuple(sorted(map(repr, f.values))), f.any_case) for f in v.filters)))
        got = rows(db, run)
        first, held = said.setdefault(key, (text, got))
        if held != got:
            wrong.append((first, text))
    assert not wrong, (len(wrong), wrong[:8])
    assert exact > 0.4 * N and len(said) > N // 10, (exact, len(said))


CERTIFIED = [({"status": "paid"}, "status = 'paid'"), ({"status": ["paid", "open"]}, "status IN ('paid', 'open')"), ({"is_paid": True}, "is_paid"),
             ({"region": "west", "status": "paid"}, "region = 'west' AND status = 'paid'"), ({}, "1 = 1")]


def test_a_condition_called_certified_is_and_one_called_another_is_not():
    """A random condition alone, or beside the certified ones, against the certified figure's own."""
    db, told = _tables(), collections.Counter()
    for k, (text, run) in enumerate(written(2, N)):
        held, own = CERTIFIED[k % len(CERTIFIED)]
        month = "order_date BETWEEN '2026-11-01' AND '2026-11-30'"
        whole = (lambda c: f"{month} AND ({c})") if k % 3 else (lambda c: f"({c}) AND {own} AND {month}")  # noqa: E731
        shape = read(whole(text))
        route = CertifiedRoute("main.sales.orders", "amount", "sum", Interval(date(2026, 11, 1), date(2026, 12, 1)), held, time_column="order_date")
        parts = sqldiff.compare(shape, route)
        outcomes = {p.outcome for p in parts if p.part in ("filter", "window")}
        same = rows(db, whole(run)) == rows(db, f"{month} AND {own}")
        if shape.quality == "exact" and outcomes == {"same"}:
            told["same"] += 1
            assert same, f"cleared: {whole(text)} against {own}"
        elif "different" in outcomes:
            told["different"] += 1
            idle = same and any(p.relation == "extra" for p in parts) and "OR" in re.split(r"\W+", text) + ["OR"] * ("NOT (" in text)
            told["idle"] += idle                     # an OR that is always true is there and changes nothing. Whether it moves the figure is asked before anything is blamed
            assert idle or not same, f"accused: {whole(text)} against {own}"
    assert told["same"] > N // 200 and told["different"] > N // 10 and told["idle"] <= 0.01 * told["different"], told
