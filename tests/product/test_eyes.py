"""Another set of eyes (tests/product/eyes.py) over played histories: every sentence that is sent, at the moment it leaves, and
every sentence the case, desk and My feedback pages show at the end. Then the eyes themselves are tested with planted untruths.

Five histories that differ in the day they end and in who asks what. All five hold the same labelled questions of the last
days, so the cases of two histories overlap. What a page writes around these sentences in its own code is not read here."""
import os
import re
from collections import Counter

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


def planted(sentence: str, names: list[str]):
    """Untrue versions of a true sentence: each figure moved by more than a third, another name in place of the one in it, the
    opposite said."""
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


def test_planted_untruths_are_seen(played):
    s, _, seen = played
    names = sorted({a for t in s.select("turns_redacted") for a in [*(t["cited_assets"] or []), t["agent"]] if a and ("." in a or a.startswith("agent:"))}, key=len, reverse=True) + ["main.nobody.knows", "agent:nobody"]
    told, caught, missed = Counter(), Counter(), Counter()
    for where, x, r, want in seen:
        try:
            if want is not None or eyes.judge(x, r) is None:
                continue
        except eyes.NoRule:             # the test above reports it
            continue
        for kind, lie in planted(x, names):
            told[kind] += 1
            bad = read(lie, r)
            caught[kind] += bool(bad)
            if not bad:
                missed[kind, re.sub(r"[\d,.]+", "N", lie)[:110]] += 1
    print(f"\n{dict(caught)} of {dict(told)}; most often missed: {missed.most_common(6)}")
    assert min(told[k] for k in ("figure", "name", "opposite")) >= 100
    assert all(caught[k] >= 0.97 * told[k] for k in told), missed.most_common(12)


def test_the_eyes_are_their_own():
    with open(eyes.__file__, encoding="utf-8") as f:
        assert re.findall(r"^(?:from|import) .*", f.read(), re.M) == ["from __future__ import annotations", "import json", "import re", "from copy import copy"]
