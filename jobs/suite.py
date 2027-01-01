"""Run the tests: a gate of under five minutes for a change, and everything for the night.

    python -m jobs.suite gate                          what this branch and the working tree change since main, on 4 processes
    python -m jobs.suite gate --since HEAD~1 --minutes 3 --list
    python -m jobs.suite night                         every test, spread over 4 processes
    python -m jobs.suite night --map                   the same, and write down again which test runs which line (tests/map.json.gz)

The gate goes by that record. It takes every test of a changed test file, then the quickest tests that run a changed function,
then, for a file the record cannot know (configuration, rules, fixtures), those that name it or run code that names it, and
fills the time that is left with the tests that reach most of the other functions per second. So it always covers the whole
product a little and the change a lot. It says what it left out. It is no replacement for the night: a test that only notices
after a long history may fail there first. Needs no workspace and no network.
"""
from __future__ import annotations

import argparse
import ast
import gzip
import json
import os
import re
import subprocess
import sys
import tempfile
import time
import zlib
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

from jobs.touched import PRODUCT

ROOT = Path(__file__).resolve().parents[1]
MAP = ROOT / "tests" / "map.json.gz"
FOLDERS = ("tests", "agents")          # every folder that holds tests
KEEP = 40                              # tests remembered for one line: the quickest of each test file first
KEPT = "tests/record/"                 # what the product did when its record was last kept: runs for every change of the product
UNKNOWN = 2.0                          # seconds, for a test the record does not know
START, FULL = 3.0, 0.58                # seconds one process needs before its first test, and how much of four processors the recorded times may fill: runs take a fifth longer than the record says


