"""The watch as a job: what it writes, in which order, and what happens when a write fails half way."""
import pytest

from core import approvals, fixes, pipeline, util


def _shipped(store, n=1, reason=None):
    for i in range(n):
        store.insert("cases", {"case_id": f"c{i}", "turn_id": f"t{i}", "turn_ids": [f"t{i}"], "pattern_key": f"k{i}", "domain": "claims", "state": "learn", "reopened": 0, "planted": False, "closed_at": util.ago(days=14)})
        store.insert("fixes", {"fix_id": f"x{i}", "case_id": f"c{i}", "type": "ontology_page", "state": "watching", "mode": "manual", "created_at": util.ago(days=15), "handed_off_at": util.ago(days=14 - i / 10),
                               "watch_until": util.ago(hours=1)})


BAD = {"verdict": "harmed", "helped": False, "note": "more failures than before", "look": 1, "final": True}


@pytest.fixture()
def harmful(monkeypatch):
    monkeypatch.setattr(fixes, "_measure", lambda *a, **k: dict(BAD))


def _state(store, i=0):
    case, fix = store.get("cases", f"c{i}"), store.get("fixes", f"x{i}")
    back = store.select("activity_log", {"action": "case.reopened", "subject": f"c{i}"})
    return case["state"], case["reopened"], case["reopened_by_fix"], len(back), fix["state"], len(store.select("activity_log", {"action": "fix.watched", "subject": f"x{i}"}))


def _watch(store, cfg) -> list[dict]:
    try:
        return fixes.watch(store, cfg, None)
    except fixes.WatchIncomplete as told:
        return told.results


DONE = ("investigate", 1, "x0", 1, "confirmed", 1)


def test_a_harmful_fix_reopens_its_case_once(store, cfg, harmful):
    _shipped(store)
    out = fixes.watch(store, cfg, None)
    assert out[0]["helped"] is False and _state(store) == DONE and store.get("cases", "c0")["reopened_at"] and store.get("cases", "c0")["closed_at"] is None
    assert fixes.watch(store, cfg, None) == [] and _state(store) == DONE


@pytest.mark.parametrize("broken_write", range(6))
def test_a_write_that_fails_half_way_is_finished_by_the_next_run(store, cfg, harmful, monkeypatch, broken_write):
    """Every write of the sequence fails in turn, before it lands. The case is never lost behind a confirmed fix."""
    _shipped(store)
    real, count = {n: getattr(store, n) for n in ("insert", "update")}, [0]

    def failing(name):
        def write(*a, **k):
            count[0] += 1
            if count[0] == broken_write + 1:
                raise OSError("the warehouse went away")
            return real[name](*a, **k)
        return write
    for n in real:
        monkeypatch.setattr(store, n, failing(n))
    first = _watch(store, cfg)
    state = _state(store)
    assert (first[0].get("error") == "OSError" and state[4] == "watching") or (count[0] <= broken_write and state == DONE)
    assert state[4] == "watching" or state[0] == "investigate"
    fixes.watch(store, cfg, None)
    assert _state(store) == DONE


def test_one_broken_fix_does_not_stop_the_others(store, cfg, harmful, monkeypatch):
    _shipped(store, 3)
    real = fixes._settle

    def settle(store, cfg, fix, shipped):
        if fix["fix_id"] == "x1":
            raise KeyError("one bad row")
        return real(store, cfg, fix, shipped)
    monkeypatch.setattr(fixes, "_settle", settle)
    with pytest.raises(fixes.WatchIncomplete, match=r"1 of 3 .*x1 \(KeyError\)") as told:
        fixes.watch(store, cfg, None)
    out = {o["fix_id"]: o for o in told.value.results}
    assert out["x1"]["error"] == "KeyError" and out["x0"]["helped"] is out["x2"]["helped"] is False
    assert [store.get("fixes", f"x{i}")["state"] for i in range(3)] == ["confirmed", "watching", "confirmed"]


def test_a_watch_that_cannot_finish_turns_its_job_red_and_raises_one_alert(store, cfg):
    """The case of this fix is gone. The job fails at every run, as any job that did not do its work."""
    from jobs import run as jobs
    _shipped(store, 2)
    store.delete("cases", {"case_id": "c0"})
    for run in range(3):
        with pytest.raises(fixes.WatchIncomplete):
            jobs.job("watch", store, cfg)
    assert [a["subject"] for a in store.select("alerts", {"kind": "invariant_broken"})] == ["x0"] and store.count("activity_log", {"action": "fix.watch_failed", "subject": "x0"}) == 3
    assert store.get("fixes", "x0")["state"] == "watching" and store.get("fixes", "x1")["watch_result"]["look"] == 1
    store.update("alerts", {"subject": "x0"}, {"seen": True})
    _watch(store, cfg)
    assert store.count("alerts", {"subject": "x0"}) == 2          # read, and still not solved


def test_a_case_a_new_complaint_already_reopened_is_not_reopened_again(store, cfg, harmful):
    _shipped(store)
    store.update("cases", {"case_id": "c0"}, {"state": "act", "reopened": 1})
    store.insert("activity_log", {"activity_id": "a", "time": util.ago(days=3), "actor": "intake", "action": "case.reopened", "subject": "c0", "detail": {"turn_id": "t9"}, "cost": 0.0})
    fixes.watch(store, cfg, None)
    assert _state(store) == ("act", 1, None, 1, "confirmed", 1)


def test_nothing_drafted_before_the_reopening_counts_as_current(store, cfg, harmful):
    _shipped(store)
    fixes.watch(store, cfg, None)
    assert pipeline.current_fixes(store, "c0") == []


def test_an_unclear_result_is_looked_at_again_and_then_left_open(store, cfg):
    _shipped(store)
    first = fixes.watch(store, cfg, None)[0]            # no answer at all since the fix
    fix = store.get("fixes", "x0")
    assert first["helped"] is None and not first["final"] and fix["state"] == "watching" and fix["watch_until"] > util.iso()
    store.update("fixes", {"fix_id": "x0"}, {"watch_until": util.ago(hours=1)})
    last = fixes.watch(store, cfg, None)[0]
    assert last["helped"] is None and last["verdict"] == "inconclusive" and last["note"] == "nobody reacted to an answer after the fix"
    assert store.get("fixes", "x0")["state"] == "confirmed" and store.get("cases", "c0")["state"] == "learn"        # neither useful nor blamed
    assert not approvals.did_not_hold(store, "c0")
