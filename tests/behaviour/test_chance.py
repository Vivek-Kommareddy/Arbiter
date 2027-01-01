"""core/stats.py against whole-number arithmetic and plain counting, which share nothing with its series and logs."""
import itertools
import math
import random
from fractions import Fraction

import pytest

from core import stats


def at_most(k, n, p):
    return sum(math.comb(n, i) * p**i * (1 - p) ** (n - i) for i in range(k + 1))


@pytest.mark.parametrize("a, b", [(1, 1), (1, 7), (9, 1), (3, 5), (12, 40), (150, 90)])
def test_a_beta_value_is_a_count_of_hits(a, b):
    for x in (0.01, 0.2, 0.37, 0.5, 0.63, 0.9, 0.99):
        assert stats.beta_cdf(x, a, b) == pytest.approx(1 - at_most(a - 1, a + b - 1, x), abs=1e-9)
    assert [stats.beta_cdf(x, a, b) for x in (-1, 0, 1, 2)] == [0, 0, 1, 1]
    for q in (0.025, 0.5, 0.975):
        assert stats.beta_cdf(stats.beta_quantile(q, a, b), a, b) == pytest.approx(q, abs=1e-9)


@pytest.mark.parametrize("k, n", [(1, 2), (1, 10), (5, 10), (9, 10), (3, 40), (60, 200)])
def test_the_range_ends_where_what_was_seen_is_just_too_rare(k, n):
    for alpha in (0.05, 0.2):
        lo, hi = stats.binom_interval(k, n, alpha)
        assert at_most(k, n, hi) == pytest.approx(alpha / 2, abs=1e-9) and 1 - at_most(k - 1, n, lo) == pytest.approx(alpha / 2, abs=1e-9)
        assert at_most(k, n, stats.upper(k, n, alpha)) == pytest.approx(alpha, abs=1e-9) and 1 - at_most(k - 1, n, stats.lower(k, n, alpha)) == pytest.approx(alpha, abs=1e-9)
    assert stats.binom_interval(k, n) == stats.binom_interval(k, n, 0.05) and stats.upper(k, n) == stats.upper(k, n, 0.05) and stats.lower(k, n) == stats.lower(k, n, 0.05)


def test_the_ends_of_a_range():
    assert stats.binom_interval(0, 0) == (0, 1) and stats.binom_interval(0, 5)[0] == 0 and stats.binom_interval(5, 5)[1] == 1 and 0 < stats.binom_interval(5, 5)[0] < stats.binom_interval(50, 50)[0] < 1 and stats.binom_interval(0, 1) == (0, pytest.approx(0.975)) and stats.binom_interval(1, 1) == (pytest.approx(0.025), 1)
    for k, n in ((-1, 5), (6, 5)):
        with pytest.raises(ValueError):
            stats.binom_interval(k, n)


@pytest.mark.parametrize("limit, hits, alpha", [(0.05, 0, 0.05), (0.05, 1, 0.05), (0.01, 0, 0.05), (0.1, 3, 0.05), (0.5, 0, 0.05), (0.2, 0, 0.2), (0.96, 0, 0.05), (0.02, 7, 0.1)])
def test_the_number_needed_is_the_first_that_does(limit, hits, alpha):
    n = stats.needed(limit, hits, alpha)
    assert at_most(hits, n, limit) <= alpha + 1e-9 and (n <= max(1, hits) or at_most(hits, n - 1, limit) > alpha - 1e-9)


def test_numbers_needed_by_hand():
    assert (stats.needed(0.05), stats.needed(0.01), stats.needed(0.96)) == (59, 299, 1)
    for bad in (0, -0.1):
        with pytest.raises(ValueError):
            stats.needed(bad)


