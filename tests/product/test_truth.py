"""Nothing Arbiter tells a person is untrue. The sentences are read by hand (by_hand.py) and held against the facts,
separately from the code that writes and checks them."""
import itertools
import os
import random
from datetime import timedelta

import pytest

from agents.steward import agent as steward
from board.schema import FIX_STATES, FIX_TYPES, SUB_CAUSES, VERDICTS
from core import outcome, truth, util
from core.store import SqliteStore
from product import by_hand, stores

DEEP = os.environ.get("ARBITER_DEEP") == "1"
AT = "2026-11-20T10:00:00.000Z"
QUESTIONS = ['What was net revenue last month?', 'Show me "active members" for 2025. And last year?', "Revenue in Q3 was 5.2? The figure was right. Why.", None]
PROOFS = [None, "passed", "failed", "inconclusive", "skipped"]
SIGHT = [None, "visibility_full", "visibility_scoped", "visibility_unknown"]


def found(claim, **value):
    return {"claim": claim, "value": value, "finding_id": claim, "agent": "x", "confidence": 0.9}


def board(verdict, rng, sight=None) -> list[dict]:
    """Findings that could stand behind a verdict, some of them missing as they are in life."""
    a, b = rng.choice([(1234567.0, 1300000.0), (12.4, 9.96), (0.0, 3.0), (-5.5, 5.5), (999.96, 1000.0), (0.042, 0.031), (0.87, 0.89), (0.004, 0.012)])
    maybe = lambda *rows: [r for r in rows if rng.random() < 0.8]        # noqa: E731
    out = [found(sight, assets=["main.a.b"])] if sight else []
    if verdict == "ai_wrong":
        out += maybe(found("answer_incorrect", answer_value=a, verified_value=rng.choice([b, None])), found("source_healthy", assets=["main.a.b"]))
    elif verdict == "data_wrong":
        out += maybe(found("answer_correct", answer_value=a, verified_value=a), found("source_unhealthy", asset="main.a.b", check=rng.choice(["freshness", "quality", "changed_just_before", "duplicate_keys"]), age_hours=rng.choice([None, 30.04, 5.0]), material=rng.choice([None, "yes", "no"])))
    elif verdict == "belief_wrong":
        out += maybe(found("answer_correct", answer_value=a, verified_value=a), found("source_healthy", assets=["main.a.b"]))
    elif verdict == "org_disagrees":
        out += maybe(found("rating_split", teams_up=["a"], teams_down=["b"], ratings=9), found("dual_definition", metric="m", definitions=rng.choice([1, 2])), found("definition_match", definition="d1", is_default=True), found("definition_match", definition="d2", is_default=False))
    if rng.random() < 0.15:         # a second check that gives another figure
        out.append(found("check_conflict", between="second_route", gap=0.3))
    if rng.random() < 0.15:         # the certified table itself, or another one
        out += [found("source_unhealthy", asset="main.a.b", check="partial_load", material="yes"), found("sql_diff", kind="source", expected_source=rng.choice(["main.a.b", "a.b", "main.c.d", ""]))]
    return out


def fix(ftype, state, cause=None, proof=None, fid="f1"):
    left = state in ("handed_off", "watching", "confirmed", "reverted")
    return {"fix_id": fid, "type": ftype, "state": state, "cause": cause, "proof": proof and {"status": proof}, "handed_off_at": AT if left else None, "created_at": AT, "draft": "d", "undo": None, "handoff_ref": None}


def primary(verdict, cause):
    return steward.FIX_FOR[cause][0] if verdict == "ai_wrong" else {"data_wrong": "data_incident", "org_disagrees": "decision_brief"}.get(verdict)


def combinations():
    """verdict and cause x fix state x proof x who may see x membership."""
    heads = [("ai_wrong", s) for s in SUB_CAUSES] + [(v, None) for v in VERDICTS if v != "ai_wrong"]
    return itertools.product(heads, FIX_STATES, PROOFS, SIGHT, ("rated down", "never rated", "same problem as before"))


