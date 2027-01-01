"""Another set of eyes (tests/product/eyes.py) over played histories: every sentence that is sent, at the moment it leaves, and
every sentence the case, desk and My feedback pages show at the end. Then the eyes themselves are tested with planted untruths.

Five histories that differ in the day they end and in who asks what. All five hold the same labelled questions of the last
days, so the cases of two histories overlap. What a page writes around these sentences in its own code is not read here."""
import itertools
import os
import re
from collections import Counter, defaultdict

import pytest
from fastapi.testclient import TestClient

from app.backend import guard, main
from core import privacy, util
from core.config import Config
from core.store import SqliteStore
from product import eyes, stores
from product.test_history import Clock

DEEP = os.environ.get("ARBITER_DEEP") == "1"
DAYS = 60 if DEEP else 5
ENDS = [("2026-12-30T18:05:00Z", 11), ("2026-12-09T08:40:00Z", 12), ("2026-11-17T22:15:00Z", 13), ("2027-01-22T13:00:00Z", 14), ("2026-10-26T06:30:00Z", 15)]
STAFF = {"x-arbiter-dev-user": "priya.admin@example.invalid"}


def read(sentence, rows, want=None):
    """What is wrong with a sentence, or None. `want`: what the page itself says about it, which must be what is so."""
    try:
        got = eyes.judge(sentence, rows)
    except eyes.NoRule:
        return "no rule"
    return None if got is None or got == (True if want is None else want) else f"the page calls it {want}" if want is not None else "untrue"


def kinds(faults):
    """Faults of one kind once, with how often and one example: (where, sentence, case, what is wrong)."""
    by = {}
    for where, x, cid, bad in faults:
        by.setdefault((where, re.sub(r'"[^"]*"|`[^`]*`|[\d][\d,.:-]*', "N", x)[:90], bad), []).append((x, cid))
    return "\n".join(f"{len(v):4} {k[0]} | {k[2]} | {v[0][0][:260]} | {v[0][1]}" for k, v in sorted(by.items(), key=lambda kv: -len(kv[1])))


def shown(client, db, people):
    """(place, sentence, rows, what the page says of it) for everything in words that the three pages show."""
    get = lambda url, head: client.get(url, headers=head).json()      # noqa: E731
    for (cid,) in db.execute("select case_id from cases where planted = 0").fetchall():
        d, r = get(f"/api/cases/{cid}", STAFF), eyes.Rows(db, cid)
        e = d["evidence"]
        if d.get("withheld"):       # fewer than five people had asked about the subject by then: the page shows nothing it would have to be right about
            assert not e and not any(get(f"/api/cases/{cid}/investigation", STAFF)["story"].values()), cid
            continue
        for part in ("causes", "statements", "experiments", "sql_parts"):
            yield from ((f"case, {part}", x["sentence"], r, None) for x in e[part] or [])
        yield from (("case, gaps", x, r, None) for x in e["gaps"])
        yield "case, who may see it", e["visibility"]["sentence"], r, None
        yield "case, what is next", e["next"]["sentence"], r, None
        yield from (("case, its way", x["sentence"], r, x["done"]) for x in e["next"]["steps"])
        yield from agents(get(f"/api/cases/{cid}/investigation", STAFF), r, [x["sentence"] for x in e["statements"] or []])
        for f in d["fixes"]:
            own = eyes.Rows(db, cid, next(x for x in r.fixes if x["fix_id"] == f["fix_id"]))
            yield from (("case, unsent texts", x["sentence"], own, x["true"]) for x in f.get("claims") or [])
    for fid, cid in db.execute("select fix_id, case_id from fixes where state = 'awaiting_approval'").fetchall():
        d, own = get(f"/api/desk/items/{fid}", STAFF), eyes.Rows(db, cid, dict(next(x for x in eyes.Rows(db, cid).fixes if x["fix_id"] == fid)))
        yield from (("desk, the draft", x["sentence"], own, x["true"]) for x in d["claims"])
        if own.to["type"] not in eyes.TO_PEOPLE:
            yield from (("desk, the draft", s, own, None) for s in eyes.cut(d["item"]["draft"]))
        for s in (d["after"], (d["proof"] or {}).get("sentence"), (d["blast_radius"] or {}).get("sentence"), d["item"]["patch_sentence"]):
            if s:
                yield "desk, around the draft", s, own, None
    for who in people:
        d = client.get("/api/my-feedback", headers={"x-arbiter-dev-user": who, "x-arbiter-dev-role": "none"}).json()
        for f in d["feedback"]:
            own = db.execute("select case_id from cases, json_each(cases.turn_ids) where json_each.value = ?", (f["turn_id"],)).fetchone()
            if own is None:
                assert f["status"] in ("thanks", "received"), f
                continue
            r = eyes.Rows(db, own[0])
            r.asked = r.all("turns_redacted", "turn_id = ?", f["turn_id"])[0]
            yield from (("my feedback", s, r, None) for s in (f["sentence"], f["next"], f["note"]) if s)
            if f["reply"]:
                yield from (("my feedback, whose question", s, r, None) for s in eyes.cut(f["reply"]) if s.startswith("You asked "))
        for x in d["recalls"]:
            cid = db.execute("select case_id from recalls where recall_id = ?", (x["recall_id"],)).fetchone()[0]
            yield "my feedback, taken back", x["sentence"], eyes.Rows(db, cid, {"undo": {"recall_id": x["recall_id"]}}), None


