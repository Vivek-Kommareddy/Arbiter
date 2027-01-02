"""Taking a fix back: undone at the target once, whoever presses at the same time, and on record however the step was cut short."""
import re
from datetime import timedelta
from types import SimpleNamespace

import pytest

from core import approvals, incidents, intents, reconcile, util
from core.config import effective
from core.store import StoreUnavailable
from tests.reliability import harness as H

ONE, TWO, WHY = "one@example.invalid", "two@example.invalid", "It made other answers worse."


@pytest.fixture(scope="module")
def shipped(board, tmp_path_factory):
    """A case whose fix is at its target, with a clock that stands still."""
    path, expected = board
    with H.clock():
        store = H.copy_of(path)
        case, platform = H.one_case(store, expected, "D1"), H.platform_for(store)
        H.drive(store, platform)
        fix = store.select("fixes", {"case_id": case, "state": "watching"})[0]
        approvals.nudge(store, case)
        kept = tmp_path_factory.mktemp("shipped") / "board.db"
        store._db.execute("VACUUM INTO ?", (str(kept),))
        yield kept, fix


class Target:
    """A connector that can undo, and counts how often it did."""
    def __init__(self, platform, then=lambda: None, able=True):
        self._platform, self.then, self.able, self.undone = platform, then, able, 0

    def __getattr__(self, name):
        return getattr(self._platform, name)

    def undo(self, fix):
        self.undone += 1
        if self.undone == 1:
            self.then()
        return self.able


def test_two_people_who_roll_back_at_once_undo_once(shipped):
    path, fix = shipped
    store, refused = H.copy_of(path), []

    def second():
        with pytest.raises(approvals.AlreadyDecided) as no:
            approvals.rollback(mine, H.BASE, target, fix["fix_id"], TWO, WHY)
        refused.append(str(no.value))
    target = Target(H.platform_for(store), second)
    mine, read = store, store.get           # the second person read the fix before the first one moved it
    store.get = lambda table, key: {**fix} if table == "fixes" and refused == [] and target.undone else read(table, key)
    out = approvals.rollback(store, H.BASE, target, fix["fix_id"], ONE, WHY)
    assert target.undone == 1 and refused and "Somebody else" in refused[0]
    assert out["state"] == "reverted" and out["undone_at_target"] is True and out["undo"]["rollback"]["by"] == ONE
    assert [a["actor"] for a in store.select("activity_log", {"action": "fix.rolled_back"})] == [ONE]


def test_a_fix_that_moved_on_is_not_undone(shipped):
    path, fix = shipped
    store = H.copy_of(path)
    target, read = Target(H.platform_for(store)), store.get
    store.update("fixes", {"fix_id": fix["fix_id"]}, {"state": "confirmed"})
    store.get = lambda table, key: {**fix} if table == "fixes" else read(table, key)        # read while it was still being watched
    with pytest.raises(approvals.AlreadyDecided):
        approvals.rollback(store, H.BASE, target, fix["fix_id"], ONE, WHY)
    assert not target.undone and read("fixes", fix["fix_id"])["state"] == "confirmed"


