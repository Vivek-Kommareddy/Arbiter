"""Stage 1 exit test: every thumbs-down of the last week appears as a case with its trace."""
from core import util
from core.privacy import redact


def test_exit_every_thumbs_down_of_last_week_is_a_case_with_its_trace(stage1):
    store, data = stage1.store, stage1.data
    week_ago = util.ago(days=7)
    latest = {}
    for a in sorted(data["annotations"], key=lambda a: a["created_at"]):
        latest[a["trace_id"]] = a
    downs = [a["trace_id"] for a in latest.values() if a["value"] == "thumbs_down" and a["created_at"] >= week_ago]
    assert len(downs) >= 20
    covered = {t for c in store.select("cases") for t in c["turn_ids"]}
    assert set(downs) <= covered
    for trace_id in downs:
        turn = store.get("turns", trace_id)
        assert turn and turn["question"] and turn["time"]


def test_one_row_per_change_latest_thumb_wins(stage1):
    changed = [t for t in {a["trace_id"] for a in stage1.data["annotations"]}
               if len([a for a in stage1.data["annotations"] if a["trace_id"] == t]) > 1]
    assert changed
    for t in changed:
        assert stage1.store.get("signals", t)["thumb"] == "down"


def test_intake_is_repeatable_and_sources_are_never_written(make_world):
    from intake import pipeline as intake
    w = make_world()
    before = {name: w.store.count_source(name) for name in ("src_genie_one_traces", "src_genie_one_annotations", "src_audit_logs")}
    cases = w.store.count("cases")
    again = intake.run(w.store, w.base)
    assert again["turns"] == 0 and again["cases_opened"] == 0
    assert w.store.count("cases") == cases
    assert before == {name: w.store.count_source(name) for name in before}


def test_redaction_before_the_analytics_tier(stage1):
    raw = [t for t in stage1.store.select("turns") if "MRN" in t["question"]]
    assert raw
    for t in raw:
        clean = stage1.store.get("turns_redacted", t["turn_id"])["question"]
        assert "4482913" not in clean and "@" not in clean and "[ID]" in clean
    assert redact("Call 415-555-0199 about SSN 123-45-6789, DOB: 1970-02-03") == "Call [PHONE] about SSN [SSN], [DOB]"


def test_people_are_hashed_everywhere(stage1):
    for table in ("turns", "turns_redacted"):
        for t in stage1.store.select(table, limit=200):
            assert "@" not in (t["person_hash"] or "") and (t["person_hash"] or "p_").startswith("p_")
    assert not any("example.invalid" in str(c) for c in stage1.store.select("cases"))


def test_signals_scores_and_silent_failures(stage1):
    store = stage1.store
    tiers = {s["impact_tier"] for s in store.select("signals")}
    assert tiers == {0, 1, 2, 3}
    for s in store.select("scores", limit=300):
        assert 0 <= s["low"] <= s["satisfaction"] <= s["high"] <= 1 and s["basis"]
    silent = store.select("cases", {"trigger": "silent_failure"})
    assert silent and all(store.get("signals", c["turn_id"])["thumb"] is None for c in silent)


def test_intake_waits_until_a_trace_table_is_attached(store, cfg):
    from intake import pipeline as intake
    out = intake.run(store, cfg)
    assert out["turns"] == 0 and "attached" in out["skipped"]
    assert store.select("activity_log", {"action": "intake.skipped"})


def test_logged_from_day_one_and_append_only(stage1):
    import pytest
    from core.store import StoreError
    assert stage1.store.select("activity_log", {"action": "intake.run"})
    with pytest.raises(StoreError):
        stage1.store.update("activity_log", {"actor": "intake"}, {"actor": "someone else"})
    with pytest.raises(StoreError):
        stage1.store.delete("activity_log", {"actor": "intake"})
