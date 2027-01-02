"""Who may not do what, and which changes wait for a second admin: every pair of people, every kind of change, each split by hand."""
from datetime import timedelta

import pytest

from core import approvals, controls, duties, gate, learning, privacy, util
from core.config import Config, effective
from core.log import set_setting, setting
from tests.behaviour.desk import BASE, START, WHO, Board

ANN, BOB = "ann@example.invalid", "bob@example.invalid"
REASON = "We agreed this last week."


def alone():
    return Config({**BASE.data, "duties": {"two_person": False}})


@pytest.mark.parametrize("a, b, same", [(ANN, ANN, True), (ANN, " ANN@example.invalid ", True), (ANN, BOB, False), ("", "", False), (None, None, False), (ANN, None, False), (None, ANN, False)])
def test_the_same_person(a, b, same):
    assert duties.same_person(a, b) is same


@pytest.mark.parametrize("value, on", [(False, False), (True, True), (None, True), ("false", True), (0, True)])
def test_only_a_plain_no_switches_it_off(value, on):
    assert duties.two_person(Config({**BASE.data, "duties": {"two_person": value}})) is on and duties.two_person(Config({k: v for k, v in BASE.data.items() if k != "duties"})) is True


def test_who_may_not_decide_what():
    b = Board()
    who = privacy.hash_person(ANN, b.cfg)
    mine, other = b.case(person=who), b.case()
    later = b.add("turns_redacted", person_hash=who, conversation_id="z")
    joined = b.case(turn_ids=[later["turn_id"]])
    fixes = {c["case_id"]: b.fix(c)["fix_id"] for c in (mine, other, joined)}
    why = lambda action, subject, person=ANN: duties.conflict(b.store, action, subject, person, b.cfg)  # noqa: E731
    for c in (mine, joined):
        assert "raised one of the complaints" in why("case.review", c["case_id"]) and "raised one of the complaints" in why("case.rule", c["case_id"]) and "raised one of the complaints" in why("case.second_look", c["case_id"]) and "somebody else decides on its fix" in why("fix.decide", fixes[c["case_id"]]) and why("fix.decide", fixes[c["case_id"]], BOB) is None
    assert all(why(a, s) is None for a, s in (("case.review", other["case_id"]), ("fix.decide", fixes[other["case_id"]]), ("fix.decide", "gone"), ("case.review", "gone"), ("proposal.decide", "gone"), ("change.approve", "gone")))
    b.verdict(other, reviewer=ANN, review_outcome="confirmed")
    assert why("fix.decide", fixes[other["case_id"]]) is None and "a second look needs a different person" in why("case.second_look", other["case_id"]) and why("case.second_look", other["case_id"], BOB) is None
    for kw in ({"review_outcome": "overturned"}, {"review_outcome": "confirmed", "rule": "human_review"}):
        c = b.case()
        f = b.fix(c)
        b.verdict(c, reviewer=ANN, **kw), b.verdict(c, reviewer=BOB, review_outcome="confirmed")
        assert "you changed the verdict" in why("fix.decide", f["fix_id"]) and why("fix.decide", f["fix_id"], BOB) is None
    c = b.case()
    b.verdict(c, reviewer=BOB), b.add("approvals", case_id=c["case_id"], fix_id="f", approver=ANN, decision="approved", mode="manual")
    assert "you decided on a fix that rests" in why("case.second_look", c["case_id"]) and why("case.second_look", c["case_id"], "cy") is None
    p, r = b.add("proposals", proposed_by=ANN, state="proposed"), b.add("change_requests", requested_by=ANN, state="waiting")
    assert "you made this proposal" in why("proposal.decide", p["proposal_id"]) and why("proposal.decide", p["proposal_id"], BOB) is None and "you asked for this change" in why("change.approve", r["request_id"]) and why("change.approve", r["request_id"], BOB) is None
    assert all("named person" in why("case.review", other["case_id"], x) for x in (None, "", "  ")) and "no rule says" in why("case.open", "x")
    with pytest.raises(duties.NotAllowed, match=r"^You raised .*judges it\.$"):
        duties.check(b.store, "case.review", mine["case_id"], ANN, b.cfg)
    duties.check(b.store, "case.review", mine["case_id"], BOB, b.cfg)


