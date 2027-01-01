"""Stage 4 exit test: one recall is traced end to end in a rehearsal."""
import pytest

from agents.sentinel import agent as sentinel
from core import approvals, ledger, living, pipeline, recalls


def test_exit_one_recall_traced_end_to_end(make_world):
    w = make_world(reruns=True, outbound=True, investigate=True)
    store = w.store
    case = w.case_for("D1")                       # net revenue last quarter, answered from an uncertified table
    # 1. The case closes with the verdict that the AI was wrong.
    closed = w.approve_all(case["case_id"])
    assert closed["state"] == "learn" and closed["cause"] == "ai_wrong"
    # 2-4. The failure region is searched for answers nobody rated down; each is rechecked.
    found = store.select("recalls", {"case_id": case["case_id"]})
    assert found
    for r in found:
        assert r["turn_id"] not in closed["turn_ids"]
        assert store.get("signals", r["turn_id"])["thumb"] != "down"
        assert r["wrong_value"] != r["corrected_value"] and r["corrected_value"]
    used = [r for r in found if r["impact_tier"] >= 2]
    quiet = [r for r in found if r["impact_tier"] < 2]
    assert used and all(r["state"] == "awaiting_signoff" for r in used)
    assert all(r["state"] == "corrected" for r in quiet)          # tier 0 or 1: corrected without a notice
    # 5. An owner signs off, and the affected person gets a notice naming the answer and the corrected figure.
    recall = used[0]
    notice = next(f for f in store.select("fixes", {"case_id": case["case_id"], "type": "recall_notice"}) if f["undo"]["recall_id"] == recall["recall_id"])
    assert notice["state"] == "awaiting_approval" and notice["mode"] == "manual"
    assert "Corrected figure" in notice["draft"] and "@" not in notice["draft"]
    approvals.decide(store, w.base, w.platform, notice["fix_id"], "owner@example.invalid", "approved", "Confirmed with finance: the certified figure stands.")
    recall = store.get("recalls", recall["recall_id"])
    assert recall["state"] == "notified" and recall["signed_off_by"] == "owner@example.invalid" and recall["notified_at"]
    # The register keeps the acknowledgement. Only the addressed person can acknowledge.
    with pytest.raises(ValueError):
        recalls.acknowledge(store, recall["recall_id"], "p_someone_else")
    done = recalls.acknowledge(store, recall["recall_id"], recall["person_hash"])
    assert done["state"] == "acknowledged" and done["acknowledged_at"]
    subjects = {case["case_id"], recall["recall_id"]} | {f["fix_id"] for f in store.select("fixes", {"case_id": case["case_id"]})}
    trail = [a["action"] for a in store.select("activity_log", order="time asc") if a["subject"] in subjects]
    for step in ("case.opened", "verdict.issued", "fix.proved", "fix.approved", "fix.handed_off", "recall.sweep", "recall.acknowledged"):
        assert step in trail, step


def test_recall_for_wrong_data_covers_answers_built_on_the_stale_table(make_world):
    w = make_world(reruns=True, outbound=True, investigate=True)
    case = w.case_for("S1")
    pipeline.review(w.store, w.base, w.platform, case["case_id"], "rev@example.invalid", "confirmed", "The table had stopped loading.")
    case = w.approve_all(case["case_id"])
    assert case["cause"] == "data_wrong" and case["state"] == "learn"
    found = w.store.select("recalls", {"case_id": case["case_id"]})
    assert found
    for r in found:
        assert "main.claims.claims_daily" in w.store.get("turns", r["turn_id"])["cited_assets"]


def test_recall_notices_stay_manual_unless_unlocked(make_world):
    w = make_world()
    with pytest.raises(approvals.ApprovalError):
        approvals.set_mode(w.store, w.base, "recall_notice", "admin@example.invalid", mode="auto")
    approvals.set_mode(w.store, w.base, "recall_notice", "admin@example.invalid", unlocked=True)
    assert approvals.set_mode(w.store, w.base, "recall_notice", "admin@example.invalid", mode="auto")["mode"] == "auto"


def test_trust_ledger_scores_every_asset_with_a_range(stage3):
    out = ledger.compute(stage3.store, stage3.cfg, stage3.platform)
    rows = {r["asset"]: r for r in stage3.store.select("asset_trust")}
    assert out["assets"] == len(rows) >= 8
    for r in rows.values():
        assert 0 <= r["low"] <= r["trust"] <= r["high"] <= 1 and r["volume"] > 0
    # The uncertified table behind the wrong revenue answers is trusted less than the certified view.
    assert rows["main.finance.bookings_raw"]["trust"] < rows["main.finance.revenue_certified"]["trust"]
    assert not stage3.store.select("activity_log", {"action": "fix.handed_off"})       # the ledger proposes and never writes


def test_demand_map_hides_small_groups(stage3):
    floor = stage3.cfg.get("privacy.min_group_size")
    rows = ledger.demand_map(stage3.store, stage3.cfg)
    assert rows and all(r["people"] >= floor for r in rows)
    assert all(set(r) >= {"domain", "demand", "trust", "low", "high", "unanswered"} for r in rows)


def test_sentinel_reruns_the_benchmark_when_something_changes(make_world):
    w = make_world(reruns=True, investigate=True)
    out = sentinel.run(w.store, w.base, w.platform)
    assert out["changes"] == 3 and out["pending"] > 0          # written down here, run by the queue's workers
    pipeline.run(w.store, w.base, w.platform)
    assert w.store.count("activity_log", {"action": "sentinel.check"}) == out["pending"]
    assert w.store.select("activity_log", {"action": "sentinel.change"})
    assert sentinel.run(w.store, w.base, w.platform)["changes"] == 0        # watermark: nothing new
    off = make_world(investigate=True)
    assert sentinel.run(off.store, off.base, off.platform)["pending"] > 0   # reruns off: checks are written down and none is made
    pipeline.run(off.store, off.base, off.platform)
    assert off.store.count("activity_log", {"action": "sentinel.check"}) == 0


def test_failure_forecast_and_value_accounting(stage3):
    ledger.compute(stage3.store, stage3.cfg, stage3.platform)
    risks = living.forecast(stage3.store, stage3.cfg, stage3.platform)
    assert risks and risks == sorted(risks, key=lambda r: -r["risk"]) and {r["level"] for r in risks} <= {"low", "medium", "high"}
    v = living.value(stage3.store, stage3.cfg)
    assert v["trusted_answers"] > 0 and v["cost_per_trusted_answer"] is not None
    assert v["settled_without_analyst"] == 0 == stage3.store.count("cases", {"state": ("in", ["close", "learn"]), "planted": False})      # every draft still waits: nothing is settled
