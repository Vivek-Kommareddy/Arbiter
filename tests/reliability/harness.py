"""What the reliability tests share: a store that fails on command, a platform that goes away on command, a clock
that only moves when it is told to, and one played month in a file that each trial starts from.

A store fault is one of:
  blip     one statement fails once. Arbiter's store tries again and nobody should notice.
  burst    one call fails for good: every try of it.
  outage   nothing answers from that statement until the job that was running has given up.
Each with the statement not applied (`before`) or applied with its reply lost (`after`). A write that was not applied is
reported in turn as surely not sent (the connection was refused) and as unknown (the reply never came)."""
from __future__ import annotations

import collections
import json
import os
import random
import re
import sqlite3
from contextlib import contextmanager
from datetime import timedelta

from agents.friday import agent as friday_agent
from core import approvals, breaker, controls, health, pipeline, queue, reconcile, util
from core.config import Config, effective
from core.platform import Unavailable, get_platform
from core.store import SqliteStore, StoreUnavailable

DEEP = os.environ.get("ARBITER_DEEP") == "1"
# How many cases go to a person follows from the evidence and is measured in tests/scenarios. Here its target would raise the same alert with and without a fault.
BASE = Config.load(overrides={"slo": {"held_for_person_share_max": None}})
SCENARIOS = None        # filled by `scenarios`


class Faulty(SqliteStore):
    """A SQLite store whose statements fail where a trial says so."""
    WAITS = (0.0, 0.0)

    def __init__(self, path=":memory:"):
        super().__init__(path)
        self.writes, self.reads, self.at, self.kind, self.mode = 0, 0, set(), "burst", "before"
        self.left, self.down, self.armed, self.hit = 0, False, False, []
        self.rate, self.rng = 0.0, random.Random(0)

    def arm(self, at, kind, mode):
        self.at, self.kind, self.mode, self.armed, self.writes, self.reads = set(at), kind, mode, True, 0, 0

    def _run(self, sql, params):
        if not self.armed:
            return super()._run(sql, params)
        write = not sql.lstrip()[:8].upper().startswith(("SELECT", "PRAGMA"))
        self.writes, self.reads = self.writes + write, self.reads + (not write)
        fail, first = self.down or self.left > 0, False
        if self.left:
            self.left -= 1
        if write and self.writes in self.at:
            fail = first = True
            self.hit.append(" ".join(sql.split()[:4]))
            self.left, self.down = (self.TRIES - 1 if self.kind == "burst" else 0), self.kind == "outage"
        if self.rate and not fail and self.rng.random() < self.rate:
            fail = first = True
        if fail:
            landed = write and first and (self.mode == "after" if not self.rate else self.rng.random() < 0.5)
            if landed:
                super()._run(sql, params)
            raise StoreUnavailable("injected", maybe_applied=write and (landed or self.writes % 2 == 0))
        return super()._run(sql, params)


def copy_of(path) -> Faulty:
    s, src = Faulty(), sqlite3.connect(str(path))
    src.backup(s._db)
    src.close()
    s._db.commit()
    return s


START = []          # when the played month was made. Every trial starts then, or the last of a long sweep would see other days than the first


@contextmanager
def clock():
    """Simulated time, put back afterwards. Waiting for the store costs none."""
    before, pause, advance = util._CLOCK_OFFSET, queue._pause, util.advance
    if START:
        util._CLOCK_OFFSET = (before or timedelta()) + (START[0] - util.now())
    queue._pause = util.advance = lambda s: None        # simulated work takes no time of its own here, and is never "past the present"
    try:
        yield
    finally:
        util._CLOCK_OFFSET, queue._pause, util.advance = before, pause, advance
        breaker.forget()


def later(minutes: float) -> None:
    util._CLOCK_OFFSET = (util._CLOCK_OFFSET or timedelta()) + timedelta(minutes=minutes)


class Down:
    """The platform with some calls failing. `down(name)` says whether a call fails now."""

    def __init__(self, platform, down):
        self.__dict__.update(_platform=platform, _down=down, _began=util._CLOCK_OFFSET, calls=collections.Counter(), failed=collections.Counter())

    def __getattr__(self, name):
        target = getattr(self._platform, name)
        if not callable(target) or name.startswith("_"):
            return target

        def call(*a, **k):
            self.calls[name] += 1
            if self._down(name):
                self.failed[name] += 1
                raise Unavailable("injected")
            if name == "ask":
                self._platform._runs = 0
                self._platform._asked.clear()        # the simulated answer varies with how often it was asked: fix it, so a repeated step reads the same
            if name == "asset_health":          # the simulator gives a table's age as of now: here as of the start, so that waiting does not age the evidence
                now, util._CLOCK_OFFSET = util._CLOCK_OFFSET, self._began
                try:
                    return target(*a, **k)
                finally:
                    util._CLOCK_OFFSET = now
            return target(*a, **k)
        return call

    def __setattr__(self, name, value):
        setattr(self._platform, name, value)


