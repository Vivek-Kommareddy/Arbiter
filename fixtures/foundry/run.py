"""Many scenarios on several processes, graded against the oracle.

    python -m fixtures.foundry.run --scenarios 21000 --jobs 4 --out report.json
    python -m fixtures.foundry.run --family unmodelled --each 600 --rules both --reruns both
    python -m fixtures.foundry.run --replay '{"faults": [["window", "previous"]]}' --shrink
    python -m fixtures.foundry.run --from current.json --from v2.json --from relations-of-seed-1.json --write-known
    python -m fixtures.foundry.run --scenarios 21000 --no-worse

Every scenario is a new input signature. The report gives each family with its exact one-sided 95% bound, how many
distinct behaviours the inputs reached as they grew, and examples of what escaped. The result does not depend on how
many processes ran it. Everything is invented; nothing here says anything about a real workspace.
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import multiprocessing
import os
import subprocess
import sys
import time
from datetime import date
from pathlib import Path

os.environ.setdefault("ARBITER_MODE", "sim")

from fixtures.foundry import bounds, families, oracle  # noqa: E402
from fixtures.foundry.spec import Scenario  # noqa: E402

TESTS = Path(__file__).resolve().parents[2] / "tests" / "scenarios"
KNOWN, HELD, DEFECTS = TESTS / "known_failures.yaml", TESTS / "held.json", TESTS / "regressions.yaml"
NEEDED, MOST = 600, 1                       # the bar: at least this many distinct cases a family, and at most this many escapes
CONTROL_RIGHT = 0.95
PRODUCT = ("agents", "board", "config", "core", "intake", "rules")          # the code that is measured: its last commit is written beside the figures
SUITE = {"each": 20, "seed": 1, "pairs": 12}  # what the normal suite runs of every family and relation: the same inputs each time, ending as written in KNOWN
UNLIKELY = 0.0005                           # a result with less chance than this is not luck
PLANTED = os.environ.get("ARBITER_PLANTED") == "1"          # jobs/mutate.py has put a fault into the code: a known failure that is gone has been hidden, not fixed
LOAD = {"rate": 60, "hours": 1, "workers": 2}
OUTCOMES = ("right", "asked", "wrong", "partial", "unasked", "stuck")
LETTER = {"right": "r", "asked": "a", "wrong": "W", "partial": "P", "unasked": "U", "stuck": "S"}      # a capital is a failure


def digest(value) -> str:
    return hashlib.blake2b(repr(value).encode(), digest_size=8).hexdigest()


def _draw(task) -> list[str]:
    name, n, seed = task
    return [s.to_json() for s in families.drawn(name, n, seed)]


def _work(task) -> list[dict]:
    from fixtures.foundry import harness
    families.extra()                         # this may be a new process: what the families from elsewhere brought has to be known here too
    name, texts, modes = task
    out = []
    for text in texts:
        s = Scenario.from_json(text)
        facts = harness.planted(s)
        for reruns, rules in modes:
            r = harness.run(s, reruns, rules, facts=facts) if (reruns, rules) == modes[0] else harness.run(s, reruns, rules)
            out.append({"family": name, "scenario": text, "signature": digest(s.signature()), "structure": digest(s.structure()), "reruns": reruns, "rules": rules, "outcome": r.outcome, "correct": r.correct,
                        "reviewed": r.said.reviewed, "said": r.said.primary, "also": [c for c, _ in r.said.contributing], "behaviour": digest(r.behaviour()), "statements": r.statements,
                        "cost": r.cost, "ms": round(r.ms, 1), "origin": r.named_origin, "struck": r.struck})
    return out


def draw_all(names: list[str], each: int, seed: int, pool) -> list[tuple[str, str]]:
    """(family, scenario), one family after the other in turn, every signature once."""
    lists = pool.map(_draw, [(n, each + each // 20 + 2, seed) for n in names], chunksize=1) if pool else [_draw((n, each + each // 20 + 2, seed)) for n in names]
    seen, kept = set(), {n: [] for n in names}
    for name, texts in zip(names, lists):
        for text in texts:
            sig = Scenario.from_json(text).signature()
            if sig not in seen and len(kept[name]) < each:
                seen.add(sig)
                kept[name].append(text)
    return [(n, kept[n][k]) for k in range(each) for n in names if k < len(kept[n])]


def measure(names: list[str], each: int, jobs: int = 1, seed: int = 0, modes=((False, "current"), (True, "current")), say=lambda text: None) -> tuple[list[dict], dict]:
    """Every result row, in an order that does not depend on `jobs`, and the times. A family runs in the modes it says something about."""
    began, modes, known = time.time(), [tuple(m) for m in modes], families.everything()
    of = {n: [m for m in modes if m[0] in known[n].reruns] for n in names}
    names = [n for n in names if of[n]]
    pool = multiprocessing.get_context("spawn").Pool(jobs) if jobs > 1 else None
    try:
        cases = draw_all(names, each, seed, pool)
        drawn = time.time() - began
        say(f"{len(cases)} distinct scenarios drawn in {drawn:.0f}s")
        by: dict[str, list[str]] = {}
        for name, text in cases:
            by.setdefault(name, []).append(text)
        tasks = [(n, texts[i:i + 20], of[n]) for n, texts in by.items() for i in range(0, len(texts), 20)]
        rows, last = [], time.time()
        for k, part in enumerate(pool.imap(_work, tasks) if pool else map(_work, tasks)):
            rows += part
            if time.time() - last > 20:
                last = time.time()
                say(f"{k + 1} of {len(tasks)} parts, {time.time() - began:.0f}s")
    finally:
        if pool:
            pool.terminate()
            pool.join()
    place = {text: k for k, (_, text) in enumerate(cases)}
    rows.sort(key=lambda r: (place[r["scenario"]], modes.index((r["reruns"], r["rules"]))))
    return rows, {"draw_seconds": round(drawn, 1), "seconds": round(time.time() - began, 1), "jobs": jobs}


def _relation(task) -> tuple:
    from fixtures.foundry import relations
    name, reruns, rules, *rest = task
    return (name, reruns, rules), relations.broken(name, rest[0], rest[1], reruns, rules, *rest[2:])


def measure_relations(n: int, jobs: int = 1, seed: int = 0, modes=((False, "current"), (True, "current"))) -> list[dict]:
    """Every metamorphic relation on `n` pairs, for each mode."""
    from fixtures.foundry.relations import RELATIONS
    parts = max(1, n // 25)
    tasks = [(name, reruns, rules, n, seed, k, parts) for reruns, rules in modes for name in RELATIONS for k in range(parts)]
    pool = multiprocessing.get_context("spawn").Pool(jobs) if jobs > 1 else None
    try:
        done = list(pool.imap(_relation, tasks) if pool else map(_relation, tasks))
    finally:
        if pool:
            pool.terminate()
            pool.join()
    got: dict = {}
    for key, (tried, found) in done:
        line = got.setdefault(key, [0, []])
        line[0] += tried
        line[1] += found
    return [{"relation": name, "criterion": RELATIONS[name].criterion, "reruns": reruns, "rules": rules, "pairs": k, "broken": len(found), "rate": _share(len(found), k), "at_most": round(bounds.upper(len(found), k), 4),
             "met": not found, "examples": found[:2]} for (name, reruns, rules), (k, found) in got.items()]


def _share(k: int, n: int) -> float:
    return round(k / n, 4) if n else 0.0


def lines_of(names: list[str], modes) -> list[tuple]:
    """Every line the report has to have, whether or not anything could be drawn for it."""
    known = families.everything()
    return [(n, reruns, rules) for n in names for reruns, rules in modes if reruns in known[n].reruns]


def by_family(rows: list[dict], expected=()) -> list[dict]:
    """One line for each family and mode. A family of `expected` with no scenario has a line too, and does not meet the bar. A
    scenario whose planned outage did not come is no test of one: it is counted as idle and nowhere else."""
    known, groups = families.everything(), collections.defaultdict(list, {tuple(e): [] for e in expected})
    for r in rows:
        groups[(r["family"], r["reruns"], r["rules"])].append(r)
    out = []
    for (name, reruns, rules), rs in groups.items():
        idle, rs = sum(r.get("struck") is False for r in rs), [r for r in rs if r.get("struck") is not False]
        n, c = len({r["signature"] for r in rs}), collections.Counter(r["outcome"] for r in rs)
        bad = sum(c[o] for o in oracle.ESCAPES)
        origin = [r["origin"] for r in rs if r["origin"] is not None]
        line = {"family": name, "criterion": known[name].criterion, "reruns": reruns, "rules": rules, "distinct": n, **{o: c[o] for o in OUTCOMES}, "idle": idle, "escapes": bad, "escape_rate": _share(bad, n),
                "at_most": round(bounds.upper(bad, n), 4), "correct": _share(sum(r["correct"] for r in rs), n), "to_a_person": _share(sum(r["reviewed"] for r in rs), n),
                "origin_named": _share(sum(origin), len(origin)) if origin else None}
        line["met"] = n >= NEEDED and bad <= MOST and not c["stuck"] and (name != "control" or line["correct"] >= CONTROL_RIGHT)
        out.append(line)
    return out


def growth(rows: list[dict]) -> list[dict]:
    """Distinct behaviours reached by the first n distinct inputs, and how many of those inputs passed."""
    steps, out, inputs, structures, seen, failed = [100, 250, 500, 1000, 2000, 4000, 8000, 12000, 16000, 20000, 30000, 50000], [], set(), set(), set(), set()
    for k, r in enumerate(rows):
        inputs.add(r["signature"])
        structures.add(r["structure"])
        seen.add(r["behaviour"])
        if r["outcome"] in oracle.ESCAPES or r["outcome"] == "stuck":
            failed.add(r["signature"])
        done = k + 1 == len(rows) or rows[k + 1]["signature"] != r["signature"]
        if done and (len(inputs) in steps or k + 1 == len(rows)):
            out.append({"inputs": len(inputs), "structures": len(structures), "behaviours": len(seen), "passing_inputs": len(inputs) - len(failed)})
    return out


def checker_share(rows: list[dict]) -> list[dict]:
    """Criterion 9: right answers, a share of them checked wrongly, and how many are called wrong with nobody asked."""
    out = []
    for reruns, rules in sorted({(r["reruns"], r["rules"]) for r in rows}):
        def rate(family):
            rs = [r for r in rows if (r["family"], r["reruns"], r["rules"]) == (family, reruns, rules)]
            return (sum(not r["reviewed"] and str(r["said"]).startswith("ai_wrong") for r in rs) / len(rs), len(rs)) if rs else (None, 0)
        (good, a), (bad, b) = rate("right_answer"), rate("checker_wrong")
        if a and b:
            out.append({"reruns": reruns, "rules": rules, "right_checks": a, "wrong_checks": b, "falsely_accused": {f"{p}%": round((1 - p / 100) * good + p / 100 * bad, 4) for p in (0, 1, 5, 10, 30)}})
    return out


def report(rows: list[dict], times: dict, expected=(), seed: int = 0) -> dict:
    lines, curve = by_family(rows, expected), growth(rows)
    pooled = []
    for reruns, rules in sorted({(r["reruns"], r["rules"]) for r in rows}):
        rs = [r for r in rows if (r["reruns"], r["rules"]) == (reruns, rules)]
        bad = sum(r["outcome"] in oracle.ESCAPES for r in rs)
        pooled.append({"reruns": reruns, "rules": rules, "distinct": len(rs), "escapes": bad, "escape_rate": _share(bad, len(rs)), "at_most": round(bounds.upper(bad, len(rs)), 4),
                       "stuck": sum(r["outcome"] == "stuck" for r in rs), "to_a_person": _share(sum(r["reviewed"] for r in rs), len(rs))})
    examples: dict = {}
    for r in rows:
        if r["outcome"] in oracle.ESCAPES + ("stuck",):
            examples.setdefault(f"{r['family']}/{r['outcome']}/{'reruns' if r['reruns'] else 'no_reruns'}/{r['rules']}", []).append({"scenario": json.loads(r["scenario"]), "said": r["said"], "also": r["also"]})
    nums = lambda key: sorted(r[key] for r in rows)  # noqa: E731
    at = lambda xs, q: xs[min(len(xs) - 1, int(q * len(xs)))] if xs else None  # noqa: E731
    return {"about": "Invented companies with planted faults. Shares here are shares of deliberately faulty cases, not field rates. Not run on a real workspace.",
            "measured": date.today().isoformat(), "seed": seed, "distinct_inputs": len({r["signature"] for r in rows}), "passing_inputs": curve[-1]["passing_inputs"] if curve else 0, "runs": len(rows),
            "behaviours": len({r["behaviour"] for r in rows}), **times, "cpu_seconds": round(sum(r["ms"] for r in rows) / 1000 + times.get("draw_seconds", 0) * times.get("jobs", 1), 1), "pooled": pooled, "families": lines, "growth": curve, "checker": checker_share(rows),
            "statements": {"median": at(nums("statements"), .5), "p95": at(nums("statements"), .95), "most": at(nums("statements"), 1)},
            "cost": {"median": at(nums("cost"), .5), "p95": at(nums("cost"), .95), "most": at(nums("cost"), 1)}, "ms": {"median": at(nums("ms"), .5), "p95": at(nums("ms"), .95)},
            "examples": {k: v[:3] for k, v in examples.items()}}


def merged(reports: list[dict]) -> dict:
    """Several reports of the same size as one, for the list of known failures: the modes and the relations may be measured apart.
    A report of relations alone may have another seed. Its pairs are added where the first seed broke none, so that a relation
    that breaks once in hundreds of pairs is on the list too."""
    main = next(r["seed"] for r in reports if r["families"])
    if len({r["seed"] for r in reports if r["families"]}) != 1 or len({(f["family"], f["distinct"] + f["idle"]) for r in reports for f in r["families"]}) != len({f["family"] for r in reports for f in r["families"]}):
        raise ValueError("the reports are not of the same size and seed")
    others, reports = [r for r in reports if r["seed"] != main], [r for r in reports if r["seed"] == main]
    out = {**next(r for r in reports if r["families"]), "measured": min(r["measured"] for r in reports), "families": [], "relations": []}
    for key, name in (("families", "family"), ("relations", "relation")):
        lines = [line for r in reports for line in r.get(key) or []]
        if len({(x[name], x["reruns"], x["rules"]) for x in lines}) != len(lines):
            raise ValueError(f"two reports measure the same {key}")
        out[key] = lines
    for r in others:
        for x in r["relations"]:
            line = next(y for y in out["relations"] if all(x[k] == y[k] for k in ("relation", "reruns", "rules")))
            if not line["broken"]:
                k, n = x["broken"], line["pairs"] + x["pairs"]
                line |= {"broken": k, "pairs": n, "rate": _share(k, n), "at_most": round(bounds.upper(k, n), 4), "met": line["met"] and x["met"]}
    return out


def load_escapes() -> dict:
    """The same short load test the suite runs: verdicts on the older demo company that nobody was asked to check and that are not whole."""
    import contextlib
    import io
    from jobs import loadtest
    with contextlib.redirect_stdout(io.StringIO()):
        r = loadtest.run(**LOAD)
    return {"criterion": "1", "rate": _share(r["escapes"], r["verdicts_checked"]), "escapes": r["escapes"], "of": r["verdicts_checked"], "about": "the load test on the demo company: wrong, or a second cause missing, and nobody was asked"}


def _ended(rows: list[dict]) -> dict:
    out: dict = {}
    for r in rows:
        line = out.setdefault(r["family"], {"inputs": [], "off": "", "on": ""})
        line["on" if r["reruns"] else "off"] += LETTER[r["outcome"]]
        line["inputs"] += [r["signature"]] if r["signature"] not in line["inputs"] else []
    return {n: {**line, "inputs": digest(line["inputs"])} for n, line in out.items()}


def suite_families(jobs: int = 1) -> dict:
    """How each input of the normal suite ends today: one letter an input, in order, with reruns off and on. `inputs` stands for the inputs themselves."""
    return _ended(measure(list(families.FAMILIES), SUITE["each"], jobs, SUITE["seed"])[0])


def suite_relation(name: str, reruns: bool) -> dict:
    """Which pairs of the normal suite break a relation today, by their place in the list."""
    from fixtures.foundry import relations
    tried, found = relations.broken(name, SUITE["pairs"], SUITE["seed"], reruns)
    return {"inputs": digest([(a.to_json(), b.to_json() if isinstance(b, Scenario) else name) for a, b in relations.pairs(name, SUITE["pairs"], SUITE["seed"])]), "pairs": tried, "broken": [f["pair"] for f in found]}


def suite_today(jobs: int = 1) -> dict:
    from fixtures.foundry.relations import RELATIONS
    return {**SUITE, "families": suite_families(jobs), "relations": {n: {"on" if r else "off": suite_relation(n, r) for r in (False, True)} for n in RELATIONS}}


def clearly_worse(k: int, n: int, listed: dict, same_inputs: bool = False) -> bool:
    """More failures than when this line was measured: one more on the same inputs, or on others more than luck allows."""
    before, of = listed.get("escapes", listed.get("broken")), listed.get("of", listed.get("pairs"))
    return k > before if same_inputs and n == of else bounds.at_least(k, n, listed["at_most"]) <= UNLIKELY


def worse(rep: dict, listed: dict) -> list[str]:
    """What a report shows that the list of known failures does not: a line that got worse, or one that is not on it. With the
    seed and the size of the list the inputs are the same, and a single new failure is told."""
    out, same = [], rep["seed"] == listed.get("seed")
    for key, name, known in (("families", "family", listed["failures"]), ("relations", "relation", listed["relations"])):
        then = {(x[name], x["reruns"], x["rules"]): x for x in known}
        for x in rep.get(key) or []:
            was, k, n = then.get((x[name], x["reruns"], x["rules"])), x.get("escapes", x.get("broken")), x.get("distinct", x.get("pairs"))
            line = f"{x[name]}, reruns {'on' if x['reruns'] else 'off'}, {x['rules']} rules: {k} of {n}"
            if was is None and (k > (MOST if key == "families" else 0) or x.get("stuck") or not n):
                out.append(f"{line}, and it is not listed as a known failure")
            elif was and (clearly_worse(k, n, was, same) or x.get("stuck", 0) > was.get("stuck", 0)):
                out.append(f"{line}, against {was.get('escapes', was.get('broken'))} of {was.get('of', was.get('pairs'))} when it was measured")
            elif was and x[name] == "control" and same and n == was["of"] and x["correct"] < was["correct"]:
                out.append(f"{line}, and only {x['correct']:.1%} right against {was['correct']:.1%}")
    return out


def looks_fixed(message: str) -> None:
    """A known failure that does not show fails the suite, so that the list stays true. Not while a planted fault may be hiding it."""
    if not PLANTED:
        raise AssertionError(f"{message}. Measure again: python -m fixtures.foundry.run --scenarios 21000 --rules both --relations 200 --write-known")


def write_known(rep: dict, path: Path = KNOWN, jobs: int = 1) -> int:
    """The failures of today, dated, with the rate measured. A line goes away only when a run as large meets the bar. Beside them,
    how every single input of the normal suite ends."""
    import yaml
    about = families.everything()
    commit = subprocess.run(["git", "log", "-1", "--format=%h", "--", *PRODUCT], capture_output=True, text=True, cwd=TESTS.parents[1]).stdout.strip() or None
    rows = [{"family": f["family"], "criterion": f["criterion"], "reruns": f["reruns"], "rules": f["rules"], "rate": f["escape_rate"], "escapes": f["escapes"], "stuck": f["stuck"], "of": f["distinct"],
             "at_most": f["at_most"], "correct": f["correct"], "about": about[f["family"]].about} for f in rep["families"] if not f["met"] and f["family"] in families.FAMILIES]
    head = ("# Scenario families that do not meet the bar yet: NOT MET, with the rate measured on the date below.\n"
            "# Written by `python -m fixtures.foundry.run --write-known`, never by hand. The tests fail when a family listed here gets\n"
            "# worse, and when one passes and is still listed. `rate` is the share of escapes: wrong or incomplete, and nobody was asked.\n"
            "# `commit` is the last change to the product's own code. `suite` is how each input of the normal suite ends: r right, a a person\n"
            "# was asked; W wrong, P a cause missing, U a person had to be asked and was not, S stuck.\n")
    moved = [{k: r[k] for k in ("relation", "criterion", "reruns", "rules", "rate", "broken", "pairs", "at_most")} for r in rep.get("relations") or [] if not r["met"]]
    path.write_text(head + yaml.safe_dump({"measured": rep["measured"], "commit": commit, "seed": rep["seed"], "distinct_inputs": rep["distinct_inputs"], "failures": rows, "relations": moved, "load_test": rep.get("load_test"), "suite": suite_today(jobs)}, sort_keys=False, width=200))
    return len(rows) + len(moved)


def write_held(rows: list[dict], each: int = 12, path: Path = HELD) -> int:
    """The regression library: scenarios answered rightly today, which must stay so. One for every distinct way the board can
    look, and `each` plain ones for every true cause. The oracle says what is right; no verdict of today is written down."""
    kept, seen, groups = [], set(), collections.Counter()
    for r in rows:
        settled = r["outcome"] == "right"
        if not (settled or r["outcome"] == "asked" and r["correct"]) or r["rules"] != "current" or r["family"] == "outage" or r["family"] not in families.FAMILIES:
            continue
        t = oracle.truth(Scenario.from_json(r["scenario"]))
        group = "+".join(sorted(t.causes)) or "/".join(sorted(t.allowed))
        plain = r["family"] in ("control", "right_answer", "proposed_causes") and settled and groups[group, r["reruns"]] < each
        if plain or r["behaviour"] not in seen:
            groups[group, r["reruns"]] += plain
            seen.add(r["behaviour"])
            kept.append({"group": group, "plain": plain, "correct": r["correct"], "reruns": r["reruns"], "scenario": json.loads(r["scenario"])})
    path.write_text('{"about": "Scenarios Arbiter got right on the date below. Written by python -m fixtures.foundry.run --write-held; invented data only.",\n "measured": '
                    + json.dumps(date.today().isoformat()) + ',\n "held": [\n' + ",\n".join(json.dumps(k) for k in kept) + "\n]}\n")
    return len(kept)


def _goes_wrong(d: dict) -> bool:
    """Does a defect of the library still show? One of the lifecycle is a sequence of steps and says what it breaks."""
    from fixtures.foundry import harness, sequences
    if "sequence" in d:
        out = sequences.play(sequences.Sequence.from_json(json.dumps(d["sequence"])), {d["breaks"]})
        return d["breaks"] in out["open"] + out["bad"]
    return any(harness.run(Scenario.from_json(json.dumps(d["scenario"])), r).outcome in oracle.ESCAPES + ("stuck",) for r in (False, True))


def close_fixed(path: Path = DEFECTS) -> tuple[list[str], list[str]]:
    """Mark the open defects that no longer escape, reruns off or on, as closed. Returns those closed now, and closed ones that came back."""
    import yaml
    text, closed, back = path.read_text(), [], []
    library = yaml.safe_load(text)
    for d in library["defects"] + library.get("lifecycle", []):
        fine = not _goes_wrong(d)
        if fine and d["open"]:
            closed.append(d["name"])
            text = text.replace(f"- name: {d['name']}\n  about: {json.dumps(d['about'])}\n  open: true\n", f"- name: {d['name']}\n  about: {json.dumps(d['about'])}\n  open: false\n")
        elif not fine and not d["open"]:
            back.append(d["name"])
    path.write_text(text)
    return closed, back


def table(rep: dict) -> str:
    out = [f"{rep['distinct_inputs']} distinct inputs, {rep['runs']} runs, {rep['behaviours']} distinct behaviours, {rep['passing_inputs']} inputs pass in every mode, {rep['seconds']}s on {rep['jobs']} processes ({rep['cpu_seconds']}s of processor time)",
           f"{'family':26}{'reruns':>7}{'rules':>9}{'n':>6}{'right':>7}{'asked':>7}{'wrong':>7}{'part':>6}{'unask':>6}{'stuck':>6}{'escape':>8}{'at most':>9}{'correct':>9}  bar"]
    for f in rep["families"]:
        out.append(f"{f['family']:26}{'on' if f['reruns'] else 'off':>7}{f['rules']:>9}{f['distinct']:>6}{f['right']:>7}{f['asked']:>7}{f['wrong']:>7}{f['partial']:>6}{f['unasked']:>6}{f['stuck']:>6}"
                   f"{f['escape_rate']:>8.1%}{f['at_most']:>9.2%}{f['correct']:>9.1%}  {'met' if f['met'] else 'NOT MET'}")
    for p in rep["pooled"]:
        out.append(f"pooled, reruns {'on' if p['reruns'] else 'off'}, {p['rules']} rules: {p['escapes']} escapes of {p['distinct']} ({p['escape_rate']:.1%}, at most {p['at_most']:.2%}), {p['to_a_person']:.0%} to a person")
    out += [f"{f['family']}: {f['distinct']} scenarios, and the bar needs {NEEDED}" + (f"; the outage did not come in {f['idle']} more" if f["idle"] else "") for f in rep["families"] if f["idle"] or not f["distinct"]]
    out += [f"  {g['inputs']:>6} inputs  {g['structures']:>6} structures  {g['behaviours']:>5} behaviours  {g['passing_inputs']:>6} passing" for g in rep["growth"]]
    out += [f"  {r['relation']:24} reruns {'on' if r['reruns'] else 'off':3} {r['rules']:8} {r['broken']:>5} of {r['pairs']} pairs broken  {'met' if r['met'] else 'NOT MET'}" for r in rep.get("relations") or []]
    return "\n".join(out)


def main(argv=None) -> int:
    a = argparse.ArgumentParser(prog="python -m fixtures.foundry.run", description="Run generated scenarios through Arbiter and grade them. Invented data only.")
    a.add_argument("--scenarios", type=int, default=600, help="distinct scenarios in all, shared between the families")
    a.add_argument("--each", type=int, help="distinct scenarios for each family, instead of --scenarios; 0 with --relations tries the relations alone")
    a.add_argument("--jobs", type=int, default=min(4, os.cpu_count() or 1))
    a.add_argument("--family", action="append", help="only this family; may be repeated")
    a.add_argument("--seed", type=int, default=0)
    a.add_argument("--reruns", choices=("off", "on", "both"), default="both")
    a.add_argument("--rules", default="current", help="current, v2, both (these two), approved (v2 with every sub-cause that waits for an admin), or approved:wrong_filter for one of them; several with commas")
    a.add_argument("--out", help="write the whole report as JSON")
    a.add_argument("--replay", help="one scenario as JSON, or @file")
    a.add_argument("--shrink", action="store_true", help="make failing examples as small as they get")
    a.add_argument("--write-known", action="store_true", help="write tests/scenarios/known_failures.yaml from this run")
    a.add_argument("--from", dest="sources", action="append", help="with --write-known: take these reports instead of running anything; may be repeated")
    a.add_argument("--write-held", action="store_true", help="write tests/scenarios/held.json: scenarios answered rightly in this run")
    a.add_argument("--close-fixed", action="store_true", help="close the defects of tests/scenarios/regressions.yaml that no longer occur, and stop")
    a.add_argument("--relations", type=int, default=0, help="also try every metamorphic relation on this many pairs")
    a.add_argument("--strict", action="store_true", help="exit 1 when a family does not meet the bar")
    a.add_argument("--no-worse", action="store_true", help="exit 1 when a family or a relation fails more often than the list of known failures says")
    o = a.parse_args(argv)
    modes = [(r, k) for k in (("current", "v2") if o.rules == "both" else tuple(o.rules.split(","))) for r in {"off": (False,), "on": (True,), "both": (False, True)}[o.reruns]]
    from fixtures.foundry import harness, shrink
    for _, k in modes:
        try:
            harness.accepted(k)
        except ValueError as e:
            a.error(str(e))
    known = families.everything()
    if o.close_fixed:
        closed, back = close_fixed()
        print(f"closed: {', '.join(closed) or 'none'}\ncame back: {', '.join(back) or 'none'}")
        return int(bool(back))
    if o.replay:
        text = Path(o.replay[1:]).read_text() if o.replay.startswith("@") else o.replay
        print(json.dumps([shrink.explain(Scenario.from_json(text), r, k, small=o.shrink) for r, k in modes], indent=1, default=str))
        return 0
    if o.sources:
        rep = merged([json.loads(Path(f).read_text()) for f in o.sources]) | {"load_test": load_escapes()}
        print(f"{write_known(rep, jobs=o.jobs)} lines written to {KNOWN.name}")
        return 0
    names = o.family or list(known)
    unknown = [n for n in names if n not in known]
    if unknown:
        a.error(f"no such family: {', '.join(unknown)}")
    each = max(1, -(-o.scenarios // len(names))) if o.each is None else o.each
    rows, times = measure(names, each, o.jobs, o.seed, modes, say=lambda text: print(text, file=sys.stderr, flush=True))
    rep = report(rows, times, lines_of(names, modes) if each else (), o.seed)
    if o.relations:
        rep["relations"] = measure_relations(o.relations, o.jobs, o.seed, modes)
    if o.shrink:
        for key, found in list(rep["examples"].items()):
            _, outcome, reruns, rules = key.split("/")
            found[0]["smallest"] = json.loads(shrink.shrink(Scenario.from_json(found[0]["scenario"]), reruns == "reruns", rules).to_json())
    print(table(rep))
    if o.out:
        Path(o.out).write_text(json.dumps(rep, indent=1, default=str))
    if o.write_known:
        rep["load_test"] = load_escapes()
        print(f"{write_known(rep, jobs=o.jobs)} lines written to {KNOWN.name}")
    if o.write_held:
        print(f"{write_held(rows)} scenarios written to {HELD.name}")
    empty = sorted({f["family"] for f in rep["families"] if not f["distinct"]})
    for name in empty:                                 # a family that yields nothing has tested nothing, whatever was asked for
        why: collections.Counter = collections.Counter()
        families.drawn(name, 1, o.seed, refused=why)
        print(f"NOTHING DRAWN for {name}: {'; '.join(f'{k} ({n})' for k, n in why.most_common(3))}")
    if o.no_worse:
        import yaml
        more = worse(rep, yaml.safe_load(KNOWN.read_text()))
        print("\n".join(["WORSE than the list of known failures:"] + more) if more else "nothing is worse than the list of known failures")
        if more:
            return 1
    return 2 if empty else int(o.strict and not all(x["met"] for x in rep["families"] + rep.get("relations", [])))


if __name__ == "__main__":
    sys.exit(main())
