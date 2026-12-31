"""Do the tests notice when the product is broken?

    python -m jobs.mutate --jobs 4 --out mutants.json
    python -m jobs.mutate --only quality_check_removed --full

Takes the faults of tests/mutants.yaml one at a time. Each is put into a fresh copy of the code outside the repository,
and the tests run there and stop at the first failure: the scenario tests, and the test files the fault names. With
`--full` a fault they miss meets the whole suite. A fault that no test notices survives, and needs a written reason (`survives`) in that file.

Only a failing test counts as noticing. A fault that happens to hide a known failure has not been noticed: the tests run
with ARBITER_PLANTED=1, and then a known failure that does not show is no reason to fail (fixtures/foundry/run.py). Code that cannot be imported, a fault whose place in the code is gone, and a suite
that already fails without any fault are reported as such and count for nothing. Needs no workspace and no network.
"""
from __future__ import annotations

import argparse
import json
import os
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
QUICK = [["tests/scenarios/test_foundry_rules.py"], ["tests/scenarios/test_foundry_held.py"]]        # then the files a fault names, then:
SLOWER = [["tests/scenarios/test_foundry_sequences.py"]]
WHOLE = ["tests", "agents"]                      # every folder that holds tests
LEAVE = shutil.ignore_patterns("node_modules", ".git", "__pycache__", ".pytest_cache", "screens", "screenshots", "dist", "*.db")
NEEDED = 0.95
CAUGHT = ("killed", "hung")


def load(path: Path = MANIFEST) -> list[dict]:
    return yaml.safe_load(path.read_text())["mutants"]


def planted(text: str, m: dict) -> str | None:
    """The file with the fault in it, or None when its place is gone or no longer unique."""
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


def trial(m: dict | None, full: bool, seconds: float, also: list[str] = ()) -> dict:
    """One fault (or none, to see that every test used is green without one)."""
    named = list(m.get("tests") or []) if m else list(also)
    steps = QUICK + ([named] if named else []) + SLOWER + ([WHOLE] if full else [])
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
    a.add_argument("--full", action="store_true", help="a fault the quick tests miss meets the whole suite")
    a.add_argument("--seconds", type=float, default=1800, help="how long one step may take before it counts as hung")
    a.add_argument("--out", help="write the results as JSON")
    o = a.parse_args(argv)
    mutants = [m for m in load() if not o.only or m["name"] in o.only]
    if o.only and len(mutants) != len(set(o.only)):
        a.error("no such fault: " + ", ".join(sorted(set(o.only) - {m["name"] for m in mutants})))
    clean = trial(None, o.full, o.seconds, sorted({f for m in mutants for f in m.get("tests") or []}))
    if clean["result"] != "survived":
        print(f"the tests do not pass without any fault, so nothing can be learned: {clean['result']} {clean['why']}")
        return 2
    results = []
    with ThreadPoolExecutor(o.jobs) as pool:
        for r in pool.map(lambda m: trial(m, o.full, o.seconds), mutants):
            results.append(r)
            print(f"{r['result']:9} {r['name']:36} {r.get('seconds', 0):>6}s  {r['why'][:120]}", flush=True)
    rep = {"measured": date.today().isoformat(), "suite": "whole" if o.full else "quick", "clean_seconds": clean["seconds"], **summary(results), "results": results}
    print(json.dumps({k: v for k, v in rep.items() if k != "results"}))
    if o.out:
        Path(o.out).write_text(json.dumps(rep, indent=1))
    return 0 if rep["met"] else 1


if __name__ == "__main__":
    sys.exit(main())
