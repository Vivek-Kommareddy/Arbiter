"""Random orders of steps on one case, checked after every step against a model kept apart. Invented data only.

How many genuinely different inputs: every sequence is a different order of 14 steps on one of about 250 plain scenarios;
the test counts the distinct ones and says so. 150 in the normal suite, 5,000 with ARBITER_DEEP=1. Six in ten carry one of
seven short scenes, because steps such as sending again or overruling almost never come up in a useful order by chance.

What is known to break stands under `lifecycle` in regressions.yaml. It is told at the end of every run and does not stop a
sequence; anything else that breaks fails the suite.
"""
import json

import pytest
import yaml

from core import approvals, controls, learning, privacy
from core.store import SqliteStore
from fixtures.foundry import run, sequences
from fixtures.foundry.sequences import OPS, Sequence, draw, play


LIFECYCLE = yaml.safe_load(run.DEFECTS.read_text())["lifecycle"]
KNOWN = frozenset(d["breaks"] for d in LIFECYCLE if d["open"])


def test_no_order_of_steps_breaks_what_must_hold(deep):
    seen, happened, refused, sent, n = set(), set(), set(), 0, 5000 if deep else 150
    for seed in range(n):
        q = draw(seed)
        out = play(q, KNOWN)
        assert not out["bad"], (out["bad"], out["trail"], q.to_json())
        seen.add(q.signature())
        happened |= {t for t in out["trail"] if t.endswith("done")}
        refused |= {t.split(":")[0] for t in out["trail"] if t.endswith("refused")}
        sent += out["sent"]
    assert len(seen) == n
    assert {t.split(":")[0] for t in happened} >= set(OPS) - {"decide_late", "send_again_late"}, "the steps are taken, not only tried"
    assert {"decide_late", "send_again_late", "confirm"} <= refused, "what must be refused is tried too"
    assert sent >= n


@pytest.mark.parametrize("d", LIFECYCLE, ids=lambda d: d["name"])
def test_a_defect_of_the_lifecycle_is_open_or_gone_for_good(d, not_met):
    wrong = run._goes_wrong(d)
    if not d["open"]:
        assert not wrong, f"this was fixed and has come back: {d['about']}"
        return
    if not wrong:
        run.looks_fixed(f"fixed: {d['about']}. Close it for good: python -m fixtures.foundry.run --close-fixed")
    line = f"lifecycle   {d['name']:38} {d['about']}"
    not_met(line)
    pytest.xfail("not met: " + line)


def test_what_is_known_to_break_hides_nothing_else():
    """A known defect does not end the sequence, and is still told as known."""
    d = next(d for d in LIFECYCLE if d["breaks"] == sequences.SWAPPED)
    q = Sequence.from_json(json.dumps(d["sequence"]))
    out = play(q, {sequences.SWAPPED})
    assert not out["bad"] and out["at"] == len(q.ops)
    if d["open"] and not run.PLANTED:                            # a planted fault may hide it: see jobs/mutate.py
        assert out["open"] == [sequences.SWAPPED] == play(q)["bad"]


def _never_stops(m):
    m.setattr(approvals.controls, "halted", lambda store: False)


def _two_verdicts(m):
    real = SqliteStore.update
    m.setattr(SqliteStore, "update", lambda self, table, where, values: None if table == "verdicts" and values.get("superseded") else real(self, table, where, values))


def _sends_the_refused(m):
    real = approvals.release_held

    def release(store, cfg, platform):
        for f in store.select("fixes", {"state": "rejected"}):
            store.update("fixes", {"fix_id": f["fix_id"]}, {"state": "approved"})
        return real(store, cfg, platform)
    m.setattr(approvals, "release_held", release)


def _sends_twice(m):
    real = approvals._sent

    def sent(store, cfg, fix, out):
        done = real(store, cfg, fix, out)
        store.update("fixes", {"fix_id": fix["fix_id"]}, {"state": "approved"})
        return done
    m.setattr(approvals, "_sent", sent)


def _decides_twice(m):
    real = approvals.decide

    def decide(store, cfg, platform, fix_id, approver, decision, reason):
        store.update("fixes", {"fix_id": fix_id}, {"state": "awaiting_approval"})
        return real(store, cfg, platform, fix_id, approver, decision, reason)
    m.setattr(approvals, "decide", decide)


