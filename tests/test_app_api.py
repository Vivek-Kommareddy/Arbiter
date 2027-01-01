"""The app's API: roles, source attachment and both approval modes. Invented data only."""
import os

import pytest


@pytest.fixture(scope="module")
def client(tmp_path_factory):
    os.environ.update(ARBITER_MODE="sim", ARBITER_DB=str(tmp_path_factory.mktemp("db") / "api.db"))
    from fastapi.testclient import TestClient
    from app.backend import main
    with TestClient(main.app) as c:
        if main.STORE.count("cases") == 0:
            main.demo_seed()
        yield c


def as_(role):
    return {"X-Arbiter-Dev-Role": role}


def test_every_surface_loads_for_an_admin(client):
    for path in ("/me", "/overview", "/cases", "/desk", "/ledger", "/regions", "/recalls", "/beliefs", "/contested", "/inbox", "/my-feedback", "/ops", "/approval-modes", "/admin/sources", "/admin/features", "/admin/gate"):
        assert client.get("/api" + path, headers=as_("admin")).status_code == 200, path


def test_a_feedback_giver_sees_no_admin_or_desk(client):
    for path in ("/desk", "/ops", "/admin/sources", "/admin/features", "/admin/gate"):
        assert client.get("/api" + path, headers=as_("none")).status_code == 403, path
    case = client.get("/api/cases", headers=as_("admin")).json()["cases"][0]["case_id"]
    # Someone with no role sees their own feedback and nothing about anyone else's cases.
    for path in ("/overview", "/cases", f"/cases/{case}", f"/cases/{case}/investigation", "/ledger", "/regions", "/recalls", "/beliefs", "/contested",
                 "/inbox", "/board", "/friday", "/learning", "/health", "/quality", "/approval-modes"):
        assert client.get("/api" + path, headers=as_("none")).status_code == 403, path
    assert client.post("/api/ops/alerts/seen", headers=as_("none")).status_code == 403
    assert client.post("/api/ops/alerts/seen", headers=as_("reviewer")).status_code == 403
    assert client.get("/api/my-feedback", headers=as_("none")).status_code == 200
    assert client.get("/api/me", headers=as_("none")).json()["roles"] == []
    assert client.get("/api/livez").status_code == 200
    assert client.get(f"/api/cases/{case}", headers=as_("approver")).json()["restricted"] is None       # only a reviewer reads the raw turn


def test_only_an_approver_decides_and_a_reason_is_required(client):
    fix = client.get("/api/desk", headers=as_("admin")).json()["waiting"][0]["fix_id"]
    assert client.post(f"/api/fixes/{fix}/decide", headers=as_("reviewer"), json={"decision": "approved", "reason": "looks fine to me, approve"}).status_code == 403
    assert client.post(f"/api/fixes/{fix}/decide", headers=as_("approver"), json={"decision": "approved", "reason": "ok"}).status_code == 400
    seen = client.get("/api/desk", headers=as_("admin")).json()["waiting"][0]["digest"]
    r = client.post(f"/api/fixes/{fix}/decide", headers=as_("approver"), json={"decision": "approved", "reason": "Proof passed and the definition matches the certified view.", "digest": seen})
    assert r.status_code == 200 and r.json()["fix"]["approver"] and r.json()["fix"]["state"] == "approved"   # held: outbound is off


def test_an_admin_attaches_a_table_and_bad_columns_are_refused(client):
    look = client.post("/api/admin/sources/inspect", headers=as_("admin"), json={"kind": "traces", "location": "src_genie_one_traces"}).json()
    assert look["rows"] > 0 and look["suggested"]["trace_id"] == "trace_id"
    bad = dict(look["suggested"], question="no_such_column")
    assert client.put("/api/admin/sources", headers=as_("admin"), json={"kind": "traces", "location": "src_genie_one_traces", "mapping": bad}).status_code == 400
    ok = client.put("/api/admin/sources", headers=as_("admin"), json={"kind": "traces", "location": "src_genie_one_traces", "mapping": look["suggested"]})
    assert ok.status_code == 200 and ok.json()["coverage"]["question"] > 0
    assert client.post("/api/admin/sources/inspect", headers=as_("admin"), json={"kind": "traces", "location": "x; DROP TABLE y"}).status_code >= 400
    assert client.put("/api/admin/sources", headers=as_("approver"), json={"kind": "traces", "location": "src_genie_one_traces"}).status_code == 403


@pytest.mark.parametrize("mapping", [None, {"trace_id": "trace_id"}])
def test_a_table_that_cannot_be_read_is_an_answer_and_not_a_fault(client, mapping):
    """Somebody typed a name that is not there. The screen shows the sentence, whichever of the two buttons was pressed."""
    body = {"kind": "traces", "location": "nowhere", "mapping": mapping}
    for got in (client.put("/api/admin/sources", headers=as_("admin"), json=body), client.post("/api/admin/sources/inspect", headers=as_("admin"), json=body)):
        assert got.status_code == 400 and "not found" in got.json()["detail"] or "Could not read that table" in got.json()["detail"], got.text


def test_only_an_admin_enables_auto_mode_and_unsendable_types_stay_locked(client):
    assert client.put("/api/approval-modes/ontology_page", headers=as_("approver"), json={"mode": "auto"}).status_code == 403
    assert client.put("/api/approval-modes/recall_notice", headers=as_("admin"), json={"mode": "auto"}).status_code == 400
    for path, body in (("/api/approval-modes/ontology_page", {"mode": "auto"}), ("/api/admin/features", {"flags": {"auto_mode": True}})):
        asked = client.put(path, headers=as_("admin"), json={**body, "reason": "The rehearsal passed for this type."})
        assert asked.status_code == 202
        second_admin(client, asked.json()["request_id"])
    modes = client.get("/api/approval-modes", headers=as_("admin")).json()
    assert modes["master"] is True and next(t for t in modes["types"] if t["type"] == "ontology_page")["mode"] == "auto"


def second_admin(client, request_id):
    r = client.post(f"/api/changes/{request_id}/decide", headers={**as_("admin"), "X-Arbiter-Dev-User": "second.admin@example.invalid"},
                    json={"decision": "approved", "reason": "Checked it with the first admin."})
    assert r.status_code == 200 and r.json()["request"]["state"] == "applied"


def test_any_staff_role_presses_stop_and_two_admins_release_it(client):
    assert client.post("/api/ops/stop", headers=as_("none"), json={"on": True, "reason": "testing the stop switch"}).status_code == 403
    assert client.post("/api/ops/stop", headers=as_("approver"), json={"on": True, "reason": "testing the stop switch"}).json()["stopped"] is True
    assert client.post("/api/ops/stop", headers=as_("approver"), json={"on": False, "reason": "test finished, releasing"}).status_code == 403
    asked = client.post("/api/ops/stop", headers=as_("admin"), json={"on": False, "reason": "test finished, releasing"})
    assert asked.status_code == 202 and asked.json()["stopped"] is True
    second_admin(client, asked.json()["request_id"])
    assert client.get("/api/ops", headers=as_("admin")).json()["stop_switch"]["on"] is False
