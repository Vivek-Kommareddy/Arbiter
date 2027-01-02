"""What is left over when work stops half way, comes late or comes out different each time: on the desk, in the proof, in the watch,
in the line, and in what is removed of a person."""
import json

import pytest

from core import approvals, benchmark, certified, controls, effect, erasure, intents, pipeline, privacy, queue, util
from core.config import Config
from core.log import setting
from core.store import WriteConflict
from tests.behaviour.desk import WHO, WHY, Board
from tests.behaviour.test_desk import approved, decide, failing, release, waiting
from tests.behaviour.test_erased import ANN, BOB, asked_by
from tests.behaviour.test_measured import OWN, F, Lab, P, Watched


# ---- the desk ------------------------------------------------------------------------------------------------------------------
def test_a_draft_that_was_being_put_on_the_desk_is_there_when_somebody_decides():
    b = Board()
    fix = b.fix(b.case("act"), state="drafted")
    values = {"state": "awaiting_approval", "mode": "manual", "digest": approvals.digest(fix)}
    intents.begin(b.store, "fix.submit", fix["case_id"], None, [{"do": "move", "table": "fixes", "where": {"fix_id": fix["fix_id"], "state": "drafted"}, "values": values}])
    assert decide(b, fix)["state"] == "approved" and not b.store.count("intents", {"state": "open"})


def test_only_an_approved_fix_is_sent():
    for state in ("awaiting_approval", "sending", "watching", "rejected"):
        b = Board(outbound=True)
        fix = b.fix(b.case("act"), state=state)
        assert approvals.handoff(b.store, b.cfg, b.target, fix["fix_id"])["state"] == state and b.target.sent == [] and not b.log("fix.not_sent")


def test_an_approval_from_before_decisions_were_announced_counts():
    """Older logs hold the decision alone, without the entry that came before it."""
    b, _, fix = approved()
    b.store._db.execute("DELETE FROM activity_log WHERE action = 'fix.deciding'")
    assert release(b) == 1 and len(b.target.sent) == 1


def test_a_fix_sent_again_starts_its_time_anew():
    """A send cut short after a second try is found again only when the time of the first one is forgotten."""
    b, _, fix = waiting()
    b.store.update("fixes", {"fix_id": fix["fix_id"]}, {"state": "failed", "handoff_ref": "interrupted", "undo": {"sending_since": util.iso(), "handoff_tries": 2, "kept": 1}})
    out = approvals.retry_handoff(b.store, b.cfg, b.target, fix["fix_id"], WHO)
    assert out["state"] == "approved" and out["undo"] == {"handoff_tries": 0, "kept": 1}
    b, _, fix = failing(TimeoutError())
    assert b.get(fix)["state"] == "check_at_target" and release(b) == 0 and len(b.target.sent) == 1


def test_of_two_workers_that_see_an_approved_fix_one_sends_it(monkeypatch):
    """Both have read it as approved; the other is a moment ahead, or the table refuses the second of two writers."""
    for other in ("ahead", "conflict"):
        b, _, fix = approved()
        claim, late = type(b.store).claim, []

        def claimed(store, table, *a):
            if table == "fixes" and not late:
                late.append(1)
                if other == "conflict":
                    raise WriteConflict("another writer")
                approvals.handoff(store, b.cfg, b.target, fix["fix_id"])
            return claim(store, table, *a)
        monkeypatch.setattr(type(b.store), "claim", claimed)
        release(b)
        monkeypatch.undo()
        assert late and len(b.target.sent) == (1 if other == "ahead" else 0) and b.get(fix)["state"] == ("watching" if other == "ahead" else "approved") and len(b.log("fix.sent")) == len(b.target.sent)


@pytest.mark.parametrize("undoes", [True, False])
def test_whether_a_change_was_undone_is_on_the_fix(undoes):
    b, _, fix = approved(True)
    b.target.undoes = undoes
    b.target.undo = lambda fix: undoes
    approvals.rollback(b.store, b.cfg, b.target, fix["fix_id"], WHO, WHY)
    assert b.get(fix)["undo"]["undone_at_target"] is undoes


# ---- the proof and the watch ---------------------------------------------------------------------------------------------------------
def test_an_answer_that_only_now_and_then_gets_worse_stops_the_fix(monkeypatch):
    """One question slips in every other set of runs, with the fix alone: more runs are asked for, and they settle it."""
    lab = Lab(monkeypatch, lambda q, side, n: (P if side else F) if q == OWN else {"pass": 1, "fail": 2} if q == "b" and side else P).bench(("a", ["main.a.b"]), ("b", ["main.a.b"]))
    proof = lab.run()
    assert proof["status"] != "passed" and proof["benchmark"]["regressions"] == 1 and lab.sets("b", True) > 1 and lab.sets("b", False) >= 1


def test_a_question_that_gives_the_same_mixed_answers_either_way_is_no_harm(monkeypatch):
    mixed = {"pass": 2, "fail": 1}
    lab = Lab(monkeypatch, lambda q, side, n: (P if side else F) if q == OWN else mixed if q == "b" else P).bench(("a", []), ("b", []))
    proof = lab.run()
    asked = (lab.sets("b", False), lab.sets("b", True))
    assert proof["benchmark"]["regressions"] == 0 and asked[0] == asked[1] - 1 >= 1 and proof["benchmark"]["asked_again"] == 1
    assert proof["benchmark"]["sets"] == sum(a[2] == "benchmark" for a in lab.asked)


def test_the_comparison_keeps_its_two_sides_apart():
    w = Watched().around((60, 55), (60, 5)).around((100, 40), (200, 20), key="other")
    r = w.watch()
    assert (r["control_before"], r["control_after"], r["compared_with"]) == (0.4, 0.1, "subject area") and r["change"] == effect.fix_effect((55, 60), (5, 60), (40, 100), (20, 200))["change"]


