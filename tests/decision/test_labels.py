"""What counts as the truth about a case (criterion 11): the latest ruling by a person, and nothing else."""
import random
from collections import Counter
from datetime import datetime, timedelta, timezone

import pytest

from board.cases import set_state
from core import evals, fixes, learning, pipeline, reasoning, util
from core.config import Config
from core.platform import Asked
from core.store import SqliteStore
from rules import precedents
from tests.decision.worlds import size

START = datetime(2026, 5, 1, tzinfo=timezone.utc)
VERDICTS = [("ai_wrong", "wrong_source"), ("ai_wrong", "wrong_filter"), ("data_wrong", None), ("belief_wrong", None), ("org_disagrees", None), ("unresolved", None)]
WHO, WHY = "r@example.invalid", "Checked against the source."


class Desk:
    """A few cases that people rule on in a random order, through the real review, second look, watch and nightly code.
    `truth` is kept beside it by the plain rule: what a person said last."""

    def __init__(self, seed: int, mp, cases: int = 3):
        self.rng, self.mp, self.clock = random.Random(seed), mp, START
        self.store, self.cfg = SqliteStore(":memory:"), Config.load()
        self.store.ensure_schema()
        self.truth: dict[str, str | None] = {}
        self.checked = {f"c{i}": self.rng.random() < 0.5 for i in range(cases)}
        mp.setattr(pipeline, "carry_on", self.carry_on)
        mp.setattr("core.benchmark.add", lambda *a, **k: None)
        mp.setattr(pipeline, "asked", lambda store, platform, turn: Asked(turn["question"]))
        for i, cid in enumerate(self.checked):
            self.tick()
            self.store.insert("turns", {"turn_id": f"t{i}", "time": util.iso(), "question": "q", "answer": "It was 5.", "status": "ok", "pattern_key": f"p{i}"})
            self.store.insert("cases", {"case_id": cid, "turn_id": f"t{i}", "turn_ids": [f"t{i}"], "pattern_key": f"p{i}", "domain": self.rng.choice(["claims", "finance"]), "trigger": "thumb_down",
                                        "state": "verdict", "opened_at": util.iso(), "reopened": 0, "planted": False, "assets": []})
            self.investigate(cid)

    def tick(self):
        self.clock += timedelta(minutes=self.rng.randint(1, 600))
        self.mp.setattr(util, "_NOW_OVERRIDE", self.clock)

    def case(self, cid):
        return self.store.get("cases", cid)

    def investigate(self, cid):
        """The agents post and the rules decide: a verdict nobody has read."""
        for claim in ["answer_correct" if self.checked[cid] else "answer_incorrect"] + self.rng.sample(["source_healthy", "dual_definition"], 1):
            self.store.insert("findings", {"finding_id": util.new_id("f"), "case_id": cid, "agent": "verifier", "claim": claim, "value": {"verified_value": 5.0}, "confidence": 0.9, "created_at": util.iso()})
        verdict, sub = self.rng.choice(VERDICTS)
        pipeline._write_verdict(self.store, self.case(cid), {"verdict": verdict, "sub_cause": sub, "confidence": 0.8, "rule": "some_rule", "needs_review": True})
        set_state(self.store, cid, "review", "arbiter", note=None)

    def carry_on(self, store, cfg, platform, cid):
        self.tick()
        pipeline._learn(store, cfg, platform, self.case(cid))
        set_state(store, cid, "learn", "arbiter")
        return "learn"

    def known(self, cid, verdict, sub):
        """A person's "we cannot tell" settles a case only where the figure itself was checked and right."""
        return None if verdict == "unresolved" and not self.checked[cid] else reasoning.hypothesis_of(verdict, sub)

    def current(self, cid):
        from core import approvals
        return approvals.current_verdict(self.store, cid)

    def step(self):
        self.tick()
        cid = self.rng.choice(sorted(self.checked))
        now, state = self.current(cid), self.case(cid)["state"]
        act = self.rng.choice(["confirm", "overturn", "dismiss"] if state == "review" else ["agree", "disagree", "helped", "harmed", "harmed", "sweep", "again"])
        if act == "confirm":
            pipeline.review(self.store, self.cfg, None, cid, WHO, "confirmed", WHY)
            self.truth[cid] = self.known(cid, now["verdict"], now["sub_cause"])
        elif act in ("overturn", "disagree"):
            verdict, sub = self.rng.choice(VERDICTS)
            if act == "overturn":
                pipeline.review(self.store, self.cfg, None, cid, WHO, "overturned", WHY, verdict, sub)
            else:
                pipeline.second_look(self.store, self.cfg, cid, WHO, False, WHY, verdict, sub)
            self.truth[cid] = self.known(cid, verdict, sub)
        elif act == "dismiss":
            pipeline.review(self.store, self.cfg, None, cid, WHO, "closed_no_action", WHY)
            self.truth[cid] = None
        elif act == "agree":
            pipeline.second_look(self.store, self.cfg, cid, WHO, True, WHY)
            self.truth[cid] = self.known(cid, now["verdict"], now["sub_cause"])
        elif act in ("helped", "harmed"):       # the watch of a shipped fix ends: this must teach nothing about the cause
            helped = act == "helped"
            self.store.insert("fixes", {"fix_id": util.new_id("fix"), "case_id": cid, "type": "ontology_page", "state": "watching", "mode": "manual",
                                        "created_at": util.ago(days=15), "handed_off_at": util.ago(days=14), "watch_until": util.ago(minutes=1)})
            self.mp.setattr(fixes, "_measure", lambda *a, **k: {"verdict": act, "helped": helped, "final": True, "look": 1})
            out = fixes.watch(self.store, self.cfg, None)
            assert out[-1]["helped"] is helped
            if self.case(cid)["state"] == "investigate":
                self.tick()
                self.investigate(cid)
        elif act == "again":
            learning.absorb(self.store, self.cfg, cid)
        else:
            learning.sweep(self.store, self.cfg)
        return act

    def check(self):
        held = {m["scope"]: m["value"] for m in self.store.select("memory", {"kind": "absorbed"})}
        want = {c: t for c, t in self.truth.items() if t}
        assert {c: v["truth"] for c, v in held.items()} == want
        assert learning.load(self.store)["prior"].get("*", {}) == dict(Counter(want.values()))
        for cid in self.checked:
            read = learning.truth_for(self.store, self.case(cid))
            assert read is None or read == (want.get(cid), "reviewer")
            if self.case(cid)["state"] == "learn" and want.get(cid):
                assert read
        for p in self.store.select("precedents", {"state": "active"}):
            for cid in p["cases"]:
                assert cid not in want or reasoning.hypothesis_of(p["verdict"], p["sub_cause"]) == want[cid]
                assert cid not in self.truth or want.get(cid) or self.current(cid)["review_outcome"] is None

    def memory(self):
        return {m["memory_id"]: m["value"] for m in self.store.select("memory")}


