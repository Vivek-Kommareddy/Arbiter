"""What counts as the truth about a case (criterion 11): the latest ruling by a person, and nothing else. Time does not take
it back, and neither does a write that failed."""
import itertools
import random
from collections import Counter
from datetime import datetime, timedelta, timezone

import pytest

from board.cases import set_state
from core import evals, fixes, learning, pipeline, privacy, reasoning, util
from intake import pipeline as intake
from core.config import Config
from core.platform import Asked
from core.store import SqliteStore
from tests.decision.worlds import size

START = datetime(2026, 5, 1, tzinfo=timezone.utc)
VERDICTS = [("ai_wrong", "wrong_source"), ("ai_wrong", "wrong_filter"), ("data_wrong", None), ("belief_wrong", None), ("org_disagrees", None), ("unresolved", None)]
WHY = "Checked against the source."


def _somebody(n=itertools.count(1)):
    """Every ruling is by another person: nobody judges a case twice (core/duties.py)."""
    return f"r{next(n)}@example.invalid"


class Desk:
    """A few cases that people rule on in a random order, through the real review, second look, watch and nightly code.
    `truth` is kept beside it by the plain rule: what a person said last."""

    def __init__(self, seed: int, mp, cases: int = 3, quarters: bool = False):
        self.quarters = quarters
        self.rng, self.mp, self.clock = random.Random(seed), mp, START
        self.store, self.cfg = SqliteStore(":memory:"), Config.load()
        self.store.ensure_schema()
        self.truth: dict[str, str | None] = {}
        self.checked = {f"c{i}": self.rng.random() < 0.5 for i in range(cases)}
        self.expired: set[str] = set()      # their evidence was removed before the last ruling on them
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
        self.expired.discard(cid)
        self.store.delete("findings", {"case_id": cid})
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
        return None if verdict == "unresolved" and (not self.checked[cid] or cid in self.expired) else reasoning.hypothesis_of(verdict, sub)

    def quarter(self):
        """Three months pass: the turns, findings and messages go, and the nightly jobs run. No person said anything."""
        learning.sweep(self.store, self.cfg)
        evals.freeze(self.store, self.cfg)
        labels = {i["item_id"]: i["label"] for i in self.store.select("eval_set")}
        before = self.memory()
        for days in (60, 20, 20):           # evidence goes in pieces: older parts before newer ones
            self.clock += timedelta(days=days, minutes=self.rng.randint(0, 2000))
            self.mp.setattr(util, "_NOW_OVERRIDE", self.clock)
            intake.retention(self.store, self.cfg)
            assert learning.sweep(self.store, self.cfg)["absorbed"] == 0         # nothing is learned twice either
            evals.freeze(self.store, self.cfg)
            assert same(before, self.memory()) and {i["item_id"]: i["label"] for i in self.store.select("eval_set")} == labels
        assert not self.store.count("findings") and not self.store.count("turns")
        self.expired = {c for c in self.checked if c not in labels}

    def current(self, cid):
        from core import approvals
        return approvals.current_verdict(self.store, cid)

    def step(self):
        self.tick()
        cid = self.rng.choice(sorted(self.checked))
        now, state = self.current(cid), self.case(cid)["state"]
        draft = self.store.select("fixes", {"case_id": cid, "fix_id": f"draft-{cid}-{now['verdict_id']}"})
        act = self.rng.choice(["confirm", "overturn", "dismiss"] + ["refuse"] * (not draft) if state == "review" else ["agree", "disagree", "helped", "harmed", "harmed", "sweep", "again"])
        if self.quarters and self.rng.random() < 0.15:
            act = "quarter"
        if act == "confirm":
            pipeline.review(self.store, self.cfg, None, cid, _somebody(), "confirmed", WHY)
            self.truth[cid] = self.known(cid, now["verdict"], now["sub_cause"])          # a refused draft beside it says nothing about the cause
            assert self.current(cid)["review_outcome"] == "confirmed"
        elif act == "quarter":
            self.quarter()
        elif act == "refuse":
            self.store.insert("fixes", {"fix_id": f"draft-{cid}-{now['verdict_id']}", "case_id": cid, "type": "ontology_page", "state": "rejected", "reason": "It names the wrong page.", "mode": "manual", "created_at": util.iso()})
        elif act in ("overturn", "disagree"):
            verdict, sub = self.rng.choice([v for v in VERDICTS if v != (now["verdict"], now["sub_cause"])])
            if act == "overturn":
                pipeline.review(self.store, self.cfg, None, cid, _somebody(), "overturned", WHY, verdict, sub)
            else:
                pipeline.second_look(self.store, self.cfg, cid, _somebody(), False, WHY, verdict, sub)
            self.truth[cid] = self.known(cid, verdict, sub)
        elif act == "dismiss":
            pipeline.review(self.store, self.cfg, None, cid, _somebody(), "closed_no_action", WHY)
            self.truth[cid] = None
        elif act == "agree":
            pipeline.second_look(self.store, self.cfg, cid, _somebody(), True, WHY)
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
            evals.freeze(desk.store, desk.cfg)
            desk.check()
        seen.update(path)
        paths.add(tuple(path))
        steps += len(path)
        kept = desk.memory()
        learning.rebuild(desk.store, desk.cfg)
        assert same(kept, desk.memory()), f"seed {seed}: counting step by step differs from counting afresh"
    print(f"labels: {n} random sequences, {len(paths)} different orders of rulings, {steps} steps checked; {dict(seen)}")
    assert set(seen) == {"confirm", "overturn", "dismiss", "refuse", "agree", "disagree", "helped", "harmed", "sweep", "again"}


