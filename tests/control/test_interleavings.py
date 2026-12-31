"""Every order in which two approvers and a worker can reach the database, on the real code.

Each person or worker runs in a thread that waits for its turn before every store operation on the fix, its approvals
and the switches, and before the send itself. The explorer tries every choice of who goes next. Two orders that lead to
the same tables, with every thread having seen the same answers, have the same future, so that future is walked once
and counted for both. The counts printed (`-s`) are of whole orders covered and of different states reached.

By default two actors at a time are explored (seconds). ARBITER_DEEP=1 explores three, in every variation (about half an hour).
"""
import copy
import hashlib
import json
import sqlite3
import threading
from datetime import datetime, timedelta, timezone

import pytest

from board.schema import TABLES
from control.people import APP, DEEP, WHY
from core import approvals, controls, duties, util
from core.config import Config
from core.log import set_setting
from core.platform import Platform
from core.store import SqliteStore

OTHER = "app.two@example.invalid"
WATCHED = {"fixes", "approvals"}         # and "settings" where somebody changes a switch meanwhile: a read that nobody can influence needs no turn
T0 = datetime(2026, 3, 2, 9, 0, tzinfo=timezone.utc)
OPS = ("select", "get", "count", "total", "insert", "insert_absent", "update", "claim", "delete", "update_setting")


class Died(BaseException):
    """The process is gone: nothing in the program catches this."""


class Stepped(SqliteStore):
    """A store in which an actor waits for its turn before each operation that others can see or cause."""


def _step(name):
    real = getattr(SqliteStore, name)

    def op(self, *a, **kw):
        actor = getattr(threading.current_thread(), "actor", None)
        table = "settings" if name == "update_setting" else a[0]
        if actor is None or actor.inside or table not in WATCHED:
            return real(self, *a, **kw)
        actor.wait(f"{name} {table}")
        actor.inside = True
        try:
            out = real(self, *a, **kw)
        except Exception as exc:
            actor.saw(type(exc).__name__)
            raise
        finally:
            actor.inside = False
        actor.saw(out)
        return out
    return op


for _n in OPS:
    if hasattr(SqliteStore, _n):
        setattr(Stepped, _n, _step(_n))


class Actor(threading.Thread):
    def __init__(self, n, work, dies_at=None):
        super().__init__(daemon=True)
        self.actor, self.n, self.work, self.dies_at = self, n, work, dies_at
        self.go, self.at_door = threading.Semaphore(0), threading.Semaphore(0)
        self.inside, self.done, self.steps, self.ids = False, False, 0, 0
        self.history, self.out = hashlib.sha256(), None

    def run(self):
        try:
            self.wait("start")
            self.out = self.work()
        except Died:
            self.out = "died"
        except Exception as exc:
            self.out = exc
        self.done = True
        self.at_door.release()

    def wait(self, what):
        self.next = what
        self.at_door.release()
        self.go.acquire()
        self.steps += 1
        if self.dies_at == self.steps:
            raise Died()

    def saw(self, value):
        self.history.update(json.dumps(value, sort_keys=True, default=str).encode())

    def step(self):
        self.go.release()
        self.at_door.acquire()


class Target(Platform):
    """Where fixes go. It keeps the exact text of everything that arrives."""

    def __init__(self, reply):
        self.reply, self.got = reply, []

    def send(self, fix, case):
        actor = getattr(threading.current_thread(), "actor", None)
        if actor:
            actor.wait("send")
        reply = self.reply(len(self.got))
        if reply != "refused":
            self.got.append(copy.deepcopy(fix))
        if reply == "refused":
            raise ConnectionRefusedError("closed")
        if reply == "silent":
            raise TimeoutError("no answer")
        return {"ref": f"ref-{len(self.got)}", "undo": {}}


CFG = Config.load()


def _template():
    s = SqliteStore(":memory:")
    s.ensure_schema()
    now = util.iso(T0)
    s.insert("cases", {"case_id": "case_1", "state": "act", "turn_id": "t1", "turn_ids": ["t1"], "opened_at": now, "updated_at": now, "reopened": 0, "planted": False})
    s.insert("verdicts", {"verdict_id": "v1", "case_id": "case_1", "verdict": "data_wrong", "confidence": 0.9, "superseded": False, "created_at": now})
    s.insert("fixes", {"fix_id": "fix_1", "case_id": "case_1", "type": "data_incident", "target": "table", "title": "The table is late", "draft": "Load it again.",
                       "state": "awaiting_approval", "created_at": now})
    s.update("fixes", {"fix_id": "fix_1"}, {"digest": approvals.digest(s.get("fixes", "fix_1"))})
    set_setting(s, "features", {"outbound": True}, "test")
    return s._db.serialize()