@pytest.mark.parametrize("able", [True, False])
def test_a_rollback_cut_short_is_finished_by_the_hourly_check(shipped, able):
    """Every write of the step fails in turn, and every one after it, as when the process dies there. The connector can undo, or cannot."""
    path, fix = shipped
    cuts = 0
    for n in range(1, 30):
        store = H.copy_of(path)
        target = Target(H.platform_for(store), able=able)
        store.arm([n], "outage", "before")
        try:
            approvals.rollback(store, H.BASE, target, fix["fix_id"], ONE, WHY)
            done = True
        except StoreUnavailable:
            done = False
        store.armed = store.down = False
        if done:
            break
        cuts += 1
        before = store.get("fixes", fix["fix_id"])["state"]
        H.later(45)
        reconcile.run(store, H.BASE, H.platform_for(store))
        now, entries = store.get("fixes", fix["fix_id"]), store.select("activity_log", {"action": "fix.rolled_back"})
        if before != "reverted":
            assert now["state"] == fix["state"] and not entries and not target.undone, f"write {n}: nothing was taken, so nothing is undone"
            continue
        assert now["state"] == "reverted" and target.undone <= 1
        assert len(entries) == 1 and entries[0]["actor"] == ONE and entries[0]["detail"]["undone_at_target"] is now["undo"]["undone_at_target"]
        told = [a["message"] for a in store.select("alerts", {"kind": "undo_by_hand", "subject": fix["fix_id"]})]
        assert now["undo"]["undone_at_target"] in (able, None) and told == {True: [], False: [approvals.LIVE_STILL], None: [approvals.LIVE_PERHAPS]}[now["undo"]["undone_at_target"]]
        assert store.get("staff_notes", entries[0]["detail"]["reason"])["text"] == WHY
        assert store.get("cases", fix["case_id"])["state"] == "review"
        assert not reconcile.run(store, H.BASE, H.platform_for(store))["repaired"].get("a_rollback_is_on_record"), "it is finished once"
        H.later(-45)
    assert cuts >= 4


class Dies(BaseException):
    """The process is gone: nothing after it runs."""


def _raise(exc):
    raise exc


@pytest.mark.parametrize("undo,stored,says", [(lambda f: True, True, None), (lambda f: False, False, approvals.LIVE_STILL), (lambda f: _raise(TimeoutError("no answer")), None, approvals.LIVE_PERHAPS),
                                              (lambda f: _raise(Dies()), None, approvals.LIVE_PERHAPS)], ids=["undone", "cannot", "no answer", "died"])
def test_a_change_that_may_still_be_live_is_an_alert_until_somebody_has_read_it(shipped, undo, stored, says):
    """Every page says "Rolled back". Whoever did not see the reply to their click learns it here, and from the incident."""
    path, fix = shipped
    store = H.copy_of(path)
    target = Target(H.platform_for(store))
    target.undo = undo
    try:
        out = approvals.rollback(store, H.BASE, target, fix["fix_id"], ONE, WHY)
        assert out["undone_at_target"] is (stored is True), "the reply says undone only when it is known"
    except Dies:
        assert store.get("fixes", fix["fix_id"])["state"] == "reverted"
    H.later(45)
    for _ in range(2):
        reconcile.run(store, H.BASE, H.platform_for(store))
    assert store.get("fixes", fix["fix_id"])["undo"]["undone_at_target"] is stored
    assert [a["message"] for a in store.select("alerts", {"kind": "undo_by_hand"})] == [says] * bool(says)
    mine = lambda: [i for i in incidents.derive(store, H.BASE) if i["key"] == "undo_by_hand"]  # noqa: E731
    assert [(i["status"], i["severity"]) for i in mine()] == [("open", "major")] * bool(says)
    approvals.alerts_seen(store, TWO)
    assert [i["status"] for i in mine()] == ["resolved"] * bool(says)
    H.later(-45)


def test_finishing_a_rollback_late_leaves_a_case_that_moved_on(shipped):
    path, fix = shipped
    store = H.copy_of(path)
    asked = {"by": ONE, "reason": "note_1", "at": util.iso(util.now() - timedelta(minutes=50)), "token": "undo_1"}
    store.update("fixes", {"fix_id": fix["fix_id"]}, {"state": "reverted", "undo": {"undone_at_target": False, "rollback": asked}})
    for touched, state in ((util.iso(util.now() - timedelta(minutes=40)), "prove"), (util.iso(util.now() - timedelta(minutes=60)), "review")):
        store.update("cases", {"case_id": fix["case_id"]}, {"state": "prove", "updated_at": touched})
        approvals.record_rollback(store, store.get("fixes", fix["fix_id"]), again=True)
        assert store.get("cases", fix["case_id"])["state"] == state
    assert store.count("activity_log", {"action": "fix.rolled_back"}) == 1


