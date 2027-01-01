"""Bar criterion 15. Every write of a case's life fails once, before and after it is applied, in all 13 seeded
scenarios. The case must end as it does when nothing fails.

What differs between two trials is the statement that fails, so the number of different inputs is
(writes of a scenario's life) x (applied or not) x (kind of fault). With ARBITER_DEEP=1 every position is tried: about
11,400 different inputs for single faults. The normal suite takes a spread of 250 of them.
"""
import random

import pytest

from core import approvals, controls, health, pipeline
from tests.reliability import harness as H

SCENARIOS = ["B1", "B2", "D1", "D2", "D3", "D4", "D5", "D6", "N1", "O1", "S1", "S2", "U1"]
# A person's own click can be cut short as well. What they are about to decide is written to the log before it is decided
# (core/approvals.py), so a click that failed and was repeated leaves two announcements of the one decision.
REPEATED_CLICK = {("log:fix.deciding", "+")}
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
    for key, by in H.differences(clean, seen).items():
        for k, (a, b) in (by if isinstance(by, dict) else {None: by}).items():
            out.add((key if k is None or key == "approvals" else f"{key}:{k}", "+" if b > a else "-"))
    return out


def _judge(clean, store, out, seen, where) -> set:
    """The differences that nothing explains. `where` is only for the message."""
    left = _kinds(clean, seen)
    if left & {("alerts:handoff_interrupted", "+"), ("log:fix.handoff_interrupted", "+"), ("log:fix.handoff_retried", "+")}:
        left -= LOOKED_UP
    if out["people"]:
        left -= REPEATED_CLICK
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


@pytest.mark.parametrize("patient", [True, False])
def test_a_question_to_the_owner_is_sent_or_taken_back_by_the_review_and_never_both(board, patient):
    """It was approved while the stop switch was on, so it waits. A reviewer who waits changes nothing. One who settles the case first takes the
    question back: it does not leave any more, the log says why, and what the approver decided stays on record."""
    path, expected = board
    with H.clock():
        store = H.copy_of(path)
        case, platform = H.one_case(store, expected, "N1"), H.platform_for(store)
        for _ in range(3):
            pipeline.run(store, H.BASE, platform)
            H.later(16)
        q = store.select("fixes", {"case_id": case, "type": "follow_up"})[0]
        controls.set_stop(store, True, "admin@example.invalid", "Held for this test.")
        approvals.decide(store, H.BASE, platform, q["fix_id"], "approver@example.invalid", "approved", "Ask the owner.")
        assert store.get("fixes", q["fix_id"])["state"] == "approved" and store.get("cases", case)["state"] == "review"
        if not patient:
            pipeline.review(store, H.BASE, platform, case, "reviewer@example.invalid", "confirmed", "Reviewed and the verdict is right.")
        controls.set_stop(store, False, "admin@example.invalid", "Held for this test.")
        out = H.drive(store, platform)
        now = store.get("fixes", q["fix_id"])
        said = [a["action"] for a in store.select("activity_log", {"subject": q["fix_id"]}, order="time asc") if a["action"] in ("fix.approved", "fix.sent", "fix.withdrawn")]
        assert store.get("cases", case)["state"] == "learn" and [a["decision"] for a in store.select("approvals", {"fix_id": q["fix_id"]})][0] == "approved"
        if patient:
            assert now["state"] == "handed_off" and out["sent"][q["fix_id"]] == 1 and said == ["fix.approved", "fix.sent"]
        else:
            assert now["state"] == "rejected" and now["reason"] == "withdrawn: the case was reviewed" and not out["sent"][q["fix_id"]] and said == ["fix.approved", "fix.withdrawn"]


def test_a_case_that_is_stuck_is_reported(board):
    """0 stuck cases that health does not report: a worker that never comes back leaves its mark within the lease."""
    path, expected = board
    with H.clock():
        store = H.copy_of(path)
        case = H.one_case(store, expected, "D1")
        platform = H.platform_for(store)
        store.arm({30}, "outage", "before")
        try:
            pipeline.run(store, H.BASE, platform)
        except Exception:
            pass
        store.armed = store.down = False
        H.later(45)
        assert store.get("cases", case)["state"] != "learn"
        assert "Oldest case waiting to be worked" in health.check(store, H.BASE)["breached"]
