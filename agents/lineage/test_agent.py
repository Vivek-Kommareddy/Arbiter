"""lineage: the smallest checks that it stays inside its job. Invented data only."""
from board.findings import CLAIMS

ALLOWED = {"source_unhealthy", "source_healthy", "source_changed", "source_unknown", "experiment", "could_not_check", "skipped"}


def test_lineage_writes_only_its_own_typed_claims_and_costs_nothing(stage3):
    rows = stage3.store.select("findings", {"agent": "lineage"})
    assert rows, "the agent ran on no case"
    assert {r["claim"] for r in rows} <= ALLOWED
    for r in rows:
        assert set(r["value"]) <= set(CLAIMS[r["claim"]]) and r["cost"] == 0
        assert all(set(p) <= {"table", "id"} for p in r["evidence"])


def test_a_case_never_holds_both_a_healthy_and_an_unhealthy_source(stage3):
    seen = {}
    for r in stage3.store.select("findings", {"agent": "lineage"}):
        seen.setdefault(r["case_id"], set()).add(r["claim"])
    assert any("source_unhealthy" in s for s in seen.values()) and any("source_healthy" in s for s in seen.values())
    assert not any({"source_unhealthy", "source_healthy"} <= s for s in seen.values())
