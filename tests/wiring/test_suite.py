"""The change gate and the record it goes by (jobs/suite.py, jobs/touched.py), on a small made-up repository."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from jobs import mutate, suite

ROOT = suite.ROOT
CODE = '''LIMIT = 3


def double(x):
    if x > LIMIT:
        return x * 2
    return x


class Box:
    @property
    def size(self):
        return 1

    @size.setter
    def size(self, v):
        self.v = v


def unused():
    return 7
'''
TESTS = '''import pytest
from core import thing


@pytest.fixture(scope="module")
def shared():
    return thing.Box().size


def test_low():
    assert thing.double(1) == 1


def test_high():
    assert thing.double(4) == 8


@pytest.mark.parametrize("n", [1, 2])
def test_shared(shared, n):
    assert shared == 1
'''


@pytest.fixture()
def repo(tmp_path):
    """A repository with one product file and one test file, under version control, and the record of its tests."""
    for name, text in (("core/__init__.py", ""), ("core/thing.py", CODE), ("jobs/__init__.py", ""), ("tests/test_thing.py", TESTS), ("tests/test_other.py", "def test_nothing():\n    pass\n"),
                       ("jobs/touched.py", (ROOT / "jobs" / "touched.py").read_text()), ("agents/__init__.py", ""), (".gitignore", "__pycache__/\n")):
        (tmp_path / name).parent.mkdir(exist_ok=True)
        (tmp_path / name).write_text(text)
    git(tmp_path, "init", "-q", "-b", "main")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-q", "-m", "first")
    ok, rows, parts = suite.run([["tests/test_thing.py"], ["tests/test_other.py"]], 2, record=True, where=tmp_path)
    assert ok and suite.counted(rows) == {"passed": 5}
    return tmp_path, suite.Record(suite.joined(parts, tmp_path))


def git(where, *a):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *a], cwd=where, check=True, capture_output=True)


def line(text: str) -> int:
    return 1 + CODE.splitlines().index(text)


def names(tests) -> set[str]:
    return {t.split("::")[1] for t in tests}


def test_the_record_knows_which_test_runs_which_line(repo):
    where, rec = repo
    now = suite.functions(CODE)
    of = lambda text: (names(rec.of_line("core/thing.py", line(text), now)[0]), rec.of_line("core/thing.py", line(text), now)[1])  # noqa: E731
    assert of("        return x * 2") == ({"test_high"}, "line") and of("    return x") == ({"test_low"}, "line") and of("    if x > LIMIT:") == ({"test_low", "test_high"}, "line")
    assert of("        return 1") == ({"test_shared[1]", "test_shared[2]"}, "line"), "what a shared fixture runs counts for every test that uses it"
    assert of("    return 7") == (set(), "line")
    assert of("LIMIT = 3") == ({"test_low", "test_high", "test_shared[1]", "test_shared[2]"}, "file"), "what runs when the file is loaded may matter to every test that uses the file"
    assert set(now) == {"double", "Box.size", "Box.size'", "unused"}


def test_only_a_test_that_works_without_end_counts_as_hung(repo):
    where, _ = repo
    (where / "tests" / "test_loop.py").write_text("import time\n\n\ndef test_waits():\n    time.sleep(4)\n\n\ndef test_works():\n    while True:\n        pass\n")
    got = {t: mutate._pytest(str(where), ["tests/test_loop.py"], 2, [f"tests/test_loop.py::{t}"]) for t in ("test_waits", "test_works")}
    assert got["test_waits"] == ("green", "") and got["test_works"] in (("hung", "no end after 2s of work"), ("hung", "no end after 20s"))      # the second on a machine with no time to give


def test_a_function_that_moved_is_still_known_by_line_and_one_that_changed_as_a_whole(repo):
    _, rec = repo
    moved = "# a remark\n" * 5 + CODE
    assert rec.of_line("core/thing.py", 5 + line("        return x * 2"), suite.functions(moved)) == (rec.of_line("core/thing.py", line("        return x * 2"), suite.functions(CODE))[0], "line")
    changed = CODE.replace("x * 2", "x + x")
    tests, how = rec.of_line("core/thing.py", line("        return x * 2"), suite.functions(changed))
    assert names(tests) == {"test_low", "test_high"} and how == "function"


def test_the_record_comes_back_from_its_file_as_it_was(repo, tmp_path):
    _, rec = repo
    rec.save(tmp_path / "map.json.gz")
    assert suite.Record.load(tmp_path / "map.json.gz").data == rec.data


def test_the_gate_takes_what_changed_first_and_says_what_it_leaves(repo):
    where, rec = repo
    (where / "core" / "thing.py").write_text(CODE.replace("x * 2", "x + x").replace("return 7", "return 8"))
    (where / "tests" / "test_new.py").write_text("def test_new():\n    pass\n")
    (where / "notes.md").write_text("words")
    changed = suite.changes("main", where)
    assert changed["core/thing.py"] == {line("        return x * 2"), line("    return 7")} and {"tests/test_new.py", "notes.md"} <= set(changed)
    rec.cpu.update({t: 1.0 for t in rec.cpu})
    small = suite.chosen(rec, changed, 4.0, where)           # two seconds for a file nobody knows yet, and two tests
    assert names(t for t in small["tests"] if "::" in t) == {"test_low", "test_high"} and "tests/test_new.py" in small["tests"] and small["seconds"] == 4.0
    assert names(small["left_out"]) == {"test_shared[1]", "test_shared[2]", "test_nothing"} and small["untested"] == [("core/thing.py", "unused")] and small["other"] == ["notes.md"]
    assert [x for x in small["unreached"] if x[0].startswith("core/")] == [("core/thing.py", "Box.size")]
    everything = suite.chosen(rec, changed, 100.0, where)
    assert not everything["left_out"] and not everything["unreached"] and len(everything["tests"]) == 6
    assert suite.chosen(rec, {"tests/test_other.py": {1}}, 1.0, where)["tests"] == {"tests/test_other.py::test_nothing": "its test file changed or is new"}


def test_a_changed_file_the_record_cannot_know_brings_the_tests_that_name_it_or_run_code_that_does(repo):
    where, rec = repo
    (where / "config").mkdir()
    (where / "config" / "limits.yaml").write_text("limit: 3")
    (where / "tests" / "test_other.py").write_text("# reads config/limits.yaml\ndef test_nothing():\n    pass\n")
    rec.cpu.update({t: 1.0 for t in rec.cpu})
    assert suite.chosen(rec, {"config/limits.yaml": {1}}, 1.0, where)["tests"] == {"tests/test_other.py::test_nothing": "it names a changed file"}
    (where / "tests" / "test_other.py").write_text("def test_nothing():\n    pass\n")
    (where / "core" / "thing.py").write_text(CODE + "# limits.yaml\n")
    got = suite.chosen(rec, {"config/limits.yaml": {1}}, 10.0, where)["tests"]
    assert names(t for t, why in got.items() if why == "it runs code that names a changed file") == names(rec.of_file("core/thing.py")) != set()


def test_work_that_is_committed_counts_as_changed_since_the_branch_began(repo):
    where, _ = repo
    git(where, "checkout", "-q", "-b", "mine")
    (where / "core" / "thing.py").write_text(CODE.replace("    return 7\n", ""))
    git(where, "commit", "-q", "-am", "less")
    git(where, "checkout", "-q", "main")
    (where / "core" / "__init__.py").write_text("# theirs\n")
    git(where, "commit", "-q", "-am", "not mine")
    git(where, "checkout", "-q", "mine")
    assert set(suite.changes("main", where)) == {"core/thing.py"} and suite.changes("main", where)["core/thing.py"]
    with pytest.raises(subprocess.CalledProcessError):
        suite.changes("no-such-branch", where)


@pytest.mark.parametrize("how", ["deleted", "renamed"])
def test_a_file_that_is_gone_is_a_change_and_brings_the_tests_that_ran_it(repo, how):
    where, rec = repo
    git(where, "checkout", "-q", "-b", "mine")
    (where / "config").mkdir()
    (where / "config" / "limits.yaml").write_text("limit: 3")
    git(where, "add", "-A")
    git(where, "commit", "-q", "-m", "limits")
    for f in ("core/thing.py", "config/limits.yaml"):
        git(where, *(("rm", "-q", f) if how == "deleted" else ("mv", f, f.replace(".", "s."))))
    for committed in (False, True):
        if committed:
            git(where, "commit", "-q", "-m", "gone")
        changed = suite.changes("HEAD~1" if committed else "HEAD", where)
        assert changed["core/thing.py"] == set() == changed["config/limits.yaml"] and len(changed) == (2 if how == "deleted" else 4)
        rec.cpu.update({t: 1.0 for t in rec.cpu})
        got = suite.chosen(rec, changed, 100.0, where)
        assert {t for t, why in got["tests"].items() if "gone" in why} == set(rec.of_file("core/thing.py")) != set()
        assert {"core/thing.py", "config/limits.yaml"} <= set(got["other"])


def test_without_a_name_the_change_is_measured_against_main_or_the_remotes(repo, tmp_path):
    where, _ = repo
    assert suite.began(where) == "main"
    git(where, "checkout", "-q", "-b", "mine")
    subprocess.run(["git", "clone", "-q", str(where), str(tmp_path / "clone")], check=True, capture_output=True)         # has `mine`, and main only as origin/main
    assert suite.began(tmp_path / "clone") == "origin/main"
    git(tmp_path / "clone", "update-ref", "-d", "refs/remotes/origin/main")
    assert suite.began(tmp_path / "clone") == "origin/HEAD"
    git(where, "branch", "-q", "-D", "main")
    assert suite.began(where) is None


@pytest.mark.parametrize("size,groups", [(100, 1), (10, 3), (1, 9)])
def test_every_test_lands_in_exactly_one_group_and_the_longest_come_first(size, groups):
    tests = [f"tests/test_{f}.py::test_{n}" for f in "abc" for n in range(3)]
    cpu = {t: 1.0 + 2 * ("_a" in t) for t in tests}
    out = suite.units(tests, record(cpu), size)
    assert sorted(t for g in out for t in g) == sorted(tests) and abs(len(out) - groups) <= 1
    weights = [sum(cpu[t] for t in g) for g in out]
    assert weights == sorted(weights, reverse=True) and all(w <= size or len(g) == 1 for w, g in zip(weights, out))


def record(cpu, shared=(), uses=None):
    return suite.Record({"made": "", "shared": [list(x) for x in shared], "tests": [[t, c, 0, (uses or {}).get(t, [])] for t, c in cpu.items()], "files": {}, "sets": []})


def test_tests_that_share_something_dear_are_not_parted_and_it_is_counted_once():
    tests = [f"tests/test_a.py::test_{n}" for n in range(6)]
    rec = record(dict.fromkeys(tests, 4.0), [["fixture dear", 30.0], ["fixture cheap", 1.0]], {t: [k % 2] for k, t in enumerate(tests)})
    assert rec.seconds(tests) == 6 * 4 + 31 and rec.seconds(tests[:1], ready={0}) == 4.0
    out = suite.units(tests, rec, 20)
    assert out[0] == tests[::2] and sorted(t for g in out for t in g) == tests and [len(g) for g in out[1:]] == [3]


def test_a_group_that_fails_or_never_ends_makes_the_run_red(repo, capsys):
    where, _ = repo
    (where / "tests" / "test_bad.py").write_text("import time\n\n\ndef test_bad():\n    assert 0, 'seen'\n\n\ndef test_slow():\n    time.sleep(30)\n")
    ok, rows, _ = suite.run([["tests/test_bad.py::test_bad"], ["tests/test_other.py"]], 2, where=where)
    assert not ok and suite.counted(rows) == {"failed": 1, "passed": 1} and "seen" in capsys.readouterr().out
    ok, rows, _ = suite.run([["tests/test_bad.py::test_slow"]], 1, where=where, seconds=3)
    assert not ok and "no end after 3s" in rows[0]


def test_a_break_meets_the_tests_that_run_its_line_and_a_test_that_fails_anyway_has_noticed_nothing(repo, monkeypatch):
    where, rec = repo
    monkeypatch.setattr(mutate, "ROOT", where)
    (where / "tests" / "test_thing.py").write_text(TESTS + "\n\ndef test_always_red():\n    assert thing.double(1) == 99\n\n\nSEEN = []\n\n\ndef test_zero_first():\n    SEEN.append(1)\n\n\n"
                                                           "def test_zero_only_alone():\n    assert not SEEN\n")
    rec.data["tests"] += [[f"tests/test_thing.py::{t}", 0.0, 0, []] for t in ("test_always_red", "test_zero_first", "test_zero_only_alone")]
    rec = suite.Record(rec.data)
    rec.data["sets"] = [s + [len(rec.ids) - k for k in (3, 2, 1)] if s else s for s in rec.data["sets"]]
    places = [b | {"file": "core/thing.py", "name": f"{b['line']}", "source": "random", "about": b["new"]} for b in mutate.breakable(CODE)]
    broken = {(b["line"], b["new"]): r for b, r in zip(places, mutate.by_chance(places, rec, 2, 60, say=lambda *a, **k: None))}
    assert broken[line("        return x * 2"), "3"]["result"] == "killed" and "test_high" in broken[line("        return x * 2"), "3"]["why"]
    assert broken[line("    return 7"), "8"] | {"seconds": 0} == {"name": str(line("    return 7")), "source": "random", "about": "8", "kind": "number", "known_by": "line", "tests_that_run_it": 0, "result": "survived",
                                                                 "why": "", "fails_anyway": [], "tests_tried": 0, "seconds": 0}
    same = broken[line("    if x > LIMIT:"), "(x >= LIMIT)"]
    assert same["result"] == "survived" and same["fails_anyway"] == ["tests/test_thing.py::test_always_red", "tests/test_thing.py::test_zero_only_alone"], "no test asks about three itself"


def test_the_record_of_this_repository_is_there_and_covers_most_of_it():
    """It is written by `python -m jobs.suite night --map`. Tests and functions added since are allowed to be missing from it, up to a tenth."""
    rec, files = suite.Record.load(), suite.test_files()
    known = {t.split("::")[0] for t in rec.ids}
    assert len(rec.ids) > 2_500 and len([f for f in files if f not in known]) <= len(files) / 10, "write the record again"
    now = {(f, n) for f in suite.product_files() for n in suite.functions((ROOT / f).read_text())}
    then = {(f, n) for f, v in rec.data["files"].items() for n in v["functions"]}
    assert len(now - then) <= len(now) / 10, "write the record again"
    assert os.path.getsize(suite.MAP) < 3_000_000 and json.loads(json.dumps(rec.data)) == rec.data and Path(sys.executable).exists()