# ---- two rates ------------------------------------------------------------------------------------------------------
def test_the_range_of_a_difference():
    rng = random.Random(4)
    for _ in range(60):
        n, m = rng.randrange(1, 60), rng.randrange(1, 60)
        a, b = (rng.randrange(n + 1), n), (rng.randrange(m + 1), m)
        lo, hi = stats.difference(a, b)
        (la, ua), (lb, ub), d = stats.binom_interval(*a), stats.binom_interval(*b), b[0] / m - a[0] / n
        assert -1 <= lo <= d <= hi <= 1 and (lo, hi) == (pytest.approx(-stats.difference(b, a)[1]), pytest.approx(-stats.difference(b, a)[0]))
        assert lo == pytest.approx(max(-1, d - math.sqrt((b[0] / m - lb) ** 2 + (ua - a[0] / n) ** 2))) and hi == pytest.approx(min(1, d + math.sqrt((ub - b[0] / m) ** 2 + (a[0] / n - la) ** 2)))
    assert stats.difference((0, 0), (3, 5)) == stats.difference((3, 5), (0, 0)) == (-1, 1)


@pytest.mark.parametrize("a, b, effect, verdict", [((50, 100), (80, 100), 0.1, "better"), ((80, 100), (50, 100), 0.1, "worse"), ((50, 100), (80, 100), 0.31, "inconclusive"), ((80, 100), (50, 100), 0.31, "inconclusive"), ((5, 10), (8, 10), 0.1, "inconclusive"), ((8, 10), (5, 10), 0.1, "inconclusive"),
                                                   ((500, 1000), (750, 1000), 0.25, "better"), ((750, 1000), (500, 1000), 0.25, "worse"), ((500, 1000), (590, 1000), 0.1, "inconclusive"), ((0, 0), (9, 9), 0.1, "inconclusive"), ((9, 9), (0, 0), 0.1, "inconclusive")])
def test_when_a_change_is_called(a, b, effect, verdict):
    out = stats.beta_compare(a, b, effect)
    assert out["verdict"] == verdict and out["change"] == (round(b[0] / b[1] - a[0] / a[1], 4) if a[1] and b[1] else 0) and (out["low"], out["high"]) == tuple(round(x, 4) for x in stats.difference(a, b)) and (effect != 0.1 or stats.beta_compare(a, b) == out)


def more(before, after):
    """P(at least so many hits among the later ones), all arrangements alike."""
    (kb, nb), (ka, na) = before, after
    return Fraction(sum(math.comb(ka + kb, k) * math.comb(na + nb - ka - kb, na - k) for k in range(ka, min(na, ka + kb) + 1) if 0 <= na - k <= na + nb - ka - kb), math.comb(na + nb, na))


def test_a_rise_counted_out():
    for nb, na in itertools.product((1, 3, 6), (1, 4, 5)):
        for kb, ka in itertools.product(range(nb + 1), range(na + 1)):
            assert stats.rose((kb, nb), (ka, na)) == pytest.approx(float(more((kb, nb), (ka, na))), abs=1e-9), (kb, nb, ka, na)
    assert stats.rose((0, 0), (3, 3)) == 1 == stats.rose((3, 3), (0, 0))
    assert stats.rose((100, 4000), (190, 4000)) == pytest.approx(float(more((100, 4000), (190, 4000))), rel=1e-6)


def ways(before, after):
    (kb, nb), (ka, na) = before, after
    return {k: math.comb(ka + kb, k) * math.comb(na + nb - ka - kb, na - k) for k in range(na + 1) if k <= ka + kb and 0 <= na - k <= na + nb - ka - kb}


