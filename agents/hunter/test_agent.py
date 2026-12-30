"""hunter: the smallest checks that it stays inside its job. Invented data only."""
from board.findings import CLAIMS

ALLOWED = {'identity_differs', 'failure_region', 'skipped'}


def test_hunter_writes_only_its_own_typed_claims(stage3):
    rows = stage3.store.select("findings", {"agent": "hunter"})
    assert rows, "the agent ran on no case"
    assert {r["claim"] for r in rows} <= ALLOWED
    for r in rows:
        assert r["claim"] in CLAIMS and set(r["value"]) <= set(CLAIMS[r["claim"]])
        assert all(set(p) <= {"table", "id"} for p in r["evidence"])


def test_hunter_skips_while_reruns_are_off(stage2):
    rows = stage2.store.select("findings", {"agent": "hunter"})
    assert rows and {r["claim"] for r in rows} == {"skipped"}


def test_a_region_never_fails_more_than_it_tested(stage3):
    for r in stage3.store.select("findings", {"agent": "hunter", "claim": "failure_region"}):
        assert 0 <= r["value"]["failed"] <= r["value"]["tested"]
