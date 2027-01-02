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
        real, count = db._run, [0]

        def write(sql, params, n=n, count=count, real=real):
            count[0] += not sql.lstrip().upper().startswith(("SELECT", "PRAGMA"))
            if count[0] > n:                # and every one after it, as when a process dies
                raise StoreUnavailable("injected", maybe_applied=False)
            return real(sql, params)
        db.WAITS = (0, 0)
        db._run = write
        try:
            step(db)
            failed = False
        except StoreUnavailable:
            failed = True
        db._run = real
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
        assert f["state"] == "awaiting_approval" and f["digest"] == approvals.digest(f) and "123-4567" not in f["title"] and logged(s, "fix.submitted") == 1, n
        assert "123-4567" not in str(s.select("intents")), "a step that is written down never holds a text"


def test_a_ruling_cut_short_and_given_again_is_one_ruling(bare, cfg, monkeypatch):
    monkeypatch.setattr(pipeline, "carry_on", lambda *a: "")
    bare.insert("fixes", {"fix_id": "f1", "case_id": "case_1", "type": "follow_up", "title": "t", "draft": "d", "target": "t", "state": "awaiting_approval", "created_at": util.iso()})
    for outcome, state in (("confirmed", "act"), ("closed_no_action", "close")):
        def step(s, outcome=outcome):
            pipeline.review(s, cfg, None, "case_1", WHO, outcome, WHY)
        for n, s in cut_short(bare, monkeypatch, step, lambda s: s.get("cases", "case_1")["state"] == "review" and step(s)):
            v = s.get("verdicts", "v1")
            assert s.get("cases", "case_1")["state"] == state and v["review_outcome"] == outcome and logged(s, "verdict.confirmed") == 1 and not logged(s, "verdict.reason_corrected"), (outcome, n)
            assert s.count("memory", {"kind": "absorbed"}) == (outcome == "confirmed")


def test_a_corrected_reason_takes_the_place_of_the_first(bare, cfg, monkeypatch):
    """The first click is cut short at every write, then the same person says the same with other words, and clicks once more."""
    from core import privacy
    monkeypatch.setattr(pipeline, "carry_on", lambda *a: "")
    second = "Checked again: the figure belongs to another table."
    step = lambda s, why=WHY: s.get("cases", "case_1")["state"] == "review" and pipeline.review(s, cfg, None, "case_1", WHO, "confirmed", why)  # noqa: E731
    judged = 0
    for n, s in cut_short(bare, monkeypatch, step, lambda s: None):
        first = s.get("verdicts", "v1")["review_reason"]
        again = s.get("cases", "case_1")["state"] == "review"
        step(s, second)
        note = s.get("verdicts", "v1")["review_reason"]
        assert privacy.note_texts(s, [note])[note] == (second if again else WHY) and logged(s, "verdict.confirmed") == 1, n
        swapped = s.select("activity_log", {"action": "verdict.reason_corrected"})
        assert [a["detail"] for a in swapped] == ([{"from": first, "reason": note}] if first and again else []), "both notes are named, and only when there were two"
        judged += len(swapped)
    assert judged > 3


def test_a_step_finished_after_somebody_changed_the_row_is_finished(bare, cfg, monkeypatch):
    """A table without a time of the last change: the state alone tells that the move was made."""
    bare.insert("fixes", {"fix_id": "f1", "case_id": "case_1", "type": "reply", "title": "t", "draft": "d", "target": "x", "state": "drafted", "created_at": util.iso()})
    for n, s in cut_short(bare, monkeypatch, lambda s: approvals.submit(s, cfg, None, "f1"), lambda s: None):
        moved = s.get("fixes", "f1")["state"] == "awaiting_approval"
        s.update("fixes", {"fix_id": "f1"}, {"mode": "auto"})
        intents.replay(s, "case_1")
        assert logged(s, "fix.submitted") == (1 if moved or s.get("fixes", "f1")["state"] == "awaiting_approval" else 0) and not s.count("intents", {"state": "open"}), n