def test_time_alone_unlearns_nothing(monkeypatch):
    """The same random rulings with quarters passing in between, at the end of which all evidence is gone. Nothing a person
    said is forgotten, and a memory built afresh still knows every cause."""
    n, seen = size(60, 2_000), Counter()
    for seed in [91, *range(n)]:            # 91: "we cannot tell" about expired evidence, then a new investigation that finds the figure right
        desk = Desk(500_000 + seed, monkeypatch, quarters=True)
        for _ in range(12):
            seen[desk.step()] += 1
            desk.check()
        want = learning.load(desk.store)["prior"]
        learning.rebuild(desk.store, desk.cfg)
        assert learning.load(desk.store)["prior"] == want, f"seed {seed}"
    print(f"labels: {n} random sequences in which evidence expires, {seen['quarter']} quarters passed; {dict(seen)}")
    assert seen["quarter"] > n / 2


def test_a_write_that_fails_while_a_ruling_is_learned_is_repaired_by_the_next_run(make_world):
    """Every write of `absorb` fails in turn, for a ruling learned, one changed and one taken back. The retry gives the clean result."""
    w = make_world(investigate=True)
    store, cfg = w.store, w.cfg
    ids = [c["case_id"] for c in store.select("cases") if not c["planted"] and w.verdict(c["case_id"])][:4]
    for cid in ids:
        store.update("verdicts", {"verdict_id": w.verdict(cid)["verdict_id"]}, {"reviewer": _somebody(), "review_outcome": "confirmed", "reviewed_at": util.iso()})
        if cid != ids[-1]:
            learning.absorb(store, cfg, cid)
    snap = lambda: {m["memory_id"]: m["value"] for m in store.select("memory")}  # noqa: E731
    real, broken = {n: getattr(store, n) for n in ("insert", "insert_absent", "update", "upsert", "delete")}, 0
    changes = [(ids[-1], {}), (ids[0], {"verdict": "data_wrong", "sub_cause": None, "reviewed_at": util.ago(minutes=-1)}), (ids[1], {"review_outcome": "closed_no_action"})]
    for cid, change in changes:
        start, vid = store.select("memory"), w.verdict(cid)["verdict_id"]
        if change:
            store.update("verdicts", {"verdict_id": vid}, change)
        learning.absorb(store, cfg, cid)
        want, k = snap(), 0
        while True:
            store.delete("memory", {"memory_id": ("!=", "")})
            store.insert("memory", start)
            count, k = [0], k + 1

            def failing(name):
                def write(table, *a, **kw):
                    count[0] += table == "memory"
                    if table == "memory" and count[0] == k:
                        raise OSError("the warehouse went away")
                    return real[name](table, *a, **kw)
                return write
            for name in real:
                setattr(store, name, failing(name))
            try:
                learning.absorb(store, cfg, cid)
                stopped = False
            except OSError:
                stopped = True
            for name in real:
                setattr(store, name, real[name])
            if not stopped:
                break
            broken += 1
            learning.absorb(store, cfg, cid)
            assert same(want, snap()), f"write {k} failed"
        assert same(want, snap()) and learning.recount(store) == 0
    assert broken >= 12


