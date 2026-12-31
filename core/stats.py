"""The statistics behind a claim that something changed. Standard library only.

NOT BUILT YET. Each answer is the widest one: nothing is known, so nothing may be claimed from it.
"""
from __future__ import annotations

INCONCLUSIVE = "inconclusive"


def binom_interval(hits: int, n: int, alpha: float = 0.05) -> tuple[float, float]:
    """The range a true rate may lie in after `hits` of `n`."""
    return 0.0, 1.0


def beta_compare(a: tuple[int, int], b: tuple[int, int], min_effect: float = 0.1) -> dict:
    """Is rate `b` better than rate `a` by at least `min_effect`? Each is (hits, n). verdict: better, worse or inconclusive."""
    return {"verdict": INCONCLUSIVE, "low": -1.0, "high": 1.0}


def split_test(ratings: list[tuple[str, int]]) -> dict:
    """Do ratings, as (team, +1 or -1), divide along team lines more than chance would? verdict: split, none or inconclusive."""
    return {"verdict": INCONCLUSIVE, "p_value": 1.0}


def benjamini_hochberg(p_values: list[float], alpha: float = 0.05) -> list[bool]:
    """Which of many tests still count once their number is allowed for."""
    return [False] * len(p_values)
