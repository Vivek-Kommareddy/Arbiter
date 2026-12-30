"""The work queue: how hundreds of cases an hour are worked without stepping on each other.

Every case that can move gets one work item. Any number of workers, in any
number of jobs, claim items by lease:

* **Claim.** A worker marks a queued item as leased with its own token, then
  reads it back. Only the worker whose token is on the row has it. Two workers
  can never hold the same case.
* **Lease.** A lease lasts a fixed time. A worker that dies leaves an expired
  lease; the reaper returns the item to the queue.
* **Retry.** A failed item waits (30 s, 1 min, 2 min, ... doubling) and is
  tried again. After `queue.max_attempts` it goes to the dead-letter list,
  raises an alert, and waits for a person.
* **Park.** A case that is waiting for a person is not polled. Its item
  records the case as last seen; the case is queued again only when it changes.

Every step of the lifecycle can be run twice safely, so a retry after a
half-finished attempt does no harm.
"""
from __future__ import annotations

import time
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

from core import approvals, controls, util
from core.log import activity

OPEN = ("queued", "leased")


def _cfg(cfg, name, default):
    return cfg.get(f"queue.{name}", default)


def enqueue(store, kind: str, subject: str, priority: float = 1.0) -> str | None:
    """Queue one piece of work. One open item per subject: asking twice is the same as asking once."""
    if store.select("work", {"kind": kind, "subject": subject, "state": ("in", list(OPEN))}, limit=1):
        return None
    wid = util.new_id("wrk")
    store.insert("work", {"work_id": wid, "kind": kind, "subject": subject, "state": "queued", "priority": float(priority or 0), "attempts": 0,
                          "lease_owner": None, "lease_until": None, "not_before": None, "error": None, "seen": None, "result": None,
                          "duration_ms": None, "statements": None, "created_at": util.iso(), "updated_at": util.iso()})
    return wid


def fill(store, steps) -> int:
    """Queue every case that can move and has changed since it was last worked. Two reads, one write."""
    cases = [c for c in store.select("cases", {"state": ("in", list(steps))}, columns=["case_id", "state", "priority", "updated_at"])]
    if not cases:
        return 0
    last: dict[str, dict] = {}
    for w in store.select("work", {"kind": "advance"}, columns=["subject", "state", "seen", "updated_at"], order="updated_at asc"):
        last[w["subject"]] = w
    rows = []
    for c in cases:
        w = last.get(c["case_id"])
        if w and (w["state"] in OPEN or w["state"] == "dead" or (w["state"] == "done" and w["seen"] == f"{c['state']}@{c['updated_at']}")):
            continue        # already queued, given up on, or parked waiting for a person
        rows.append({"work_id": util.new_id("wrk"), "kind": "advance", "subject": c["case_id"], "state": "queued", "priority": float(c["priority"] or 0), "attempts": 0,
                     "lease_owner": None, "lease_until": None, "not_before": None, "error": None, "seen": None, "result": None,
                     "duration_ms": None, "statements": None, "created_at": util.iso(), "updated_at": util.iso()})
    store.insert("work", rows)
    return len(rows)


def reap(store) -> int:
    """Return work whose worker stopped answering to the queue."""
    n = 0
    for w in store.select("work", {"state": "leased", "lease_until": ("<", util.iso())}):
        store.update("work", {"work_id": w["work_id"], "state": "leased"}, {"state": "queued", "lease_owner": None, "lease_until": None, "error": "lease expired", "updated_at": util.iso()})
        activity(store, "queue", "work.lease_expired", w["subject"], {"worker": w["lease_owner"], "attempts": w["attempts"]})
        n += 1
    return n


