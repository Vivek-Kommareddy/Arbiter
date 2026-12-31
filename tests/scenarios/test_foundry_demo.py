"""The older demo company beside the foundry: its answer key names every cause, its people keep their duties apart, and the
load test does not pass while a wrong verdict leaves unseen. Invented data only."""
import pytest
import yaml

from fixtures import generate, history
from fixtures.foundry import run
from jobs import loadtest

BOTH = ["ai_wrong/wrong_agent", "data_wrong"]


def test_paid_claims_for_one_plan_carry_both_causes_in_the_answer_key():
    key = generate.build()["expected"]
    of = lambda label: [e["causes"] for e in key.values() if e["scenario"] == label]  # noqa: E731
    assert of("D4") == [BOTH, BOTH]                                    # answered by the wrong agent, over a table nine days late
    assert of("S1") == of("S2") == [["data_wrong"]] * 2 and of("D1")[0] == ["ai_wrong/wrong_source"]
    assert of("B1") == [[], []] == of("U1") + of("N1")
    for e in key.values():                                             # the leading cause is still the one the older tests read
        lead = f"{e['verdict']}/{e['sub_cause']}" if e["sub_cause"] else e["verdict"]
        assert e["causes"][:1] == ([lead] if e["verdict"] in ("ai_wrong", "data_wrong") else [])


@pytest.mark.parametrize("said, state, bad", [
    (dict(verdict="ai_wrong", sub_cause="wrong_agent", contributing=[], skipped_review=True), "prove", True),
    (dict(verdict="ai_wrong", sub_cause="wrong_agent", contributing=[{"cause": "data_wrong", "asset": "t"}], skipped_review=True), "prove", False),
    (dict(verdict="data_wrong", sub_cause=None, contributing=[{"cause": "wrong_agent"}], skipped_review=True), "prove", False),
    (dict(verdict="ai_wrong", sub_cause="wrong_agent", contributing=[{"cause": "data_wrong"}, {"cause": "wrong_source"}], skipped_review=True), "prove", True),
    (dict(verdict="ai_wrong", sub_cause="wrong_source", contributing=[], skipped_review=True), "review", False),
    (dict(verdict="ai_wrong", sub_cause="wrong_source", contributing=[], skipped_review=False), "learn", False)])
def test_what_the_load_test_counts_as_an_escape(said, state, bad):
    assert loadtest.escaped({"verdict": "ai_wrong", "sub_cause": "wrong_agent", "causes": BOTH}, said, state) is bad


def test_a_right_answer_called_wrong_is_an_escape_too():
    said = dict(verdict="ai_wrong", sub_cause="wrong_source", contributing=[], skipped_review=True)
    assert loadtest.escaped({"verdict": "unresolved", "sub_cause": None, "causes": []}, said, "prove")
    assert loadtest.escaped({"verdict": "org_disagrees", "sub_cause": None, "causes": []}, {**said, "verdict": "belief_wrong", "sub_cause": None}, "close")


def test_the_load_test_passes_only_without_escapes(tmp_path, not_met):
    known = yaml.safe_load(run.KNOWN.read_text())
    r, listed = loadtest.run(**run.LOAD, db=str(tmp_path / "load.db")), (known["load_test"] or {}).get("escapes", 0)
    assert r["kept_up"] and r["verdicts_checked"] >= 20 and r["passed"] == (r["escapes"] == 0)
    assert r["escapes"] <= listed + 1 if listed else not r["escapes"], "more escapes than when it was measured"
    assert not listed or r["escapes"], "the load test looks fixed: measure again (python -m fixtures.foundry.run --write-known)"
    if listed:
        line = f"criterion 1       load test {known['load_test']['rate']:.1%} on {known['measured']} ({listed} of {known['load_test']['of']}); this run {r['escapes']} of {r['verdicts_checked']}"
        not_met(line)
        pytest.xfail("not met: " + line)


def test_in_the_played_history_nobody_checks_their_own_work(store, cfg):
    history.play(store, cfg, days=16, seed_value=5)
    log = store.select("activity_log", order="time asc")
    who = lambda action: [a["actor"] for a in log if a["action"] == action]  # noqa: E731
    pressed, released = who("stop_switch.on"), who("stop_switch.off")
    assert pressed and len(pressed) == len(released) and all(a != b for a, b in zip(pressed, released))
    first, outbound = who("features.changed")[0], next(a["actor"] for a in log if a["action"] == "features.changed" and a["detail"].get("outbound"))
    assert first != outbound
    yes = {}
    for a in store.select("approvals"):
        yes.setdefault(a["fix_id"], set()).add(a["approver"])
    undone = [a for a in log if a["action"] == "fix.rolled_back"]
    assert undone and all(a["actor"] not in yes[a["subject"]] for a in undone)
    for v in store.select("verdicts"):
        if v["reviewer"]:
            fixes = [f["fix_id"] for f in store.select("fixes", {"case_id": v["case_id"]})]
            assert not any(v["reviewer"] in yes.get(f, ()) for f in fixes)