def test_with_one_person_it_is_logged_each_time_and_told_once():
    b = Board()
    p = b.add("proposals", proposed_by=ANN, state="proposed")
    assert duties.conflict(b.store, "proposal.decide", p["proposal_id"], BOB, alone()) is None and b.log("duties.one_person") == []
    for _ in range(2):
        assert duties.conflict(b.store, "proposal.decide", p["proposal_id"], ANN, alone()) is None
    a, _ = b.log("duties.one_person")
    assert (a["actor"], a["subject"], a["detail"]["action"]) == (ANN, p["proposal_id"], "proposal.decide") and "you made this" in a["detail"]["rule"] and len(b.alerts("one_person_mode")) == 1
    b.store.update("alerts", {}, {"seen": True})
    duties.conflict(b.store, "proposal.decide", p["proposal_id"], ANN, alone())
    assert len(b.alerts("one_person_mode")) == 2


# ---- what happens at once and what waits --------------------------------------------------------------------------------------------
def ask(b, action, subject, change, by=ANN, reason=REASON, cfg=None):
    return duties.request(b.store, action, subject, change, by, reason, cfg or b.cfg)


def test_switches():
    b = Board()
    out = ask(b, "features", "", {"flags": {"outbound": True, "auto_mode": True, "reruns": True, "clustering": False}})
    assert out["state"] == "waiting" and out["applied"] == {"flags": {"reruns": True, "clustering": False}} and out["waiting"] == {"flags": {"outbound": True, "auto_mode": True}} and out["why"] == ["outbound would be turned on", "auto mode would be turned on"]
    now = effective(b.cfg, b.store)
    assert now.flag("reruns") and not now.flag("outbound") and not now.flag("auto_mode") and not now.flag("clustering") and b.log("features.changed")[0]["detail"] == {"reruns": True, "clustering": False}
    duties.decide_request(b.store, out["request_id"], BOB, True, REASON, b.cfg)
    assert effective(b.cfg, b.store).flag("outbound") and effective(b.cfg, b.store).flag("reruns")
    assert ask(b, "features", "", {"flags": {"outbound": True}})["state"] == "applied", "already on"
    assert ask(b, "features", "", {"flags": {"outbound": False}}, reason="")["state"] == "applied" and not effective(b.cfg, b.store).flag("outbound")
    for bad in ({}, {"flags": {}}, {"flags": ["outbound"]}, {"flags": {"zz": True}}, {"flags": {"reruns": 1}}, {"flags": {"reruns": "false"}}, {"flags": {"reruns": None}}):
        with pytest.raises(ValueError):
            ask(b, "features", "", bad)


@pytest.mark.parametrize("subject, change, at_once, waits, why", [("ontology_page", {"mode": "auto"}, {}, {"mode": "auto"}, 1), ("ontology_page", {"min_confidence": 0.84}, {}, {"min_confidence": 0.84}, 1), ("ontology_page", {"min_confidence": 0.85}, {"min_confidence": 0.85}, {}, 0), ("ontology_page", {"min_confidence": 0.9, "mode": "auto"}, {"min_confidence": 0.9}, {"mode": "auto"}, 1),
                                                                 ("explanation", {"unlocked": True, "mode": "auto", "min_confidence": 0.6}, {}, {"unlocked": True, "min_confidence": 0.6, "mode": "auto"}, 3), ("explanation", {"unlocked": False, "mode": None}, {"unlocked": False}, {}, 0), ("ontology_page", {"mode": "manual"}, {"mode": "manual"}, {}, 0)])
