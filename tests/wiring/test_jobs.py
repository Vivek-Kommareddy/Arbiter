"""The jobs that run under identities of their own may do exactly what their code does, and every job says when it needs a person."""
import re
from pathlib import Path

import pytest
import yaml

from board import grants
from board.schema import TABLES
from core import seal, util
from core.config import Config
from core.log import setting
from jobs import run as jobs

ROOT = Path(__file__).resolve().parents[2]
BUNDLE = yaml.safe_load((ROOT / "databricks.yml").read_text())


def watch(store, monkeypatch):
    """Every table a job reads or writes, as the statements name them."""
    read, wrote, run = set(), set(), type(store)._run

    def seen(sql, params):
        if not sql.lstrip().upper().startswith(("PRAGMA", "CREATE")):
            tables = {t for t in TABLES if re.search(rf"\b{t}\b", sql.split(" WHERE ")[0])}
            (read if sql.lstrip().upper().startswith("SELECT") else wrote).update(tables)
        return run(store, sql, params)
    monkeypatch.setattr(store, "_run", seen)
    return read, wrote


def granted(who):
    may = {"SELECT": set(), "MODIFY": set()}
    for s in grants.statements(Config.load()):
        m = re.match(r"GRANT ([A-Z, ]+) ON TABLE `[^`]+`\.`([^`]+)`\.`([^`]+)` TO `" + who + "`$", s)
        for right in m.group(1).split(", ") if m else ():
            assert TABLES[m.group(3)]["tier"] in m.group(2), s
            may[right].add(m.group(3))
    return may


@pytest.fixture()
def worked(make_world):
    w = make_world(investigate=True)
    return w


def test_the_seal_identity_may_do_what_its_jobs_do_and_no_more(worked, monkeypatch, tmp_path):
    s = worked.store
    monkeypatch.setenv(seal.HEADS_ENV, str(tmp_path / "heads"))
    read, wrote = watch(s, monkeypatch)
    out = seal.seal(s, worked.base, settle_minutes=-1)
    assert out["sealed_rows"] and out["head_kept_outside"] and jobs.failed("verify_audit", jobs.job("verify_audit", s, worked.base)) is None
    s._db.execute("UPDATE activity_log SET actor = 'somebody' WHERE activity_id = (SELECT MIN(activity_id) FROM activity_log)")
    result = jobs.job("verify_audit", s, worked.base)
    assert "does not match" in jobs.failed("verify_audit", result) and s.count("alerts", {"kind": "audit_chain_broken"}) == 1
    may = granted("arbiter-seal")
    assert read <= may["SELECT"] and wrote <= may["MODIFY"], (read - may["SELECT"], wrote - may["MODIFY"])
    assert may["MODIFY"] == {"seals", "alerts"} == wrote


def test_a_check_that_could_not_read_the_approvals_is_red():
    assert "SELECT on `approvals`" in jobs.failed("verify_audit", {"ok": True, "decisions": {"checked": None, "why_not": "X"}})
    assert "(3 problems)" in jobs.failed("verify_audit", {"ok": False, "problem_count": 1, "decisions": {"problems": [{}, {}]}})


def test_the_erasure_identity_may_do_what_its_job_does(worked, monkeypatch):
    s, cfg = worked.store, worked.base
    for case in s.select("cases", {"state": "prove"})[:2]:
        worked.approve_all(case["case_id"])
    person = next(t["person_hash"] for c in s.select("cases") for t in s.select("turns", {"turn_id": c["turn_id"]}) if t["person_hash"])
    s.insert("recalls", {"recall_id": "r1", "person_hash": person, "state": "awaiting_signoff"})
    s.insert("settings", {"key": "privacy.to_erase", "value": [person], "updated_at": util.iso(), "updated_by": "t"})
    read, wrote = watch(s, monkeypatch)
    assert jobs.job("erasure", s, cfg) == {"erased": 1, "waiting_for_a_hold": 0}
    assert not s.count("turns", {"person_hash": person}) and setting(s, "privacy.to_erase") == []
    may = granted("arbiter-erasure")
    assert read <= may["SELECT"] and wrote <= may["MODIFY"], (read - may["SELECT"], wrote - may["MODIFY"])
    assert {"turns", "cases", "settings", "activity_log"} <= wrote and not may["MODIFY"] & {"approvals", "seals", "change_requests"}


def test_the_bundle_runs_them_under_their_own_identities():
    b = BUNDLE["resources"]["jobs"]
    who = {j["tasks"][0]["spark_python_task"]["parameters"][0]: j["run_as"]["service_principal_name"] for j in b.values()}
    assert (who["seal"], who["verify_audit"], who["erasure"]) == ("${var.seal_sp}", "${var.seal_sp}", "${var.erasure_sp}")
    assert [n for n, j in b.items() if "${var.seal_sp}" == j["run_as"]["service_principal_name"]] == ["arbiter_seal", "arbiter_verify_audit"]
    for name in ("arbiter_seal", "arbiter_verify_audit"):
        p = b[name]["tasks"][0]["spark_python_task"]["parameters"]
        assert "ARBITER_SEAL_HEADS=${var.seal_heads}" in p and "ARBITER_SECRET_SCOPE=${var.seal_scope}" in p and len(b[name]["tasks"]) == 1
    others = [str(j) for n, j in b.items() if n not in ("arbiter_seal", "arbiter_verify_audit")]
    assert not any("seal_scope" in o or "SEAL_HEADS" in o for o in others)
    given = " ".join(b["arbiter_setup"]["tasks"][0]["spark_python_task"]["parameters"])
    assert all(f"ARBITER_{w}_SP=${{var.{w.lower()}_sp}}" in given for w in ("INTAKE", "APP", "VERIFIER", "SEAL", "ERASURE"))
    used = set(re.findall(r"\$\{var\.(\w+)\}", (ROOT / "databricks.yml").read_text()))
    assert used <= set(BUNDLE["variables"])


def test_the_nightly_evaluation_is_given_the_platform(monkeypatch, make_world):
    from core import evals
    w, got = make_world(), []
    monkeypatch.setattr(evals, "nightly", lambda store, cfg, platform=None: got.append(platform) or {"passed": True})
    jobs.job("evals", w.store, w.base)
    assert got[0] is not None
