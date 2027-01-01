"""The approval desk at its edges: what may pass by itself, who decides, what leaves, what is taken back."""
import pytest

from core import approvals, controls, truth, util
from core.approvals import AlreadyDecided, ApprovalError
from core.log import set_setting, setting
from tests.behaviour.desk import WHO, WHY, Board


def policy(b, ftype="ontology_page", **kw):
    set_setting(b.store, "approval", {"types": {ftype: {**b.cfg.get(f"approval.types.{ftype}"), **kw}}}, "admin")


def auto(ftype="ontology_page", **kw):
    """A board where this type passes by itself, when everything else is in order."""
    b = Board(auto_mode=True, outbound=True)
    policy(b, ftype, **{"mode": "auto", **kw})
    set_setting(b.store, "rollback_tested", {ftype: True}, "admin")
    return b


def checks(b, fix) -> dict:
    return {c["name"]: c["ok"] for c in approvals.auto_checks(b.store, _eff(b), fix)}


def said(b, fix, name) -> str:
    return next(c["detail"] for c in approvals.auto_checks(b.store, _eff(b), fix) if c["name"] == name)


def _eff(b):
    from core.config import effective
    return effective(b.cfg, b.store)


def submit(b, fix):
    return approvals.submit(b.store, b.cfg, b.target, fix["fix_id"])


def decide(b, fix, decision="approved", who=WHO, why=WHY, **kw):
    return approvals.decide(b.store, b.cfg, b.target, fix["fix_id"], who, decision, why, **kw)


def waiting(b=None, state="act", verdict="ai_wrong", **kw):
    b = b or Board()
    case = b.case(state)
    b.verdict(case, verdict)
    return b, case, submit(b, b.fix(case, **kw))


# ---- what passes by itself --------------------------------------------------------------------------------
def test_everything_in_order_passes_by_itself_and_is_recorded_like_a_persons_decision():
    b = auto()
    case = b.case()
    b.verdict(case, confidence=0.85)
    fix = submit(b, b.fix(case))
    assert fix["state"] == "watching" and fix["mode"] == "auto" and fix["approver"] == "policy" and len(b.target.sent) == 1
    row, = b.store.select("approvals")
    assert (row["mode"], row["approver"], row["decision"], row["policy"]["thresholds"], [c["ok"] for c in row["policy"]["checks"]]) == ("auto", "policy", "approved", {"min_confidence": 0.85}, [True] * 6)
    entry, = b.log("fix.auto_approved")
    assert entry["actor"] == "desk" and entry["detail"]["checks"] == row["policy"]["checks"] and "reason" not in entry["detail"] and entry["detail"]["record"] == approvals.fingerprint(row)
    assert fix["reason"].startswith("Passed by admin policy: ") and "0.85" in fix["reason"]


@pytest.mark.parametrize("name, spoil", [
    ("policy", {"policy": {"mode": "manual"}}), ("policy", {"policy": {"suspended": {"reason": "a regression", "at": "x"}}}), ("policy", {"flag": False}), ("proof_passed", {"fix": {"proof": {"status": "failed"}}}), ("proof_passed", {"fix": {"proof": None}}),
    ("confidence_met", {"verdict": {"confidence": 0.8499}}), ("confidence_met", {"verdict": {"review_outcome": "overturned"}}), ("confidence_met", {"verdict": {"confidence": None}}), ("confidence_met", {"verdict": None}), ("undo_exists", {"tested": {}}), ("undo_exists", {"tested": {"ontology_page": "yes"}}),
    ("undo_exists", {"tested": None}), ("first_attempt", {"earlier": True})])
def test_one_condition_that_does_not_hold_leaves_it_to_a_person(name, spoil):
    b = Board(auto_mode=spoil.get("flag", True), outbound=True)
    policy(b, **{"mode": "auto", **spoil.get("policy", {})})
    set_setting(b.store, "rollback_tested", spoil.get("tested", {"ontology_page": True}), "admin")
    case = b.case()
    if spoil.get("verdict", {}) is not None:
        b.verdict(case, **{"confidence": 0.85, **spoil.get("verdict", {})})
    if spoil.get("earlier"):
        b.fix(case, state="confirmed", handed_off_at=util.iso())
        b.later().add("activity_log", action="case.reopened", subject=case["case_id"], actor="arbiter", detail={})
    fix = b.later().fix(case, **spoil.get("fix", {}))
    assert [n for n, ok in checks(b, fix).items() if not ok] == [name]
    out = submit(b, fix)
    assert out["state"] == "awaiting_approval" and b.target.sent == [] and b.store.count("approvals") == 0
    assert out["mode"] == ("manual" if name == "policy" else "auto") and [c["name"] for c in out["auto_checks"] if not c["ok"]] == [name]


