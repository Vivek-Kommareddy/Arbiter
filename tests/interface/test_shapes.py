"""What the app sends is what the interface expects: every address, as every role, held against src/shapes.json."""
import copy
import json
import os
import random
import shutil
import subprocess

import pytest

from interface import shapes
from product import stores as made

KNOWN = json.loads(shapes.FILE.read_text())


def test_every_answer_has_the_shape_the_interface_expects():
    """On an empty workspace and on one with held, decided and sent cases. Prints how many answers that were."""
    wrong, n, routes = [], 0, set()
    for s in shapes.worlds():
        ask, done = shapes.asked(s)
        try:
            for route, path, role in shapes.answers(ask, s):
                status, body = ask(path, role)
                if status == 200:
                    n, _ = n + 1, routes.add(route)
                    wrong += [f"{path} as {role}{e}" for e in shapes.fits(KNOWN[route], body)]
        finally:
            done()
    assert not wrong, "\n".join(wrong[:20]) + "\nIf the change is meant, write the file anew (see shapes.py)."
    assert routes == set(KNOWN), routes ^ set(KNOWN)
    print(f"\n{n} answers of {len(routes)} addresses")


def test_workspaces_the_file_was_not_learned_from_are_read_whole():
    """The file is only as good as what it has seen, so here it meets what it has not: made-up workspaces of other sizes, and one
    investigated question of each family the learning never reads. What is null or missing in one of these and was there in every
    world above is a part that the page would call unreadable. ARBITER_DEEP=1 reads more of both."""
    deep = os.environ.get("ARBITER_DEEP") == "1"
    wrong, n = [], 0

    def read(s, what):
        nonlocal n
        ask, done = shapes.asked(s)
        try:
            for route, path, role in shapes.answers(ask, s) if what == "made up" else ((r, p, role) for c in s.select("cases") for role in ("admin", "approver") for r, p in (
                    ("/cases/:id", f"/cases/{c['case_id']}"), ("/cases/:id/investigation", f"/cases/{c['case_id']}/investigation"), ("/overview", "/overview"), ("/desk/items", "/desk/items"))):
                status, body = ask(path, role)
                if status == 200:
                    n += 1
                    wrong.extend(f"{what}, {path} as {role}{e}" for e in shapes.fits(KNOWN[route], body))
        finally:
            done()

    for seed in range(40 if deep else 2):
        s, r = made.empty(), random.Random(900 + seed)
        made.fill(s, r.choice((1, 4, 25)), r)
        read(s, "made up")
    for name, _, s in made.scenarios(6 if deep else 1, 515):
        read(s, name)
    assert not wrong, f"{len(wrong)} parts of {n} answers:\n" + "\n".join(wrong[:20])
    print(f"\n{n} answers of workspaces the file was not learned from")


def test_what_goes_wrong_only_once_was_seen():
    """The two places where a guess had stood for knowledge, and the states in which they are filled."""
    alert, suspended = KNOWN["/ops/records"]["seals"]["alert"], KNOWN["/approval-modes"]["types"][0]["suspended"]
    assert set(alert) == {"message", "time", ""} and set(suspended) == {"at", "reason", "subject", ""}
    now = KNOWN["/board"]["live"]["now"][0]
    assert isinstance(now, dict) and {"case_id", "agents"} <= {k.removesuffix("?") for k in now}


def test_a_changed_answer_is_noticed():
    shape = {"cases": [{"id": "s", "n": "n", "note?": "s"}], "by": {"*": "n"}, "one": {"a": "b", "": None}}
    good = {"cases": [{"id": "x", "n": None}], "by": {"z": 1}, "one": None}
    assert shapes.fits(shape, good) == []
    for bad in ({**good, "cases": {}}, {**good, "cases": None}, {**good, "cases": [{"id": 1, "n": 2}]}, {**good, "cases": [{"id": "x"}]}, {**good, "by": {"z": "1"}}, {**good, "one": {}}, {"cases": [], "by": {}}, {**good, "cases": [{"id": "x", "n": 1, "note": 4}]}, [], None):
        assert shapes.fits(shape, bad), bad