# ---- the same rules, one at a time ------------------------------------------------------------------
@pytest.fixture()
def desk(monkeypatch):
    d = Desk(1, monkeypatch, cases=1)
    d.store.delete("verdicts", {"case_id": "c0"})
    pipeline._write_verdict(d.store, d.case("c0"), {"verdict": "ai_wrong", "sub_cause": "wrong_source", "confidence": 0.8, "rule": "some_rule", "needs_review": True})
    d.tick()
    return d


def test_a_dismissed_case_teaches_nothing_and_leaves_no_precedent(desk):
    pipeline.review(desk.store, desk.cfg, None, "c0", _somebody(), "closed_no_action", WHY)
    assert learning.truth_for(desk.store, desk.case("c0")) is None and not learning.load(desk.store)["prior"]
    assert not desk.store.select("precedents") and evals.freeze(desk.store, desk.cfg)["size"] == 0
    desk.tick()
    pipeline.second_look(desk.store, desk.cfg, "c0", _somebody(), True, WHY)        # somebody did look after all, and said so
    assert learning.truth_for(desk.store, desk.case("c0")) == ("ai_wrong:wrong_source", "reviewer")


def test_a_confirmation_beside_a_refused_draft_is_kept_as_it_was_given(desk):
    """The person named the cause, so it is learned. Rows from before core/review.py told the two apart are not clear: nothing
    is learned from those, and nothing about them is rewritten."""
    desk.store.insert("fixes", {"fix_id": "x", "case_id": "c0", "type": "ontology_page", "state": "rejected", "reason": "Right cause, but the wrong page.", "mode": "manual", "created_at": util.iso()})
    pipeline.review(desk.store, desk.cfg, None, "c0", _somebody(), "confirmed", WHY)
    v = desk.current("c0")
    assert (v["review_outcome"], privacy.note_texts(desk.store, [v["review_reason"]])[v["review_reason"]]) == ("confirmed", WHY) and learning.truth_for(desk.store, desk.case("c0")) == ("ai_wrong:wrong_source", "reviewer") and learning.load(desk.store)["prior"]
    desk.store.update("cases", {"case_id": "c0"}, {"note": "closed by a reviewer without further action"})          # as older code closed it
    learning.absorb(desk.store, desk.cfg, "c0")
    assert learning.truth_for(desk.store, desk.case("c0")) is None and not learning.load(desk.store)["prior"]
    desk.store.update("cases", {"case_id": "c0"}, {"note": "something else happened since"})
    assert learning.truth_for(desk.store, desk.case("c0")) is None and desk.store.count("activity_log", {"action": learning.UNCLEAR}) == 1
    desk.tick()
    pipeline.second_look(desk.store, desk.cfg, "c0", _somebody(), True, WHY)
    assert learning.truth_for(desk.store, desk.case("c0")) == ("ai_wrong:wrong_source", "reviewer")


def test_a_ruling_changed_after_the_evidence_expired_keeps_what_was_seen(desk):
    """The person changes their mind months later. The label follows, and the lesson still carries the signature of the case."""
    pipeline.review(desk.store, desk.cfg, None, "c0", _somebody(), "confirmed", WHY)
    seen = learning._get(desk.store, "absorbed", "c0", None)
    evidence = desk.store.select("eval_set") or (evals.freeze(desk.store, desk.cfg), desk.store.select("eval_set"))[1]
    desk.quarter()
    desk.tick()
    pipeline.second_look(desk.store, desk.cfg, "c0", _somebody(), False, WHY, "data_wrong", None)
    now, item = learning._get(desk.store, "absorbed", "c0", None), (evals.freeze(desk.store, desk.cfg), desk.store.get("eval_set", "c0"))[1]
    assert seen["outcomes"] and now["outcomes"] == seen["outcomes"] and now["truth"] == "data_wrong"
    assert now["lesson"] == [learning.signature(seen["outcomes"]), "some_rule", "ai_wrong:wrong_source"] and learning.lesson_for(desk.store, seen["outcomes"], "ai_wrong:wrong_source")
    assert item["label"] == "data_wrong" and item["findings"] == evidence[0]["findings"] != []
    n = learning._get(desk.store, "calibration", "verifier", {"n": 0, "hits": 0})
    learning.rebuild(desk.store, desk.cfg)          # nothing is left but the frozen copy, and that is enough
    assert learning._get(desk.store, "calibration", "verifier", None)["n"] == n["n"] == 1