def test_who_comes_second_is_told_what_became_of_the_draft():
    """One sentence for every state a fix can be in, with no word of the code in it."""
    from board.schema import FIX_STATES
    assert set(approvals.BECAME) == set(FIX_STATES)
    for state in FIX_STATES:
        said = approvals._now({"state": state, "approver": ONE})
        assert re.fullmatch(r"(it|sending it) [a-z ]+(, by one@example\.invalid)?", said), said
        assert (", by " in said) == (state in ("approved", "rejected"))


# ---- steps written down ---------------------------------------------------------------------------------------------

def test_a_step_is_not_taken_as_done_by_its_state_alone(shipped):
    """The move put a proof on the row. A row in the right state with another proof was moved by somebody else."""
    path, fix = shipped
    store = H.copy_of(path)
    store.update("fixes", {"fix_id": fix["fix_id"]}, {"state": "drafted", "proof": {"status": "old"}})
    for proof, void in (({"status": "passed", "runs": (1, 2)}, True), ({"status": "old"}, False)):
        step = intents.run(store, "fix.proved", fix["fix_id"], "drafted", [
            {"do": "move", "table": "fixes", "where": {"fix_id": fix["fix_id"], "state": "proving"}, "values": {"state": "drafted", "proof": proof}},
            intents.log("tester", "fix.proved", fix["fix_id"], {"status": proof["status"]})])
        assert step.void is void
    assert [a["detail"]["status"] for a in store.select("activity_log", {"action": "fix.proved", "actor": "tester"})] == ["old"]


def test_rows_of_one_step_go_out_together(shipped):
    path, fix = shipped
    store = H.copy_of(path)
    row = lambda n: {"do": "insert", "table": "recalls", "row": {"recall_id": f"rcl_{n}", "case_id": "c", "turn_id": f"t{n}", "state": "corrected", "created_at": util.iso()}}  # noqa: E731
    effects = [row(1), row(2), row(3), intents.log("a", "x.one", "s"), intents.log("a", "x.two", "s"), row(4)]
    counts = []
    for given in (effects, effects[:1]):
        seen, real = [], store._run
        store._run = lambda sql, params: (seen.append(sql), real(sql, params))[1]
        intents.run(store, "test.rows", "s", None, given)
        store._run = real
        counts.append(sum(1 for s in seen if "recalls" in s or "activity_log" in s))
    assert store.count("recalls", {"recall_id": ("in", ["rcl_1", "rcl_2", "rcl_3", "rcl_4"])}) == 4
    assert store.count("activity_log", {"action": ("in", ["x.one", "x.two"])}) == 2
    assert counts[0] == 3 * counts[1], "three rows, two entries, one row: three groups, in the order they were written down"


def test_a_store_that_goes_away_while_a_fix_is_proved_leaves_it_to_be_finished(shipped, monkeypatch):
    from core import fixes
    path, fix = shipped
    store = H.copy_of(path)
    ctx = SimpleNamespace(store=store, cfg=effective(H.BASE, store))
    monkeypatch.setattr(fixes.controls, "reruns_allowed", lambda *a: None)
    for broke, left in ((StoreUnavailable("injected", maybe_applied=True), "proving"), (ZeroDivisionError(), "drafted")):
        store.update("fixes", {"fix_id": fix["fix_id"]}, {"state": "drafted", "proof": None})

        def stopped(*a, broke=broke):
            raise broke
        monkeypatch.setattr(fixes, "_prove", stopped)
        with pytest.raises(type(broke)):
            fixes.prove(ctx, fix, {})
        now = store.get("fixes", fix["fix_id"])
        assert now["state"] == left and not now["proof"], "a proof that may be finished already is not thrown away, one that broke is no proof under way"


