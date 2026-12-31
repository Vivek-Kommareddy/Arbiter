"""access_steward: the smallest checks that it stays inside its job. Invented data only."""
from agents.access_steward.agent import AccessSteward


def test_access_steward_has_a_seat_and_says_nothing_until_it_is_built(stage3):
    rows = stage3.store.select("findings", {"agent": "access_steward"})
    assert rows and all(r["claim"] == "skipped" and r["value"] == {"reason": "not_built"} and r["cost"] == 0 for r in rows)
    assert not stage3.store.count("messages", {"recipient": "access_steward"}) and not stage3.store.count("messages", {"sender": "access_steward"})
    assert AccessSteward.built is False
