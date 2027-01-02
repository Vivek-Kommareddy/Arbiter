"""The sealed log against somebody who can write the tables: every change is found, and the right row is named."""
import json
import random
from datetime import datetime, timedelta, timezone

import pytest

from control.people import DEEP
from core import approvals, privacy, seal, util
from core.store import SqliteStore

START = datetime(2026, 1, 5, tzinfo=timezone.utc)
ACTORS = ["desk", "outbound", "intake", "ann@example.invalid", "bo@example.invalid"]
ACTIONS = ["case.opened", "fix.submitted", "fix.sent", "verdict.confirmed", "setting.changed", "restricted.viewed"]


def _log(store, rng, n, start=START):
    rows, at = [], start
    for i in range(n):
        at += timedelta(milliseconds=rng.choice([0, 0, 1, 400, 60000]))         # several rows in one millisecond, as in life
        rows.append({"activity_id": util.new_id("act"), "time": util.iso(at), "actor": rng.choice(ACTORS), "action": rng.choice(ACTIONS), "subject": f"case_{rng.randrange(40)}",
                     "detail": rng.choice([{}, {"n": i}, {"to": "é", "list": [1, None, 2.5]}]), "cost": rng.choice([0.0, 0.01, None])})
    order = rows[:]
    rng.shuffle(order)                   # rows land in the table in any order
    store.insert("activity_log", order)
    return at


@pytest.fixture()
def sealed(store, cfg):
    rng = random.Random(1)
    for _ in range(3):                   # three runs of the job, each a bit later
        last = store.select("activity_log", order="time desc", limit=1)
        _log(store, rng, 170, util.parse_ts(last[0]["time"]) + timedelta(seconds=1) if last else START)
        seal.seal(store, cfg, rows_per_seal=40)
    return store


def _raw(store, sql, *params):
    with store._lock:
        n = store._db.execute(sql, params).rowcount
        store._db.commit()
    return n


def _rows(store):
    return [dict(r) for r in store._db.execute("SELECT * FROM activity_log ORDER BY time, activity_id").fetchall()]


NEW = {"actor": "nobody@example.invalid", "action": "case.closed", "subject": "case_x", "detail": '{"n": -1}', "cost": 9.5, "time": None, "activity_id": "act_ffffffffffff"}


def _tamper(store, rng):
    """One change through raw SQL. Returns (kind, the place in the log a report must name)."""
    rows, kind = _rows(store), rng.choice(["edit", "edit", "edit", "delete", "insert", "swap", "copy", "seal_edit", "seal_delete", "seal_forge"])
    i = rng.randrange(len(rows) - 1)
    r, place = rows[i], lambda r: f"{r['time']} {r['activity_id']}"
    if kind == "edit":
        col = rng.choice(list(NEW))
        value = util.iso(util.parse_ts(r["time"]) + timedelta(milliseconds=rng.choice([-7, 3, 90000]))) if col == "time" else NEW[col]
        assert _raw(store, f"UPDATE activity_log SET {col} = ? WHERE activity_id = ?", value, r["activity_id"]) == 1
        if util.parse_ts(value if col == "time" else r["time"]) > util.parse_ts(rows[-1]["time"]):
            return "moved past the last seal", place(r)
        return f"edit {col}", place(r)
    if kind == "delete":
        _raw(store, "DELETE FROM activity_log WHERE activity_id = ?", r["activity_id"])
        return kind, place(r)
    if kind in ("insert", "copy"):
        new = {**r, "activity_id": util.new_id("act"), **({} if kind == "copy" else {"actor": "ghost"})}
        if place(new) > place(rows[-1]):
            new["time"] = rows[0]["time"]
        if rng.random() < 0.1:
            new["time"] = None
            place = lambda r: r["activity_id"]          # noqa: E731
        _raw(store, f"INSERT INTO activity_log ({', '.join(new)}) VALUES ({', '.join('?' * len(new))})", *new.values())
        return kind, place(new)
    if kind == "swap":                  # two rows trade places: each keeps its text and takes the other's time
        j = next((j for j in range(i + 1, len(rows)) if rows[j]["time"] != r["time"]), None)
        if j is None:
            return _tamper(store, rng)
        _raw(store, "UPDATE activity_log SET time = ? WHERE activity_id = ?", rows[j]["time"], r["activity_id"])
        _raw(store, "UPDATE activity_log SET time = ? WHERE activity_id = ?", r["time"], rows[j]["activity_id"])
        return kind, place(r)
    seals = seal._chain(store)
    s = seals[rng.randrange(len(seals) - 1)]          # the last one gone is told by the head kept outside, tested below
    if kind == "seal_delete":
        _raw(store, "DELETE FROM seals WHERE seal_id = ?", s["seal_id"])
        return kind, None
    if kind == "seal_edit":
        col = rng.choice(["row_count", "root", "previous_root", "signature", "sealed_at", "first_id"])
        _raw(store, f"UPDATE seals SET {col} = ? WHERE seal_id = ?", 7 if col == "row_count" else "f" * 64, s["seal_id"])
        return f"{kind} {col}", s["seal_id"]
    # A row is changed and its seal made to fit, by somebody who knows this program and not the key.
    inside = [x for x in rows if s["first_id"] <= place(x) <= s["last_id"]]
    x = inside[rng.randrange(len(inside))]
    _raw(store, "UPDATE activity_log SET actor = 'ghost' WHERE activity_id = ?", x["activity_id"])
    now = [r for r in store.select("activity_log", order="time asc, activity_id asc") if s["first_id"] <= place(r) <= s["last_id"]]
    hashes = [seal._row(r) for r in now]
    new = {**s, "root": seal._root(hashes, s["previous_root"]) + "." + "".join(h[:seal.TAG] for h in hashes)}
    _raw(store, "UPDATE seals SET root = ?, signature = ? WHERE seal_id = ?", new["root"], seal._sign(b"a guess", new), s["seal_id"])
    return kind, s["seal_id"]