def test_neighbouring_rows_of_two_tables_each_reach_their_own(store):
    """Neighbours that add rows to one table go out as one statement. Those of another table start the next one."""
    note = lambda n: {"do": "insert", "table": "memory", "row": {"memory_id": f"m{n}", "kind": "ruling", "key": "k", "value": {}, "created_at": util.iso()}}  # noqa: E731
    recall = lambda n: {"do": "insert", "table": "recalls", "row": {"recall_id": f"r{n}", "case_id": "c", "turn_id": f"t{n}", "state": "corrected", "created_at": util.iso()}}  # noqa: E731
    step = intents.run(store, "two.tables", "s", None, [note(1), note(2), recall(1), recall(2), note(3)])
    assert sorted(step.done) == [0, 1, 2, 3, 4] and not store.count("intents", {"state": "open"})
    assert {m["memory_id"] for m in store.select("memory")} == {"m1", "m2", "m3"} and {r["recall_id"] for r in store.select("recalls")} == {"r1", "r2"}


@pytest.mark.parametrize("stored, live", [(True, False), (False, True), (None, None)])
def test_whoever_undoes_it_by_hand_says_so_once_and_it_ends_there(shipped, stored, live):
    """Until somebody has said so, every place that shows the fix says that the change may still be live."""
    path, fix = shipped
    store = H.copy_of(path)
    assert approvals.taken_back(store.get("fixes", fix["fix_id"])) is None
    with pytest.raises(approvals.ApprovalError, match="only a fix that was rolled back"):
        approvals.undone_by_hand(store, fix["fix_id"], TWO, WHY)
    target = Target(H.platform_for(store), able=stored)
    if stored is None:
        target.undo = lambda fix: None
    approvals.rollback(store, H.BASE, target, fix["fix_id"], ONE, WHY)
    store.update("fixes", {"fix_id": fix["fix_id"]}, {"undo": {**store.get("fixes", fix["fix_id"])["undo"], "undone_at_target": stored}})
    said = approvals.taken_back(store.get("fixes", fix["fix_id"]))
    assert said["live"] is live and said["by"] is None and ("live" in said["sentence"]) is (live is not False)
    if stored:
        with pytest.raises(approvals.AlreadyDecided):
            approvals.undone_by_hand(store, fix["fix_id"], TWO, WHY)
        return
    approvals.alert(store, "undo_by_hand", "x", fix["fix_id"])
    approvals.alert(store, "undo_by_hand", "x", "another")
    with pytest.raises(approvals.ApprovalError):
        approvals.undone_by_hand(store, fix["fix_id"], TWO, "ok")
    approvals.undone_by_hand(store, fix["fix_id"], TWO, "I put the page back as it was.")
    now, entry = store.get("fixes", fix["fix_id"]), store.select("activity_log", {"action": "fix.undone_by_hand"})
    assert approvals.taken_back(now) | {"at": None} == {"live": False, "sentence": "It was taken back here, and undone at its target by hand.", "by": TWO, "at": None}
    assert len(entry) == 1 and entry[0]["actor"] == TWO and "the page" not in str(entry[0]["detail"]) and store.get("staff_notes", entry[0]["detail"]["reason"])["text"] == "I put the page back as it was."
    assert {a["subject"] for a in store.select("alerts", {"kind": "undo_by_hand", "seen": False})} == {"another"}
    with pytest.raises(approvals.AlreadyDecided):
        approvals.undone_by_hand(store, fix["fix_id"], ONE, WHY)


