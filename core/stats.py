"""The statistics behind a claim that something changed. Standard library only.

Two rules hold everywhere. Ranges for one rate and all tests are exact; the range for a difference is built from two
exact ones, and its worst case is measured. With few observations the answer is `inconclusive`, never a guess. And no
observation is not good news: a rate over nothing lies anywhere between 0 and 1. The measured error rates and the power are in docs/statistics.md.

`alpha` is the accepted rate of false statements. An interval at alpha is meant to miss the truth at most that often,
split evenly between its two ends.
"""
from __future__ import annotations

import math
import random
from collections import defaultdict
from functools import lru_cache

INCONCLUSIVE = "inconclusive"
TEAM_MIN = 3            # a team with fewer ratings than this says nothing about the team
SPLIT_GAP = 0.5         # teams are split when their approval rates lie at least this far apart, one above and one below half
SHUFFLES = 4000         # random relabellings, when there are too many to list them all
_TINY = 1e-300


# ---- the beta distribution, which every exact interval for a rate comes from ----------------------
def _fraction(x: float, a: float, b: float) -> float:
    c, d = 1.0, 1 / _safe(1 - (a + b) * x / (a + 1))
    h = d
    for m in range(1, 2000):
        for t in (m * (b - m) * x / ((a + 2 * m - 1) * (a + 2 * m)), -(a + m) * (a + b + m) * x / ((a + 2 * m) * (a + 2 * m + 1))):
            d, c = 1 / _safe(1 + t * d), _safe(1 + t / c)
            h *= d * c
        if abs(d * c - 1) < 1e-12:
            break
    return h


def _safe(v: float) -> float:
    return v if abs(v) > _TINY else _TINY


def beta_cdf(x: float, a: float, b: float) -> float:
    """The chance that a Beta(a, b) value is at most x."""
    if x <= 0 or x >= 1:
        return 0.0 if x <= 0 else 1.0
    front = math.exp(math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x) + b * math.log1p(-x))
    return front * _fraction(x, a, b) / a if x < (a + 1) / (a + b + 2) else 1 - front * _fraction(1 - x, b, a) / b


@lru_cache(maxsize=100_000)
def beta_quantile(q: float, a: float, b: float) -> float:
    low, high = 0.0, 1.0
    for _ in range(44):
        mid = (low + high) / 2
        low, high = (mid, high) if beta_cdf(mid, a, b) < q else (low, mid)
    return (low + high) / 2


# ---- one rate ------------------------------------------------------------------------------------
def binom_interval(hits: float, n: float, alpha: float = 0.05) -> tuple[float, float]:
    """The range a true rate may lie in after `hits` of `n` (Clopper and Pearson). With nothing seen it is 0 to 1."""
    if n <= 0:
        return 0.0, 1.0
    if not 0 <= hits <= n:
        raise ValueError("hits must lie between 0 and n")
    return (0.0 if hits <= 0 else beta_quantile(alpha / 2, hits, n - hits + 1), 1.0 if hits >= n else beta_quantile(1 - alpha / 2, hits + 1, n - hits))


def upper(hits: float, n: float, alpha: float = 0.05) -> float:
    """The highest true rate that `hits` of `n` leaves possible: a one-sided bound, wrong at most `alpha` of the time."""
    return binom_interval(hits, n, 2 * alpha)[1]


def lower(hits: float, n: float, alpha: float = 0.05) -> float:
    return binom_interval(hits, n, 2 * alpha)[0]


def needed(limit: float, hits: int = 0, alpha: float = 0.05) -> int:
    """How many observations, `hits` of them bad, it takes before the one-sided upper bound falls to `limit`."""
    if limit <= 0:
        raise ValueError("a limit of zero can never be shown")
    n, step = max(1, hits), 1
    while upper(hits, n + step, alpha) > limit:
        n, step = n + step, step * 2
    while step >= 1:
        if upper(hits, n + step, alpha) > limit:
            n += step
        step //= 2
    return n + 1 if upper(hits, n, alpha) > limit else n


