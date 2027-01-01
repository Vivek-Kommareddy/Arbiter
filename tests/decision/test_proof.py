"""What the proof by rerun says about a fix, against answers drawn with known odds (criterion 10).

The real `fixes._prove` runs. Only the platform's answers are replaced: each run of a question passes with that
question's true chance, with and without the fix."""
import random
from collections import Counter
from types import SimpleNamespace

import pytest

from core import controls, effect, fixes, stats
from tests.decision.worlds import at_least, at_most, note, size

N = 3


class Bench:
    """A case whose questions pass with the chances given: [(without, with)] for the failing set and for the benchmark."""

    def __init__(self, rng, failing, bench=(), unread=False):
        self.rng, self.unread, self.calls, self.kept = rng, unread, 0, {}
        self.odds = {f"q{i}": p for i, p in enumerate(failing)} | {f"b{i}": p for i, p in enumerate(bench)}
        self.failing, self.bench = [f"q{i}" for i in range(len(failing))], [f"b{i}" for i in range(len(bench))]
        self.store, self.case = self, {"case_id": "c", "pattern_key": "q0", "assets": []}
        self.cfg = SimpleNamespace(get=lambda k, d=None: {"stats.min_effect": 0.1}.get(k, d), flag=lambda k: False)
        self.platform = SimpleNamespace(verify=lambda *a: SimpleNamespace(value=1.0, cost=0.0))

    def asked(self):
        return SimpleNamespace(question="q0")

    def failed_turn(self):
        return False

    def select(self, table, where=None, **kw):
        if table == "reruns":
            return [{"pattern_key": q, "question": q} for q in self.failing[1:]]
        return [{"benchmark_id": b, "question": b, "verified_value": 1.0, "pattern_key": b, "assets": []} for b in self.bench]

    def update(self, table, where, values):
        if table == "fixes":
            self.kept.update(values)
        return 1

    def insert(self, table, row):
        """The step written down and its log entry (core/intents.py)."""

    insert_absent = insert

    def rerun(self, ctx, question, expected, purpose, fix_id=None, accept_clarification=False, phase="", candidate_fix=None):
        p = self.odds[question][phase == "after"]
        self.calls += N
        votes = Counter("unknown" if self.unread else "pass" if self.rng.random() < p else "fail" for _ in range(N))
        return {"judge": votes.most_common(1)[0][0], "votes": dict(votes), "cost": 0.01 * N}

    def prove(self) -> dict:
        return fixes._prove(self, {"fix_id": "x", "type": "ontology_page", "draft": ""}, {"sub_cause": "wrong_definition"})


@pytest.fixture(autouse=True)
def wired(monkeypatch):
    monkeypatch.setattr(fixes, "rerun", lambda ctx, *a, **k: ctx.rerun(ctx, *a, **k))
    monkeypatch.setattr(fixes, "activity", lambda *a, **k: None)
    monkeypatch.setattr(controls, "reruns_allowed", lambda *a: None)
    monkeypatch.setattr(fixes.privacy, "key", lambda q: q)


def _play(n, seed, draw) -> list[tuple[dict, Bench]]:
    out = []
    for i in range(n):
        rng = random.Random(seed + i)
        b = Bench(rng, *draw(rng))
        out.append((b.prove(), b))
    return out


def test_a_useless_fix_rarely_passes_its_proof():
    def draw(r):
        return [(p, p) for p in (r.uniform(0, 0.8) for _ in range(r.randint(1, 8)))], [(p, p) for p in (r.uniform(0.7, 1) for _ in range(12))]
    out = _play(size(1500), 10_000_000, draw)
    at_most("proof: useless fix passes", sum(p["status"] == "passed" for p, _ in out), len(out), 0.05)
    assert all(p["reason"] for p, _ in out if p["status"] != "passed")


def test_the_worst_case_for_a_useless_fix_is_still_within_the_limit():
    """Every question right half of the time: chance has the most room here, and one question, four and eight are tried."""
    for k in (1, 4, 8):
        out = _play(size(600), 11_000_000 + k * 100_000, lambda r, k=k: ([(0.5, 0.5)] * k, [(1, 1)]))
        at_most(f"proof: useless fix passes, {k} question(s) right half of the time", sum(p["status"] == "passed" for p, _ in out), len(out), 0.05)


@pytest.mark.parametrize("name,worse", [("one of twelve falls to 33%", [0.33]), ("one of twelve falls to 50%", [0.5]), ("two of twelve fall to 50%", [0.5] * 2), ("all twelve fall to 80%", [0.8] * 12)])
def test_partial_harm_rarely_passes(name, worse):
    """It passed in 27%, 55%, 31% and 31% of worlds when every question got three runs each way."""
    out = _play(size(60, 10_000), 15_000_000, lambda r: ([(0.0, 1.0)] * 4, [(1.0, p) for p in worse] + [(1.0, 1.0)] * (12 - len(worse))))
    at_most(f"proof: passes although {name}", sum(p["status"] == "passed" for p, _ in out), len(out), 0.05)
    assert "can pass unnoticed" in out[0][0]["caution"]