def case_of(n, head, state, proof, sight, member):
    rng = random.Random(n)
    verdict, cause = head
    second = rng.choice([None, None, "ai_wrong:" + rng.choice(SUB_CAUSES), "data_wrong"]) if verdict in ("ai_wrong", "data_wrong") else None
    v = {"verdict": verdict, "sub_cause": cause, "reviewer": rng.choice([None, "somebody"]), "contributing": [{"cause": second}] if second else []}
    kind, fixes = primary(verdict, cause), []
    if kind and member != "same problem as before":
        fixes.append(fix(kind, state, cause or verdict, proof))
        if second and second.split(":")[-1] != (cause or verdict):
            sub = second.split(":")[-1]
            fixes.append(fix("data_incident" if sub == "data_wrong" else steward.FIX_FOR[sub][0], rng.choice(FIX_STATES), sub, rng.choice(PROOFS), "f2"))
    earlier = [fix(kind or "ontology_page", state, cause, proof, "f9")] if member == "same problem as before" else []
    seen = [found("sql_part", part=rng.choice(["source", "measure", "window", "agent", "join", "filter", "aggregate", "rows"]), outcome=rng.choice(["same", "different", "cannot_tell"])) for _ in range(rng.choice([0, 0, 1, 3, 9]))]
    findings = seen + board(verdict, rng, sight) + (board("data_wrong", rng)[-1:] if second == "data_wrong" else [])
    q = QUESTIONS[n % len(QUESTIONS)]
    f = {"fix": {"fix_id": "f0"}, "case": {}, "verdict": v, "findings": findings, "fixes": fixes, "recalls": [], "recall": None, "question": q, "asked_at": AT, "thumb": None if member == "never rated" else "down", "earlier": earlier}
    return f, by_hand.Case(v, findings, fixes, f["thumb"], q, None, earlier)


def test_every_text_is_true_when_it_is_written_and_known_to_be_false_when_it_no_longer_is():
    texts, shapes, untrue = 0, set(), 0
    for n, combo in enumerate(combinations()):
        f, hand = case_of(n, *combo)
        v = f["verdict"]
        # as it is drafted, before anything was sent: every correction is taken as sent, because the reply waits for them
        early = steward._reply(v, {**f, "fixes": [steward._as_sent(x) for x in f["fixes"]]}) if v["verdict"] != "belief_wrong" else truth.compose(steward.names_for(v, []), f)
        now = steward._reply(v, f)
        for text in (early, now):
            assert text and not by_hand.blanks(text), (combo, text)
            rows = {r["sentence"]: r["true"] for r in truth.report(text, f)}
            assert list(rows) == list(dict.fromkeys(by_hand.sentences(text))), text
            for s, said in rows.items():
                assert said is by_hand.judge(s, hand), (combo, s, said)
        assert not by_hand.lies(now, hand) and truth.check(now, f) is True, (combo, now)
        wrong = by_hand.lies(early, hand)
        assert truth.check(early, f) is (not wrong), (combo, early)
        untrue += bool(wrong)
        texts += 2
        shapes.add(tuple(r["claim"] for r in truth.report(now, f)))
    assert texts == 2 * 17 * 13 * 5 * 4 * 3 and untrue > 1000
    print(f"\n{texts} texts over {texts // 2} different combinations, {len(shapes)} different sequences of claims, {untrue} drafts that had stopped being true: all found")


def test_no_certified_figure_is_written_unless_everybody_may_see_it_and_it_is_beyond_doubt():
    kept = 0
    for n, combo in enumerate(combinations()):
        f, hand = case_of(n, *combo)
        if hand.may_give():
            continue
        kept += hand.open_to_all()
        secret = {truth.num(x["value"]["verified_value"]) for x in f["findings"] if x["value"].get("verified_value") is not None} - {truth.num(x["value"]["answer_value"]) for x in f["findings"] if x["value"].get("answer_value") is not None}
        text = steward._reply(f["verdict"], f)
        assert not secret & {x.strip(".,") for x in text.replace(truth.quoted(f["question"]) or "\0", "").split()}, text
        assert truth.sentence("certified_figure", f) is None
    assert kept > 500


CERTIFIED, OTHER = "main.finance.revenue_daily", "main.sandbox.copy"
SICK = lambda table, material="yes": found("source_unhealthy", asset=table, check="partial_load", material=material)      # noqa: E731
DOUBTS = {"two checks differ": ([found("check_conflict", between="second_route", gap=0.3)], "two checks gave" , "two checks of it gave"),
          "the certified table was wrong": ([SICK(CERTIFIED), found("sql_diff", kind="window", expected_source="finance.revenue_daily")], "worked out from", "worked out from"),
          "a table above the certified one was wrong": ([found("source_unhealthy", asset="main.raw.orders", cited=CERTIFIED, depth=1, check="freshness", material="yes"), found("sql_diff", kind="window", expected_source=CERTIFIED)], "worked out from", "worked out from"),
          "nobody knows which table is certified": ([SICK(OTHER)], "worked out from", "worked out from"),
          "another table was wrong": ([SICK(OTHER), found("sql_diff", kind="source", expected_source=CERTIFIED)], None, None),
          "the fault did not move the figure": ([SICK(CERTIFIED, "no")], None, None), "whether it moved the figure is not known": ([SICK(CERTIFIED, "unknown")], None, None)}