@pytest.fixture(scope="module")
def blob():
    before = util._NOW_OVERRIDE
    util._NOW_OVERRIDE = T0
    yield _template()
    util._NOW_OVERRIDE = before


@pytest.fixture(autouse=True)
def fixed_ids(monkeypatch):
    real = util.new_id

    def new_id(prefix):         # ids follow from who asked and how often, so that equal states are equal
        actor = getattr(threading.current_thread(), "actor", None)
        if actor is None:
            return real(prefix)
        actor.ids += 1
        return f"{prefix}_{actor.n:02x}{actor.ids:010x}"
    monkeypatch.setattr(util, "new_id", new_id)


SEEN_TABLES = ("fixes", "approvals", "cases", "settings", "recalls")


def _state(store, target, actors) -> str:
    h = hashlib.sha256()
    for t in SEEN_TABLES:
        h.update(repr([tuple(r) for r in store._db.execute(f"SELECT * FROM {t} ORDER BY 1").fetchall()]).encode())
    h.update(repr(sorted(tuple(r) for r in store._db.execute("SELECT action, actor, detail FROM activity_log").fetchall())).encode())
    h.update(repr([approvals.digest(f) for f in target.got]).encode())
    for a in actors:
        h.update(f"{a.n} {a.done} {a.steps}".encode() + a.history.digest())
    return h.hexdigest()


def explore(blob, make, check, reply=lambda n: "ok", limit=None):
    """Run every order. `make(store, target)` gives the actors' work; `check` looks at each finished run."""
    ways: dict[str, int] = {}           # state -> how many whole orders go on from it
    finished = 0

    def run(choices):
        store = Stepped(":memory:")
        store._db.deserialize(blob)
        store._db.row_factory = sqlite3.Row
        target = Target(reply)
        actors = [Actor(n, w) for n, w in enumerate(make(store, target))]
        for a in actors:
            a.start()
            a.at_door.acquire()
        for c in choices:
            actors[c].step()
        return store, target, actors

    def close(actors):
        for a in actors:
            if not a.done:
                a.dies_at = a.steps + 1
                a.step()
            a.join(5)

    # Depth first. `path` is the choices so far; each stack entry holds the state and the choices still to try from it.
    store, target, actors = run([])
    root = _state(store, target, actors)
    stack, path, live = [[root, [a.n for a in actors if not a.done], 0]], [], (store, target, actors)
    while stack:
        state, todo, total = stack[-1]
        if not todo:
            ways[state] = total
            stack.pop()
            if live:
                close(live[2])
                live = None
            if path:
                path.pop()
                stack[-1][2] += total
            continue
        c = todo.pop(0)
        if live is None:
            live = run(path)
        live[2][c].step()
        now = _state(*live)
        if now in ways:
            stack[-1][2] += ways[now]
            close(live[2])
            live = None
            continue
        path.append(c)
        left = [a.n for a in live[2] if not a.done]
        if not left:
            check(*live)
            finished += 1
            stack.append([now, [], 1])
        else:
            stack.append([now, left, 0])
        assert limit is None or len(ways) < limit
    return ways[root], len(ways), finished


def decide(store, target, person, decision, seen, **kw):
    return lambda: approvals.decide(store, CFG, target, "fix_1", person, decision, WHY, seen, **kw)


def fair(store, target, actors):
    """What must hold however it went."""
    fix, rows = store.get("fixes", "fix_1"), store.select("approvals")
    said = [a for a in actors if a.n < 2]
    winners = [a for a in said if not isinstance(a.out, BaseException)]
    assert len(rows) <= 1 and len(winners) == len(rows), (fix["state"], [a.out for a in actors])
    for a in said:
        assert not isinstance(a.out, BaseException) or isinstance(a.out, duties.Moved), a.out
    assert len(target.got) <= 1
    if not rows or rows[0]["decision"] != "approved":
        assert not target.got
    for sent in target.got:
        assert approvals.digest(sent) == rows[0]["digest"]
    assert len(actors) < 3 or not isinstance(actors[2].out, BaseException), actors[2].out
    return fix, rows


def _seen(blob):
    s = SqliteStore(":memory:")
    s._db.deserialize(blob)
    s._db.row_factory = sqlite3.Row
    return approvals.digest(s.get("fixes", "fix_1"))