def test_a_verdict_that_could_not_tell_is_not_remembered_as_nobody_at_fault(desk):
    """`unresolved` is what the rules say when they cannot tell. "Nobody was at fault" is a finding about the case."""
    desk.store.update("verdicts", {"case_id": "c0"}, {"verdict": "unresolved", "sub_cause": None, "rule": "none"})
    pipeline.review(desk.store, desk.cfg, None, "c0", _somebody(), "overturned", WHY, "data_wrong", None)
    seen, lesson = learning._get(desk.store, "absorbed", "c0", None), desk.store.select("memory", {"kind": "lesson"})[0]["value"]
    assert (lesson["said"], lesson["truth"]) == ("unresolved", "data_wrong") and learning.load(desk.store)["prior"]["*"] == {"data_wrong": 1}
    assert learning.lesson_for(desk.store, seen["outcomes"], "unresolved") and learning.lesson_for(desk.store, seen["outcomes"], "no_fault") is None
    item = {"item_id": "i", "case_id": "i", "label": "data_wrong", "findings": [], "precedents": []}
    assert evals.score([item])["decided_as"] == {"i": ["unresolved", True]} and evals.score([item])["wrong"][0]["got"] == "unresolved"


def test_a_fix_that_helped_confirms_the_fix_and_not_the_cause(desk):
    desk.store.update("cases", {"case_id": "c0"}, {"state": "learn"})
    desk.store.insert("fixes", {"fix_id": "x", "case_id": "c0", "type": "ontology_page", "state": "confirmed", "handed_off_at": util.ago(days=14), "watch_result": {"helped": True, "final": True}})
    assert learning.truth_for(desk.store, desk.case("c0")) is None and learning.absorb(desk.store, desk.cfg, "c0") is None
    assert evals.freeze(desk.store, desk.cfg)["size"] == 0


def test_an_overturned_verdict_takes_back_what_the_first_ruling_taught(desk):
    pipeline.review(desk.store, desk.cfg, None, "c0", _somebody(), "confirmed", WHY)
    assert learning.load(desk.store)["prior"]["*"] == {"ai_wrong:wrong_source": 1} and desk.store.select("precedents")[0]["state"] == "active"
    desk.tick()
    pipeline.second_look(desk.store, desk.cfg, "c0", _somebody(), False, WHY, "data_wrong", None)
    assert learning.load(desk.store)["prior"]["*"] == {"data_wrong": 1} and desk.store.select("precedents")[0]["state"] == "retired"
    assert evals.freeze(desk.store, desk.cfg)["size"] == 1 and desk.store.select("eval_set")[0]["label"] == "data_wrong"
    lesson = desk.store.select("memory", {"kind": "lesson"})[0]["value"]
    assert (lesson["said"], lesson["truth"], lesson["cases"]) == ("ai_wrong:wrong_source", "data_wrong", ["c0"])
    desk.checked["c0"] = False
    desk.store.delete("findings", {"claim": "answer_correct"})
    desk.tick()
    pipeline.second_look(desk.store, desk.cfg, "c0", _somebody(), False, "Nobody can say which.", "unresolved", None)
    assert {m["kind"] for m in desk.store.select("memory")} <= {"calibration"} and not learning.load(desk.store)["prior"]
    assert evals.freeze(desk.store, desk.cfg)["removed"] == 1 and desk.store.count("eval_set") == 0


def test_memory_counted_from_fixes_by_older_code_is_dropped_on_upgrade(desk):
    desk.store.update("cases", {"case_id": "c0"}, {"state": "learn"})
    learning._put(desk.store, "prior", "*", {"ai_wrong:wrong_source": 40}, 40)
    learning._put(desk.store, "absorbed", "c0", {"truth": "ai_wrong:wrong_source", "domain": "claims", "outcomes": {}, "agents": {}}, 1)
    desk.store.update_setting("memory.version", lambda _: 2, "older code")
    assert learning.upgrade(desk.store, desk.cfg) == 0 and not learning.load(desk.store)["prior"]