@pytest.mark.parametrize("name", DOUBTS)
def test_a_figure_in_doubt_is_not_stated_to_anybody_even_when_a_person_agreed(name):
    more, recalled, said = DOUBTS[name]
    f = {**FACTS, "verdict": {**FACTS["verdict"], "reviewer": "somebody"}, "findings": FACTS["findings"] + more, "fixes": []}
    reply, draft = steward._reply(f["verdict"], f), steward._figures({"answer_value": 120.0, "verified_value": 100.0}, False, truth.doubt(f))
    recall = {"recall_id": "r", "wrong_value": 120.0, "corrected_value": 100.0, "reason": "corrected"}
    value, told = outcome.recalled(recall, f["findings"])
    shown = said is None
    assert ("The certified figure is 100." in reply, "Certified figure: 100." in draft, value, "for it is 100." in told) == (shown, shown, 100.0 if shown else None, shown)
    assert "It said 120." in reply and "Answer given: 120." in draft
    for text, why in ((reply, said), (draft, said), (told, recalled)):
        assert why is None or why in text, text


@pytest.mark.parametrize("name", DOUBTS)
def test_a_figure_in_doubt_does_not_become_a_benchmark_question(make_world, name):
    from core import pipeline
    w = make_world(reruns=True, investigate=True)
    s = w.store
    case = next(c for c, e, v in w.labelled() if v and v["verdict"] == "ai_wrong" and s.count("findings", {"case_id": c["case_id"], "claim": "answer_incorrect"}))
    for claim in ("check_conflict", "source_unhealthy", "sql_diff"):
        s.delete("findings", {"case_id": case["case_id"], "claim": claim})
    s.delete("benchmark", {"state": "active"})
    s.insert("findings", [{**x, "finding_id": util.new_id("fnd"), "case_id": case["case_id"], "created_at": util.iso()} for x in DOUBTS[name][0]])
    pipeline._learn(s, w.cfg, w.platform, s.get("cases", case["case_id"]))
    assert s.count("benchmark", {"state": "active"}) == (DOUBTS[name][1] is None)


FACTS = {
    "fix": {"fix_id": "f0"}, "case": {}, "verdict": {"verdict": "ai_wrong", "sub_cause": "wrong_source", "reviewer": None, "contributing": []}, "recalls": [], "recall": None, "earlier": [],
    "findings": [found("visibility_full", assets=["main.a.b"]), found("answer_incorrect", answer_value=120.0, verified_value=100.0)], "question": "What was net revenue last month?", "asked_at": AT, "thumb": "down",
    "fixes": [fix("ontology_page", "awaiting_approval", "wrong_source", "failed")]}
# Written by hand: each is false of FACTS, or says something nobody checked. The first group is in the words Arbiter uses,
# the second changes a figure or a question, the third is in words it does not use, among them what earlier versions sent.
FALSE = """
A correction to the definition page has been sent to the people who keep it.
A correction to the instructions of the agent has been sent to its owner.
A rule to ask first has been sent to the people who keep the instructions.
The owner of the data has been asked to decide about access.
The owner of the data has been told.
The team that runs the platform has been told.
Data governance has been asked to settle which definition stands.
In a test, the questions that had failed went right more often with it than without it.
The same problem was reported before, and what was found was passed on on 2026-11-20.
The data behind the answer was not right.
The answer matched what the table held.
One table had not been updated for 30 hours when you asked.
One table failed a quality check.
One table had changed 5 hours before you asked.
The figure was right.
We calculated it again from the certified source and got the same result.
We compared it with the certified figure, and they agree.
We found nothing wrong with the data behind it.
More than one certified definition of this figure exists.
Teams rate the same answer differently.
People do not agree on what this figure should mean.
We could not establish what went wrong.
A person read the case.
An answer you received was wrong.
An answer you received was read from data that was not right.
Corrected figure: 100.
Corrected figure: not known yet.
The answer you received: 120.
The answer used another measure than the certified one.
The answer covered another period than the one you asked for.
The answer came from an agent that is not the right one for this subject.
The definition of this figure was not written down where Genie One looks for it.
The question fits more than one certified figure, and Genie One should have asked which one was meant.
Genie One was refused access to the data, so it could not answer.
A tool stopped or ran out of time, so Genie One could not answer.
The answer counted some rows more than once.
The filters of the answer were not those of the certified figure.
The answer was calculated in another way than the certified figure.
The answer gave the figure in the wrong unit or scale.
The answer did not keep what was set earlier in the conversation.
The certified figure is not shown here, because it was not established that everybody may see it.

It said 121.
It said 12.
It said 1,200.
It said -120.
It said 100.
The certified figure is 120.
The certified figure is 100.1.
The certified figure is 1,000.
The certified figure is 10%.
The certified figure is not available.
Thank you for flagging the answer to "What was net revenue last year?".
You asked "What was gross revenue last month?".
Your question: "".

A fix has been made and checked against the questions that failed.
You were right: the answer was wrong (it said 120; the certified figure is 100).
Cause: wrong source.
The table's owner has been told.
Data governance has been asked to settle it.
A person has looked at the case and it stays on record.
Reply here and we will look again.
We fixed it.
The problem is solved.
This has been fixed.
Genie One now gives the right figure.
The fix is live.
The fix has been tested.
It will not happen again.
Your colleagues had the same problem.
Your answer was correct.
The figure you saw is correct.
Net revenue was 100.
Net revenue last month was 120.
The correct answer is 120.
Nothing was wrong with the answer.
There was no problem.
The table is up to date.
The data team has repaired the table.
An incident has been opened with the data team.
The owner has confirmed the correction.
The approver has checked the figure.
The answer was wrong, and it has been corrected.
The answer was wrong because the table was stale.
You were mistaken.
You misread the figure.
Everybody else rated this answer up.
Only you reported this.
Three other people reported this.
The certified figure is 100 and the table was late.
The model made the mistake.
Finance agrees with this figure.
Your manager has been told.
We have told everybody who used this answer.
Please ignore the earlier answer, the right one is 120.
""".strip()