def test_an_untouched_log_is_never_called_changed(store, cfg):
    rng, runs = random.Random(5), 40 if DEEP else 8
    for n in range(runs):
        last = store.select("activity_log", order="time desc", limit=1)
        _log(store, rng, rng.randrange(1, 260), util.parse_ts(last[0]["time"]) + timedelta(milliseconds=rng.choice([1, 5000])) if last else START)
        if n % 3 == 0:                   # not sealed every time: what is not sealed yet is counted, not reported
            seal.seal(store, cfg, rows_per_seal=rng.choice([1, 7, 200]))
        out = seal.verify_audit(store, cfg)
        assert out["ok"] and out["rows_checked"] + out["not_sealed_yet"] == store.count("activity_log")
    assert store.count("alerts", {"kind": "audit_chain_broken"}) == 0


def test_every_tampering_is_found_and_located(sealed, cfg):
    blob, rng = sealed._db.serialize(), random.Random(77)
    good = seal.verify_audit(sealed, cfg)
    assert good["ok"] and good["seals"] > 10 and good["not_sealed_yet"] == 0
    kinds, wrong, tried, different = {}, [], 5000 if DEEP else 250, set()
    s = SqliteStore(":memory:")
    for n in range(tried):
        s._db.deserialize(blob)
        kind, place = _tamper(s, rng)
        different.add((kind, str(place).split(" ")[0] if kind in ("insert", "copy") else place))      # a new row's id is chance: its time is its place
        out = seal.verify_audit(s, cfg)
        named = json.dumps(out["problems"])
        # A row that is gone is named by its number in its seal and the row before it; the others by their own place.
        if out["ok"] or (place and not kind.startswith(("delete", "edit activity_id", "edit time", "swap", "moved")) and place not in named):
            wrong.append((n, kind, place, out["problems"][:2]))
        elif place and kind == "delete":
            seals = [x for x in seal._chain(sealed) if x["first_id"] <= place <= x["last_id"]]
            if [p["seal"] for p in out["problems"]] != [seals[0]["seal_id"]] or out["problems"][0]["what"] != "row_missing":
                wrong.append((n, kind, place, out["problems"][:2]))
        elif place and kind.startswith(("edit time", "edit activity_id", "swap")):
            home = [x["seal_id"] for x in seal._chain(sealed) if x["first_id"] <= place <= x["last_id"]][0]
            if home not in [p["seal"] for p in out["problems"]]:
                wrong.append((n, kind, place, out["problems"][:2]))
        if kind.startswith("edit") and kind not in ("edit time", "edit activity_id") and out["problem_count"] != 1:
            wrong.append((n, kind, "one edit, reported as", out["problem_count"]))
        kinds[kind.split()[0]] = kinds.get(kind.split()[0], 0) + 1
    print(f"\n{tried} changes through raw SQL, {tried - len(wrong)} found and located: {kinds}; at least {len(different)} different ones")
    assert not wrong, wrong[:5]


