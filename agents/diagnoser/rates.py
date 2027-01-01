"""Does taking one table or agent away make the answer come right more often? A comparison of two rates.

Genie One does not always answer the same, so one good run after a table was taken away proves nothing. A quick look at every
suspect only picks which ones to test. Then the question is asked again, afresh, both with everything in place and without
the suspect, and the two rates are compared by an exact test. The accepted chance of a false name is shared among all the
suspects that were looked at. Two suspects that both pass name nobody: taking either away also took the other's path away.

`batch(suspect)` asks a few times and returns (right, asked), or None when no more may be asked. None as the suspect is the
question with everything in place. The Diagnoser asks Genie One; the simulation in tests/investigators asks a coin.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable

from core import stats

ALPHA = 0.05              # the chance that a case blames a table that has nothing to do with it, over all its suspects
FRESH = 2                 # batches on each side of the comparison


@dataclass
class Rates:
    state: str = "open"                              # steady | intermittent | not_repeated (it is always right now) | open (could not be asked)
    base: tuple[int, int] = (0, 0)                   # (right, asked) with everything in place
    screened: dict = field(default_factory=dict)     # suspect -> (right, asked) in the quick look
    fresh: tuple[int, int] = (0, 0)
    tested: dict = field(default_factory=dict)       # suspect -> (right, asked, chance of so large a rise by luck)
    named: str | None = None
    several: bool = False


def baseline(batch: Callable, out: Rates) -> Rates:
    """Does the failure come back when the same thing is asked again?"""
    out.base = _more(batch, None, (0, 0), 1)
    if out.base[0]:
        out.base = _more(batch, None, out.base, 1)
    right, asked = out.base
    out.state = "open" if not asked else "not_repeated" if right == asked else "intermittent" if right >= 2 else "steady"
    return out


def compare(batch: Callable, suspects: list[str], out: Rates | None = None) -> Rates:
    """The whole test. A failure that comes and goes by itself is left alone: no small number of runs could say why."""
    out = out or baseline(batch, Rates())
    if out.state != "steady":
        return out
    out.screened = {s: r for s in suspects if (r := _more(batch, s, (0, 0), 1))[1]}
    likely = [s for s, (right, asked) in out.screened.items() if 2 * right > asked]
    if not likely:
        return out
    out.fresh = _more(batch, None, (0, 0), FRESH)
    for s in likely:
        r = _more(batch, s, (0, 0), FRESH)
        if r[1] and out.fresh[1]:
            out.tested[s] = (*r, stats.rose(out.fresh, r))
    rose = [s for s, (_, _, p) in out.tested.items() if p <= ALPHA / len(suspects)]
    out.named, out.several = rose[0] if len(rose) == 1 else None, len(rose) > 1
    return out


def _more(batch: Callable, suspect, so_far: tuple[int, int], times: int) -> tuple[int, int]:
    for _ in range(times):
        r = batch(suspect)
        if r is None:
            break
        so_far = (so_far[0] + r[0], so_far[1] + r[1])
    return so_far
