"""Removing one person: what goes, what stays for the others, and the hold that stops it."""
import json

import pytest

from core import erasure, privacy, util
from core.log import set_setting, setting
from tests.behaviour.desk import WHO, WHY, Board

ANN, BOB = "p_ann", "p_bob"


def asked_by(b, person, question="What was net revenue in the alpine region?", key="alpine net region revenue", **case):
    """One case about one question of one person, with everything a case gathers."""
    turn = b.add("turns", question=question, person_hash=person, pattern_key=key, conversation_id="c", channel="chat", status="ok")
    tid = turn["turn_id"]
    b.add("turns_redacted", turn_id=tid, question=question, person_hash=person, pattern_key=key, status="ok")
    for t in ("signals", "scores"):
        b.add(t, turn_id=tid)
    row = b.add("cases", turn_id=tid, turn_ids=[tid], pattern_key=key, state="learn", domain="finance", search=question, note="n", related_cases=[], assets=[], reopened=0, **case)
    from core.log import activity
    activity(b.store, "sweeper", "case.opened", row["case_id"], {"turn_id": tid})
    about = {"case_id": row["case_id"]}
    for t in ("findings", "reruns", "deliberations", "messages", "beliefs", "clusters", "spans"):
        b.add(t, **about)
    b.verdict(row, support=["x"], contributing=[{"cause": "x"}])
    fix = b.fix(row, state="watching", patch={"to": "x"})
    b.add("recalls", turn_id=tid, person_hash=person, **about)
    b.add("benchmark", question=question, pattern_key=key, state="active")
    b.add("precedents", pattern_key=key, state="active")
    b.add("eval_set", **about)
    note = privacy.staff_text(b.store, fix["fix_id"], WHO, "read with care")
    return turn, row, fix, note


def where_it_says(b, *words) -> dict:
    """{table: rows} in which one of the words still stands."""
    from board.schema import TABLES
    out = {}
    for t in TABLES:
        n = sum(any(w in json.dumps(r, default=str) for w in words) for r in b.store.select(t))
        if n:
            out[t] = n
    return out


def test_what_one_person_asked_goes_and_what_another_asked_stays():
    b = Board()
    turn, case, fix, note = asked_by(b, ANN)
    other, kept, their_fix, their_note = asked_by(b, BOB, "How many orders were shipped?", "order shipped")
    before = {t: b.store.select(t) for t in ("turns", "findings", "messages", "precedents", "benchmark", "recalls", "eval_set")}
    out = erasure.erase(b.store, b.cfg, ANN, "admin")
    assert (out["state"], out["turns"], out["cases"], out["cases_nobody_can_place"]) == ("erased", 1, 1, 0)
    assert where_it_says(b, "alpine", f'"{turn["turn_id"]}"') == {"activity_log": 1, "cases": 1}, "the case keeps the id of its turn, and the log that it was opened"
    for t in erasure.BY_CASE + erasure.BY_TURN:
        assert b.store.count(t, {"case_id": case["case_id"]} if t in erasure.BY_CASE else {"turn_id": turn["turn_id"]}) == 0, t
    now, row, v = b.get(fix), b.get(case, "cases"), b.store.select("verdicts", {"case_id": case["case_id"]})[0]
    assert (now["draft"], now["title"], now["target"], now["patch"], now["proof"], now["undo"], now["state"]) == (erasure.GONE,) * 3 + (None,) * 3 + ("watching",)
    assert (row["search"], row["pattern_key"], row["note"], row["turn_ids"]) == (None, None, None, []) and v["support"] is None is v["contributing"] and v["verdict"] == "ai_wrong"
    assert b.store.get("staff_notes", note)["text"] is None and b.store.get("staff_notes", note)["erased"] and b.store.get("staff_notes", note)["digest"] is None
    for t, rows in before.items():
        assert [r for r in rows if r in b.store.select(t)] == [r for r in rows if "alpine" not in json.dumps(r) and r.get("case_id") in (None, kept["case_id"]) and r.get("turn_id") in (None, other["turn_id"])], t
    assert b.get(their_fix) == their_fix and b.get(kept, "cases") == kept and b.store.get("staff_notes", their_note)["text"] == "read with care"
    entry, = b.log("privacy.erased")
    assert entry["actor"] == "admin" and entry["detail"]["removed"] == out["removed"] and out["removed"]["turns"] == out["removed"]["cases"] == out["removed"]["precedents"] == 1 and setting(b.store, "privacy.erasing") == {}
    assert erasure.erase(b.store, b.cfg, ANN, "admin")["turns"] == 0, "a second run finds nothing"