# ---- the record: which test runs which line ----------------------------------------------------------
def functions(text: str) -> dict[str, tuple[int, int, int]]:
    """Every function of a file: first line, last line and a checksum of its text. What belongs to none is left to "" ."""
    lines, out = text.splitlines(), {}

    def walk(node, name):
        for c in ast.iter_child_nodes(node):
            if isinstance(c, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                own = f"{name}{c.name}"
                if not isinstance(c, ast.ClassDef):
                    first = min([c.lineno, *(d.lineno for d in c.decorator_list)])
                    while own in out:                                   # two of one name, as a property and its setter
                        own += "'"
                    out[own] = (first, c.end_lineno, zlib.crc32("\n".join(lines[first - 1:c.end_lineno]).encode()))
                    continue                                            # a function inside another belongs to the outer one
                walk(c, own + ".")
            else:
                walk(c, name)
    walk(ast.parse(text), "")
    return out


def product_files(root: Path = ROOT) -> list[str]:
    return sorted(p.relative_to(root).as_posix() for folder in PRODUCT for p in (root / folder).rglob("*.py")
                  if not p.name.startswith("test_") and "node_modules" not in p.parts)


def test_files(root: Path = ROOT) -> list[str]:
    return sorted(p.relative_to(root).as_posix() for folder in FOLDERS for p in (root / folder).rglob("test_*.py") if "node_modules" not in p.parts)


def spread(tests, cpu: dict, most: int) -> list[str]:
    """The quickest test of each file, then the second quickest of each, and so on: many quick tests of one file notice much the same."""
    files = defaultdict(list)
    for t in sorted(tests, key=lambda t: (cpu[t], t)):
        files[t.split("::")[0]].append(t)
    ranked = sorted((n, cpu[t], t) for f in files.values() for n, t in enumerate(f))
    return [t for *_, t in ranked[:most]]


def joined(parts: list[dict], root: Path = ROOT, keep: int = KEEP) -> dict:
    """What `jobs.touched` wrote in each process, as one record that remembers up to `keep` tests for a line."""
    tests, lines, loose = {}, defaultdict(set), defaultdict(set)
    for p in parts:
        for t, v in p["tests"].items():
            tests[t] = v
            for where in (v["lines"], *(p["fixtures"].get(f, {}) for f in v["fixtures"])):
                for f, ls in where.items():
                    loose[f].add(t)
                    for line in ls:
                        lines[f, line].add(t)
    cpu = {t: v["cpu"] for t, v in tests.items()}
    names, sets, out = {t: i for i, t in enumerate(sorted(tests))}, {}, {}

    def put(ts) -> int:
        return sets.setdefault(tuple(sorted(names[t] for t in spread(ts, cpu, keep))), len(sets))
    for f in product_files(root):
        own = functions((root / f).read_text())
        out[f] = {"any": put(loose[f]), "functions": {n: [a, b, crc, {str(line - a): put(lines[f, line]) for line in range(a, b + 1) if (f, line) in lines}] for n, (a, b, crc) in own.items()}}
    shared: dict[str, float] = {}
    for p in parts:
        for k, v in p["setup"].items():
            shared[k] = max(v, shared.get(k, 0.0))
    dear = [k for k, v in sorted(shared.items()) if v >= 1]
    return {"made": date.today().isoformat(), "shared": [[k, shared[k]] for k in dear], "tests": [[t, tests[t]["cpu"], int(tests[t]["failed"]), [dear.index(k) for k in tests[t]["fixtures"] if k in dear]] for t in sorted(tests)],
            "files": out, "sets": [list(s) for s in sets]}


class Record:
    """Which tests run a line or a function. A function that changed since is looked up as a whole."""

    def __init__(self, data: dict):
        self.data, self.ids = data, [t[0] for t in data["tests"]]
        self.cpu, self.failed, self.shares = {t: c for t, c, *_ in data["tests"]}, {t for t, _, f, _ in data["tests"] if f}, {t: s for t, _, _, s in data["tests"]}

    def seconds(self, tests, ready=()) -> float:
        """Processor time of these tests in one process, with what they share set up once. `ready`: what is set up already."""
        return sum(self.cpu.get(t, UNKNOWN) for t in tests) + sum(self.data["shared"][k][1] for k in {k for t in tests for k in self.shares.get(t, ())} - set(ready))

    @classmethod
    def load(cls, path: Path = MAP) -> "Record":
        return cls(json.loads(gzip.decompress(path.read_bytes())))

    def save(self, path: Path = MAP) -> None:
        path.write_bytes(gzip.compress(json.dumps(self.data, separators=(",", ":")).encode(), mtime=0))

    def _set(self, n: int) -> set[str]:
        return {self.ids[i] for i in self.data["sets"][n]}

    def of_function(self, file: str, name: str) -> set[str]:
        f = self.data["files"].get(file, {}).get("functions", {}).get(name)
        return set().union(*(self._set(n) for n in set(f[3].values()))) if f else set()

    def breadth(self) -> dict[str, int]:
        """How many functions of the product each test runs. One that runs few was written about them, and is the likeliest to notice."""
        out = dict.fromkeys(self.ids, 0)
        for f, v in self.data["files"].items():
            for n in v["functions"]:
                for t in self.of_function(f, n):
                    out[t] += 1
        return out

    def of_file(self, file: str) -> set[str]:
        f = self.data["files"].get(file)
        return self._set(f["any"]).union(*(self.of_function(file, n) for n in f["functions"])) if f else set()

    def of_line(self, file: str, line: int, now: dict) -> tuple[set[str], str]:
        """The tests that run this line, and how well that is known: `line`, `function`, or `file` for what runs when the file is loaded."""
        for name, (a, b, crc) in now.items():
            if a <= line <= b:
                f = self.data["files"].get(file, {}).get("functions", {}).get(name)
                if f and f[2] == crc:
                    at = max((int(k) for k in f[3] if int(k) <= line - a), default=None)       # a break in the middle of a long statement belongs to its first line
                    return (self._set(f[3][str(at)]) if at is not None else set()), "line"
                return self.of_function(file, name), "function"
        return self.of_file(file), "file"


# ---- what to run -----------------------------------------------------------------------------------------
def changes(since: str, root: Path = ROOT) -> dict[str, set[int]]:
    """Every changed file since the branch left `since`, uncommitted work included, with its changed lines as they are now. A file
    that is gone, by its old name when it was renamed, has none."""
    git = lambda *a: subprocess.run(["git", *a], cwd=root, capture_output=True, text=True, check=True).stdout  # noqa: E731
    base = git("merge-base", since, "HEAD").strip()
    out, name = {}, None
    for row in git("diff", "-U0", "--no-color", "--no-ext-diff", "--no-renames", base).splitlines():
        if row.startswith("+++ "):
            name = row[6:] if row.startswith("+++ b/") else None
            if name:
                out[name] = set()
        elif name and (m := re.match(r"@@ -\S+ \+(\d+)(?:,(\d+))? @@", row)):
            a, n = int(m[1]), int(m[2] or 1)
            out[name] |= set(range(a, a + n)) if n else {max(a, 1), a + 1}              # lines only taken out: the two that now meet
    out |= {f: set() for f in git("diff", "--name-only", "--no-renames", "--diff-filter=D", base).splitlines()}
    for f in git("ls-files", "--others", "--exclude-standard").splitlines():
        out[f] = set(range(1, 1 + len((root / f).read_bytes().splitlines())))
    return out


def began(root: Path = ROOT) -> str | None:
    """The branch a change is measured against when nobody names one. A fresh clone of another branch has `main` only as its remote's."""
    for name in ("main", "origin/main", "origin/HEAD"):
        if subprocess.run(["git", "rev-parse", "--verify", "-q", name + "^{commit}"], cwd=root, capture_output=True).returncode == 0:
            return name
    return None


def chosen(rec: Record, changed: dict[str, set[int]], seconds: float, root: Path = ROOT) -> dict:
    """The tests of the gate, within `seconds` of processor time in all, and what they leave out."""
    files, take, spent, cpu, ready = set(test_files(root)), {}, 0.0, rec.cpu, set()
    known = defaultdict(list)
    for t in rec.ids:
        known[t.split("::")[0]].append(t)

    def add(ts, why):
        nonlocal spent
        for t in ts:
            if t not in take and t.split("::")[0] in files and spent + (more := rec.seconds([t], ready)) <= seconds:
                take[t] = why
                spent += more
                ready.update(rec.shares.get(t, ()))
    own = [f for f in changed if f in files]
    for f in sorted(files - set(known)) + [f for f in own if f in known]:
        add([f] if f not in known else spread(known[f], cpu, len(known[f])), "its test file changed or is new")
    if any(f.startswith(tuple(p + "/" for p in PRODUCT)) and f not in files for f in changed):
        add([t for f in sorted(files) if f.startswith(KEPT) for t in known.get(f, [f])], "it compares what the product does with the kept record")
    touched, wanted = [], []
    product = lambda f: f.startswith(tuple(p + "/" for p in PRODUCT)) and f.endswith(".py") and f not in files  # noqa: E731
    for f, lines in sorted(changed.items()):
        if product(f) and not (root / f).exists():                             # deleted or renamed: whatever ran it
            wanted.append(spread(rec.of_file(f), cpu, 10 * KEEP))
        elif product(f):
            now = functions((root / f).read_text())
            hit = {n for n, (a, b, _) in now.items() if any(a <= line <= b for line in lines)}
            loose = any(not any(a <= line <= b for a, b, _ in now.values()) for line in lines)
            touched += [(f, n) for n in sorted(hit)]
            wanted += [spread(rec.of_function(f, n), cpu, KEEP) for n in sorted(hit)] + ([spread(rec.of_file(f), cpu, KEEP)] if loose else [])
    for n in range(max(map(len, wanted), default=0)):                          # a little for every changed function before much for any
        add([w[n] for w in wanted if n < len(w)], "it runs a changed function or a file that is gone")
    other = sorted(f for f in changed if f not in files and not (product(f) and (root / f).exists()))
    if other:                                                                  # configuration, rules, fixtures, a page, a file that is gone: found by name
        named = re.compile("|".join(rf"\b{re.escape(Path(f).stem if f.endswith('.py') else Path(f).name)}\b" for f in other))
        add(spread([t for f in sorted(files & set(known)) if named.search((root / f).read_text()) for t in known[f]], cpu, 10 * KEEP), "it names a changed file")
        add(spread({t for f in product_files(root) if named.search((root / f).read_text()) for t in rec.of_file(f)}, cpu, KEEP), "it runs code that names a changed file")
    reach = defaultdict(set)
    for f, v in rec.data["files"].items():
        for n in v["functions"]:
            for t in rec.of_function(f, n):
                reach[t].add((f, n))
    left = {x for xs in reach.values() for x in xs} - {x for t in take for x in reach.get(t, ())}
    pool = {t for t in reach if t not in take and t.split("::")[0] in files}
    while left and pool:
        best = max(pool, key=lambda t: (len(reach[t] & left) / (rec.seconds([t]) + 0.02), t))
        if not reach[best] & left:
            break
        pool.discard(best)
        add([best], "it reaches most of the rest")
        if best in take:
            left -= reach[best]
    for t in spread(pool, cpu, len(pool)):
        add([t], "there was time left")
    return {"tests": take, "seconds": spent, "untested": [x for x in touched if not any(x in reach.get(t, ()) for t in take)], "unreached": sorted(left),
            "left_out": [t for t in rec.ids if t not in take and t.split("::")[0] in files], "other": other}


# ---- running ----------------------------------------------------------------------------------------------
def units(tests: list[str], rec: Record, size: float) -> list[list[str]]:
    """Groups of about `size` seconds. Tests that share something dear stay together, and those of one file where they fit."""
    files, out, room = defaultdict(list), [], []
    for t in tests:
        files[t.split("::")[0]].append(t)
    for ts in files.values():
        tied: dict = defaultdict(list)
        for k, t in enumerate(ts):
            tied[max((s for s in rec.shares.get(t, ()) if rec.data["shared"][s][1] >= size / 10), default=f"alone {k}")].append(t)
        part: list[str] = []
        for block in tied.values():
            if part and rec.seconds(part + block) > size:
                out.append(part)
                part = []
            part = part + block
        room.append(part)
    for part in sorted(room, key=rec.seconds, reverse=True):
        home = next((u for u in out if rec.seconds(u + part) <= size), None)
        if home is None:
            out.append(list(part))
        else:
            home += part
    return sorted(out, key=rec.seconds, reverse=True)


def run(groups: list[list[str]], jobs: int, record: bool = False, env: dict | None = None, where: Path = ROOT, seconds: float = 3600) -> tuple[bool, list[str], list[dict]]:
    """Every group in a process of its own, the longest first. Returns whether all passed, the lines worth reading, and what was recorded."""
    with tempfile.TemporaryDirectory(prefix="arbiter-suite-") as tmp:
        def one(k):
            only, touched = Path(tmp) / f"{k}.ids", Path(tmp) / f"{k}.json"
            only.write_text(json.dumps(groups[k]))
            e = {**os.environ, "ARBITER_MODE": "sim", "PYTHONPATH": str(where), **(env or {}), "ARBITER_ONLY": str(only), **({"ARBITER_TOUCHED": str(touched)} if record else {})}
            files = sorted({t.split("::")[0] for t in groups[k]})
            try:
                r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-p", "jobs.touched", "--tb=short", "--show-capture=no", *files], cwd=where, env=e, capture_output=True, text=True, timeout=seconds)
            except subprocess.TimeoutExpired:
                return False, [f"no end after {seconds:.0f}s: {', '.join(files)}"], None
            tail = r.stdout.strip().splitlines()
            ok = r.returncode in (0, 5)
            return ok, [*([] if ok else tail[-60:-1] + r.stderr.splitlines()[-10:]), *(x for x in tail if x.startswith("criterion") and (ok or x not in tail[-60:])), tail[-1] if tail else "no output"], json.loads(touched.read_text()) if record and touched.exists() else None
        with ThreadPoolExecutor(jobs) as pool:
            done = []
            for ok, rows, rec in pool.map(one, range(len(groups))):
                print("\n".join(rows), flush=True)
                done.append((ok, rows, rec))
    return all(d[0] for d in done), [r for d in done for r in d[1]], [d[2] for d in done if d[2]]


def counted(rows: list[str]) -> dict[str, int]:
    out: dict[str, int] = defaultdict(int)
    for row in rows:
        if re.search(r" in \d+\.\d+s", row):
            for n, word in re.findall(r"(\d+) (passed|failed|errors?|skipped|xfailed|xpassed)", row):
                out[word.rstrip("s") if word.startswith("error") else word] += int(n)
    return dict(out)


def main(argv=None) -> int:
    a = argparse.ArgumentParser(prog="python -m jobs.suite", description="The tests for a change (gate) or all of them (night).")
    a.add_argument("what", choices=("gate", "night"))
    a.add_argument("--jobs", type=int, default=4)
    a.add_argument("--since", help="gate: the branch or commit this change is measured against (main, or the remote's)")
    a.add_argument("--minutes", type=float, default=5, help="gate: how long it may take")
    a.add_argument("--list", action="store_true", help="gate: print the tests and run none")
    a.add_argument("--map", nargs="?", const=str(MAP), help="night: also write down which test runs which line")
    a.add_argument("--keep", type=int, default=KEEP, help="night: tests to remember for one line. jobs.mutate finds more with all of them")
    o = a.parse_args(argv)
    rec, start = Record.load() if MAP.exists() else Record({"tests": [], "shared": [], "files": {}, "sets": []}), time.time()
    if o.what == "gate":
        o.since = o.since or began() or a.error("this repository has no branch `main`, here or at its remote: say what the change is measured against with --since <branch or commit>")
        try:
            changed = changes(o.since)
        except subprocess.CalledProcessError as e:
            a.error(f"cannot tell what changed since {o.since}: {e.stderr.strip()}")
        pick = chosen(rec, changed, max(0.0, o.minutes * 60 - 4 * START) * o.jobs * FULL)
        tests, why = list(pick["tests"]), defaultdict(int)
        for w in pick["tests"].values():
            why[w] += 1
        print(f"{len(tests)} tests, about {pick['seconds'] / o.jobs / FULL / 60:.1f} minutes on {o.jobs} processes: " + "; ".join(f"{n} because {w}" for w, n in why.items()))
        lost, slow = len(pick["left_out"]), defaultdict(float)
        for t in pick["left_out"]:
            slow[t.split("::")[0]] += rec.cpu[t]
        print(f"Left to the night: {lost} tests, {sum(slow.values()) / 60:.0f} processor minutes, most of them in " + ", ".join(f"{f} ({s:.0f}s)" for f, s in sorted(slow.items(), key=lambda x: -x[1])[:6]))
        if pick["untested"]:
            print("Changed, and run by no test of the gate: " + ", ".join(f"{f} {n}" for f, n in pick["untested"]))
        if pick["unreached"]:
            print(f"{len(pick['unreached'])} functions of the product are not reached by the gate")
        if pick["other"]:
            print("Changed and not in the record, so their tests were found by name: " + ", ".join(pick["other"][:12]) + (" ..." if len(pick["other"]) > 12 else ""))
        if o.list:
            print("\n".join(sorted(tests)))
            return 0
        size = 45.0
    else:
        files, seen = test_files(), {t.split("::")[0] for t in rec.ids}
        tests, size = [t for t in rec.ids if t.split("::")[0] in files] + [f for f in files if f not in seen], 60.0
        fresh = _collected(files)                                      # the record may be older than the tests: names come from pytest, times from the record
        tests = fresh or tests
    ok, rows, parts = run(units(tests, rec, size), o.jobs, record=bool(o.map))
    if o.map:
        Record(joined(parts, keep=o.keep)).save(Path(o.map))
    print(f"{counted(rows)} in {(time.time() - start) / 60:.1f} minutes on {o.jobs} processes")
    return 0 if ok else 1


def _collected(files: list[str]) -> list[str]:
    r = subprocess.run([sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider", *files], cwd=ROOT, env={**os.environ, "ARBITER_MODE": "sim"}, capture_output=True, text=True)
    return [x for x in r.stdout.splitlines() if "::" in x and not x.startswith(("ERROR", "FAILED"))] if r.returncode == 0 else []


if __name__ == "__main__":
    sys.exit(main())
