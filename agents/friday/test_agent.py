"""friday: it supervises and never decides. Invented data only."""
from agents.friday import agent as friday
from board import messages


def test_friday_posts_no_findings_and_no_verdicts(stage3):
    assert stage3.store.count("findings", {"agent": "friday"}) == 0
    assert all(v["rule"] != "friday" for v in stage3.store.select("verdicts"))
    assert friday.charter("friday")["claims"] == []


def test_every_investigation_has_a_plan_a_belief_trail_and_a_handoff(stage3):
    cases = [c for c in stage3.store.select("cases") if c["state"] not in ("open", "enrich", "investigate")]
    assert cases
    for c in cases:
        kinds = [m["kind"] for m in stage3.store.select("messages", {"case_id": c["case_id"]}, order="seq asc")]
        assert kinds[0] == "plan" and "handoff" in kinds and ("consensus" in kinds or "dissent" in kinds), c["case_id"]
        assert stage3.store.count("beliefs", {"case_id": c["case_id"]}) >= 2


def test_every_message_renders_to_a_plain_sentence(stage3):
    for m in stage3.store.select("messages"):
        text = messages.render(m)
        assert text and text != m["kind"] and "{" not in text
