"""Did a fix help? How often its questions failed before and after it shipped, set against questions it does not touch.

Only an answer somebody reacted to is evidence. An answer nobody reacted to is unobserved: it is counted neither as a
success nor as a failure, so silence after a fix can only give `inconclusive`.
"""
from __future__ import annotations

import math

from core import stats

VERDICTS = ("helped", "harmed", "inconclusive")
BAD = {"error", "rephrase", "cancel", "abandon", "stated_expectation"}
GOOD = {"share", "schedule", "artifact", "notification"}


def outcome(basis) -> bool | None:
    """Did this answer fail its person? From the signals behind its score (intake/signals.py). None: nobody reacted."""
    seen = set(basis or [])
    if "thumb_up" in seen or "thumb_down" in seen:       # what the person said outweighs what their behaviour suggests
        return "thumb_down" in seen
    return True if seen & BAD else False if seen & GOOD else None


def last_word(answers) -> list[bool | None]:
    """One outcome per voice, from (voice, outcome) in the order of time: the last reaction counts. Ten complaints by one person
    about one question are one person who is unhappy with it, not ten observations."""
    said: dict = {}
    for voice, failed in answers:
        if failed is not None:
            said[voice] = failed
    return list(said.values())


def tally(outcomes) -> tuple[int, int]:
    """(failures, answers somebody reacted to)"""
    known = [o for o in outcomes if o is not None]
    return sum(known), len(known)


def fix_effect(before: tuple[int, int], after: tuple[int, int], control_before: tuple[int, int] | None = None,
               control_after: tuple[int, int] | None = None, min_effect: float = 0.1, alpha: float = 0.05) -> dict:
    """The change in the failure rate that the fix explains. Below zero is better.

    Each pair is (failures, answers somebody reacted to). The controls are questions the fix does not touch: whatever
    moved them would have moved these too. That shared movement is taken off twice, as points and as a proportion, and
    the range covers both, because nobody knows which of the two a change in the workspace follows. `helped` and
    `harmed` need the whole range on one side of zero and a measured change of a useful size: `min_effect`, or for `helped`
    half of the failures there were, where that is less. A question that fails in 4% of answers cannot gain ten points.
    `no_use` says that an improvement of a useful size is ruled out."""
    controlled = control_before is not None and control_after is not None
    points = [_points(before, after, control_before, control_after, alpha)]
    if controlled:
        points.append(_proportion(before, after, control_before, control_after, alpha))
    low, high = min(p[1] for p in points), max(p[2] for p in points)
    nearest = min((p[0] for p in points), key=abs) if len({p[0] > 0 for p in points}) == 1 else 0.0
    # What the failure rate would have been without the fix, on each scale: the rate after it less its effect.
    failing = [before[0] / before[1], *(after[0] / after[1] - p[0] for p in points)] if min(before[1], after[1]) > 0 else [1.0]
    useful = min(min_effect, max(0.0, min(failing)) / 2)
    verdict = "helped" if high < 0 and nearest <= -useful else "harmed" if low > 0 and nearest >= min_effect else stats.INCONCLUSIVE
    return {"verdict": verdict, "change": round(nearest, 4), "low": round(low, 4), "high": round(high, 4), "useful": round(useful, 4), "no_use": low > -useful, "controlled": controlled}


def _points(b, a, cb, ca, alpha) -> tuple[float, float, float]:
    if min(b[1], a[1]) <= 0 or (cb is not None and ca is not None and min(cb[1], ca[1]) <= 0):
        return 0.0, -1.0, 1.0
    parts = [(1, a), (-1, b)] + ([(-1, ca), (1, cb)] if cb is not None and ca is not None else [])
    change = down = up = 0.0
    for sign, (k, n) in parts:
        rate, (lo, hi) = k / n, stats.binom_interval(k, n, alpha)
        change += sign * rate
        down += (rate - lo if sign > 0 else hi - rate) ** 2
        up += (hi - rate if sign > 0 else rate - lo) ** 2
    return change, max(-1.0, change - math.sqrt(down)), min(1.0, change + math.sqrt(up))


def _proportion(b, a, cb, ca, alpha) -> tuple[float, float, float]:
    """`after` against what `before` would have become had it moved in proportion to the controls."""
    if min(b[1], a[1], cb[1], ca[1]) <= 0:
        return 0.0, -1.0, 1.0
    log = down = up = 0.0
    for sign, (k, n) in ((1, b), (1, ca), (-1, cb)):
        rate, (lo, hi) = (k + 0.5) / (n + 1), stats.binom_interval(k, n, alpha)
        log += sign * math.log(rate)
        below, above = math.log(rate / max(lo, 1e-9)), math.log(max(hi, rate) / rate)
        down += (below if sign > 0 else above) ** 2
        up += (above if sign > 0 else below) ** 2
    would, least, most = (min(1.0, math.exp(v)) for v in (log, log - math.sqrt(down), log + math.sqrt(up)))
    rate, (lo, hi) = a[0] / a[1], stats.binom_interval(*a, alpha)
    return rate - would, max(-1.0, rate - would - math.hypot(rate - lo, most - would)), min(1.0, rate - would + math.hypot(hi - rate, would - least))