def test_a_fix_on_its_way_is_withdrawn():
    for state, then in (("drafted", "rejected"), ("proving", "rejected"), ("awaiting_approval", "rejected"), ("held", "rejected"), ("approved", "rejected"), ("sending", "sending"), ("handed_off", "handed_off"), ("reverted", "reverted")):
        b = Board()
        _, case, _, _ = asked_by(b, ANN)
        fix = b.fix(case, state=state)
        erasure.erase(b.store, b.cfg, ANN, "admin")
        assert b.get(fix)["state"] == then and b.get(fix)["draft"] == erasure.GONE, state


def test_who_joined_somebody_elses_case_leaves_it_and_the_case_stays():
    b = Board()
    _, case, fix, _ = asked_by(b, BOB, "How many orders were shipped?", "order shipped")
    joined = b.add("turns", question="Orders shipped?", person_hash=ANN, pattern_key="order shipped")
    b.store.update("cases", {"case_id": case["case_id"]}, {"turn_ids": [case["turn_id"], joined["turn_id"]]})
    out = erasure.erase(b.store, b.cfg, ANN, "admin")
    assert (out["turns"], out["cases"]) == (1, 0) and b.get(case, "cases")["turn_ids"] == [case["turn_id"]] and b.get(fix) == fix and b.store.count("precedents") == 1, "the pattern is somebody else's too"
    b.store.update("cases", {"case_id": case["case_id"]}, {"turn_ids": [case["turn_id"]]})


def test_a_case_that_was_opened_again_for_this_person_goes():
    b = Board()
    _, case, _, _ = asked_by(b, BOB, "How many orders were shipped?", "order shipped")
    again = b.add("turns", question="Orders shipped?", person_hash=ANN, pattern_key="order shipped")
    b.store.update("cases", {"case_id": case["case_id"]}, {"turn_ids": [case["turn_id"], again["turn_id"]]})
    b.add("activity_log", action="case.reopened", subject=case["case_id"], actor="sweeper", detail={"turn_id": again["turn_id"]})
    assert erasure.erase(b.store, b.cfg, ANN, "admin")["cases"] == 1 and b.store.count("findings") == 0


def test_a_person_is_found_after_their_question_was_deleted():
    b = Board()
    turn, case, _, _ = asked_by(b, ANN)
    for t in ("turns", "turns_redacted"):
        b.store.delete(t, {"turn_id": turn["turn_id"]})
    b.store.update("cases", {"case_id": case["case_id"]}, {"pattern_key": None})
    out = erasure.erase(b.store, b.cfg, ANN, "admin")
    assert (out["turns"], out["cases"]) == (1, 1) and where_it_says(b, "alpine") == {} and b.store.count("staff_notes", {"author": ANN}) == 0


def test_cases_nobody_can_place_are_counted():
    b = Board()
    for tid, key in (("gone", "k"), ("sentinel_1", "k"), ("planted_1", "k"), ("gone2", None)):
        b.add("cases", turn_id=tid, turn_ids=[tid], pattern_key=key, state="learn")
    assert erasure.erase(b.store, b.cfg, ANN, "admin")["cases_nobody_can_place"] == 1


def test_an_erasure_that_stopped_half_way_is_finished():
    b = Board()
    turn, case, _, _ = asked_by(b, ANN)
    delete = b.store.delete
    b.store.delete = lambda table, where: (_ for _ in ()).throw(RuntimeError("stopped")) if table == "precedents" else delete(table, where)
    with pytest.raises(RuntimeError):
        erasure.erase(b.store, b.cfg, ANN, "admin")
    assert setting(b.store, "privacy.erasing")[ANN] == {"turns": [turn["turn_id"]], "keys": ["alpine net region revenue"]}
    b.store.delete = delete
    for t in ("turns", "turns_redacted"):
        b.store.delete(t, {"turn_id": turn["turn_id"]})
    erasure.erase(b.store, b.cfg, ANN, "admin")
    assert where_it_says(b, "alpine") == {} and setting(b.store, "privacy.erasing") == {}