def test_the_mode_of_a_fix_type(subject, change, at_once, waits, why):
    b = Board()
    out = ask(b, "approval_mode", subject, change)
    assert (out["applied"], out["waiting"], len(out["why"]), out["state"]) == (at_once, waits, why, "waiting" if waits else "applied")
    have = approvals.type_policy(effective(b.cfg, b.store), subject)
    assert all(have[k] == v for k, v in at_once.items()) and all(have.get(k) != v for k, v in waits.items())
    if waits:
        duties.decide_request(b.store, out["request_id"], BOB, True, REASON, b.cfg)
        have = approvals.type_policy(effective(b.cfg, b.store), subject)
        assert all(have[k] == v for k, v in waits.items()) and ask(b, "approval_mode", subject, {k: v for k, v in change.items() if v})["state"] == "applied"


@pytest.mark.parametrize("subject, change, error", [("zz", {"mode": "manual"}, "unknown fix type"), ("ontology_page", {"unlocked": True}, "no unlock"), ("explanation", {"unlocked": 1}, "true or false"), ("explanation", {"mode": "auto"}, "unlock it"), ("ontology_page", {"min_confidence": 0.49}, "between"), ("ontology_page", {"min_confidence": 1.01}, "between"), ("ontology_page", {"min_confidence": True}, "between"), ("ontology_page", {"mode": "AUTO"}, "manual or auto")])
def test_a_mode_that_makes_no_sense(subject, change, error):
    b = Board()
    with pytest.raises(ValueError, match=error):
        ask(b, "approval_mode", subject, change)
    assert b.store.count("change_requests") == 0


@pytest.mark.parametrize("phi, cleared, status", [(True, True, "cleared"), (True, None, "blocked"), (True, False, "blocked"), (True, "yes", "blocked"), (None, None, "blocked"), (False, None, "cleared"), (False, False, "cleared"), (False, True, "cleared")])
def test_who_handles_no_health_data_needs_no_clearance(phi, cleared, status):
    b = Board()
    sheet = {**({} if phi is None else {"handles_phi": phi}), "dependencies": {"d": {"cleared": cleared}}}

    class Ours(type(b.cfg)):
        def compliance(self):
            return sheet
    d, = gate.check(b.store, Ours(b.cfg.data))["dependencies"]
    assert d["status"] == status and d["cleared"] is (cleared if cleared in (True, False) else None)


def test_the_compliance_sheet():
    b = Board()
    sheet = gate.check(b.store, b.cfg)
    one, two = [d["dependency"] for d in sheet["dependencies"] if d["cleared"] is not True][:2]
    check = next(o["check"] for o in sheet["other_checks"] if not o["done"])
    out = ask(b, "gate", "", {"dependencies": {one: True, two: False}, "other_checks": {check: True}, "reviewed_by": "Dana", "reviewed_on": "2026-11-01"})
    assert out["applied"] == {"dependencies": {two: False}} and out["waiting"] == {"dependencies": {one: True}, "other_checks": {check: True}, "reviewed_by": "Dana", "reviewed_on": "2026-11-01"} and len(out["why"]) == 2
    b.later()
    duties.decide_request(b.store, out["request_id"], BOB, True, REASON, b.cfg)
    now = gate.check(b.store, b.cfg)
    cleared = {d["dependency"]: d["cleared"] for d in now["dependencies"]}
    assert cleared[one] is True and cleared[two] is False and {o["check"]: o["done"] for o in now["other_checks"]}[check] and (now["reviewed_by"], now["reviewed_on"], now["recorded_by"], now["recorded_at"]) == ("Dana", "2026-11-01", BOB, util.iso()) and len(b.log("gate.changed")) == 2
    back = ask(b, "gate", "", {"dependencies": {one: None}, "other_checks": {check: False}, "reviewed_by": "Eve"}, reason="")
    assert back["state"] == "applied" and {d["dependency"]: d["cleared"] for d in gate.check(b.store, b.cfg)["dependencies"]}[one] is None and gate.check(b.store, b.cfg)["reviewed_by"] == "Eve" and gate.check(b.store, b.cfg)["reviewed_on"] == "2026-11-01"
    for bad in ({"dependencies": {"zz": True}}, {"other_checks": {"zz": True}}, {"dependencies": {one: 1}}, {"other_checks": {check: None}}):
        with pytest.raises(ValueError):
            ask(b, "gate", "", bad)