def claim(store, cfg, worker: str, want: int = 1) -> list[dict]:
    """Lease up to `want` items, most important first. Safe with any number of workers."""
    now = util.iso()
    ready = [w for w in store.select("work", {"state": "queued"}, order="priority desc, created_at asc", limit=want * 4 + 8) if not w["not_before"] or w["not_before"] <= now]
    got = []
    for w in ready:
        if len(got) >= want:
            break
        token = f"{worker}:{util.new_id('l')}"
        until = util.iso(util.now() + timedelta(seconds=int(_cfg(cfg, "lease_seconds", 900))))
        store.update("work", {"work_id": w["work_id"], "state": "queued"}, {"state": "leased", "lease_owner": token, "lease_until": until, "attempts": (w["attempts"] or 0) + 1, "updated_at": now})
        mine = store.get("work", w["work_id"])
        if mine and mine["lease_owner"] == token:      # another worker may have won the same row
            got.append(mine)
    return got


def complete(store, item: dict, result: str, seen: str | None, started: float, statements: int) -> None:
    store.update("work", {"work_id": item["work_id"], "lease_owner": item["lease_owner"]},
                 {"state": "done", "result": result, "seen": seen, "error": None, "lease_until": None, "duration_ms": int((time.time() - started) * 1000),
                  "statements": statements, "updated_at": util.iso()})


def fail(store, cfg, item: dict, error: str, started: float) -> str:
    """Record a failed attempt. Returns `queued` (will be retried) or `dead`."""
    attempts, most = item["attempts"] or 1, int(_cfg(cfg, "max_attempts", 4))
    dead = attempts >= most
    wait = int(_cfg(cfg, "backoff_seconds", 30)) * (2 ** (attempts - 1))
    store.update("work", {"work_id": item["work_id"], "lease_owner": item["lease_owner"]},
                 {"state": "dead" if dead else "queued", "error": error[:300], "lease_owner": None, "lease_until": None,
                  "not_before": None if dead else util.iso(util.now() + timedelta(seconds=wait)), "duration_ms": int((time.time() - started) * 1000), "updated_at": util.iso()})
    activity(store, "queue", "work.dead" if dead else "work.retry", item["subject"], {"attempts": attempts, "error": error[:200], "retry_in_seconds": None if dead else wait})
    if dead:
        approvals.alert(store, "work_dead", f"A case failed {attempts} times and was set aside. It needs a person (System health, Set aside).", item["subject"])
    return "dead" if dead else "queued"


def retry(store, work_id: str, by: str) -> None:
    """A person puts a set-aside item back in the queue."""
    w = store.get("work", work_id)
    if not w or w["state"] != "dead":
        raise ValueError("this item is not set aside")
    store.update("work", {"work_id": work_id}, {"state": "queued", "attempts": 0, "not_before": None, "error": None, "updated_at": util.iso()})
    activity(store, by, "work.requeued", w["subject"], {})


def work(store, cfg, platform, handler, worker: str = "worker-1", limit: int = 200, seconds: float | None = None) -> dict:
    """One worker: claim, handle, record, repeat, until the queue is empty or its budget is spent."""
    out: dict[str, int] = {}
    started_all, done = time.time(), 0
    while done < limit and not controls.stopped(store) and (seconds is None or time.time() - started_all < seconds):
        items = claim(store, cfg, worker, 1)
        if not items:
            break
        item, started, before = items[0], time.time(), store.my_statements()
        try:
            result, seen = handler(item)
            complete(store, item, result, seen, started, store.my_statements() - before)
            out[result] = out.get(result, 0) + 1
        except Exception as exc:        # one bad case must not stop the line
            state = fail(store, cfg, item, f"{type(exc).__name__}: {exc}", started)
            out[f"failed_{state}"] = out.get(f"failed_{state}", 0) + 1
        done += 1
    return out


def drain(store, cfg, platform, handler, workers: int = 1, limit: int = 200) -> dict:
    """Run several workers side by side and add up what they did."""
    reap(store)
    if workers <= 1:
        return work(store, cfg, platform, handler, "worker-1", limit)
    total: dict[str, int] = {}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for part in pool.map(lambda i: work(store, cfg, platform, handler, f"worker-{i + 1}", max(1, limit // workers)), range(workers)):
            for k, v in part.items():
                total[k] = total.get(k, 0) + v
    return total


def depth(store) -> dict:
    counts: dict[str, int] = {}
    for w in store.select("work", columns=["state"]):
        counts[w["state"]] = counts.get(w["state"], 0) + 1
    return counts
