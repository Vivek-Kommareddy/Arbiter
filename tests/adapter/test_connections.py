"""The store against a warehouse holds several connections, so one slow statement does not hold up the others, and sends a number
with decimals as the double it is."""
import sys
import threading
import time
import types

import pytest

from core.config import Config
from core.store import DatabricksStore, StoreUnavailable


class Warehouse:
    """Connections whose statements take as long as the test says."""

    def __init__(self):
        self.opened, self.closed, self.at_once, self.most, self.sent, self.hold = 0, 0, 0, 0, [], threading.Event()
        self.lock = threading.Lock()

    def connect(self):
        self.opened += 1
        house = self

        class Cursor:
            description = [("n",)]

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def execute(self, sql, params):
                with house.lock:
                    house.at_once += 1
                    house.most = max(house.most, house.at_once)
                    house.sent.append(params)
                if "slow" in sql:
                    house.hold.wait(10)
                else:
                    time.sleep(0.01)
                with house.lock:
                    house.at_once -= 1

            def fetchall(self):
                return [(1,)]
        return types.SimpleNamespace(cursor=Cursor, close=lambda: setattr(house, "closed", house.closed + 1))


@pytest.fixture
def house(monkeypatch):
    monkeypatch.setenv("ARBITER_CATALOG", "arbiter_test")
    store, w = DatabricksStore(Config.load(overrides={"deployment": {"mode": "databricks"}})), Warehouse()
    monkeypatch.setattr(store, "_connect", w.connect)
    w.store = store
    yield w
    w.hold.set()


def start(n, f):
    threads = [threading.Thread(target=f, daemon=True) for _ in range(n)]
    for t in threads:
        t.start()
    return threads


def until(said):
    end = time.monotonic() + 5
    while not said():
        assert time.monotonic() < end
        time.sleep(0.005)


def test_a_slow_statement_does_not_hold_up_the_others(house):
    start(1, lambda: house.store._run("SELECT slow", []))
    until(lambda: house.at_once == 1)
    began = time.monotonic()
    assert house.store._run("SELECT 1", []) == [{"n": 1}] and time.monotonic() - began < 2 and not house.store.busy


def test_no_more_connections_than_the_limit_and_they_are_used_again(house):
    for t in start(40, lambda: house.store._run("SELECT 1", [])):
        t.join()
    assert 1 < house.most <= house.store.POOL and house.opened <= house.store.POOL and house.store.statements == 40
    house.store.close()
    assert house.closed == house.opened


def test_when_all_are_at_work_a_statement_waits_and_the_process_still_says_it_is_alive(house, monkeypatch):
    import app.backend.main as main
    start(house.store.POOL, lambda: house.store._run("SELECT slow", []))
    until(lambda: house.at_once == house.store.POOL)
    monkeypatch.setattr(house.store, "SLOT_WAIT", 0.05)
    with pytest.raises(StoreUnavailable) as e:
        house.store._run("UPDATE x SET a = 1", [])
    assert not e.value.maybe_applied and house.store.busy
    monkeypatch.setattr(main, "STORE", house.store)
    assert main.livez() == {"ok": True} and len(house.sent) == house.store.POOL, "liveness does not stand in the queue"
    house.hold.set()
    until(lambda: not house.store.busy)


def test_a_number_with_decimals_is_sent_as_a_double(house, monkeypatch):
    made = lambda kind: lambda value, name: (kind, name, value)        # noqa: E731
    native = types.SimpleNamespace(DoubleParameter=made("double"), dbsql_parameter_from_primitive=made("as it is"))
    monkeypatch.setitem(sys.modules, "databricks.sql.parameters", types.SimpleNamespace(native=native))
    house.store._run("SELECT 1", ["a", 0.7, None, 3, True])
    house.store._run("SELECT 1", ["a", 3])
    assert house.sent == [[("as it is", "p0", "a"), ("double", "p1", 0.7), ("as it is", "p2", None), ("as it is", "p3", 3), ("as it is", "p4", True)], {"p0": "a", "p1": 3}]


def test_the_real_connector_sends_it_in_double_precision():
    native = pytest.importorskip("databricks.sql.parameters").native if "databricks.sql.parameters" not in sys.modules else sys.modules["databricks.sql.parameters"].native
    got = DatabricksStore._bound(["a", 0.7, None, 3])
    assert all(isinstance(p, native.DbsqlParameterBase) for p in got)
    sent = [p.as_tspark_param(named=True) for p in got]
    assert [(p.name, p.type) for p in sent] == [("p0", "STRING"), ("p1", "DOUBLE"), ("p2", "VOID"), ("p3", "INT")] and sent[1].value.stringValue == "0.7"