def test_a_broken_chain_raises_one_alert_and_is_not_sealed_over(sealed, cfg):
    last = seal._chain(sealed)[-1]
    _raw(sealed, "UPDATE seals SET signature = 'x' WHERE seal_id = ?", last["seal_id"])
    assert not seal.verify_audit(sealed, cfg)["ok"] and not seal.verify_audit(sealed, cfg)["ok"]
    assert sealed.count("alerts", {"kind": "audit_chain_broken"}) == 1
    with pytest.raises(RuntimeError):
        seal.seal(sealed, cfg)


def test_the_end_cut_off_is_told_by_a_head_kept_outside(sealed, cfg):
    head, last = seal.verify_audit(sealed, cfg)["head"], seal._chain(sealed)[-1]
    before = seal._chain(sealed)[-2]
    _raw(sealed, "DELETE FROM seals WHERE seal_id = ?", last["seal_id"])
    _raw(sealed, "DELETE FROM activity_log WHERE time || ' ' || activity_id > ?", before["last_id"])
    assert seal.verify_audit(sealed, cfg)["ok"]                          # the tables alone cannot tell: the documented limit
    out = seal.verify_audit(sealed, cfg, expect_head=head)
    assert not out["ok"] and out["problems"][0]["what"] == "seals_removed"


def test_sealing_waits_for_rows_that_may_still_be_on_their_way(store, cfg):
    from core.log import activity
    activity(store, "a", "case.noted", "c1", {})
    assert seal.seal(store, cfg)["sealed_rows"] == 0 and seal.verify_audit(store, cfg)["not_sealed_yet"] == 1
    assert seal.seal(store, cfg, settle_minutes=-1)["sealed_rows"] == 1 and seal.seal(store, cfg, settle_minutes=-1)["seals_made"] == 0


def test_the_key_is_required_outside_the_simulator_and_another_key_does_not_fit(sealed, cfg, monkeypatch):
    monkeypatch.setenv(seal.KEY_ENV, "another key")
    assert not seal.verify_audit(sealed, cfg)["ok"]
    monkeypatch.delenv(seal.KEY_ENV)
    monkeypatch.setattr(type(cfg), "sim", property(lambda self: False))
    with pytest.raises(RuntimeError, match="sealing key"):
        seal.verify_audit(sealed, cfg)


def test_the_app_never_reads_the_key():
    from pathlib import Path
    for f in (Path(__file__).resolve().parents[2] / "app" / "backend").glob("*.py"):
        assert "SEAL_KEY" not in f.read_text() and "core.seal" not in f.read_text()


def test_the_approvals_table_is_held_against_the_log(make_world):
    from control.people import APP, WHY, waiting
    w = make_world(investigate=True)
    fixes = waiting(w.store)[:3]
    for f in fixes:
        approvals.decide(w.store, w.base, w.platform, f["fix_id"], APP, "approved", WHY)
    seal.seal(w.store, w.cfg, settle_minutes=-1)
    good = seal.verify_audit(w.store, w.cfg)
    assert good["ok"] and good["decisions"]["checked"] == 3
    rows = w.store.select("approvals")
    blob = w.store._db.serialize()
    for sql, value in (("UPDATE approvals SET approver = ? WHERE approval_id = ?", "ghost"), ("UPDATE approvals SET digest = ? WHERE approval_id = ?", "0"),
                       ("UPDATE approvals SET decision = ? WHERE approval_id = ?", "rejected"), ("DELETE FROM approvals WHERE ? = '' OR approval_id = ?", "x")):
        s = SqliteStore(":memory:")
        s._db.deserialize(blob)
        _raw(s, sql, value, rows[0]["approval_id"])
        assert seal.verify_audit(s, w.cfg)["decisions"]["problems"][0]["where"] == rows[0]["approval_id"], sql


@pytest.mark.parametrize("page", [1, 2, 7, 64])
def test_reading_the_log_in_pages_misses_nothing_and_repeats_nothing(store, page):
    _log(store, random.Random(3), 150)
    want = [f"{r['time']} {r['activity_id']}" for r in _rows(store)]
    assert [seal._place(r) for r in seal._rows(store, "", page=page)] == want
    assert [seal._place(r) for r in seal._rows(store, want[40], want[90], page=page)] == want[41:91]


ADMIN, HOW = "admin@example.invalid", "A restore of the log on Monday wrote this line again."


def _checked(store, cfg):
    return seal.verify_audit(store, cfg), seal.standing(store)


def _unseen(store):
    return store.count("alerts", {"kind": "audit_chain_broken", "seen": False})


