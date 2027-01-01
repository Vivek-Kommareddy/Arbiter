"""Do the tests notice when the product is broken?

    python -m jobs.mutate --jobs 4 --out mutants.json
    python -m jobs.mutate --only quality_check_removed --full
    python -m jobs.mutate --random 120 --seed 3 --jobs 4

Takes the faults of tests/mutants.yaml one at a time. Each is put into a fresh copy of the code outside the repository,
and the tests run there and stop at the first failure: the scenario tests, and the test files the fault names. With
`--full` a fault they miss meets the whole suite. A fault that no test notices survives, and needs a written reason (`survives`) in that file.

Only a failing test counts as noticing. A fault that happens to hide a known failure has not been noticed: the tests run
with ARBITER_PLANTED=1, and then a known failure that does not show is no reason to fail (fixtures/foundry/run.py). Code
that cannot be imported, a fault whose place in the code is gone, and a suite that already fails without any fault are
reported as such and count for nothing. Needs no workspace and no network.

The list was written, or added to, by people who then wrote tests for it, so its rate says how well the tests hold what is on
the list and not how good they are. `--random` answers that: it draws places in the product's code by chance and breaks each
(a comparison, a condition, a number, a step left out). A test that never runs the broken line cannot notice it, so each break
meets only the tests that run its line, by the record of `jobs.suite night --map`: the quickest and most pointed of every test
file first, then more, for at most `--each` seconds of processor time. Some breaks change nothing anybody could see and some tests are never reached,
so the rate is a lower bound. Every survivor is printed with its line, and how many of the tests that run it were tried.
"""
from __future__ import annotations

import argparse
import ast
import json
import os
import queue
import random
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date
from pathlib import Path

import yaml

from jobs import suite

ROOT = Path(__file__).resolve().parents[1]
MANIFEST = ROOT / "tests" / "mutants.yaml"
QUICK = [["tests/scenarios/test_foundry_rules.py"], ["tests/scenarios/test_foundry_held.py"], ["tests/scenarios/test_foundry_places.py"]]        # then the files a fault names, then:
SLOWER = [["tests/scenarios/test_foundry_sequences.py"]]
WHOLE = ["tests", "agents"]                      # every folder that holds tests
LEAVE = shutil.ignore_patterns("node_modules", ".git", "__pycache__", ".pytest_cache", "screens", "screenshots", "dist", "*.db")
NEEDED = 0.95
CAUGHT = ("killed", "hung")


def load(path: Path = MANIFEST) -> list[dict]:
    return yaml.safe_load(path.read_text())["mutants"]


PRODUCT = suite.PRODUCT
TOOLS = ("jobs/mutate.py", "jobs/suite.py", "jobs/touched.py", "jobs/loadtest.py")        # they test the product and are no part of it
OPPOSITE = {ast.Lt: "<=", ast.LtE: "<", ast.Gt: ">=", ast.GtE: ">", ast.Eq: "!=", ast.NotEq: "==", ast.In: "not in", ast.NotIn: "in", ast.Is: "is not", ast.IsNot: "is"}


LAST = "tests/record/"      # says that something changed, not that it is wrong: met last, and counted apart


def breakable(text: str) -> list[dict]:
    """Every place in a Python file that can be broken in one way: where it starts and ends in the file's bytes, and what comes there instead."""
    lines, starts, out = text.encode().split(b"\n"), [0], []
    for line in lines:
        starts.append(starts[-1] + len(line) + 1)
    span = lambda n: (starts[n.lineno - 1] + n.col_offset, starts[n.end_lineno - 1] + n.end_col_offset)  # noqa: E731
    raw = text.encode()
    code = lambda n: raw[slice(*span(n))].decode()  # noqa: E731
    add = lambda n, kind, new: out.append({"line": n.lineno, "kind": kind, "start": span(n)[0], "end": span(n)[1], "new": new})  # noqa: E731
    tree = ast.parse(text)
    inside = {id(c) for n in ast.walk(tree) if isinstance(n, ast.JoinedStr) for c in ast.walk(n)}          # a formatted text has no places of its own
    for n in ast.walk(tree):
        if id(n) in inside:
            continue
        if isinstance(n, ast.Compare) and len(n.ops) == 1:
            add(n, "comparison", f"({code(n.left)} {OPPOSITE[type(n.ops[0])]} {code(n.comparators[0])})")
        elif isinstance(n, ast.BoolOp):
            add(n, "condition", "(" + (" or " if isinstance(n.op, ast.And) else " and ").join(f"({code(v)})" for v in n.values) + ")")
        elif isinstance(n, ast.UnaryOp) and isinstance(n.op, ast.Not):
            add(n, "condition", f"bool({code(n.operand)})")
        elif isinstance(n, ast.If):
            add(n.test, "condition", "False")
        elif isinstance(n, ast.Constant) and type(n.value) in (int, float):
            add(n, "number", repr(n.value + 1 if type(n.value) is int else n.value * 1.5 + 0.1))
        elif isinstance(n, ast.Expr) and isinstance(n.value, ast.Call):
            add(n, "step left out", "None")
    return out