def test_the_stop_switch_is_released_by_two():
    b = Board()
    with pytest.raises(ValueError, match="not on"):
        ask(b, "stop_release", "", {})
    controls.set_stop(b.store, True, ANN, "Something is off.")
    out = ask(b, "stop_release", "", {})
    assert out["state"] == "waiting" and out["waiting"] == {"on": False} and controls.stopped(b.store)
    duties.decide_request(b.store, out["request_id"], BOB, True, REASON, b.cfg)
    said = setting(b.store, "stop_switch")
    assert not controls.stopped(b.store) and said["by"] == BOB and said["reason"] and "agreed" not in str(said)


@pytest.mark.parametrize("kind, change, waits", [("rule_review", {}, False), ("threshold", {"from": 0.8, "to": 0.9}, False), ("threshold", {"from": 0.8, "to": 0.8}, False), ("threshold", {"from": 0.8, "to": 0.79}, True), ("threshold", {"from": 0.8}, True), ("threshold", {"from": False, "to": True}, True), ("threshold", {"from": "0.8", "to": "0.9"}, True), ("rule_params", {"from": 0.8, "to": 0.9}, True), ("threshold", None, True)])
def test_a_proposal_that_lets_more_through_waits(kind, change, waits, monkeypatch):
    b, made = Board(), []
    monkeypatch.setattr(learning, "decide_proposal", lambda store, cfg, pid, by, approve, note: made.append((pid, by, approve)) or {})
    p = b.add("proposals", kind=kind, change=change, state="proposed", proposed_by="learner")
    out = ask(b, "proposal", p["proposal_id"], {"approve": True})
    assert out["state"] == ("waiting" if waits else "applied") and made == ([] if waits else [(p["proposal_id"], ANN, True)])
    q = b.add("proposals", kind=kind, change=change, state="proposed", proposed_by="learner")
    assert ask(b, "proposal", q["proposal_id"], {"approve": False})["state"] == "applied" and made[-1] == (q["proposal_id"], ANN, False)
    b.store.update("proposals", {"proposal_id": q["proposal_id"]}, {"state": "approved"})
    for gone in (q["proposal_id"], "zz"):
        with pytest.raises(duties.Moved, match="not waiting"):
            ask(b, "proposal", gone, {"approve": True})


def test_settings_by_name():
    b = Board()
    assert ask(b, "setting", "digest", {"value": 7})["state"] == "applied" and setting(b.store, "digest") == 7
    for name in ("roles", "duties"):
        out = ask(b, "setting", name, {"value": {"x": 1}})
        assert out["state"] == "waiting" and setting(b.store, name) is None
        duties.decide_request(b.store, out["request_id"], BOB, True, REASON, b.cfg)
        assert setting(b.store, name) == {"x": 1}
    for name in ("features", "approval", "compliance", "stop_switch", "thresholds"):
        with pytest.raises(ValueError, match="use the action"):
            ask(b, "setting", name, {"value": 1})
    with pytest.raises(ValueError, match="no value"):
        ask(b, "setting", "digest", {})