def test_a_case_that_could_not_be_opened_again_is_looked_at_once_more(monkeypatch):
    from board import cases
    w = Watched().around((60, 5), (60, 55)).around((600, 300), (600, 300), key="other")
    monkeypatch.setattr(cases, "reopen", lambda *a, **kw: None)          # somebody else moved the case in that moment
    try:
        w.watch()
    except RuntimeError:
        pass
    assert w.b.get(w.fix)["state"] == "watching"
    monkeypatch.undo()
    assert w.watch()["helped"] is False and w.b.get(w.case, "cases")["reopened_by_fix"] == w.fix["fix_id"]


# ---- the line ------------------------------------------------------------------------------------------------------------------------
def test_a_worker_that_no_longer_holds_its_case_does_not_begin(monkeypatch):
    b = Board()
    c = b.case("open")
    queue.enqueue(b.store, "advance", c["case_id"])
    item, = queue.claim(b.store, b.cfg, "w1")
    monkeypatch.setattr(pipeline, "advance", lambda *a, **kw: pytest.fail("another worker has this case"))
    b.store.update("work", {"work_id": item["work_id"]}, {"lease_owner": "w2"})
    from core.platform import LostLease
    with pytest.raises(LostLease):
        pipeline._handle(b.store, b.cfg, b.target, item)


def test_what_a_worker_saw_is_what_it_saw_this_time(monkeypatch):
    """The same worker moved the case before, and somebody else since. A step that writes nothing has seen the newer version."""
    from board import cases
    b, mark = Board(), {}
    c = b.case("prove")
    cases.set_state(b.store, c["case_id"], "review", "pipeline")
    b.later(minutes=1)
    b.store.update("cases", {"case_id": c["case_id"]}, {"state": "prove", "updated_at": util.iso()})
    monkeypatch.setitem(pipeline.STEPS, "prove", lambda *a: False)
    pipeline.advance(b.store, b.cfg, b.target, c["case_id"], mark=mark)
    assert mark["seen"] == f"prove@{b.get(c, 'cases')['updated_at']}"


@pytest.mark.parametrize("helped, marked", [(False, True), (True, False), (None, False)])
def test_only_a_fix_that_did_not_help_makes_earlier_drafts_history(monkeypatch, helped, marked):
    from agents.friday import agent as friday

    class Enough(Exception):
        """The investigation itself is not asked about here."""
    def supervise(*a):
        raise Enough
    monkeypatch.setattr(friday, "supervise", supervise)
    b = Board()
    c = b.case("investigate", reopened=1)
    fix = b.fix(c, state="confirmed", handed_off_at=util.iso(), watch_result={"helped": helped})
    with pytest.raises(Enough):
        pipeline._investigate(b.store, b.cfg, b.target, b.get(c, "cases"))
    assert (b.get(c, "cases")["reopened_by_fix"] == fix["fix_id"]) is marked


# ---- what is removed of a person --------------------------------------------------------------------------------------------------------------
@pytest.fixture()
def terms(monkeypatch):
    monkeypatch.setattr(privacy, "_terms", {"blue shield", "jan", "maria"})


def test_a_business_term_shields_itself_and_no_longer_word(terms):
    for text, want in (("Janet Okafor called", "[NAME] called"), ("claims for Trojan Okafor", "claims for [NAME]"), ("Jan claims", "Jan claims"), ("Mariana Smith owes", "[NAME] owes"), ("Blue Shield Hernandez", "Blue Shield [NAME]")):
        assert privacy.redact(text) == want
    assert privacy.redact("blue shield and blue shield") == "blue shield and blue shield"


def test_a_question_with_a_known_name_is_not_kept_for_the_benchmark():
    for text, risk in (("What did Anna Okafor cost?", True), ("What did Grace Okafor cost?", True), ("What did Okafor Mbeki cost?", False), ("What was net revenue?", False), ("", False), ("What does a@b.example cost?", True)):
        assert benchmark.privacy_risk(text) is risk, text


def test_old_notes_go_at_the_later_of_two_times():
    for notes, questions, days in ((30, 90, 90), (200, 90, 200), (0, 0, 365), (None, 400, 400)):
        b = Board()
        cfg = Config({**b.cfg.data, "privacy": {**b.cfg.data["privacy"], "staff_notes_days": notes, "retention_days": questions}})
        privacy.staff_text(b.store, b.case("learn")["case_id"], WHO, "the reason in words")
        assert erasure.expire_notes(b.later(days=days - 0.5).store, cfg, None) == 0 and erasure.expire_notes(b.later(days=1).store, cfg, None) == 1


def test_an_erasure_takes_no_subject_of_another_person():
    b = Board()
    asked_by(b, ANN), asked_by(b, BOB)
    before = {(t, r["pattern_key"]) for t in ("benchmark", "precedents", "cases") for r in b.store.select(t)}
    erasure.erase(b.store, b.cfg, "p_nobody", "admin")
    assert {(t, r["pattern_key"]) for t in ("benchmark", "precedents", "cases") for r in b.store.select(t)} == before and controls.stopped(b.store) is False


def test_the_longest_certified_text_that_is_read():
    doc = json.dumps({"source": "main.s.orders", "measures": [{"name": "total", "expr": "SUM(amount)"}]})
    assert certified.view(doc.ljust(200_000)).source == "main.s.orders" and certified.view(doc.ljust(200_001)) is None


def test_an_erasure_invents_no_word_counts():
    b = Board()
    asked_by(b, ANN)
    b.store.delete("settings", {"key": "cluster.words"})
    erasure.erase(b.store, b.cfg, ANN, "admin")
    assert setting(b.store, "cluster.words") is None
