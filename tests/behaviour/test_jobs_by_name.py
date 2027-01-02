"""The jobs as a schedule starts them: which one shows red and why, what each name runs, what an installer's values overwrite, which secrets
a job may load, and what an admin's request leaves behind for the night."""
import base64
import json
import sys
from datetime import timedelta
from types import ModuleType, SimpleNamespace

import pytest

from board.schema import SCHEMA_VERSION
from core import evals, util
from core.log import set_setting, setting
from jobs import run
from tests.behaviour.desk import BASE, START, Board


# ---- red or green ------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("name, result, words", [
    ("gate", {"passed": False}, ()), ("accept_evidence", {"accepted": None, "why": "old"}, ("old",)), ("evals", {"passed": True, "accepted": {"accepted": None, "why": "old"}}, ("old",)), ("evals", {"passed": False, "reasons": ["a", "b"]}, ("a; b",)), ("evals", {"passed": False}, ()),
    ("health", {"breached": ["backlog", "age"]}, ("backlog, age",)), ("worker", {"failed_dead": 1}, ("a case was",)), ("investigate", {"set_aside_by_reaper": 1}, ("a case was",)), ("worker", {"failed_dead": 1, "checks_set_aside": 1}, ("check", "was")), ("worker", {"failed_dead": 1, "set_aside_by_reaper": 1, "checks_set_aside": 1}, ("a case and", "were")),
    ("worker", {"store_away": True}, ("own tables",)), ("investigate", {"left_leased": 1}, ("own tables",)), ("worker", {"failed_unrecorded": 1}, ("own tables",)), ("worker", {"trouble": 1}, ("pipeline.run",)), ("reconcile", {"broken": {"b": 1, "a": 2}}, ("a, b",)), ("restore", {"copies": []}, ("backup_id",)),
    ("verify_audit", {"ok": False, "problem_count": 3}, ("3 problems",)), ("verify_audit", {"ok": False, "problems": [1, 2], "decisions": {"problems": [1]}}, ("3 problems",)), ("verify_audit", {"ok": True, "decisions": {"why_not": "x"}}, ("SELECT",)), ("intake", {"skipped": "no source"}, ("no source",)), ("intake", {"directory_error": "x"}, ("directory",))])
def test_what_shows_red(name, result, words):
    why = run.failed(name, result)
    assert why and all(w in why for w in words) and run.failed("pulse", result) is None, "the same record of another job means something else"


@pytest.mark.parametrize("name, result", [("gate", {"passed": True}), ("gate", {}), ("accept_evidence", {"accepted": None, "why": run.NOBODY}), ("accept_evidence", {"accepted": 0}), ("evals", {"passed": True}), ("evals", {"passed": True, "accepted": {"accepted": 4}}), ("evals", {"passed": None}), ("health", {"breached": []}), ("worker", {"failed_dead": 0, "done": 5}),
                                          ("worker", {}), ("reconcile", {"broken": {}}), ("restore", {"restored": "b"}), ("verify_audit", {"ok": True}), ("verify_audit", {}), ("intake", {"turns": 0}), ("pulse", {"failed_dead": 1})])
def test_what_stays_green(name, result):
    assert run.failed(name, result) is None


def test_the_worst_is_said_first():
    assert "set aside" in run.failed("worker", {"failed_dead": 1, "store_away": True, "trouble": 1}) and "own tables" in run.failed("worker", {"store_away": True, "trouble": 1}) and "check" not in run.failed("worker", {"failed_dead": 1})


# ---- started from a command line ----------------------------------------------------------------------------------------------------------
@pytest.fixture()
def started(monkeypatch):
    """`main` as a schedule calls it: the store, the job and what it says are the test's own."""
    b, seen = Board(), {"ran": [], "result": {}, "error": None}

    def job(name, store, cfg):
        seen["ran"].append(name)
        if seen["error"]:
            raise seen["error"]
        return seen["result"]
    monkeypatch.setattr(run, "open_store", lambda cfg: b.store), monkeypatch.setattr(run, "job", job), monkeypatch.delenv("ARBITER_STRICT", raising=False)
    loaded = {"cfg": BASE}
    monkeypatch.setattr(run.Config, "load", classmethod(lambda cls, *a, **k: loaded["cfg"])), monkeypatch.setattr(run, "load_secrets", lambda name="": seen.setdefault("secrets", []).append(name) or [])

    def go(*argv, sim=True):
        loaded["cfg"] = BASE if sim else SimpleNamespace(sim=False, get=BASE.get)
        monkeypatch.setattr(sys, "argv", ["run.py", *argv])
        seen["ran"].clear()
        return run.main()
    go.seen, go.store = seen, b.store
    return go


