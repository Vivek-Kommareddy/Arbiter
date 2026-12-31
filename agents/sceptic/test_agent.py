"""sceptic: the smallest checks that it stays inside its job. Invented data only."""
from board.findings import CLAIMS

ALLOWED = {"sceptic_test", "could_not_check", "skipped"}


def test_sceptic_writes_only_its_own_typed_claims_and_is_never_evidence_for_a_cause(stage3):
    rows = stage3.store.select("findings", {"agent": "sceptic"})
    assert rows and {r["claim"] for r in rows} <= ALLOWED
    assert all(set(r["value"]) <= set(CLAIMS[r["claim"]]) for r in rows)


def test_sceptic_breaks_no_explanation_that_the_answer_key_calls_right(stage3):
    broken = {r["case_id"] for r in stage3.store.select("findings", {"agent": "sceptic", "claim": "sceptic_test"}) if r["value"]["outcome"] == "broke"}
    assert not [c for c, e, v in stage3.labelled() if c["case_id"] in broken and v["verdict"] == e["verdict"]]