def _spoil(store, n):
    row = _rows(store)[n]
    store._db.execute("DROP TRIGGER IF EXISTS activity_log_no_update")
    _raw(store, "UPDATE activity_log SET actor = 'x' || actor WHERE activity_id = ?", row["activity_id"])
    return row


def _explain(store):
    """An admin explains what the page shows them at this moment."""
    return seal.settle(store, ADMIN, HOW, seal.standing(store)["open"]["check_id"])


def test_an_explained_difference_raises_no_second_alert_and_another_one_does(sealed, cfg):
    with pytest.raises(ValueError, match="No full check is on record"):
        seal.settle(sealed, ADMIN, HOW, "chk_none")
    assert _checked(sealed, cfg)[1]["open"] is None
    with pytest.raises(ValueError, match="No check has found"):
        seal.settle(sealed, ADMIN, HOW, seal.standing(sealed)["last"]["check_id"])
    row = _spoil(sealed, 20)
    out, now = _checked(sealed, cfg)
    assert not out["ok"] and not out["settled"] and now["open"]["differences"] == 1 and _unseen(sealed) == 1
    _explain(sealed)
    entry = sealed.select("activity_log", {"action": seal.SETTLED})[0]
    assert entry["actor"] == ADMIN and HOW not in json.dumps(entry["detail"]) and sealed.get("staff_notes", entry["detail"]["reason"])["text"] == HOW
    assert _unseen(sealed) == 0 and seal.standing(sealed)["open"] is None
    out, now = _checked(sealed, cfg)
    assert not out["ok"] and out["settled"] and now["open"] is None and _unseen(sealed) == 0, "the same difference, which is explained"
    _spoil(sealed, 90)
    out, now = _checked(sealed, cfg)
    assert not out["settled"] and out["problem_count"] == 2 and now["open"]["differences"] == 2 and _unseen(sealed) == 1
    _explain(sealed)
    _raw(sealed, "UPDATE activity_log SET actor = ? WHERE activity_id = ?", row["actor"], row["activity_id"])
    out, now = _checked(sealed, cfg)
    assert not out["settled"] and now["open"]["differences"] == 1, "a line put back is a change as well"


def test_a_log_that_was_mended_still_needs_its_explanation(sealed, cfg):
    row = _spoil(sealed, 20)
    seal.verify_audit(sealed, cfg)
    _raw(sealed, "UPDATE activity_log SET actor = ? WHERE activity_id = ?", row["actor"], row["activity_id"])
    out, now = _checked(sealed, cfg)
    assert out["ok"] and now["last"]["ok"] and now["open"]["differences"] == 1
    _explain(sealed)
    assert seal.standing(sealed)["open"] is None


def test_a_settlement_written_before_any_check_explains_nothing(sealed, cfg):
    """Whoever can write the tables changes a line and writes an explanation beside it, with the right fingerprint, before the job looks."""
    _spoil(sealed, 20)
    copy = SqliteStore(":memory:")
    copy._db.deserialize(sealed._db.serialize())
    found = seal.verify_audit(copy, cfg)["found"]
    from core.log import activity
    activity(sealed, ADMIN, seal.SETTLED, "audit", {"found": found, "check_id": "chk_1", "differences": 1, "reason": "note_1"})
    sealed.insert("audit_checks", {"check_id": "chk_1", "at": util.iso(), "ok": False, "differences": 1, "found": found, "rows_checked": 1, "head": None, "signature": "guess"})
    out = seal.verify_audit(sealed, cfg)
    assert not out["ok"] and not out["settled"] and _unseen(sealed) == 1 and "check_changed" in {p["what"] for p in out["problems"]}


def test_a_check_that_was_rewritten_is_named(sealed, cfg):
    _spoil(sealed, 20)
    seal.verify_audit(sealed, cfg)
    sealed._db.execute("DROP TRIGGER IF EXISTS audit_checks_no_update")
    _raw(sealed, "UPDATE audit_checks SET ok = 1, differences = 0")
    assert "check_changed" in {p["what"] for p in seal.verify_audit(sealed, cfg)["problems"]}


@pytest.mark.parametrize("again", [
    "UPDATE activity_log SET actor = 'ceo@example.invalid', action = 'fix.approved' WHERE activity_id = ?",
    "UPDATE activity_log SET cost = 7 WHERE activity_id = ?",
    "UPDATE activity_log SET subject = 'another' WHERE activity_id = ?"])
