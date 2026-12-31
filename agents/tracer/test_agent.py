"""tracer: the smallest checks that it stays inside its job. Invented data only."""
from board.findings import CLAIMS

ALLOWED = {'rating_split', 'impact', 'could_not_check'}


def test_tracer_writes_only_its_own_typed_claims(stage3):
    rows = stage3.store.select("findings", {"agent": "tracer"})
    assert rows, "the agent ran on no case"
    assert {r["claim"] for r in rows} <= ALLOWED
    for r in rows:
        assert r["claim"] in CLAIMS and set(r["value"]) <= set(CLAIMS[r["claim"]])
        assert all(set(p) <= {"table", "id"} for p in r["evidence"])


def test_impact_is_a_tier_from_zero_to_three(stage3):
    for r in stage3.store.select("findings", {"agent": "tracer", "claim": "impact"}):
        assert r["value"]["tier"] in (0, 1, 2, 3)
