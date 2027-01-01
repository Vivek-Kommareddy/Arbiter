"""How long things are kept: what staff typed, what a legal hold covers, and what a case says its metric is."""
from datetime import timedelta

import pytest

from core import answer, erasure, health, pipeline, privacy, util
from core.config import effective
from core.log import setting
from intake import pipeline as intake

GOV = "governance@example.invalid"


@pytest.fixture()
def aged(store):
    """Two people, one closed case each, everything a year and a half old; one open case; notes about each."""
    long = util.ago(days=500)
    for who, state in (("a", "learn"), ("b", "learn"), ("c", "act")):
        store.insert("turns", {"turn_id": f"t_{who}", "time": long, "person_hash": f"p_{who}", "question": "q", "pattern_key": who})
        store.insert("turns_redacted", {"turn_id": f"t_{who}", "time": long, "person_hash": f"p_{who}", "question": "q", "pattern_key": who})
        store.insert("cases", {"case_id": f"c_{who}", "turn_id": f"t_{who}", "turn_ids": [f"t_{who}"], "pattern_key": who, "state": state, "opened_at": long, "search": "q", "planted": False})
        store.insert("findings", {"finding_id": f"f_{who}", "case_id": f"c_{who}", "agent": "verifier", "claim": "skipped", "value": {}, "confidence": 1.0, "created_at": long})
        store.insert("fixes", {"fix_id": f"x_{who}", "case_id": f"c_{who}", "type": "follow_up", "state": "handed_off", "created_at": long})
        privacy.remember_asker(store, f"c_{who}", f"t_{who}")
        for subject in (f"c_{who}", f"x_{who}"):
            privacy.staff_text(store, subject, GOV, f"The reason about {subject}")
    privacy.staff_text(store, "approval.types.reply", GOV, "The reason for a setting")
    store.update("staff_notes", {}, {"created_at": long})
    privacy.staff_text(store, "c_a", GOV, "A reason given last week")
    return store


def words(store):
    return {n["text"] for n in store.select("staff_notes") if n["text"] and not n["note_id"].startswith(privacy.ASKER)}


def test_what_staff_typed_goes_a_year_after_it_was_typed_and_never_from_an_open_case(aged, cfg):
    assert intake.retention(aged, cfg)["staff_notes"] == 5
    assert words(aged) == {"The reason about c_c", "The reason about x_c", "A reason given last week"}
    assert aged.count("staff_notes", {"note_id": ("like", privacy.ASKER + "%")}) == 3, "whoever asked can still be found"
    gone = aged.select("staff_notes", {"erased": True})
    assert len(gone) == 5 and privacy.note_texts(aged, [gone[0]["note_id"]])[gone[0]["note_id"]] == privacy.ERASED, "the log still names a note that is there"
    assert intake.retention(aged, cfg)["staff_notes"] == 0


def test_notes_are_never_kept_for_less_time_than_the_questions(aged, cfg):
    aged.update("staff_notes", {"subject": "c_a"}, {"created_at": util.ago(days=60)})
    erasure.expire_notes(aged, cfg.with_overrides({"privacy": {"staff_notes_days": 1}}), None)
    assert "The reason about c_a" in words(aged) and "The reason about c_b" not in words(aged)


def test_a_hold_for_everyone_stops_retention(aged, cfg):
    erasure.hold(aged, cfg, GOV, True, "A regulator has asked for the records")
    before = {t: aged.select(t) for t in ("turns", "turns_redacted", "findings", "staff_notes", "cases")}
    intake.retention(aged, cfg)
    assert {t: aged.select(t) for t in before} == before
    erasure.hold(aged, cfg, GOV, False, "The regulator has closed the matter")
    assert intake.retention(aged, cfg)["turns"] == 3 and not aged.count("turns")


