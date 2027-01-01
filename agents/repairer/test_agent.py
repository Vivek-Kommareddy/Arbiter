"""repairer: the smallest checks that it stays inside its job. Invented data only."""
from board.findings import CLAIMS

ALLOWED = {"minimal_repair", "no_single_repair", "gap_part", "experiment", "could_not_check", "skipped"}


def test_repairer_writes_only_its_own_typed_claims_and_names_no_cause(stage3):
    rows = stage3.store.select("findings", {"agent": "repairer"})
    assert rows and {r["claim"] for r in rows} <= ALLOWED
    assert all(set(r["value"]) <= set(CLAIMS[r["claim"]]) for r in rows)


def test_repairer_says_that_it_had_no_certified_query_to_work_with(stage3):
    """The seeded workspace has an ontology and no certified routes: a wrong answer there cannot be recomputed."""
    said = [r["value"] for r in stage3.store.select("findings", {"agent": "repairer", "claim": "could_not_check"})]
    assert said and all(v == {"what": "route", "reason": "not_configured"} for v in said)