@pytest.mark.parametrize("second", ["approved", "rejected", "sent_back"])
@pytest.mark.parametrize("reply", ["ok", "silent", "refused"])
def test_two_approvers_and_a_worker(blob, second, reply):
    if not DEEP and reply != "ok":
        pytest.skip("run with ARBITER_DEEP=1")
    seen = _seen(blob)
    kw = {"sent_back": "too_broad"} if second == "sent_back" else {}

    def make(store, target):
        return [decide(store, target, APP, "approved", seen), decide(store, target, OTHER, second, seen, **kw),
                lambda: approvals.release_held(store, CFG, target)][:3 if DEEP else 2]

    def check(store, target, actors):
        fix, rows = fair(store, target, actors)
        assert len(rows) == 1
        if rows[0]["decision"] == "approved" and reply == "ok":
            assert fix["state"] in approvals.DONE and len(target.got) == 1
        if reply == "silent" and target.got:
            assert fix["state"] == "check_at_target"
    orders, states, ends = explore(blob, make, check, lambda n: reply)
    print(f"\ntwo approvers ({second}), {"and a worker, " if DEEP else ""}target {reply}: {orders:,} orders, {states:,} states, {ends} different ends")
    assert orders > (10 ** 6 if DEEP else 10 ** 3)


FIELDS = {"type": "decision_brief", "title": "Another title", "target": "another table", "draft": "Load something else.", "patch": {"k": 1}, "proof": {"status": "passed"}}


@pytest.mark.parametrize("field", list(FIELDS))
def test_a_field_is_changed_at_any_moment(blob, field):
    """One approver, a worker, and somebody who changes one field behind Arbiter's back at every possible moment."""
    seen = _seen(blob)

    def make(store, target):
        change = lambda: store.update("fixes", {"fix_id": "fix_1", "state": ("in", ["awaiting_approval", "approved", "sending"])}, {field: FIELDS[field]})      # noqa: E731
        return [decide(store, target, APP, "approved", seen), change, lambda: approvals.release_held(store, CFG, target)][:3 if DEEP else 2]

    def check(store, target, actors):
        rows = store.select("approvals")
        assert len(rows) <= 1 and len(target.got) <= 1
        for sent in target.got:
            assert approvals.digest(sent) == rows[0]["digest"] == seen
    orders, states, ends = explore(blob, make, check)
    print(f"\n{field} changed at any moment: {orders:,} orders, {states:,} states, {ends} different ends")


def test_stop_is_pressed_at_any_moment(blob, monkeypatch):
    monkeypatch.setitem(globals(), "WATCHED", {"fixes", "approvals", "settings"})
    seen = _seen(blob)

    def make(store, target):
        return [decide(store, target, APP, "approved", seen), lambda: controls.set_stop(store, True, OTHER, ""), lambda: approvals.release_held(store, CFG, target)][:3 if DEEP else 2]

    def check(store, target, actors):
        fix = store.get("fixes", "fix_1")
        assert len(target.got) <= 1 and fix["state"] in approvals.DONE + ("approved",)
        assert (fix["state"] == "approved") == (not target.got)
    orders, states, ends = explore(blob, make, check)
    print(f"\nstop pressed at any moment: {orders:,} orders, {states:,} states, {ends} different ends")


@pytest.mark.parametrize("reply", ["ok", "silent", "refused"])
def test_a_worker_dies_at_every_step_and_nothing_is_sent_twice(blob, reply):
    """The first worker stops before each of its operations in turn. Three later runs, each half an hour on, find what it left."""
    tried = 0
    for dies_at in range(1, 60):
        store = Stepped(":memory:")
        store._db.deserialize(blob)
        store._db.row_factory = sqlite3.Row
        target = Target(lambda n: reply)
        approver = Actor(0, decide(store, target, APP, "approved", _seen(blob)), dies_at)
        approver.start()
        approver.at_door.acquire()
        while not approver.done:
            approver.step()
        try:
            for n in range(1, 4):
                util._NOW_OVERRIDE = T0 + timedelta(minutes=30 * n)
                approvals.release_held(store, CFG, target)
        finally:
            util._NOW_OVERRIDE = T0
        assert len(target.got) <= 1, dies_at
        fix, rows = store.get("fixes", "fix_1"), store.select("approvals")
        if fix["state"] != "awaiting_approval":
            assert len(rows) == 1 and rows[0]["digest"] == approvals.digest(fix) and rows[0]["approver"] == APP       # the record is there even when its writer died before writing it
        tried += 1
        if approver.out != "died":
            break
    print(f"\nstopped before each of {tried - 1} operations, target {reply}")
    assert 8 < tried < 59


def test_the_explorer_finds_a_race_that_is_there(blob):
    """The same search on a decision made the old way, read and then written: it must report two decisions."""
    def old(store, decision):
        def work():
            if store.get("fixes", "fix_1")["state"] == "awaiting_approval":
                store.update("fixes", {"fix_id": "fix_1"}, {"state": decision})
                store.insert("approvals", {"approval_id": util.new_id("apr"), "fix_id": "fix_1", "decision": decision})
        return work
    most = []
    explore(blob, lambda store, target: [old(store, "approved"), old(store, "rejected")], lambda store, target, actors: most.append(store.count("approvals")))
    assert max(most) == 2 and min(most) == 1


def test_every_table_is_real():
    assert set(SEEN_TABLES) <= set(TABLES)