# ---- one request ------------------------------------------------------------------------------------------------------------------------
def test_asking():
    b = Board()
    assert ask(b, "zz", "", {}) == {"state": "unknown_action", "request_id": None}
    for kw, error in (({"by": " "}, "named person"), ({"by": None}, "named person"), ({"reason": "too short"}, "10 characters")):
        with pytest.raises(ValueError, match=error):
            ask(b, "setting", "roles", {"value": 1}, **kw)
    out = ask(b, "setting", "roles", {"value": 1})
    r = b.store.get("change_requests", out["request_id"])
    assert (r["state"], r["requested_by"], r["decided_by"], r["created_at"], r["expires_at"], r["change"]) == ("waiting", ANN, None, util.iso(), util.iso(START + timedelta(days=7)), {"value": 1}) and "agreed" not in r["reason"] and b.log("change.requested")[0]["detail"]["why"] == ["who may do what would change"]
    again = ask(b, "setting", "roles", {"value": 1}, by=BOB)
    assert again["request_id"] == out["request_id"] and again["state"] == "waiting" and ask(b, "setting", "roles", {"value": 2})["request_id"] != out["request_id"] and ask(b, "setting", "duties", {"value": 1})["request_id"] != out["request_id"]
    util.set_now(START + timedelta(days=7))
    assert ask(b, "setting", "roles", {"value": 1})["request_id"] != out["request_id"], "the first has expired"


def test_one_person_alone_changes_it_at_once():
    b = Board()
    controls.set_stop(b.store, True, ANN, "Something is off.")
    out = ask(b, "stop_release", "", {}, cfg=alone())
    assert out["state"] == "applied" and out["applied"] == {"on": False} and out["waiting"] == {} and out["why"] and not controls.stopped(b.store) and b.log("duties.one_person")[0]["subject"] == "stop_release" and b.store.count("change_requests") == 0
    assert ask(b, "setting", "roles", {"value": 3}, cfg=alone())["applied"] == {"value": 3} and setting(b.store, "roles") == 3 and b.log("duties.one_person")[1]["subject"] == "setting:roles"


def test_deciding():
    b = Board()
    rid = ask(b, "setting", "roles", {"value": 1})["request_id"]
    say = lambda by=BOB, ok=True, reason=REASON, rid=rid: duties.decide_request(b.store, rid, by, ok, reason, b.cfg)  # noqa: E731
    for kw, error in (({"ok": 1}, "approved or rejected"), ({"rid": "zz"}, "no such request"), ({"reason": "short"}, "10 characters"), ({"by": ANN}, "second admin")):
        with pytest.raises(ValueError, match=error):
            say(**kw)
    b.later()
    r = say(ANN, False)
    assert (r["state"], r["decided_by"], r["decided_at"]) == ("rejected", ANN, util.iso()) and setting(b.store, "roles") is None and [a["action"] for a in b.store.select("activity_log", {"subject": rid})] == ["change.requested", "change.rejected"]
    with pytest.raises(duties.Moved, match=f"already decided: rejected by {ANN}"):
        say()
    two = ask(b, "setting", "roles", {"value": 1})["request_id"]
    r = say(rid=two)
    assert r["state"] == "applied" and r["decision_reason"] and setting(b.store, "roles") == 1 and [len(b.log(f"change.{x}", two)) for x in ("approved", "applied", "rejected", "failed")] == [1, 1, 0, 0] and b.log("change.applied")[0]["detail"]["change"] == {"value": 1}


def test_a_request_that_time_or_somebody_overtook():
    b = Board()
    rid = ask(b, "setting", "roles", {"value": 1})["request_id"]
    set_setting(b.store, "roles", {"someone": "else"}, "x")
    with pytest.raises(duties.Moved, match="has changed since"):
        duties.decide_request(b.store, rid, BOB, True, REASON, b.cfg)
    assert b.store.get("change_requests", rid)["state"] == "stale" and len(b.log("change.stale")) == 1
    b.later()
    for left, ok in ((1, True), (0, False)):
        rid = ask(b, "setting", "roles", {"value": left})["request_id"]
        at = util.now()
        util.set_now(at + timedelta(days=7) - timedelta(seconds=left))
        shown = {r["request_id"]: r["state"] for r in duties.waiting(b.store)}
        if ok:
            assert shown[rid] == "waiting" and duties.decide_request(b.store, rid, BOB, True, REASON, b.cfg)["state"] == "applied"
        else:
            assert shown[rid] == "expired"
            with pytest.raises(duties.Moved, match="expired"):
                duties.decide_request(b.store, rid, BOB, False, REASON, b.cfg)
            assert b.store.get("change_requests", rid)["state"] == "expired"
    assert [r["state"] for r in duties.waiting(b.store, None)] == ["expired", "applied", "stale"] and len(duties.waiting(b.store, None, limit=2)) == 2 and duties.waiting(b.store) == []