def test_what_a_schedule_sees(started, capsys, monkeypatch):
    started.seen["result"] = {"turns": 3, "at": START}
    assert started("ledger") is None and started.seen["ran"] == ["ledger"] and json.loads(capsys.readouterr().out)["turns"] == 3 and started() is None and started.seen["ran"] == ["all"] and "secrets" not in started.seen
    started.seen["result"] = {"passed": False}
    assert started("gate") is None, "the demo shows nothing red"
    monkeypatch.setenv("ARBITER_STRICT", "1")
    for strict, sim in ((True, True), (False, False)):
        monkeypatch.setenv("ARBITER_STRICT", "1") if strict else monkeypatch.delenv("ARBITER_STRICT")
        set_setting(started.store, "schema.version", {"version": SCHEMA_VERSION}, "install")
        with pytest.raises(SystemExit) as e:
            started("gate", sim=sim)
        assert e.value.code == 1
    assert started.seen["secrets"] == ["gate"]
    started.seen.update(result={"passed": True}, error=RuntimeError("bob@example.invalid"))
    with pytest.raises(SystemExit) as e:
        started("gate")
    assert e.value.code == 1


@pytest.mark.parametrize("have, runs", [({"version": SCHEMA_VERSION}, True), ({"version": SCHEMA_VERSION + 1}, True), ({"version": SCHEMA_VERSION - 1}, False), ({}, False), (None, False)])
def test_a_job_waits_for_its_tables(started, have, runs):
    if have is not None:
        set_setting(started.store, "schema.version", have, "install")
    for name in ("ledger", "setup", "seal", "verify_audit"):
        if runs or name != "ledger":
            started(name, sim=False)
            assert started.seen["ran"] == [name]
        else:
            with pytest.raises(SystemExit) as e:
                started(name, sim=False)
            assert "setup job" in str(e.value) and started.seen["ran"] == []


def test_values_a_target_passes(started, monkeypatch):
    for k in ("ARBITER_TEST_ONE", "DATABRICKS_WAREHOUSE_ID", "ARBITER_TEST_TWO"):
        monkeypatch.setenv(k, "before")
    monkeypatch.delenv("HOME_MADE", raising=False)
    import os
    started("ledger", "ARBITER_TEST_ONE=a=b", "DATABRICKS_WAREHOUSE_ID=w", "ARBITER_TEST_TWO=", "HOME_MADE=x")
    assert (os.environ["ARBITER_TEST_ONE"], os.environ["DATABRICKS_WAREHOUSE_ID"], os.environ["ARBITER_TEST_TWO"], os.environ.get("HOME_MADE")) == ("a=b", "w", "before", None)


# ---- secrets ---------------------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("job, seal", [("seal", True), ("verify_audit", True), ("worker", False), ("", False)])
def test_which_secrets_a_job_may_load(monkeypatch, job, seal):
    """Only names the configuration calls a secret; the sealing key for the two jobs that need it; nothing that is set already."""
    import os
    held = {"arbiter_hash_salt": "salt", "ARBITER_SEAL_KEY": "key", "ARBITER_MODE": "live", "ARBITER_SP_TESTER": "sp", "OTHER": "x"}
    client = SimpleNamespace(secrets=SimpleNamespace(list_secrets=lambda scope: [SimpleNamespace(key=k) for k in held] if scope == "s" else [], get_secret=lambda scope, key: SimpleNamespace(value=base64.b64encode(held[key].encode()).decode())))
    sdk = ModuleType("databricks.sdk")
    sdk.WorkspaceClient = lambda: client
    monkeypatch.setitem(sys.modules, "databricks", ModuleType("databricks")), monkeypatch.setitem(sys.modules, "databricks.sdk", sdk)
    for k in ("ARBITER_HASH_SALT", "ARBITER_SEAL_KEY", "ARBITER_SP_TESTER"):
        monkeypatch.setenv(k, "x"), monkeypatch.delenv(k)
    monkeypatch.delenv("ARBITER_SECRET_SCOPE", raising=False)
    assert run.load_secrets(job) == []
    monkeypatch.setenv("ARBITER_SECRET_SCOPE", "s")
    mode = os.environ.get("ARBITER_MODE")
    assert sorted(run.load_secrets(job)) == sorted(["ARBITER_HASH_SALT", "ARBITER_SP_TESTER"] + ["ARBITER_SEAL_KEY"] * seal) and os.environ["ARBITER_HASH_SALT"] == "salt" and os.environ.get("ARBITER_MODE") == mode and run.load_secrets(job) == []


