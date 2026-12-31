"""What the review could do to the app, one test each. Each of these fails on the code as it was before."""

import pytest

from core import approvals, controls, duties, log, privacy, review
from core.log import setting
from control.people import A1, A2, APP, GOV, REV, REV2, WHY, waiting


def _asker(world, case):
    """Give one of the case's questions to a person on staff."""
    world.store.update("turns_redacted", {"turn_id": case["turn_id"]}, {"person_hash": privacy.hash_person(REV, world.base)})


def test_no_single_admin_completes_the_chain_from_switch_to_send(api):
    s = api.store
    fix = waiting(s)[0]
    out = api("PUT", "/admin/features", "admin", A1, {"flags": {"outbound": True}, "reason": WHY})
    assert out.status_code == 202 and not api.world.cfg.flag("outbound")
    rid = out.json()["request_id"]
    assert api("POST", f"/changes/{rid}/decide", "admin", A1, {"decision": "approved", "reason": WHY}).status_code == 403
    assert api("POST", f"/changes/{rid}/decide", "admin", A1.upper(), {"decision": "approved", "reason": WHY}).status_code == 403
    assert api("POST", f"/fixes/{fix['fix_id']}/decide", "admin", A1, {"decision": "approved", "reason": WHY, "digest": approvals.digest(fix)}).status_code == 200
    assert s.get("fixes", fix["fix_id"])["state"] == "approved" and not s.count("activity_log", {"action": "fix.sent"})
    assert api("POST", f"/changes/{rid}/decide", "admin", A2, {"decision": "approved", "reason": WHY}).json()["request"]["state"] == "applied"
    assert s.get("fixes", fix["fix_id"])["state"] in approvals.DONE         # the second admin's step is what lets it leave
    assert api("PUT", "/admin/features", "admin", A1, {"flags": {"outbound": False}}).status_code == 200 and not api.world.cfg.flag("outbound")


def test_nobody_judges_their_own_complaint_or_approves_its_fix(api):
    s = api.store
    case = s.select("cases", {"state": "review"})[0]
    _asker(api.world, case)
    r = api("POST", f"/cases/{case['case_id']}/review", "reviewer", REV, {"outcome": "confirmed", "reason": WHY})
    assert r.status_code == 403 and "complaint" in r.json()["detail"]
    fix = waiting(s)[0]
    _asker(api.world, s.get("cases", fix["case_id"]))
    assert api("POST", f"/fixes/{fix['fix_id']}/decide", "approver", REV, {"decision": "approved", "reason": WHY, "digest": approvals.digest(fix)}).status_code == 403


def _overturn(api, person):
    s = api.store
    for case in s.select("cases", {"state": "review"}):
        current = approvals.current_verdict(s, case["case_id"])
        if current["verdict"] != "data_wrong":
            r = api("POST", f"/cases/{case['case_id']}/review", "reviewer", person, {"outcome": "overturned", "verdict": "data_wrong", "reason": WHY})
            assert r.status_code == 200, r.text
            if waiting(s, case_id=case["case_id"]):
                return case["case_id"]
    pytest.fail("no overturned case drafted a fix")


def test_whoever_overturned_a_verdict_does_not_approve_the_fix_that_follows(api):
    fix = waiting(api.store, case_id=_overturn(api, A1))[0]
    body = {"decision": "approved", "reason": WHY, "digest": approvals.digest(fix)}
    assert api("POST", f"/fixes/{fix['fix_id']}/decide", "admin", A1, body).status_code == 403
    assert api("POST", f"/fixes/{fix['fix_id']}/decide", "admin", A2, body).status_code == 200


def test_a_second_look_is_drawn_and_is_somebody_elses(api):
    s = api.store
    case = s.select("cases", {"state": "review"})[0]
    assert api("POST", f"/cases/{case['case_id']}/review", "reviewer", REV, {"outcome": "closed_no_action", "reason": WHY}).status_code == 200
    look = {"agrees": True, "reason": WHY}
    assert api("POST", f"/cases/{case['case_id']}/second-look", "reviewer", REV2, look).status_code == 409           # the Auditor did not draw it
    log.set_setting(s, "audit.queue", [case["case_id"]], "auditor")
    assert api("POST", f"/cases/{case['case_id']}/second-look", "reviewer", REV, look).status_code == 403
    assert api("POST", f"/cases/{case['case_id']}/second-look", "reviewer", REV2, look).status_code == 200


