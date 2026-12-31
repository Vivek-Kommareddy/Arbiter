"""context_keeper: the smallest checks that it stays inside its job. Invented data only."""
from agents.context_keeper.agent import ContextKeeper
from board.findings import CLAIMS

ALLOWED = {"resolved_request", "context_lost", "context_overcarried", "ambiguous_slot", "could_not_check", "skipped"}


def test_context_keeper_writes_only_its_own_typed_claims_and_costs_nothing(stage3):
    rows = stage3.store.select("findings", {"agent": "context_keeper"})
    assert ContextKeeper.built and any(r["claim"] == "resolved_request" for r in rows)
    assert {r["claim"] for r in rows} <= ALLOWED
    for r in rows:
        assert set(r["value"]) <= set(CLAIMS[r["claim"]]) and r["cost"] == 0 and r["value"] != {"reason": "not_built"}
        assert all(set(p) <= {"table", "id"} for p in r["evidence"])
