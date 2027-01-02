"""Leave a dependency alone for a while once it keeps failing (settings `breaker.*`).

An outage delays work. It must not use up a case's attempts, flood the desk with alerts, or meet a struggling service
with more load. So each dependency has a breaker:

  closed     calls go through. This many failures in a row (`breaker.failures`) open it, and so do three in a row that
             reach over a quarter of an hour: where few cases are worked an outage meets few calls.
  open       nobody calls. Work that needs the dependency waits in the queue and keeps its attempts.
  half_open  the pause is over: one caller is let through as a test. If that call works the breaker closes and the
             waiting work is released. If it fails the pause doubles, up to `breaker.max_open_seconds`.

The state is one row per dependency in `breakers`, so every worker in every job sees the same outage and it raises one
alert, however many cases it touches. The failures before it opens are counted in that row too, because a worker's
process ends when its queue is empty and the next one must go on counting. A call that works costs no statement, unless
it ends a row of failures. While the store itself does not answer, failures are kept in memory and written with the next.
"""
from __future__ import annotations

import threading
import time
from datetime import timedelta

from core import util
from core.platform import TRANSIENT, Unavailable
from core.store import WriteConflict

DEPENDENCIES = {"genie_one": "Genie One", "verifier": "the independent checker", "models": "the model endpoints", "ontology": "the ontology",
                "genie_code": "Genie Code", "table_health": "table health and lineage", "warehouse": "the SQL warehouse"}
REFRESH = 5.0               # seconds a process may go on using the state it last read from the store
PROBE_MINUTES = 15          # a test call that has not come back by then is given up, and another may be made
STEADY, STEADY_MINUTES = 3, 15      # this many failures in a row, the first this long ago, are an outage as well
SAME_OUTAGE_MINUTES = 120   # a dependency that fails again this soon after it recovered comes and goes: that is one outage, and one alert


class Open(Unavailable):
    """The call was not made, because its dependency is being left alone. Nothing was sent and nothing was learned."""
    not_called = True

    def __init__(self, dependency: str):
        super().__init__(f"{dependency} is being left alone")
        self.dependency = dependency


class _Book:
    """What one process knows about the breakers of one store."""

    def __init__(self, store):
        self.store, self.lock = store, threading.RLock()
        self.rows: dict[str, dict] = {}
        self.unwritten: dict[str, int] = {}     # failures the store could not be told about yet
        self.read_at = -REFRESH
        self.failures, self.open_seconds, self.max_open_seconds = 5, 60.0, 900.0

    def read(self, fresh: bool = False) -> dict[str, dict]:
        with self.lock:
            if fresh or time.monotonic() - self.read_at >= REFRESH:
                try:
                    self.rows = {r["dependency"]: r for r in self.store.select("breakers")}
                except TRANSIENT:
                    pass                    # keep what is known
                self.read_at = time.monotonic()
            return self.rows

    def state(self, dep: str) -> str:
        return (self.read().get(dep) or {}).get("state") or "closed"


_here = threading.local()       # the store this thread works with, and the test calls it is making
_last: _Book | None = None


def use(store, cfg=None) -> None:
    """Say which store this thread's breakers live in. The job and the pipeline call it; nobody else needs to."""
    global _last
    _last = _here.book = _of(store)
    if cfg is not None:
        b = _here.book
        b.failures = int(cfg.setting("breaker.failures"))
        b.open_seconds, b.max_open_seconds = float(cfg.setting("breaker.open_seconds")), float(cfg.setting("breaker.max_open_seconds"))


def _of(store) -> _Book:
    if "_breakers" not in store.__dict__:
        store.__dict__["_breakers"] = _Book(store)
    return store.__dict__["_breakers"]


def _book() -> _Book | None:
    return getattr(_here, "book", None) or _last


def _probes() -> dict:
    if not hasattr(_here, "probes"):
        _here.probes = {}
    return _here.probes


def allow(dependency: str) -> bool:
    """May this dependency be called now? While it is out, True means "you are the test call": say how it went."""
    book = _book()
    if book is None or book.state(dependency) == "closed" or (id(book), dependency) in _probes():
        return True
    row = book.rows[dependency]
    if row["open_until"] and row["open_until"] > util.iso():
        return False
    token = util.new_id("probe")
    try:        # of all the workers that see the pause end, one gets to try
        won = book.store.claim("breakers", {"dependency": dependency, "state": ("in", ["open", "half_open"]), "open_until": ("<=", util.iso())},
                               {"state": "half_open", "open_until": util.iso(util.now() + timedelta(minutes=PROBE_MINUTES))} | {"reason": token}, "reason")
    except TRANSIENT:
        return False
    book.read(fresh=True)
    if won:
        _probes()[(id(book), dependency)] = token
    return won or book.state(dependency) == "closed"


def record(dependency: str, ok: bool) -> None:
    """Tell the breaker how a call went. `ok` means it answered, whatever the answer was."""
    book = _book()
    seen = _counts()
    seen[dependency] = seen.get(dependency, 0) + 1
    if book is None:
        return
    probing = _probes().pop((id(book), dependency), None)
    try:
        if ok:
            book.unwritten.pop(dependency, None)
            if probing:
                _close(book, dependency, probing)
            elif book.state(dependency) == "closed" and (book.rows.get(dependency) or {}).get("failures"):
                _forgive(book, dependency)
        elif probing:
            _reopen(book, dependency, probing)
        elif book.state(dependency) == "closed":
            _count(book, dependency)
    except TRANSIENT + (WriteConflict,):
        pass        # the store is away too, or busy: the next call finds out again


