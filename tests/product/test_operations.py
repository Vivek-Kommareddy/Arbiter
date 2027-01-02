"""What the operations page says about the records: counted again by hand, and never more than the app can know."""
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from app.backend import main, records
from core import approvals, seal, util
from core.config import Config
from core.log import activity
from product import stores

CFG = Config.load()


@pytest.fixture()
def logged(monkeypatch):
    """A log of two times: 30 lines from yesterday, 5 from just now."""
    s, real = stores.empty(), util.now()
    monkeypatch.setattr(util, "now", lambda: real - timedelta(days=1) if s.count("activity_log") < 30 else real + timedelta(seconds=s.count("audit_checks")))      # one check after the other
    for i in range(35):
        activity(s, "intake", "intake.run", f"r{i}", {})
    return s


def test_nothing_is_called_sealed_before_the_job_ran(logged):
    out = records.seals(logged)
    assert (out["state"], out["seals"], out["rows"], out["not_sealed"], out["last"]) == ("none", 0, 0, 35, None)


def test_what_is_sealed_and_what_is_not_adds_up_to_the_log(logged):
    made = seal.seal(logged, CFG)
    out = records.seals(logged)
    assert made["sealed_rows"] == out["rows"] == 30 and out["not_sealed"] == 5 and out["state"] == "sealed"
    assert out["last"] and out["rows"] + out["not_sealed"] == logged.count("activity_log")


def test_a_seal_job_that_stopped_is_seen(logged, monkeypatch):
    seal.seal(logged, CFG)
    later = util.now() + timedelta(hours=5)
    monkeypatch.setattr(util, "now", lambda: later)
    assert records.seals(logged)["state"] == "behind"


def test_the_app_never_vouches_for_the_log_itself(logged):
    """It has no key. A line changed behind its back is found by the job, and until then the page promises nothing about it."""
    seal.seal(logged, CFG)
    logged._run("DROP TRIGGER IF EXISTS activity_log_no_update", [])
    logged._run("UPDATE activity_log SET actor = 'somebody' WHERE subject = 'r3'", [])
    before = records.seals(logged)
    assert before["state"] == "sealed" and not any(w in before["sentence"] for w in ("matches", "is intact", "unchanged"))
    assert seal.verify_audit(logged, CFG)["ok"] is False
    after = records.seals(logged)
    assert after["state"] == "broken" and after["alert"]["message"].startswith("The activity log does not match")


def test_marking_the_alert_as_read_does_not_mend_the_log(logged):
    """One admin, perhaps the one who changed the line, marks every alert as read. The line is still changed, and the page still says so."""
    seal.seal(logged, CFG)
    logged._run("DROP TRIGGER IF EXISTS activity_log_no_update", [])
    logged._run("UPDATE activity_log SET actor = 'somebody' WHERE subject = 'r3'", [])
    seal.verify_audit(logged, CFG)
    found = records.seals(logged)
    assert approvals.alerts_seen(logged, "an.admin@example.invalid") == 1
    seal.seal(logged, CFG)
    now = records.seals(logged)
    assert now["state"] == "broken" and now["alert"] == found["alert"] and "would show" not in now["sentence"]


def test_watches_are_counted_by_when_they_end():
    s, now = stores.empty(), util.now()
    for i, (state, hours, helped) in enumerate([("watching", 5, None), ("watching", 50, None), ("watching", -2, None), ("confirmed", -90, True), ("confirmed", -90, False), ("reverted", -90, False), ("handed_off", 3, None)]):
        s.insert("fixes", {"fix_id": f"f{i}", "case_id": "c", "type": "ontology_page", "state": state, "watch_until": util.iso(now + timedelta(hours=hours)), "watch_result": {"helped": helped} if helped is not None else None, "created_at": util.iso()})
    out = records.watches(s)
    assert (out["running"], out["ended_not_read"], out["helped"], out["did_not_help"]) == (2, 1, 1, 2) and out["next_ends"] == s.get("fixes", "f0")["watch_until"]