# ---- two rates -----------------------------------------------------------------------------------
def difference(a: tuple[int, int], b: tuple[int, int], alpha: float = 0.05) -> tuple[float, float]:
    """The range for rate `b` minus rate `a`, built from the exact range of each (the square-and-add method)."""
    if a[1] <= 0 or b[1] <= 0:
        return -1.0, 1.0
    pa, pb = a[0] / a[1], b[0] / b[1]
    (la, ua), (lb, ub) = binom_interval(*a, alpha), binom_interval(*b, alpha)
    return max(-1.0, pb - pa - math.hypot(pb - lb, ua - pa)), min(1.0, pb - pa + math.hypot(ub - pb, pa - la))


def beta_compare(a: tuple[int, int], b: tuple[int, int], min_effect: float = 0.1, alpha: float = 0.05) -> dict:
    """Is rate `b` better (higher) than rate `a`? Each is (hits, n). verdict: better, worse or inconclusive.

    A change is called only when the whole range lies on one side of zero and the measured change is at least `min_effect`."""
    low, high = difference(a, b, alpha)
    change = b[0] / b[1] - a[0] / a[1] if a[1] and b[1] else 0.0
    verdict = "better" if low > 0 and change >= min_effect else "worse" if high < 0 and change <= -min_effect else INCONCLUSIVE
    return {"verdict": verdict, "change": round(change, 4), "low": round(low, 4), "high": round(high, 4)}


def _log_ways(good: int, bad: int, drawn: int) -> tuple[int, list[float]]:
    """(smallest, log of the number of ways) for how many good ones are among `drawn` from good + bad."""
    lo, hi = max(0, drawn - bad), min(drawn, good)
    return lo, [_log_choose(good, k) + _log_choose(bad, drawn - k) for k in range(lo, hi + 1)]


def _shares(logs: list[float]) -> list[float]:
    """Weights given as logs, as shares of their sum. The largest is taken off first, so they never all round to zero."""
    top = max(logs)
    weights = [math.exp(v - top) for v in logs]
    total = sum(weights)
    return [w / total for w in weights]


@lru_cache(maxsize=50_000)
def _hypergeometric(good: int, bad: int, drawn: int) -> tuple[int, tuple[float, ...]]:
    lo, logs = _log_ways(good, bad, drawn)
    return lo, tuple(_shares(logs))


def _log_choose(n: int, k: int) -> float:
    return math.lgamma(n + 1) - math.lgamma(k + 1) - math.lgamma(n - k + 1)


def rose(before: tuple[int, int], after: tuple[int, int]) -> float:
    """The chance of an `after` rate at least this much higher when nothing changed (Fisher's exact test, one-sided)."""
    return rose_together([(before, after)])


def rose_together(pairs: list[tuple[tuple[int, int], tuple[int, int]]]) -> float:
    """The same over several questions at once, each with its own base rate: ((hits, n) before, (hits, n) after) for each.
    Only runs of the same question are compared with each other, so easy and hard questions can be mixed freely."""
    base, dist, seen = 0, (1.0,), 0
    for (kb, nb), (ka, na) in pairs:
        if nb <= 0 or na <= 0:
            continue
        lo, p = _hypergeometric(ka + kb, na + nb - ka - kb, na)
        joint = [0.0] * (len(dist) + len(p) - 1)
        for i, x in enumerate(dist):
            for j, y in enumerate(p):
                joint[i + j] += x * y
        base, dist, seen = base + lo, tuple(joint), seen + ka
    return min(1.0, sum(dist[max(0, seen - base):]))


