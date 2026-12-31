"""A row and its entry in the log are one step, whichever write fails, and one ruling is one entry. The writes are cut short
one by one: the number of inputs is the number of writes of each step."""
import pytest

from agents.base import Ctx
from core import approvals, fixes, intents, learning, pipeline, recalls, util
from core.config import effective
from core.store import StoreUnavailable
from rules import precedents

WHO, WHY = "reviewer@example.invalid", "Checked against the certified source."


def cut_short(store, monkeypatch, step, finish, most=40):
    """Run `step` with its n-th write failing before it lands, for every n, on a copy each; then `finish`, and yield the store."""
    for n in range(most):
        db = store.__class__(":memory:")
        store._db.backup(db._db)
        real, count = db._write, [0]

        def write(sql, params, n=n, count=count, real=real):
            count[0] += 1
            if count[0] > n:                # and every one after it, as when a process dies
                raise StoreUnavailable("injected", maybe_applied=False)
            return real(sql, params)
        db.WAITS = (0, 0)
        db._write = write
        try:
            step(db)
            failed = False
        except StoreUnavailable:
            failed = True
        db._write = real
        if not failed and count[0] <= n:
            assert n > 1, "no write failed, so this proves nothing"
            return
        finish(db)
        yield n, db
    raise AssertionError("the step never ended")


@pytest.fixture()
def bare(store, cfg):
    store.insert("cases", {"case_id": "case_1", "turn_id": "t1", "turn_ids": ["t1"], "pattern_key": "p1", "domain": "finance", "state": "review", "cause": "ai_wrong", "sub_cause": "wrong_source",
                           "opened_at": util.iso(), "updated_at": util.iso(), "reopened": 0, "planted": False, "assets": [], "note": None})
    store.insert("turns", {"turn_id": "t1", "time": util.iso(), "question": "What was revenue?", "answer": "It was 5.", "status": "ok", "pattern_key": "p1"})
    store.insert("verdicts", {"verdict_id": "v1", "case_id": "case_1", "verdict": "ai_wrong", "sub_cause": "wrong_source", "confidence": 0.8, "rule": "some_rule", "superseded": False, "created_at": util.iso()})
    return store


def logged(store, action):
    return store.count("activity_log", {"action": action})


def test_a_precedent_is_recorded_with_its_entry(bare, cfg, monkeypatch):
    bare.update("verdicts", {}, {"reviewer": WHO, "review_outcome": "confirmed", "reviewed_at": util.iso()})
    bare.insert("precedents", {"precedent_id": "old", "pattern_key": "p1", "verdict": "data_wrong", "state": "active", "scope": "pattern", "cases": ["case_9"], "binding": False})
    step = lambda s: precedents.record(s, s.get("cases", "case_1"), s.get("verdicts", "v1"), "a decision")  # noqa: E731
    for n, s in cut_short(bare, monkeypatch, step, lambda s: (intents.replay(s, "case_1"), step(s))):
        active = s.select("precedents", {"state": "active"})
        assert [p["verdict"] for p in active] == ["ai_wrong"] and active[0]["supersedes"] == "old" and logged(s, "precedent.recorded") == 1, n


def test_what_is_learned_is_there_with_its_entry(bare, cfg, monkeypatch):
    bare.update("verdicts", {}, {"reviewer": WHO, "review_outcome": "confirmed", "reviewed_at": util.iso()})
    step = lambda s: learning.absorb(s, cfg, "case_1")  # noqa: E731
    for n, s in cut_short(bare, monkeypatch, step, lambda s: (intents.replay(s, "case_1"), step(s))):
        assert s.count("memory", {"kind": "absorbed"}) == 1 == logged(s, "memory.absorbed"), n


def test_a_draft_reaches_the_desk_with_its_entry(bare, cfg, monkeypatch):
    bare.insert("fixes", {"fix_id": "f1", "case_id": "case_1", "type": "data_incident", "title": "Call 555-123-4567", "draft": "Text", "target": "t", "state": "drafted", "created_at": util.iso()})
    step = lambda s: approvals.submit(s, cfg, None, "f1")  # noqa: E731
    for n, s in cut_short(bare, monkeypatch, step, lambda s: (intents.replay(s, "case_1"), s.get("fixes", "f1")["state"] == "drafted" and step(s))):
        f = s.get("fixes", "f1")
        assert f["state"] == "awaiting_approval" and f["digest"] == approvals.digest(f) and "555" not in f["title"] and logged(s, "fix.submitted") == 1, n
        assert "555" not in str(s.select("intents")), "a step that is written down never holds a text"