def test_a_list_of_false_sentences_written_by_hand_is_caught():
    rows = [s for s in FALSE.split("\n") if s]
    assert len(rows) == len(set(rows)) >= 90
    missed = [s for s in rows if truth.check(s, FACTS) is not False]
    print(f"\n{len(rows)} false sentences, {len(rows) - len(missed)} caught")
    assert not missed
    for s in rows:              # beside sentences that are true, and wherever it stands
        assert truth.check(f"The answer was wrong. {s} It said 120.", FACTS) is False


def test_what_is_true_of_these_facts_is_not_refused():
    for s in ("The answer was wrong.", "It said 120.", "The certified figure is 100.", 'Thank you for flagging the answer to "What was net revenue last month?".', "The answer was read from a table that is not the certified one for this figure."):
        assert truth.check(s, FACTS) is True, s
    assert truth.check(steward._reply(FACTS["verdict"], FACTS), FACTS) is True


def test_a_question_cannot_say_something_for_arbiter():
    """What stands between the quotes is the person's, however it is written. A full stop or a quote inside it changes nothing."""
    for q in ('It said 5. The figure was right.', 'a "b" c', '"', "one\ntwo.  three", "ends with a quote\"", "{q} {n} \x00"):
        f = {**FACTS, "question": q}
        text = steward._reply(f["verdict"], f)
        assert truth.check(text, f) is True and "\n" not in text, text
        assert len(truth.report(text, f)) == len(truth.report(steward._reply(FACTS["verdict"], FACTS), FACTS))
    withheld = {**FACTS, "question": None}
    assert steward._reply(FACTS["verdict"], withheld).startswith("Thank you for flagging an answer. ")


def test_what_the_facts_do_not_cover_is_not_checked_and_never_true():
    """The desk may hand over less than there is (core/approvals.py `facts`). A sentence about findings is then not checked."""
    thin = {k: FACTS[k] for k in ("fix", "case", "verdict", "fixes", "recalls")}
    assert truth.check("The answer was wrong.", thin) is True and truth.check("It said 120.", thin) is None and truth.check("The figure was right.", thin) is False
    assert truth.check("A correction to the definition page has been sent to the people who keep it.", thin) is False
    assert truth.check("The answer was wrong. It said 120.", thin) is None and truth.check("", FACTS) is None and truth.check("anything", {}) is None
    assert truth.sentence("answer_said", thin) is None and truth.sentence("no such claim", FACTS) is None


def test_every_cause_and_every_type_of_fix_has_its_words():
    assert set(truth.CAUSE_SAID) == set(SUB_CAUSES)
    said = set(truth.SENT_SAID) | {"data_incident"}
    assert said == set(FIX_TYPES) - {"reply", "follow_up", "explanation", "recall_notice"}
    for name, c in truth.CLAIMS.items():
        assert c.text.endswith(".") and (c.holds is None or c.why), name
        assert [n for n, shape in truth._SHAPES.items() if shape.fullmatch(c.text.replace("{q}", '"a question"'))] == [name], name       # no sentence is taken for another