def rose_more(one: tuple[tuple[int, int], tuple[int, int]], rest: tuple[tuple[int, int], tuple[int, int]]) -> float:
    """The chance that `one` rose this much more than `rest` when both moved by the same odds (Zelen's exact test, one-sided)."""
    (kb, nb), (ka, na) = one
    (rb, mb), (ra, ma) = rest
    if min(nb, na, mb, ma) <= 0:
        return 1.0
    lo, p = _log_ways(ka + kb, na + nb - ka - kb, na)
    lo2, q = _log_ways(ra + rb, ma + mb - ra - rb, ma)
    total = ka + ra
    ways = {lo + i: x + q[total - lo - i - lo2] for i, x in enumerate(p) if 0 <= total - lo - i - lo2 < len(q)}
    return min(1.0, sum(w for x, w in zip(ways, _shares(list(ways.values()))) if x >= ka))


def rose_beyond(one: tuple[tuple[int, int], tuple[int, int]], rest: tuple[tuple[int, int], tuple[int, int]], alpha: float = 1.0) -> float:
    """The same question when nobody knows by which rule `rest` moved. A shared cause can change every rate by the same odds,
    multiply all failures, spoil the same share of the good answers, or add the same number of points. Where the
    rates differ to begin with, each of these looks like an unequal move on the scales of the other three. So the largest
    chance of the four counts. The odds are exact, the others large-sample tests. A chance above `alpha` is not worked out further."""
    if (p := rose_more(one, rest)) > alpha or min(n for side in (one, rest) for _, n in side) <= 0:
        return p
    good = [tuple((n - k, n) for k, n in side) for side in (one, rest)]
    (kb, nb), (ka, na) = one
    (rb, mb), (ra, ma) = rest
    cells = [(k, n) for k, n in ((ka, na), (kb, nb), (ra, ma), (rb, mb))]
    rate = [(k + 1) / (n + 2) for k, n in cells]
    gap = (rate[0] - rate[1] - rate[2] + rate[3]) / math.sqrt(sum(r * (1 - r) / (n + 2) for r, (_, n) in zip(rate, cells)))
    return max(p, _normal_tail(_unequal_ratios(one, rest)), _normal_tail(-_unequal_ratios(*good)), _normal_tail(gap))


def _normal_tail(z: float) -> float:
    return 0.5 * math.erfc(z / math.sqrt(2))


def _unequal_ratios(one, rest) -> float:
    """How far the ratio after / before of `one` lies above that of `rest`, in standard deviations: the signed root of the
    likelihood ratio, which stays usable where a count is zero."""
    def loglik(k, n, p):
        return (k * math.log(max(p, _TINY)) if k else 0.0) + ((n - k) * math.log(max(1 - p, _TINY)) if n > k else 0.0)

    def shared(log_c):
        """The best fit when both ratios are exp(log_c)."""
        c, fit = math.exp(log_c), 0.0
        for (kb, nb), (ka, na) in (one, rest):
            a, b = c * (na + nb), ka + nb + c * (kb + na)
            p = min(2 * (ka + kb) / (b + math.sqrt(max(0.0, b * b - 4 * a * (ka + kb)))), 1.0, 1 / c)
            fit += loglik(kb, nb, p) + loglik(ka, na, c * p)
        return fit
    low, high, step = -12.0, 12.0, (math.sqrt(5) - 1) / 2
    x, y = high - step * (high - low), low + step * (high - low)
    fx, fy = shared(x), shared(y)
    for _ in range(40):
        if fx >= fy:
            high, y, fy = y, x, fx
            x = high - step * (high - low)
            fx = shared(x)
        else:
            low, x, fx = x, y, fy
            y = low + step * (high - low)
            fy = shared(y)
    free = sum(loglik(k, n, k / n) for side in (one, rest) for k, n in side)
    ratio = [(ka + 0.5) / (na + 0.5) / ((kb + 0.5) / (nb + 0.5)) for (kb, nb), (ka, na) in (one, rest)]
    return math.copysign(math.sqrt(max(0.0, 2 * (free - max(fx, fy)))), ratio[0] - ratio[1])


