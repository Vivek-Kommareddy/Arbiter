"""The work queue: how hundreds of cases an hour are worked without stepping on each other.

Every case has exactly one row in `work`, keyed by the case. Holding that row
is holding the case, so two workers, in one job or in three, can never work the
same case at the same time.

* **Arm.** `fill` adds a row for a new case (insert-if-absent, so two fillers
  cannot add two) and re-arms the row of a case that has changed since it was
  last worked. A case waiting for a person has not changed and is not polled.
* **Claim.** A worker moves a queued row to leased with its own token, then
  reads it back. Only the worker whose token is on the row has it. A write
  conflict means another worker won. The most important case goes first, and an
  hour of waiting counts as much as twice the priority, so none waits for ever.
* **Lease.** A lease lasts a fixed time and is renewed between steps. A worker
  that finds its lease gone stops at once. A worker that dies leaves an expired
  lease; the reaper returns the row to the queue, and counts the attempt.
* **Retry.** An attempt that failed on the case waits (30 s, 1 min, 2 min, ...
  doubling) and is tried again. After `queue.max_attempts`, whether it failed or
  its worker died, the case is set aside, raises an alert, and waits for a person.
* **Kinds.** Most rows are cases (`advance`). `sentinel_check` is one benchmark question to ask again because
  something it depends on changed. Nobody waits for one, so a worker takes it only when no case is due. While reruns are off
  or spent for the day, or no checker may run, all of these wait by name.
* **Outage.** An attempt that failed because something did not answer says
  nothing about the case. It goes back with its attempts untouched and waits for
  that dependency (`waiting_on`, core/breaker.py) or, if the dependency still
  answers others, for a growing pause. When the store itself is away the worker
  waits for it, then hands back what it held.

Every attempt is recorded in `work_runs`. Every step of the lifecycle can be
run twice safely, so a retry after a half-finished attempt does no harm.
"""
from __future__ import annotations

import math
import random
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

from core import benchmark, breaker, controls, intents, obs, util
from core.config import effective
from core.log import activity
from core.platform import TRANSIENT, Unavailable
from core.store import StoreUnavailable, WriteConflict

OPEN = ("queued", "leased")
HANDLES = ("advance", "sentinel_check")     # the kinds of work a worker knows how to do (core/pipeline.py), cases first. `ready` sorts by the word itself
CHECKER = "checker"         # what checks wait for by name when no checker may run at all. A checker that does not answer is the dependency "verifier"
CHECKER_MINUTES = 60        # how long before one check tries again whether a checker may run now
ASIDE = {"advance": "A case failed {n} times and was set aside. It needs a person (System health, Set aside).",
         "sentinel_check": "A check of a benchmark question failed {n} times and was set aside: what changed was not checked (System health, Set aside)."}
RETRY_AFTER = {"sentinel_check": 3600}      # seconds before the first retry where it is not `queue.backoff_seconds`: a checker that failed needs more than a minute
PATIENCE = 120              # seconds a worker without a time budget waits for the store to come back
LONGEST_PAUSE = 900         # seconds between tries of a case whose dependency answers others but not it
_pause = time.sleep


from core.platform import LostLease  # noqa: E402,F401  (defined there so agents can name it; callers use queue.LostLease)


class NotNow(Unavailable):
    """This kind of work may not run at present: a switch, a budget or quiet hours, not an outage. All of it waits by name."""
    not_called = True

    def __init__(self, reason: str):
        super().__init__(f"waiting for {reason}")
        self.dependency = reason


def _cfg(cfg, name, default):
    return cfg.get(f"queue.{name}", default)


def _pause_after(cfg, kind: str, attempts: int) -> int:
    """Seconds until a failed attempt is tried again; doubles each time."""
    return int(RETRY_AFTER.get(kind) or (_cfg(cfg, "backoff_seconds", 30) if cfg is not None else 30)) * 2 ** (attempts - 1)


def work_id(kind: str, subject: str) -> str:
    return f"{kind}:{subject}"