def test_the_reasons_beside_the_conditions():
    b = Board()
    case = b.case()
    b.verdict(case, confidence=0.5)
    proof = {"failing": {"before_pass": 1, "after_pass": 3, "total": 4}, "benchmark": {"regressions": 2}}
    of = lambda name, **kw: said(b, b.fix(case, **kw), name)  # noqa: E731
    assert of("policy") == "this fix type is in manual mode" and of("proof_passed", proof={"status": "passed", **proof}) == "failing questions 1→3 of 4 pass; benchmark regressions 2" == of("proof_passed", proof={"status": "failed", **proof})
    assert of("proof_passed", proof={"status": "passed"}) == "failing questions 0→0 of 0 pass; benchmark regressions 0"
    assert [of("proof_passed", proof=p) for p in (None, {"status": "held"}, {"status": "held", "reason": "budget"})] == ["no proof: not run", "no proof: held", "no proof: budget"]
    assert of("confidence_met") == "verdict confidence 0.50 against the admin's threshold 0.85" and "not been rehearsed" in of("undo_exists") and "no earlier fix" in of("first_attempt")
    assert "changes no behaviour" in of("proof_passed", type="data_incident") and "changes nothing" in of("undo_exists", type="reply")
    policy(b, mode="auto")
    assert of("policy") == "the auto mode master switch is off"
    policy(b, mode="auto", suspended={"reason": "one regression"})
    assert of("policy") == "suspended: one regression"
    b = auto("explanation")
    case = b.case()
    assert "has not been unlocked" in said(b, b.fix(case, "explanation"), "policy") and said(b, b.fix(case, "explanation"), "undo_exists") == "cannot be unsent and is not unlocked"
    policy(b, "explanation", mode="auto", unlocked=True)
    assert said(b, b.fix(case, "explanation"), "policy") == "auto mode is on for this fix type" and "unlocked it separately" in said(b, b.fix(case, "explanation"), "undo_exists")


@pytest.mark.parametrize("unlocked, ok", [(True, True), (False, False), (None, False), ("yes", False), (1, False)])
def test_what_cannot_be_unsent_passes_only_when_an_admin_said_so(unlocked, ok):
    b = auto("explanation", unlocked=unlocked)
    case = b.case()
    b.verdict(case, confidence=0.99)
    got = checks(b, b.fix(case, "explanation"))
    assert (got["policy"], got["undo_exists"]) == (ok, ok)


def test_an_unknown_type_of_fix_is_a_persons_and_needs_everything():
    b = Board(auto_mode=True)
    assert approvals.type_policy(b.cfg, "new_kind") == {"mode": "manual", "min_confidence": 1.0, "needs_proof": True, "undoable": False}
    case = b.case()
    b.verdict(case, confidence=0.99)
    assert checks(b, b.fix(case, "new_kind", proof=None)) == {"policy": False, "proof_passed": False, "confidence_met": False, "undo_exists": True, "first_attempt": True, "logged_like_a_person": True}


@pytest.mark.parametrize("fixes, ok", [([], True), ([("ontology_page", "watching", "passed")], True), ([("ontology_page", "confirmed", "passed"), ("agent_instruction", "awaiting_approval", "passed")], False), ([("ontology_page", "watching", "failed")], False), ([("ontology_page", "approved", "passed")], False), ([("data_incident", "drafted", None)], True)])
def test_a_reply_waits_for_the_fix_it_announces(fixes, ok):
    b = auto("reply")
    case = b.case()
    b.verdict(case)
    for t, state, proof in fixes:
        b.fix(case, t, state, proof={"status": proof})
    assert checks(b, b.fix(case, "reply", proof=None))["proof_passed"] is ok


def test_which_earlier_fixes_did_not_hold():
    b = Board()
    case = b.case()
    gone = {k: b.fix(case, t, s, handed_off_at=at)["fix_id"] for k, t, s, at in (("page", "ontology_page", "confirmed", util.iso()), ("incident", "data_incident", "handed_off", util.iso()), ("reply", "reply", "handed_off", util.iso()), ("open", "ontology_page", "approved", util.iso()), ("never", "ontology_page", "watching", None))}
    assert approvals.did_not_hold(b.store, case["case_id"]) == []
    b.later().add("activity_log", action="case.reopened", subject=case["case_id"], detail={"by_a_person": True}, actor=WHO)
    assert approvals.did_not_hold(b.store, case["case_id"]) == [], "a person who corrects a verdict says nothing about the fix"
    at = b.add("activity_log", action="case.reopened", subject=case["case_id"], detail=None, actor="arbiter")["time"]
    b.fix(case, state="watching", handed_off_at=at)
    b.later().fix(case, state="watching", handed_off_at=util.iso())
    assert {f["fix_id"] for f in approvals.did_not_hold(b.store, case["case_id"])} == {gone["page"], gone["incident"]}


# ---- onto the desk -----------------------------------------------------------------------------------------
@pytest.mark.parametrize("state", ["approved", "rejected", "sending", "handed_off", "failed"])
def test_what_was_decided_does_not_come_back_to_the_desk(state):
    b = auto()
    case = b.case()
    b.verdict(case)
    fix = b.fix(case, state=state)
    assert submit(b, fix) == fix and b.log("fix.submitted") == []


def test_who_a_draft_names_is_taken_out_before_anyone_reads_it():
    b, _, fix = waiting(title="Ask ann@example.com", draft="Call 212-555-0182 or read main.sales.orders")
    assert "ann@" not in fix["title"] and "0182" not in fix["draft"] and "main.sales.orders" in fix["draft"] and fix["digest"] == approvals.digest(fix)
    assert approvals.identifiers("Write to ann@example.com") == ["EMAIL"] and approvals.identifiers(None) == [] == approvals.identifiers("The Gold Orders table")


def test_a_text_that_changed_on_the_desk_is_read_by_a_person():
    b = auto(min_confidence=0.95)
    case = b.case()
    b.verdict(case)
    fix = submit(b, b.fix(case))
    assert fix["mode"] == "auto" and fix["state"] == "awaiting_approval", "nothing but the confidence is missing"
    assert submit(b, fix)["mode"] == "auto", "the same text again is no change"
    b.store.update("fixes", {"fix_id": fix["fix_id"]}, {"draft": "Another text."})
    policy(b, mode="auto")
    assert submit(b, fix)["mode"] == "manual" and b.target.sent == []
    other = b.fix(case)
    b.add("activity_log", action="fix.not_sent", subject=other["fix_id"], actor="outbound", detail={})
    assert submit(b, other)["mode"] == "manual", "once refused at the door, a person reads it"


