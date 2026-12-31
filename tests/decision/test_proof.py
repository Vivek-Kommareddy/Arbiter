"""What the proof by rerun says about a fix, against answers drawn with known odds (criterion 10).

The real `fixes._prove` runs. Only the platform's answers are replaced: each run of a question passes with that
question's true chance, with and without the fix."""
import random
from collections import Counter
from types import SimpleNamespace

import pytest

from core import controls, effect, fixes, stats
from tests.decision.worlds import at_most, note, size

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
        self.kept.update(values)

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


def test_a_fix_that_breaks_the_benchmark_does_not_pass():
    out = _play(size(300, 3_000), 12_000_000, lambda r: ([(0.0, 1.0)] * r.randint(2, 8), [(1.0, 1.0)] * 11 + [(1.0, 0.1)]))
    at_most("proof: a fix that breaks one of twelve benchmark questions passes", sum(p["status"] == "passed" for p, _ in out), len(out), 0.05)
    note("proof: a harmless good fix is stopped by the benchmark", *(lambda o: (sum(p["status"] != "passed" for p, _ in o), len(o)))(
        _play(size(300, 3_000), 13_000_000, lambda r: ([(0.0, 1.0)] * 4, [(p, p) for p in (r.uniform(0.7, 1) for _ in range(12))]))))


@pytest.mark.parametrize("k,before,after,least", [(1, 0.0, 1.0, 0.95), (1, 0.1, 0.9, 0.7), (4, 0.1, 0.9, 0.95), (8, 0.2, 0.7, 0.95), (4, 0.3, 0.6, 0.0)])
def test_a_good_fix_passes(k, before, after, least):
    out = _play(size(200, 2_000), 14_000_000, lambda r: ([(before, after)] * k, [(0.95, 0.95)] * 6))
    passed = sum(p["status"] == "passed" for p, _ in out)
    note(f"proof: power, {k} question(s), right {before:.0%} to {after:.0%}, {sum(b.calls for _, b in out) / len(out):.0f} runs on average", passed, len(out))
    assert passed / len(out) >= least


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
    assert clear.prove()["failing"]["looks"] == 1 and clear.calls == 8 * 2 * N + 2 * N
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
