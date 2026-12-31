"""context_keeper: the smallest checks that it stays inside its job. Invented data only."""
from agents.context_keeper.agent import ContextKeeper


def test_context_keeper_has_a_seat_and_says_nothing_until_it_is_built(stage3):
    rows = stage3.store.select("findings", {"agent": "context_keeper"})
    assert rows and all(r["claim"] == "skipped" and r["value"] == {"reason": "not_built"} and r["cost"] == 0 for r in rows)
    assert not stage3.store.count("messages", {"recipient": "context_keeper"}) and not stage3.store.count("messages", {"sender": "context_keeper"})
    assert ContextKeeper.built is False