def test_staff_may_read_it_and_nobody_else(monkeypatch):
    s = stores.empty()
    monkeypatch.setattr(main, "STORE", s)
    c = TestClient(main.app)
    for role, code in (("admin", 200), ("governance", 200), ("reviewer", 200), ("approver", 200), ("none", 403)):
        r = c.get("/api/ops/records", headers={"x-arbiter-dev-role": role})
        assert r.status_code == code, (role, r.text)


def test_the_demo_has_run_the_hourly_check_and_the_seals(monkeypatch):
    """The demo is a workspace whose jobs ran. A page that says "has not run" there describes the demo, not Arbiter."""
    s = stores.empty()
    monkeypatch.setattr(main, "STORE", s)
    activity(s, "intake", "intake.run", "r", {})
    main._housekeeping()
    got = TestClient(main.app).get("/api/ops/records", headers={"x-arbiter-dev-role": "admin"}).json()
    assert got["reconciler"]["last_run"] and got["reconciler"]["broken"] == {} and got["seals"]["state"] in ("sealed", "none")
    assert approvals.alerts(s, 10) == []


def test_the_page_says_nothing_that_counts_the_lines_of_the_log(logged, monkeypatch):
    """A line more or less in the log is what became of somebody's case: two logs that differ in that look the same here."""
    seal.seal(logged, CFG)
    monkeypatch.setattr(main, "STORE", logged)
    ask = lambda: TestClient(main.app).get("/api/ops/records", headers={"x-arbiter-dev-role": "governance"}).json()["seals"]  # noqa: E731
    one = ask()
    activity(logged, "rules", "verdict", "case_x", {})
    assert ask() == one and one["newer_lines"] is True and "30" not in str(one.values()).replace(one["last"], "")


def test_an_admin_writes_down_how_a_difference_came_about(logged, monkeypatch):
    """Until then the page says broken. After it the page names who explained what, and no role but an admin can do it."""
    monkeypatch.setattr(main, "STORE", logged)
    monkeypatch.setattr(main.controls, "store", logged, raising=False)
    api, url, why = TestClient(main.app), "/api/ops/records/settle", "A restore on Monday wrote this line a second time."
    shown = lambda: (records.seals(logged)["open"] or {}).get("check_id", "")  # noqa: E731
    send = lambda role, reason=why, **at: api.post(url, json={"reason": reason, "check_id": shown(), **at}, headers={"x-arbiter-dev-role": role})  # noqa: E731
    seal.seal(logged, CFG)
    assert send("admin").status_code == 409, "nothing to explain"
    logged._run("DROP TRIGGER IF EXISTS activity_log_no_update", [])
    logged._run("UPDATE activity_log SET actor = 'somebody' WHERE subject = 'r3'", [])
    seal.verify_audit(logged, CFG)
    now = records.seals(logged)
    assert now["state"] == "broken" and now["may_settle"] and now["checked"]["differences"] == 1 and now["settled"] is None
    assert [send(r).status_code for r in ("governance", "approver", "reviewer", "none")] == [403] * 4 and send("admin", "ok").status_code == 400
    assert records.seals(logged)["state"] == "broken"
    got = send("admin").json()["seals"]
    assert got["state"] == "settled" and got["settled"]["note"] == why and got["settled"]["differences"] == 1 and not got["may_settle"]
    seal.verify_audit(logged, CFG)
    assert records.seals(logged)["state"] == "settled" and send("admin").status_code == 409
    logged._run("UPDATE activity_log SET actor = 'nobody' WHERE subject = 'r3'", [])
    seal.verify_audit(logged, CFG)
    now = records.seals(logged)
    assert now["state"] == "broken" and now["may_settle"], "the same line, changed once more"
    logged._run("UPDATE activity_log SET actor = 'somebody' WHERE subject = 'r4'", [])
    seal.verify_audit(logged, CFG)
    for old in (now["open"]["check_id"], ""):       # the form was open since before the last check
        r = send("admin", check_id=old)
        assert r.status_code == 409 and "something else since you opened" in r.json()["detail"]
    assert records.seals(logged)["state"] == "broken" and records.seals(logged)["open"]["differences"] == 2
    assert approvals.alerts(logged, 10, unseen=True) and send("admin").json()["seals"]["state"] == "settled"
