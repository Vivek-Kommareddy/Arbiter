"""The work queue: how hundreds of cases an hour are worked without stepping on each other.

Every case has exactly one row in `work`, keyed by the case. Holding that row
is holding the case, so two workers, in one job or in three, can never work the
same case at the same time.

* **Arm.** `fill` adds a row for a new case (insert-if-absent, so two fillers
  cannot add two) and re-arms the row of a case that has changed since it was
  last worked. A case waiting for a person has not changed and is not polled.
* **Claim.** A worker moves a queued row to leased with its own token, then
  reads it back. Only the worker whose token is on the row has it. A write
  conflict means another worker won.
* **Lease.** A lease lasts a fixed time and is renewed between steps. A worker
  that finds its lease gone stops at once. A worker that dies leaves an expired
  lease; the reaper returns the row to the queue, and counts the attempt.
* **Retry.** A failed attempt waits (30 s, 1 min, 2 min, ... doubling) and is
  tried again. After `queue.max_attempts`, whether it failed or its worker died,
  the case is set aside, raises an alert, and waits for a person.

Every attempt is recorded in `work_runs`. Every step of the lifecycle can be
run twice safely, so a retry after a half-finished attempt does no harm.
"""
from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

from core import approvals, controls, util
from core.log import activity
from core.store import WriteConflict

OPEN = ("queued", "leased")


from core.platform import LostLease  # noqa: E402,F401  (defined there so agents can name it; callers use queue.LostLease)


def _cfg(cfg, name, default):
    return cfg.get(f"queue.{name}", default)


def work_id(kind: str, subject: str) -> str:
    return f"{kind}:{subject}"


def _row(kind, subject, priority):
    return {"work_id": work_id(kind, subject), "kind": kind, "subject": subject, "state": "queued", "priority": float(priority or 0), "attempts": 0,
            "lease_owner": None, "lease_until": None, "not_before": None, "error": None, "seen": None, "result": None,
            "duration_ms": None, "statements": None, "created_at": util.iso(), "updated_at": util.iso()}


def enqueue(store, kind: str, subject: str, priority: float = 1.0) -> str | None:
    """Queue one piece of work. One row per subject: asking twice is the same as asking once."""
    wid = work_id(kind, subject)
    have = store.get("work", wid)
    if have is None:
        store.insert_absent("work", [_row(kind, subject, priority)])
        return wid
    if have["state"] in ("done", "dead"):
        _quietly(store.update, "work", {"work_id": wid, "state": have["state"]}, {"state": "queued", "attempts": 0, "not_before": None, "priority": float(priority or 0), "updated_at": util.iso()})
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
                          {"state": "queued", "attempts": 0, "not_before": None, "error": None, "priority": float(c["priority"] or 0), "updated_at": util.iso()})
    if not _quietly(store.insert_absent, "work", new):
        return n                # another job was filling at the same moment and will have added them
    return n + len(new)


def _set_aside(store, w: dict, attempts: int, why: str) -> None:
    activity(store, "queue", "work.dead", w["subject"], {"attempts": attempts, "error": why})
    approvals.alert(store, "work_dead", f"A case failed {attempts} times and was set aside. It needs a person (System health, Set aside).", w["subject"])


def reap(store, cfg=None) -> int:
    """Return work whose worker stopped answering to the queue. A case that keeps killing its worker is set aside."""
    n, most, now = 0, int(_cfg(cfg, "max_attempts", 4)) if cfg is not None else 4, util.iso()
    wait = int(_cfg(cfg, "backoff_seconds", 30)) if cfg is not None else 30
    for w in store.select("work", {"state": "leased", "lease_until": ("<", now)}):
        attempts = w["attempts"] or 1
        dead = attempts >= most
        case = store.get("cases", w["subject"]) if w["kind"] == "advance" else None
        values = {"state": "dead" if dead else "queued", "lease_owner": None, "lease_until": None, "error": "lease expired", "updated_at": util.iso(),
                  "not_before": None if dead else util.iso(util.now() + timedelta(seconds=wait * (2 ** (attempts - 1))))}
        if dead and case:
            values["seen"] = f"{case['state']}@{case['updated_at']}"
        # Only the lease that was read is taken away: a row claimed again in the meantime is left alone.
        if not _quietly(store.update, "work", {"work_id": w["work_id"], "state": "leased", "lease_owner": w["lease_owner"]}, values):
            continue
        after = store.get("work", w["work_id"])
        if after["state"] != values["state"] or after["lease_owner"]:
            continue
        activity(store, "queue", "work.lease_expired", w["subject"], {"worker": w["lease_owner"], "attempts": attempts})
        if dead:
            _set_aside(store, w, attempts, "lease expired")
        n += 1
    return n