def agents(d, r, stated):
    """What the agents did, as the investigation tab and the board tell it: each message, each step, each exchange."""
    rows = {m["message_id"]: m for m in r.talk()}
    assert {m["message_id"] for m in d["messages"]} == set(rows)
    for m in d["messages"]:
        own = r.beside(rows[m["message_id"]])
        if m["kind"] != "report":
            yield f"agents, {m['kind']}", m["text"], own, None
            continue
        left = m["text"]                    # a report is its findings one after another, and the page of the case shows each of them too
        for x in sorted({*stated, *(x["sentence"] for t in d["story"]["turns"] for x in t["trials"]), *(s for t in d["story"]["turns"] for s in t["found"])}, key=len, reverse=True):
            if x in left:
                left = left.replace(x, "")
                yield "agents, report", x, own, None
        n = sum(f["claim"] == "experiment" and f["agent"] == m["sender"] for f in r.found)
        if not re.fullmatch(rf"{n} trials?\.", left.strip()) and left.strip():
            yield "agents, report", left.strip(), own, None
    for t in d["story"]["turns"]:
        own = r.beside(rows[t["message_id"]])
        yield from (("agents, found", x, own, None) for x in t["found"])
        yield from (("agents, tried", x["sentence"], own, None) for x in t["trials"])
        if t["sentence"]:
            yield "agents, what it moved", t["sentence"], own, None
    for x in d["story"]["exchanges"]:
        m = rows[x["message_id"]]
        back = next((y for y in rows.values() if y["reply_to"] == m["message_id"]), None)
        yield "agents, asked", x["asks"], r.beside(m), None
        if x["answers"]:
            yield "agents, answered", x["answers"], r.beside(back), None
        yield "agents, how it ended", x["sentence"], r.beside(m), None
        assert x["gave_way"] == {"conceded": m["recipient"], "upheld": m["sender"], "refuted": m["sender"]}.get((back or {"payload": {}})["payload"].get("outcome")), x
    for x in d["story"]["turning"]:
        mine = next(t for t in d["story"]["turns"] if t["agent"] == x["agent"] and t["sentence"] == x["sentence"])
        assert set(x["evidence"]) <= {*mine["found"], *(y["sentence"] for y in mine["trials"])} and mine["changed"]


@pytest.fixture(scope="module", params=ENDS, ids=lambda p: f"{p[0][:10]}-{p[1]}")
def played(request):
    from fixtures import history
    s, clock, real, sent, people = stores.empty(), Clock(request.param[0]), SqliteStore.update, [], set()
    hash_person = privacy.hash_person

    def noted(email, cfg):
        people.add(str(email))
        return hash_person(email, cfg)

    def update(self, table, where, values, *a, **k):
        n = real(self, table, where, values, *a, **k)
        if self is s and table == "fixes" and values.get("handed_off_at") and where.get("fix_id"):
            f = self.get("fixes", where["fix_id"])
            if f["state"] in eyes.OUT:
                r = eyes.Rows(self._db, f["case_id"])
                r = eyes.Rows(self._db, f["case_id"], next(x for x in r.fixes if x["fix_id"] == f["fix_id"]))
                sent.extend((f["fix_id"], f["type"], x, read(x, r)) for x in eyes.cut(f["draft"]))
        return n
    with pytest.MonkeyPatch.context() as m:
        m.setattr(SqliteStore, "update", update)
        m.setattr(privacy, "hash_person", noted)
        for name, fn in (("now", clock.now), ("set_clock", clock.set), ("advance", clock.advance), ("new_id", clock.new_id)):
            m.setattr(util, name, fn)
        history.play(s, Config.load(), days=DAYS, seed_value=request.param[1])
        m.setattr(main, "STORE", s)
        m.setattr(guard.RATES, "take", lambda *a, **k: None)
        seen = list(shown(TestClient(main.app), s._db, sorted(p for p in people if "@" in p)))
    yield s, sent, seen


