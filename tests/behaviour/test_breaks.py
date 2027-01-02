"""How a planted break is counted (`jobs.mutate`): a known fault that a break hides was not noticed, and a name that fits nothing
is refused and not measured."""
import json
import os

import pytest

from jobs import mutate

KNOWN = '''import pytest


@pytest.mark.xfail(strict=True, reason="a known fault")
def test_known():
    assert {known}


@pytest.mark.parametrize("n", [1, pytest.param(2, marks=pytest.mark.xfail(strict=True))])
def test_one_of_two(n):
    assert n == 1 or {known}


def test_plain():
    assert {plain}
'''


@pytest.mark.parametrize("known, plain, result", [(False, True, "green"), (True, True, "green"), (True, False, "killed"), (False, False, "killed")])
@pytest.mark.parametrize("only", [None, ["test_known.py"]])
def test_a_known_fault_that_a_break_hides_is_not_noticed(tmp_path, known, plain, result, only):
    (tmp_path / "test_known.py").write_text(KNOWN.format(known=known, plain=plain))
    if only:                            # the way a break drawn by chance meets its tests
        (tmp_path / "jobs").mkdir(), (tmp_path / "jobs" / "touched.py").write_text((mutate.ROOT / "jobs" / "touched.py").read_text())
    got, why = mutate._pytest(str(tmp_path), ["test_known.py"], 60, only)
    assert got == result, why


@pytest.mark.parametrize("expects, result, said", [("7", "killed", False), ("7 or 1", "survived", False), ("9", "survived", True)])
def test_a_record_that_is_red_already_notices_nothing(tmp_path, monkeypatch, expects, result, said):
    """The played record is asked last. After a change nobody recorded it fails with and without a break."""
    for name, text in (("core/__init__.py", ""), ("core/thing.py", "def unused():\n    return 7\n"), ("tests/record/test_record.py", f"from core import thing\n\n\ndef test_it():\n    assert thing.unused() == ({expects}) or {expects == '7 or 1'}\n")):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True), (tmp_path / name).write_text(text), os.utime(tmp_path / name, (1e9, 1e9))       # written long ago, as a checkout is
    monkeypatch.setattr(mutate, "ROOT", tmp_path), monkeypatch.setattr(mutate, "meets", lambda *x: ([], 0, "line"))
    lines, places = [], [b | {"file": "core/thing.py", "name": "core/thing.py:2", "source": "random", "about": b["new"]} for b in mutate.breakable("def unused():\n    return 7\n")]
    got, = mutate.by_chance(places, None, 1, 60, say=lambda text, **kw: lines.append(text))
    assert got["result"] == result and any("left out" in text for text in lines) is said


@pytest.mark.parametrize("argv, wrong", [
    (["--every", "--within", "core/seal.py", "--by", "tests/behaviour/nosuch.py"], "tests/behaviour/nosuch.py"), (["--every", "--within", "core/seal.py", "--by", "core/seal.py"], "core/seal.py"), (["--random", "5", "--within", "core/seal.py", "--within", "core/nosuch.py"], "core/nosuch.py"),
    (["--random", "5", "--within", "jobs/mutate.py"], "jobs/mutate.py"), (["--random", "5", "--within", "core/__init__.py"], "nothing to break"), (["--random", "5", "--also", "tests/nosuch.py"], "tests/nosuch.py")])
def test_a_name_that_fits_nothing_is_refused(argv, wrong, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(mutate, "by_chance", lambda *x, **kw: pytest.fail("breaks were planted")), monkeypatch.setattr(mutate, "measured", lambda files: pytest.fail("tests were run"))
    with pytest.raises(SystemExit) as stopped:
        mutate.main([*argv, "--out", str(tmp_path / "out.json")])
    assert stopped.value.code == 2 and wrong in capsys.readouterr().err and not (tmp_path / "out.json").exists()


def test_names_that_fit_are_measured(tmp_path, monkeypatch, capsys):
    """A file, a folder of tests, and the beginning of a name."""
    rec, seen = mutate.suite.Record.load(), {}
    monkeypatch.setattr(mutate, "measured", lambda files: seen.update(by=files) or rec)
    monkeypatch.setattr(mutate, "by_chance", lambda places, r, *x, **kw: seen.update(files={p["file"] for p in places}) or [{"name": p["name"], "result": "killed", "why": "x"} for p in places])
    assert mutate.main(["--every", "--within", "core/sea", "--within", "core/breaker.py", "--by", "tests/behaviour/test_seals.py", "--by", "tests/control", "--out", str(tmp_path / "out.json")]) == 0
    assert seen["by"] == ["tests/behaviour/test_seals.py", "tests/control"] and "core/seal.py" in seen["files"] and "core/breaker.py" in seen["files"] and json.loads((tmp_path / "out.json").read_text())["tried"] > 100