def ready(store, limit: int) -> list[dict]:
    """Queued rows that may run now, most important first. Rows waiting out a retry are not in the way."""
    now = util.iso()
    rows = store.select("work", {"state": "queued", "not_before": None}, order="priority desc, created_at asc", limit=limit)
    rows += store.select("work", {"state": "queued", "not_before": ("<=", now)}, order="priority desc, created_at asc", limit=limit)
    rows.sort(key=lambda w: (-(w["priority"] or 0), w["created_at"] or ""))
    return rows[:limit]


def claim(store, cfg, worker: str, want: int = 1) -> list[dict]:
    """Lease up to `want` rows, most important first. Safe with any number of workers, in any number of jobs."""
    got = []
    for _ in range(3):                       # losing every race is not the same as an empty queue: look again
        rows = ready(store, want * 4 + 8)
        if not rows:
            break
        shift = sum(worker.encode()) % min(len(rows), 4)       # workers start at different rows, so they collide less
        for w in rows[shift:] + rows[:shift]:
            if len(got) >= want:
                break
            token = f"{worker}:{util.new_id('l')}"
            until = util.iso(util.now() + timedelta(seconds=int(_cfg(cfg, "lease_seconds", 1800))))
            if not _quietly(store.update, "work", {"work_id": w["work_id"], "state": "queued"},
                            {"state": "leased", "lease_owner": token, "lease_until": until, "attempts": (w["attempts"] or 0) + 1, "updated_at": util.iso()}):
                continue
            mine = store.get("work", w["work_id"])
            if mine and mine["lease_owner"] == token:      # another worker may have won the same row
                got.append(mine)
        if got:
            break
    return got


def claim_one(store, cfg, worker: str, wid: str) -> dict | None:
    """Lease one named row if it is free. Used when a person's decision should be carried on at once."""
    token = f"{worker}:{util.new_id('l')}"
    until = util.iso(util.now() + timedelta(seconds=int(_cfg(cfg, "lease_seconds", 1800))))
    if not _quietly(store.update, "work", {"work_id": wid, "state": "queued"}, {"state": "leased", "lease_owner": token, "lease_until": until, "attempts": 1, "updated_at": util.iso()}):
        return None
    mine = store.get("work", wid)
    return mine if mine and mine["lease_owner"] == token else None


def renew(store, cfg, item: dict) -> None:
    """Called between steps. Extends the lease, or raises if the case is no longer this worker's."""
    now = store.get("work", item["work_id"])
    if not now or now["lease_owner"] != item["lease_owner"] or now["state"] != "leased":
        raise LostLease(item["work_id"])
    until = util.iso(util.now() + timedelta(seconds=int(_cfg(cfg, "lease_seconds", 1800))))
    _quietly(store.update, "work", {"work_id": item["work_id"], "lease_owner": item["lease_owner"]}, {"lease_until": until})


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


def _run_row(store, item, result, started, statements) -> None:
    store.insert("work_runs", {"run_id": util.new_id("run"), "work_id": item["work_id"], "subject": item["subject"], "worker": (item["lease_owner"] or "").split(":")[0],
                               "result": result, "attempt": item["attempts"] or 1, "duration_ms": int((time.time() - started) * 1000),
                               "statements": statements, "finished_at": util.iso()})


