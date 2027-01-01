"""The seals on the log: every edit after sealing is found, named and placed, and a whole log is never called broken."""
import random

import pytest

from core import approvals, seal, util
from tests.behaviour.desk import WHO, WHY, Board


def log(n=25):
    b = Board()
    for i in range(n):
        b.later(seconds=30).add("activity_log", actor="a", action=f"x.{i % 4}", subject=f"s{i}", detail={"n": i}, cost=0.5)
    b.later(minutes=61)
    return b


def run(b, **kw):
    return seal.seal(b.store, b.cfg, **kw)


def verify(b, **kw):
    return seal.verify_audit(b.store, b.cfg, **kw)


def edit(b, sql, *args):
    b.store._db.execute(sql, args)


def ids(b):
    return [r["activity_id"] for r in b.store.select("activity_log", order="time asc, activity_id asc")]


@pytest.mark.parametrize("n, size, seals", [(0, 10, 0), (1, 10, 1), (9, 10, 1), (10, 10, 1), (11, 10, 2), (25, 10, 3)])
def test_every_settled_row_is_sealed_once(n, size, seals):
    b = log(n)
    out = run(b, rows_per_seal=size)
    assert (out["sealed_rows"], out["seals_made"], out["seals"], out["head_kept_outside"]) == (n, seals, seals, False)
    rows = b.store.select("seals", order="last_id asc")
    assert [r["row_count"] for r in rows] == [min(size, n - i * size) for i in range(seals)] and (rows[0]["previous_root"] == seal.FIRST if rows else out["head"] == seal.FIRST)
    again = run(b, rows_per_seal=size)
    assert again == {**out, "sealed_rows": 0, "seals_made": 0}
    told = verify(b)
    assert (told["ok"], told["problems"], told["problem_count"], told["seals"], told["rows_checked"], told["not_sealed_yet"], told["oldest_not_sealed"], told["head"]) == (True, [], 0, seals, n, 0, None, out["head"] if seals else None) and b.alerts() == []
    assert told["since"] == (rows[0]["first_id"].split(" ")[0] if rows else None) and told["head_kept_outside"] is False and seal.HEADS_ENV in told["covers"]


def test_a_row_that_may_still_be_on_its_way_is_left_for_the_next_run():
    b = Board()
    for minutes in (0, 1, 1):
        b.later(minutes=minutes).add("activity_log", actor="a", action="x", detail={})
    b.later(minutes=59)
    assert run(b)["sealed_rows"] == 2, "sixty minutes old or more"
    b.later(minutes=1)
    told = verify(b)
    assert (told["ok"], told["rows_checked"], told["not_sealed_yet"], told["oldest_not_sealed"]) == (True, 2, 1, util.ago(minutes=60)) and run(b)["sealed_rows"] == 1 and run(b, settle_minutes=0)["sealed_rows"] == 0