def test_a_second_look_that_disagrees_reopens_the_case_and_retires_what_was_learned(world):
    s = world.store
    from rules import precedents
    fix = waiting(s)[0]
    case = s.get("cases", fix["case_id"])
    was = approvals.current_verdict(s, case["case_id"])
    pid = precedents.record(s, case, was, "what was decided", actor="test")
    wanted = "org_disagrees" if was["verdict"] != "org_disagrees" else "belief_wrong"
    review.second_look(s, world.base, case["case_id"], REV2, False, WHY, wanted)
    now, again = approvals.current_verdict(s, case["case_id"]), s.get("cases", case["case_id"])
    assert now["verdict"] == wanted and s.get("verdicts", was["verdict_id"])["superseded"]
    assert again["state"] == "act" and again["reopened"] == (case["reopened"] or 0) + 1 and s.get("fixes", fix["fix_id"])["state"] == "rejected"
    p = s.get("precedents", pid)
    assert p["state"] == "retired" or case["case_id"] not in p["cases"]
    assert s.count("work", {"subject": case["case_id"], "state": "queued"}) == 1           # a worker drafts for the corrected verdict


def test_a_typed_name_does_not_clear_the_compliance_gate(api):
    out = api("PUT", "/admin/gate", "admin", A1, {"dependencies": {"model_serving": True}, "reviewed_by": "The Compliance Owner", "reason": WHY})
    if out.status_code == 400:
        name = api("GET", "/admin/gate").json()["dependencies"][0]["dependency"]
        out = api("PUT", "/admin/gate", "admin", A1, {"dependencies": {name: True}, "reviewed_by": "The Compliance Owner", "reason": WHY})
    assert out.status_code == 202 and not (setting(api.store, "compliance") or {}).get("dependencies")
    api.settle(out)
    after = setting(api.store, "compliance")
    assert after["recorded_by"] == A2 and after["dependencies"]


def test_the_stop_switch_is_everybodys_to_press_and_two_admins_to_release(api):
    for role, person in (("reviewer", REV), ("approver", APP), ("governance", GOV), ("admin", A1)):
        assert api("POST", "/ops/stop", role, person, {"on": True}).status_code == 200 and controls.stopped(api.store)
        asked = api("POST", "/ops/stop", "admin", A1, {"on": False, "reason": WHY})
        assert asked.status_code == 202 and controls.stopped(api.store)
        api.settle(asked)
        assert not controls.stopped(api.store)
    api("POST", "/ops/stop", "reviewer", REV, {"on": True})
    assert api("POST", "/ops/stop", "admin", A1, {"on": False}).status_code == 400                       # no reason, no request


def test_a_request_is_void_once_what_it_would_change_has_moved(api):
    asked = api("PUT", "/approval-modes/ontology_page", "admin", A1, {"min_confidence": 0.7, "reason": WHY}).json()["request_id"]
    assert api("PUT", "/approval-modes/ontology_page", "admin", A2, {"min_confidence": 0.99}).status_code == 200        # stricter: at once
    late = api("POST", f"/changes/{asked}/decide", "admin", A2, {"decision": "approved", "reason": WHY})
    assert late.status_code == 409 and api.store.get("change_requests", asked)["state"] == "stale"
    assert approvals.type_policy(api.world.cfg, "ontology_page")["min_confidence"] == 0.99


def test_a_loser_is_told_who_decided(world):
    s, fix = world.store, waiting(world.store)[0]
    approvals.decide(s, world.base, world.platform, fix["fix_id"], APP, "rejected", WHY)
    with pytest.raises(approvals.AlreadyDecided, match=APP):
        approvals.decide(s, world.base, world.platform, fix["fix_id"], A1, "approved", WHY)
    assert s.count("approvals", {"fix_id": fix["fix_id"]}) == 1


@pytest.mark.parametrize("field", ["title", "target", "draft", "patch", "proof", "type"])
def test_a_field_changed_after_approval_keeps_the_fix_from_leaving(world, field):
    s, fix = world.store, waiting(world.store)[0]
    approvals.decide(s, world.base, world.platform, fix["fix_id"], APP, "approved", WHY)
    s.update("fixes", {"fix_id": fix["fix_id"]}, {field: {"changed": True} if field in ("patch", "proof") else "explanation" if field == "type" else "changed"})
    world.flags(outbound=True)
    approvals.release_held(s, world.base, world.platform)
    now = s.get("fixes", fix["fix_id"])
    assert now["state"] == "awaiting_approval" and not s.count("activity_log", {"action": "fix.sent", "subject": fix["fix_id"]})
    assert s.count("alerts", {"kind": "approval_text_changed", "subject": fix["fix_id"]}) == 1