def drawn(n: int, seed: int, root: Path = ROOT) -> list[dict]:
    """`n` places in the product's code, each place as likely as any other. The same seed on the same code gives the same places."""
    places = []
    for name in suite.product_files(root):
        if name not in TOOLS:
            places += [{**b, "file": name} for b in breakable((root / name).read_text())]
    out = []
    for b in random.Random(seed).sample(places, n):
        out.append({**b, "name": f"{b['file']}:{b['line']}", "source": "random", "about": f"{b['kind']}: {b['new'][:80]}"})
    return out


def planted(text: str, m: dict) -> str | None:
    """The file with the fault in it, or None when its place is gone or no longer unique."""
    if "start" in m:
        raw = text.encode()
        return (raw[:m["start"]] + m["new"].encode() + raw[m["end"]:]).decode()
    return text.replace(m["old"], m["new"]) if text.count(m["old"]) == 1 and m["old"] != m["new"] else None


def _pytest(where: str, files: list[str], seconds: float, only: list[str] | None = None) -> tuple[str, str]:
    """(green, killed, broken or hung, the first line that says why). `only`: these tests of the files, in this order of files.
    `seconds` are of processor time: a busy machine makes nothing look hung. Ten times as long on the clock is the end as well."""
    if only is not None:
        ids = Path(where) / ".only.json"
        ids.write_text(json.dumps(only))
        files = ["-p", "jobs.touched", *files]
    env = {**os.environ, **({"ARBITER_ONLY": str(ids)} if only is not None else {}), "PYTHONPATH": where, "ARBITER_MODE": "sim", "ARBITER_PLANTED": "1", "PYTHONDONTWRITEBYTECODE": "1"}
    env.pop("ARBITER_DEEP", None)
    try:
        r = subprocess.run(["sh", "-c", f'ulimit -t {int(seconds) + 1}; exec "$@"', "sh", sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider", "--rootdir", where, *files], cwd=where, env=env, capture_output=True, text=True, timeout=10 * seconds)
    except subprocess.TimeoutExpired:
        return "hung", f"no end after {10 * seconds:.0f}s"
    if r.returncode in (-signal.SIGXCPU, -signal.SIGKILL):
        return "hung", f"no end after {seconds:.0f}s of work"
    why = next((line[:400] for line in r.stdout.splitlines() if line.startswith(("FAILED tests/", "FAILED agents/", "ERROR tests/", "ERROR agents/"))), (r.stdout + r.stderr).strip().splitlines()[-1][:200] if r.stdout + r.stderr else "")
    if r.returncode == 1:               # a test that failed, or what it needs could not be set up. What cannot be imported ends with 2
        return "killed", why
    return ("green", "") if r.returncode == 0 else ("broken", why)


def rest(ran: list[str], root: Path = ROOT) -> list[str]:
    """Every other test file of the whole suite, the shorter ones first: a fault is noticed sooner, and nothing runs twice."""
    files = sorted(p.relative_to(root).as_posix() for folder in WHOLE for p in (root / folder).rglob("test_*.py") if "node_modules" not in p.parts)
    return sorted((f for f in files if f not in ran), key=lambda f: (f.startswith("tests/scenarios/"), not f.startswith("agents/"), f))


def trial(m: dict | None, full: bool, seconds: float, also: list[str] = ()) -> dict:
    """One fault (or none, to see that every test used is green without one)."""
    named = list(m.get("tests") or []) if m else list(also)
    steps = QUICK + ([named] if named else []) + SLOWER + ([rest([f for x in QUICK + SLOWER for f in x] + named)] if full else [])
    out, began, where = {"name": m["name"] if m else "no fault", "source": (m or {}).get("source"), "about": (m or {}).get("about", "")}, time.time(), tempfile.mkdtemp(prefix="arbiter-mutant-")
    try:
        copy = Path(where) / "code"
        shutil.copytree(ROOT, copy, ignore=LEAVE)
        if m:
            changed = planted((copy / m["file"]).read_text(), m) if (copy / m["file"]).exists() else None
            if changed is None:
                return {**out, "result": "gone", "why": "its place in the code has changed: plant it again"}
            (copy / m["file"]).write_text(changed)
        for files in steps:
            result, why = _pytest(str(copy), files, seconds)
            if result != "green":
                break
        return {**out, "result": "survived" if result == "green" else result, "why": why if result != "green" else (m or {}).get("survives", ""), "seconds": round(time.time() - began, 1)}
    finally:
        shutil.rmtree(where, ignore_errors=True)


def meets(m: dict, rec: suite.Record, each: float) -> tuple[list[list[str]], int, str]:
    """The tests a break drawn by chance meets, in steps of growing size, how many tests run its line at all, and how well that is known."""
    text = (ROOT / m["file"]).read_text()
    first = m["line"] if "line" in m else 1 + len(text[:text.index(m["old"])].splitlines()) - (not text[:text.index(m["old"])].endswith("\n") and text.index(m["old"]) > 0)
    could, how = rec.of_line(m["file"], first, suite.functions(text))
    steps, spent, size, broad, nth = [[]], 0.0, 10.0, rec.breadth(), Counter()
    cost, ranked = {t: 0.05 + rec.seconds([t]) + broad[t] / 200 for t in could - rec.failed if not t.startswith(LAST)}, []
    for t in sorted(cost, key=lambda t: (cost[t], t)):              # the quick and the pointed first, and not all from one file
        nth[t.split("::")[0]] += 1
        ranked.append((cost[t] * nth[t.split("::")[0]], t))
    for _, t in sorted(ranked):
        if spent + rec.cpu[t] > each:
            continue
        if steps[-1] and sum(rec.cpu[x] for x in steps[-1]) + rec.cpu[t] > size:
            steps.append([])
            size *= 2
        steps[-1].append(t)
        spent += rec.cpu[t]
    return [s for s in steps if s], len(could), how


def by_chance(mutants: list[dict], rec: suite.Record, jobs: int, each: float, say=print, also: list[str] = ()) -> list[dict]:
    """Every break in turn, each worker in a copy of its own, which is put right again afterwards. `also`: test files the
    record does not know yet. What they miss as well meets the played record."""
    with tempfile.TemporaryDirectory(prefix="arbiter-chance-") as tmp:
        spare = queue.Queue()
        for k in range(jobs):
            shutil.copytree(ROOT, Path(tmp) / str(k), ignore=LEAVE)
            spare.put(Path(tmp) / str(k))

        def one(m):
            steps, could, how = meets(m, rec, each)
            out, began, copy = {k: m.get(k) for k in ("name", "source", "about")} | {"kind": m.get("kind"), "known_by": how, "tests_that_run_it": could}, time.time(), spare.get()
            try:
                whole = (copy / m["file"]).read_text()
                (copy / m["file"]).write_text(planted(whole, m))
                met = lambda ids: _pytest(str(copy), sorted({t.split("::")[0] for t in ids}), 60 + 6 * rec.seconds(ids), ids)  # noqa: E731
                result, why, tried, never = "green", "", 0, set()
                for ids in steps:
                    while ids := [t for t in ids if t not in never]:
                        result, why = met(ids)
                        if result == "hung":                               # so it is without the break: a limit that was too short, not a break that was seen
                            (copy / m["file"]).write_text(whole)
                            same = met(ids)[0] == "hung"
                            (copy / m["file"]).write_text(planted(whole, m))
                            if same:
                                never.update(ids)
                                result = "green"
                                continue
                        if result != "killed":
                            break
                        by = max((t for t in ids if why.startswith((f"FAILED {t}", f"ERROR {t}"))), key=len, default=None)
                        if by is None:
                            break
                        alone = lambda: _pytest(str(copy), [by.split("::")[0]], 600, [by])[0]  # noqa: E731
                        red = alone() != "green"
                        if not red and met(ids)[0] != "killed":            # it failed once and not again: a test of chance
                            never.add(by)
                            result = "green"
                            continue
                        (copy / m["file"]).write_text(whole)               # without the break: a test that fails there as well, by itself or after the others, has noticed nothing
                        if (alone() if red else met(ids)[0]) == "green":
                            break
                        never.add(by)
                        result = "green"
                        (copy / m["file"]).write_text(planted(whole, m))
                    tried += len(ids)
                    if result != "green":
                        break
                for files in ([f for f in also if not f.startswith(LAST)], [LAST] if (copy / LAST).exists() else []):
                    if result == "green" and files:
                        result, why = _pytest(str(copy), files, 900)
                        if result == "killed" and files != [LAST]:         # the same question. The record plays in a process of its own, always the same
                            again = _pytest(str(copy), files, 900)[0]
                            (copy / m["file"]).write_text(whole)
                            if again != "killed" or _pytest(str(copy), files, 900)[0] != "green":
                                result, why = "broken", f"fails now and then, or without the break as well: {why}"
                return {**out, "result": "survived" if result == "green" else result, "why": why if result != "green" else "", "fails_anyway": sorted(never), "tests_tried": tried, "seconds": round(time.time() - began, 1)}
            finally:
                (copy / m["file"]).write_text(whole)
                spare.put(copy)
        results = [None] * len(mutants)
        with ThreadPoolExecutor(jobs) as pool:
            running = {pool.submit(one, m): n for n, m in enumerate(mutants)}
            for f in as_completed(running):                         # told as they come, returned in the order they were drawn
                r = results[running[f]] = f.result()
                say(f"{r['result']:9} {r['name']:44} {r['seconds']:>6}s  {r['tests_tried']}/{r['tests_that_run_it']} by {r['known_by']}  {r['about'][:90]}  {r['why'][:110]}", flush=True)
    return results


def summary(results: list[dict]) -> dict:
    count = {k: sum(r["result"] == k for r in results) for k in ("killed", "hung", "survived", "broken", "gone")}
    caught, tried = count["killed"] + count["hung"], len(results)
    silent = [r["name"] for r in results if r["result"] == "survived" and not r["why"]]
    return {**count, "tried": tried, "kill_rate": round(caught / tried, 4) if tried else 0.0, "by_the_record_only": sum(r["result"] == "killed" and r["why"].startswith(f"FAILED {LAST}") for r in results), "survivors_without_a_reason": silent, "met": tried > 0 and caught / tried >= NEEDED and not silent}


def main(argv=None) -> int:
    a = argparse.ArgumentParser(prog="python -m jobs.mutate", description="Plant known faults one at a time and see whether the tests notice.")
    a.add_argument("--jobs", type=int, default=2)
    a.add_argument("--only", action="append", help="only this fault; may be repeated")
    a.add_argument("--random", type=int, default=0, metavar="N", help="break N places of the product's code drawn by chance, in place of the list")
    a.add_argument("--map", default=str(suite.MAP), help="--random: the record of which test runs which line")
    a.add_argument("--each", type=float, default=240, help="--random: processor seconds of tests one break may meet")
    a.add_argument("--also", action="append", default=[], metavar="FILE", help="--random: a test file the record does not know yet; may be repeated")
    a.add_argument("--seed", type=int, default=0, help="which places --random draws")
    a.add_argument("--full", action="store_true", help="a fault the quick tests miss meets the whole suite")
    a.add_argument("--seconds", type=float, default=1800, help="processor seconds one step may take before it counts as hung")
    a.add_argument("--out", help="write the results as JSON")
    o = a.parse_args(argv)
    mutants = [m for m in load() if not o.only or m["name"] in o.only]
    if o.only and len(mutants) != len(set(o.only)):
        a.error("no such fault: " + ", ".join(sorted(set(o.only) - {m["name"] for m in mutants})))
    rec = suite.Record.load(Path(o.map)) if Path(o.map).exists() else None
    if o.random:
        if rec is None:
            a.error("no record of which test runs which line: python -m jobs.suite night --map")
        results = by_chance(drawn(o.random, o.seed), rec, o.jobs, o.each, also=o.also)
        rep = {"measured": date.today().isoformat(), "record": rec.data["made"], "places": f"random, seed {o.seed}", "each": o.each, **summary(results), "results": results}
        print(json.dumps({k: v for k, v in rep.items() if k != "results"}))
        if o.out:
            Path(o.out).write_text(json.dumps(rep, indent=1))
        return 0 if rep["met"] else 1
    # Python faults meet the tests that run their line. What they miss, and the faults in YAML, meet the scenario tests and the files they name.
    placed = [m for m in mutants if m["file"].endswith(".py") and planted((ROOT / m["file"]).read_text(), m) is not None] if rec and not o.full else []
    results = [r for r in by_chance(placed, rec, o.jobs, o.each) if r["result"] != "survived"]
    mutants = [m for m in mutants if m["name"] not in {r["name"] for r in results}]
    clean = trial(None, o.full, o.seconds, sorted({f for m in mutants for f in m.get("tests") or []})) if mutants else {"result": "survived", "seconds": 0}
    if clean["result"] != "survived":
        print(f"the tests do not pass without any fault, so nothing can be learned: {clean['result']} {clean['why']}")
        return 2
    with ThreadPoolExecutor(o.jobs) as pool:
        for r in pool.map(lambda m: trial(m, o.full, o.seconds), mutants):
            results.append(r)
            print(f"{r['result']:9} {r['name']:36} {r.get('seconds', 0):>6}s  {r['why'][:120]}", flush=True)
    rep = {"measured": date.today().isoformat(), "suite": "whole" if o.full else "quick", "places": MANIFEST.name, "clean_seconds": clean["seconds"], **summary(results), "results": results}
    print(json.dumps({k: v for k, v in rep.items() if k != "results"}))
    if o.out:
        Path(o.out).write_text(json.dumps(rep, indent=1))
    return 0 if rep["met"] else 1


if __name__ == "__main__":
    sys.exit(main())