def _row(kind, subject, priority):
    return {"work_id": work_id(kind, subject), "kind": kind, "subject": subject, "state": "queued", "priority": float(priority or 0), "attempts": 0,
            "lease_owner": None, "lease_until": None, "not_before": None, "error": None, "seen": None, "result": None,
            "duration_ms": None, "statements": None, "waiting_on": None, "error_ref": None, "created_at": util.iso(), "updated_at": util.iso()}


def _again(priority) -> dict:
    """What a row that is queued anew looks like. Its waiting starts now."""
    now = util.iso()
    return {"state": "queued", "attempts": 0, "not_before": None, "waiting_on": None, "error": None, "error_ref": None, "result": None,
            "priority": float(priority or 0), "created_at": now, "updated_at": now}


def enqueue(store, kind: str, subject: str, priority: float = 1.0) -> str | None:
    """Queue one piece of work. One row per subject: asking twice is the same as asking once."""
    wid = work_id(kind, subject)
    have = store.get("work", wid)
    if have is None:
        store.insert_absent("work", [_row(kind, subject, priority)])
        return wid
    if have["state"] in ("done", "dead"):
        _quietly(store.update, "work", {"work_id": wid, "state": have["state"]}, _again(priority))
        return wid
    return None


def _quietly(call, *args) -> bool:
    """A write that loses to another writer is not an error here: the other writer did the same thing."""
    try:
        call(*args)
        return True
    except WriteConflict:
        return False


def fill(store, steps) -> int:
    """Queue every case that can move and has changed since it was last worked."""
    cases = store.select("cases", {"state": ("in", list(steps))}, columns=["case_id", "state", "priority", "updated_at"])
    if not cases:
        return 0
    have = {w["subject"]: w for w in store.select("work", {"kind": "advance", "subject": ("in", [c["case_id"] for c in cases])},
                                                  columns=["work_id", "subject", "state", "seen"])}
    new, n = [], 0
    for c in cases:
        w, version = have.get(c["case_id"]), f"{c['state']}@{c['updated_at']}"
        if w is None:
            new.append(_row("advance", c["case_id"], c["priority"]))
        elif w["state"] in ("done", "dead") and w["seen"] != version:
            # The case changed after it was parked or set aside (a person acted, a fix shipped): work it again.
            n += _quietly(store.update, "work", {"work_id": w["work_id"], "state": w["state"]},
                          _again(c["priority"]))
    if not _quietly(store.insert_absent, "work", new):
        return n                # another job was filling at the same moment and will have added them
    return n + len(new)


def _set_aside(store, w: dict, values: dict, attempts: int, why: str, first: list | None = None) -> bool:
    """Take a row out of the queue and tell a person, as one step: a case is never set aside in silence. False when the
    lease was not ours to end any more."""
    return not intents.run(store, "work.set_aside", w["subject"], "dead", [
        {"do": "move", "table": "work", "where": {"work_id": w["work_id"], "state": "leased", "lease_owner": w["lease_owner"]}, "values": values}] + (first or []) + [
        intents.log("queue", "work.dead", w["subject"], {"attempts": attempts, "error": why}),
        intents.alert("work_dead", ASIDE.get(w["kind"], ASIDE["advance"]).format(n=attempts), w["subject"])]).void


def reap(store, cfg=None) -> int:
    """Return work whose worker stopped answering to the queue. A case that keeps killing its worker is set aside."""
    n, most, now = 0, int(_cfg(cfg, "max_attempts", 4)) if cfg is not None else 4, util.iso()
    for w in store.select("work", {"state": "leased", "lease_until": ("<", now)}):
        attempts = w["attempts"] or 1
        dead = attempts >= most
        case = store.get("cases", w["subject"]) if w["kind"] == "advance" else None
        values = {"state": "dead" if dead else "queued", "lease_owner": None, "lease_until": None, "error": "lease expired", "updated_at": util.iso(),
                  "not_before": None if dead else util.iso(util.now() + timedelta(seconds=_pause_after(cfg, w["kind"], attempts)))}
        if dead and case:
            values["seen"] = f"{case['state']}@{case['updated_at']}"
        expired = ("queue", "work.lease_expired", w["subject"], {"worker": w["lease_owner"], "attempts": attempts})
        if dead:
            try:
                n += _set_aside(store, w, values, attempts, "lease expired", [intents.log(*expired)])
            except WriteConflict:           # written down, so the next run finishes it
                pass
            continue
        # Only the lease that was read is taken away: a row claimed again in the meantime is left alone.
        if not _quietly(store.update, "work", {"work_id": w["work_id"], "state": "leased", "lease_owner": w["lease_owner"]}, values):
            continue
        after = store.get("work", w["work_id"])
        if after["state"] != values["state"] or after["lease_owner"]:
            continue
        activity(store, *expired)
        n += 1
    return n