def test_a_line_that_was_explained_and_is_changed_once_more_raises_the_alert_again(sealed, cfg, again):
    """The explanation is for what the line said then. Otherwise one explained line could be rewritten to anything from then on."""
    row = _spoil(sealed, 20)
    _checked(sealed, cfg)
    _explain(sealed)
    assert _checked(sealed, cfg)[0]["settled"]
    _raw(sealed, again, row["activity_id"])
    out, now = _checked(sealed, cfg)
    assert not out["settled"] and now["open"]["differences"] == 1 and _unseen(sealed) == 1


def test_the_same_holds_for_a_line_that_was_slipped_in_and_for_an_approval(make_world):
    w = make_world(reruns=True, outbound=True, investigate=True)
    w.approve_all(w.case_for("D1")["case_id"])
    s, cfg = w.store, w.cfg
    seal.seal(s, cfg, settle_minutes=-1)
    s._db.execute("DROP TRIGGER IF EXISTS approvals_no_update")
    s._db.execute("DROP TRIGGER IF EXISTS activity_log_no_update")
    one, added = s.select("approvals")[0], {**_rows(s)[3], "activity_id": "act_slipped", "actor": "first"}
    s.insert("activity_log", added)
    _raw(s, "UPDATE approvals SET reason = 'first' WHERE approval_id = ?", one["approval_id"])
    out, _ = _checked(s, cfg)
    assert {"row_added", "decision_changed"} <= {p["what"] for p in out["problems"] + out["decisions"]["problems"]}
    _explain(s)
    assert _checked(s, cfg)[0]["settled"]
    for change in (("UPDATE approvals SET reason = 'second' WHERE approval_id = ?", one["approval_id"]), ("UPDATE activity_log SET actor = 'second' WHERE activity_id = ?", "act_slipped")):
        _raw(s, *change)
        assert not _checked(s, cfg)[0]["settled"], change
        _explain(s)
        assert _checked(s, cfg)[0]["settled"]


def test_an_admin_explains_only_what_they_had_before_them(sealed, cfg):
    """Another line is changed and found while the form is open. The sentence about the first line does not cover the second."""
    _spoil(sealed, 20)
    _checked(sealed, cfg)
    shown = seal.standing(sealed)["open"]
    assert seal.verify_audit(sealed, cfg)["found"] == shown["found"]         # found again by a later check: that is the same thing
    _spoil(sealed, 90)
    _checked(sealed, cfg)
    with pytest.raises(ValueError, match="something else since you opened"):
        seal.settle(sealed, ADMIN, HOW, shown["check_id"])
    for no in ("", None, "chk_guess"):
        with pytest.raises(ValueError, match="something else"):
            seal.settle(sealed, ADMIN, HOW, no)
    assert not sealed.count("activity_log", {"action": seal.SETTLED}) and _unseen(sealed) == 1


def test_a_check_that_runs_while_the_explanation_is_written_stays_open(sealed, cfg, monkeypatch):
    _spoil(sealed, 20)
    _checked(sealed, cfg)
    shown, write = seal.standing(sealed)["open"], privacy.staff_text

    def slow(*a):
        _spoil(sealed, 90)
        seal.verify_audit(sealed, cfg)
        later = util.now() + timedelta(seconds=2)           # the entry is written after that check
        monkeypatch.setattr(util, "now", lambda: later)
        return write(*a)
    monkeypatch.setattr(privacy, "staff_text", slow)
    now = seal.settle(sealed, ADMIN, HOW, shown["check_id"])
    assert now["open"]["differences"] == 2 and _unseen(sealed) == 1


def test_what_earlier_checks_found_is_counted_until_it_is_explained(sealed, cfg):
    """One line was changed and put back, another one was changed after it: who explains the second has to hear of the first."""
    row = _spoil(sealed, 20)
    _checked(sealed, cfg)
    _raw(sealed, "UPDATE activity_log SET actor = ? WHERE activity_id = ?", row["actor"], row["activity_id"])
    _spoil(sealed, 90)
    now = _checked(sealed, cfg)[1]
    assert now["open"]["differences"] == 1 and now["earlier"] == 1
    _explain(sealed)
    assert seal.standing(sealed)["earlier"] == 0