@pytest.mark.parametrize("answer", [False, True, None], ids=["cannot", "could after all", "no answer"])
def test_what_a_person_undid_while_the_rollback_still_waited_for_the_target_stays_on_record(shipped, answer):
    """The desk offers "I undid it by hand" from the moment the fix is taken back. A slow connector answers after the person did."""
    path, fix = shipped
    store = H.copy_of(path)
    target = Target(H.platform_for(store))

    def slow(f):
        approvals.undone_by_hand(store, fix["fix_id"], TWO, "I put the page back as it was.")
        return answer if answer is not None else _raise(TimeoutError("no answer"))
    target.undo = slow
    out = approvals.rollback(store, H.BASE, target, fix["fix_id"], ONE, WHY)
    back = approvals.taken_back(store.get("fixes", fix["fix_id"]))
    assert out["undone_at_target"] is True and (back["live"], back["by"]) == (False, TWO) and back["at"]
    assert out["undo"]["rollback"]["by"] == ONE and out["undo"]["by_hand"]["by"] == TWO
    assert not store.count("alerts", {"kind": "undo_by_hand", "seen": False})
    entry = store.select("activity_log", {"action": "fix.rolled_back"})
    assert len(entry) == 1 and entry[0]["detail"]["undone_at_target"] is answer, "the log says what the connector said"
    H.later(45)
    reconcile.run(store, H.BASE, H.platform_for(store))
    assert approvals.taken_back(store.get("fixes", fix["fix_id"])) == back and not store.count("alerts", {"kind": "undo_by_hand", "seen": False})
    H.later(-45)


@pytest.mark.parametrize("at", ["before the answer is written", "before the alert is written"])
def test_a_word_that_arrives_between_two_writes_of_the_rollback_is_not_lost(shipped, at, monkeypatch):
    path, fix = shipped
    store, said = H.copy_of(path), []
    target = Target(H.platform_for(store), able=False)
    name = "move" if at.startswith("before the answer") else "alert"
    do = approvals.intents.EFFECTS["move"] if name == "move" else approvals.alert

    def first(*a, **k):
        if not said and (name == "alert" or "state" not in k["where"]):
            said.append(approvals.undone_by_hand(store, fix["fix_id"], TWO, "I put the page back as it was."))
        return do(*a, **k)
    monkeypatch.setitem(approvals.intents.EFFECTS, "move", first) if name == "move" else monkeypatch.setattr(approvals, "alert", first)
    approvals.rollback(store, H.BASE, target, fix["fix_id"], ONE, WHY)
    assert said and approvals.taken_back(store.get("fixes", fix["fix_id"]))["live"] is False
    assert not store.count("alerts", {"kind": "undo_by_hand", "seen": False})


def test_the_day_somebody_undid_a_fix_by_hand_cuts_the_watch_of_another(store):
    """The other fix was taken back here long ago and stayed live at its target until a person undid it, a week into this watch. The same
    question failed again from that day on: no fault of the fix that is being watched."""
    from core import fixes
    for cid, sent, state in (("c", 14, "watching"), ("d", 60, "reverted")):
        store.insert("cases", {"case_id": cid, "turn_id": f"opened-{cid}", "turn_ids": [f"opened-{cid}"], "pattern_key": "own", "domain": "claims", "state": "learn", "reopened": 0, "planted": False})
        store.insert("fixes", {"fix_id": "fix-" + cid, "case_id": cid, "type": "ontology_page", "state": state, "mode": "manual", "handed_off_at": util.ago(days=sent), "watch_until": util.ago(hours=1)})
    for action, days in (("fix.rolled_back", 40), ("fix.undone_by_hand", 7)):
        store.insert("activity_log", {"activity_id": action, "time": util.ago(days=days), "actor": TWO, "action": action, "subject": "fix-d", "detail": {}, "cost": 0.0})
    for key, days, fails in (("own", 20, 20), ("own", 10, 20), ("own", 3, 90), ("other", 20, 30), ("other", 10, 30), ("other", 3, 30)):
        rows = [{"turn_id": f"{key}{days}-{i}", "time": util.ago(days=days, minutes=i), "pattern_key": key, "domain": "claims", "status": "ok", "cited_assets": []} for i in range(100)]
        store.insert("turns_redacted", rows)
        store.insert("scores", [{"turn_id": r["turn_id"], "satisfaction": 0.5, "basis": ["thumb_down" if i < fails else "thumb_up"]} for i, r in enumerate(rows)])
    out = fixes.watch(store, H.BASE, None)[0]
    assert (out["before"], out["after"], out["turns_after"], out["other_fixes"]) == (0.2, 0.2, 100, 1) and out["verdict"] != "harmed" and out["helped"] is not False