def _rank(w: dict) -> float:
    """Higher goes first among rows of one kind. One hour of waiting counts as much as twice the priority: the order between two rows never
    changes while they wait, and a row that arrives later overtakes an old one only if it is that much more important."""
    since = util.parse_ts(w["created_at"]).timestamp() / 3600 if w["created_at"] else 0.0
    return math.log2(max(w["priority"] or 0, 0.01)) - since


def ready(store, limit: int) -> list[dict]:
    """Queued rows that may run now, in the order they should: cases, then checks. Rows waiting out a retry or an outage
    are not in the way, except that one row goes ahead as the test when a dependency's pause is over.

    Of a long queue only the most important and the oldest rows are read. A row between them can be passed over by at
    most log2(highest / lowest priority) hours, because the oldest are always looked at."""
    where = {"state": "queued", "waiting_on": None, "not_before": ("due", util.iso())}
    rows = store.select("work", where, order="kind asc, priority desc, created_at asc", limit=limit)
    if len(rows) == limit:          # there are more: the oldest may matter more than what is at the top
        rows += store.select("work", where, order="kind asc, created_at asc", limit=limit)
    for dep, b in breaker.status(store).items():
        if b["due"]:
            rows += store.select("work", {"state": "queued", "waiting_on": dep}, order="kind asc, priority desc, created_at asc", limit=1)
    rows = sorted({w["work_id"]: w for w in rows}.values(), key=lambda w: (w["kind"], -_rank(w), w["work_id"]))
    return rows[:limit]


def release(store, dependency: str) -> int:
    """A dependency answers again: what waited for it may run."""
    where = {"state": "queued", "waiting_on": dependency}
    n = store.count("work", where)
    if n:
        _quietly(store.update, "work", where, {"waiting_on": None, "not_before": None, "updated_at": util.iso()})
    return n


def out(store, cfg=None) -> set[str]:
    """What rows may be waiting for by name and cannot have yet: a dependency whose breaker is not closed, reruns while
    they are not allowed, and a checker while none is switched on or one said within the hour that it may not run."""
    away = set(breaker.status(store))
    if cfg is not None:
        cfg = effective(cfg, store)
        away |= ({"reruns"} if controls.reruns_allowed(store, cfg) else set()) | ({CHECKER} if not benchmark.can_check(cfg) else set())
    if CHECKER not in away and store.count("work", {"state": "queued", "waiting_on": CHECKER, "updated_at": (">", util.ago(minutes=CHECKER_MINUTES))}):
        away.add(CHECKER)
    return away


def release_ready(store, cfg=None) -> int:
    """Let go of rows still waiting for something that is no longer out: the worker that noticed it was cut short, or an
    admin switched reruns on."""
    if not store.count("work", {"state": "queued", "waiting_on": ("!=", None)}):
        return 0
    away = out(store, cfg)
    deps = {w["waiting_on"] for w in store.select("work", {"state": "queued", "waiting_on": ("!=", None)}, columns=["waiting_on"])}
    return sum(release(store, d) for d in sorted(deps) if d not in away)


