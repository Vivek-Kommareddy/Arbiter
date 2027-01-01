"""What was learned from which case, and what came of it: every figure counted again from the rows."""
import pytest

from app.backend import agents_view, learned
from core import review, reasoning
from core.dossier import called
from product import stores
from product.test_case_words import CODES


@pytest.fixture(scope="module")
def taught():
    """A world in which a person corrected one verdict and confirmed the others, and the same failures came back."""
    import conftest
    w = stores.confirmed(conftest.World(investigate=True))
    case = next(c for c in w.store.select("cases", {"state": "review"}))
    review.review(w.store, w.cfg, w.platform, case["case_id"], "reviewer@example.invalid", "overturned", "The table was a stale copy.", "data_wrong")
    return w


def test_every_ruling_is_there_once_with_the_case_it_came_from(taught):
    s = taught.store
    kept = {m["scope"]: m["value"] for m in s.select("memory", {"kind": "absorbed"})}
    out = learned.rows(s, most=1000)["from"]
    assert sorted(r["case_id"] for r in out) == sorted(kept) and [r["at"] for r in out] == sorted((v["ruled"][1] for v in kept.values()), reverse=True)
    for r in out:
        v = next(v for v in s.select("verdicts", {"case_id": r["case_id"]}, order="created_at desc") if v["reviewer"] and v["review_outcome"] == "confirmed")
        said = reasoning.hypothesis_of(v["verdict"], v["sub_cause"])
        assert r["truth"] == said and f'"{called(said)}"' in r["sentence"] and len(r["taught"]) == len(r["since"]) and not CODES.search(" ".join([r["sentence"], *r["taught"], *r["since"]]))
        assert r["corrected"] == bool(s.count("verdicts", {"case_id": r["case_id"], "review_outcome": "overturned"}))
    assert any(r["corrected"] for r in out)


def test_what_it_changed_since_counts_later_cases_only(taught):
    s, r = taught.store, next(r for r in learned.rows(taught.store, 1000)["from"] if r["corrected"])
    assert r["since"][0] == "No later case has had the same evidence."
    found, case = s.select("findings", {"case_id": r["case_id"]}), s.get("cases", r["case_id"])
    for i, (cid, at) in enumerate((("later", "2999-01-01T00:00:00Z"), ("earlier", "2000-01-01T00:00:00Z"))):
        s.insert("cases", {**case, "case_id": cid})
        s.insert("findings", [{**f, "case_id": cid, "finding_id": f"{cid}{k}"} for k, f in enumerate(found)])
        s.insert("messages", {"message_id": cid, "case_id": cid, "seq": 0, "time": at, "sender": "friday", "recipient": "reviewer", "kind": "escalate", "payload": {"to": "a person", "reason": "x", "truth_then": r["truth"]}})
    out = learned.rows(s, 1000)
    assert next(x for x in out["from"] if x["case_id"] == r["case_id"])["since"][0].startswith("1 later case with the same evidence went to a person") and out["effects"]["cases_sent_to_a_person"] >= 2


def test_the_starting_belief_is_said_with_its_own_figures(taught):
    d = agents_view.learning(taught.store, taught.cfg)
    for p in d["priors"]:
        top = max(p["shift"], key=lambda x: abs(x["learned"] - x["design"]))
        assert f"{top['learned']:.0%}" in p["sentence"] and f"{top['design']:.0%}" in p["sentence"] and called(top["hypothesis"]) in p["sentence"]
    assert learned.prior_sentence({"domain": "a", "shift": []}).startswith("What was learned here comes from too few")


def test_only_a_later_investigation_that_began_with_the_playbook_counts(taught):
    """Of three later and earlier plans for the same kind of case, the one that came after the ruling and for that reason."""
    s = taught.store
    r = next(r for r in learned.rows(s, 1000)["from"] if any("removed most of the doubt" in t for t in r["taught"]))
    at, case = next(i for i, t in enumerate(r["taught"]) if "removed most" in t), s.get("cases", r["case_id"])
    s.delete("messages", {"kind": "plan"})
    led = lambda: next(x for x in learned.rows(s, 1000)["from"] if x["case_id"] == r["case_id"])["since"][at]  # noqa: E731
    for i, (when, reason) in enumerate((("2000-01-01T00:00:00Z", "playbook"), ("2999-01-01T00:00:00Z", "gain"))):
        s.insert("messages", {"message_id": f"plan{i}", "case_id": case["case_id"], "seq": i, "time": when, "sender": "friday", "recipient": "all", "kind": "plan", "payload": {"steps": ["verifier"], "reason": reason}})
    assert led() == "No later investigation has begun with it yet." and learned.rows(s, 1000)["effects"]["investigations_led"] == 1
    s.insert("messages", {"message_id": "plan9", "case_id": case["case_id"], "seq": 9, "time": "2999-01-02T00:00:00Z", "sender": "friday", "recipient": "all", "kind": "plan", "payload": {"steps": ["verifier"], "reason": "playbook"}})
    assert led().startswith("1 later investigation of this kind")