@pytest.mark.parametrize("field", approvals.DIGESTED)
def test_the_fingerprint_covers_everything_a_person_reads(field):
    row = {k: "x" for k in approvals.DIGESTED}
    assert approvals.digest(row) == approvals.digest({**row, "state": "other", "reason": "y"}) != approvals.digest({**row, field: "changed"})


# ---- a person decides --------------------------------------------------------------------------------------
def test_an_approval_says_who_what_why_and_on_which_text():
    b, case, fix = waiting()
    out = decide(b, fix, opened=["proof"], digest_seen=approvals.digest(fix))
    assert (out["state"], out["mode"], out["approver"], out["decided_at"]) == ("approved", "manual", WHO, util.iso())
    row, = b.store.select("approvals")
    assert (row["approval_id"], row["fix_id"], row["case_id"], row["decision"], row["mode"], row["approver"], row["digest"], row["opened"], row["policy"]) == (out["decision_token"], fix["fix_id"], case["case_id"], "approved", "manual", WHO, approvals.digest(out), ["proof"], None)
    assert row["shown"] == {"type": "ontology_page", "target": "page", "draft_chars": len(fix["draft"]), "proof": {"status": "passed"}, "verdict": "ai_wrong", "sub_cause": "wrong_source", "confidence": 0.9}
    note = b.store.get("staff_notes", row["reason"])
    assert note["text"] == WHY and out["reason"] == row["reason"]
    before, after = b.log("fix.deciding")[0], b.log("fix.approved")[0]
    assert before["actor"] == after["actor"] == WHO and before["detail"]["approval_id"] == after["detail"]["approval_id"] == row["approval_id"] and before["detail"]["digest"] == row["digest"] and after["detail"]["record"] == approvals.fingerprint(row)
    assert (before["detail"]["verdict"], before["detail"]["sub_cause"], before["detail"]["confidence"], before["detail"]["decision"], after["detail"]["type"], after["detail"]["reason"]) == ("ai_wrong", "wrong_source", 0.9, "approved", "ontology_page", row["reason"])
    assert "sent_back" not in before["detail"] and "sent_back" not in after["detail"]


@pytest.mark.parametrize("kw, error, words", [
    ({"decision": "maybe"}, ApprovalError, "approved, rejected or sent_back"), ({"why": "too short"}, ApprovalError, "at least 10"), ({"who": "  "}, ApprovalError, "named person"), ({"who": None}, ApprovalError, "named person"), ({"digest_seen": "other"}, AlreadyDecided, "has changed since"),
    ({"decision": "sent_back"}, ApprovalError, "one of these reasons"), ({"decision": "sent_back", "sent_back": "dislike"}, ApprovalError, "one of these reasons"), ({"sent_back": "wrong_target"}, ApprovalError, "one of these reasons"), ({"decision": "rejected", "sent_back": "wrong_target"}, ApprovalError, "one of these reasons")])
def test_a_decision_that_is_not_one_changes_nothing(kw, error, words):
    b, _, fix = waiting()
    with pytest.raises(error, match=words):
        decide(b, fix, **kw)
    assert b.get(fix) == fix and b.store.count("approvals") == 0 and b.log("fix.deciding") == []


def test_ten_characters_are_a_reason():
    b, _, fix = waiting()
    assert decide(b, fix, why="It is fine")["state"] == "approved"


def test_a_fix_that_is_not_there_or_not_waiting():
    b, _, fix = waiting()
    with pytest.raises(ApprovalError, match="no such fix"):
        decide(b, {"fix_id": "gone"})
    decide(b, fix, "rejected")
    with pytest.raises(AlreadyDecided, match=f"it was refused or withdrawn, by {WHO}"):
        decide(b, fix)
    b.store.update("fixes", {"fix_id": fix["fix_id"]}, {"state": "handed_off"})
    with pytest.raises(AlreadyDecided, match=r"it was sent\.$"):
        decide(b, fix)


def test_every_state_has_its_words():
    from board.schema import FIX_STATES
    assert set(approvals.BECAME) == set(FIX_STATES) and set(approvals.DONE) | set(approvals.UNSENT) <= set(FIX_STATES)
    assert approvals._now({"state": "other", "approver": None}) == "it has moved on" and approvals._now({"state": "approved", "approver": None}) == "it was approved"


@pytest.mark.parametrize("decision, sent_back, state", [("rejected", None, "act"), ("sent_back", "wrong_target", "review"), ("sent_back", "verdict_in_doubt", "review")])
def test_a_refusal_moves_the_case(decision, sent_back, state):
    b, case, fix = waiting()
    b.later()
    out = decide(b, fix, decision, sent_back=sent_back)
    row, = b.store.select("approvals")
    assert (out["state"], row["decision"], b.target.sent) == ("rejected", decision, []) and b.get(case, "cases")["state"] == state
    assert b.get(case, "cases")["updated_at"] == util.iso() and [w["subject"] for w in b.store.select("work", {"kind": "advance"})] == [case["case_id"]]
    if sent_back:
        assert row["policy"] == {"sent_back": sent_back} and b.log("fix.sent_back")[0]["detail"]["sent_back"] == sent_back == b.log("fix.deciding")[0]["detail"]["sent_back"] and out["reason"] == f"sent back ({sent_back}): {row['reason']}"
    else:
        assert b.log("fix.rejected") and out["reason"] == row["reason"]


