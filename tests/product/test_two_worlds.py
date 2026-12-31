"""The attack of tests/control/test_privacy_attacks.py on the new pages with their filters, orders and lists: two invented organisations
that differ only in who was mistaken, or in the verdict of a small group's case, must read the same to everyone not working on it."""
import os

from control import test_privacy_attacks as attacks
from control.test_privacy_attacks import blob, one_event_loop, still_clock  # noqa: F401
from board.schema import VERDICTS

DEEP = os.environ.get("ARBITER_DEEP") == "1"
MORE = [f"/desk/items?list={x}&page_size=200" for x in ("waiting", "held", "decided", "check_at_target")] + [f"/desk/items?list=decided&verdict={v}" for v in VERDICTS] + \
    ["/desk/items?order=due", "/desk/items?list=decided&type=explanation", "/desk/items?page_size=1", "/desk/items?page_size=1&page=2", "/desk/items?assignee=nobody", "/desk/items?overdue=true"]


def test_the_new_pages_give_nothing_away(blob, still_clock, monkeypatch):  # noqa: F811
    monkeypatch.setattr(attacks, "SCREENS", ["/desk/items", "/governance/metrics", "/overview", "/contested", "/regions", "/inbox", "/recalls", "/ops", "/quality", "/learning"])
    monkeypatch.setattr(attacks, "ASKED", MORE)
    n, found, kinds = 400 if DEEP else 25, [], {}
    for seed in range(2100, 2100 + n):
        kind, diff = attacks.attack(seed, blob, still_clock)
        kinds[kind] = kinds.get(kind, 0) + 1
        found += [(seed, kind, sorted({(k[1], k[2]) for k in diff})[:6])] if diff else []
    print(f"\n{n} organisations, {kinds}")
    assert not found, found[:8]
    assert kinds["small"] and kinds["large"]