def test_a_hold_that_cannot_be_read_stops_retention_too(aged, cfg):
    for damaged in ("yes", {"all": "false"}, {"all": False, "people": ["p_a"]}):
        aged.upsert("settings", {"key": erasure.HOLD, "value": damaged, "updated_by": "x", "updated_at": util.iso(), "version": 1})
        intake.retention(aged, cfg)
        assert aged.count("turns") == 3, damaged


def test_a_hold_for_one_person_keeps_theirs_and_no_one_elses(aged, cfg):
    erasure.hold(aged, cfg, GOV, True, "A regulator has asked for the records", "p_a")
    for _ in range(2):          # the second night must still find them
        intake.retention(aged, cfg)
        for table in ("turns", "turns_redacted"):
            assert [t["turn_id"] for t in aged.select(table)] == ["t_a"]
        assert [f["case_id"] for f in aged.select("findings")] == ["c_a"]
        assert aged.get("cases", "c_a")["search"] == "q" and aged.get("cases", "c_b")["search"] is None
        assert {"The reason about c_a", "The reason about x_a"} <= words(aged) and "The reason about c_b" not in words(aged)
    assert any((setting(aged, erasure.HOLD)["people"] or {}).values())


def test_why_a_hold_was_placed_is_kept_while_it_stands(aged, cfg):
    erasure.hold(aged, cfg, GOV, True, "A regulator has asked for the records", "p_a")
    aged.update("staff_notes", {"subject": erasure.HOLD}, {"created_at": util.ago(days=500)})
    intake.retention(aged, cfg)
    assert "A regulator has asked for the records" in words(aged)


def test_a_case_says_which_metric_it_is_about(make_world):
    """A ruling about a metric finds its cases by this column, and nothing wrote it."""
    w = make_world(investigate=False)
    case = w.store.select("cases", {"planted": False, "state": "open"}, limit=1)[0]
    pipeline._enrich(w.store, w.cfg, w.platform, case)
    from core.platform import asked
    want = w.platform.describe(asked(w.store, w.platform, w.store.get("turns", case["turn_id"])).question).metric
    assert want and w.store.get("cases", case["case_id"])["metric"] == want


@pytest.mark.parametrize("said", ["$7.989B", "The total was $7.989B.", "7.989 B", "€7.989bn", "7.989 billion", "It was 7.989B USD.", "$7,989M", "Net shipment value last month was $7.989B."])
def test_a_billion_written_as_a_letter_is_a_billion(said):
    assert util.extract_number(said) == answer.read(said).value == pytest.approx(7.989e9)


def test_a_ruling_that_still_binds_keeps_its_words(aged, cfg):
    """What governance decided is stored as a note about a case, and later cases are settled by it."""
    long = util.ago(days=500)
    for state in ("active", "retired"):
        note = privacy.staff_text(aged, "c_b", GOV, f"Net revenue is after refunds ({state})")
        aged.update("staff_notes", {"note_id": note}, {"created_at": long})
        aged.insert("precedents", {"precedent_id": state, "decision": note, "state": state, "binding": True, "cases": ["c_b"]})
    intake.retention(aged, cfg)
    assert {w for w in words(aged) if w.startswith("Net revenue")} == {"Net revenue is after refunds (active)"}


def test_a_watch_nobody_read_is_reported(store, cfg):
    store.insert("fixes", [{"fix_id": f"f{i}", "case_id": f"c{i}", "type": "reply", "state": state, "created_at": util.ago(days=30), "watch_until": until}
                           for i, (state, until) in enumerate((("watching", util.ago(hours=50)), ("watching", util.ago(hours=2)), ("watching", util.iso(util.now() + timedelta(days=1))), ("confirmed", util.ago(days=9))))])
    snap = health.snapshot(store, effective(cfg, store))
    assert snap["watches"] == {"ended_not_read": 2, "longest_hours": 50.0, "fixes": ["f0", "f1"]}
    assert [t["ok"] for t in snap["targets"] if t["name"].startswith("Longest a fix has waited")] == [False]
