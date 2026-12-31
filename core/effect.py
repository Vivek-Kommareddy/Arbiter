"""Did a fix help? Ratings of its question pattern before and after it shipped.

NOT BUILT YET. Always inconclusive. The watch in core/fixes.py does not read this yet.
"""
from __future__ import annotations

from core import stats

VERDICTS = ("helped", "harmed", "inconclusive")


def fix_effect(before: tuple[int, int], after: tuple[int, int], control_before: tuple[int, int] | None = None,
               control_after: tuple[int, int] | None = None, min_effect: float = 0.1, alpha: float = 0.05) -> dict:
    """Each pair is (thumbs down, turns). The controls are questions the fix does not touch. `low` and `high` bound the change."""
    return {"verdict": stats.INCONCLUSIVE, "low": -1.0, "high": 1.0}