# ---- through the store and the pipeline -----------------------------------------------------------------------------------
def test_every_text_in_a_worked_workspace_is_true_or_waits(stage3):
    """The small labelled world: what waits at the desk is true now, and what is still a draft becomes true once its corrections go out."""
    s, seen = stage3.store, set()
    for f in s.select("fixes"):
        if f["type"] not in ("reply", "explanation", "follow_up", "recall_notice"):
            continue
        hand, facts = by_hand.of(s, f), truth.facts(s, f)
        lies = by_hand.lies(f["draft"], hand)
        assert truth.check(f["draft"], facts) is (not lies), f["draft"]
        assert not by_hand.blanks(f["draft"])
        assert not lies if f["state"] != "drafted" else all("sent" in x or "told" in x or "asked to" in x for x in lies), lies
        seen.add(f["type"])
    assert seen >= {"reply", "follow_up"}


def test_the_facts_read_from_the_store_are_those_the_draft_was_written_from(make_world):
    """`facts` and what the Steward has in hand must not drift apart: refreshing a reply nothing happened to since changes only what waits."""
    w = make_world(investigate=True)
    s = w.store
    for f in s.select("fixes", {"type": "reply", "state": "drafted"}):
        s.update("fixes", {"case_id": f["case_id"], "type": ("!=", "reply")}, {"state": "handed_off", "handed_off_at": AT})
        again = steward.refresh(s, f)
        assert again["draft"] == f["draft"] and truth.check(again["draft"], truth.facts(s, again)) is True


def test_a_reply_is_written_again_from_what_was_really_sent(make_world):
    w = make_world(reruns=True, investigate=True)
    s = w.store
    reply = next(f for f in s.select("fixes", {"type": "reply", "state": "drafted"}) if s.select("fixes", {"case_id": f["case_id"], "type": "ontology_page"}))
    page = s.select("fixes", {"case_id": reply["case_id"], "type": "ontology_page"})[0]
    assert "In a test," not in reply["draft"] and truth.check(reply["draft"], truth.facts(s, reply)) is False
    s.update("fixes", {"fix_id": page["fix_id"]}, {"state": "watching", "handed_off_at": AT})
    new = steward.refresh(s, reply)
    assert "In a test," in new["draft"] and s.get("fixes", reply["fix_id"])["draft"] == new["draft"] and truth.check(new["draft"], truth.facts(s, new)) is True
    s.update("fixes", {"fix_id": page["fix_id"]}, {"state": "reverted"})
    assert truth.check(new["draft"], truth.facts(s, new)) is False
    s.update("fixes", {"fix_id": reply["fix_id"]}, {"state": "awaiting_approval"})
    waiting = s.get("fixes", reply["fix_id"])
    assert steward.refresh(s, waiting)["draft"] == waiting["draft"]         # nobody's text changes while it is being read


@pytest.mark.parametrize("reason,corrected", [("corrected", 90.0), ("source_was_stale", None), ("unknown", None)])
@pytest.mark.parametrize("sight", SIGHT)
def test_a_recall_notice_says_what_is_known_and_nothing_else(stage2, reason, corrected, sight):
    s = SqliteStore(":memory:")
    s.ensure_schema()
    verdict = "ai_wrong" if reason == "corrected" else "data_wrong"
    s.insert("cases", {"case_id": "case_1", "state": "close", "turn_id": "t0", "turn_ids": ["t0"], "cause": verdict, "sub_cause": "wrong_source" if verdict == "ai_wrong" else None, "opened_at": AT})
    s.insert("verdicts", {"verdict_id": "v1", "case_id": "case_1", "verdict": verdict, "sub_cause": "wrong_source" if verdict == "ai_wrong" else None, "superseded": False, "created_at": AT})
    s.insert("turns_redacted", {"turn_id": "t1", "question": "What was net revenue in 2025?", "person_hash": "p_1", "time": AT})
    if sight:
        s.insert("findings", {"finding_id": "x", "case_id": "case_1", "agent": "access_steward", "claim": sight, "value": {}, "confidence": 1.0, "created_at": AT})
    recall = {"recall_id": "rcl_1", "case_id": "case_1", "turn_id": "t1", "person_hash": "p_1", "state": "awaiting_signoff", "wrong_value": 120.0, "corrected_value": corrected, "reason": reason, "created_at": AT}
    s.insert("recalls", recall)
    row = steward.draft_recall_notice(s, s.get("cases", "case_1"), recall, "raw text nobody may quote")
    s.update("fixes", {"fix_id": row["fix_id"]}, {"undo": {"recall_id": "rcl_1"}, "handoff_ref": None})
    f = s.get("fixes", row["fix_id"])
    assert not by_hand.lies(f["draft"], by_hand.of(s, f)) and truth.check(f["draft"], truth.facts(s, f)) is True and not by_hand.blanks(f["draft"])
    assert "Corrected figure" in f["draft"] and ("90" in f["draft"]) == (corrected is not None and sight == "visibility_full") and "raw text" not in f["draft"] and "2025" in f["draft"]


