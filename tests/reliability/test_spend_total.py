"""The day's spend is asked for before every rerun. Inside `store.gathering()` a thread keeps the figure up itself and reads it again
every twenty seconds. What is checked: it is never below what this thread has spent, and it catches up with the others."""
import random

import pytest

from core import store as stores
from core import util
from core.store import SqliteStore


@pytest.fixture()
def clock(monkeypatch):
    now = [1_000_000.0]
    monkeypatch.setattr(stores.time, "time", lambda: now[0])
    return now


def spent(amount, day="2026-06-01"):
    return {"spend_id": util.new_id("spd"), "day": day, "amount": amount, "time": f"{day}T10:00:00+00:00"}


WHERE = {"day": "2026-06-01"}


def asks(store, monkeypatch):
    seen, real = [], store._ask
    monkeypatch.setattr(store, "_ask", lambda sql, params: seen.append(sql) or real(sql, params))
    return seen


def test_the_total_is_read_once_and_then_kept_up(store, monkeypatch, clock):
    store.insert("spend", spent(5.0))
    seen = asks(store, monkeypatch)
    with store.gathering():
        for n in range(10):
            assert store.total("spend", "amount", WHERE) == pytest.approx(5.0 + n * 0.5)
            store.insert("spend", [spent(0.5), spent(9.0, "2026-05-31")])
        assert len(seen) == 1 and store.total("spend", "amount", {"day": "2026-05-31"}) == pytest.approx(90.0), "another question is another figure"
    assert store.total("spend", "amount", WHERE) == pytest.approx(10.0), "and outside every total is read"


def test_what_others_spend_is_seen_after_twenty_seconds_and_not_later(store, monkeypatch, clock):
    with store.gathering():
        assert store.total("spend", "amount", WHERE) == 0
        store._run("INSERT INTO spend (spend_id, day, amount, time) VALUES ('other', '2026-06-01', 7.0, '2026-06-01T11:00:00+00:00')", [])
        store.insert("spend", spent(1.0))
        clock[0] += store.TOTAL_TTL - 0.01
        assert store.total("spend", "amount", WHERE) == 1.0
        clock[0] += 0.02
        assert store.total("spend", "amount", WHERE) == 8.0
        clock[0] += store.TOTAL_TTL - 0.01
        assert store.total("spend", "amount", WHERE) == 8.0
    with store.gathering():
        assert store.total("spend", "amount", WHERE) == 8.0, "the next gathering starts afresh"


@pytest.mark.parametrize("seed", range(20))
def test_the_running_figure_is_what_a_read_would_give(seed, store, clock):
    """Twenty random histories of rows and questions, each checked against a second store that never gathers."""
    r, plain = random.Random(seed), SqliteStore(":memory:")
    plain.ensure_schema()
    wheres = [None, WHERE, {"day": ("in", ["2026-06-01", "2026-05-30"])}, {"day": ("!=", "2026-05-31")}, {"time": ("<", "2026-06-01T00:00:00+00:00")}, {"amount": (">=", 1.5)}]
    with store.gathering():
        for _ in range(60):
            clock[0] += r.choice((0, 1, 9))
            if r.random() < 0.6:
                rows = [spent(round(r.uniform(0, 3), 2), r.choice(("2026-05-30", "2026-05-31", "2026-06-01"))) for _ in range(r.randint(1, 4))]
                store.insert("spend", rows)
                plain.insert("spend", rows)
            w = r.choice(wheres)
            assert store.total("spend", "amount", w) == pytest.approx(plain.total("spend", "amount", w))