# ---- what a name runs -------------------------------------------------------------------------------------------------------------------------------
def test_each_name_runs_its_own_job(monkeypatch):
    """Every name of the schedule reaches one module, and only that one."""
    b, ran = Board(), []
    from core import backup, erasure, health, judge, learning, reconcile, seal
    stubs = {"gate": (run.gate, "check"), "intake": (run.intake, "run"), "worker": (run.pipeline, "run"), "investigate": (run.pipeline, "run"), "sentinel": (run.sentinel, "run"), "ledger": (run.ledger, "compute"), "watch": (run.fixes, "watch"), "reconcile": (reconcile, "run"), "backup": (backup, "backup"),
             "librarian": (run.librarian, "run"), "health": (health, "check"), "learning": (learning, "sweep"), "retention": (run.intake, "retention"), "pulse": (run.living, "pulse"), "seal": (seal, "seal"), "verify_audit": (seal, "verify_audit"), "erasure": (erasure, "run"), "evals": (evals, "nightly")}
    for where, what in {(m.__name__, f): (m, f) for m, f in stubs.values()}.values():
        monkeypatch.setattr(where, what, lambda *a, _n=f"{where.__name__}.{what}", **k: ran.append((_n, k)) or {})
    monkeypatch.setattr(judge, "calibrate", lambda *a: pytest.fail("the model judge is off")), monkeypatch.setenv("ARBITER_WORK_LIMIT", "7"), monkeypatch.setenv("ARBITER_RUN_SECONDS", "30")
    for name, (where, what) in stubs.items():
        ran.clear()
        run.job(name, b.store, b.cfg)
        assert [n for n, _ in ran] == [f"{where.__name__}.{what}"], name
        assert name not in ("worker", "investigate") or ran[0][1] == {"limit": 7, "seconds": 30.0}
    with pytest.raises(SystemExit):
        run.job("nothing", b.store, b.cfg)
    monkeypatch.delenv("ARBITER_RUN_SECONDS")
    assert run._seconds(b.cfg) == float(b.cfg.get("queue.run_seconds", 600))


def test_planted_cases_are_investigated_at_once(monkeypatch):
    b, went = Board(), []
    monkeypatch.setattr(run.pipeline, "carry_on", lambda store, cfg, platform, cases: went.append(cases)), monkeypatch.setattr(run.auditor, "run", lambda *a: {"read": 1})
    for planted in (["case_1"], []):
        monkeypatch.setattr(run.auditor, "plant", lambda *a, p=planted: p)
        assert run.job("auditor", b.store, b.cfg) == {"planted": planted, "read": 1}
    assert went == [["case_1"]]


def test_a_copy_is_put_back_only_by_its_name(monkeypatch):
    from core import backup
    b = Board()
    monkeypatch.setattr(backup, "listing", lambda store: [{"backup_id": "b1", "started": "t", "schema_version": 3, "rows": {"a": 2, "b": 5}, "secret": 1}]), monkeypatch.setattr(backup, "restore", lambda store, cfg, wanted, by: {"restored": wanted, "by": by})
    monkeypatch.setenv("ARBITER_BACKUP_ID", "  "), monkeypatch.delenv("ARBITER_RESTORED_BY", raising=False)
    assert run.job("restore", b.store, b.cfg) == {"restored": None, "copies": [{"backup_id": "b1", "started": "t", "schema_version": 3, "rows": 7}]}
    monkeypatch.setenv("ARBITER_BACKUP_ID", " b1 ")
    assert run.job("restore", b.store, b.cfg) == {"restored": "b1", "by": "recovery"}
    monkeypatch.setenv("ARBITER_RESTORED_BY", "ann")
    assert run.job("restore", b.store, b.cfg)["by"] == "ann"


# ---- an admin's request --------------------------------------------------------------------------------------------------------------------------------
@pytest.fixture()
def asked(monkeypatch):
    b, calls = Board(), []
    monkeypatch.setattr(evals, "accept_evidence", lambda store, cfg, platform, by, reason: calls.append((by, reason)) or 4)
    b.calls = calls
    return b