def _recalled(s, n, check, age, before=100, reason="source_was_stale", verdict="data_wrong", corrected=None, sight=None):
    """One recall: the case's question was asked at noon, this person's `before` hours earlier."""
    noon, sub = "2026-12-20T12:00:00.000Z", "wrong_source" if verdict == "ai_wrong" else None
    s.insert("cases", {"case_id": f"c{n}", "state": "close", "turn_id": f"o{n}", "turn_ids": [f"o{n}"], "cause": verdict, "sub_cause": sub, "opened_at": AT})
    s.insert("verdicts", {"verdict_id": f"v{n}", "case_id": f"c{n}", "verdict": verdict, "sub_cause": sub, "superseded": False, "created_at": noon})
    s.insert("turns_redacted", [{"turn_id": f"{who}{n}", "question": "What did we pay?", "person_hash": f"p_{who}", "time": at, "cited_assets": ["main.a.b"]} for who, at in (("o", noon), ("r", util.iso(util.parse_ts(noon) - timedelta(hours=before))))])
    s.insert("findings", [{"finding_id": f"u{n}", "case_id": f"c{n}", "agent": "lineage", "claim": "source_unhealthy", "value": {"asset": "main.a.b", "check": check, "age_hours": age}, "confidence": 0.9, "created_at": noon},
                          {"finding_id": f"w{n}", "case_id": f"c{n}", "agent": "access_steward", "claim": sight or "visibility_unknown", "value": {}, "confidence": 0.9, "created_at": noon}])
    recall = {"recall_id": f"rcl{n}", "case_id": f"c{n}", "turn_id": f"r{n}", "person_hash": "p_r", "state": "awaiting_signoff", "wrong_value": 120.0, "corrected_value": corrected, "reason": reason, "created_at": noon}
    s.insert("recalls", recall)
    row = steward.draft_recall_notice(s, s.get("cases", f"c{n}"), recall, "raw")
    s.update("fixes", {"fix_id": row["fix_id"]}, {"undo": {"recall_id": f"rcl{n}"}, "handoff_ref": None})
    return s.get("fixes", row["fix_id"])


def test_a_notice_never_repeats_what_was_measured_for_somebody_elses_question():
    """The age of a table is counted from when a question was asked. The case was asked at another time than this person's, and after the
    case is opened again its findings are those of a third. A notice says none of it, and what it does say stays true."""
    s, n = SqliteStore(":memory:"), 0
    s.ensure_schema()
    for check, age, before in itertools.product(("freshness", "changed_just_before", "quality"), (None, 5.0, 30.04, 219.98), (-300, 0, 3, 100, 400)):
        f = _recalled(s, n, check, age, before, "source_was_stale" if check == "freshness" else "unknown")
        assert " hours" not in f["draft"] and "failed" not in f["draft"] and ("One table was out of date when you asked." in f["draft"]) == (check == "freshness")
        for again in (False, True):
            if again:       # opened again for a later question, with nothing wrong with the tables this time
                s.update("findings", {"finding_id": f"u{n}"}, {"claim": "source_healthy", "value": {"assets": ["main.a.b"]}})
            assert not by_hand.lies(f["draft"], by_hand.of(s, f)) and truth.check(f["draft"], truth.facts(s, f)) is True and not by_hand.blanks(f["draft"])
        s.update("findings", {"finding_id": f"u{n}"}, {"claim": "source_unhealthy", "value": {"asset": "main.a.b", "check": check, "age_hours": age}})
        for old in ("One table had not been updated for 220 hours when you asked.", "One table had changed 220 hours before you asked.", "One table failed a quality check.", "An answer you received was wrong."):       # the case's own sentences, true for whoever asked that, and one nobody established
            assert truth.check(f["draft"] + " " + old, truth.facts(s, f)) is False and old in by_hand.lies(f["draft"] + " " + old, by_hand.of(s, f))
        n += 1
    print(f"\n{n} combinations of check, age and distance")