def test_a_draft_sent_back_after_the_case_went_on_leaves_it_there():
    for state, then in (("prove", "review"), ("close", "close"), ("review", "review")):
        b, case, fix = waiting(state=state)
        decide(b, fix, "sent_back", sent_back="too_broad")
        assert b.get(case, "cases")["state"] == then


def test_of_two_people_one_decides_and_the_log_takes_the_other_back():
    b, _, fix = waiting()
    stale = b.get(fix)
    decide(b, fix)
    assert approvals._settle(b.store, stale, "rejected", "manual", "late@example.invalid", "note") is False
    second, = b.log("fix.not_decided")
    assert second["actor"] == "late@example.invalid" and second["detail"]["approval_id"] == b.log("fix.deciding")[1]["detail"]["approval_id"] and b.store.count("approvals") == 1 and b.get(fix)["state"] == "approved"


def test_the_person_who_complained_does_not_decide():
    from core import duties, privacy
    b = Board()
    case = b.case(person=privacy.hash_person(WHO, b.cfg))
    b.verdict(case)
    with pytest.raises(duties.NotAllowed):
        decide(b, submit(b, b.fix(case)))


# ---- what leaves -------------------------------------------------------------------------------------------
def approved(outbound=False, **kw):
    b, case, fix = waiting(Board(outbound=outbound), **kw)
    return b, case, decide(b, fix)


def release(b, **flags):
    from core.config import Config
    b.cfg = Config({**b.cfg.data, "features": {**b.cfg.data["features"], "outbound": True, **flags}})
    return approvals.release_held(b.store, b.cfg, b.target)


def test_an_approved_fix_waits_for_outbound_and_for_the_stop_switch():
    b, case, fix = approved()
    assert fix["state"] == "approved" and b.target.sent == [] and approvals.release_held(b.store, b.cfg, b.target) == 0
    controls.set_stop(b.store, True, "admin", "looking into it")
    assert release(b) == 0 and b.target.sent == []
    controls.set_stop(b.store, False, "admin", "looked into it")
    assert release(b) == 1 and b.target.sent == [(fix["fix_id"], fix["draft"], case["case_id"])] and release(b) == 0 and len(b.target.sent) == 1


@pytest.mark.parametrize("ftype, state, days", [("ontology_page", "watching", 14), ("agent_instruction", "watching", 14), ("clarification_rule", "watching", 14), ("data_incident", "handed_off", None), ("access_request", "handed_off", None)])
def test_a_fix_that_was_sent(ftype, state, days):
    b, case, fix = approved(True, type=ftype, undo={"kept": 1})
    assert (fix["state"], fix["handoff_ref"], fix["handed_off_at"], fix["undo"]) == (state, "ref-1", util.iso(), {"kept": 1, "row": 1})
    assert fix["watch_until"] == (None if days is None else util.iso(util.now() + approvals._days(days)))
    sent, done = b.log("fix.sent")[0], b.log("fix.handed_off")[0]
    assert sent["detail"]["ref"] == "ref-1" and sent["detail"]["approval_id"] == fix["decision_token"] and sent["detail"]["digest"] == approvals.digest(fix) and sent["detail"]["undo"] == {"row": 1}
    assert done["detail"] == {"type": ftype, "target": "page", "ref": "ref-1", "mode": "manual"} and b.store.count("work", {"subject": case["case_id"]}) == 1


def tampered(b, fix, how):
    fid = {"fix_id": fix["fix_id"]}
    if how == "draft":
        b.store.update("fixes", fid, {"draft": "Another text."})
    if how == "token":
        b.store.update("fixes", fid, {"decision_token": "apr_other"})
    if how == "no token":
        b.store.update("fixes", fid, {"decision_token": None})
    if how == "unlogged":
        b.store._db.execute("DELETE FROM activity_log WHERE action IN ('fix.deciding', 'fix.approved')")
    if how == "taken back":
        b.add("activity_log", action="fix.not_decided", subject=fix["fix_id"], actor="x", detail={"approval_id": fix["decision_token"]})
    if how in ("row of another", "row says no", "row of another text"):
        col, v = {"row of another": ("fix_id", "other"), "row says no": ("decision", "rejected"), "row of another text": ("digest", "other")}[how]
        b.store._db.execute(f"UPDATE approvals SET {col} = ?", (v,))


@pytest.mark.parametrize("how, why", [("draft", "its text is not the text"), ("token", "no approval"), ("no token", "no approval"), ("unlogged", "no approval"), ("taken back", "no approval"), ("row of another", "no approval"), ("row says no", "no approval"), ("row of another text", "its text is not the text")])
def test_nothing_leaves_without_the_approval_of_this_very_text(how, why):
    b, case, fix = approved()
    tampered(b, fix, how)
    b.later()
    assert release(b) == 1 and b.target.sent == []
    back = b.get(fix)
    assert (back["state"], back["mode"], back["decision_token"], back["approver"], back["reason"], back["decided_at"]) == ("awaiting_approval", "manual", None, None, None, None) and back["digest"] == approvals.digest(back)
    told, = b.alerts("approval_text_changed")
    assert why in told["message"] and told["subject"] == fix["fix_id"] and why in b.log("fix.not_sent")[0]["detail"]["why"] and b.get(case, "cases")["updated_at"] == util.iso()


def test_an_approval_whose_row_was_lost_is_written_again_from_the_log():
    for lose in ("DELETE FROM approvals", "DELETE FROM approvals; DELETE FROM activity_log WHERE action = 'fix.approved'"):
        b, _, fix = approved()
        b.store._db.executescript(lose)
        assert release(b) == 1 and len(b.target.sent) == 1
        row, = b.store.select("approvals")
        assert (row["approval_id"], row["approver"], row["decision"], row["mode"], row["policy"], row["shown"]["verdict"]) == (fix["decision_token"], WHO, "approved", "manual", {"written_later": True}, "ai_wrong")