def claim(store, cfg, worker: str, want: int = 1) -> list[dict]:
    """Lease up to `want` rows, most important first. Safe with any number of workers, in any number of jobs."""
    got = []
    for _ in range(3):                       # losing every race is not the same as an empty queue: look again
        rows = ready(store, want * 4 + 8)
        if not rows:
            break
        alike = sum(w["kind"] == rows[0]["kind"] for w in rows)
        shift = sum(worker.encode()) % min(alike, 4)           # workers start at different rows, so they collide less, and none starts at a check while a case is due
        for w in rows[shift:] + rows[:shift]:
            if len(got) >= want:
                break
            token = f"{worker}:{util.new_id('l')}"
            until = util.iso(util.now() + timedelta(seconds=int(_cfg(cfg, "lease_seconds", 1800))))
            held = {"state": "leased", "lease_owner": token, "lease_until": until, "attempts": (w["attempts"] or 0) + 1, "waiting_on": None, "updated_at": util.iso()}
            try:
                if not _quietly(store.update, "work", {"work_id": w["work_id"], "state": "queued"}, held):
                    continue
                mine = store.get("work", w["work_id"])
            except StoreUnavailable as exc:     # the row may be leased to this worker without its knowing: hand it back later
                exc.claimed = got + [w | held]
                raise
            if mine and mine["lease_owner"] == token:      # another worker may have won the same row
                got.append(mine)
        if got:
            break
    return got


def claim_one(store, cfg, worker: str, wid: str) -> dict | None:
    """Lease one named row if it is free. Used when a person's decision should be carried on at once."""
    token = f"{worker}:{util.new_id('l')}"
    until = util.iso(util.now() + timedelta(seconds=int(_cfg(cfg, "lease_seconds", 1800))))
    if not _quietly(store.update, "work", {"work_id": wid, "state": "queued"}, {"state": "leased", "lease_owner": token, "lease_until": until, "attempts": 1, "waiting_on": None, "updated_at": util.iso()}):
        return None
    mine = store.get("work", wid)
    return mine if mine and mine["lease_owner"] == token else None


def renew(store, cfg, item: dict) -> None:
    """Called between steps. Extends the lease, or raises if the case is no longer this worker's."""
    mine = {"work_id": item["work_id"], "lease_owner": item["lease_owner"], "state": "leased"}
    try:
        n = store.update("work", mine, {"lease_until": util.iso(util.now() + timedelta(seconds=int(_cfg(cfg, "lease_seconds", 1800))))})
    except WriteConflict:
        n = None
    if n == 0 or (n is None and not store.count("work", mine)):         # None: the backend does not say how many rows it changed
        raise LostLease(item["work_id"])


def heartbeat(store, cfg, item: dict):
    """A function to call before every step and every platform call. It proves, at most once every twelfth of the
    lease, that the case is still this worker's, and raises LostLease if it is not. A single platform call is
    capped well under the lease (core/databricks_platform.py), so no write can follow a lost lease."""
    lease = int(_cfg(cfg, "lease_seconds", 1800))
    last = [time.time()]

    def beat(force: bool = False):
        if force or time.time() - last[0] >= lease / 12:
            renew(store, cfg, item)
            last[0] = time.time()
    return beat


def _run_row(store, item, result, started, statements, ref=None) -> None:
    store.insert("work_runs", {"run_id": util.new_id("run"), "work_id": item["work_id"], "subject": item["subject"], "worker": (item["lease_owner"] or "").split(":")[0],
                               "result": result, "attempt": item["attempts"] or 1, "duration_ms": int((time.time() - started) * 1000),
                               "statements": statements, "finished_at": util.iso(), "trace_id": item.get("trace_id"), "error_ref": ref})


def complete(store, item: dict, result: str, seen: str | None, started: float, statements: int) -> bool:
    """Record a finished attempt. False when the lease was lost: another worker holds the case, nothing was recorded."""
    values = {"state": "done", "result": result, "seen": seen, "error": None, "error_ref": None, "lease_owner": None, "lease_until": None, "attempts": 0,
              "duration_ms": int((time.time() - started) * 1000), "statements": statements, "updated_at": util.iso()}
    for attempt in (1, 2, 3):
        try:
            store.update("work", {"work_id": item["work_id"], "lease_owner": item["lease_owner"]}, values)
            break
        except WriteConflict:
            if attempt == 3:
                raise
            time.sleep(0.2 * attempt)
    after = store.get("work", item["work_id"])
    if not after or after["state"] != "done" or after["lease_owner"]:
        return False
    _run_row(store, item, result, started, statements)
    # Something may have changed the case while this worker was finishing (a review, a fix that was sent). Whoever
    # did so could not queue it, because the row was still leased. Look once more now that it is free.
    now = _version(store, item)
    if seen is not None and now is not None and now != seen:
        enqueue(store, item["kind"], item["subject"])
    return True


