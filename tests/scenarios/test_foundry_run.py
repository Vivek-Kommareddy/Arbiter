"""The runner: the same answer however many processes, exact bounds, the shrinker, and families kept elsewhere."""
import json
import textwrap

import pytest

from fixtures.foundry import bounds, families, harness, run, shrink
from fixtures.foundry.spec import Scenario, plant


def test_two_hundred_scenarios_end_the_same_on_one_and_on_four_processes():
    names = list(families.FAMILIES)
    one, _ = run.measure(names, 7, 1, seed=3, modes=[(False, "current")])
    four, _ = run.measure(names, 7, 4, seed=3, modes=[(False, "current")])
    strip = lambda rows: [{k: v for k, v in r.items() if k != "ms"} for r in rows]  # noqa: E731
    assert len(one) >= 200 and strip(one) == strip(four)


@pytest.mark.parametrize("k, n, expected", [(0, 600, 0.00498), (0, 300, 0.00994), (0, 3000, 0.000998), (1, 600, 0.00788), (5, 100, 0.1023), (10, 10, 1.0)])
def test_the_bounds_against_published_values(k, n, expected):
    assert bounds.upper(k, n) == pytest.approx(expected, rel=0.01)
    assert bounds.lower(n - k, n) == pytest.approx(1 - expected, rel=0.01)


def test_every_scenario_of_a_run_is_a_new_signature_and_holds_what_it_says():
    cases = run.draw_all(list(families.FAMILIES), 12, 9, None)
    assert len({Scenario.from_json(t).signature() for _, t in cases}) == len(cases) == 12 * len(families.FAMILIES)
    assert [t for _, t in cases] == [t for _, t in run.draw_all(list(families.FAMILIES), 12, 9, None)]


def test_a_failing_scenario_is_made_small_and_still_fails_the_same_way(monkeypatch):
    """Against a stand-in for the product, so that this keeps working when the product is fixed: anything asked at a year's start goes wrong."""
    monkeypatch.setattr(shrink, "outcome", lambda s, reruns, rules: "wrong" if s.clock == "year_start" and s.has("window") else "right")
    big = Scenario(faults=plant("window:previous", "stale:half"), clock="year_start", segment="region", sql="cte", wording="count_first", raters="agree", remark="value", company=9, scale=3)
    small = shrink.shrink(big)
    assert small == Scenario(faults=plant("window:previous"), clock="year_start") and shrink.size(small) == 2


def test_the_report_counts_distinct_inputs_and_tells_a_family_that_meets_the_bar_from_one_that_does_not():
    row = {"reruns": False, "rules": "current", "structure": "s", "correct": True, "reviewed": False, "said": "ai_wrong/x", "also": [], "statements": 10, "cost": 1.0, "ms": 5.0, "origin": None, "scenario": "{}"}
    rows = [{**row, "family": "control", "signature": f"a{k}", "outcome": "right", "behaviour": k % 5} for k in range(600)]
    rows += [{**row, "family": "two_faults", "signature": f"b{k}", "outcome": "partial" if k < 2 else "right", "behaviour": 7} for k in range(600)]
    rows += [{**row, "family": "unmodelled", "signature": f"c{k % 100}", "outcome": "right", "behaviour": 8} for k in range(600)]
    rep = run.report(rows, {"seconds": 1, "jobs": 1})
    met = {f["family"]: f["met"] for f in rep["families"]}
    assert met == {"control": True, "two_faults": False, "unmodelled": False}, "repeats of an input are not more evidence"
    assert rep["distinct_inputs"] == 1300 and rep["passing_inputs"] == 1298 and rep["growth"][0] == {"inputs": 100, "structures": 1, "behaviours": 5, "passing_inputs": 100}
    assert "NOT MET" in run.table(rep)


def test_families_kept_elsewhere_are_loaded_from_a_path_and_run_like_the_others(tmp_path, monkeypatch):
    (tmp_path / "later.py").write_text(textwrap.dedent('''
        from fixtures.foundry.families import Family
        from fixtures.foundry.spec import plant
        FAMILIES = {"held_back": Family("a family nobody has seen", lambda r: {"faults": plant("window:previous")}, "19")}
    '''))
    monkeypatch.setenv(families.ENV, str(tmp_path))
    assert set(families.everything()) - set(families.FAMILIES) == {"held_back"}
    rows, _ = run.measure(["held_back"], 5, 1, modes=[(False, "current")])
    assert len(rows) == 5 and run.by_family(rows)[0]["criterion"] == "19"
    (tmp_path / "again.py").write_text((tmp_path / "later.py").read_text().replace("held_back", "control"))
    with pytest.raises(ValueError):
        families.everything()


def test_a_replay_prints_what_was_true_and_what_was_said(capsys):
    run.main(["--replay", '{"faults": [["window", "previous"]]}', "--reruns", "off"])
    out = json.loads(capsys.readouterr().out)[0]
    assert out["true_causes"] == ["ai_wrong/wrong_time_window"] and {"said", "outcome", "claims", "sql", "answer"} <= set(out)


def test_the_harness_leaves_the_source_tables_as_they_were():
    r = harness.run(Scenario(faults=plant("source:legacy"), raters="agree"), True, keep=True)
    st, facts = r.detail["store"], harness.planted(r.scenario)
    data = harness.rows(r.scenario, facts)
    assert [len(st._run(f"SELECT * FROM {name}", [])) for k, name in harness.SOURCES.items()] == [len(data[k]) for k in harness.SOURCES]
    st._db.close()


def test_reports_measured_apart_are_put_together_and_one_mode_is_never_counted_twice():
    line = lambda reruns: {"family": "control", "reruns": reruns, "rules": "current", "distinct": 600}  # noqa: E731
    off, on = ({"distinct_inputs": 600, "measured": day, "families": [line(x)]} for day, x in (("2026-01-02", False), ("2026-01-01", True)))
    alone = {"distinct_inputs": 0, "measured": "2026-01-03", "families": [], "relations": [{"relation": "sql_rewritten", "reruns": False, "rules": "current"}]}
    both = run.merged([alone, off, on])
    assert [x["reruns"] for x in both["families"]] == [False, True] and both["distinct_inputs"] == 600 and both["measured"] == "2026-01-01" and len(both["relations"]) == 1
    with pytest.raises(ValueError):
        run.merged([off, off])
    with pytest.raises(ValueError):
        run.merged([off, {**on, "distinct_inputs": 60}])
