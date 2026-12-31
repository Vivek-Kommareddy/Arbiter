"""diagnoser: the smallest checks that it stays inside its job. Invented data only."""
from board.findings import CLAIMS

ALLOWED = {"experiment", 'no_context_cause', 'source_healthy', 'dual_definition', 'identity_differs', 'context_cause', 'source_unhealthy'}


def test_diagnoser_writes_only_its_own_typed_claims(stage3):
    rows = stage3.store.select("findings", {"agent": "diagnoser"})
    assert rows, "the agent ran on no case"
    assert {r["claim"] for r in rows} <= ALLOWED
    for r in rows:
        assert r["claim"] in CLAIMS and set(r["value"]) <= set(CLAIMS[r["claim"]])
        assert all(set(p) <= {"table", "id"} for p in r["evidence"])


def test_diagnoser_does_not_experiment_while_reruns_are_off(stage2):
    assert stage2.store.count("reruns") == 0
    assert stage2.store.select("findings", {"agent": "diagnoser"})