def test_every_sentence_was_true_when_it_left(played):
    s, sent, _ = played
    bad = kinds((kind, x, fix, why) for fix, kind, x, why in sent if why)
    assert not bad, "\n" + bad
    left = {f["fix_id"] for f in s.select("fixes") if f["handed_off_at"]}
    assert {x[0] for x in sent} == left and len(left) >= 20
    print(f"\n{len(sent)} sentences in {len(left)} texts that left")


def test_every_sentence_that_is_shown_is_true(played):
    _, _, seen = played
    wrong = [(where, x, r.id, bad) for where, x, r, want in seen for bad in [_step(x, r, want) if where == "case, its way" else read(x, r, want)] if bad]
    assert not wrong, "\n" + kinds(wrong)
    n = Counter(where for where, *_ in seen)
    assert {w.split(",")[0] for w in n} == {"case", "agents", "desk", "my feedback"} and sum(n.values()) >= 1000, n
    print(f"\n{sum(n.values())} sentences, {dict(n)}")


def _step(name, r, done):
    return None if eyes.step(r, name, done) else "untrue"


OPPOSITE = [("was wrong", "was right"), ("was right", "was wrong"), ("goes wrong again", "does not go wrong"), ("does not go wrong", "goes wrong again"), ("holds no definition", "holds a definition"), ("holds a definition", "holds no definition"),
            ("a higher figure", "a lower figure"), ("a lower figure", "a higher figure"), ("that rules it out", "that bears it out"), ("that bears it out", "that rules it out"), ("that could not tell", "that rules it out"),
            ("sent, watch ended", "sent, being watched"), ("waiting for a decision", "sent"), (": sent.", ": refused."), ("does not explain the figure", "was not sound when the answer was given, and that changed the figure"),
            ("does not match it", "matches it"), ("Teams do not differ", "Some teams accept the answer and others do not"), (" is not known.", " is known."), ("was not established", "was established"),
            ("is not shown here, because it was not established that everybody may see it", "is 12,345"), ("the explanation goes", "the reply goes"), ("The data behind the answer was not right.", "The answer was wrong."),
            ("We could not establish what went wrong.", "The figure was right."), ("another measure", "another period"), ("Nothing in the statement departs from the certified route in a way that changes the figure", "The statement departs from the certified route, and that changes the figure")]