def test_a_rise_over_several_questions_and_one_that_is_larger():
    rng = random.Random(9)
    for _ in range(80):
        pairs = [tuple((rng.randrange(n + 1), n) for n in (rng.randrange(1, 6), rng.randrange(1, 6))) for _ in range(3)]
        seen, total, hit = sum(a[0] for _, a in pairs), 0, 0
        for ks in itertools.product(*(ways(*p).items() for p in pairs)):
            w = math.prod(v for _, v in ks)
            total, hit = total + w, hit + w * (sum(k for k, _ in ks) >= seen)
        assert stats.rose_together(pairs) == pytest.approx(hit / total, abs=1e-9) == stats.rose_together([*pairs, ((0, 0), (1, 2)), ((1, 2), (0, 0))])
        one, rest = pairs[:2]
        u, v, sum_ = ways(*one), ways(*rest), one[1][0] + rest[1][0]
        both = {k: u[k] * v[sum_ - k] for k in u if sum_ - k in v}
        assert stats.rose_more(one, rest) == pytest.approx(sum(w for k, w in both.items() if k >= one[1][0]) / sum(both.values()), abs=1e-9)
    assert stats.rose_together([]) == 1 and [stats.rose_more(*x) for x in ((((1, 2), (1, 0)), ((1, 2), (1, 2))), (((1, 2), (1, 2)), ((0, 0), (1, 2))))] == [1, 1]


def test_a_rise_that_no_shared_cause_explains():
    one, rest = ((20, 400), (80, 400)), ((20, 400), (24, 400))
    assert stats.rose_beyond(one, rest) < 0.001 and stats.rose_beyond(rest, one) > 0.9
    for alpha in (0.0, 1.0):
        assert stats.rose_beyond(one, ((1, 2), (0, 0)), alpha) == 1
    # the same move on one of the four scales: odds, failures multiplied, the same share of good answers spoilt, the same points added
    for other in (((200, 1000), (400, 1000)), ((200, 1000), (273, 1000)), ((200, 1000), (250, 1000))):
        a = ((100, 1000), (200, 1000))
        assert stats.rose_beyond(a, other) >= stats.rose_more(a, other)
    double = ((50, 1000), (100, 1000)), ((200, 1000), (400, 1000))
    assert stats.rose_beyond(*double) > 0.4 and stats.rose_beyond(*double[::-1]) > 0.4, "both doubled"
    spoilt = ((100, 1000), (190, 1000)), ((500, 1000), (550, 1000))
    assert stats.rose_beyond(*spoilt) > 0.4, "both lost a tenth of the good answers"
    points = ((100, 1000), (200, 1000)), ((500, 1000), (600, 1000))
    assert stats.rose_beyond(*points) > 0.4, "both lost ten points"
    assert stats.rose_beyond(double[0], double[1], 1e-12) == stats.rose_more(*double), "not worked out further"


def test_how_far_two_ratios_lie_apart():
    a, b = ((100, 1000), (200, 1000)), ((100, 1000), (110, 1000))
    z = stats._unequal_ratios(a, b)
    wald = (math.log(2) - math.log(1.1)) / math.sqrt(1 / 200 - 1 / 1000 + 1 / 100 - 1 / 1000 + 1 / 110 - 1 / 1000 + 1 / 100 - 1 / 1000)
    assert z == pytest.approx(wald, rel=0.02) and stats._unequal_ratios(b, a) == pytest.approx(-z, rel=1e-6) and abs(stats._unequal_ratios(a, a)) < 1e-3
    assert stats._unequal_ratios(((0, 50), (20, 50)), ((5, 50), (6, 50))) > 2 and stats._unequal_ratios(((50, 50), (50, 50)), ((0, 50), (0, 50))) == pytest.approx(0, abs=1e-2)
    assert [round(stats._normal_tail(z), 4) for z in (0, 1.6449, -1.6449, 1.96)] == [0.5, 0.05, 0.95, 0.025]


# ---- teams ------------------------------------------------------------------------------------------------------------------
def rated(**teams):
    return [(t, 1) for t, (u, n) in teams.items() for _ in range(u)] + [(t, -1) for t, (u, n) in teams.items() for _ in range(n - u)]