def test_a_log_that_could_not_be_read_to_its_end_cannot_be_explained(sealed, cfg):
    """One value nobody can read hides every other change: an explanation of it would cover them all."""
    row = _spoil(sealed, 20)
    _raw(sealed, "UPDATE activity_log SET detail = '{' WHERE activity_id = ?", row["activity_id"])
    out, now = _checked(sealed, cfg)
    assert {p["what"] for p in out["problems"]} == {"unreadable"} and now["open"] and not seal.may_settle(now["open"])
    with pytest.raises(ValueError, match="could not read the log to its end"):
        _explain(sealed)
    from core.log import activity
    activity(sealed, ADMIN, seal.SETTLED, "audit", {"found": now["open"]["found"], "check_id": now["open"]["check_id"], "differences": 1, "reason": "note_1"})
    assert not seal.verify_audit(sealed, cfg)["settled"]


def _by_hand(store, check, **other):
    """What somebody who may write the log table, and is not the app, can put there: everything an explanation holds but its signature."""
    from core.log import activity
    activity(store, ADMIN, seal.SETTLED, "audit", {"at": util.iso(), "found": check["found"], "check_id": check["check_id"], "differences": check["differences"], "reason": "note_1", **other})


def test_an_explanation_that_was_not_written_through_the_app_is_named_and_explains_nothing(sealed, cfg):
    _spoil(sealed, 20)
    _, now = _checked(sealed, cfg)
    for more in ({}, {"signature": "guess"}):
        _by_hand(sealed, now["open"], **more)
        assert seal.standing(sealed)["open"] and seal.standing(sealed)["settled"] is None, "the page does not take it for one either"
    out, now = _checked(sealed, cfg)
    assert not out["settled"] and _unseen(sealed) == 1
    assert [p["what"] for p in out["problems"]].count("explanation_not_from_the_app") == 2 and now["open"]["differences"] == 3
    _explain(sealed)
    out, now = _checked(sealed, cfg)
    assert out["settled"] and now["open"] is None, "the admin has read of the forged ones as well, and explained all three"


@pytest.mark.parametrize("what", ["found", "check_id", "differences", "reason", "actor", "at"])
def test_an_explanation_cannot_be_turned_into_another(sealed, cfg, what):
    """Its signature holds who said it, when, in which words and about what."""
    _spoil(sealed, 20)
    _checked(sealed, cfg)
    _explain(sealed)
    entry = sealed.select("activity_log", {"action": seal.SETTLED})[0]
    if what == "actor":
        entry["actor"] = "another@example.invalid"
    else:
        entry["detail"][what] = 7 if what == "differences" else "other"
    sealed.insert("activity_log", {**entry, "activity_id": "act_copy", "time": util.iso()})
    out, _ = _checked(sealed, cfg)
    assert "explanation_not_from_the_app" in {p["what"] for p in out["problems"]} and not out["settled"]


def test_a_forged_explanation_does_not_hide_the_real_one(sealed, cfg):
    _spoil(sealed, 20)
    _checked(sealed, cfg)
    _explain(sealed)
    word = seal.standing(sealed)["settled"]
    _by_hand(sealed, {"found": "f", "check_id": "chk", "differences": 0})
    assert seal.standing(sealed)["settled"] == word


def test_without_the_key_nothing_is_explained_and_nothing_is_called_forged(sealed, cfg, monkeypatch):
    """A workspace where the key was not set up: an admin is told so, and the check says that it could not tell."""
    _spoil(sealed, 20)
    _checked(sealed, cfg)
    shown = seal.standing(sealed)["open"]
    monkeypatch.setenv("ARBITER_MODE", "databricks")
    monkeypatch.setenv("ARBITER_CATALOG", "main")
    monkeypatch.delenv(seal.EXPLAIN_ENV, raising=False)
    with pytest.raises(ValueError, match=seal.EXPLAIN_ENV):
        seal.settle(sealed, ADMIN, HOW, shown["check_id"])
    assert not sealed.count("activity_log", {"action": seal.SETTLED}) and not sealed.count("staff_notes")
    _by_hand(sealed, shown)
    out = seal.verify_audit(sealed, cfg)
    assert not out["settled"] and out["problem_count"] == 1 and seal.EXPLAIN_ENV in out["covers"]
    monkeypatch.setenv(seal.EXPLAIN_ENV, "a key the app and the seal identity hold")
    assert "explanation_not_from_the_app" in {p["what"] for p in seal.verify_audit(sealed, cfg)["problems"]}
    seal.settle(sealed, ADMIN, HOW, seal.standing(sealed)["open"]["check_id"])
    assert seal.verify_audit(sealed, cfg)["settled"]
    monkeypatch.setenv(seal.EXPLAIN_ENV, "another key")
    assert not seal.verify_audit(sealed, cfg)["settled"]