def test_a_change_that_fails_says_so(monkeypatch):
    b = Board()
    rid = ask(b, "setting", "roles", {"value": 1})["request_id"]
    parts, now, _ = duties.ACTIONS["setting"]
    monkeypatch.setitem(duties.ACTIONS, "setting", (parts, now, lambda *a: {}["gone"]))
    with pytest.raises(KeyError):
        duties.decide_request(b.store, rid, BOB, True, REASON, b.cfg)
    assert b.store.get("change_requests", rid)["state"] == "failed" and b.log("change.failed")[0]["detail"] == {"action": "setting", "error": "KeyError"} and b.log("change.applied") == []


def test_two_who_click_together(monkeypatch):
    b = Board()
    rid = ask(b, "setting", "roles", {"value": 1})["request_id"]
    real = privacy.staff_text
    def first(store, subject, by, text):
        if subject == rid and by == BOB:
            store.update("change_requests", {"request_id": rid}, {"state": "rejected", "decided_by": "cy"})
        return real(store, subject, by, text)
    monkeypatch.setattr(privacy, "staff_text", first)
    with pytest.raises(duties.Moved, match="already decided: rejected by cy"):
        duties.decide_request(b.store, rid, BOB, True, REASON, b.cfg)
    assert setting(b.store, "roles") is None


# ---- one proposal --------------------------------------------------------------------------------------------------------------------------
def test_one_decision_per_proposal(monkeypatch):
    b, seen = Board(), []
    p = b.add("proposals", kind="threshold", state="proposed", proposed_by=ANN)["proposal_id"]
    def learn(store, cfg, pid, by, approve, note):
        seen.append(store.get("proposals", pid)["decided_by"])
        if len(seen) == 1:
            raise ValueError("it failed its evaluation")
        store.update("proposals", {"proposal_id": pid}, {"state": "approved"})
        return {"ok": approve, "note": note}
    monkeypatch.setattr(learning, "decide_proposal", learn)
    say = lambda by=BOB, ok=True, reason=REASON, pid=p: duties.decide_proposal(b.store, b.cfg, pid, by, ok, reason)  # noqa: E731
    for kw, error in (({"ok": None}, "approved or rejected"), ({"reason": "no"}, "10 characters"), ({"by": ANN}, "somebody else"), ({"pid": "zz"}, "not waiting")):
        with pytest.raises(ValueError, match=error):
            say(**kw)
    with pytest.raises(ValueError, match="evaluation"):
        say()
    row = b.store.get("proposals", p)
    assert seen == [BOB] and (row["decided_by"], row["reason"], row["decided_at"], row["state"]) == (None, None, None, "proposed")
    b.store.update("proposals", {"proposal_id": p}, {"decided_by": "cy", "reason": "dec_1", "decided_at": util.iso()})
    b.later(minutes=15)
    with pytest.raises(duties.Moved, match="already decided by cy"):
        say()
    b.later(seconds=1)
    out = say()
    assert out["ok"] is True and "agreed" not in out["note"] and b.store.get("proposals", p)["decided_by"] == BOB and seen == [BOB, BOB]
    with pytest.raises(duties.Moved, match=f"approved by {BOB}"):
        say("dee")
    assert WHO != BOB
