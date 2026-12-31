"""The statistics against independent answers: full enumeration, textbook values and fresh random draws."""
import itertools
import math
import random
from fractions import Fraction

import pytest

from core import effect, stats
from tests.decision.worlds import DEEP, at_least, at_most, note, size


def _pmf(n, p):
    return [math.comb(n, k) * p ** k * (1 - p) ** (n - k) for k in range(n + 1)]


# ---- one rate --------------------------------------------------------------------------------------
def test_textbook_ranges():
    assert stats.binom_interval(0, 10) == pytest.approx((0, 0.3085), abs=1e-4)
    assert stats.binom_interval(5, 10) == pytest.approx((0.1871, 0.8129), abs=1e-4)
    assert stats.binom_interval(0, 0) == (0.0, 1.0)
    assert stats.upper(0, 59) <= 0.05 < stats.upper(0, 58)               # the rule of three, exactly
    with pytest.raises(ValueError):
        stats.binom_interval(3, 2)


def test_the_range_solves_its_own_equation():
    """Its ends are the rates at which the count seen would be just 2.5% likely in one direction."""
    for n in (1, 7, 40):
        for k in range(n + 1):
            low, high = stats.binom_interval(k, n)
            if k:
                assert sum(_pmf(n, low)[k:]) == pytest.approx(0.025, abs=1e-6)
            if k < n:
                assert sum(_pmf(n, high)[:k + 1]) == pytest.approx(0.025, abs=1e-6)


def test_the_range_holds_the_truth_at_every_size_and_rate():
    worst = 1.0
    for n in (1, 2, 5, 10, 20, 35, 60, 120, 300):
        ranges = [stats.binom_interval(k, n) for k in range(n + 1)]
        for p in [i / 200 for i in range(1, 200)]:
            worst = min(worst, sum(w for w, (lo, hi) in zip(_pmf(n, p), ranges) if lo <= p <= hi))
    print(f"interval for one rate: lowest coverage over 9 sizes x 199 rates, computed exactly: {worst:.2%}")
    assert worst >= 0.95 - 1e-9


def test_needed_is_the_first_size_that_is_enough():
    for limit, hits in itertools.product((0.02, 0.05, 0.1), (0, 1, 3, 7)):
        n = stats.needed(limit, hits)
        assert stats.upper(hits, n) <= limit < stats.upper(hits, n - 1)
    assert stats.needed(0.05) == 59 and stats.needed(0.02) == 149


def test_the_range_for_a_difference_covers_the_truth():
    rng, hit = random.Random(3), 0
    n = size(4000)
    for _ in range(n):
        a, b, na, nb = rng.random(), rng.random(), rng.randint(1, 80), rng.randint(1, 80)
        ka, kb = sum(rng.random() < a for _ in range(na)), sum(rng.random() < b for _ in range(nb))
        low, high = stats.difference((ka, na), (kb, nb))
        hit += low <= b - a <= high
    at_least("interval for a difference of two rates: coverage", hit, n, 0.93)
    assert stats.difference((0, 0), (5, 5)) == (-1.0, 1.0)


# ---- tests ------------------------------------------------------------------------------------------
def test_the_exact_test_equals_counting_every_arrangement():
    """All ways to hand out the same results to `before` and `after`, counted one by one."""
    for (kb, nb), (ka, na) in (((0, 3), (3, 3)), ((1, 4), (3, 4)), ((2, 5), (3, 6)), ((4, 4), (0, 3))):
        cards = [1] * (ka + kb) + [0] * (na + nb - ka - kb)
        ways = [sum(cards[i] for i in some) for some in itertools.combinations(range(na + nb), na)]
        assert stats.rose((kb, nb), (ka, na)) == pytest.approx(sum(w >= ka for w in ways) / len(ways))


def test_the_joint_test_equals_shuffling_within_each_question():
    pairs = [((1, 3), (3, 3)), ((0, 3), (2, 3)), ((2, 4), (3, 3))]
    per = []
    for (kb, nb), (ka, na) in pairs:
        cards = [1] * (ka + kb) + [0] * (na + nb - ka - kb)
        per.append([sum(cards[i] for i in some) for some in itertools.combinations(range(na + nb), na)])
    ways = [sum(w) for w in itertools.product(*per)]
    assert stats.rose_together(pairs) == pytest.approx(sum(w >= 8 for w in ways) / len(ways))
    assert stats.rose_together([]) == 1.0


