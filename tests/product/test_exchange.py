"""What the agents said to each other: every message in plain words, and the counts beside them made again by hand."""
import re
from collections import Counter, defaultdict

import pytest

from agents.friday import agent as friday
from app.backend import exchange
from core import reasoning
from product.test_case_words import CODES


def _cases(w):
    s = w.store
    for c in s.select("cases"):
        rows = s.select("messages", {"case_id": c["case_id"]}, order="seq asc")
        if rows:
            yield c, rows, s.select("beliefs", {"case_id": c["case_id"]}, order="step asc"), s.select("findings", {"case_id": c["case_id"]}, order="created_at asc")


def test_every_observation_the_belief_knows_has_words():
    n = 0
    for variable, outcomes in reasoning.LIKELIHOOD.items():
        for o in outcomes:
            said = exchange.seen(variable, o)
            assert not said.startswith(f"{variable}:") and not CODES.search(said) and ":" not in said, (variable, o, said)
            n += 1
    print(f"\n{n} observations")


def test_every_message_of_every_case_reads_as_a_sentence(stage3):
    n = Counter()
    for _, rows, _, _ in _cases(stage3):
        for m in rows:
            if m["kind"] == "report":       # said by its findings
                continue
            said = exchange.says(m)
            assert not re.match(r'[a-z]+\b(?![._])', said), (m["kind"], said)
            assert said.rstrip()[-1] in ".?" and not CODES.search(said) and "AI wrong" not in said and " · " not in said and "bits" not in said and not re.search(r"\b\w+_\w+\b", re.sub(r"[\w$-]+\.[\w.$-]+|agent:\S+", "", said)), (m["kind"], m["payload"], said)
            n[m["kind"]] += 1
    assert len(n) >= 9, n
    print(f"\n{sum(n.values())} messages, {dict(n)}")


def test_who_gave_way_is_read_from_the_answer(stage3):
    """An objection that is conceded changed the mind of the one it was put to. One that is upheld left that of the one who asked with nothing to add."""
    seen = Counter()
    for _, rows, beliefs, findings in _cases(stage3):
        out = exchange.story(rows, beliefs, findings)
        asked = [m for m in rows if m["kind"] in ("objection", "challenge")]
        assert [x["message_id"] for x in out["exchanges"]] == [m["message_id"] for m in asked]
        for m, x in zip(asked, out["exchanges"]):
            answer = next(a for a in rows if a["reply_to"] == m["message_id"])
            want = {"conceded": m["recipient"], "upheld": m["sender"], "refuted": m["sender"]}.get(answer["payload"]["outcome"])
            assert x["gave_way"] == want and x["outcome"] == answer["payload"]["outcome"] and x["asks"].endswith(("?", ".")) and x["answers"] and not CODES.search(x["answers"] + x["sentence"])
            seen[x["outcome"]] += 1
    assert len(seen) >= 3, seen


def _front(trail):
    """By hand: after each step, the explanation that holds more than 30% and is ten points ahead of every other, kept until another one does."""
    out, held = [], None
    for b in trail:
        p = b["posterior"]
        held = next((h for h in p if p[h] > 0.30 and all(p[h] - p[o] >= 0.10 - 1e-9 for o in p if o != h)), held)
        out.append(held)
    return out


def test_what_moved_the_belief_is_counted_from_the_belief(stage3):
    turned = quiet = 0
    for _, rows, beliefs, findings in _cases(stage3):
        out = exchange.story(rows, beliefs, findings)
        assert [t["agent"] for t in out["turns"]] == [m["sender"] for m in rows if m["kind"] == "report"]
        now, front = {b["after"]: b for b in beliefs}, _front(beliefs)
        new = {beliefs[n]["after"] for n in range(1, len(beliefs)) if front[n] != front[n - 1]}
        for t in out["turns"]:
            if t["agent"] not in now:           # it was sent after the verdict, and moved no belief
                assert t["agent"] in friday.AFTER_VERDICT and t["before"] == t["after"] and (t["moved"], t["changed"], t["sentence"]) == (0.0, False, "This did not move the belief.") and t["found"]
                continue
            b, a = now[t["agent"]], beliefs[now[t["agent"]]["step"] - 1]
            shift = sum(max(0.0, b["posterior"][h] - a["posterior"][h]) for h in b["posterior"])          # what one side gained is what the other lost
            assert abs(t["moved"] - shift) < 0.006 and t["changed"] == (t["agent"] in new) and t["found"], t
            if t["quiet"]:
                assert shift < 0.036 and not t["changed"]
        assert {x["agent"] for x in out["turning"]} == new and len(out["turning"]) == len(new)
        turned, quiet = turned + len(out["turning"]), quiet + len(out["quiet"])
    assert turned >= 10 and quiet >= 10
    print(f"\n{turned} changes of the lead, {quiet} quiet reports")


