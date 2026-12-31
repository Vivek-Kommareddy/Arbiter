"""One question written many ways, and nearly the same question written the same ways.

A plan (tests/reading/generator.py, which knows nothing of the reader) is the certified route. Every style of the same
plan must never be called different; every changed plan must never be called the same, and only parts that truly changed
may be called different. A small SQLite database checks the generator's own claims: rewrites give the same figure, changes
give another one."""
import collections
import random
import sqlite3

from core import sqldiff, sqlshape
from core.platform import CertifiedRoute, Interval
from tests.reading import DEEP
from tests.reading import generator as g

AT = f"{g.TODAY}T10:00:00Z"
KEYS = {g.CUSTOMERS: ["customer_id"], g.LINES: ["order_id", "line_no"], g.ORDERS: ["order_id"], g.RAW: ["order_id"]}


def route(p: g.Plan) -> CertifiedRoute:
    measure = "*" if p.agg == "COUNT" else "customer_id" if p.agg == "COUNT_DISTINCT" else g.MEASURES[p.measure].format(o="")
    r = CertifiedRoute(p.table, measure, p.agg.lower(), Interval(p.start, p.end), {c: v if len(v) > 1 else v[0] for c, v in p.keep.items()}, unique_keys=KEYS)
    r.time_column = "order_date"
    return r


def judged(sql: str, r: CertifiedRoute):
    shape = sqlshape.read(sql, AT, "UTC", 1)
    parts = sqldiff.compare(shape, r)
    return shape, {p.part for p in parts if p.outcome == "different"}, sqldiff.headline(parts)


def pairs(seed: int, plans: int, styles_each: int):
    """(plan, change or None, style, SQL): distinct statements only."""
    rng, seen = random.Random(seed), set()
    for _ in range(plans):
        p = g.base(rng)
        for style in g.STYLES:
            sql = g.render(p, style, g.Databricks, rng)
            if sql and sql not in seen:
                seen.add(sql)
                yield p, None, style, sql
        for change in g.MUTATIONS:
            q = g.mutate(p, change, rng)
            if q is None:
                continue
            told = [(s, sql) for s in g.STYLES if (sql := g.render(q, s, g.Databricks, rng))]
            for style, sql in rng.sample(told, min(styles_each, len(told))):
                if sql not in seen:
                    seen.add(sql)
                    yield p, change, style, sql


def test_there_are_enough_styles_and_changes():
    assert len(g.STYLES) >= 12 and len(g.MUTATIONS) >= 20
    assert "sqlshape" not in open(g.__file__).read() and "core" not in {line.split()[1].split(".")[0] for line in open(g.__file__) if line.startswith(("import ", "from "))}


def test_a_rewrite_is_never_called_different_and_a_change_is_never_cleared():
    same = collections.Counter()
    changed = collections.defaultdict(collections.Counter)
    wrong, slow = [], collections.Counter()
    for p, change, style, sql in pairs(41, 160 if DEEP else 6, 3 if DEEP else 1):
        shape, different, head = judged(sql, route(p))
        assert shape.reasons != ["reader_failed"], sql
        if change is None:
            same[head] += 1
            if different or head not in ("none", "unclear"):
                wrong.append(("accused", style, different, sql))
            if shape.quality != "exact" or head != "none":
                slow[style] += 1
            continue
        truly = g.MUTATIONS[change][0]
        changed[change]["named" if different else "unclear"] += 1
        if head == "none":
            wrong.append(("cleared", change, style, sql))
        if different - truly:
            wrong.append(("wrong part", change, style, different, sql))
    total = sum(sum(c.values()) for c in changed.values())
    print(f"{sum(same.values())} rewrites: {dict(same)}; not settled by style: {dict(slow)}\n{total} changed statements; not named: { {k: f'{c['unclear']}/{sum(c.values())}' for k, c in changed.items() if c['unclear']} }")
    assert not wrong, (len(wrong), collections.Counter(w[:3] if w[0] != "accused" else w[:2] for w in map(lambda w: tuple(map(str, w)), wrong)).most_common(12), wrong[:3])
    assert same["none"] >= 0.95 * sum(same.values()), (same, slow)
    assert sum(c["named"] for c in changed.values()) >= 0.85 * total, {k: dict(c) for k, c in changed.items()}


def _database(rng) -> sqlite3.Connection:
    db = sqlite3.connect(":memory:")
    cols = {g.ORDERS: "order_id, order_date, customer_id, amount, cost, quantity, unit_price, region, status, channel", g.CUSTOMERS: "customer_id, tier", g.LINES: "order_id, line_no, sku"}
    cols[g.RAW] = cols[g.ORDERS]
    for name, rows in g.rows(rng).items():
        t = name.replace(".", "_")
        db.execute(f"CREATE TABLE {t} ({cols[name]})")
        db.executemany(f"INSERT INTO {t} VALUES ({', '.join('?' * len(rows[0]))})", rows)
        db.execute(f"CREATE INDEX ix_{t} ON {t} ({cols[name].split(',')[0]})")
    return db


def _figure(db, sql):
    out = [r[-1] for r in db.execute(sql).fetchall()]
    return out[0] if len(out) == 1 else out


def _equal(a, b) -> bool:
    return a == b if isinstance(a, list) or isinstance(b, list) or a is None or b is None else abs(a - b) <= 0.006 + 1e-9 * abs(a)


def test_the_generators_claims_hold_when_the_statements_are_run():
    """The same writer, for SQLite. This checks the labels, not the reader. A TABLESAMPLE has no SQLite form and is left out.
    A changed sum must be another sum; a changed count, average, smallest or largest value may by chance be the same."""
    rng = random.Random(43)
    db = _database(rng)
    equal = moved = still = 0
    for _ in range(100 if DEEP else 8):
        p = g.base(rng)
        want = _figure(db, g.render(p, "alias", g.SQLite, rng))
        for style in g.STYLES:
            sql = g.render(p, style, g.SQLite, rng)
            if sql:
                got = _figure(db, sql)
                assert _equal(want, got) or (want is None and got == 0), (style, want, got, sql)      # COALESCE of no rows
                equal += 1
        for change in g.MUTATIONS:
            q = None if change == "a_sample" else g.mutate(p, change, rng)
            sql = q and g.render(q, rng.choice(["alias", "alias", "nested", "with_renamed"]), g.SQLite, rng)
            if not sql:
                continue
            got = _figure(db, sql)
            if p.agg == "SUM":
                assert not _equal(want, got) or not want, (change, want, got, sql)
            moved, still = moved + (not _equal(want, got)), still + _equal(want, got)
    print(f"{equal} rewrites run and equal; {moved} changes run and different, {still} gave the same figure on this data")
    assert equal >= 100 and moved > 3 * still
