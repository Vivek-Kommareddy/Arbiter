"""Stage 3 exit test: one real fix shows a measured improvement and no regression."""
from core import approvals, controls, fixes as fixlib, pipeline, review
from agents.base import Ctx


def test_sub_causes_match_once_experiments_can_run(stage3):
    rows = stage3.labelled()
    assert len(rows) >= 20
    wrong = [(e, v["verdict"], v["sub_cause"]) for _, e, v in rows if (v["verdict"], v["sub_cause"]) != (e["verdict"], e["sub_cause"])]
    assert not wrong, wrong


def test_exit_one_fix_shows_measured_improvement_and_no_regression(stage3):
    case = stage3.case_for("D1")
    fix = next(f for f in stage3.store.select("fixes", {"case_id": case["case_id"]}) if f["type"] == "ontology_page")
    proof = fix["proof"]
    assert proof["status"] == "passed"
    assert proof["failing"]["after_pass"] > proof["failing"]["before_pass"]
    assert proof["benchmark"]["total"] > 0 and proof["benchmark"]["regressions"] == 0
    assert stage3.store.count("reruns", {"fix_id": fix["fix_id"], "phase": "before"}) and stage3.store.count("reruns", {"fix_id": fix["fix_id"], "phase": "after"})


def test_a_fix_for_the_wrong_cause_fails_its_proof(make_world):
    w = make_world(reruns=True, investigate=True)
    case = w.case_for("D1")
    fix = next(f for f in w.store.select("fixes", {"case_id": case["case_id"]}) if f["type"] == "ontology_page")
    w.store.update("fixes", {"fix_id": fix["fix_id"]}, {"proof": None})
    proof = fixlib.prove(Ctx(w.store, w.cfg, w.platform, case), fix, {"sub_cause": "wrong_time_window"})
    assert proof["status"] == "failed" and not proof["improved"]


def test_the_hunter_maps_a_region_with_three_runs_per_variant(stage3):
    case = stage3.case_for("D1")
    region = next(f["value"] for f in stage3.store.select("findings", {"case_id": case["case_id"], "claim": "failure_region"}))
    assert region["tested"] >= 8 and 0 < region["failed"] < region["tested"]      # a boundary was found
    assert case["pattern_key"] in region["failing_keys"] and region["passing_keys"]
    assert "main.finance.bookings_raw" in region["assets"]
    hunts = stage3.store.select("reruns", {"case_id": case["case_id"], "purpose": "hunt"})
    assert len(hunts) == region["tested"] * 3


def test_related_questions_are_asked_only_after_the_verdict_and_only_for_a_settled_fault(make_world):
    """A case that waits for a person has no map yet. The moment the person agrees, it gets one, and the order of work follows it."""
    w = make_world(reruns=True, investigate=True)
    hunts = lambda c: w.store.count("reruns", {"case_id": c["case_id"], "purpose": "hunt"})       # noqa: E731
    waiting = [c for c, _, v in w.labelled() if c["state"] == "review"]
    assert waiting and not any(hunts(c) for c in waiting) and any(hunts(c) for c, _, v in w.labelled() if c["state"] == "prove")
    case = next(c for c, e, v in w.labelled() if c["state"] == "review" and (v["verdict"], v["sub_cause"]) == ("ai_wrong", "missing_knowledge") == (e["verdict"], e["sub_cause"]))
    review.review(w.store, w.cfg, w.platform, case["case_id"], "reviewer@example.invalid", "confirmed", "The page is missing, as the evidence says.")
    pipeline.carry_on(w.store, w.base, w.platform, case["case_id"])
    now, region = w.store.get("cases", case["case_id"]), next(f["value"] for f in w.store.select("findings", {"case_id": case["case_id"], "claim": "failure_region"}))
    assert hunts(case) == 3 * region["tested"] and now["reach"] == region["failed"] > 0 and now["priority"] > case["priority"]
    order = [m["seq"] for m in w.store.select("messages", {"case_id": case["case_id"]}, order="seq asc")]
    assert order == list(range(len(order))), "the map goes on where the thread of the investigation ended"
    assert sum(f["cost"] for f in w.store.select("findings", {"case_id": case["case_id"], "agent": "hunter"})) <= w.cfg.get("budget.reach_cost_cap")


def test_the_diagnoser_proves_the_cause_by_removing_access(stage3):
    case = stage3.case_for("D4")
    cause = next(f["value"] for f in stage3.store.select("findings", {"case_id": case["case_id"], "claim": "context_cause"}))
    assert cause == {"sub_cause": "wrong_agent", "asset": "agent:finance_genie", "experiment": "access_removed", "basis": "experiment", "derived_from": "none"}


def test_service_identity_difference_is_recorded(stage3):
    assert stage3.store.select("findings", {"claim": "identity_differs"})


def test_spend_cap_stops_reruns(make_world):
    w = make_world(reruns=True)
    from core.log import set_setting
    set_setting(w.store, "budget", {"rerun_spend_cap_per_day": 1.0}, "test")
    w.investigate()
    assert controls.spent_today(w.store) < 4.0
    assert controls.reruns_allowed(w.store, w.cfg) == "budget"
    assert [f for f in w.store.select("findings", {"claim": "skipped"}) if f["value"]["reason"] == "budget"]


def test_living_benchmark_comes_from_thumbs_up_and_corrections(make_world):
    w = make_world(reruns=True, outbound=True, investigate=True)
    assert w.store.count("benchmark", {"source": "thumbs_up"}) >= 20
    case = w.approve_all(w.case_for("D1")["case_id"])
    assert case["state"] == "learn"
    assert w.store.select("benchmark", {"source": "correction", "pattern_key": case["pattern_key"]})


def test_drafts_never_ship_without_approval(stage3):
    assert not [f for f in stage3.store.select("fixes") if f["state"] in approvals.DONE]
