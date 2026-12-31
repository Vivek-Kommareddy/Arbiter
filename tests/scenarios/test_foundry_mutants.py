"""The planted faults and the job that plants them. The faults themselves are run by `python -m jobs.mutate`, nightly."""
import pytest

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