def fail(store, cfg, item: dict, error: str, started: float, seen: str | None = None, ref: str | None = None) -> str:
    """Record a failed attempt. Returns `queued` (will be retried), `dead` (set aside) or `lost` (not ours any more)."""
    now = store.get("work", item["work_id"])
    if not now or now["lease_owner"] != item["lease_owner"]:
        return "lost"
    attempts, most = item["attempts"] or 1, int(_cfg(cfg, "max_attempts", 4))
    dead = attempts >= most
    wait = _pause_after(cfg, item["kind"], attempts)
    values = {"state": "dead" if dead else "queued", "error": error[:120], "error_ref": ref, "lease_owner": None, "lease_until": None, "seen": seen if dead else None,
              "not_before": None if dead else util.iso(util.now() + timedelta(seconds=wait)), "duration_ms": int((time.time() - started) * 1000), "updated_at": util.iso()}
    if not dead:
        store.update("work", {"work_id": item["work_id"], "lease_owner": item["lease_owner"]}, values)
    elif not _set_aside(store, item, values, attempts, error[:120]):
        return "lost"
    _run_row(store, item, "failed", started, 0, ref)
    if not dead:
        activity(store, "queue", "work.retry", item["subject"], {"attempts": attempts, "error": error[:120], "error_ref": ref, "retry_in_seconds": wait})
    return "dead" if dead else "queued"


def postpone(store, cfg, item: dict, exc: Exception, started: float) -> str:
    """Hand a case back because something did not answer. The attempt does not count against the case.

    While the dependency's breaker is open the case waits for it by name. Otherwise only this case is affected, and
    it waits a pause that grows with every such attempt in a row. Returns `postponed`, or `lost` (not ours any more)."""
    dep = getattr(exc, "dependency", None)
    ref = None if getattr(exc, "not_called", False) else obs.failure(exc)
    told = str(item.get("result") or "").split()
    times = (int(told[1]) if len(told) == 2 and told[0] == "postponed" and told[1].isdigit() else 0) + 1
    closed = isinstance(exc, NotNow)
    out = closed or dep in breaker.status(store)
    wait = min(LONGEST_PAUSE, int(_cfg(cfg, "backoff_seconds", 30)) * 2 ** min(times - 1, 10))
    mine = {"work_id": item["work_id"], "lease_owner": item["lease_owner"]}
    if store.update("work", mine, {"state": "queued", "attempts": max(0, (item["attempts"] or 1) - 1), "lease_owner": None, "lease_until": None, "result": f"postponed {times}",
                                   "error": type(exc).__name__[:120], "error_ref": ref, "waiting_on": dep if out else None,
                                   "not_before": None if out else util.iso(util.now() + timedelta(seconds=wait)), "updated_at": util.iso()}) == 0:
        return "lost"
    if closed:      # none of its kind may run: without this every row would be taken up in turn to learn the same
        _quietly(store.update, "work", {"kind": item["kind"], "state": "queued", "waiting_on": None}, {"waiting_on": dep, "not_before": None, "updated_at": util.iso()})
    _run_row(store, item, "postponed", started, 0, ref)
    return "postponed"


def retry(store, work_id: str, by: str) -> None:
    """A person puts a set-aside item back in the queue."""
    w = store.get("work", work_id)
    if not w or w["state"] != "dead":
        raise ValueError("this item is not set aside")
    store.update("work", {"work_id": work_id, "state": "dead"}, _again(w["priority"]))
    activity(store, by, "work.requeued", w["subject"], {})