def platform_for(store, down=lambda name: False) -> Down:
    return Down(get_platform(effective(BASE, store), store), down)


def one_case(store, expected: dict, scenario: str) -> str:
    """Keep one case of a scenario and nothing else on the board."""
    keep = next(c["case_id"] for c in store.select("cases", order="opened_at asc") if (expected.get(c["turn_id"]) or {}).get("scenario") == scenario)
    store.delete("cases", {"case_id": ("!=", keep)})
    store.delete("clusters", {"case_id": ("!=", keep)})
    return keep


UNDER_WAY = ["awaiting_approval", "approved", "sending", "failed", "check_at_target"]


def people(store, platform, tries: list) -> None:
    """A reviewer and an approver who do whatever waits for them. A click that ends in an error is made again at once:
    whoever reviewed the case before the fix was approved would withdraw it, and that is another story, not a fault."""
    def look(table, where):
        """What the person sees on the screen. That the page could not be read is not the fault under trial."""
        armed, store.armed = store.armed, False
        try:
            return store.select(table, where)
        finally:
            store.armed = armed

    def attempt(call, *a, **k):
        for _ in range(2):
            try:
                call(*a, **k)
                break
            except Exception as exc:
                tries.append(type(exc).__name__)
            finally:
                store.down = False
    for f in look("fixes", {"state": "awaiting_approval"}):
        if (f["reason"] or "").startswith("A backup was put back") and f["fix_id"] in platform.delivered:       # they read the warning, look, and find it there
            attempt(approvals.decide, store, BASE, platform, f["fix_id"], "approver@example.invalid", "rejected", "Already at the target, sent before the restore.")
        else:
            attempt(approvals.decide, store, BASE, platform, f["fix_id"], "approver@example.invalid", "approved", "Proof reviewed and the draft is correct.")
    doubt = look("fixes", {"state": "failed", "handoff_ref": "interrupted"}) + look("fixes", {"state": "check_at_target"})
    for f in doubt:             # a person looks at the target, then says what is there
        there = f["fix_id"] in platform.delivered
        if hasattr(approvals, "at_target"):
            attempt(approvals.at_target, store, BASE, platform, f["fix_id"], "approver@example.invalid", there, "Looked at the target and checked it.")
        elif there:
            attempt(store.update, "fixes", {"fix_id": f["fix_id"]}, {"state": "watching" if f["type"] in approvals.PROVABLE else "handed_off", "handed_off_at": util.iso()})
        else:
            attempt(store.update, "fixes", {"fix_id": f["fix_id"]}, {"state": "approved", "handoff_ref": None, "undo": {**(f["undo"] or {}), "handoff_tries": 0, "sending_since": None}})
    for c in look("cases", {"state": "review"}):
        if look("fixes", {"case_id": c["case_id"], "type": "follow_up", "state": ("in", UNDER_WAY)}):
            continue            # a question to the owner is on its way: a reviewer waits for the answer. Who does not is in test_failure_sweep.py
        attempt(pipeline.review, store, BASE, platform, c["case_id"], "reviewer@example.invalid", "confirmed", "Reviewed and the verdict is right.")
    for w in look("work", {"state": "dead"}):
        attempt(queue.retry, store, w["work_id"], "admin@example.invalid")


def drive(store, platform, rounds=16, minutes=16, reconciling=True) -> dict:
    """The jobs and the people, round after round, until nothing changes any more."""
    out = {"sent": collections.Counter(), "people": [], "jobs": [], "dead": set(), "rounds": 0}
    send = platform._platform.send
    platform.__dict__["delivered"] = out["sent"]

    def counted(fix, case):
        ref = send(fix, case)
        out["sent"][fix["fix_id"]] += 1
        return ref
    platform._platform.send = counted
    quiet = 0
    try:
        for n in range(rounds):
            for job in (lambda: pipeline.run(store, BASE, platform), lambda: reconcile.run(store, BASE, platform) if reconciling and n % 2 else None):
                try:
                    job()
                except Exception as exc:
                    out["jobs"].append(type(exc).__name__)
                store.down = False              # the job is over: the next one finds a store that answers
            armed, store.armed = store.armed, False
            out["dead"] |= {w["subject"] for w in store.select("work", {"state": "dead"})}
            idle = all(c["state"] == "learn" for c in store.select("cases")) and not store.count("fixes", {"state": ("in", ["awaiting_approval", "approved", "sending", "failed", "drafted"])}) \
                and not store.count("work", {"state": ("in", ["queued", "leased"])})
            store.armed = armed
            quiet = quiet + 1 if idle else 0
            out["rounds"] = n + 1
            if quiet > 2:
                break
            people(store, platform, out["people"])
            later(minutes)
        store.armed = store.down = False
        store.left = 0
        if reconciling:
            later(45)
            reconcile.run(store, BASE, platform)
            pipeline.run(store, BASE, platform)
    finally:
        platform._platform.send = send
        store.armed = store.down = False
        store.left = 0
    return out


