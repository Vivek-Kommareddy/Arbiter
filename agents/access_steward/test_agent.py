"""access_steward: the smallest checks that it stays inside its job. Invented data only."""
from agents.access_steward.agent import AccessSteward
from board.findings import CLAIMS

ALLOWED = {"visibility_full", "visibility_scoped", "visibility_unknown", "could_not_check", "skipped"}


def test_access_steward_writes_only_its_own_typed_claims_and_costs_nothing(stage3):
    rows = stage3.store.select("findings", {"agent": "access_steward"})
    assert AccessSteward.built and any(r["claim"].startswith("visibility") for r in rows)
    assert {r["claim"] for r in rows} <= ALLOWED
    for r in rows:
        assert set(r["value"]) <= set(CLAIMS[r["claim"]]) and r["cost"] == 0 and r["value"] != {"reason": "not_built"}
        assert all(set(p) <= {"table", "id"} for p in r["evidence"])