def _good(shape):
    """One answer that fits: a list holds two things, a map one, and every key is there."""
    if isinstance(shape, str):
        return {"s": "text", "n": 7, "b": True, "x": "any"}[shape]
    if isinstance(shape, list):
        return [_good(shape[0]), _good(shape[0])]
    return {"key": _good(shape["*"])} if "*" in shape else {k.removesuffix("?"): _good(x) for k, x in shape.items() if k}


def _places(shape, at=()):
    """Every place of an answer with what should stand there. "x" may be anything, so nothing is wrong there."""
    if shape == "x":
        return
    yield at, shape
    if isinstance(shape, list):
        yield from _places(shape[0], (*at, 1))
    elif isinstance(shape, dict):
        for k, x in shape.items():
            if k:
                yield from _places(x, (*at, "key" if k == "*" else k.removesuffix("?")))


def _with(body, at, v):
    body = copy.deepcopy(body)
    here = body
    for k in at[:-1]:
        here = here[k]
    here[at[-1]] = v
    return body


@pytest.mark.skipif(not shutil.which("node"), reason="needs node, which the interface is built with")
def test_one_wrong_part_is_named_and_the_rest_stands(tmp_path):
    """The check of the client itself, run as it is written: at every place of every answer, something of each other kind. What comes
    back fits, the part is named, nothing else changed, and a figure that could not be read is unknown, not nought."""
    (tmp_path / "shapes.ts").write_text((shapes.FILE.parent / "shapes.ts").read_text().replace('import known from "./shapes.json";', f"const known = {shapes.FILE.read_text()};"))
    (tmp_path / "run.mjs").write_text('import { fit } from "./shapes.ts"; import { readFileSync } from "node:fs";\n'
                                      'console.log(JSON.stringify(JSON.parse(readFileSync(process.argv[2])).map(([p, b]) => fit(p, b))));')
    asked, want = [], []
    for route, shape in KNOWN.items():
        good = _good(shape)
        asked.append([route, good]), want.append((route, None, None, good))
        for at, s in _places(shape):
            kind = "list" if isinstance(s, list) else "object" if isinstance(s, dict) else s
            for name, v in {"s": "text", "n": 7, "b": True, "list": ["wrong"], "object": {"wrong": {}}}.items() if at else ():
                if name != kind:
                    asked.append([route, _with(good, at, v)]), want.append((route, at, s, good))
        for k, x in shape.items():          # and a part that did not come at all: named too, where it had to come
            if k != "*" and k and len(good) > 2:
                name = k.removesuffix("?")
                asked.append([route, {n: v for n, v in good.items() if n != name}]), want.append((route, () if name != k else (name,), None, {n: v for n, v in good.items() if name == k or n != name}))
    (tmp_path / "in.json").write_text(json.dumps(asked))
    run = subprocess.run(["node", "--experimental-strip-types", "--no-warnings", str(tmp_path / "run.mjs"), str(tmp_path / "in.json")], capture_output=True, text=True)
    if "bad option" in run.stderr:
        pytest.skip("this node cannot read typescript")
    assert run.returncode == 0, run.stderr[-500:]
    for (route, at, s, good), got in zip(want, json.loads(run.stdout), strict=True):
        assert got and shapes.fits(KNOWN[route], got["data"]) == [], (route, at, shapes.fits(KNOWN[route], (got or {}).get("data")))
        assert got["lost"] == ([at[0]] if at else []), (route, at, got["lost"])
        assert {k: v for k, v in got["data"].items() if not at or k != at[0]} == {k: v for k, v in good.items() if not at or k != at[0]}, (route, at)
        if s == "n" and at[-1] not in ("page", "pages", "page_size", "total") and 1 not in at:
            here = got["data"]
            for k in at:
                here = here[k]
            assert here is None, (route, at, here)
    print(f"\n{len(want)} answers, {sum(bool(w[1]) for w in want)} of them wrong in one place")