def _steps(*posteriors):
    return [{"step": n, "after": None if not n else f"agent{n}", "top": max(p, key=p.get), "posterior": p} for n, p in enumerate(posteriors)]


@pytest.mark.parametrize("posteriors, changed, ends", [
    (({"a": .22, "b": .20, "c": .18}, {"a": .20, "b": .24, "c": .18}), [], "Still open: no explanation stands out."),          # two points ahead is no lead
    (({"a": .40, "b": .35}, {"a": .36, "b": .42}), [], "Still open: no explanation stands out."),                            # above the first bar, and not clear of the next
    (({"a": .30, "b": .10}, {"a": .10, "b": .30}), [], "Still open: no explanation stands out."),                            # clear of the next, and not above the first bar
    (({"a": .22, "b": .20}, {"a": .15, "b": .60}), ["agent1"], None),
    (({"a": .60, "b": .20}, {"a": .38, "b": .40}, {"a": .70, "b": .10}), [], "The explanation that stood out at the start is the one that stands out at the end."),
    (({"a": .60, "b": .20}, {"a": .38, "b": .40}, {"a": .20, "b": .70}), ["agent2"], None),
    (({"a": .60, "b": .20}, {"a": .20, "b": .70}, {"a": .40, "b": .44}), ["agent1"], "Still open: no explanation stands out.")])
def test_a_lead_changes_only_when_another_explanation_stands_out(posteriors, changed, ends):
    names = {"a": "ai_wrong:wrong_source", "b": "data_wrong", "c": "belief_wrong"}
    trail = _steps(*({names[h]: p for h, p in one.items()} for one in posteriors))
    rows = [{"message_id": f"m{b['step']}", "kind": "report", "sender": b["after"], "recipient": "friday", "reply_to": None, "payload": {}, "cost": 0.0, "time": "2026-10-01T00:00:00Z"} for b in trail[1:]]
    out = exchange.story(rows, trail, [])
    assert [x["agent"] for x in out["turning"]] == changed == [t["agent"] for t in out["turns"] if t["changed"]] and out["ends"] == ends
    for t, b in zip(out["turns"], trail[1:]):
        clear = any(p > .30 and all(p - q >= .0999 for o, q in b["posterior"].items() if o != h) for h, p in b["posterior"].items())
        assert clear or t["sentence"].startswith("Still open: no explanation stands out. The likeliest is ") or t["moved"] < exchange.STILL
        assert ("This put" in t["sentence"]) is t["changed"]


