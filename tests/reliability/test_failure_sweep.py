"""Bar criterion 15. Every write of a case's life fails once, before and after it is applied, in all 13 seeded
scenarios. The case must end as it does when nothing fails.

What differs between two trials is the statement that fails, so the number of different inputs is
(writes of a scenario's life) x (applied or not) x (kind of fault). With ARBITER_DEEP=1 every position is tried: about
11,400 different inputs for single faults. The normal suite takes a spread of 250 of them.
"""
import random

import pytest

from core import health
from tests.reliability import harness as H

SCENARIOS = ["B1", "B2", "D1", "D2", "D3", "D4", "D5", "D6", "N1", "O1", "S1", "S2", "U1"]
# A person's own click can be cut short as well. Approving and reviewing belong to core/approvals.py and core/review.py:
# a click that failed half-way and was repeated may leave a second entry about the same decision, and core/learning.py
# may count the case twice (every key that starts with `memory:`).
REPEATED_CLICK = {("approvals", "+")} | {(f"log:{a}", "+") for a in ("verdict.confirmed", "fix.approved", "fix.deciding", "memory.absorbed")}
# Five modules outside the flow change a row first and log it afterwards. A stop between the two loses the entry, never the row.
LOGGED_AFTERWARDS = {(f"log:{a}", "-") for a in ("fix.submitted", "fix.proved", "steward.drafted", "steward.follow_up", "precedent.recorded", "memory.absorbed")}
# A send whose reply was lost is never repeated by itself: somebody looks at the target. That is one alert, and the
# entry the worker did not get to write, with one about the interruption in its place.
LOOKED_UP = {("alerts:handoff_interrupted", "+"), ("log:fix.sent", "-")} | {(f"log:fix.{a}", "+") for a in ("handoff_interrupted", "found_at_target", "handoff_retried")}


def _trial(board, scenario, at=(), kind="burst", mode="before", rate=0.0, seed=0):
    path, expected = board
    with H.clock():
        store = H.copy_of(path)
        H.one_case(store, expected, scenario)
        platform = H.platform_for(store)
        store.arm(at, kind, mode)
        store.rate, store.rng = rate, random.Random(seed)
        out = H.drive(store, platform, rounds=16 if not rate else 40)
        store.rate = 0.0
        return store, out, H.state(store, out["sent"])


def _kinds(clean, seen) -> set:
    """What is different, as (what, more or fewer)."""
    out = set()
    for key, (a, b) in H.differences(clean, seen).items():
        if not isinstance(a, dict):
            out.add((key, "+" if b > a else "-"))
            continue
        for k in set(a) | set(b):
            if a.get(k, 0) != b.get(k, 0):
                name = key if key == "approvals" else f"{key}:{k}"
                out.add((name, "+" if b.get(k, 0) > a.get(k, 0) else "-"))
    return out


def _judge(clean, store, out, seen, where) -> set:
    """The differences that nothing explains. `where` is only for the message."""
    left = _kinds(clean, seen) - LOGGED_AFTERWARDS
    if left & {("alerts:handoff_interrupted", "+"), ("log:fix.handoff_interrupted", "+"), ("log:fix.handoff_retried", "+")}:
        left -= LOOKED_UP
    if out["people"]:
        left = {x for x in left if x not in REPEATED_CLICK and not x[0].startswith("memory:")}
    assert not left, f"{where}: {sorted(left)}"
    assert not out["dead"], f"{where}: set aside"
    assert seen["strikes"] == 0, f"{where}: an agent was blamed for the store"
    assert all(n == 1 for n in out["sent"].values()), f"{where}: sent twice"
    return left


@pytest.fixture(scope="module")
def clean(board):
    """Per scenario: what the run without a fault leaves behind, and how many writes it takes."""
    out = {}
    for s in SCENARIOS:
        store, run, seen = _trial(board, s)
        assert set(seen["cases"]) and all(c.startswith("learn|") for c in seen["cases"]) and not run["people"] and not run["jobs"] and seen["alerts"] == {}
        out[s] = (seen, store.writes)
    return out


def test_the_clean_runs_cover_the_five_verdicts(clean):
    assert {c.split("|")[1] for seen, _ in clean.values() for c in seen["cases"]} == {"ai_wrong", "data_wrong", "belief_wrong", "org_disagrees", "unresolved"}


@pytest.mark.parametrize("scenario", SCENARIOS)
def test_one_failed_write_changes_nothing(board, clean, scenario):
    seen, writes = clean[scenario]
    every = [(k, kind, mode) for k in range(1, writes + 1) for kind in ("burst", "outage") for mode in ("before", "after")]
    picked = every if H.DEEP else random.Random(scenario).sample(every, 19)
    for k, kind, mode in picked:
        store, out, got = _trial(board, scenario, (k,), kind, mode)
        assert store.hit, "the fault was never reached"
        _judge(seen, store, out, got, f"{scenario} write {k} {kind} {mode} ({store.hit[0]})")


def test_a_short_break_is_not_noticed_at_all(board, clean):
    """One statement that fails once is sent again in place: no attempt is spent and no person sees an error."""
    rng = random.Random(1)
    for scenario in SCENARIOS if H.DEEP else rng.sample(SCENARIOS, 5):
        seen, writes = clean[scenario]
        for k in (range(1, writes + 1) if H.DEEP else rng.sample(range(1, writes + 1), 8)):
            for mode in ("before", "after"):
                store, out, got = _trial(board, scenario, (k,), "blip", mode)
                assert not H.differences(seen, got) and not out["people"] and not out["jobs"] and store.count("work_runs", {"result": ("in", ["postponed", "failed"])}) == 0


def test_two_failed_writes_change_nothing(board, clean):
    rng = random.Random(2)
    for n in range(2000 if H.DEEP else 60):
        scenario = SCENARIOS[n % len(SCENARIOS)]
        seen, writes = clean[scenario]
        at = rng.sample(range(1, writes + 1), 2)
        kind, mode = rng.choice(("burst", "outage")), rng.choice(("before", "after"))
        store, out, got = _trial(board, scenario, at, kind, mode)
        _judge(seen, store, out, got, f"{scenario} writes {sorted(at)} {kind} {mode} {store.hit}")


@pytest.mark.parametrize("rate", [0.002, 0.01, 0.05])
def test_random_store_faults(board, clean, rate):
    """Reads and writes fail at random, half of the writes after they were applied."""
    for seed in range(400 if H.DEEP else 13):
        scenario = SCENARIOS[seed % len(SCENARIOS)]
        store, out, got = _trial(board, scenario, rate=rate, seed=seed)
        _judge(clean[scenario][0], store, out, got, f"{scenario} rate {rate} seed {seed}")


def test_a_case_that_is_stuck_is_reported(board):
    """0 stuck cases that health does not report: a worker that never comes back leaves its mark within the lease."""
    path, expected = board
    with H.clock():
        store = H.copy_of(path)
        case = H.one_case(store, expected, "D1")
        platform = H.platform_for(store)
        store.arm({30}, "outage", "before")
        from core import pipeline
        try:
            pipeline.run(store, H.BASE, platform)
        except Exception:
            pass
        store.armed = store.down = False
        H.later(45)
        assert store.get("cases", case)["state"] != "learn"
        assert "Oldest case waiting to be worked" in health.check(store, H.BASE)["breached"]