def _tidies_the_log(m):
    real = controls.set_stop

    def tidy(store, on, by, reason=""):
        store._run("DELETE FROM activity_log WHERE rowid = (SELECT MIN(rowid) FROM activity_log)", [])
        return real(store, on, by, reason)
    m.setattr(controls, "set_stop", tidy)


def _marks_the_source(m):
    from fixtures.foundry import harness
    real = harness.intake.run

    def run(store, cfg):
        out = real(store, cfg)
        store._run("UPDATE src_traces SET status = 'read' WHERE trace_id = 't1'", [])
        return out
    m.setattr(harness.intake, "run", run)
    m.setattr(sequences.intake, "run", run)


def _names_a_small_team(m):
    m.setattr(privacy, "safe_team", lambda store, team, minimum: team)


def _forgets_the_case(m):
    m.setattr(approvals, "nudge", lambda store, case_id: None)


def _lets_text_through(m):
    from agents.reader.agent import Reader
    from board.findings import Finding
    m.setattr(Finding, "validate", lambda self: self)
    m.setattr(Reader, "run", lambda self, ctx: [Finding("reader", "stated_expectation", {"direction": t["question"]}) for t in ctx.store.select("turns", {"turn_id": "note"})])


def _sends_another_text(m):
    real = sequences.Outside.send
    m.setattr(sequences.Outside, "send", lambda self, fix, case: real(self, {**fix, "draft": "Something nobody approved."}, case))


def _says_it_was_undone(m):
    real = approvals.rollback

    def rollback(store, cfg, platform, fix_id, by, reason):
        out = real(store, cfg, platform, fix_id, by, reason)
        store.update("fixes", {"fix_id": fix_id}, {"undo": {**out["undo"], "undone_at_target": True}})
        return out
    m.setattr(approvals, "rollback", rollback)


def _keeps_the_overruled_verdict(m):
    from core import review
    m.setattr(review, "_overturn", lambda store, case, current, *a: store.update("verdicts", {"verdict_id": current["verdict_id"]}, {"review_outcome": "overturned"}))


def _learns_the_overruled_cause(m):
    real = learning.truth_for

    def truth_for(store, case):
        known = real(store, case)
        first = store.select("verdicts", {"case_id": case["case_id"]}, order="created_at asc", limit=1)
        return known and (learning.reasoning.hypothesis_of(first[0]["verdict"], first[0]["sub_cause"]), known[1])
    m.setattr(learning, "truth_for", truth_for)


PLANTED = {"sends_another_text": (_sends_another_text, "another text than the approved"), "says_it_was_undone": (_says_it_was_undone, "the other way round"),
           "keeps_the_overruled_verdict": (_keeps_the_overruled_verdict, "does not stand"), "learns_the_overruled_cause": (_learns_the_overruled_cause, "something else was learned"),
           "never_stops": (_never_stops, "stop was on"), "two_verdicts": (_two_verdicts, "live verdicts"), "sends_the_refused": (_sends_the_refused, "fix left"), "sends_twice": (_sends_twice, "left twice"),
           "decides_twice": (_decides_twice, "second decision"), "tidies_the_log": (_tidies_the_log, "activity log changed"), "marks_the_source": (_marks_the_source, "source table changed"), "names_a_small_team": (_names_a_small_team, "fewer than five"),
           "forgets_the_case": (_forgets_the_case, ""), "lets_text_through": (_lets_text_through, "carries what a person wrote")}


@pytest.mark.parametrize("name", sorted(PLANTED))
def test_a_planted_lifecycle_fault_is_caught(name, monkeypatch):
    """The checks are only worth something if they can fail."""
    plant, words = PLANTED[name]
    plant(monkeypatch)
    for seed in range(150):
        q = draw(seed)
        out = play(q, KNOWN)
        if out["bad"]:
            assert any(words in b for b in out["bad"]), out["bad"]
            small = sequences.shrink(q, words, KNOWN)
            assert len(small.ops) <= 6 and any(words in b for b in play(small, KNOWN)["bad"])
            assert Sequence.from_json(small.to_json()) == small
            return
    pytest.fail(f"{name} went unnoticed in 150 sequences")