def test_a_step_whose_row_went_elsewhere_is_not_finished(bare):
    """Rejected in the meantime: the log does not say that it was submitted."""
    bare.insert("fixes", {"fix_id": "f1", "case_id": "case_1", "type": "reply", "state": "rejected", "created_at": util.iso()})
    intents.begin(bare, "fix.submit", "case_1", "awaiting_approval", [{"do": "move", "table": "fixes", "where": {"fix_id": "f1", "state": "drafted"}, "values": {"state": "awaiting_approval"}}, intents.log(WHO, "fix.submitted", "f1")])
    assert intents.replay(bare, "case_1") == 1 and not logged(bare, "fix.submitted")


def test_a_proof_never_brings_back_a_fix_that_moved_on(world, monkeypatch):
    s, case = world.store, world.case_for("D2")
    s.insert("fixes", {"fix_id": "f9", "case_id": case["case_id"], "type": "agent_instruction", "title": "t", "target": "t", "draft": "d", "state": "drafted", "created_at": util.iso()})

    def taken_back(ctx, *a, **k):
        s.update("fixes", {"fix_id": "f9"}, {"state": "rejected", "reason": "withdrawn: the verdict was overturned"})
        return {"judge": "pass", "cost": 0.0}
    monkeypatch.setattr(fixes, "rerun", taken_back)
    fixes.prove(Ctx(s, effective(world.base, s), world.platform, s.get("cases", case["case_id"])), s.get("fixes", "f9"), {"sub_cause": "wrong_metric_definition"})
    f = s.get("fixes", "f9")
    assert f["state"] == "rejected" and not f["proof"] and not s.count("activity_log", {"action": "fix.proved", "subject": "f9"})


@pytest.fixture()
def shipped(bare):
    """A fix whose watch has ended with a clear result: it did harm."""
    bare.update("cases", {}, {"state": "learn", "updated_at": util.ago(days=20)})
    bare.insert("fixes", {"fix_id": "f1", "case_id": "case_1", "type": "ontology_page", "title": "t", "draft": "d", "target": "t", "state": "watching", "mode": "manual", "created_at": util.ago(days=21), "handed_off_at": util.ago(days=20),
                          "watch_until": util.ago(days=6), "watch_result": {"verdict": "harmed", "helped": False, "final": True}})
    return bare


def test_a_case_a_fix_reopened_is_in_the_log_before_the_fix_is_settled(shipped, cfg, monkeypatch):
    def step(s):
        try:
            fixes.watch(s, cfg, None)
        except fixes.WatchIncomplete:       # the store failed under one fix: the next run takes it up
            raise StoreUnavailable("injected") from None
    for n, s in cut_short(shipped, monkeypatch, step, step):
        assert (logged(s, "case.reopened"), s.get("cases", "case_1")["reopened"], s.get("fixes", "f1")["state"]) == (1, 1, "confirmed"), n


def test_a_fix_is_not_settled_when_its_case_was_not_reopened(shipped, cfg, monkeypatch):
    """Somebody else moved the case in that moment. The fix stays watched, the job ends red, and the next run does it."""
    from board import cases
    with monkeypatch.context() as patch:
        patch.setattr(cases, "reopen", lambda *a, **k: None)
        with pytest.raises(fixes.WatchIncomplete):
            fixes.watch(shipped, cfg, None)
        assert shipped.get("fixes", "f1")["state"] == "watching"
    fixes.watch(shipped, cfg, None)
    assert shipped.get("fixes", "f1")["state"] == "confirmed" and shipped.get("cases", "case_1")["state"] == "investigate"


def test_an_agents_record_is_read_again_after_a_ruling_and_after_two_minutes(store, cfg):
    put = lambda n: store.upsert("memory", {**learning._row("calibration", "verifier", {"n": n}, 0.0)})  # noqa: E731
    put(1)
    assert learning._record(store, "verifier") == {"n": 1}
    put(2)
    assert learning._record(store, "verifier") == {"n": 1}, "read once for a whole investigation"
    learning.recount(store)         # no ruling backs that row, so it goes
    assert learning._record(store, "verifier") is None
    put(3)
    of, at, held = learning._records.held
    learning._records.held = (of, at - 119, held)
    assert learning._record(store, "verifier") is None
    learning._records.held = (of, at - 121, held)
    assert learning._record(store, "verifier") == {"n": 3}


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


