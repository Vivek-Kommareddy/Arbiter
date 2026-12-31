"""repairer: the smallest checks that it stays inside its job. Invented data only."""
from agents.repairer.agent import Repairer


def test_repairer_has_a_seat_and_says_nothing_until_it_is_built(stage3):
    rows = stage3.store.select("findings", {"agent": "repairer"})
    assert rows and all(r["claim"] == "skipped" and r["value"] == {"reason": "not_built"} and r["cost"] == 0 for r in rows)
    assert not stage3.store.count("messages", {"recipient": "repairer"}) and not stage3.store.count("messages", {"sender": "repairer"})
    assert Repairer.built is False
