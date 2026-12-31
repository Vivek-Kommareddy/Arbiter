"""The planted faults and the job that plants them. The faults themselves are run by `python -m jobs.mutate`, nightly."""
import ast
import re
import shutil

import pytest
import yaml

from jobs import mutate

MUTANTS = mutate.load()


def test_the_planted_faults_are_distinct_and_still_have_a_place_in_the_code(not_met):
    assert len(MUTANTS) >= 60 and len({m["name"] for m in MUTANTS}) == len(MUTANTS) == len({(m["file"], m["old"], m["new"]) for m in MUTANTS})
    assert sum(m.get("source") == "review" for m in MUTANTS) == 12
    gone = []
    for m in MUTANTS:
        assert set(m) <= {"name", "file", "about", "old", "new", "source", "tests", "survives"} and m["about"] and m["old"] != m["new"], m["name"]
        assert all((mutate.ROOT / f).exists() for f in m.get("tests") or []), m["name"]
        path = mutate.ROOT / m["file"]
        if not path.exists() or mutate.planted(path.read_text(), m) is None:
            gone.append(m["name"])
    if gone:                                       # the product moved on: say so, and do not hold up the change that moved it
        not_met(f"criterion 19      {len(gone)} of {len(MUTANTS)} planted faults have lost their place in the code and must be planted again: {', '.join(gone)}")


def test_how_many_places_drawn_by_chance_are_noticed_is_told_in_every_run(not_met):
    seen = yaml.safe_load(mutate.MANIFEST.read_text())["by_chance"]
    assert seen["tried"] >= 60 and 0 <= seen["noticed"] <= seen["tried"]
    if seen["noticed"] / seen["tried"] < mutate.NEEDED:
        not_met(f"criterion 19      the whole suite noticed {seen['noticed']} of {seen['tried']} places of the product broken by chance on {seen['measured']}; the bar is {mutate.NEEDED:.0%}")


def test_a_fault_is_planted_only_where_its_text_stands_once():
    m = {"old": "a = 1", "new": "a = 2"}
    assert mutate.planted("a = 1\nb = 1", m) == "a = 2\nb = 1"
    assert mutate.planted("a = 1\na = 1", m) is None and mutate.planted("b = 1", m) is None


def test_only_a_failing_test_counts_as_noticing(tmp_path):
    for name, body, expected in (("fails", "def test_x():\n    assert False\n", "killed"), ("passes", "def test_x():\n    pass\n", "green"), ("does_not_import", "import nothing_like_this\n", "broken")):
        (tmp_path / f"test_{name}.py").write_text(body)
        assert mutate._pytest(str(tmp_path), [f"test_{name}.py"], 60)[0] == expected, name


@pytest.mark.parametrize("results, met", [
    (["killed"] * 19 + ["survived"], False), ([*["killed"] * 19, ("survived", "it changes nothing a person can see")], True), (["killed"] * 18 + [("survived", "a reason"), "gone"], False), ([], False)])
def test_the_bar_is_ninety_five_percent_and_a_reason_for_the_rest(results, met):
    rows = [{"name": str(k), "result": r if isinstance(r, str) else r[0], "why": "" if isinstance(r, str) else r[1]} for k, r in enumerate(results)]
    assert mutate.summary(rows)["met"] is met


def test_a_fault_that_hides_a_known_defect_has_not_been_noticed(tmp_path):
    """Here a scenario that ends well stands in the library as an open defect, just as if a planted fault were hiding the defect."""
    copy = tmp_path / "code"
    shutil.copytree(mutate.ROOT, copy, ignore=mutate.LEAVE)
    test = copy / "tests" / "scenarios" / "test_foundry_held.py"
    which = ["tests/scenarios/test_foundry_held.py", "-k", "hidden_here"]
    text = (copy / "tests" / "scenarios" / "regressions.yaml").read_text().split("defects:\n")[0]
    (copy / "tests" / "scenarios" / "regressions.yaml").write_text(text + "defects:\n- name: hidden_here\n  about: \"an outcome the fault hides\"\n  open: true\n  scenario: {\"faults\": [{\"kind\": \"window\", \"how\": \"previous\"}]}\n")
    assert mutate._pytest(str(copy), which, 120)[0] == "green"
    test.write_text(test.read_text().replace("run.looks_fixed(", "pytest.fail("))
    assert mutate._pytest(str(copy), which, 120)[0] == "killed", "the test does run, and would have failed"


def test_every_test_file_runs_in_the_change_gate_at_night_and_against_planted_faults():
    """The agents keep their tests beside their code."""
    files = {p.relative_to(mutate.ROOT).as_posix() for p in mutate.ROOT.rglob("test_*.py") if "node_modules" not in p.parts}
    assert sum(f.startswith("agents/") for f in files) >= 15
    for flow in ("tests.yml", "nightly.yml"):
        roots = [r for found in re.findall(r"find ([\w /]+?) -name 'test_\*\.py'", (mutate.ROOT / ".github" / "workflows" / flow).read_text()) for r in found.split()]
        assert roots and not [f for f in files if f.split("/")[0] not in roots], flow
    ran = ["tests/scenarios/test_foundry_rules.py", "tests/test_depth.py"]
    assert set(mutate.rest(ran)) == files - set(ran) and len(mutate.rest(ran)) == len(files) - 2 and mutate.rest([])[0].startswith("agents/")


def test_every_file_the_foundry_speaks_of_exists():
    places = [*(mutate.ROOT / "fixtures" / "foundry").glob("*.py"), *(mutate.ROOT / "jobs").glob("*.py"), *(mutate.ROOT / "tests" / "scenarios").glob("*.py")]
    named = {(p.name, m) for p in places for m in re.findall(r"\b((?:tests|fixtures|jobs|core|agents|rules)/[\w/]+\.(?:py|yaml|json))\b", p.read_text())}
    assert len(named) >= 5 and not [x for x in named if not (mutate.ROOT / x[1]).exists()]


def test_places_drawn_by_chance_are_the_same_again_and_each_one_changes_the_code():
    places = mutate.drawn(120, 5)
    assert places == mutate.drawn(120, 5) != mutate.drawn(120, 6)
    assert len({(p["file"], p["start"], p["new"]) for p in places}) == 120 and len({p["file"] for p in places}) > 20
    assert {p["kind"] for p in places} == {"comparison", "condition", "number", "step left out"}
    assert not [p for p in places if p["file"].split("/")[-1].startswith("test_") or p["file"].split("/")[0] not in mutate.PRODUCT]
    for p in places:
        text = (mutate.ROOT / p["file"]).read_text()
        assert ast.dump(ast.parse(mutate.planted(text, p))) != ast.dump(ast.parse(text)), p["name"]
    small = {(b["kind"], b["new"]) for b in mutate.breakable("if not é and x < 3:\n    go(1)\n")}
    assert small == {("condition", "False"), ("condition", "((not é) or (x < 3))"), ("condition", "bool(é)"), ("comparison", "(x <= 3)"), ("number", "4"), ("step left out", "None"), ("number", "2")}
