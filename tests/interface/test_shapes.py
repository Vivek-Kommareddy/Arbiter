"""What the app sends is what the interface expects: every address, as every role, held against src/shapes.json."""
import json

from interface import shapes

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


def test_a_changed_answer_is_noticed():
    shape = {"cases": [{"id": "s", "n": "n", "note?": "s"}], "by": {"*": "n"}, "one": {"a": "b", "": None}}
    good = {"cases": [{"id": "x", "n": None}], "by": {"z": 1}, "one": None}
    assert shapes.fits(shape, good) == []
    for bad in ({**good, "cases": {}}, {**good, "cases": None}, {**good, "cases": [{"id": 1, "n": 2}]}, {**good, "cases": [{"id": "x"}]}, {**good, "by": {"z": "1"}}, {**good, "one": {}}, {"cases": [], "by": {}}, {**good, "cases": [{"id": "x", "n": 1, "note": 4}]}, [], None):
        assert shapes.fits(shape, bad), bad
