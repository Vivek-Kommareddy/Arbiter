"""Seven days at 1, 2, 5 and 20 times the usual load.

`test_the_queue_under_a_flood` drives the real queue with invented cases and a clock: three workers, 480 s of every
10 minutes, 16 s a case (the mean of the recorded load test), so 540 cases an hour can be worked. 1x is 100 cases an
hour, which is every complaint of the load test's 500 responses an hour opening a case of its own: 19% of what the
workers can do, 5x is 93% and 20x is 370%. The test runs at a tenth of that scale (10 an hour, one worker with a
share of the time), which leaves every ratio as it is.

`test_the_whole_board_under_a_flood` plays invented traffic through intake, the agents and the people.

Four inputs each. The normal suite floods for one day, ARBITER_DEEP=1 for seven.
"""
import bisect
import collections
import math
import random
import types
from datetime import timedelta

import pytest

from core import health, pipeline, queue, reconcile, util
from core.log import set_setting
from fixtures.generate import SOURCES, stream
from intake import pipeline as intake
from tests.reliability import harness as H

DAYS = 7 if H.DEEP else 1
TICK, CASE_SECONDS, BUDGET = 10, 160, 1440      # a tenth of the scale: 9 cases every ten minutes


def _passed_over(born, done, prio) -> float:
    """Replay the order. The claim of a case is the hour it arrived, minus log2 of its priority: the lower, the sooner
    it is due. Workers start at different ones of the four best, so that they collide less. Returns the largest
    distance between the case that was worked and the fourth best one waiting then."""
    claim = {c: born[c].timestamp() / 3600 - math.log2(prio[c]) for c in born}
    arrivals, waiting, worst = collections.deque(sorted(born, key=born.get)), [], 0.0
    for c in done:                      # in the order they were worked
        while arrivals and born[arrivals[0]] <= done[c]:
            bisect.insort(waiting, (claim[arrivals[0]], arrivals.popleft()))
        worst = max(worst, claim[c] - waiting[min(3, len(waiting) - 1)][0])
        waiting.pop(bisect.bisect_left(waiting, (claim[c], c)))
    return worst


@pytest.mark.parametrize("times", [1, 2, 5, 20])
def test_the_queue_under_a_flood(store, monkeypatch, times):
    rng, now = random.Random(times), [0.0]
    monkeypatch.setattr(queue, "time", types.SimpleNamespace(time=lambda: now[0], sleep=lambda s: None))
    born, done, prio, n, worst_queue, breaches = {}, {}, {}, 0, 0, collections.Counter()

    def handler(item):
        now[0] += CASE_SECONDS
        assert item["subject"] not in done, "a case was worked twice"
        done[item["subject"]] = util.now()
        store.update("cases", {"case_id": item["subject"]}, {"state": "learn", "updated_at": util.iso()})
        return "learn", None

    with H.clock():
        util._CLOCK_OFFSET = timedelta()
        ticks, k = DAYS * 24 * 60 // TICK, 0
        while k < ticks or len(done) < n:
            new = sum(rng.random() < 10 / 60 for _ in range(TICK * (times if k < ticks else 1))) if k < ticks + 36 else 0
            rows = []
            for _ in range(new):
                cid, n = f"c{n:06d}", n + 1
                prio[cid], born[cid] = rng.choice((0.8, 1.6, 2.4, 4.0, 9.0)), util.now()
                rows.append({"case_id": cid, "state": "open", "trigger": "thumbs_down", "priority": prio[cid], "turn_id": cid, "turn_ids": [cid], "opened_at": util.iso(), "updated_at": util.iso()})
            if rows:
                store.insert("cases", rows)
            queue.fill(store, pipeline.STEPS)
            queue.drain(store, H.BASE, None, handler, seconds=BUDGET, limit=10 ** 6)
            if k % 36 == 35:
                breaches.update(health.check(store, H.BASE)["breached"])
            worst_queue = max(worst_queue, n - len(done))
            k += 1
            assert k < 60 * ticks, "the queue does not empty"
            H.later(TICK)
        waits = {c: (done[c] - born[c]).total_seconds() / 3600 for c in born}
        by = {p: [waits[c] for c in waits if prio[c] == p] for p in sorted(set(prio.values()))}
        print(f"\n{times}x for {DAYS} days: {n} cases, longest queue {worst_queue}, longest wait {max(waits.values()):.1f} h, "
              + ", ".join(f"priority {p}: median {sorted(w)[len(w) // 2]:.1f} h, longest {max(w):.1f} h" for p, w in by.items())
              + f", empty {(k - ticks) * TICK / 60:.1f} h after the flood")
        assert len(done) == n and store.count("work", {"state": ("in", ["queued", "leased", "dead"])}) == 0 and not store.count("activity_log", {"action": "work.dead"})
        passed = _passed_over(born, done, prio)
        print(f"a case was worked at most {passed:.1f} h of claim before the four best that were waiting")
        # A short queue is worked exactly in order. Of a long one only the most important and the oldest rows are read, so a
        # case between them can be passed over, by no more than the priorities are apart: the oldest are always looked at.
        assert passed <= (math.log2(9.0 / 0.8) if times == 20 else 0.01)
        behind = max(by[0.8]) - max(by[9.0])
        assert behind <= math.log2(9.0 / 0.8) + 1, f"the least important case waited {behind:.1f} h longer than the most important"
        if times <= 2:
            assert max(waits.values()) <= 1 and not breaches
        if times == 20:
            assert breaches["Oldest case waiting to be worked"], "a queue that cannot keep up was not reported"