def work(store, cfg, platform, handler, worker: str = "worker-1", limit: int = 200, seconds: float | None = None) -> dict:
    """One worker: claim, handle, record, repeat, until nothing is ready or its budget is spent.

    `seconds` limits when a new case may be started; the case in hand is always finished. While the store does not
    answer the worker waits within that budget (or `PATIENCE`), then ends its run with `store_away`."""
    out: dict[str, int] = {}
    started_all, done, away, tries = time.time(), 0, 0.0, 0
    back: list[tuple[dict, Exception]] = []         # cases this worker still has to hand back, because the store was away

    def count(name):
        out[name] = out.get(name, 0) + 1

    while done < limit and (seconds is None or time.time() - started_all < seconds):
        try:
            while back:
                postpone(store, cfg, *back[0], started_all)
                back.pop(0)
            if controls.stopped(store):
                break
            items = claim(store, cfg, worker, 1)
            away, tries = 0.0, 0
        except WriteConflict:
            items = []
        except StoreUnavailable as exc:
            back += [(w, exc) for w in getattr(exc, "claimed", [])]
            wait = min(30.0, 2.0 ** tries) * (1 + random.random() / 2)
            if away + wait > (seconds - (time.time() - started_all) if seconds is not None else PATIENCE):
                obs.failure(exc)
                count("store_away")
                break
            _pause(wait)
            away, tries = away + wait, tries + 1
            continue
        if not items:
            break
        item, started, before = items[0], time.time(), store.my_statements()
        try:
            with obs.attempt(store, item):
                result, seen = handler(item)
            if complete(store, item, result, seen, started, store.my_statements() - before):
                count(result)
            else:
                count("lost_lease")
        except LostLease:
            count("lost_lease")
        except TRANSIENT as exc:        # something did not answer: the case is not to blame
            try:
                count(postpone(store, cfg, item, exc, started))
            except Exception:
                back.append((item, exc))
                count("postponed")
        except Exception as exc:        # one bad case must not stop the line
            # Only the kind of error is kept with the case. The reference leads to the frames in the job log.
            ref = obs.failure(exc)
            try:
                became = fail(store, cfg, item, type(exc).__name__, started, _version(store, item), ref)
                count(f"failed_{became}")
                if became == "dead" and item["kind"] != "advance":
                    count("checks_set_aside")
            except TRANSIENT as gone:
                back.append((item, gone))
                count("failed_unrecorded")
            except Exception:           # the failure could not be recorded: the lease will expire and the reaper counts it
                count("failed_unrecorded")
        done += 1
    for held in back:                   # the budget ended first: one last try, then the lease has to run out
        try:
            postpone(store, cfg, *held, started_all)
        except Exception as exc:
            obs.failure(exc)
            count("left_leased")
    return out


def _version(store, item) -> str | None:
    case = store.get("cases", item["subject"]) if item["kind"] == "advance" else None
    return f"{case['state']}@{case['updated_at']}" if case else None


def drain(store, cfg, platform, handler, workers: int = 1, limit: int = 200, seconds: float | None = None) -> dict:
    """Run several workers side by side and add up what they did."""
    try:
        before = set_aside(store)
        reap(store, cfg)
    except StoreUnavailable:            # the workers wait for the store themselves; expired leases keep until the next run
        before = None
    total: dict[str, int] = {}
    if workers <= 1:
        total = work(store, cfg, platform, handler, "worker-1", limit, seconds)
        return total | _set_aside_since(store, before, total)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for part in pool.map(lambda i: work(store, cfg, platform, handler, f"worker-{i + 1}", max(1, limit // workers), seconds), range(workers)):
            for k, v in part.items():
                total[k] = total.get(k, 0) + v
    return total | _set_aside_since(store, before, total)


def set_aside(store) -> dict[str, int]:
    """How much of each kind of work was set aside and waits for a person."""
    return {g["kind"]: g["n"] for g in store.group("work", ["kind"], where={"state": "dead"})}


def _set_aside_since(store, before: dict | None, total: dict) -> dict:
    """What the reaper set aside in this run (its worker died), so the job that ran it can say so. `checks_set_aside` is how
    many of all that this run set aside were checks and not cases."""
    if before is None or total.get("store_away"):
        return {}
    now, checks = set_aside(store), total.get("checks_set_aside", 0)
    more = {k: n - before.get(k, 0) - (total.get("failed_dead", 0) - checks if k == "advance" else checks) for k, n in now.items()}
    by_reaper, of_checks = sum(n for n in more.values() if n > 0), sum(n for k, n in more.items() if n > 0 and k != "advance")
    return {**({"set_aside_by_reaper": by_reaper} if by_reaper else {}), **({"checks_set_aside": checks + of_checks} if of_checks else {})}


def depth(store) -> dict:
    return {state: store.count("work", {"state": state}) for state in ("queued", "leased", "done", "dead")}