# Words that stand in each other's place: a sentence with one of them is made to say another of the same group. No table of the reader is
# used here, so a group the reader does not check shows as missed.
SIBLINGS = {
    "how it is known": ["Shown by the trial", "Hinted at by the trial", "Left over after the trial"],
    "which trial": ['"Source health"', '"Run status"', '"Ambiguity"', '"Reproduce"', '"Remove access"', '"Read the SQL"', '"Other time windows"', '"Neighbouring metrics"', '"Definition lookup"', '"Repair one clause"', '"Compare two rates"'],
    "which test": ["putting the blamed part of the query right", "a second way to the figure", "the table as it stood before the change", "asking the question again", "the statement read against the definition"],
    "why not": ["no answer came back", "Arbiter may not read it", "that is not set up", "what came back could not be read"],
    "why it did not run": ["it is switched off", "the budget is spent", "it is outside the hours set for it", "everything is stopped", "no test identity is set up", "what it could test had been tested already"],
    "why it could not be checked": ["the answer holds no figure to compare", "no certified route exists for this question", "the verification route failed", "the verification route is not cleared for use", "the answer is a list or a table, not one figure", "the check covered a different period"],
    "what the SQL did": ["calculates the figure in another way than", "covers another segment than", "groups the rows differently from"], "which filter rows": ["filters out rows the certified route keeps", "leaves out a filter of the certified route"],
    "which part": ["Table:", "Measure:", "Calculation:", "Period:", "Joins:", "Grouping:", "Rows read:", "Agent:"], "which part in words": ["at the table", "at the measure", "at the period", "at the calculation", "at the filters", "at the joins", "at the agent"],
    "how a part departs": ["the certified route has it and the SQL does not", "the SQL has it and the certified route does not", "the SQL keeps the rows the certified route leaves out", "it keeps other rows than the certified route"],
    "same or not": ["the same as in the certified route", "not read. Nothing is concluded from it"], "what was seen": ["The SQL filters differently from", "The SQL joins differently from", "The SQL calculates differently from"],
    "the mechanism": ["(row filter)", "(column mask)", "(view)"], "the slot": ["leaves the metric open", "leaves the period open", "leaves the segment open"], "what it dropped": ["dropped the window", "dropped the segment", "dropped the metric"],
    "what it kept": ["kept the earlier window", "kept the earlier segment"], "the state of a table": ["failed a quality check", "had its columns changed before the answer", "was only partly loaded", "holds the same key more than once", "holds far more empty values than usual"],
    "did it matter": [" That changed the figure.", " That did not change the figure."], "why no state": ["it keeps no history", "Arbiter may not read its history", "it is not a table", "it did not answer"],
    "how it adds up": ["(the parts add up to the whole)", "(numerator over denominator)", "(opening balance plus movements)", "(the shorter periods add up)"], "whose parts": ["The answer does not agree", "The certified figure does not agree", "One of the two figures does not agree"],
    "the unit": ["unit or scale is not stated", "unit or scale is wrong"], "how it was tried": ["working the figure out again", "comparing it with other periods", "comparing it with related metrics", "looking at the state of the tables", "looking the definition up", "reading how others rated it"],
    "a cause in quotes": ['"Read from the wrong table"', '"Used another measure"', '"Covered another period"', '"Answered by the wrong agent"', '"No definition was written down"', '"Should have asked which figure was meant"', '"Refused access to the data"', '"A tool failed"', '"Counted rows more than once"',
                          '"Used other filters"', '"Calculated in another way"', '"Wrong unit or scale"', '"Lost what was set earlier"', '"The data was wrong"', '"The answer was right"', '"The definition is contested"', '"Nobody was at fault"'],
    "a cause": ["Read from the wrong table.", "Used another measure.", "Covered another period.", "Refused access to the data.", "A tool failed.", "Used other filters.", "Calculated in another way.", "Lost what was set earlier.", "The data was wrong.", "The definition is contested.", "Not settled."],
    "an agent": ["Verifier", "Forensic agent", "Lineage agent", "Hunter", "Diagnoser", "Sceptic", "Repairer", "Reconciler", "Access Steward", "Context Keeper"], "who gave way": ["gave way.", "stood by it and showed why."], "how it stands": ["is ruled out.", "is still possible."],
    "more or less": ["more likely: from", "less likely: from"], "what it is for": ["No change to the explanation in front is expected from it, and the record needs what it finds.", "Its test should remove some of the doubt."],
    "why it was not sent": ["nothing it could find would change the outcome", "the budget for this case is spent", "the answer was not found wrong, so there is no reach to map", "the cause is settled"],
    "what would be seen": ["the independent check gave another figure", "the independent check gave the same figure", "the statement follows the certified route", "the tables behind the answer were sound", "a table behind the answer had not been sound", "the person did not say what they expected",
                           "the person had said what they expected", "no related question fails", "no trial showed a cause", "the question had been refused for lack of access", "the question had ended in an error"],
    "what comes of it": ["A person reads it before anything is drafted.", "The fixed rules give the verdict."], "the charter": ["it was surer than its record allows, so its confidence was lowered", "it spent more than it may on one case, which was noted"],
    "which change": ["cover the period asked for", "use its certified measure"], "what may hide": ["(no benchmark question could be asked, so harm is not ruled out)", "(the questions did not fail when they were asked again, so there is nothing to show)"],
    "which fix": ["Definition page:", "Agent instruction:", "Access request:", "Data incident:", "Decision brief:"], "which text waits": ["The definition page waits", "The agent instruction waits", "The reply waits", "The data incident waits", "The explanation waits", "The question to the person waits"],
    "who is told": ["the reply goes to", "the question goes to", "the explanation goes to"], "the help": ["Arbiter is watching whether the question goes right.", "Whether it has helped is not known."],
    "who was told": ["The owner of the data has been told.", "The team that runs the platform has been told.", "Data governance has been asked to settle which definition stands."], "what left": ["nothing has been sent about it", "a correction has been sent about it"]}