def test_a_notice_does_not_say_what_went_wrong_with_an_answer_nobody_examined():
    """The figure of this answer was checked and is wrong. What went wrong was established for the case's question, and the notice says so."""
    s = SqliteStore(":memory:")
    s.ensure_schema()
    f = _recalled(s, 1, "quality", None, 48, "corrected", verdict="ai_wrong", corrected=100.0)
    assert "With a question like yours, the answer was read from a table that is not the certified one for this figure." in f["draft"] and "failed" not in f["draft"]
    assert not any(line.startswith("The answer was") for line in f["draft"].split("\n"))


def test_two_figures_that_differ_never_look_the_same():
    """Shares, small averages and near misses: each is shown within a thousandth of itself, and the two are never one."""
    rng, n = random.Random(7), 0
    pairs = [(0.042, 0.031), (1.01, 1.04), (12.31, 12.34), (0.87, 0.89), (0.004, 0.012), (999.96, 1000.0), (1000.4, 1000.0), (0.0, 0.0004), (-0.02, 0.02), (1234.561, 1234.564), (2e6, 2e6 + 0.5)]
    pairs += [(a, a * (1 + rng.choice([-1, 1]) * 10 ** rng.uniform(-6, 1))) for a in (rng.choice([-1, 1]) * 10 ** rng.uniform(-6, 9) for _ in range(20000 if DEEP else 2000))]
    for a, b in pairs:
        x, y = truth.num(a, b), truth.num(b, a)
        assert x != y and by_hand.close(x, a) and by_hand.close(y, b), (a, b, x, y)
        assert by_hand.close(truth.num(a), a) and "e" not in x and not x.endswith((".", ".0")), (a, x)
        n += 1
    f = {**FACTS, "findings": [found("visibility_full", assets=["main.a.b"]), found("answer_incorrect", answer_value=0.042, verified_value=0.031)]}
    text = steward._reply(f["verdict"], f)
    assert "It said 0.042." in text and "The certified figure is 0.031." in text and truth.check(text, f) is True
    assert truth.check("The answer was wrong. It said 0.0. The certified figure is 0.0.", f) is False
    print(f"\n{n} pairs")


# ---- at the door -----------------------------------------------------------------------------------------------------------
def _held_reply(w):
    """A correction that was sent, with its reply approved. The target of the reply was down, so it is still here."""
    from core import approvals, pipeline
    s, p = w.store, w.platform
    case = next(c for c, e, v in w.labelled() if v and v["sub_cause"] == "wrong_source")
    for f in s.select("fixes", {"case_id": case["case_id"], "state": "awaiting_approval"}):
        approvals.decide(s, w.base, p, f["fix_id"], "approver@example.invalid", "approved", "Checked by hand against the source.")
    pipeline.carry_on(s, w.base, p, case["case_id"])
    reply = next(f for f in s.select("fixes", {"case_id": case["case_id"], "type": "reply"}) if f["state"] == "awaiting_approval")
    p.send = lambda fix, case: (_ for _ in ()).throw(ConnectionError("connector down"))
    out = approvals.decide(s, w.base, p, reply["fix_id"], "approver@example.invalid", "approved", "Checked by hand against the source.")
    assert out["state"] == "failed" or s.get("fixes", reply["fix_id"])["state"] in ("failed", "approved")
    del p.send
    return case, s.get("fixes", reply["fix_id"]), p


@pytest.mark.parametrize("reruns", [True, False])
def test_a_reply_does_not_leave_once_the_case_is_about_somebody_elses_question(make_world, reruns):
    """The connector was down, the case closed, and the same question failed again for somebody who never rated it. An admin sends the
    failed reply again: it thanks a person for flagging a question that is not the case's any more. It is withdrawn, and a new one is written."""
    from board import cases
    from core import approvals
    w = stores.confirmed(make_world(reruns=reruns, investigate=True, outbound=True))
    s = w.store
    case, reply, p = _held_reply(w)
    later = {**s.get("turns_redacted", case["turn_id"]), "turn_id": "later", "person_hash": "p_ffffffffffffffff", "question": "Net revenue, please", "time": util.iso()}
    s.insert("turns_redacted", later)
    s.update("cases", {"case_id": case["case_id"]}, {"state": "close", "closed_at": util.iso()})
    cases.reopen(s, s.get("cases", case["case_id"]), "the pattern failed again after its fix", "intake", {"turn_id": "later"}, turn_id="later")
    s.update("fixes", {"fix_id": reply["fix_id"]}, {"state": "failed", "handoff_ref": "error: ConnectionError"})
    now = approvals.retry_handoff(s, w.base, p, reply["fix_id"], "approver@example.invalid")
    assert now["state"] == "rejected" and "opened again" in now["reason"] and not s.count("activity_log", {"action": "fix.sent", "subject": reply["fix_id"]})


