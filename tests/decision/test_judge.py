"""How the model judge earns its place."""
import pytest

from core import judge, util


def _answers(store, passes, fails):
    store.insert("reruns", [{"rerun_id": f"r{i}", "answer": f"It was {i}.", "expected_value": 5.0, "judge": "pass" if i < passes else "fail", "created_at": util.iso()} for i in range(passes + fails)])


@pytest.mark.parametrize("passes,fails,mistakes,earned", [(20, 20, 0, True), (20, 20, 2, True), (20, 20, 5, False), (40, 0, 0, False), (36, 4, 0, False), (9, 9, 0, False), (10, 10, 0, True), (10, 10, 1, False)])
def test_it_needs_enough_answers_of_both_kinds_and_little_room_for_chance(store, cfg, monkeypatch, passes, fails, mistakes, earned):
    _answers(store, passes, fails)
    truth, said = {f"It was {i}.": "pass" if i < passes else "fail" for i in range(passes + fails)}, []

    def ask(store, cfg, platform, case, text, expected, tolerance):
        said.append(text)
        right = truth[text]
        return right if len(said) > mistakes else {"pass": "fail", "fail": "pass"}[right]
    monkeypatch.setattr(judge, "_ask", ask)
    out = judge.calibrate(store, cfg, None)
    assert out["n"] == passes + fails and out["kinds"] == {"pass": passes, "fail": fails} and out["earned"] is earned is judge.earned(store)


def test_a_judge_that_always_says_yes_never_earns_it(store, cfg, monkeypatch):
    _answers(store, 200, 30)
    monkeypatch.setattr(judge, "_ask", lambda *a: "pass")
    out = judge.calibrate(store, cfg, None)
    assert not out["earned"] and out["kinds"]["fail"] == 20


def test_a_record_kept_by_older_code_has_to_be_earned_again(store):
    store.update_setting("judge.calibration", lambda _: {"n": 40, "agreement": 1.0}, "older code")
    assert not judge.earned(store)