def test_a_new_reading_is_kept_only_when_an_admin_asked(asked):
    b = asked
    assert run.accept_evidence(b.store, b.cfg, None) == {"accepted": None, "why": run.NOBODY} and b.calls == []
    run.ask_for_evidence(b.store, "ann", "note_1")
    assert setting(b.store, run.ACCEPT) == {"by": "ann", "reason": "note_1", "at": util.iso()} and run.accept_evidence(b.store, b.cfg, None) == {"accepted": 4} and b.calls == [("ann", "note_1")] and not setting(b.store, run.ACCEPT) and run.accept_evidence(b.store, b.cfg, None)["why"] == run.NOBODY


@pytest.mark.parametrize("late, kept", [(0, True), (1, False)])
def test_a_request_is_good_for_two_days(asked, late, kept):
    b = asked
    run.ask_for_evidence(b.store, "ann", "note_1"), b.later(days=2, seconds=late)
    said = run.accept_evidence(b.store, b.cfg, None)
    assert (said["accepted"] == 4) is kept and bool(b.calls) is kept and (kept or said["why"] != run.NOBODY) and not setting(b.store, run.ACCEPT)


def test_a_reading_that_is_refused_says_why_and_a_newer_request_stays(asked, monkeypatch):
    b = asked

    def refuse(store, cfg, platform, by, reason):
        b.later()
        run.ask_for_evidence(store, "bob", "note_2")
        raise ValueError("too few cases")
    monkeypatch.setattr(evals, "accept_evidence", refuse)
    run.ask_for_evidence(b.store, "ann", "note_1")
    assert run.accept_evidence(b.store, b.cfg, None) == {"accepted": None, "why": "too few cases"} and setting(b.store, run.ACCEPT)["by"] == "bob"


# ---- an installer's values, and what redaction left ---------------------------------------------------------------------------------------------------------
def test_what_an_installer_may_overwrite():
    """Roles follow the deploy. A source or a model that an admin has set since stays."""
    b = Board()
    cfg = lambda **kw: SimpleNamespace(get=lambda k, d=None: kw.get(k, d))  # noqa: E731
    assert run.install_settings(b.store, cfg()) == []
    first = cfg(sources={"a": {"location": "x.a"}, "b": {"location": ""}, "c": None}, roles={"admin": "g1", "reviewer": "g2", "approver": ""}, models={"default": "m1", "judge": ""})
    assert sorted(run.install_settings(b.store, first)) == ["models", "roles", "sources"] and setting(b.store, "sources") == {"a": {"location": "x.a"}} and setting(b.store, "roles") == {"admin": "g1", "reviewer": "g2"} and setting(b.store, "models") == {"default": "m1"} and run.install_settings(b.store, first) == []
    set_setting(b.store, "sources", {"a": {"location": "y.a"}, "b": {"location": None}}, "ann"), set_setting(b.store, "models", {"default": "m2"}, "ann")
    assert run.install_settings(b.store, cfg()) == [] and setting(b.store, "roles") == {"admin": "g1", "reviewer": "g2"}, "a deployment that names no roles takes nobody's away"
    run.install_settings(b.store, cfg(sources={"a": {"location": "x.a"}, "b": {"location": "x.b"}}, roles={"admin": "g1"}, models={"default": "m1", "judge": "m3"}))
    assert setting(b.store, "sources") == {"a": {"location": "y.a"}, "b": {"location": "x.b"}} and setting(b.store, "roles") == {"admin": "g1"} and setting(b.store, "models") == {"default": "m2", "judge": "m3"}


def test_what_redaction_left(monkeypatch):
    from core import privacy
    b = Board()
    assert run.redaction_audit(b.store, b.cfg)["share"] is None
    monkeypatch.setattr(privacy, "leftovers", lambda text: ["x"] if text and "Zorg" in text else [])
    for k in range(40):
        b.add("turns_redacted", turn_id=f"t{k:02d}", question="Zorg?" if k < 27 else "fine", answer="by Zorg" if k == 39 else privacy.WITHHELD if k in (0, 38) else "1", time=util.iso(START + timedelta(minutes=k)))
    got = run.redaction_audit(b.store, b.cfg)
    assert (got["turns_checked"], got["with_something_left"], got["share"], got["withheld_by_second_pass"], len(got["open_these_as_a_reviewer"]), got["open_these_as_a_reviewer"][0]) == (40, 28, 0.7, 2, 25, "t39") and "Zorg" not in json.dumps(got)
    assert run.redaction_audit(b.store, b.cfg, sample=3)["turns_checked"] == 3
