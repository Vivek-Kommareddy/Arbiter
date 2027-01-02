"""What the code falls back on when a setting is missing is what the configuration file says, or nothing at all, and a setting read without
a fallback is in that file. In this folder because it has to run for every change of the product: no test can run a fallback that the shipped configuration never lets happen."""
import ast

from core.config import Config
from jobs import suite

NOTHING = (0, "", [], {}, None, False, "test")


def _fallbacks():
    for name in suite.product_files():
        for c in ast.walk(ast.parse((suite.ROOT / name).read_text())):
            if isinstance(c, ast.Call) and isinstance(c.func, ast.Attribute) and c.func.attr in ("get", "threshold") and len(c.args) == 2 and isinstance(c.args[0], ast.Constant) and isinstance(c.args[0].value, str):
                key = f"thresholds.{c.args[0].value}" if c.func.attr == "threshold" else c.args[0].value
                try:
                    yield f"{name}:{c.lineno}", key, ast.literal_eval(c.args[1])
                except ValueError:          # worked out, not written
                    pass


def _without():
    """Every setting that is read with no fallback written beside it: the file as it ships has to have it."""
    for name in suite.product_files():
        for c in ast.walk(ast.parse((suite.ROOT / name).read_text())):
            if isinstance(c, ast.Call) and isinstance(c.func, ast.Attribute) and c.func.attr in ("setting", "nonzero", "threshold") and len(c.args) == 1 and isinstance(c.args[0], ast.Constant) and isinstance(c.args[0].value, str):
                yield f"{name}:{c.lineno}", f"thresholds.{c.args[0].value}" if c.func.attr == "threshold" else c.args[0].value


def test_a_fallback_says_what_the_configuration_says():
    cfg, unknown, seen = Config.load(), object(), 0
    wrong = []
    for where, key, value in _fallbacks():
        have = cfg.get(key, unknown) if "." in key else unknown
        seen += have is not unknown
        if have is not unknown and value != have and value not in NOTHING:
            wrong.append(f"{where} {key}: {value!r} in the code, {have!r} in config/arbiter.yaml")
    read = list(_without())
    wrong += [f"{where} {key}: read without a fallback, and not in config/arbiter.yaml" for where, key in read if cfg.get(key) is None]
    assert not wrong and seen + len(read) > 120, (wrong, seen, len(read))