def complete(store, item: dict, result: str, seen: str | None, started: float, statements: int) -> bool:
    """Record a finished attempt. False when the lease was lost: another worker holds the case, nothing was recorded."""
    values = {"state": "done", "result": result, "seen": seen, "error": None, "lease_owner": None, "lease_until": None, "attempts": 0,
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


def fail(store, cfg, item: dict, error: str, started: float, seen: str | None = None) -> str:
    """Record a failed attempt. Returns `queued` (will be retried), `dead` (set aside) or `lost` (not ours any more)."""
    now = store.get("work", item["work_id"])
    if not now or now["lease_owner"] != item["lease_owner"]:
        return "lost"
    attempts, most = item["attempts"] or 1, int(_cfg(cfg, "max_attempts", 4))
    dead = attempts >= most
    wait = int(_cfg(cfg, "backoff_seconds", 30)) * (2 ** (attempts - 1))
    store.update("work", {"work_id": item["work_id"], "lease_owner": item["lease_owner"]},
                 {"state": "dead" if dead else "queued", "error": error[:120], "lease_owner": None, "lease_until": None, "seen": seen if dead else None,
                  "not_before": None if dead else util.iso(util.now() + timedelta(seconds=wait)), "duration_ms": int((time.time() - started) * 1000), "updated_at": util.iso()})
    _run_row(store, item, "failed", started, 0)
    if dead:
        _set_aside(store, item, attempts, error[:120])
    else:
        activity(store, "queue", "work.retry", item["subject"], {"attempts": attempts, "error": error[:120], "retry_in_seconds": wait})
    return "dead" if dead else "queued"


def retry(store, work_id: str, by: str) -> None:
    """A person puts a set-aside item back in the queue."""
    w = store.get("work", work_id)
    if not w or w["state"] != "dead":
        raise ValueError("this item is not set aside")
    store.update("work", {"work_id": work_id, "state": "dead"}, {"state": "queued", "attempts": 0, "not_before": None, "error": None, "updated_at": util.iso()})
    activity(store, by, "work.requeued", w["subject"], {})


def work(store, cfg, platform, handler, worker: str = "worker-1", limit: int = 200, seconds: float | None = None) -> dict:
    """One worker: claim, handle, record, repeat, until nothing is ready or its budget is spent."""
    out: dict[str, int] = {}
    started_all, done = time.time(), 0

    def count(name):
        out[name] = out.get(name, 0) + 1

    while done < limit and not controls.stopped(store) and (seconds is None or time.time() - started_all < seconds):
        try:
            items = claim(store, cfg, worker, 1)
        except WriteConflict:
            items = []
        if not items:
            break
        item, started, before = items[0], time.time(), store.my_statements()
        try:
            result, seen = handler(item)
            if complete(store, item, result, seen, started, store.my_statements() - before):
                count(result)
            else:
                count("lost_lease")
        except LostLease:
            count("lost_lease")
        except Exception as exc:        # one bad case must not stop the line
            # Only the kind of error is kept. Its text can quote a question or a statement and belongs in the job log.
            try:
                count(f"failed_{fail(store, cfg, item, type(exc).__name__, started, _version(store, item))}")
            except Exception:           # the failure could not be recorded: the lease will expire and the reaper counts it
                count("failed_unrecorded")
        done += 1
    return out


def _version(store, item) -> str | None:
    case = store.get("cases", item["subject"]) if item["kind"] == "advance" else None
    return f"{case['state']}@{case['updated_at']}" if case else None


def drain(store, cfg, platform, handler, workers: int = 1, limit: int = 200) -> dict:
    """Run several workers side by side and add up what they did."""
    before = store.count("work", {"state": "dead"})
    reap(store, cfg)
    total: dict[str, int] = {}
    if workers <= 1:
        total = work(store, cfg, platform, handler, "worker-1", limit)
        return total | _set_aside_since(store, before, total)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for part in pool.map(lambda i: work(store, cfg, platform, handler, f"worker-{i + 1}", max(1, limit // workers)), range(workers)):
            for k, v in part.items():
                total[k] = total.get(k, 0) + v
    return total | _set_aside_since(store, before, total)


def _set_aside_since(store, before: int, total: dict) -> dict:
    """Cases the reaper set aside in this run (their worker died), so the job that ran it can say so."""
    more = store.count("work", {"state": "dead"}) - before - total.get("failed_dead", 0)
    return {"set_aside_by_reaper": more} if more > 0 else {}


def depth(store) -> dict:
    return {state: store.count("work", {"state": state}) for state in ("queued", "leased", "done", "dead")}