def test_a_fix_that_breaks_the_benchmark_does_not_pass():
    out = _play(size(300, 10_000), 12_000_000, lambda r: ([(0.0, 1.0)] * r.randint(2, 8), [(1.0, 1.0)] * 11 + [(1.0, 0.1)]))
    at_most("proof: a fix that breaks one of twelve benchmark questions passes", sum(p["status"] == "passed" for p, _ in out), len(out), 0.05)
    note("proof: a harmless good fix is stopped by the benchmark", *(lambda o: (sum(p["status"] != "passed" for p, _ in o), len(o)))(
        _play(size(300, 10_000), 13_000_000, lambda r: ([(0.0, 1.0)] * 4, [(p, p) for p in (r.uniform(0.7, 1) for _ in range(12))]))))


@pytest.mark.parametrize("k,before,after,least", [(1, 0.0, 1.0, 0.95), (1, 0.1, 0.9, 0.7), (4, 0.1, 0.9, 0.95), (8, 0.2, 0.7, 0.95), (4, 0.3, 0.6, 0.0)])
def test_a_good_fix_passes(k, before, after, least):
    out = _play(size(200, 10_000), 14_000_000, lambda r: ([(before, after)] * k, [(0.95, 0.95)] * 6))
    passed = sum(p["status"] == "passed" for p, _ in out)
    note(f"proof: power, {k} question(s), right {before:.0%} to {after:.0%}, {sum(b.calls for _, b in out) / len(out):.0f} runs on average", passed, len(out))
    assert passed / len(out) >= least


RIGHT = [(1.0, 1.0)] * 9


@pytest.mark.parametrize("name,bench,least", [("nothing varies", lambda r: RIGHT + [(1.0, 1.0)] * 3, 0.99), ("three answers of twelve vary", lambda r: RIGHT + [(p, p) for p in (r.uniform(0.7, 1) for _ in range(3))], 0.95),
                                              ("every answer varies a little", lambda r: [(p, p) for p in (r.uniform(0.9, 1) for _ in range(12))], 0.97),
                                              ("every answer varies a lot", lambda r: [(p, p) for p in (r.uniform(0.7, 1) for _ in range(12))], 0.85)])
def test_what_the_benchmark_check_costs_a_harmless_fix(name, bench, least):
    out = _play(size(150, 10_000), 16_000_000, lambda r: ([(0.0, 1.0)] * 4, bench(r)))
    runs = [b.calls - p["failing"]["looks"] * 4 * 2 * N for p, b in out]
    at_least(f"proof: a harmless good fix passes, {name}, {sum(runs) / len(runs):.0f} benchmark runs on average and {max(runs)} at most", sum(p["status"] == "passed" for p, _ in out), len(out), least)
    assert max(runs) <= fixes.MOST_SETS * N and not any(p["status"] == "inconclusive" and not p["reason"] for p, _ in out)


def test_harm_below_the_limit_of_what_the_runs_can_show_is_measured():
    """No limit is set: what the benchmark cannot see belongs in docs/statistics.md, next to what it can."""
    for name, bench in (("one of twelve falls to 70%", [(1.0, 0.7)] + [(1.0, 1.0)] * 11), ("all twelve fall to 90%", [(1.0, 0.9)] * 12)):
        out = _play(size(60, 10_000), 17_000_000, lambda r, bench=bench: ([(0.0, 1.0)] * 4, bench))
        note(f"proof: passes although {name}", sum(p["status"] == "passed" for p, _ in out), len(out))
        assert "less often can pass unnoticed" in out[0][0]["caution"]


def test_the_proof_says_what_is_missing():
    """More runs of the same kind where those would settle it, the questions left where the budget ran out, and a benchmark with nothing near the fix."""
    b = Bench(random.Random(3), [(0.4, 0.62)] * 4, [(1, 1)])
    p = b.prove()
    assert p["status"] == "inconclusive" and "more runs would settle it" in p["reason"]
    even = Script({"q": ([GOOD], [GOOD] * 2)}, failing=((2, 1, 0), (2, 1, 0))).prove()
    assert even["status"] == "inconclusive" and "would not change that" in even["reason"]
    assert "No question in it uses a source this case is about" in Bench(random.Random(1), [(0, 1)] * 3, [(1, 1)]).prove()["caution"]


def test_a_benchmark_cut_short_names_what_is_left(monkeypatch):
    b = Bench(random.Random(1), [(0, 1)] * 8, [(1, 1)] * 5)
    monkeypatch.setattr(controls, "reruns_allowed", lambda *a: "budget_spent" if b.calls >= 8 * 2 * N + 5 * N else None)
    p = b.prove()
    assert p["status"] == "inconclusive" and "budget_spent. 2 of 5 questions still have to be asked" in p["reason"]


def test_an_answer_nobody_can_read_proves_nothing():
    p = Bench(random.Random(1), [(0, 1)] * 3, unread=True).prove()
    assert p["status"] == "inconclusive" and not p["improved"] and "checked figure" in p["reason"]