def test_the_digest_of_another_text_decides_nothing(api):
    fix = waiting(api.store)[0]
    api.store.update("fixes", {"fix_id": fix["fix_id"]}, {"draft": "A different text."})
    r = api("POST", f"/fixes/{fix['fix_id']}/decide", "approver", APP, {"decision": "approved", "reason": WHY, "digest": approvals.digest(fix)})
    assert r.status_code == 409 and api.store.get("fixes", fix["fix_id"])["state"] == "awaiting_approval"
    assert api("POST", f"/fixes/{fix['fix_id']}/decide", "approver", APP, {"decision": "approved", "reason": WHY}).status_code == 400


class Silent:
    """A target that took the fix, or did not, and never answered."""

    def __init__(self, real):
        self._real, self.calls = real, 0

    def __getattr__(self, name):
        return getattr(self._real, name)

    def send(self, fix, case):
        self.calls += 1
        raise TimeoutError("no answer")


def test_a_send_without_an_answer_is_looked_at_and_never_repeated(world):
    s, fix, quiet = world.store, waiting(world.store)[0], None
    world.flags(outbound=True)
    quiet = Silent(world.platform)
    approvals.decide(s, world.base, quiet, fix["fix_id"], APP, "approved", WHY)
    for _ in range(4):
        approvals.release_held(s, world.base, quiet)
    assert quiet.calls == 1 and s.get("fixes", fix["fix_id"])["state"] == "check_at_target"
    done = approvals.at_target(s, world.base, quiet, fix["fix_id"], APP, True, WHY)
    assert done["state"] in approvals.DONE and quiet.calls == 1


def test_a_draft_goes_back_for_a_reason_from_the_list_and_comes_again(api):
    fix = waiting(api.store)[0]
    body = {"decision": "sent_back", "reason": WHY, "digest": approvals.digest(fix)}
    assert api("POST", f"/fixes/{fix['fix_id']}/decide", "approver", APP, body).status_code == 400
    assert api("POST", f"/fixes/{fix['fix_id']}/decide", "approver", APP, {**body, "sent_back": "I do not like it"}).status_code == 400
    assert api("POST", f"/fixes/{fix['fix_id']}/decide", "approver", APP, {**body, "sent_back": "unclear_wording"}).status_code == 200
    assert api.store.get("cases", fix["case_id"])["state"] == "review"
    assert api("POST", f"/cases/{fix['case_id']}/review", "reviewer", REV, {"outcome": "confirmed", "reason": WHY}).status_code == 200
    again = waiting(api.store, case_id=fix["case_id"])
    assert again and all(f["fix_id"] != fix["fix_id"] for f in again)


def test_what_staff_typed_is_not_in_the_log_or_the_export(api):
    fix = waiting(api.store)[0]
    typed = "Zebulon Quackenbush, MRN 88431277, says the figure is right."
    assert api("POST", f"/fixes/{fix['fix_id']}/decide", "approver", APP, {"decision": "rejected", "reason": typed}).status_code == 200
    export = api("GET", "/audit/export", "governance", GOV).text
    assert "fix.rejected" in export
    for text in (export, repr(api.store.select("activity_log")), repr(api.store.select("staff_notes")), repr(api.store.select("fixes"))):
        assert "Quackenbush" not in text and "88431277" not in text
    entry = [e for e in api("GET", "/audit?action=fix.rejected", "governance", GOV).json()["entries"]]
    assert "says the figure is right" in repr(entry)                       # put back, redacted, for the people who audit


def test_the_log_reads_the_same_on_every_screen(api):
    api("PUT", "/admin/features", "admin", A1, {"flags": {"reruns": False}})
    api("GET", "/admin/gate", "none", "nosy@example.invalid")
    seen = api("GET", "/ops", "reviewer", REV).json()["activity"]
    assert seen and not [a for a in seen if a["action"].startswith(log.AUDIT_ONLY)]
    assert [a for a in api("GET", "/ops", "admin", A1).json()["activity"] if a["action"] == "features.changed"]