def test_a_note_handed_over_twice_is_the_same_words(store):
    from core import privacy
    note = privacy.staff_text(store, "case_1", WHO, WHY)
    other = privacy.staff_text(store, "case_1", WHO, "Something else was meant.")
    assert [privacy.same_words(store, note, x) for x in (note, other, WHY, f"  {WHY} ", "Something else was meant.", None)] == [True, False, True, True, False, False]
    assert not privacy.same_words(store, None, WHY)


def test_no_ruling_is_in_force_that_the_log_does_not_name(bare, cfg, monkeypatch):
    """Governance settles a definition. The row used to come first, and a stop between the two lost who decided, and why."""
    from core import review
    bare.update("cases", {}, {"cause": "org_disagrees"})
    rule = lambda s: review.rule_on_definition(s, cfg, "case_1", WHO, "Net revenue excludes refunds.", WHY)  # noqa: E731
    cuts = 0
    for n, s in cut_short(bare, monkeypatch, rule, lambda s: None):
        cuts += 1
        assert s.count("precedents", {"binding": True}) <= logged(s, "governance.decided")
        if not s.count("proposals", {"state": "proposed"}):
            rule(s)                     # the person presses again
        assert s.count("proposals", {"state": "proposed"}) == 1 and not s.count("precedents", {"binding": True, "state": "active"}), "one waits for an admin, and none is in force before that"
    assert cuts >= 4
    pid = rule(bare)
    said = bare.select("activity_log", {"action": "governance.decided"})[0]
    assert said["actor"] == WHO and bare.get("precedents", pid)["decision"] == said["detail"]["decision"]
    assert [bare.get("staff_notes", said["detail"][k])["text"] for k in ("decision", "reason")] == ["Net revenue excludes refunds.", WHY]
    bare.update("cases", {}, {"cause": "ai_wrong"})
    for case_id in ("case_1", "nobody"):
        with pytest.raises(ValueError, match="no contested definition"):
            review.rule_on_definition(bare, cfg, case_id, WHO, "Net revenue excludes refunds.", WHY)


def test_the_button_rules_by_the_step_that_logs_first(make_world):
    """The same through the app: where the log cannot be written, the click fails and nothing is asked for. Pressed again, one ruling waits."""
    from tests.control.people import GOV, Api
    s = make_world(investigate=True).store
    case, api, real = s.select("cases", {"cause": "org_disagrees"})[0]["case_id"], Api(s), s.insert
    press = lambda: api("POST", f"/contested/{case}/decide", "governance", GOV, {"decision": "Net revenue excludes refunds.", "reason": WHY})  # noqa: E731

    def no_log(table, rows):
        if table == "activity_log" and (rows if isinstance(rows, list) else [rows])[0]["action"] == "governance.decided":
            raise StoreUnavailable("gone")
        return real(table, rows)
    try:
        s.insert = no_log
        assert press().status_code >= 400 and not s.count("precedents", {"binding": True})
        s.insert = real
        pid = press().json()["precedent_id"]
        said = s.select("activity_log", {"action": "governance.decided"})
        assert [a["actor"] for a in said] == [GOV] and s.get("precedents", pid)["decision"] == said[0]["detail"]["decision"] and s.count("precedents", {"binding": True}) == 1
        assert press().status_code == 400 and s.count("proposals", {"state": "proposed", "kind": "metric_ruling"}) == 1, "one is waiting, and an admin decides on it first"
    finally:
        s.insert = real
        api.close()


def test_who_complained_does_not_rule(make_world):
    """The step itself looks at separation of duties, whoever calls it."""
    from core import duties, privacy, review
    w = make_world(investigate=True)
    case = w.store.select("cases", {"cause": "org_disagrees"})[0]
    w.store.update("turns_redacted", {"turn_id": case["turn_id"]}, {"person_hash": privacy.hash_person(WHO, w.base)})
    with pytest.raises(duties.NotAllowed, match="complaints"):
        review.rule_on_definition(w.store, w.base, case["case_id"], WHO, "Net revenue excludes refunds.", WHY)
    assert not w.store.count("precedents", {"binding": True}) and not w.store.count("activity_log", {"action": "governance.decided"})
