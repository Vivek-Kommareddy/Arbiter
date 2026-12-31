"""Invented worlds with a known truth, played through the real functions, to measure how often they are wrong.

A world is drawn at random: how often each question fails, how often people react, how much was asked, what else moved
in the workspace at the same time. Each has its own seed, so N worlds are N different inputs. The normal suite plays a
few hundred of each kind; ARBITER_DEEP=1 plays 10,000. A limit is checked against the exact lower bound of the measured
rate: a rate that is really within the limit fails the check about once in a thousand runs, whatever the number of worlds."""
from __future__ import annotations

import os
import random
from datetime import datetime, timedelta, timezone

from core import stats, util
from core.store import SqliteStore

DEEP = os.environ.get("ARBITER_DEEP") == "1"
NOW = datetime(2026, 6, 1, 12, tzinfo=timezone.utc)
REPORT: list[str] = []          # every measured rate, printed at the end of a run with -s and copied into docs/statistics.md


def size(small: int, deep: int = 10_000) -> int:
    return deep if DEEP else small


def note(name: str, hits: int, n: int) -> float:
    low, high = stats.binom_interval(hits, n)
    REPORT.append(f"{name}: {hits}/{n} = {hits / n:.2%} (95% range {low:.2%} to {high:.2%})" if n else f"{name}: nothing seen")
    print(REPORT[-1])
    return hits / n if n else 0.0


def at_most(name: str, hits: int, n: int, limit: float) -> None:
    """The measured rate does not contradict `rate <= limit`. In a deep run the rate itself must be within it."""
    rate = note(name, hits, n)
    assert stats.lower(hits, n, 0.001) <= limit, f"{name}: {rate:.2%} is above {limit:.0%}"
    if DEEP:
        assert rate <= limit, f"{name}: {rate:.2%} is above {limit:.0%}"


def at_least(name: str, hits: int, n: int, limit: float) -> None:
    rate = note(name, hits, n)
    assert stats.upper(hits, n, 0.001) >= limit, f"{name}: {rate:.2%} is below {limit:.0%}"
    if DEEP:
        assert rate >= limit, f"{name}: {rate:.2%} is below {limit:.0%}"


def shifted(p: float, how: str, by: float) -> float:
    """What happens to a failure rate when the whole workspace moves: by points, in proportion, or in the odds."""
    if how == "points":
        q = p + by
    elif how == "ratio":
        q = p * (1 + by)
    else:
        o = p / (1 - p) * (1 + by)
        q = o / (1 + o)
    return min(0.98, max(0.02, q))


SHIFTS = [("points", 0.0), ("points", -0.15), ("points", 0.15), ("ratio", -0.3), ("ratio", 0.3), ("odds", -0.4), ("odds", 0.6)]


class Shop:
    """One shipped fix in a small workspace. Every day people ask the fixed questions and others, and some react."""

    def __init__(self, seed: int, effect_of_fix, volume=None, react=None, silent_after=False, control=True, failing=None):
        self.store = store = SqliteStore(":memory:")
        store.ensure_schema()
        r = self.rng = random.Random(seed)
        self.failing = failing or r.uniform(0.3, 0.9)
        self.others = r.uniform(0.1, 0.6)
        self.react = react or r.uniform(0.1, 0.6)
        self.volume = volume or r.choice([1, 3, 8])          # questions a day in the region
        self.how, self.by = r.choice(SHIFTS)                 # what the workspace did at the same time
        base = shifted(self.failing, self.how, self.by)
        self.fixed = min(0.98, max(0.02, effect_of_fix(base)))
        self.silent = silent_after
        sent = NOW - timedelta(days=14)
        self.sent = util.iso(sent)
        rows, scores, opener = [], [], None
        for day in range(-60, 28):
            late = day >= 0
            groups = [("own", self.volume, self.fixed if late else self.failing), ("near", self.volume, self.fixed if late else self.failing)]
            groups += [("other", 8, shifted(self.others, self.how, self.by) if late else self.others)] if control else []
            for key, n, p in groups:
                for i in range(n):
                    t = util.iso(sent + timedelta(days=day, minutes=r.uniform(1, 1400)))
                    heard = r.random() < self.react and not (late and self.silent)
                    bad = r.random() < p
                    turn = {"turn_id": f"{key}{day}-{i}", "time": t, "pattern_key": key, "domain": "claims", "status": "ok", "cited_assets": []}
                    rows.append(turn)
                    scores.append({"turn_id": turn["turn_id"], "satisfaction": 0.5, "basis": (["thumb_down"] if bad else ["thumb_up"]) if heard else ["follow_ups"]})
                    # The case opens with the first complaint about its own question, some days before the fix ships.
                    if key == "own" and day >= -20 and not late and bad and heard and (opener is None or t < opener["time"]):
                        opener = turn
        opener = opener or next(t for t in rows if t["pattern_key"] == "own" and t["time"] < self.sent)
        store.insert("turns_redacted", rows)
        store.insert("scores", scores)
        store.insert("cases", {"case_id": "c", "turn_id": opener["turn_id"], "turn_ids": [opener["turn_id"]], "pattern_key": "own", "domain": "claims", "state": "learn", "reopened": 0, "planted": False})
        store.insert("findings", {"finding_id": "f", "case_id": "c", "agent": "hunter", "claim": "failure_region", "value": {"failing_keys": ["near"], "tested": 2, "failed": 2}, "confidence": 0.9})
        store.insert("fixes", {"fix_id": "x", "case_id": "c", "type": "ontology_page", "state": "watching", "mode": "manual", "handed_off_at": self.sent, "watch_until": util.iso(NOW - timedelta(minutes=1))})

    def watch(self, cfg, monkeypatch) -> dict:
        """Run the real watch until it settles, moving the clock as the days would."""
        from core import fixes
        for day in range(0, 60, 1):
            now = NOW + timedelta(days=day)
            monkeypatch.setattr(util, "_NOW_OVERRIDE", now)
            hide = {"time": (">", util.iso(now))}
            if self.store.select("fixes", {"fix_id": "x"})[0]["watch_until"] > util.iso(now):
                continue
            held = self.store.select("turns_redacted", hide)
            self.store.delete("turns_redacted", hide)               # tomorrow's questions have not been asked yet
            out = fixes.watch(self.store, cfg, None)
            self.store.insert("turns_redacted", held)
            assert out and not out[0].get("error"), out
            if out[0]["final"]:
                return out[0]
        raise AssertionError("the watch never settled")