def test_a_text_that_names_a_person_or_is_not_true_any_more_stays(monkeypatch):
    b, _, fix = approved()
    monkeypatch.setattr(approvals, "identifiers", lambda text: ["EMAIL"] if text == fix["title"] else [])
    assert approvals.may_leave(b.store, fix) == "its text holds something that identifies a person"
    monkeypatch.setattr(approvals, "identifiers", lambda text: ["EMAIL"] if text == fix["draft"] else [])
    assert approvals.may_leave(b.store, fix) == "its text holds something that identifies a person"
    monkeypatch.undo()
    for ftype, held in (("reply", True), ("follow_up", True), ("ontology_page", False)):
        b, _, fix = approved(type=ftype)
        for true, left in ((False, held), (None, False), (True, False)):
            monkeypatch.setattr(truth, "check", lambda *_: true)
            assert (approvals.may_leave(b.store, fix) == "what it says is not true now") is left, (ftype, true)


@pytest.mark.parametrize("now, kept", [(("ai_wrong", "wrong_source"), True), (("ai_wrong", "wrong_filter"), False), (("data_wrong", None), False), (("belief_wrong", "wrong_source"), False)])
def test_a_fix_goes_with_the_verdict_it_was_approved_under(now, kept):
    b, case, fix = approved()
    b.later().verdict(case, *now)
    assert approvals.overtaken(b.store, fix) == (None if kept else "the verdict it was approved under was corrected")
    assert release(b) == 1 and b.get(fix)["state"] == ("watching" if kept else "rejected") and bool(b.target.sent) is kept
    if not kept:
        gone, = b.log("fix.withdrawn")
        assert gone["detail"] == {"why": "the verdict it was approved under was corrected", "was": "approved", "approval_id": fix["decision_token"]} and b.get(fix)["reason"] == "withdrawn: the verdict it was approved under was corrected" and b.get(fix)["handoff_ref"] is None


@pytest.mark.parametrize("now, overtaken, held", [(("ai_wrong", "wrong_source"), False, False), (("ai_wrong", "wrong_filter"), False, True), (("data_wrong", None), False, True), (("belief_wrong", None), True, True)])
def test_a_recall_notice_names_the_cause_it_was_approved_with(now, overtaken, held, monkeypatch):
    monkeypatch.setattr(truth, "check", lambda *_: None)
    b = Board()
    recall = b.add("recalls", state="awaiting_signoff", case_id="c", turn_id="t")
    b, case, fix = waiting(b, type="recall_notice", undo={"recall_id": recall["recall_id"]})
    fix = decide(b, fix)
    b.later().verdict(case, *now)
    assert bool(approvals.overtaken(b.store, fix)) is overtaken and (approvals.may_leave(b.store, fix) == "the verdict was corrected after it was approved, and the notice names the cause") is held
    release(b)
    row = b.get(recall, "recalls")
    assert row["state"] == ("withdrawn" if overtaken else "awaiting_signoff" if held else "notified") and (row["signed_off_by"], row["notified_at"]) == ((WHO, util.iso()) if not held else (None, None))


def test_a_message_written_before_the_case_was_opened_again_says_nothing_now():
    b, case, _ = waiting()
    old = {t: b.fix(case, t) for t in ("reply", "explanation", "follow_up", "recall_notice", "ontology_page")}
    b.store.update("cases", {"case_id": case["case_id"]}, {"reopened_at": util.iso()})
    assert not any(approvals.overtaken(b.store, f) for f in old.values()), "written at that moment is not before it"
    b.store.update("cases", {"case_id": case["case_id"]}, {"reopened_at": util.iso(util.now() + approvals._days(1))})
    assert {t for t, f in old.items() if approvals.overtaken(b.store, f)} == {"reply", "explanation", "follow_up"}


def test_a_reply_about_a_fix_that_was_rolled_back_is_withdrawn():
    b, case, page = waiting()
    b.store.update("fixes", {"fix_id": page["fix_id"]}, {"state": "reverted", "handed_off_at": util.iso()})
    same, other = b.fix(case, "reply"), b.later().fix(case, "reply")
    assert approvals.overtaken(b.store, same) == "the fix it announced was rolled back" and approvals.overtaken(b.store, other) is None, "the later one was written knowing it"
    b.fix(case, "data_incident", "handed_off")
    assert approvals.overtaken(b.store, same) is None, "the last fix stands"


def test_what_has_not_left_is_withdrawn_by_kind():
    b, case, _ = waiting()
    rows = {s: b.fix(case, t, s) for s, t in (("drafted", "reply"), ("proving", "ontology_page"), ("approved", "reply"), ("watching", "ontology_page"), ("sending", "reply"))}
    assert approvals.withdraw_unsent(b.store, case["case_id"], WHO, "x", types=("reply",), keep=("reply",)) == 0 == approvals.withdraw_unsent(b.store, case["case_id"], WHO, "x", types=())
    assert approvals.withdraw_unsent(b.store, case["case_id"], WHO, "no longer needed", types=("reply",)) == 2 and approvals.withdraw_unsent(b.store, case["case_id"], WHO, "x", keep=("agent_instruction",)) == 2
    assert {s for s, f in rows.items() if b.get(f)["state"] == "rejected"} == {"drafted", "proving", "approved"}
    assert approvals.withdraw(b.store, rows["approved"], WHO, "x") is False, "it has moved on"


# ---- a send that fails ---------------------------------------------------------------------------------------
class NotConfigured(Exception):
    pass