def test_a_ruling_cut_short_and_given_again_is_one_ruling(bare, cfg, monkeypatch):
    monkeypatch.setattr(pipeline, "carry_on", lambda *a: "")
    bare.insert("fixes", {"fix_id": "f1", "case_id": "case_1", "type": "follow_up", "title": "t", "draft": "d", "target": "t", "state": "awaiting_approval", "created_at": util.iso()})
    for outcome, state in (("confirmed", "act"), ("closed_no_action", "close")):
        def step(s, outcome=outcome):
            pipeline.review(s, cfg, None, "case_1", WHO, outcome, WHY)
        for n, s in cut_short(bare, monkeypatch, step, lambda s: s.get("cases", "case_1")["state"] == "review" and step(s)):
            v = s.get("verdicts", "v1")
            assert s.get("cases", "case_1")["state"] == state and v["review_outcome"] == outcome and logged(s, "verdict.confirmed") == 1, (outcome, n)
            assert s.count("memory", {"kind": "absorbed"}) == (outcome == "confirmed")


def test_a_second_ruling_is_a_second_entry(bare, cfg, monkeypatch):
    monkeypatch.setattr(pipeline, "carry_on", lambda *a: "")
    pipeline.review(bare, cfg, None, "case_1", WHO, "confirmed", WHY)
    bare.insert("fixes", {"fix_id": "f1", "case_id": "case_1", "type": "ontology_page", "title": "t", "draft": "d", "target": "t", "state": "rejected", "reason": "The wrong page.", "created_at": util.iso()})
    from board.cases import set_state
    set_state(bare, "case_1", "review", "arbiter", note="a drafted fix was rejected at the approval desk")
    pipeline.review(bare, cfg, None, "case_1", WHO, "confirmed", "Still right, and the draft was not.")
    case = bare.get("cases", "case_1")
    assert logged(bare, "verdict.confirmed") == 2 and case["state"] == "close" and not case["note"].startswith("closed by a reviewer without further action")
    assert learning.truth_for(bare, case) == ("ai_wrong:wrong_source", "reviewer"), "the draft was refused, not the cause"


def test_a_dismissal_is_kept_as_one(bare, cfg, monkeypatch):
    monkeypatch.setattr(pipeline, "carry_on", lambda *a: "")
    pipeline.review(bare, cfg, None, "case_1", WHO, "closed_no_action", WHY)
    assert bare.get("verdicts", "v1")["review_outcome"] == "closed_no_action" and learning.truth_for(bare, bare.get("cases", "case_1")) is None


def test_a_recall_taken_back_with_its_verdict_can_be_made_again(world):
    """The verdict was overturned and then put back: nobody was told, so whoever was given the wrong figure still has to be."""
    s, case = world.store, world.case_for("D1")
    world.approve_all(case["case_id"])
    first = s.select("recalls", {"case_id": case["case_id"]})
    assert first
    s.update("recalls", {"case_id": case["case_id"]}, {"state": "withdrawn"})
    again = recalls.sweep(s, world.cfg, world.platform, s.get("cases", case["case_id"]))
    assert {r["turn_id"] for r in again} == {r["turn_id"] for r in first}
    assert not recalls.sweep(s, world.cfg, world.platform, s.get("cases", case["case_id"])), "and only once"


def test_the_proof_sees_the_typed_change(world, monkeypatch):
    s, case, seen = world.store, world.case_for("D2"), []
    s.insert("fixes", {"fix_id": "f9", "case_id": case["case_id"], "type": "agent_instruction", "title": "t", "target": "t", "draft": "d", "patch": {"part": "measure", "to": "denial_rate"}, "state": "drafted", "created_at": util.iso()})
    monkeypatch.setattr(fixes, "rerun", lambda ctx, *a, candidate_fix=None, **k: seen.append(candidate_fix) or {"judge": "pass", "cost": 0.0})
    fixes.prove(Ctx(s, effective(world.base, s), world.platform, s.get("cases", case["case_id"])), s.get("fixes", "f9"), {"sub_cause": "wrong_metric_definition"})
    assert [c["patch"] for c in seen if c] and all(c["patch"] == {"part": "measure", "to": "denial_rate"} for c in seen if c)


@pytest.fixture()
def world(make_world):
    return make_world(reruns=True, outbound=True, investigate=True)


def test_a_case_remembers_who_asked_however_it_took_the_question_in(store, cfg):
    """Opened, joined and opened again: each writes its entry as part of a step, and each must leave the way back to the person."""
    from board import cases
    from core import privacy
    for i in range(3):
        store.insert("turns_redacted", {"turn_id": f"t{i}", "time": util.iso(), "person_hash": f"p_{i}", "question": "What was revenue?", "pattern_key": "revenue"})
    turn = lambda i: {**store.get("turns_redacted", f"t{i}"), "cited_assets": []}  # noqa: E731
    case_id, how = cases.open_case(store, turn(0), "thumb_down", cfg=cfg)
    assert how == "opened" and cases.open_case(store, turn(1), "thumb_down", cfg=cfg) == (case_id, "joined")
    cases.set_state(store, case_id, "close", "arbiter")
    cases.reopen(store, store.get("cases", case_id), "it failed again", "intake", {"turn_id": "t2"}, turn_id="t2")
    assert [[x["subject"] for x in privacy.asked_in(store, f"p_{i}")] for i in range(3)] == [[case_id]] * 3