def test_the_words_grouping_counts_lose_one_question():
    b = Board()
    asked_by(b, ANN)
    set_setting(b.store, "cluster.words", {"alpine": [1, "t"], "revenue": [3, "t"], "order": [1, "t"], "_n": 7, "_x": [0], "odd": 4}, "x")
    set_setting(b.store, "memory.patterns", [{"id": 1, "signatures": ["alpine net region revenue", "order shipped"]}, {"id": 2}], "x")
    erasure.erase(b.store, b.cfg, ANN, "admin")
    assert setting(b.store, "cluster.words") == {"revenue": [2, "t"], "order": [1, "t"], "_n": 7, "_x": [0], "odd": 4}
    assert setting(b.store, "memory.patterns") == [{"id": 1, "signatures": ["order shipped"]}, {"id": 2, "signatures": []}]


@pytest.mark.parametrize("who", [None, 5, "", "ann", "ann@example.com"])
def test_a_person_is_named_by_their_hash(who):
    with pytest.raises(ValueError, match="p_"):
        erasure.erase(Board().store, None, who, "admin")


# ---- the hold --------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("value, ann, bob, some", [
    (None, None, None, None), ({}, None, None, None), ({"all": False, "people": {}}, None, None, None), ({"all": {"by": "x"}}, "every", "every", "every"), ({"all": None}, "every", "every", "every"), ("x", "every", "every", "every"), (True, "every", "every", "every"), ([], "every", "every", "every"),
    ({"people": {ANN: {}}}, "this person's", None, "some records"), ({"people": "x"}, "every", "every", "every"), ({"people": None}, None, None, None)])
def test_what_a_hold_covers(value, ann, bob, some):
    b = Board()
    if value is not None:
        b.add("settings", key=erasure.HOLD, value=value)
    for got, want in ((erasure.held(b.store, ANN), ann), (erasure.held(b.store, BOB), bob), (erasure.held(b.store), some)):
        assert got is None if want is None else want in got
    kept = erasure.on_hold(b.store)
    assert kept == (None if some is None else {"all": True, "turns": [], "cases": []} if some == "every" else {"all": False, "turns": [], "cases": []})


def test_a_hold_is_placed_and_lifted_by_name():
    b = Board()
    put = lambda on, who=None, why="the court asked for it": erasure.hold(b.store, b.cfg, "gov", on, why, who)  # noqa: E731
    put(True, ANN), put(True, BOB)
    assert erasure.held(b.store, ANN) and erasure.held(b.store, BOB) and erasure.held(b.store, "p_x") is None
    left = put(False, ANN)
    assert set(left["people"]) == {BOB} and left["people"][BOB]["by"] == "gov" and b.store.get("staff_notes", left["people"][BOB]["reason"])["text"] == "the court asked for it" and erasure.held(b.store, ANN) is None
    assert put(True)["all"]["at"] == util.iso() and erasure.held(b.store, ANN) and put(False)["all"] is False and erasure.held(b.store, ANN) is None and erasure.held(b.store, BOB)
    assert [(a["action"], a["detail"]["covers"]) for a in b.store.select("activity_log", {"action": ("in", ["privacy.hold_on", "privacy.hold_off"])}, order="activity_id asc")].count(("privacy.hold_on", "one person")) == 2 and b.log("privacy.hold_off")
    for on, why in (("yes", "the court asked for it"), (1, "the court asked for it"), (True, "short")):
        with pytest.raises(ValueError):
            put(on, None, why)