# ---- the proof by rerun: may a fix be called proved, before anyone has used it? -------------------
LOOKS = (0.02, 0.015, 0.015)    # the chance of a false `passed` allowed at each look; together 5%. A look adds one more set of runs


def proof_verdict(runs: list[tuple[tuple[int, int], tuple[int, int]]], look: int, min_effect: float = 0.1) -> dict:
    """Did the failing questions pass more often with the fix? `runs` is ((passes, runs) without, (passes, runs) with) per
    question, and `look` says how many times the runs have been judged before this one (0, 1 or 2).

    passed: chance is ruled out and the measured gain is at least `min_effect`. failed: the fix cannot be removing even
    half of the failures. unclear: more runs could tell."""
    kb, nb, ka, na = (sum(col) for col in zip(*[(*b, *a) for b, a in runs])) if runs else (0, 0, 0, 0)
    if not nb or not na:
        return {"verdict": "unclear", "p_value": 1.0, "gain": 0.0, "low": -1.0, "high": 1.0}
    p, gain = stats.rose_together(runs), ka / na - kb / nb
    low, high = stats.difference((kb, nb), (ka, na))
    out = {"p_value": round(p, 5), "gain": round(gain, 3), "low": round(low, 3), "high": round(high, 3)}
    if p <= LOOKS[min(look, len(LOOKS) - 1)] and gain >= min_effect:
        return {"verdict": "passed", **out}
    return {"verdict": "failed" if high < 0.5 * (1 - kb / nb) else "unclear", **out}


def more_runs(runs: list[tuple[tuple[int, int], tuple[int, int]]], min_effect: float = 0.1, most: int = 20) -> int | None:
    """How many more runs in all would settle an unclear proof, if the answers went on as they have. None when they show no gain
    worth having, or when `most` times as many would not do."""
    kb, nb, ka, na = (sum(col) for col in zip(*[(*b, *a) for b, a in runs])) if runs else (0, 0, 0, 0)
    if not nb or not na or ka / na - kb / nb < min_effect:
        return None
    return next(((m - 1) * (nb + na) for m in range(2, most + 1) if stats.rose_together([((b[0] * m, b[1] * m), (a[0] * m, a[1] * m)) for b, a in runs]) <= LOOKS[-1]), None)


# ---- does it break what is right today? -------------------------------------------------------------
HARM_ALPHA = 0.005      # one question got worse, or all those in doubt together did: chance is ruled out at this level each time it is judged


def harm(first: tuple[int, int], before: tuple[int, int], after: tuple[int, int]) -> str:
    """A question went wrong at least once with the fix (`first`), so it was asked again in pairs, without the fix (`before`) and with it
    (`after`): `worse`, `same` or `unclear`. Only runs made after the doubt arose can convict the fix. To clear it the first ones
    count as well: leaving them out would forget the very failure that raised the doubt."""
    if stats.rose(after, before) <= HARM_ALPHA:
        return "worse"
    short = before[0] / before[1] - (first[0] + after[0]) / (first[1] + after[1])
    return "same" if short <= (0.1 if before[1] <= 3 else 0.2) else "unclear"


def halved(first: tuple[int, int], before: tuple[int, int], after: tuple[int, int]) -> float:
    """How many times likelier these runs are if the fix changed nothing than if it cost the question half of its right answers.
    Each side is given the rate that suits it best. `harm` clears a question as soon as its rates look alike, which a few
    runs of a question whose answers vary anyway often do; this says how much that is worth."""
    kb, nb, ka, na = *before, first[0] + after[0], first[1] + after[1]
    k, n, by = kb + ka, nb + na, 1.5 * (kb + ka) + (nb - kb) + 0.5 * (na - ka)
    p = (by - math.sqrt(max(0.0, by * by - 2 * n * k))) / n          # the rate without the fix that explains a loss of half best
    log = lambda hits, runs, q: sum(x * math.log(max(y, 1e-12)) for x, y in ((hits, q), (runs - hits, 1 - q)) if x)  # noqa: E731
    return math.exp(log(k, n, k / n) - log(kb, nb, p) - log(ka, na, p / 2))


def harm_together(pairs: list[tuple[tuple[int, int], tuple[int, int]]]) -> bool:
    """Every question in doubt lost a little, which alone says nothing. Together it can be too much for chance. `pairs`: (without, with)."""
    return stats.rose_together([(after, before) for before, after in pairs]) <= HARM_ALPHA