# ---- many groups, many tests ----------------------------------------------------------------------
def split_test(ratings: list[tuple[str, int]], alpha: float = 0.05) -> dict:
    """Do ratings, as (team, +1 or -1), divide along team lines more than chance would?

    Team labels are shuffled over the same ratings and the spread between teams is compared with what was seen. Only
    teams with at least three ratings take part. verdict: `split` (chance is ruled out, and one team mostly approves
    while another mostly does not), `none` (no two teams can lie as far apart as a split needs) or `inconclusive`."""
    teams: dict[str, list[int]] = defaultdict(lambda: [0, 0])
    for team, r in ratings:
        if team is not None and r in (1, -1):
            teams[team][0] += r > 0
            teams[team][1] += 1
    big = {t: tuple(v) for t, v in sorted(teams.items()) if v[1] >= TEAM_MIN}
    out = {"verdict": INCONCLUSIVE, "p_value": 1.0, "teams": len(big), "ratings": sum(n for _, n in big.values()), "up": [], "down": [], "gap": 0.0}
    if len(big) < 2:
        return out
    rate = {t: u / n for t, (u, n) in big.items()}
    top, bottom = max(rate, key=rate.get), min(rate, key=rate.get)
    out["gap"] = round(rate[top] - rate[bottom], 3)
    out["up"], out["down"] = [t for t in big if rate[t] > 0.5], [t for t in big if rate[t] < 0.5]
    out["p_value"] = round(_shuffled(tuple(sorted(big.values()))), 5)
    if out["p_value"] <= alpha and out["gap"] >= SPLIT_GAP and out["up"] and out["down"]:
        out["verdict"] = "split"
    elif out["p_value"] > alpha and difference(big[bottom], big[top], alpha)[1] < SPLIT_GAP:
        out["verdict"] = "none"
    return out


@lru_cache(maxsize=20_000)
def _shuffled(teams: tuple[tuple[int, int], ...]) -> float:
    """P(a spread between teams at least this large) when the labels mean nothing. Every arrangement is counted when
    that is affordable; otherwise a fixed sequence of random ones, and what was seen counts as one of them."""
    ups, total = sum(u for u, _ in teams), sum(n for _, n in teams)
    if ups in (0, total):
        return 1.0
    scale = math.lcm(*(n for _, n in teams))
    seen = sum(u * u * (scale // n) for u, n in teams)
    states: dict[tuple[int, int], int] | None = {(0, 0): 1}
    for _, n in teams:
        grown: dict[tuple[int, int], int] = defaultdict(int)
        for (used, spread), ways in states.items():
            for u in range(min(n, ups - used) + 1):
                grown[used + u, spread + u * u * (scale // n)] += ways * math.comb(n, u)
        states = grown
        if len(states) > 6000:
            states = None
            break
    if states is not None:
        ends = [(s, w) for (used, s), w in states.items() if used == ups]
        return sum(w for s, w in ends if s >= seen) / sum(w for _, w in ends)
    rng, cards, extreme = random.Random(20), [1] * ups + [0] * (total - ups), 0
    for _ in range(SHUFFLES):
        rng.shuffle(cards)
        at = spread = 0
        for _, n in teams:
            spread += sum(cards[at:at + n]) ** 2 * (scale // n)
            at += n
        extreme += spread >= seen
    return (extreme + 1) / (SHUFFLES + 1)


def benjamini_hochberg(p_values: list[float], alpha: float = 0.05) -> list[bool]:
    """Which of many tests still count once their number is allowed for: of those marked, at most `alpha` are expected to be chance."""
    order = sorted(range(len(p_values)), key=lambda i: p_values[i])
    last = max((rank for rank, i in enumerate(order, 1) if p_values[i] <= alpha * rank / len(order)), default=0)
    keep = set(order[:last])
    return [i in keep for i in range(len(p_values))]