def test_questions_that_no_longer_fail_prove_nothing():
    p = Bench(random.Random(1), [(1, 1)] * 3, [(1, 1)]).prove()
    assert p["status"] == "inconclusive" and "did not fail" in p["reason"] and p["benchmark"] is None


def test_no_benchmark_question_means_harm_is_not_ruled_out():
    p = Bench(random.Random(1), [(0, 1)] * 3).prove()
    assert p["status"] == "inconclusive" and p["improved"] and "harm is not ruled out" in p["reason"]


def test_one_clear_set_of_runs_is_enough_and_an_unclear_one_buys_more():
    clear = Bench(random.Random(1), [(0, 1)] * 8, [(1, 1)])
    assert clear.prove()["failing"]["looks"] == 1 and clear.calls == 8 * 2 * N + 2 * N        # a benchmark question that stays right is asked twice, with the fix only
    single = Bench(random.Random(1), [(0, 1)], [(1, 1)])
    p = single.prove()              # three runs each way are three in twenty by chance: not enough
    assert p["status"] == "passed" and p["failing"]["looks"] == 2 and p["failing"]["runs"] == {"before": [0, 6], "after": [6, 6]}


def test_when_reruns_are_stopped_halfway_the_proof_says_so(monkeypatch):
    monkeypatch.setattr(controls, "reruns_allowed", lambda *a: "budget_spent")
    p = Bench(random.Random(1), [(0, 1)], [(1, 1)]).prove()
    assert p["status"] == "inconclusive" and "budget_spent" in p["reason"] and p["failing"]["looks"] == 1


def test_the_looks_share_one_error_budget():
    assert sum(effect.LOOKS) <= 0.05 + 1e-12
    assert effect.proof_verdict([((0, 3), (3, 3))], 0)["verdict"] == "unclear" and stats.rose((0, 3), (3, 3)) == pytest.approx(0.05)


# ---- the benchmark, run by run ---------------------------------------------------------------------------
class Script(Bench):
    """Answers written down in advance: {question: (sets without the fix, sets with it)}, each set as passes, failures, unread."""

    def __init__(self, bench: dict, failing=((0, 3, 0), (3, 0, 0))):
        super().__init__(random.Random(0), [(0, 1)] * 2, [(1, 1)] * len(bench))
        self.sets = {f"b{i}": [list(side) for side in sets] for i, sets in enumerate(bench.values())}
        self.always, self.asked_for = failing, Counter()

    def rerun(self, ctx, question, expected, purpose, phase="", **kw):
        self.asked_for[question, phase] += 1
        p, f, u = self.always[phase == "after"] if question in self.failing else self.sets[question][phase == "after"].pop(0)
        return {"judge": "pass", "votes": {"pass": p, "fail": f, "unknown": u}, "cost": 0.0}


GOOD, LOST = (3, 0, 0), (0, 3, 0)


def test_only_the_runs_made_after_the_doubt_count_against_a_fix():
    """The first three runs with the fix all failed and the next twelve all passed: that was chance. They cannot convict the fix, but it
    takes that many good ones to clear it."""
    b = Script({"q": ([GOOD] * 4, [LOST] + [GOOD] * 4)})
    p = b.prove()
    assert p["status"] == "passed" and p["benchmark"]["asked_again"] == 1 and p["benchmark"]["regressions"] == p["benchmark"]["unclear"] == 0
    assert b.asked_for["b0", "after"] == 5 and b.asked_for["b0", "before"] == 4


def test_a_question_that_is_right_every_time_with_the_fix_is_not_asked_without_it():
    b = Script({"q": ([], [GOOD, GOOD])})
    p = b.prove()
    assert p["status"] == "passed" and not b.asked_for["b0", "before"] and p["questions"][-1]["before"] is None and p["benchmark"]["before_pass"] is None and p["benchmark"]["after_pass"] == 1


def test_a_benchmark_question_that_stays_unclear_stops_the_fix():
    some = (2, 1, 0)
    p = Script({"q": ([GOOD, some, GOOD, GOOD, some, GOOD, GOOD, some, GOOD, some], [LOST] + [some] * 10)}).prove()
    assert (p["status"], p["benchmark"]["unclear"], p["benchmark"]["regressions"]) == ("inconclusive", 1, 0) and "more runs did not settle it" in p["reason"]


def test_many_small_losses_together_stop_the_fix():
    """Each question loses one run of three, which says nothing about any of them. All twelve do."""
    p = Script({i: ([GOOD], [(2, 1, 0)] * 2) for i in range(12)}).prove()
    assert p["benchmark"]["asked_again"] == 12 and p["benchmark"]["regressions"] == 0 and p["benchmark"]["worse_overall"] and p["status"] == "failed"


def test_an_answer_nobody_could_read_is_no_success():
    p = Script({"q": ([GOOD], [GOOD])}, failing=((0, 3, 0), (0, 0, 3))).prove()
    assert p["status"] != "passed" and not p["improved"] and p["failing"]["runs"]["after"][0] == 0