@pytest.mark.parametrize("replaced", [False, True], ids=["as the rules left it", "after people replaced some"])
def test_an_agents_worth_is_counted_from_the_verdicts_that_stand(replaced, make_world):
    """By hand: a finding is used when its claim is in the list the verdict rests on. An agent counts once for a verdict, and a verdict
    that was replaced counts for nobody: each one here rested on a finding of an agent that the verdict in its place does not rest on."""
    s, used, turned = make_world(reruns=True, investigate=True).store, defaultdict(set), defaultdict(int)
    if replaced:
        rows = s.select("verdicts", {"superseded": False}, order="verdict_id asc")
        for v in rows[::3]:
            s.update("verdicts", {"verdict_id": v["verdict_id"]}, {"superseded": True, "created_at": "2099-01-01T00:00:00Z"})
            s.insert("verdicts", {**v, "verdict_id": v["verdict_id"] + "_new", "verdict": "unresolved", "sub_cause": None, "rule": "human_review", "support": {"for": [], "against": []}})
    for v in s.select("verdicts", {"superseded": False}):
        mine = defaultdict(set)
        for f in s.select("findings", {"case_id": v["case_id"]}):
            mine[f["claim"]].add(f["agent"])
        for c in v["support"]["for"]:
            for a in mine[c.split(".")[0]]:
                used[a].add(v["case_id"])
        name = ":".join(filter(None, (v["verdict"], v["sub_cause"])))
        trail = s.select("beliefs", {"case_id": v["case_id"]}, order="step asc")
        front = _front(trail)
        for i in range(1, len(trail)):
            turned[trail[i]["after"]] += front[i] == name and front[i - 1] != name
    got = exchange.contribution(s)
    assert {a: r["used"] for a, r in got.items() if r["used"]} == {a: len(x) for a, x in used.items()} and {a: r["turned"] for a, r in got.items() if r["turned"]} == {a: n for a, n in turned.items() if n}
    assert len({v["case_id"] for v in s.select("verdicts", {"superseded": True})}) > 5 or not replaced
    assert used["verifier"] and all(r["used"] <= r["cases"] for r in got.values())


def test_a_case_at_work_is_shown_with_what_is_found_so_far(make_world):
    w = make_world()
    s, out = w.store, exchange.live(w.store)
    assert out["now"] == [] and out["usual_ms"] is None
    case = s.select("cases", {"state": "open"}, limit=1)[0]
    s.delete("work", {"subject": case["case_id"]})
    s.insert("work", {"work_id": "w1", "kind": "advance", "subject": case["case_id"], "state": "leased", "attempts": 1, "updated_at": "2026-12-01T00:00:00Z", "created_at": "2026-12-01T00:00:00Z"})
    s.insert("findings", [{"finding_id": "a", "case_id": case["case_id"], "agent": "reader", "claim": "no_expectation", "value": {}, "confidence": 1.0, "created_at": "2026-12-01T00:00:01Z"},
                          {"finding_id": "b", "case_id": case["case_id"], "agent": "verifier", "claim": "answer_incorrect", "value": {"answer_value": 2.0, "verified_value": 4.0}, "confidence": 1.0, "created_at": "2026-12-01T00:00:02Z"}])
    now = exchange.live(s)["now"]
    assert [(x["case_id"], x["agents"]) for x in now] == [(case["case_id"], ["reader", "verifier"])] and now[0]["last"].startswith("Recomputed 4")


def test_what_waits_for_a_service_is_not_counted_with_what_waits_its_turn(store):
    work = lambda i, **more: store.insert("work", {"work_id": f"w{i}", "kind": "advance", "subject": f"case_{i}", "state": "queued", "attempts": 0, "updated_at": "2026-12-01T00:00:00Z", "created_at": "2026-12-01T00:00:00Z", **more})      # noqa: E731
    for i in range(5):
        work(i)
    for i in range(5, 8):
        work(i, waiting_on="warehouse")
    work(8, waiting_on="warehouse", kind="watch", subject="fix_1")             # not an investigation
    work(9, state="leased", waiting_on="warehouse")                            # on its way again
    out = exchange.live(store)
    assert (out["waiting"], out["held_up"]) == (5, 3)


def test_rules_that_settled_nothing_are_not_said_to_have_cleared_anybody():
    """A verdict that settles nothing is counted as "nobody was at fault". The rules did not say that, and the thread must not."""
    agreed = exchange.says({"kind": "consensus", "payload": {"verdict": "unresolved", "sub_cause": None, "rule": "none", "p": 0.1}})
    not_so = exchange.says({"kind": "dissent", "payload": {"rules": "no_fault", "belief": "ai_wrong:wrong_source", "p": 0.9, "rule": "none"}})
    assert all("settle nothing" in x and "at fault" not in x for x in (agreed, not_so)) and "Read from the wrong table" in not_so