@pytest.mark.parametrize("size", [3, 10, 200])
def test_each_edit_is_found_named_and_placed(size):
    rng = random.Random(size)
    for what in ("actor", "subject", "detail", "cost", "action", "gone", "added", "two gone", "swapped"):
        b = log()
        run(b, rows_per_seal=size)
        rows = b.store.select("activity_log", order="time asc")
        i = rng.randrange(1, 23)
        row = rows[i]
        if what in ("actor", "subject", "action"):
            edit(b, f"UPDATE activity_log SET {what} = 'other' WHERE activity_id = ?", row["activity_id"])
        elif what == "detail":
            edit(b, "UPDATE activity_log SET detail = '{\"n\": 99}' WHERE activity_id = ?", row["activity_id"])
        elif what == "cost":
            edit(b, "UPDATE activity_log SET cost = 0.6 WHERE activity_id = ?", row["activity_id"])
        elif what == "gone":
            edit(b, "DELETE FROM activity_log WHERE activity_id = ?", row["activity_id"])
        elif what == "two gone":
            edit(b, "DELETE FROM activity_log WHERE activity_id IN (?, ?)", rows[0]["activity_id"], rows[24]["activity_id"])
        elif what == "added":
            b.add("activity_log", time=row["time"], activity_id=row["activity_id"] + "z", actor="a", action="x", detail={})
        else:
            edit(b, "UPDATE activity_log SET time = ? WHERE activity_id = ?", rows[i + 1]["time"][:-2] + "9Z", row["activity_id"])
        out = verify(b)
        place = f"{row['time']} {row['activity_id']}"
        kinds = [p["what"] for p in out["problems"]]
        assert out["ok"] is False and out["problem_count"] == len(kinds), what
        if what in ("actor", "subject", "detail", "cost", "action"):
            p, = out["problems"]
            assert (p["what"], p["where"], p["row"], p["number"]) == ("row_changed", place, i % size + 1, i // size + 1)
        if what == "gone":
            p, = out["problems"]
            at = rows[i - 1]
            assert (p["what"], p["row"], p["number"]) == ("row_missing", i % size + 1, i // size + 1) and p["where"].startswith(f"after {at['time']} {at['activity_id']}, up to ")
        if what == "two gone":
            assert kinds == ["row_missing"] * 2 and out["problems"][0]["where"].startswith("after the start")
        if what == "added":
            p, = out["problems"]
            assert (p["what"], p["where"], p["row"]) == ("row_added", place + "z", None)
        if what == "swapped":
            assert set(kinds) <= {"row_changed", "row_missing", "row_added"}
        told, = b.alerts("audit_chain_broken")
        assert f"{len(kinds)} difference{'' if len(kinds) == 1 else 's'}." in told["message"] and out["problems"][0]["detail"] in told["message"]
        verify(b)
        assert len(b.alerts("audit_chain_broken")) == 1, "told once while nobody has seen it"


@pytest.mark.parametrize("column, value, what", [("root", "0" * 64, "seal_changed"), ("signature", "0", "seal_changed"), ("signature", None, "seal_changed"), ("row_count", 9, "seal_changed"), ("sealed_at", "2026-11-02T10:00:00.000Z", "seal_changed"), ("first_id", "x", "seal_changed"), ("previous_root", "0", "seal_missing"), ("sealed_at", None, "seal_changed")])
def test_a_seal_that_was_changed_does_not_carry_its_signature(column, value, what):
    b = log()
    run(b, rows_per_seal=10)
    last = b.store.select("seals", order="last_id desc")[0]
    edit(b, f"UPDATE seals SET {column} = ? WHERE seal_id = ?", value, last["seal_id"])
    out = verify(b)
    assert out["ok"] is False and what in [p["what"] for p in out["problems"]] and {p["seal"] for p in out["problems"]} == {last["seal_id"]} and out["problems"][0]["number"] == 3
    with pytest.raises(RuntimeError, match="valid signature"):
        run(b)


def test_seals_that_were_removed():
    for which, number in ((0, 1), (1, 2)):
        b = log()
        run(b, rows_per_seal=10)
        seals = b.store.select("seals", order="last_id asc")
        edit(b, "DELETE FROM seals WHERE seal_id = ?", seals[which]["seal_id"])
        assert ("seal_missing", number) in [(p["what"], p["number"]) for p in verify(b)["problems"]]
    b = log()
    head = run(b, rows_per_seal=10)["head"]
    assert verify(b, expect_head=head)["ok"] is True and verify(b, expect_head="")["ok"] is True
    edit(b, "DELETE FROM seals WHERE seal_id = ?", b.store.select("seals", order="last_id desc")[0]["seal_id"])
    assert verify(b)["ok"] is True, "a shorter chain is whole: only a record outside shows it"
    told = verify(b, expect_head=head)
    assert [(p["what"], p["where"]) for p in told["problems"]] == [("seals_removed", head)]


def test_heads_kept_in_a_folder_show_that_seals_were_removed(tmp_path, monkeypatch):
    monkeypatch.setenv(seal.HEADS_ENV, f" {tmp_path / 'heads'} ")
    b = log()
    out = run(b, rows_per_seal=10)
    kept = sorted(p.name for p in (tmp_path / "heads").iterdir())
    assert out["head_kept_outside"] is True and kept == [f"00000003-{out['head']}"] and run(b)["seals_made"] == 0 and len(list((tmp_path / "heads").iterdir())) == 1
    (tmp_path / "heads" / "notes.txt").write_text("x")
    told = verify(b)
    assert told["ok"] is True and told["head_kept_outside"] is True and seal.HEADS_ENV not in told["covers"]
    edit(b, "DELETE FROM seals WHERE seal_id = ?", b.store.select("seals", order="last_id desc")[0]["seal_id"])
    assert [(p["what"], p["where"]) for p in verify(b)["problems"]] == [("seals_removed", out["head"])]
    with pytest.raises(RuntimeError, match="seals were removed"):
        run(b)


def test_only_the_seal_identity_holds_the_key(monkeypatch):
    from core.config import Config
    b = log()
    real = Config({**b.cfg.data, "mode": "databricks"}) if b.cfg.sim else b.cfg
    monkeypatch.setattr(type(real), "sim", property(lambda self: self is not real))
    monkeypatch.delenv(seal.KEY_ENV, raising=False)
    with pytest.raises(RuntimeError, match=seal.KEY_ENV):
        seal.seal(b.store, real)
    monkeypatch.setenv(seal.KEY_ENV, "one key")
    assert seal.seal(b.store, real)["seals_made"] == 1 and seal.verify_audit(b.store, real)["ok"] is True
    monkeypatch.setenv(seal.KEY_ENV, "another key")
    assert [p["what"] for p in seal.verify_audit(b.store, real)["problems"]] == ["seal_changed"]


def test_rows_no_reader_can_parse_and_rows_without_a_time():
    b = log(5)
    run(b)
    edit(b, "INSERT INTO activity_log (activity_id, action) VALUES ('act_0', 'x')")
    assert ("row_added", "act_0") in [(p["what"], p["where"]) for p in verify(b)["problems"]]
    b = log(5)
    run(b)
    third = ids(b)[2]
    edit(b, "UPDATE activity_log SET detail = 'no json' WHERE activity_id = ?", third)
    out = verify(b)
    assert [(p["what"], p["where"]) for p in out["problems"]] == [("unreadable", third)] and out["ok"] is False and out["problem_count"] == 1 and out["decisions"]["checked"] is None and b.alerts("audit_chain_broken")


@pytest.mark.parametrize("page", [1, 2, 7, 5000])
def test_the_log_is_read_in_pages_without_losing_or_repeating_a_row(page):
    b = Board()
    rng = random.Random(page)
    for i in range(40):
        b.later(seconds=rng.choice([0, 0, 1])).add("activity_log", activity_id=f"act_{rng.random()}", actor="a", action="x", detail={})
    rows = b.store.select("activity_log", order="time asc, activity_id asc")
    places = [seal._place(r) for r in rows]
    for after in (0, 1, 13, 39):
        assert [seal._place(r) for r in seal._rows(b.store, places[after - 1] if after else "", page=page)] == places[after:]
    assert [seal._place(r) for r in seal._rows(b.store, "", places[20], page=page)] == places[:21]


# ---- the decisions beside the log ----------------------------------------------------------------------------
def decided(decision="approved", **kw):
    b = Board(outbound=True)
    case = b.case()
    b.verdict(case)
    fix = approvals.submit(b.store, b.cfg, b.target, b.fix(case)["fix_id"])
    approvals.decide(b.store, b.cfg, b.target, fix["fix_id"], WHO, decision, WHY, **kw)
    return b, b.get(fix)


def problems(b):
    out = verify(b)
    assert out["ok"] is (not out["decisions"]["problems"])
    return [p["what"] for p in out["decisions"]["problems"]]


def test_decisions_and_log_that_agree():
    for args in (("approved",), ("rejected",)):
        b, _ = decided(*args)
        assert problems(b) == [] and verify(b)["decisions"] == {"checked": 1, "older_without_digest": 0, "problems": []}


@pytest.mark.parametrize("sql, what", [
    ("DELETE FROM approvals", ["decision_missing"]), ("UPDATE approvals SET approver = 'x'", ["decision_changed", "decision_not_logged"]), ("UPDATE approvals SET fix_id = 'x'", ["decision_changed", "decision_not_logged"]), ("UPDATE approvals SET digest = 'x'", ["decision_changed", "decision_not_logged"]),
    ("UPDATE approvals SET decision = 'rejected'", ["decision_changed", "decision_not_logged"]), ("UPDATE approvals SET reason = 'x'", ["decision_changed"]), ("UPDATE approvals SET mode = 'auto'", ["decision_changed"]), ("DELETE FROM activity_log WHERE action IN ('fix.deciding', 'fix.approved')", ["decision_not_logged"]),
    ("DELETE FROM activity_log WHERE action = 'fix.approved'", []), ("UPDATE activity_log SET detail = json_set(detail, '$.digest', 'x') WHERE action = 'fix.sent'", ["sent_without_approval"]), ("UPDATE activity_log SET detail = json_set(detail, '$.approval_id', 'x') WHERE action = 'fix.sent'", ["sent_without_approval"]),
    ("UPDATE activity_log SET subject = 'x' WHERE action = 'fix.sent'", ["sent_without_approval"]), ("UPDATE activity_log SET detail = json_remove(detail, '$.approval_id') WHERE action = 'fix.sent'", ["sent_without_approval"])])
def test_a_decision_that_the_two_do_not_agree_on(sql, what):
    b, _ = decided()
    edit(b, sql)
    assert problems(b) == what


def test_a_decision_taken_back_does_not_send_anything():
    b, fix = decided()
    b.add("activity_log", action="fix.not_decided", subject=fix["fix_id"], actor=WHO, detail={"approval_id": fix["decision_token"]})
    assert problems(b) == ["decision_not_logged", "sent_without_approval"]
    b, fix = decided("rejected")
    b.add("activity_log", action="fix.sent", subject=fix["fix_id"], actor="outbound", detail={"approval_id": fix["decision_token"], "digest": fix["digest"]})
    assert problems(b) == ["sent_without_approval"]


def test_decisions_from_before_they_were_logged_first():
    b = Board()
    b.add("approvals", fix_id="f", decision="approved", approver=WHO, digest=None)
    b.add("activity_log", action="fix.sent", subject="f", actor="outbound", detail={})
    assert problems(b) == [] and verify(b)["decisions"]["older_without_digest"] == 1
    b.later().add("activity_log", action="fix.deciding", subject="g", actor=WHO, detail={"approval_id": "apr_1", "decision": "approved", "digest": "d"})
    assert problems(b) == []
    b.add("approvals", fix_id="f", decision="approved", approver=WHO, digest=None)
    assert problems(b) == ["decision_not_logged"], "from then on every one is in the log"


def test_a_record_written_late_need_not_carry_the_digest():
    for late, out in ((True, []), (False, ["decision_changed", "decision_not_logged"])):
        b = Board()
        b.add("approvals", approval_id="apr_1", fix_id="f", decision="approved", approver=WHO, digest="d")
        b.add("activity_log", action="fix.approved", subject="f", actor=WHO, detail={"approval_id": "apr_1", "recorded_late": late})
        assert problems(b) == out


def test_the_policy_signs_as_the_policy():
    b = Board()
    b.add("approvals", approval_id="apr_1", fix_id="f", decision="approved", approver="policy", digest="d", mode="auto")
    b.add("activity_log", action="fix.auto_approved", subject="f", actor="desk", detail={"approval_id": "apr_1", "digest": "d"})
    assert problems(b) == []


def test_a_seal_identity_that_may_not_read_decisions_says_so(monkeypatch):
    b = log(3)
    select = b.store.select
    monkeypatch.setattr(b.store, "select", lambda table, *a, **k: (_ for _ in ()).throw(PermissionError()) if table == "approvals" else select(table, *a, **k))
    assert verify(b)["decisions"] == {"checked": None, "why_not": "PermissionError"} and verify(b)["ok"] is True
