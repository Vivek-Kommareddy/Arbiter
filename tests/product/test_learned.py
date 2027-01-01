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


@pytest.mark.parametrize("was, sub, sentence", [
    ("unresolved", None, 'Arbiter could not settle it, and a person ruled "The data was wrong".'), ("belief_wrong", None, 'Arbiter said "The answer was right", and a person ruled "The data was wrong".'),
    ("ai_wrong", "wrong_source", 'Arbiter said "Read from the wrong table", and a person ruled "The data was wrong".')])
def test_a_lesson_says_what_the_verdict_was_and_not_how_it_is_counted(was, sub, sentence):
    """A case nobody could settle is counted like one where nobody was at fault. Nobody had said that of it, and the page must not."""
    import conftest
    w = conftest.World(investigate=True)
    case = next(c for c in w.store.select("cases", {"state": "review"}))
    w.store.update("verdicts", {"case_id": case["case_id"], "superseded": False}, {"verdict": was, "sub_cause": sub})
    review.review(w.store, w.cfg, w.platform, case["case_id"], "reviewer@example.invalid", "overturned", "The table was a stale copy.", "data_wrong")
    got = next(r for r in learned.rows(w.store, 1000)["from"] if r["case_id"] == case["case_id"])
    assert got["sentence"] == sentence and got["said"] == (f"{was}:{sub}" if sub else was)


def test_a_verdict_that_settled_nothing_is_not_confirmed_as_nobodys_fault(taught):
    s, r = taught.store, next(r for r in learned.rows(taught.store, 1000)["from"] if not r["corrected"])
    kept = s.get("memory", f"absorbed:{r['case_id']}")
    s.update("memory", {"memory_id": kept["memory_id"]}, {"value": {**kept["value"], "truth": "no_fault"}})
    old = s.select("verdicts", {"case_id": r["case_id"]})
    s.update("verdicts", {"verdict_id": kept["value"]["ruled"][0]}, {"verdict": "unresolved", "sub_cause": None})
    try:
        said = next(x for x in learned.rows(s, 1000)["from"] if x["case_id"] == r["case_id"])["sentence"]
        assert said.startswith("Arbiter could not settle it, and a person confirmed that. The figure had been checked and was right")
    finally:
        s.update("memory", {"memory_id": kept["memory_id"]}, {"value": kept["value"]})
        for v in old:
            s.update("verdicts", {"verdict_id": v["verdict_id"]}, {"verdict": v["verdict"], "sub_cause": v["sub_cause"]})


def test_what_it_changed_since_counts_later_cases_only(taught):
    s, r = taught.store, next(r for r in learned.rows(taught.store, 1000)["from"] if r["corrected"])
    assert r["since"][0] == "No later case has gone to a person for this reason."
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


def test_a_lesson_from_a_case_few_people_asked_about_is_withheld(taught):
    """The lesson names the verdict, and with fewer than five people about the subject that says something of one of them."""
    from control.people import Api             # as governance: who decides on a case is shown it
    s, api = taught.store, Api(taught.store)
    every = [r["case_id"] for r in learned.rows(s, 1000)["from"]]
    case = s.get("cases", every[0])
    ids = [case["turn_id"], *case["turn_ids"]]
    try:
        before = [x["case_id"] for x in api("GET", "/learning", "governance").json()["learned"]["from"]]
        s.update("cases", {"case_id": case["case_id"]}, {"domain": "rare"})
        for i in ids:
            s.update("turns_redacted", {"turn_id": i}, {"domain": "rare"})
        s._reached_floor = None
        after = [x["case_id"] for x in api("GET", "/learning", "governance").json()["learned"]["from"]]
    finally:
        s.update("cases", {"case_id": case["case_id"]}, {"domain": case["domain"]})
        for i in ids:
            s.update("turns_redacted", {"turn_id": i}, {"domain": case["domain"]})
        s._reached_floor = None
        api.close()
    assert case["case_id"] in before and after == [c for c in before if c != case["case_id"]]


def test_the_newest_lessons_are_shown_when_there_are_many(taught):
    """Forty are enough for a page, and a page that showed the first four would look just as whole."""
    s, r = taught.store, next(r for r in learned.rows(taught.store, 1000)["from"])
    kept, case, n = s.get("memory", f"absorbed:{r['case_id']}"), s.get("cases", r["case_id"]), s.count("memory", {"kind": "absorbed"})
    for i in range(45):
        s.insert("cases", {**case, "case_id": f"many{i}"})
        s.insert("memory", {**kept, "memory_id": f"absorbed:many{i}", "scope": f"many{i}", "value": {**kept["value"], "ruled": [kept["value"]["ruled"][0], f"2998-01-01T00:00:{i:02d}Z"]}})
    every, page = learned.rows(s, 1000)["from"], learned.rows(s)["from"]
    assert len(every) == n + 45 and [x["case_id"] for x in page] == [f"many{i}" for i in range(44, 4, -1)]