def test_what_a_hold_keeps_from_the_nightly_clean_up():
    b = Board()
    turn, case, _, _ = asked_by(b, ANN)
    asked_by(b, BOB, "How many orders?", "order")
    old = b.add("turns_redacted", person_hash=ANN)
    joined = b.add("cases", turn_id="x", turn_ids=["x", old["turn_id"]])
    erasure.hold(b.store, b.cfg, "gov", True, "the court asked for it", ANN)
    assert erasure.on_hold(b.store) == {"all": False, "turns": sorted([turn["turn_id"], old["turn_id"], "x"]), "cases": sorted([case["case_id"], joined["case_id"]])}
    b.store.delete("turns", {"person_hash": ANN})
    b.store.delete("turns_redacted", {"person_hash": ANN})
    assert erasure.on_hold(b.store) == {"all": False, "turns": [turn["turn_id"]], "cases": [case["case_id"]]}, "what the case remembers of who asked leads to it"
    with pytest.raises(erasure.Held, match="lift it"):
        erasure.erase(b.store, b.cfg, ANN, "admin")
    assert erasure.erase(b.store, b.cfg, BOB, "admin")["cases"] == 1


def test_a_hold_on_one_person_keeps_the_case_another_one_opened():
    """An erasure that two admins approved used to empty the case that the held person had joined."""
    b = Board()
    turn, case, fix, note = asked_by(b, ANN)
    alone, gone, _, _ = asked_by(b, ANN, "How many orders were shipped?", "order shipped")
    theirs = b.add("turns_redacted", person_hash=BOB, question="Alpine revenue?", pattern_key="alpine revenue")
    b.store.update("cases", {"case_id": case["case_id"]}, {"turn_ids": [turn["turn_id"], theirs["turn_id"]]})
    erasure.hold(b.store, b.cfg, "gov", True, "the court asked for it", BOB)
    about = ("findings", "deliberations", "messages", "beliefs", "spans", "reruns", "verdicts", "fixes", "recalls", "eval_set", "cases")
    rows = lambda: {**{t: b.store.select(t, {"case_id": case["case_id"]}) for t in about}, **{t: b.store.select(t, {"turn_id": turn["turn_id"]}) for t in ("turns", "turns_redacted", "signals")},  # noqa: E731
                    **{t: b.store.select(t, {"pattern_key": turn["pattern_key"]}) for t in ("benchmark", "precedents")}, "note": b.store.get("staff_notes", note)}
    before = rows()
    assert erasure.approved(b.store, b.cfg, ANN, "admin") == {"state": "waits", "questions": 1, "cases": 1, "waiting_for_a_hold": [case["case_id"]]}
    assert rows() == before and all(before.values()), "what the hold covers is untouched"
    assert not where_it_says(b, "shipped") and b.store.count("findings", {"case_id": gone["case_id"]}) == 0, "the rest is gone"
    assert setting(b.store, "privacy.to_erase") == [ANN] and erasure.run(b.store, b.cfg) == {"erased": 0, "waiting_for_a_hold": 1} and rows() == before
    erasure.hold(b.store, b.cfg, "gov", False, "the court has closed it", BOB)
    assert erasure.run(b.store, b.cfg) == {"erased": 1, "waiting_for_a_hold": 0} and setting(b.store, "privacy.to_erase") == []
    assert set(where_it_says(b, f'"{turn["turn_id"]}"')) == {"activity_log", "cases"} and b.store.get("turns_redacted", theirs["turn_id"]) and b.store.count("findings") == 0


def test_a_test_arbiter_planted_is_nobody_else_who_asked():
    """The benchmark kept the person's raw question because Arbiter's own planted case had the same key."""
    b = Board()
    asked_by(b, ANN)
    key = "alpine net region revenue"
    for turn in ("planted_1", "sentinel_1"):
        b.add("turns", turn_id=turn, question="What was net revenue in the alpine region?", pattern_key=key, person_hash=None)
        own = b.add("cases", case_id=f"case_{turn}", turn_id=turn, turn_ids=[turn], pattern_key=key, search="net revenue in the alpine region", state="learn", planted=turn == "planted_1")
        b.add("reruns", case_id=own["case_id"], question="alpine")
    out = erasure.erase(b.store, b.cfg, ANN, "admin")
    assert out["cases"] == 1 and where_it_says(b, "alpine") == {}