def test_rose_more_equals_the_conditional_distribution_and_ignores_a_shared_move():
    one, rest = ((1, 5), (4, 5)), ((2, 6), (3, 6))
    ways = {x: math.comb(5, x) * math.comb(5, 5 - x) * math.comb(6, 7 - x) * math.comb(6, 5 - 7 + x) for x in range(6) if 0 <= 7 - x <= 6 and 0 <= x - 2 <= 6}
    assert stats.rose_more(one, rest) == pytest.approx(sum(w for x, w in ways.items() if x >= 4) / sum(ways.values()))
    assert stats.rose_more(((20, 100), (60, 100)), ((200, 1000), (600, 1000))) > 0.4 and stats.rose_more(((20, 100), (60, 100)), ((200, 1000), (200, 1000))) < 1e-6
    assert stats.rose_more(((0, 0), (5, 5)), ((1, 5), (1, 5))) == 1.0


@pytest.mark.parametrize("n", [200, 2_000, 5_000])
def test_rose_more_stays_right_on_busy_tables(n):
    """The number of ways is counted in whole numbers of any length, so nothing can round to zero."""
    def exact(one, rest):
        (kb, nb), (ka, na), (rb, mb), (ra, ma) = *one, *rest
        ways = {x: math.comb(na, x) * math.comb(nb, ka + kb - x) * math.comb(ma, ka + ra - x) * math.comb(mb, rb - ka + x)
                for x in range(max(0, ka + kb - nb), min(na, ka + kb) + 1) if 0 <= ka + ra - x <= ma and 0 <= rb - ka + x <= mb}
        return Fraction(sum(w for x, w in ways.items() if x >= ka), sum(ways.values()))
    for before, after, others in ((0.05, 0.9, (0.2, 0.2)), (0.05, 0.07, (0.2, 0.2)), (0.5, 0.52, (0.3, 0.35)), (0.2, 0.2, (0.2, 0.2))):
        one, rest = ((int(before * n), n), (int(after * n), n)), ((int(others[0] * 3 * n), 3 * n), (int(others[1] * 3 * n), 3 * n))
        assert stats.rose_more(one, rest) == pytest.approx(float(exact(one, rest)), rel=1e-6, abs=1e-250)
    assert stats.rose_beyond(((n // 20, n), (9 * n // 10, n)), ((n, 5 * n), (n, 5 * n))) < 1e-9


RULES = {"odds": lambda p: 3 * p / (1 + 2 * p), "failures": lambda p: 2 * p, "good answers": lambda p: 1 - 0.6 * (1 - p), "points": lambda p: p + 0.25}


@pytest.mark.parametrize("rule", RULES)
def test_a_shared_move_is_no_reason_to_blame_one_whatever_rule_it_follows(rule):
    """One group and the rest move by the same rule from different starting rates, exactly, with 4,000 answers each. The odds
    alone call at least one of these an unequal move for every rule but their own."""
    move, blamed = RULES[rule], 0
    for own, others in itertools.permutations((0.05, 0.15, 0.3, 0.4), 2):
        one, rest = (((round(4000 * p), 4000), (round(4000 * move(p)), 4000)) for p in (own, others))
        assert stats.rose_beyond(one, rest) > 0.4
        blamed += stats.rose_more(one, rest) < 0.001
        assert stats.rose_beyond(one, (rest[0], rest[0])) < 0.02          # enough to be reported: the same move where the rest stood still
    assert (blamed > 0) == (rule != "odds")


def test_the_ratio_test_finds_the_best_fit():
    """Against a plain search over the shared ratio and both starting rates."""
    one, rest = ((4, 20), (15, 20)), ((9, 30), (12, 30))
    log = lambda k, n, p: k * math.log(p) + (n - k) * math.log(1 - p) if 0 < p < 1 else -math.inf  # noqa: E731
    grid = [i / 200 for i in range(1, 200)]
    best = max(sum(max(log(*b, p) + log(*a, c * p) for p in grid if c * p < 1) for b, a in (one, rest)) for c in [0.5 + i / 50 for i in range(150)])
    free = sum(log(k, n, k / n) for side in (one, rest) for k, n in side)
    assert stats._unequal_ratios(one, rest) == pytest.approx(math.sqrt(2 * (free - best)), abs=0.02)
    assert stats._unequal_ratios(rest, one) == -stats._unequal_ratios(one, rest) and stats._unequal_ratios(rest, rest) == pytest.approx(0, abs=1e-3)


def test_after_an_early_end_the_chance_is_still_too_high_to_count():
    one, rest = ((5, 50), (9, 50)), ((20, 200), (30, 200))
    assert 0.02 < stats.rose_beyond(one, rest, 0.02) <= stats.rose_beyond(one, rest)


# ---- teams that disagree ---------------------------------------------------------------------------
def _ratings(rng, teams):
    return [(f"t{i}", 1 if rng.random() < p else -1) for i, (n, p) in enumerate(teams) for _ in range(n)]


def test_ratings_at_random_are_rarely_called_a_split():
    rng, n, hits = random.Random(5), size(1500), 0
    for _ in range(n):
        p = rng.uniform(0.1, 0.9)
        hits += stats.split_test(_ratings(rng, [(rng.randint(1, 12), p) for _ in range(rng.randint(2, 6))]))["verdict"] == "split"
    at_most("split: teams that rate alike called split", hits, n, 0.05)
    worst = 0
    for n1, n2 in itertools.product((3, 4, 5, 8, 12), repeat=2):          # two teams, counted exactly at the rate that is worst for the test
        for p in (0.3, 0.5, 0.7):
            mass = sum(a * b for (u, a), (v, b) in itertools.product(enumerate(_pmf(n1, p)), enumerate(_pmf(n2, p)))
                       if stats.split_test([("a", 1)] * u + [("a", -1)] * (n1 - u) + [("b", 1)] * v + [("b", -1)] * (n2 - v))["verdict"] == "split")
            worst = max(worst, mass)
    print(f"split: two teams, highest false rate over 75 designs, computed exactly: {worst:.2%}")
    assert worst <= 0.05


@pytest.mark.parametrize("per_team,least", [(3, 0.0), (5, 0.5), (10, 0.9)])
def test_teams_that_disagree_are_found(per_team, least):
    rng, n = random.Random(6), size(300, 2_000)
    hits = sum(stats.split_test(_ratings(rng, [(per_team, 0.9), (per_team, 0.1)]))["verdict"] == "split" for _ in range(n))
    note(f"split: power, two teams of {per_team}, 90% against 10% approve", hits, n)
    assert hits / n >= least


def test_a_split_needs_teams_not_single_voices():
    lone = [(f"t{i}", 1 if i % 2 else -1) for i in range(40)]
    assert stats.split_test(lone)["verdict"] == "inconclusive" and stats.split_test([])["verdict"] == "inconclusive"
    far = stats.split_test([("a", 1)] * 6 + [("b", -1)] * 6 + [(None, 1)] * 9)
    assert far["verdict"] == "split" and far["up"] == ["a"] and far["down"] == ["b"] and far["ratings"] == 12
    assert stats.split_test([("a", 1)] * 40 + [("b", 1)] * 38 + [("b", -1)] * 2)["verdict"] == "none"
    assert stats.split_test(far and [("a", 1)] * 6 + [("b", -1)] * 6) == stats.split_test([("b", -1)] * 6 + [("a", 1)] * 6)


def test_a_small_difference_between_large_teams_is_no_split():
    """300 ratings each, 60% against 40% approve: no chance, and still no two camps."""
    ratings = [("a", 1)] * 180 + [("a", -1)] * 120 + [("b", 1)] * 120 + [("b", -1)] * 180
    out = stats.split_test(ratings)
    assert out["p_value"] < 0.001 and out["gap"] == 0.2 and (out["up"], out["down"]) == (["a"], ["b"]) and out["verdict"] == "inconclusive"


def test_many_tests_at_once_keep_the_share_of_false_ones_down():
    assert stats.benjamini_hochberg([0.01, 0.04, 0.03, 0.5]) == [True, False, False, False] and stats.benjamini_hochberg([]) == []
    assert stats.benjamini_hochberg([0.01, 0.02, 0.03, 0.5]) == [True, True, True, False]
    assert not any(stats.benjamini_hochberg([0.04] * 1 + [0.9] * 19))


# ---- the effect of a fix ----------------------------------------------------------------------------
def test_what_counts_as_a_failure():
    assert effect.outcome(["thumb_up", "rephrase"]) is False and effect.outcome(["thumb_down", "share"]) is True
    assert effect.outcome(["error"]) is True and effect.outcome(["share"]) is False
    assert effect.outcome(["follow_ups"]) is None and effect.outcome(["base_rate"]) is None and effect.outcome(None) is None
    assert effect.tally([True, False, None, True]) == (2, 3)


def test_nothing_seen_gives_no_verdict_and_the_widest_range():
    for before, after, cb, ca in (((9, 10), (0, 0), (50, 100), (50, 100)), ((0, 0), (0, 50), (50, 100), (50, 100)), ((50, 100), (0, 100), (5, 5), (0, 0))):
        e = effect.fix_effect(before, after, cb, ca)
        assert e["verdict"] == "inconclusive" and not e["no_use"]
    assert effect.fix_effect((50, 100), (0, 100))["controlled"] is False        # the plain change, and it says so


def test_a_move_the_whole_workspace_made_is_not_credited_to_the_fix():
    assert effect.fix_effect((80, 100), (20, 100), (400, 1000), (400, 1000))["verdict"] == "helped"
    assert effect.fix_effect((80, 100), (20, 100), (800, 1000), (200, 1000))["verdict"] == "inconclusive"
    assert effect.fix_effect((20, 100), (80, 100), (400, 1000), (400, 1000))["verdict"] == "harmed"


def test_a_move_in_proportion_is_taken_off_as_well():
    """Everything fails half as often as before. As points the fixed question gained more; in proportion it gained nothing."""
    points = effect._points((800, 1000), (400, 1000), (4000, 10000), (2000, 10000), 0.05)
    assert points[2] < -0.1 and effect.fix_effect((800, 1000), (400, 1000), (4000, 10000), (2000, 10000))["verdict"] == "inconclusive"


def test_a_question_that_fails_rarely_is_not_asked_to_gain_ten_points():
    steady = ((300, 1000), (300, 1000))
    for before, after in (((12, 300), (0, 300)), ((25, 600), (0, 600)), ((5, 250), (0, 250))):
        assert not effect.fix_effect(before, after, *steady)["no_use"]
    e = effect.fix_effect((25, 600), (0, 600), (3000, 10_000), (3000, 10_000))
    assert e["verdict"] == "helped" and e["useful"] == pytest.approx(25 / 1200, abs=1e-3)
    assert effect.fix_effect((400, 1000), (400, 1000), *steady)["no_use"] and effect.fix_effect((400, 1000), (400, 1000), *steady)["useful"] == 0.1
    assert not effect.fix_effect((0, 300), (0, 300), *steady)["no_use"]             # nothing failed before, so there was nothing to gain


def test_the_range_for_the_effect_covers_the_truth():
    """Nothing else moved in the workspace, so the true effect is one number on either scale: the change of the rate."""
    rng, n, hit = random.Random(8), size(1500), 0
    for _ in range(n):
        p, q, c = rng.uniform(0.1, 0.9), rng.uniform(0.05, 0.95), rng.uniform(0.1, 0.6)
        draw = lambda m, x: (sum(rng.random() < x for _ in range(m)), m)  # noqa: E731
        e = effect.fix_effect(draw(rng.randint(3, 60), p), draw(rng.randint(3, 60), q), draw(150, c), draw(150, c))
        hit += e["low"] <= q - p <= e["high"]
    at_least("interval for the effect of a fix: coverage", hit, n, 0.93)


def test_the_range_for_a_difference_counted_in_full():
    """This one is built from two exact ranges and is not exact itself, so its worst case is counted: every possible result
    of each design, at each pair of rates."""
    lowest, side = 1.0, 0.0
    for na, nb in itertools.product((5, 10, 20, 40) if DEEP else (5, 10), repeat=2):
        ranges = {(a, b): stats.difference((a, na), (b, nb)) for a in range(na + 1) for b in range(nb + 1)}
        for p, d in itertools.product([i / 20 for i in range(1, 20)], (-0.3, -0.1, 0, 0.1, 0.3)):
            if 0 < p + d < 1:
                pa, pb = _pmf(na, p), _pmf(nb, p + d)
                above = sum(pa[a] * pb[b] for (a, b), r in ranges.items() if r[0] > d + 1e-12)
                below = sum(pa[a] * pb[b] for (a, b), r in ranges.items() if r[1] < d - 1e-12)
                lowest, side = min(lowest, 1 - above - below), max(side, above, below)
    print(f"interval for a difference: lowest coverage computed exactly {lowest:.2%}, highest error on one side {side:.2%} (meant to be 2.50%)")
    assert lowest >= 0.93
