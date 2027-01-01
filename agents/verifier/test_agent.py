"""verifier: the smallest checks that it stays inside its job. Invented data only."""
from board.findings import CLAIMS

ALLOWED = {'answer_incorrect', 'answer_correct', 'answer_unverifiable', 'unit_or_scale_mismatch', 'could_not_check'}


def test_verifier_writes_only_its_own_typed_claims(stage3):
    rows = stage3.store.select("findings", {"agent": "verifier"})
    assert rows, "the agent ran on no case"
    assert {r["claim"] for r in rows} <= ALLOWED
    for r in rows:
        assert r["claim"] in CLAIMS and set(r["value"]) <= set(CLAIMS[r["claim"]])
        assert all(set(p) <= {"table", "id"} for p in r["evidence"])


def test_verifier_never_reads_the_original_sql():
    import inspect
    from agents.verifier import agent
    assert "sql" not in inspect.getsource(agent.Verifier.run).replace("original SQL", "").lower()