def test_how_much_is_on_record_for_somebody():
    b = Board()
    turn, case, _, _ = asked_by(b, ANN)
    b.add("turns_redacted", person_hash=ANN)
    privacy.remember_asker(b.store, case["case_id"], turn["turn_id"])
    assert erasure.known(b.store, ANN) == {"questions": 2, "cases": 1} and erasure.known(b.store, "p_nobody") == {"questions": 0, "cases": 0}
    b.store.delete("turns_redacted", {"person_hash": ANN})
    assert erasure.known(b.store, ANN) == {"questions": 1, "cases": 1}, "the case remembers"


def test_an_approved_erasure_waits_for_a_hold():
    b = Board()
    asked_by(b, ANN)
    asked_by(b, BOB, "How many orders?", "order")
    erasure.hold(b.store, b.cfg, "gov", True, "the court asked for it", ANN)
    with pytest.raises(erasure.Held):
        erasure.approved(b.store, b.cfg, ANN, "admin")
    set_setting(b.store, "privacy.to_erase", [ANN, BOB], "admin")
    assert erasure.run(b.store, b.cfg) == {"erased": 1, "waiting_for_a_hold": 1} and setting(b.store, "privacy.to_erase") == [ANN] and b.store.count("turns") == 1
    erasure.hold(b.store, b.cfg, "gov", False, "the court has closed it", ANN)
    erasure.approved(b.store, b.cfg, ANN, "admin")
    assert setting(b.store, "privacy.to_erase") == [] and b.store.count("turns") == 0


# ---- old notes -------------------------------------------------------------------------------------------------
def test_old_notes_lose_their_words_and_what_still_stands_keeps_them():
    b = Board()
    case, open_ = b.case("learn"), b.case("review")
    fix, closed = b.fix(case), b.case("close")
    say = lambda subject: str(privacy.staff_text(b.store, subject, WHO, "the reason in words"))  # noqa: E731
    gone = [say(case["case_id"]), say(fix["fix_id"]), say(closed["case_id"]), say("stop_switch")]
    kept = [say(open_["case_id"]), say(case["case_id"]), say(case["case_id"]), privacy.ASKER + "x"]
    b.add("staff_notes", note_id=kept[3], subject=case["case_id"], author=ANN, text="t", erased=False)
    for note, state in ((kept[1], "active"), (kept[2], "proposed"), (gone[0], "superseded")):
        b.add("precedents", decision=note, state=state)
    text = lambda n: b.store.get("staff_notes", n)["text"]  # noqa: E731
    days = float(b.cfg.get("privacy.staff_notes_days", 365))
    assert erasure.expire_notes(b.later(days=days).store, b.cfg, None) == 0, "not before its time"
    young = say(case["case_id"])
    b.later(seconds=1)
    assert erasure.expire_notes(b.store, b.cfg, {"cases": [case["case_id"]]}) == 2 and text(gone[0]) and not text(gone[2]) and not text(gone[3]), "what a hold names stays"
    assert erasure.expire_notes(b.store, b.cfg, None) == 2 and not any(map(text, gone)) and all(map(text, [*kept, young])) and erasure.expire_notes(b.store, b.cfg, None) == 0
    row = b.store.get("staff_notes", gone[0])
    assert row["erased"] and row["digest"] is None


def test_a_note_about_the_hold_stays_while_there_is_one():
    b = Board()
    erasure.hold(b.store, b.cfg, "gov", True, "the court asked for it", ANN)
    assert erasure.expire_notes(b.later(days=4000).store, b.cfg, None) == 0
    b.store.delete("settings", {"key": erasure.HOLD})
    assert erasure.expire_notes(b.store, b.cfg, None) == 1


def test_the_reasons_of_a_hold_that_was_lifted_go_when_their_time_has_come():
    b = Board()
    erasure.hold(b.store, b.cfg, "gov@example.invalid", True, WHY), erasure.hold(b.store, b.cfg, "gov@example.invalid", False, WHY), b.later(days=3000)
    assert erasure.held(b.store) is None and erasure.expire_notes(b.store, b.cfg, None) == 2