CLAUSES = [" in every one of the last twelve months", ", which a second agent confirmed"]


def planted(sentence: str, names: list[str]):
    """Untrue versions of a true sentence: each figure moved by more than a third, another name in place of the one in it, the opposite
    said, a word of a group replaced by each other one of its group, and something added that nobody found."""
    bare = re.sub(r'"[^"]*"', lambda q: "\x00" * len(q[0]), sentence)
    for m in re.finditer(r"(?<![\w.-])\d[\d,]*(?:\.\d+)?(?![\w-]|\.\w)", bare):
        value = float(m[0].replace(",", ""))
        if not re.search(r"\d{4}-\d\d-\d\d", bare):
            yield "figure", sentence[:m.start()] + f"{value * 1.37 + 2:,.0f}" + sentence[m.end():]
    for name in names:
        if name in bare:
            yield "name", sentence.replace(name, next(n for n in names if n != name and n.count(".") == name.count(".") and n.startswith("agent:") == name.startswith("agent:")))
            break
    for a, b in OPPOSITE:
        if a in bare:
            yield "opposite", sentence.replace(a, b)
            break
    for group, words in SIBLINGS.items():
        here = next((w for w in words if w in sentence), None)
        for other in words if here else ():
            if other != here and other not in sentence:
                yield group, sentence.replace(here, other)
    end = re.search(r"[.?]$", sentence)
    first = re.search(r"(?<=[a-z%])[.,:](?= )", bare)
    for more in CLAUSES:
        if end:
            yield "added at the end", sentence[:end.start()] + more + sentence[end.start():]
        if first:
            yield "added within", sentence[:first.start()] + more + sentence[first.start():]


def untruths(seen, names) -> tuple[Counter, Counter, Counter, Counter]:
    """(planted, caught, missed with the sentence, sentences that assert nothing) over every sentence that is shown."""
    told, caught, missed, empty, done, true = Counter(), Counter(), Counter(), Counter(), set(), defaultdict(set)
    for _, x, r, _ in seen:
        true[r.id].add(x)
    for where, x, r, want in seen:
        if want is not None or where == "case, its way" or (x, r.id, where) in done:
            continue
        done.add((x, r.id, where))
        try:
            if eyes.judge(x, r) is None:
                empty[x] += 1
                continue
        except eyes.NoRule:             # the test above reports it
            continue
        for kind, lie in planted(x, names):
            if lie in true[r.id]:       # the page says that too, of another part or another trial: it is no untruth
                continue
            told[kind] += 1
            bad = read(lie, r)
            caught[kind] += bool(bad)
            if not bad:
                missed[kind, re.sub(r"[\d,.]+", "N", lie)[:150]] += 1
    return told, caught, missed, empty


def test_planted_untruths_are_seen(played):
    """Each group of words is counted by itself, so that one that is never caught cannot hide behind the many that are. What is added to a
    sentence has to be caught every time: that is a clause nobody found, and no rule may read past it."""
    s, _, seen = played
    names = sorted({a for t in s.select("turns_redacted") for a in [*(t["cited_assets"] or []), t["agent"]] if a and ("." in a or a.startswith("agent:"))}, key=len, reverse=True) + ["main.nobody.knows", "agent:nobody"]
    told, caught, missed, empty = untruths(seen, names)
    print(f"\n{sum(caught.values())} of {sum(told.values())} caught; by kind: " + ", ".join(f"{k} {caught[k]}/{told[k]}" for k in told) + f"\n{sum(empty.values())} sentences assert nothing ({len(empty)} different)\nmost often missed: {missed.most_common(8)}")
    assert min(told[k] for k in ("figure", "name", "opposite")) >= 100 and len(told) >= 20
    assert caught["added at the end"] == told["added at the end"] and caught["added within"] == told["added within"], missed.most_common(12)
    assert all(caught[k] >= 0.95 * told[k] for k in told), ({k: (caught[k], told[k]) for k in told if caught[k] < 0.95 * told[k]}, missed.most_common(12))


