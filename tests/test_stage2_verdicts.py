"""Stage 2 exit test: twenty past cases receive verdicts that a human reviewer agrees with.

Stages 1 and 2 read traces only and change nothing: reruns and outbound are off.
"""
import pytest

from core import approvals, pipeline


def test_exit_twenty_cases_get_the_verdict_a_reviewer_would(stage2):
    rows = stage2.labelled()
    assert len(rows) >= 20
    wrong = [(e, v["verdict"]) for _, e, v in rows if v["verdict"] != e["verdict"]]
    assert not wrong, wrong
    assert {v["verdict"] for _, _, v in rows} == {"ai_wrong", "data_wrong", "belief_wrong", "org_disagrees", "unresolved"}


def test_nothing_was_rerun_and_nothing_left_the_system(stage2):
    store = stage2.store
    assert store.count("reruns") == 0
    assert not store.select("activity_log", {"action": "fix.handed_off"})
    assert not [f for f in store.select("fixes") if f["state"] in approvals.DONE]
    assert {f["value"]["reason"] for f in store.select("findings", {"claim": "skipped", "agent": "hunter"})} <= {"flag_off", "not_applicable"}


def test_belief_and_low_confidence_verdicts_wait_for_a_person(stage2):
    for case, e, v in stage2.labelled():
        if v["verdict"] in ("belief_wrong", "unresolved") or v["confidence"] < stage2.cfg.threshold("review_confidence"):
            assert case["state"] == "review", (case["state"], v)


def test_a_model_never_issues_a_verdict(stage2):
    assert {v["rule"] for v in stage2.store.select("verdicts")} <= {"ai_wrong", "ai_wrong_failed_turn", "data_wrong", "org_disagrees", "belief_wrong", "none", "binding_precedent", "known_pattern", "human_review"}


def test_manual_approval_needs_a_named_person_and_a_written_reason(make_world):
    w = make_world(investigate=True)
    fix = w.store.select("fixes", {"state": "awaiting_approval", "type": "data_incident"})[0]
    with pytest.raises(approvals.ApprovalError):
        approvals.decide(w.store, w.base, w.platform, fix["fix_id"], "approver@example.invalid", "approved", "ok")
    with pytest.raises(approvals.ApprovalError):
        approvals.decide(w.store, w.base, w.platform, fix["fix_id"], "", "approved", "A perfectly good reason.")
    out = approvals.decide(w.store, w.base, w.platform, fix["fix_id"], "approver@example.invalid", "approved", "The table is nine days stale; the engineer must know.")
    assert out["state"] == "approved" and out["mode"] == "manual"       # held: outbound ships off
    record = w.store.select("approvals", {"fix_id": fix["fix_id"]})[0]
    assert record["approver"] == "approver@example.invalid" and record["reason"] and record["digest"] == approvals.digest(fix)       # the text stays on the fix, where it can be erased
    assert not w.store.select("activity_log", {"action": "fix.handed_off"})
    # Outbound is switched on by an admin: the held fix leaves.
    w.flags(outbound=True)
    assert approvals.release_held(w.store, w.base, w.platform) == 1
    assert w.store.get("fixes", fix["fix_id"])["state"] == "handed_off"


def test_rejection_with_a_reason_sends_the_case_back_to_a_person(make_world):
    w = make_world(investigate=True)
    fix = w.store.select("fixes", {"state": "awaiting_approval", "type": "decision_brief"})[0]
    approvals.decide(w.store, w.base, w.platform, fix["fix_id"], "approver@example.invalid", "rejected", "The brief names the wrong second definition.")
    assert pipeline.advance(w.store, w.base, w.platform, fix["case_id"]) == "review"


def test_a_reviewer_can_overturn_and_the_overturn_is_counted(make_world):
    from agents.auditor import agent as auditor
    w = make_world(investigate=True)
    case = w.case_for("B1")
    assert case["state"] == "review"
    with pytest.raises(ValueError):
        pipeline.review(w.store, w.base, w.platform, case["case_id"], "rev@example.invalid", "confirmed", "short")
    pipeline.review(w.store, w.base, w.platform, case["case_id"], "rev@example.invalid", "overturned", "The certified source was restated last week.", "data_wrong")
    assert w.verdict(case["case_id"])["verdict"] == "data_wrong" and w.verdict(case["case_id"])["rule"] == "human_review"
    assert auditor.report(w.store, w.base)["overturned"] == 1
    assert {f["type"] for f in w.store.select("fixes", {"case_id": case["case_id"]})} >= {"data_incident", "reply"}


def test_reply_waits_until_the_fix_has_shipped(make_world):
    w = make_world(investigate=True)
    case = w.case_for("S1")
    assert case["state"] == "review"          # this platform cannot work out a figure on two versions: a late table is a suspicion, and a person confirms it
    pipeline.review(w.store, w.base, w.platform, case["case_id"], "rev@example.invalid", "confirmed", "The table had stopped loading.")
    states = {f["type"]: f["state"] for f in w.store.select("fixes", {"case_id": case["case_id"]})}
    assert states["data_incident"] == "awaiting_approval" and states["reply"] == "drafted"


def test_targeted_follow_up_only_when_it_would_change_the_verdict(stage2):
    noise = stage2.case_for("N1")
    assert [f for f in stage2.store.select("fixes", {"case_id": noise["case_id"]}) if f["type"] == "follow_up"]
    unverifiable = stage2.case_for("U1")
    assert not [f for f in stage2.store.select("fixes", {"case_id": unverifiable["case_id"]}) if f["type"] == "follow_up"]