def spread_by_hand(teams):
    """Every way to hand the same ratings to the teams."""
    sizes, cards = [n for _, n in teams], [1] * sum(u for u, _ in teams) + [0] * sum(n - u for u, n in teams)
    score = lambda us: sum(Fraction(u * u, n) for u, n in zip(us, sizes))  # noqa: E731
    seen, hit, total = score([u for u, _ in teams]), 0, 0
    for places in itertools.combinations(range(len(cards)), sum(cards)):
        at, us = 0, []
        for n in sizes:
            us.append(sum(at <= p < at + n for p in places))
            at += n
        hit, total = hit + (score(us) >= seen), total + 1
    return hit / total


@pytest.mark.parametrize("teams", [[(3, 3), (0, 3)], [(4, 5), (1, 4)], [(2, 4), (2, 4)], [(5, 5), (0, 5), (2, 4)], [(3, 4), (1, 3), (2, 5)], [(1, 6), (6, 7)]])
def test_shuffled_labels_counted_out(teams):
    out = stats.split_test(rated(**{f"t{i}": t for i, t in enumerate(teams)}))
    assert out["p_value"] == pytest.approx(spread_by_hand(teams), abs=1e-5) and out["teams"] == len(teams) and out["ratings"] == sum(n for _, n in teams)
    rates = [u / n for u, n in teams]
    assert out["gap"] == round(max(rates) - min(rates), 3) and out["up"] == [f"t{i}" for i, r in enumerate(rates) if r > 0.5] and out["down"] == [f"t{i}" for i, r in enumerate(rates) if r < 0.5]


@pytest.mark.parametrize("teams, verdict", [({"a": (9, 10), "b": (1, 10)}, "split"), ({"a": (8, 10), "b": (3, 10)}, "inconclusive"), ({"a": (80, 100), "b": (30, 100)}, "split"), ({"a": (80, 100), "b": (31, 100)}, "inconclusive"), ({"a": (100, 100), "b": (50, 100)}, "inconclusive"), ({"a": (50, 100), "b": (0, 100)}, "inconclusive"),
                                            ({"a": (50, 100), "b": (50, 100)}, "none"), ({"a": (3, 3), "b": (0, 2)}, "inconclusive"), ({"a": (3, 3), "b": (0, 3)}, "inconclusive"), ({"a": (4, 4), "b": (0, 4)}, "split"), ({"a": (10, 10), "b": (10, 10)}, "none"), ({}, "inconclusive")])
def test_when_teams_are_split(teams, verdict):
    out = stats.split_test(rated(**teams))
    assert out["verdict"] == verdict, out
    assert stats.split_test(rated(**teams)[::-1] + [(None, 1), ("z", 0), ("y", 1), ("y", 1)])["verdict"] == verdict


def test_too_many_arrangements_to_count_are_drawn():
    teams = {f"t{i}": (u, n) for i, (u, n) in enumerate([(20, 41), (22, 43), (24, 47), (26, 53), (25, 59), (30, 61), (31, 67)])}
    a, b = stats.split_test(rated(**teams)), stats.split_test(rated(**teams)[::-1])
    assert a == b and a["verdict"] == "none" and 0.9 < a["p_value"] < 1
    teams["t0"], teams["t1"] = (41, 41), (0, 43)
    assert stats.split_test(rated(**teams))["verdict"] == "split" and stats.split_test(rated(**teams))["p_value"] == round(1 / 4001, 5)


@pytest.mark.parametrize("ps, kept", [([], []), ([0.05], [1]), ([0.051], [0]), ([0.04, 0.04], [1, 1]), ([0.04, 0.2], [0, 0]), ([0.2, 0.025], [0, 1]), ([0.026, 0.06], [0, 0]), ([0.04, 0.01, 0.03, 0.9], [0, 1, 0, 0]), ([0.9, 0.0375, 0.02, 0.03], [0, 1, 1, 1]), ([0.01, 0.02, 0.03, 0.04, 0.05], [1] * 5)])
def test_many_tests_at_once(ps, kept):
    assert stats.benjamini_hochberg(ps) == [bool(k) for k in kept] and (not ps or stats.benjamini_hochberg(ps, 1.0) == [True] * len(ps))