def state(store, sent) -> dict:
    """Everything that matters at the end, without ids and times. Left out is only what counts tries: attempts, retries,
    spans, agent runs, reruns, messages, and what was spent on them."""
    count = lambda xs: dict(sorted(collections.Counter(xs).items()))  # noqa: E731
    fixes = {f["fix_id"]: f for f in store.select("fixes")}
    return {
        "cases": count(f"{c['state']}|{c['cause']}|{c['sub_cause']}|{c['reopened']}|{len(c['turn_ids'] or [])}" for c in store.select("cases")),
        "verdicts": count(f"{v['verdict']}|{v['sub_cause']}|{v['rule']}|{v['reviewer']}|{v['review_outcome']}|{v['superseded']}" for v in store.select("verdicts")),
        "fixes": count(f"{f['type']}|{f['state']}|{(f['proof'] or {}).get('status')}" for f in fixes.values()),
        "sent": count(f"{fixes[i]['type'] if i in fixes else 'gone'}|{n}" for i, n in sent.items()),
        "approvals": count(f"{fixes[a['fix_id']]['type'] if a['fix_id'] in fixes else 'gone'}|{a['decision']}" for a in store.select("approvals")),
        "recalls": count(f"{state}|{tier}" for _, state, tier in {(r["turn_id"], r["state"], r["impact_tier"]) for r in store.select("recalls")}),      # per answer: two cases may both find it
        "clusters": count(str(c["open"]) for c in store.select("clusters")),
        "precedents": count(f"{p['verdict']}|{p['state']}|{p['case_count']}|{p['binding']}|{p['decision']}" for p in store.select("precedents")),
        "benchmark": count(f"{b['question']}|{b['verified_value']}|{b['source']}|{b['state']}" for b in store.select("benchmark")),
        "memory": count(f"{m['kind']}|{m['weight']}|{_no_ids(m['value'])}" for m in store.select("memory")),
        "findings": count(f"{f['agent']}|{f['claim']}|{_no_ids(f['value'])}" for f in store.select("findings")),
        "drafts": count(f"{f['type']}|{f['target']}|{f['draft']}" for f in fixes.values()),
        "notes": count(str(c["note"]) for c in store.select("cases")),
        "labels": store.count("eval_set"),
        "alerts": count(a["kind"] for a in store.select("alerts")),
        "open_steps": store.count("intents", {"state": "open"}),
        "work": count(w["state"] for w in store.select("work")),
        "strikes": sum(h["strikes"] for h in friday_agent.healths(store).values()) + store.count("guard_events", {"rule": "crashed"}),
        "log": count(a["action"] for a in store.select("activity_log") if not a["action"].startswith(TRIES) and a["actor"] != "sim"),
    }


TRIES = ("work.", "pipeline.", "reconcile.", "breaker.", "agent.", "friday.", "model.", "investigation.", "recall.sweep", "fix.handoff_failed")      # one entry for each try


def _no_ids(value) -> str:
    """A value as text in which two rows that differ only in the ids and times they were given, or in the milliseconds a test took, look the same."""
    text = re.sub(r"\b[a-z]{2,6}_[0-9a-f]{12}\b", "id", json.dumps(value, sort_keys=True))
    text = re.sub(r"\d{4}-\d\d-\d\dT[\d:.]+Z", "time", text)
    text = re.sub(r"\d+\.\d{3,}", lambda m: f"{float(m[0]):.{1 if float(m[0]) > 1 else 2}f}", text)      # an age in hours is a minute off on a busy machine
    return "".join(sorted(re.split(r"(?<=[,{}\[\]])", text)))


def differences(clean: dict, seen: dict) -> dict:
    """What differs, and nothing else: of a count by kind, only the kinds whose counts differ."""
    return {k: {x: (a.get(x, 0), b.get(x, 0)) for x in {**a, **b} if a.get(x, 0) != b.get(x, 0)} if isinstance(a, dict) else (a, b)
            for k, a, b in ((k, clean[k], seen[k]) for k in clean) if a != b}