def failing(error):
    b, case, fix = approved()
    b.target.error = error
    release(b)
    return b, case, b.get(fix)


def marked(maybe):
    e = RuntimeError("x")
    e.maybe_applied = maybe
    return e


@pytest.mark.parametrize("error, sure", [(NotConfigured(), True), (ConnectionRefusedError(), True), (ConnectionError(), True), (TimeoutError(), False), (RuntimeError("HTTP 503"), False), (ConnectionError("HTTP 409 conflict"), False), (marked(False), True), (marked(True), False), (ConnectionResetError(), False)])
def test_only_a_send_that_surely_never_arrived_is_tried_again(error, sure):
    b, case, fix = failing(error)
    if sure:
        assert (fix["state"], fix["handoff_ref"], fix["undo"]["handoff_tries"]) == ("failed", f"error: {type(error).__name__}", 1) and b.log("fix.handoff_failed")[0]["detail"] == {"error": type(error).__name__, "tries": 1} and b.alerts() == []
    else:
        assert fix["state"] == "check_at_target" and b.alerts("handoff_interrupted")[0]["subject"] == fix["fix_id"] and b.log("fix.handoff_interrupted")[0]["detail"]["token"] == fix["handoff_ref"]
        b.target.error = None
        assert release(b) == 0 and len(b.target.sent) == 1, "nothing sends it a second time"


def test_a_send_is_tried_three_times_and_then_a_person_is_told():
    b, _, fix = failing(NotConfigured())
    assert release(b) == 1 and b.get(fix)["undo"]["handoff_tries"] == 2 and b.alerts() == []
    release(b)
    told, = b.alerts("handoff_failed")
    assert "after 3 tries" in told["message"] and told["subject"] == fix["fix_id"] and release(b) == 0 and len(b.target.sent) == 3 and b.get(fix)["state"] == "failed"
    b.target.error = None
    out = approvals.retry_handoff(b.store, b.cfg, b.target, fix["fix_id"], WHO, "the target is back up")
    assert out["state"] == "watching" and len(b.target.sent) == 4 and out["undo"]["handoff_tries"] == 0
    with pytest.raises(ValueError, match="only a fix whose hand-off failed"):
        approvals.retry_handoff(b.store, b.cfg, b.target, fix["fix_id"], WHO)
    entry, = b.log("fix.handoff_retried")
    assert entry["actor"] == WHO and b.store.get("staff_notes", entry["detail"]["reason"])["text"] == "the target is back up"


def test_a_worker_that_lost_its_lease_gives_the_fix_back():
    class LostLease(Exception):
        pass
    b, _, fix = approved()
    b.target.error = LostLease()
    with pytest.raises(LostLease):
        release(b)
    assert (b.get(fix)["state"], b.get(fix)["handoff_ref"]) == ("approved", None) and b.log("fix.handoff_failed") == []


def test_a_person_says_whether_it_arrived():
    look = lambda b, fix, found, why=WHY: approvals.at_target(b.store, b.cfg, b.target, fix["fix_id"], WHO, found, why)  # noqa: E731
    b, _, fix = failing(TimeoutError())
    for found, why, words in (("yes", WHY, "true or false"), (None, WHY, "true or false"), (1, WHY, "true or false"), (True, "short", "at least 10")):
        with pytest.raises(ApprovalError, match=words):
            look(b, fix, found, why)
    with pytest.raises(ApprovalError, match="no such fix"):
        look(b, {"fix_id": "gone"}, True)
    b.target.error = None
    done = look(b, fix, True)
    assert done["state"] == "watching" and done["handoff_ref"] == "found at the target by a person" and len(b.target.sent) == 1 and b.log("fix.found_at_target")[0]["actor"] == WHO
    with pytest.raises(AlreadyDecided, match="it was sent and is being watched"):
        look(b, fix, True)
    b, _, fix = failing(TimeoutError())
    b.target.error = None
    assert look(b, fix, False)["state"] == "watching" and len(b.target.sent) == 2
    b, _, fix = failing(NotConfigured())
    with pytest.raises(AlreadyDecided):
        look(b, fix, True)
    b.store.update("fixes", {"fix_id": fix["fix_id"]}, {"handoff_ref": "interrupted"})
    assert look(b, fix, True)["state"] == "watching"


def test_a_send_cut_short_is_finished_from_the_log_or_shown_to_a_person():
    for landed in (True, False):
        b, _, fix = approved()
        b.store.update("fixes", {"fix_id": fix["fix_id"]}, {"state": "sending", "handoff_ref": "send_1"})
        for token in ("send_0", *(["send_1"] if landed else [])):
            b.add("activity_log", action="fix.sent", subject=fix["fix_id"], actor="outbound", detail={"token": token, "ref": f"of {token}", "undo": {"row": 7}})
        release(b)
        assert b.get(fix)["undo"]["sending_since"] == util.iso() and b.get(fix)["state"] == "sending"
        release(b.later(minutes=15))
        assert b.get(fix)["state"] == "sending", "fifteen minutes are not over yet"
        release(b.later(seconds=1))
        now = b.get(fix)
        assert (now["state"], now["handoff_ref"], bool(b.alerts("handoff_interrupted"))) == (("watching", "of send_1", False) if landed else ("failed", "interrupted", True)) and b.target.sent == [], landed
        assert release(b) == 0 and b.target.sent == [], "an interrupted send is not repeated"
        if landed:
            assert now["undo"]["row"] == 7