def same(a, b):
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(same(a[k], b[k]) for k in a)
    return a == pytest.approx(b, abs=1e-4) if isinstance(a, float) else a == b


def test_the_latest_ruling_by_a_person_always_wins(monkeypatch):
    n, steps, seen, paths = size(120, 6_000), 0, Counter(), set()
    for seed in range(n):
        desk, path = Desk(seed, monkeypatch), []
        for _ in range(12):
            path.append(desk.step())
            desk.check()
        seen.update(path)
        paths.add(tuple(path))
        steps += len(path)
        kept = desk.memory()
        learning.rebuild(desk.store, desk.cfg)
        assert same(kept, desk.memory()), f"seed {seed}: counting step by step differs from counting afresh"
    print(f"labels: {n} random sequences, {len(paths)} different orders of rulings, {steps} steps checked; {dict(seen)}")
    assert set(seen) == {"confirm", "overturn", "dismiss", "agree", "disagree", "helped", "harmed", "sweep", "again"}


# ---- the same rules, one at a time ------------------------------------------------------------------
@pytest.fixture()
def desk(monkeypatch):
    d = Desk(1, monkeypatch, cases=1)
    d.store.delete("verdicts", {"case_id": "c0"})
    pipeline._write_verdict(d.store, d.case("c0"), {"verdict": "ai_wrong", "sub_cause": "wrong_source", "confidence": 0.8, "rule": "some_rule", "needs_review": True})
    d.tick()
    return d


