"""reader: the smallest checks that it stays inside its job. Invented data only."""
from board.findings import CLAIMS

ALLOWED = {'stated_expectation', 'no_expectation'}


def test_reader_writes_only_its_own_typed_claims(stage3):
    rows = stage3.store.select("findings", {"agent": "reader"})
    assert rows, "the agent ran on no case"
    assert {r["claim"] for r in rows} <= ALLOWED
    for r in rows:
        assert r["claim"] in CLAIMS and set(r["value"]) <= set(CLAIMS[r["claim"]])
        assert all(set(p) <= {"table", "id"} for p in r["evidence"])


def test_reader_costs_nothing(stage3):
    assert all(r["cost"] == 0 for r in stage3.store.select("findings", {"agent": "reader"}))