def test_refusals_are_logged_in_summary(api):
    for _ in range(110):
        assert api("PUT", "/admin/features", "reviewer", REV, {"flags": {"outbound": True}}).status_code in (403, 429)
    rows = api.store.select("activity_log", {"action": "auth.refused", "actor": REV}, order="time asc")
    assert 3 <= len(rows) <= 6 and rows[0]["detail"]["count"] == 1 and max(r["detail"]["count"] for r in rows) >= 10


def test_reading_many_raw_questions_raises_one_alert(api, monkeypatch):
    monkeypatch.setattr(api.main, "RAW_READS_PER_DAY", 5)
    for c in api.store.select("cases", limit=9):
        assert api("GET", f"/cases/{c['case_id']}", "reviewer", REV).status_code == 200
    assert api.store.count("alerts", {"kind": "restricted_read_volume"}) == 1 and api.store.count("activity_log", {"action": "restricted.viewed", "actor": REV}) == 9


def test_two_changes_at_once_both_land(world):
    import threading
    s = world.store
    names = ["reruns", "hosted_models", "genie_one_mcp", "redaction_model"]
    names = [n for n in names if n in world.cfg.get("features")]
    threads = [threading.Thread(target=duties.request, args=(s, "features", "", {"flags": {n: True}}, A1, WHY, world.base)) for n in names]
    [t.start() for t in threads], [t.join() for t in threads]
    assert all(world.cfg.flag(n) for n in names)


def test_one_person_mode_works_and_is_shown_as_an_incident(world):
    from core import incidents
    s, alone = world.store, world.base
    alone.data = {**alone.data, "duties": {"two_person": False}} if hasattr(alone, "data") else alone.data
    out = duties.request(s, "features", "", {"flags": {"outbound": True}}, A1, WHY, alone)
    assert out["state"] == "applied" and s.count("activity_log", {"action": "duties.one_person"}) == 1
    duties.request(s, "features", "", {"flags": {"auto_mode": True}}, A1, WHY, alone)
    assert s.count("activity_log", {"action": "duties.one_person"}) == 2 and s.count("alerts", {"kind": "one_person_mode", "seen": False}) == 1
    assert incidents.listing(s, world.cfg, "open")["incidents"] is not None


def test_a_setting_change_is_logged_with_what_it_replaced(world):
    log.set_setting(world.store, "budget", {"x": 1}, A1)
    log.set_setting(world.store, "budget", {"x": 2}, A1)
    said = {r["detail"]["value"].get("x"): r for r in world.store.select("activity_log", {"action": "setting.changed", "subject": "budget"}) if isinstance(r["detail"].get("value"), dict)}
    first, last = said[1], said[2]
    assert last["detail"]["before"] == first["detail"]["after"] == log.digest_of({"x": 1}) and last["detail"]["after"] == log.digest_of({"x": 2})


def test_a_drawn_sample_is_looked_at_once_and_keeps_its_outcome(api):
    s = api.store
    case = next(c for c in s.select("cases", {"state": ("in", ["act", "prove", "close", "learn"]), "planted": False}))
    v = approvals.current_verdict(s, case["case_id"])
    s.insert("audit_samples", {"sample_id": "smp_1", "verdict_id": v["verdict_id"], "case_id": case["case_id"], "stratum": "rule", "probability": 0.1, "drawn_at": v["created_at"]})
    look = {"agrees": True, "reason": WHY}
    assert api("POST", f"/cases/{case['case_id']}/second-look", "reviewer", REV2, look).status_code == 200
    assert s.get("audit_samples", "smp_1")["outcome"] == "agreed" and s.get("audit_samples", "smp_1")["decided_at"]
    assert api("POST", f"/cases/{case['case_id']}/second-look", "reviewer", REV, look).status_code == 409


def test_a_disagreement_needs_a_verdict_and_another_one(api):
    s = api.store
    case = next(c for c in s.select("cases", {"state": ("in", ["act", "prove", "close", "learn"]), "planted": False}))
    log.set_setting(s, "audit.queue", [case["case_id"]], "auditor")
    now = approvals.current_verdict(s, case["case_id"])
    path = f"/cases/{case['case_id']}/second-look"
    assert api("POST", path, "reviewer", REV2, {"agrees": False, "reason": WHY}).status_code == 400
    assert api("POST", path, "reviewer", REV2, {"agrees": False, "reason": WHY, "verdict": now["verdict"], "sub_cause": now["sub_cause"]}).status_code == 400
    assert approvals.current_verdict(s, case["case_id"]) == now
