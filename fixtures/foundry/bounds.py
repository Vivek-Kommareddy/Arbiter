"""Exact one-sided binomial bounds, written here so that no measurement of the product rests on the product's own statistics."""
from __future__ import annotations

from math import exp, lgamma, log


def _cdf(k: int, n: int, p: float) -> float:
    """The chance of `k` or fewer of `n`."""
    if p <= 0 or k >= n:
        return 1.0
    if p >= 1:
        return 0.0
    a, b, total = log(p), log(1 - p), 0.0
    for i in range(k + 1):
        total += exp(lgamma(n + 1) - lgamma(i + 1) - lgamma(n - i + 1) + i * a + (n - i) * b)
    return min(1.0, total)


def at_least(k: int, n: int, p: float) -> float:
    """The chance of `k` or more of `n` when the true rate is `p`."""
    return 1.0 if k <= 0 else 1.0 if p >= 1 else 1 - _cdf(k - 1, n, p)


def upper(k: int, n: int, alpha: float = 0.05) -> float:
    """The highest true rate that still gives `k` or fewer of `n` with chance `alpha`."""
    if n == 0 or k >= n:
        return 1.0
    low, high = k / n, 1.0
    for _ in range(60):
        mid = (low + high) / 2
        low, high = (mid, high) if _cdf(k, n, mid) > alpha else (low, mid)
    return high


def lower(k: int, n: int, alpha: float = 0.05) -> float:
    return 0.0 if n == 0 else 1 - upper(n - k, n, alpha)
