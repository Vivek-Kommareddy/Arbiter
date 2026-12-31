"""What the watch says about a shipped fix, against worlds where the truth is known (criterion 10)."""
import pytest

from core import effect, fixes, learning, util
from tests.decision.worlds import DEEP, Shop, at_most, note, size


def _play(cfg, mp, n, seed, **kw):
    return [Shop(seed + i, **kw).watch(cfg, mp) for i in range(n)]


def test_a_useless_fix_is_rarely_called_helped(cfg, monkeypatch):
    out = _play(cfg, monkeypatch, size(120, 10_000), 1_000_000, effect_of_fix=lambda p: p)
    at_most("watch: useless fix called helped", sum(o["helped"] is True for o in out), len(out), 0.05)
    at_most("watch: useless fix called harmful", sum(o["verdict"] == "harmed" for o in out), len(out), 0.05)
    note("watch: useless fix sent back as no use", sum(o["helped"] is False and o["verdict"] != "harmed" for o in out), len(out))


def test_a_harmful_fix_is_almost_never_called_helped(cfg, monkeypatch):
    out = _play(cfg, monkeypatch, size(120, 10_000), 2_000_000, effect_of_fix=lambda p: p + 0.5 * (1 - p))
    at_most("watch: harmful fix called helped", sum(o["helped"] is True for o in out), len(out), 0.01)
    note("watch: harmful fix sent back", sum(o["helped"] is False for o in out), len(out))


def test_silence_after_a_fix_is_always_inconclusive(cfg, monkeypatch):
    out = _play(cfg, monkeypatch, size(60, 2_000), 3_000_000, effect_of_fix=lambda p: 0.02, silent_after=True)
    assert all(o["helped"] is None and o["verdict"] == "inconclusive" and o["turns_after"] == 0 and o["look"] == fixes.WATCH_LOOKS for o in out)


def test_without_a_comparison_group_nothing_is_claimed(cfg, monkeypatch):
    out = _play(cfg, monkeypatch, 10, 4_000_000, effect_of_fix=lambda p: 0.02, control=False)
    assert all(o["helped"] is None and o["compared_with"] is None for o in out)


@pytest.mark.parametrize("volume,react,least", [(1, 0.3, 0.0), (3, 0.3, 0.4), (8, 0.5, 0.9)])
def test_a_good_fix_is_found_when_enough_people_react(cfg, monkeypatch, volume, react, least):
    out = _play(cfg, monkeypatch, size(25, 1_000), 5_000_000, effect_of_fix=lambda p: 0.15 * p, volume=volume, react=react, failing=0.7)
    found = sum(o["helped"] is True for o in out)
    note(f"watch: power, failures 70% to 10%, {volume * 2} answers a day, {react:.0%} react", found, len(out))
    assert found / len(out) >= least and not any(o["helped"] is False for o in out)
