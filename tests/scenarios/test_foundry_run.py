"""The runner: the same answer however many processes, exact bounds, the shrinker, and families kept elsewhere."""
import json
import os
import subprocess
import sys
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


NEW = """
from fixtures.foundry.families import Family, NewFault
from fixtures.foundry.spec import Fault
from dataclasses import replace
FAULTS = {
    "rounding": NewFault(("thousand",), change=lambda plan, how: replace(plan, wrap="ROUND(({}) / 1000.0) * 1000.0")),
    "zeroed": NewFault(("half",), rows=lambda hit, keep, amount, gross: (keep, f"CASE WHEN {hit} THEN 0 ELSE {amount} END", gross))}
WORDING = {"question_first": lambda big, name, when, where, v: f"You asked about {name}{where} {when}. It was {v}."}
QUESTION = {"tell_me": "Tell me the {m} {w}{g}, please"}
SQL = {"wrapped": lambda sql: f"SELECT value FROM ({sql}) AS whole"}
REMARK = {"ours_says": lambda given, true: "Our own list says something else."}
FAMILIES = {
    "new_fault": Family("rounded to the nearest thousand", lambda r: {"faults": (Fault("rounding", "thousand"),), "metric": "net_amount"}, "7"),
    "new_rows": Family("amounts set to nought", lambda r: {"faults": (Fault("zeroed", "half"),), "metric": "net_amount"}, "8"),
    "new_text": Family("a sentence, a question, a query and a remark nobody has seen", lambda r: {"wording": "question_first", "question": "tell_me", "sql": "wrapped", "remark": "ours_says"}, "4")}
"""


def elsewhere(tmp_path, text, *more):
    """The runner in a process of its own, as the integrator starts it: what the file brings may not stay behind in this one."""
    (tmp_path / "families.py").write_text(text)
    out = tmp_path / "out.json"
    r = subprocess.run([sys.executable, "-m", "fixtures.foundry.run", "--jobs", "2", "--out", str(out), *more], cwd=run.TESTS.parents[1], env={**os.environ, families.ENV: str(tmp_path)}, capture_output=True, text=True)
    return r, json.loads(out.read_text()) if out.exists() else {}


def test_a_family_kept_elsewhere_can_bring_a_fault_and_a_wording_nobody_has_seen(tmp_path):
    names = [x for n in ("new_fault", "new_rows", "new_text") for x in ("--family", n)]
    r, rep = elsewhere(tmp_path, NEW, *names, "--each", "8", "--reruns", "off")
    assert r.returncode == 0, r.stderr
    assert {f["family"]: f["distinct"] for f in rep["families"]} == {"new_fault": 8, "new_rows": 8, "new_text": 8}
    r, _ = elsewhere(tmp_path, NEW, "--replay", '{"faults": [["rounding", "thousand"]], "sql": "wrapped", "segment": "region", "clock": "year_start", "window": "ytd", "company": 13}', "--reruns", "off")
    seen = json.loads(r.stdout)[0]
    assert "ROUND((SUM(" in seen["sql"] and seen["sql"].startswith("SELECT value FROM (") and seen["given"] != seen["true"]
    assert not seen["true_causes"] and seen["needs_a_person_because"] == "the fault has no name in the taxonomy"
    r, _ = elsewhere(tmp_path, NEW, "--replay", '{"faults": [["zeroed", "half"]], "wording": "question_first", "question": "tell_me"}', "--reruns", "off")
    seen = json.loads(r.stdout)[0]
    assert seen["true_causes"] == ["data_wrong"] and seen["answer"].startswith("You asked about") and seen["asked"].startswith("Tell me")


@pytest.mark.parametrize("draw", ['{"faults": (Fault("rounding", "thousand"),)}', '{"wording": "question_first"}', '{"segment": "tier", "fiscal": 7}'])
def test_a_family_that_yields_nothing_is_reported_and_fails_the_run(draw, tmp_path):
    text = f"from fixtures.foundry.families import Family\nfrom fixtures.foundry.spec import Fault\nFAMILIES = {{'nothing': Family('x', lambda r: {draw}, '19')}}\n"
    r, rep = elsewhere(tmp_path, text, "--family", "nothing", "--family", "control", "--each", "3", "--reruns", "off")
    if "segment" in draw:
        assert r.returncode == 0 and rep["families"][0]["distinct"] == 3, "some draws fit, so some are taken"
        return
    assert r.returncode == 2 and "NOTHING DRAWN for nothing: no such" in r.stdout
    assert [(f["family"], f["distinct"], f["met"]) for f in rep["families"]] == [("nothing", 0, False), ("control", 3, False)]


def test_nothing_visible_can_be_replaced_from_elsewhere(tmp_path):
    for text in ("FAULTS = {'window': NewFault(('x',), change=lambda p, how: p)}", "WORDING = {'plain': lambda *a: ''}", "FAULTS = {'odd': NewFault(('x',), change=lambda p, how: p, cause='no_such_cause')}", "FAULTS = {'odd': NewFault(('x',))}"):
        r, _ = elsewhere(tmp_path, f"from fixtures.foundry.families import NewFault\nFAMILIES = {{}}\n{text}\n", "--family", "control", "--each", "1")
        assert r.returncode == 1 and "ValueError" in r.stderr, text


