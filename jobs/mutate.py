"""Do the tests notice when the product is broken?

    python -m jobs.mutate --jobs 4 --out mutants.json
    python -m jobs.mutate --only quality_check_removed --full
    python -m jobs.mutate --random 60 --seed 3 --jobs 4

Takes the faults of tests/mutants.yaml one at a time. Each is put into a fresh copy of the code outside the repository,
and the tests run there and stop at the first failure: the scenario tests, and the test files the fault names. With
`--full` a fault they miss meets the whole suite. A fault that no test notices survives, and needs a written reason (`survives`) in that file.

Only a failing test counts as noticing. A fault that happens to hide a known failure has not been noticed: the tests run
with ARBITER_PLANTED=1, and then a known failure that does not show is no reason to fail (fixtures/foundry/run.py). Code
that cannot be imported, a fault whose place in the code is gone, and a suite that already fails without any fault are
reported as such and count for nothing. Needs no workspace and no network.

The list was written, or added to, by people who then wrote tests for it, so its rate says how well the tests hold what is on
the list and not how good they are. `--random` answers that: it draws places in the product's code by chance, breaks each
(a comparison, a condition, a number, a step left out) and runs the whole suite. Some of those change nothing anybody could
see, so its rate is a lower bound. Every survivor is printed with its line.
"""
from __future__ import annotations

import argparse
import ast
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

import yaml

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


PRODUCT = ("core", "agents", "rules", "board", "intake", "app")
OPPOSITE = {ast.Lt: "<=", ast.LtE: "<", ast.Gt: ">=", ast.GtE: ">", ast.Eq: "!=", ast.NotEq: "==", ast.In: "not in", ast.NotIn: "in", ast.Is: "is not", ast.IsNot: "is"}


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
    for f in sorted(p for folder in PRODUCT for p in (root / folder).rglob("*.py") if not p.name.startswith("test_") and "node_modules" not in p.parts):
        name = f.relative_to(root).as_posix()
        places += [{**b, "file": name} for b in breakable(f.read_text())]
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


def _pytest(where: str, files: list[str], seconds: float) -> tuple[str, str]:
    """(green, killed, broken or hung, the first line that says why)"""
    env = {**os.environ, "PYTHONPATH": where, "ARBITER_MODE": "sim", "ARBITER_PLANTED": "1", "PYTHONDONTWRITEBYTECODE": "1"}
    env.pop("ARBITER_DEEP", None)
    try:
        r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider", "--rootdir", where, *files], cwd=where, env=env, capture_output=True, text=True, timeout=seconds)
    except subprocess.TimeoutExpired:
        return "hung", f"no end after {seconds:.0f}s"
    why = next((line[:200] for line in r.stdout.splitlines() if line.startswith(("FAILED", "ERROR"))), (r.stdout + r.stderr).strip().splitlines()[-1][:200] if r.stdout + r.stderr else "")
    if r.returncode == 1 and not why.startswith("ERROR"):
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


def summary(results: list[dict]) -> dict:
    count = {k: sum(r["result"] == k for r in results) for k in ("killed", "hung", "survived", "broken", "gone")}
    caught, tried = count["killed"] + count["hung"], len(results)
    silent = [r["name"] for r in results if r["result"] == "survived" and not r["why"]]
    return {**count, "tried": tried, "kill_rate": round(caught / tried, 4) if tried else 0.0, "survivors_without_a_reason": silent, "met": tried > 0 and caught / tried >= NEEDED and not silent}


def main(argv=None) -> int:
    a = argparse.ArgumentParser(prog="python -m jobs.mutate", description="Plant known faults one at a time and see whether the tests notice.")
    a.add_argument("--jobs", type=int, default=2)
    a.add_argument("--only", action="append", help="only this fault; may be repeated")
    a.add_argument("--random", type=int, default=0, metavar="N", help="break N places of the product's code drawn by chance, against the whole suite, in place of the list")
    a.add_argument("--seed", type=int, default=0, help="which places --random draws")
    a.add_argument("--full", action="store_true", help="a fault the quick tests miss meets the whole suite")
    a.add_argument("--seconds", type=float, default=1800, help="how long one step may take before it counts as hung")
    a.add_argument("--out", help="write the results as JSON")
    o = a.parse_args(argv)
    mutants = [m for m in load() if not o.only or m["name"] in o.only]
    if o.only and len(mutants) != len(set(o.only)):
        a.error("no such fault: " + ", ".join(sorted(set(o.only) - {m["name"] for m in mutants})))
    if o.random:
        mutants, o.full = drawn(o.random, o.seed), True
    clean = trial(None, o.full, o.seconds, sorted({f for m in mutants for f in m.get("tests") or []}))
    if clean["result"] != "survived":
        print(f"the tests do not pass without any fault, so nothing can be learned: {clean['result']} {clean['why']}")
        return 2
    results = []
    with ThreadPoolExecutor(o.jobs) as pool:
        for r in pool.map(lambda m: trial(m, o.full, o.seconds), mutants):
            results.append(r)
            print(f"{r['result']:9} {r['name']:36} {r.get('seconds', 0):>6}s  {r['why'][:120]}", flush=True)
    rep = {"measured": date.today().isoformat(), "suite": "whole" if o.full else "quick", "places": f"random, seed {o.seed}" if o.random else MANIFEST.name, "clean_seconds": clean["seconds"], **summary(results), "results": results}
    print(json.dumps({k: v for k, v in rep.items() if k != "results"}))
    if o.out:
        Path(o.out).write_text(json.dumps(rep, indent=1))
    return 0 if rep["met"] else 1


if __name__ == "__main__":
    sys.exit(main())