@pytest.mark.parametrize("times", [1, 2, 5, 20])
def test_the_whole_board_under_a_flood(board, times):
    """1x is the invented company's own traffic, 30 responses a day. Every complaint has a case, no case is set aside
    and the verdicts are as right as without the flood."""
    path, labels = board
    with H.clock():
        store = H.copy_of(path)
        set_setting(store, "budget", {"rerun_spend_cap_per_day": 10 ** 7}, "test")
        platform, expected, down, start = H.platform_for(store), dict(labels), set(), util._CLOCK_OFFSET or timedelta()
        intake.run(store, H.BASE)
        for step in range(DAYS * 4):            # every six hours
            since = util.now()
            util._CLOCK_OFFSET = start + timedelta(hours=6 * (step + 1))
            batch = stream(max(1, 30 * times // 4), since, util.now(), 100 * times + step, tag=f"f{step}")
            for kind in ("traces", "annotations"):
                if batch[kind]:
                    store.append_source(SOURCES[kind], batch[kind])
            expected.update(batch["expected"])
            down |= {a["trace_id"] for a in batch["annotations"] if a["value"] == "thumbs_down"}
            intake.run(store, H.BASE)
            pipeline.run(store, H.BASE, platform, limit=10 ** 6)
            H.people(store, platform, [])
        H.later(60)
        intake.run(store, H.BASE)
        H.drive(store, platform)
        cases = store.select("cases")
        missing = down - {t for c in cases for t in c["turn_ids"]}
        assert not missing and not store.count("work", {"state": "dead"}) and not store.count("activity_log", {"action": "work.dead"})
        assert not [c["case_id"] for c in cases if c["state"] != "learn"]
        verdicts = {v["case_id"]: v["verdict"] for v in store.select("verdicts", {"superseded": False})}
        judged = [(verdicts[c["case_id"]], expected[c["turn_id"]]["verdict"]) for c in cases if c["turn_id"] in expected and c["case_id"] in verdicts]
        right = sum(a == b for a, b in judged)
        print(f"\n{times}x for {DAYS} days: {30 * times * DAYS} responses, {len(down)} complaints, {len(cases)} cases, {right} of {len(judged)} verdicts right")
        assert right / len(judged) >= 0.93
        assert reconcile.run(store, H.BASE, platform)["broken"] == {}