@pytest.mark.parametrize("name", [n for n in families.FAMILIES if "outage" in n])
def test_a_planned_outage_happens_in_every_scenario_and_mode_it_is_counted_in(name):
    rows, _ = run.measure([name], 25, 1, seed=6, modes=[(False, "current"), (False, "v2"), (True, "current"), (True, "v2")])
    assert len(rows) == 25 * (4 if families.FAMILIES[name].reruns == (False, True) else 2) and all(r["struck"] for r in rows)
    places = {json.loads(r["scenario"])["outage"] for r in rows}
    assert places == ({"ask"} if name == "rerun_outage" else {"verify", "describe", "asset_health", "resolve", "store"})
    waits = Scenario(faults=plant("window:previous"), outage="ask", outage_at=1)              # with reruns off nobody asks
    assert harness.run(waits).struck is False and not harness.strikes(waits) and harness.strikes(waits, (True,)) and harness.run(Scenario()).struck is None
    line = run.by_family([{**rows[0], "family": name, "struck": False}, {**rows[0], "signature": "another"}])[0]
    assert (line["distinct"], line["idle"]) == (1, 1), "an outage that never came is not counted as one"


def test_what_got_worse_is_told_and_what_only_looks_it_is_not():
    listed = {"seed": 0, "failures": [{"family": "units", "reruns": False, "rules": "current", "escapes": 70, "of": 700, "at_most": round(bounds.upper(70, 700), 4), "stuck": 0},
                                      {"family": "control", "reruns": False, "rules": "current", "escapes": 70, "of": 700, "at_most": round(bounds.upper(70, 700), 4), "stuck": 0, "correct": 0.8}],
              "relations": [{"relation": "sql_rewritten", "reruns": False, "rules": "current", "broken": 12, "pairs": 200, "at_most": 0.0954}]}
    line = lambda name, k, n=700, **kw: {"family": name, "reruns": False, "rules": "current", "escapes": k, "distinct": n, "stuck": 0, "correct": 0.8} | kw  # noqa: E731
    rep = lambda *lines, seed=0, **kw: {"seed": seed, "families": list(lines), **kw}  # noqa: E731
    assert not run.worse(rep(line("units", 70), line("control", 60)), listed)
    assert run.worse(rep(line("units", 71)), listed) and not run.worse(rep(line("units", 71), seed=1), listed), "on the same inputs one more is one too many"
    assert run.worse(rep(line("units", 140), seed=1), listed), "twice as many is not luck"
    assert run.worse(rep(line("units", 1, stuck=1)), listed) and run.worse(rep(line("control", 70, correct=0.7)), listed)
    assert run.worse(rep(line("row_filter", 2)), listed) and not run.worse(rep(line("row_filter", 1)), listed) and run.worse(rep(line("row_filter", 0, 0)), listed)
    moved = {"relation": "sql_rewritten", "reruns": False, "rules": "current", "broken": 13, "pairs": 200}
    assert run.worse(rep(relations=[moved]), listed) and not run.worse(rep(relations=[moved], seed=1), listed)
    assert run.worse(rep(relations=[moved | {"relation": "two_batches", "broken": 1}]), listed)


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
    line = lambda reruns: {"family": "control", "reruns": reruns, "rules": "current", "distinct": 600, "idle": 0}  # noqa: E731
    off, on = ({"distinct_inputs": 600, "seed": 0, "measured": day, "families": [line(x)]} for day, x in (("2026-01-02", False), ("2026-01-01", True)))
    alone = {"distinct_inputs": 0, "seed": 0, "measured": "2026-01-03", "families": [], "relations": [{"relation": "sql_rewritten", "reruns": False, "rules": "current"}]}
    both = run.merged([alone, off, on])
    assert [x["reruns"] for x in both["families"]] == [False, True] and both["distinct_inputs"] == 600 and both["measured"] == "2026-01-01" and len(both["relations"]) == 1
    with pytest.raises(ValueError):
        run.merged([off, off])
    with pytest.raises(ValueError):
        run.merged([off, {**on, "families": [line(True) | {"distinct": 60}]}])
    with pytest.raises(ValueError):
        run.merged([off, {**on, "seed": 1}])
    pairs = lambda seed, name, broken: {"distinct_inputs": 0, "seed": seed, "measured": "2026-01-02", "families": [], "relations": [{"relation": name, "reruns": False, "rules": "current", "broken": broken, "pairs": 200, "rate": broken / 200, "at_most": 0.1, "met": not broken}]}  # noqa: E731
    both = run.merged([off, pairs(0, "a", 0), pairs(0, "b", 9), {**pairs(1, "a", 1), "relations": pairs(1, "a", 1)["relations"] + pairs(1, "b", 4)["relations"]}])["relations"]
    assert [(x["relation"], x["broken"], x["pairs"], x["met"]) for x in both] == [("a", 1, 400, False), ("b", 9, 200, False)], "what breaks once in hundreds of pairs is on the list too"
