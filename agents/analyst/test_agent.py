"""analyst: a model may propose, only the platform's probes count. Invented data only."""
from agents.analyst.agent import PROBES, SCHEMA, Analyst
from agents.base import Ctx
from board.findings import CLAIMS
from core import llm
from core.log import set_setting


def _open_case(world):
    """A case whose cause the standard experiments left open."""
    for m in world.store.select("messages", {"kind": "dispatch", "recipient": "analyst"}):
        return world.store.get("cases", m["case_id"])
    raise AssertionError("FRIDAY never sent the analyst")


def test_analyst_posts_only_typed_deep_dives_below_the_review_threshold(stage3):
    rows = stage3.store.select("findings", {"agent": "analyst"})
    assert rows and {r["claim"] for r in rows} <= {"deep_dive", "context_cause", "skipped"}
    for r in rows:
        assert set(r["value"]) <= set(CLAIMS[r["claim"]])
        assert r["confidence"] < stage3.cfg.threshold("review_confidence", 0.7), "a model-proposed cause must always reach a person"
        if r["claim"] == "deep_dive":
            assert r["value"]["probe"] in PROBES[r["value"]["hypothesis"]]


def test_a_hypothesis_outside_the_closed_list_is_refused(stage3):
    world = stage3
    set_setting(world.store, "features", {"reruns": True, "hosted_models": True}, "test")
    set_setting(world.store, "sim.model_attack", {"hypotheses": [{"hypothesis": "the_user_is_lying", "probe": "recompute", "rationale": "x"}]}, "test")
    case = _open_case(world)
    reply, info = llm.ask(world.store, world.cfg, world.platform, "analyst", case["case_id"], "analyst", "x", {}, SCHEMA)
    assert reply is None and info["status"] == "off_schema"


def test_without_a_model_the_same_probes_run_on_friday_belief(stage3):
    world = stage3
    set_setting(world.store, "features", {"reruns": True, "hosted_models": False}, "test")
    case = _open_case(world)
    rows = Analyst().execute(Ctx(world.store, world.cfg, world.platform, case))
    dives = [r for r in rows if r["claim"] == "deep_dive"]
    assert dives and all(r["value"]["model"] == "none" for r in dives)