def test_in_a_workspace_the_app_leaves_the_sending_to_a_worker(monkeypatch):
    monkeypatch.setattr(approvals, "LEAVE_SENDING_TO_WORKERS", True)
    b, case, fix = approved(True)
    assert fix["state"] == "approved" and b.target.sent == [] and b.store.count("work", {"subject": case["case_id"]}) == 1


# ---- records cut short ---------------------------------------------------------------------------------------
def test_a_decision_whose_record_was_cut_off_is_finished():
    for lost, rows in (("DELETE FROM approvals", 1), ("SELECT 1", 1)):
        b, _, fix = approved()
        b.store._db.executescript(f"{lost}; DELETE FROM activity_log WHERE action = 'fix.approved'")
        assert approvals.finish_records(b.store) == 0 and approvals.finish_records(b.store if b.later(minutes=1, seconds=59) else None) == 0, "it may still be on its way"
        assert approvals.finish_records(b.store if b.later(seconds=2) else None) == 1 == b.store.count("approvals") == len(b.log("fix.approved"))
        assert approvals.finish_records(b.store) == 0
    b.store._db.executescript("DELETE FROM activity_log WHERE action = 'fix.approved'")
    assert approvals.finish_records(b.store if b.later(days=2, minutes=1) else None) == 0, "older ones are for the audit"


def test_a_decision_that_was_never_taken_stays_a_trace():
    b, _, fix = waiting()
    b.add("activity_log", action="fix.deciding", subject=fix["fix_id"], actor=WHO, detail={"approval_id": "apr_1", "decision": "approved", "digest": fix["digest"]})
    b.later(minutes=5)
    assert approvals.finish_records(b.store) == 0 and b.store.count("approvals") == 0


# ---- taken back ------------------------------------------------------------------------------------------------
def test_a_rollback_undoes_the_change_and_opens_the_case():
    b, case, fix = approved(True, state="prove")
    reply, old = b.fix(case, "reply", "awaiting_approval"), b.fix(case, "follow_up", "awaiting_approval")
    out = approvals.rollback(b.store, b.cfg, b.target, fix["fix_id"], WHO, "it made things worse")
    assert out["state"] == "reverted" and out["undone_at_target"] is True and b.target.undone == [fix["fix_id"]] and b.alerts() == []
    assert b.get(reply)["state"] == "rejected" and b.get(old)["state"] == "awaiting_approval" and b.get(case, "cases")["state"] == "review"
    entry, = b.log("fix.rolled_back")
    assert entry["actor"] == WHO and entry["detail"]["undone_at_target"] is True and out["undo"]["rollback"]["by"] == WHO and b.store.get("staff_notes", entry["detail"]["reason"])["text"] == "it made things worse"
    with pytest.raises(ApprovalError, match="only a shipped fix"):
        approvals.rollback(b.store, b.cfg, b.target, fix["fix_id"], WHO, "once more")


@pytest.mark.parametrize("undoes, words", [(False, "could not undo it"), (TimeoutError(), "not known whether")])
def test_what_arbiter_cannot_undo_is_left_to_a_person_by_an_alert(undoes, words):
    b, case, fix = approved(True, state="learn")
    b.target.undoes = undoes
    out = approvals.rollback(b.store, b.cfg, b.target, fix["fix_id"], WHO, "it made things worse")
    told, = b.alerts("undo_by_hand")
    assert out["undone_at_target"] is False and words in told["message"] and told["subject"] == fix["fix_id"] and b.get(case, "cases")["state"] == "review"
    approvals.record_rollback(b.store, b.get(fix), again=True)
    assert len(b.alerts("undo_by_hand")) == 1 == len(b.log("fix.rolled_back"))


def test_what_cannot_be_rolled_back():
    b, _, fix = approved()
    for fid, words in ((fix["fix_id"], "only a shipped fix"), ("gone", "only a shipped fix")):
        with pytest.raises(ApprovalError, match=words):
            approvals.rollback(b.store, b.cfg, b.target, fid, WHO, WHY)
    b, _, fix = approved(True, type="decision_brief")
    with pytest.raises(ApprovalError, match="cannot be undone"):
        approvals.rollback(b.store, b.cfg, b.target, fix["fix_id"], WHO, WHY)
    b, case, fix = approved(True, state="act")
    assert approvals.rollback(b.store, b.cfg, b.target, fix["fix_id"], WHO, WHY)["state"] == "reverted" and b.get(case, "cases")["state"] == "act"


# ---- the admin's side --------------------------------------------------------------------------------------------
@pytest.mark.parametrize("policy_, change, words", [
    ({}, {"unlocked": True}, "needs no unlock"), ({"unlock": True}, {"unlocked": "yes"}, "true or false"), ({"unlock": True}, {"unlocked": 1}, "true or false"), ({}, {"min_confidence": 0.49}, "between"), ({}, {"min_confidence": 1.01}, "between"), ({}, {"min_confidence": True}, "between"), ({}, {"min_confidence": "0.9"}, "between"),
    ({}, {"mode": "on"}, "manual or auto"), ({"unlock": True}, {"mode": "auto"}, "unlock it"), ({"unlock": True, "unlocked": True}, {"mode": "auto", "unlocked": False}, "unlock it"), ({"unlock": True, "unlocked": "yes"}, {"mode": "auto"}, "unlock it"),
    ({}, {"min_confidence": 0.5}, None), ({}, {"min_confidence": 1.0}, None), ({}, {"min_confidence": 1}, None), ({}, {"mode": "auto"}, None), ({"unlock": True}, {"mode": "manual"}, None), ({"unlock": True}, {"mode": "auto", "unlocked": True}, None), ({"unlock": True, "unlocked": True}, {"mode": "auto"}, None), ({"unlock": True}, {"unlocked": False}, None), ({}, {}, None)])
