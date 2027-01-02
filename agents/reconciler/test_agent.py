"""reconciler: the smallest checks that it stays inside its job. Invented data only."""
from board.findings import CLAIMS

ALLOWED = {"dual_definition", "certified_definition", "definition_match", "check_conflict", "reconciles", "does_not_reconcile", "could_not_check", "skipped"}


def test_reconciler_writes_only_its_own_typed_claims_and_stays_within_its_budget(stage3):
    rows = stage3.store.select("findings", {"agent": "reconciler"})
    assert rows, "the agent ran on no case"
    assert {r["claim"] for r in rows} <= ALLOWED
    for r in rows:
        assert set(r["value"]) <= set(CLAIMS[r["claim"]]) and r["cost"] <= 0.8
        assert all(set(p) <= {"table", "id"} for p in r["evidence"])


def test_a_metric_with_two_certified_definitions_is_reported(stage3):
    rows = stage3.store.select("findings", {"agent": "reconciler", "claim": "dual_definition"})
    assert rows and all(r["value"]["definitions"] >= 2 for r in rows)