@pytest.mark.parametrize("reruns", [True, False])
def test_a_text_that_stopped_being_true_does_not_leave(make_world, reruns):
    """The findings are read at the door as well: an approved reply whose figure is not the one on record any more goes back to a person."""
    from core import approvals
    w = stores.confirmed(make_world(reruns=reruns, investigate=True, outbound=True))
    s = w.store
    case, reply, p = _held_reply(w)
    row = s.select("findings", {"case_id": case["case_id"], "claim": "answer_incorrect"})[0]
    s.update("findings", {"finding_id": row["finding_id"]}, {"value": {**row["value"], "answer_value": row["value"]["answer_value"] * 3}})
    s.update("fixes", {"fix_id": reply["fix_id"]}, {"state": "failed", "handoff_ref": "error: ConnectionError"})
    now = approvals.retry_handoff(s, w.base, p, reply["fix_id"], "approver@example.invalid")
    assert now["state"] == "awaiting_approval" and not s.count("activity_log", {"action": "fix.sent", "subject": reply["fix_id"]})


def test_the_reply_at_the_desk_says_what_the_test_of_the_fix_showed(make_world):
    """The pipeline writes a reply again once its corrections have gone out: a passed test is known only then."""
    from core import approvals, pipeline
    w = make_world(reruns=True, investigate=True, outbound=True)
    s, p, n = w.store, w.platform, 0
    for page in s.select("fixes", {"type": "ontology_page", "state": "awaiting_approval"})[:3]:
        if (page["proof"] or {}).get("status") != "passed":
            continue
        for f in s.select("fixes", {"case_id": page["case_id"], "state": "awaiting_approval"}):
            approvals.decide(s, w.base, p, f["fix_id"], "approver@example.invalid", "approved", "Checked by hand against the source.")
        pipeline.carry_on(s, w.base, p, page["case_id"])
        reply = s.select("fixes", {"case_id": page["case_id"], "type": "reply"})[0]
        assert reply["state"] == "awaiting_approval" and "In a test, the questions that had failed went right more often" in reply["draft"] and not by_hand.lies(reply["draft"], by_hand.of(s, reply))
        n += 1
    assert n


def test_a_reviewers_cause_that_the_sql_contradicts_is_not_told_as_a_fact():
    same, other = found("sql_part", part="source", outcome="same"), found("sql_part", part="source", outcome="different")
    for rows, said in (([], True), ([same], False), ([same, other], True), ([found("sql_part", part="source", outcome="cannot_tell")], True), ([found("sql_part", part="window", outcome="same")], True)):
        f = {**FACTS, "findings": FACTS["findings"] + rows}
        text = steward._reply(f["verdict"], f)
        assert ("not the certified one" in text) == said and "The answer was wrong." in text and truth.check(text, f) is True


def test_a_recall_is_held_against_the_rating_of_the_person_it_goes_to():
    """The person whose case it is rated the answer down. This one did not, or did when the other had not."""
    s = SqliteStore(":memory:")
    s.ensure_schema()
    for n, (theirs, origins) in enumerate(((None, "down"), ("up", "down"), ("down", None), ("down", "up"))):
        f = _recalled(s, n, "freshness", 30.0)
        s.insert("signals", [{"turn_id": f"o{n}", "thumb": origins}, {"turn_id": f"r{n}", "thumb": theirs}])
        assert truth.check("Thank you for flagging an answer.", truth.facts(s, f)) is (theirs == "down")


def test_a_sentence_that_repeats_the_verdict_is_true_of_that_verdict_alone():
    """By hand, for the five sentences that need no more than the verdict, over every verdict and every cause. An answer that never
    came, and a question Genie One should have asked, are faults of its own, and no answer of theirs was wrong."""
    nothing_came = {"access_gap", "tool_error", "should_have_asked"}
    only = {"The answer was wrong.": "ai_wrong", "The figure was right.": "belief_wrong", "People do not agree on what this figure should mean.": "org_disagrees", "We could not establish what went wrong.": "unresolved"}
    for verdict, cause in [(v, c) for v in VERDICTS for c in (SUB_CAUSES if v == "ai_wrong" else [None])]:
        f = {**FACTS, "verdict": {"verdict": verdict, "sub_cause": cause, "causes": []}}
        for text, needs in only.items():
            assert truth.check(text, f) is (verdict == needs and not (text == "The answer was wrong." and cause in nothing_came)), (text, verdict, cause)