def test_which_changes_of_a_mode_make_sense(policy_, change, words):
    if words is None:
        return approvals.check_mode(policy_, change)
    with pytest.raises(ApprovalError, match=words):
        approvals.check_mode(policy_, change)


def test_setting_a_mode_keeps_what_is_not_named():
    b = Board()
    put = lambda t="ontology_page", **kw: approvals.set_mode(b.store, b.cfg, t, "admin", **kw)  # noqa: E731
    assert put(mode="auto")["min_confidence"] == 0.85 and put(min_confidence=0.9) == {**b.cfg.get("approval.types.ontology_page"), "mode": "auto", "min_confidence": 0.9}
    assert put("explanation", unlocked=True)["mode"] == "manual" and put("explanation", mode="auto")["unlocked"] is True and put("explanation", unlocked=False)["mode"] == "manual"
    assert setting(b.store, "approval")["types"].keys() == {"ontology_page", "explanation"} and b.log("approval.mode_set")[0]["detail"] == {"mode": "auto", "min_confidence": 0.85, "unlocked": None}
    with pytest.raises(ApprovalError, match="unknown fix type"):
        put("other", mode="auto")


def test_one_regression_suspends_and_only_an_admins_auto_lifts_it():
    b = auto()
    case = b.case()
    for t, mode in (("ontology_page", "auto"), ("data_incident", "auto"), ("ontology_page", "manual")):
        b.fix(case, t, "watching", mode=mode)
    assert approvals.suspend_for_case(b.store, b.cfg, case["case_id"], "a regression") == ["ontology_page"], "only what is in auto mode can be taken out of it"
    now = _eff(b).get("approval.types.ontology_page")
    assert now["mode"] == "manual" and now["suspended"] == {"reason": "a regression", "at": util.iso(), "subject": case["case_id"]} and "ontology page" in b.alerts("auto_suspended")[0]["message"] and b.log("approval.auto_suspended")
    assert approvals.suspend(b.store, b.cfg, "ontology_page", "again") is False
    assert "suspended" in approvals.set_mode(b.store, b.cfg, "ontology_page", "admin", min_confidence=0.9) and "suspended" not in approvals.set_mode(b.store, b.cfg, "ontology_page", "admin", mode="auto")


def test_alerts_are_kept_one_by_one_and_read_newest_first():
    b = Board()
    for i in range(3):
        approvals.alert(b.later().store, "work_dead", f"m{i}", "s")
    assert [a["message"] for a in approvals.alerts(b.store)] == ["m2", "m1", "m0"] and len(approvals.alerts(b.store, limit=2)) == 2 and set(approvals.alerts(b.store)[0]) == {"id", "kind", "message", "subject", "time", "seen"}
    assert approvals.alerts_seen(b.store, "ann") == 3 and approvals.alerts(b.store, unseen=True) == [] and len(approvals.alerts(b.store)) == 3 and b.log("alerts.seen")[0]["detail"] == {"count": 3}
    assert approvals.alerts_seen(b.store, "ann") == 0 and len(b.log("alerts.seen")) == 1


@pytest.mark.parametrize("ftype, undoes, ok", [("ontology_page", True, True), ("ontology_page", False, False), ("reply", True, False)])
def test_a_rollback_is_rehearsed(ftype, undoes, ok):
    b = Board()
    b.target.undoes = undoes
    set_setting(b.store, "rollback_tested", {"data_incident": True}, "admin")
    assert approvals.rehearse_rollback(b.store, b.cfg, b.target, ftype, "admin") is ok and setting(b.store, "rollback_tested") == {"data_incident": True, ftype: ok} and b.log("approval.rollback_rehearsed")[0]["detail"] == {"ok": ok}


@pytest.mark.parametrize("states, clean", [(["confirmed"] * 20, 20), (["confirmed"] * 19, 19), (["confirmed"] * 20 + ["rejected"], 0), (["reverted"] + ["approved", "watching", "drafted", "handed_off"], 3), (["confirmed", "failed", "confirmed"], 1), (["confirmed", "overturned", "confirmed", "confirmed"], 2), (["confirmed", "no help", "confirmed"], 1), ([], 0)])
def test_a_long_clean_record_is_worth_a_recommendation(states, clean):
    b = Board()
    for s in states:
        case = b.later().case()
        if s == "overturned":
            b.verdict(case, review_outcome="overturned")
        b.fix(case, state=s if s not in ("overturned", "no help") else "confirmed", decided_at=util.iso(), watch_result={"helped": s != "no help"})
    row = {r["type"]: r for r in approvals.earned_autonomy(b.store, b.cfg)}["ontology_page"]
    assert (row["clean_run"], row["recommended"], row["needed"]) == (clean, clean >= 20, 20)
    policy(b, suspended={"reason": "x"})
    assert not approvals.earned_autonomy(b.store, b.cfg)[0]["recommended"]


def test_what_the_admin_sees_of_each_type():
    b = auto("explanation", unlocked=True)
    rows = {r["type"]: r for r in approvals.earned_autonomy(b.store, b.cfg)}
    assert list(rows) == list(b.cfg.get("approval.types"))
    assert rows["explanation"] == {"type": "explanation", "mode": "auto", "clean_run": 0, "needed": 20, "min_confidence": 0.95, "needs_proof": False, "undoable": False, "unlock": True, "unlocked": True, "suspended": None, "rollback_tested": True, "recommended": False}
    assert (rows["ontology_page"]["needs_proof"], rows["ontology_page"]["undoable"], rows["ontology_page"]["unlock"], rows["ontology_page"]["rollback_tested"]) == (True, True, False, False)