def test_a_dismissed_case_teaches_nothing_and_leaves_no_precedent(desk):
    pipeline.review(desk.store, desk.cfg, None, "c0", WHO, "closed_no_action", WHY)
    assert learning.truth_for(desk.store, desk.case("c0")) is None and not learning.load(desk.store)["prior"]
    assert not desk.store.select("precedents") and evals.freeze(desk.store, desk.cfg)["size"] == 0
    desk.tick()
    pipeline.second_look(desk.store, desk.cfg, "c0", WHO, True, WHY)        # somebody did look after all, and said so
    assert learning.truth_for(desk.store, desk.case("c0")) == ("ai_wrong:wrong_source", "reviewer")


def test_a_fix_that_helped_confirms_the_fix_and_not_the_cause(desk):
    desk.store.update("cases", {"case_id": "c0"}, {"state": "learn"})
    desk.store.insert("fixes", {"fix_id": "x", "case_id": "c0", "type": "ontology_page", "state": "confirmed", "handed_off_at": util.ago(days=14), "watch_result": {"helped": True, "final": True}})
    assert learning.truth_for(desk.store, desk.case("c0")) is None and learning.absorb(desk.store, desk.cfg, "c0") is None
    assert evals.freeze(desk.store, desk.cfg)["size"] == 0


def test_an_overturned_verdict_takes_back_what_the_first_ruling_taught(desk):
    pipeline.review(desk.store, desk.cfg, None, "c0", WHO, "confirmed", WHY)
    assert learning.load(desk.store)["prior"]["*"] == {"ai_wrong:wrong_source": 1} and desk.store.select("precedents")[0]["state"] == "active"
    desk.tick()
    pipeline.second_look(desk.store, desk.cfg, "c0", WHO, False, WHY, "data_wrong", None)
    assert learning.load(desk.store)["prior"]["*"] == {"data_wrong": 1} and desk.store.select("precedents")[0]["state"] == "withdrawn"
    assert evals.freeze(desk.store, desk.cfg)["size"] == 1 and desk.store.select("eval_set")[0]["label"] == "data_wrong"
    lesson = desk.store.select("memory", {"kind": "lesson"})[0]["value"]
    assert (lesson["said"], lesson["truth"], lesson["cases"]) == ("ai_wrong:wrong_source", "data_wrong", ["c0"])
    desk.checked["c0"] = False
    desk.store.delete("findings", {"claim": "answer_correct"})
    desk.tick()
    pipeline.second_look(desk.store, desk.cfg, "c0", WHO, False, "Nobody can say which.", "unresolved", None)
    assert {m["kind"] for m in desk.store.select("memory")} <= {"calibration"} and not learning.load(desk.store)["prior"]
    assert evals.freeze(desk.store, desk.cfg)["removed"] == 1 and desk.store.count("eval_set") == 0


def test_memory_counted_from_fixes_by_older_code_is_dropped_on_upgrade(desk):
    desk.store.update("cases", {"case_id": "c0"}, {"state": "learn"})
    learning._put(desk.store, "prior", "*", {"ai_wrong:wrong_source": 40}, 40)
    learning._put(desk.store, "absorbed", "c0", {"truth": "ai_wrong:wrong_source", "domain": "claims", "outcomes": {}, "agents": {}}, 1)
    desk.store.update_setting("memory.version", lambda _: 2, "older code")
    assert learning.upgrade(desk.store, desk.cfg) == 0 and not learning.load(desk.store)["prior"]