def test_no_rule_reads_past_part_of_a_sentence():
    """Everything a rule lets through without spelling it out is handed to the code that checks it."""
    import re._parser as parser

    def loose(tree, held=False):
        for op, v in tree:
            if str(op) in ("MAX_REPEAT", "MIN_REPEAT"):
                yield not held and str(v[1]) == "MAXREPEAT" and any(str(o) in ("ANY", "IN", "NOT_LITERAL") for o, _ in v[2])
                yield from loose(v[2], held)
            elif str(op) == "SUBPATTERN":
                yield from loose(v[3], held or v[0] is not None)
            elif str(op) == "BRANCH":
                yield from (x for b in v[1] for x in loose(b, held))

    assert [p.pattern for p, _ in eyes.RULES if any(loose(parser.parse(p.pattern, p.flags)))] == [] and len(eyes.RULES) > 200


def test_every_sentence_is_true_over_the_families_of_faults(monkeypatch):
    """One invented question of each family of faults, worked to its end: what the played histories seldom or never hold, such as a statement
    that can be read only in part, two faults at once or an outage in the middle. ARBITER_DEEP=1 takes ten of each, with reruns on for half."""
    monkeypatch.setattr(guard.RATES, "take", lambda *a, **k: None)
    wrong, n, told, caught, kinds_seen = [], Counter(), Counter(), Counter(), set()
    for name, _, st in stores.scenarios(10 if DEEP else 2, 77):
        monkeypatch.setattr(main, "STORE", st)
        seen = list(shown(TestClient(main.app), st._db, []))
        wrong += [(f"{name}, {where}", x, r.id, bad) for where, x, r, want in seen for bad in [_step(x, r, want) if where == "case, its way" else read(x, r, want)] if bad]
        n[name] += len(seen)
        t, c, _, _ = untruths(seen, ["main.nobody.knows", "main.nobody.else"])
        told, caught = told + t, caught + c
        kinds_seen |= set(t)
    assert not wrong, "\n" + kinds(wrong)
    print(f"\n{sum(n.values())} sentences of {len(n)} families; {sum(caught.values())} of {sum(told.values())} untruths caught: " + ", ".join(f"{k} {caught[k]}/{told[k]}" for k in told))
    assert len(n) >= 25 and len(kinds_seen) >= 30
    assert all(caught[k] >= 0.95 * told[k] for k in told), {k: (caught[k], told[k]) for k in told if caught[k] < 0.95 * told[k]}


def test_no_trial_is_without_a_rule():
    """Every trial with every outcome, with and without its figures, its runs and its subject: 720 findings. 24 of them contradict themselves
    (two figures that are the same, or that settled nothing, of which one is said not to be the other), and the reader has to refuse those."""
    from core import dossier
    s = stores.empty()
    s.insert("turns_redacted", {"turn_id": "t", "time": util.iso(), "question": "q", "answer": "5", "cited_assets": ["a.b.c"]})
    s.insert("cases", {"case_id": "c", "state": "act", "turn_id": "t", "turn_ids": ["t"], "opened_at": util.iso(), "planted": False})
    s.insert("findings", [{"finding_id": "f", "case_id": "c", "agent": "diagnoser", "claim": "experiment", "value": {}, "confidence": 0.9, "created_at": util.iso()},
                          {"finding_id": "g", "case_id": "c", "agent": "forensic", "claim": "sql_part", "value": {"part": "measure", "outcome": "different"}, "confidence": 0.9, "created_at": util.iso()}])
    refused, n = Counter(), 0
    for name, out, (runs, passed), (value, beside), about in itertools.product(sorted(set(eyes.TRIAL.values())), ("supports", "refutes", "inconclusive"), ((None, None), (3, 2)), ((None, None), (10.0, 12.5), (None, 12.5), (10.0, None), (10.0, 10.0)), ("", "measure")):
        v = {"name": name, "outcome": out, "runs": runs, "passed": passed, "value": value, "compared_with": beside, "subject": about, "points_to": ""}
        s.update("findings", {"finding_id": "f"}, {"value": v})
        n += 1
        got = read(dossier.trial(v), eyes.Rows(s._db, "c"))
        assert got != "no rule", dossier.trial(v)
        refused[name] += got == "untrue"
    print(n, refused)
    assert set(+refused) == {"window_match", "metric_match"} and n == 720 and sum(refused.values()) == 24


def test_the_eyes_are_their_own():
    with open(eyes.__file__, encoding="utf-8") as f:
        assert re.findall(r"^(?:from|import) .*", f.read(), re.M) == ["from __future__ import annotations", "import json", "import re", "from copy import copy"]