def _counts() -> dict:
    if not hasattr(_here, "counts"):
        _here.counts = {}
    return _here.counts


def recorded(dependency: str) -> int:
    """How often this thread has reported on a dependency, so that an outer layer does not count one call twice."""
    return _counts().get(dependency, 0)


def _until(book, failures: int) -> str:
    seconds = min(book.max_open_seconds, book.open_seconds * 2 ** min(20, max(0, failures - book.failures)))
    return util.iso(util.now() + timedelta(seconds=seconds))


def _count(book, dep: str) -> None:
    """One more failure in a row, whichever process saw the others. The one that fills the count opens the breaker."""
    store = book.store
    with book.lock:
        new = book.unwritten.pop(dep, 0) + 1
    try:
        for _ in range(8):
            row = store.get("breakers", dep)
            if row is None:
                store.insert_absent("breakers", [{"dependency": dep, "state": "closed", "failures": 0}])
                continue
            if row["state"] != "closed":        # another worker has opened it meanwhile
                break
            n, told = (row["failures"] or 0) + new, str(row["reason"] or "").split()
            since = told[1] if row["failures"] and len(told) == 3 and told[0] == "failing" else util.iso()
            if n >= book.failures or (n >= STEADY and since <= util.ago(minutes=STEADY_MINUTES)):
                _open(book, dep, n, row)
                break
            if store.claim("breakers", {"dependency": dep, "state": "closed", "failures": row["failures"]}, {"failures": n, "reason": f"failing {since} {util.new_id('f')}"}, "reason"):
                break
        else:
            return
        new = 0
    finally:            # what could not be written is not forgotten
        if new:
            with book.lock:
                book.unwritten[dep] = book.unwritten.get(dep, 0) + new
    book.read(fresh=True)


def _forgive(book, dep: str) -> None:
    """It answered: the failures before were not in a row."""
    book.store.update("breakers", {"dependency": dep, "state": "closed", "failures": (">", 0)}, {"failures": 0, "reason": None})
    book.read(fresh=True)


def _open(book, dep: str, failures: int, before: dict) -> None:
    """One step: of several workers that notice at once, the one that moves the row says so. The rest do nothing."""
    from core import intents
    same = before["changed_at"] and before["changed_at"] > util.ago(minutes=SAME_OUTAGE_MINUTES)
    intents.run(book.store, "breaker.open", dep, "open", [
        {"do": "move", "table": "breakers", "where": {"dependency": dep, "state": "closed", "failures": before["failures"]}, "stamp": "changed_at",
         "values": {"state": "open", "failures": max(failures, book.failures), "open_until": _until(book, failures), "changed_at": util.iso(), "reason": util.new_id("open")}},
        intents.log("breaker", "breaker.opened", dep, {"failures": failures, "same_outage": bool(same)})] + ([] if same else [
            intents.alert("dependency_down", f"No answer from {DEPENDENCIES.get(dep, dep.replace('_', ' '))}. Work that needs it waits and goes on by itself "
                                             "when it answers again. No case is set aside and no attempt is used.", dep)]))


def _reopen(book, dep: str, token: str) -> None:
    failures = int((book.rows.get(dep) or {}).get("failures") or book.failures) + 1
    book.store.update("breakers", {"dependency": dep, "reason": token}, {"state": "open", "failures": failures, "open_until": _until(book, failures)})
    book.read(fresh=True)


def _close(book, dep: str, token: str) -> None:
    from core import queue
    from core.log import activity
    since = (book.rows.get(dep) or {}).get("changed_at")
    won = book.store.claim("breakers", {"dependency": dep, "reason": token, "state": "half_open"},
                           {"state": "closed", "failures": 0, "open_until": None, "changed_at": util.iso(), "reason": util.new_id("closed")}, "reason")
    book.read(fresh=True)
    if won:
        minutes = round((util.now() - util.parse_ts(since)).total_seconds() / 60, 1) if since else None
        activity(book.store, "breaker", "breaker.closed", dep, {"minutes": minutes, "released": queue.release(book.store, dep)})


def status(store) -> dict:
    """Dependencies that are not closed, each with its state. Empty: none."""
    now = util.iso()
    return {d: {"state": r["state"], "since": r["changed_at"], "failures": r["failures"], "next_try": r["open_until"], "due": (r["open_until"] or "") <= now}
            for d, r in sorted(_of(store).read().items()) if r["state"] != "closed"}


def reset(store, by: str) -> int:
    """Close every breaker, for example after a restore: what was down then says nothing about now."""
    n = store.count("breakers", {"state": ("!=", "closed")})
    store.update("breakers", {"state": "closed", "failures": (">", 0)}, {"failures": 0, "reason": None})
    if n:
        store.update("breakers", {"state": ("!=", "closed")}, {"state": "closed", "failures": 0, "open_until": None, "changed_at": util.iso(), "reason": f"reset {by}"[:60]})
    _of(store).read(fresh=True)
    return n


def forget() -> None:
    """Let go of the store this thread was working with. The next `use` starts afresh."""
    global _last
    _last = None
    for name in ("book", "probes", "counts"):
        _here.__dict__.pop(name, None)
