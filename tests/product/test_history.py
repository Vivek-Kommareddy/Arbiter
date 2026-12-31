"""Weeks of invented use, played through the whole pipeline. Every text is judged at the moment it leaves, by rules written apart from the
code that wrote it, and every screen that sums the history up is held against the rows."""
import os
import re
from collections import Counter

import pytest

from app.backend import views
from core import outcome, truth
from core.config import Config
from core.store import SqliteStore
from product import by_hand, stores

DEEP = os.environ.get("ARBITER_DEEP") == "1"
DAYS = 60 if DEEP else 12


@pytest.fixture(scope="module")
def played():
    from fixtures import history
    s, sent, real = stores.empty(), {}, SqliteStore.update

    def update(self, table, where, values, *a, **k):
        n = real(self, table, where, values, *a, **k)
        if self is s and table == "fixes" and values.get("state") == "handed_off" and where.get("fix_id") and where["fix_id"] not in sent:
            f = self.get("fixes", where["fix_id"])
            if f["state"] == "handed_off" and f["type"] in truth.TELLING:
                sent[f["fix_id"]] = (f, by_hand.lies(f["draft"], by_hand.of(self, f)), by_hand.blanks(f["draft"]))
        return n
    SqliteStore.update = update
    try:
        history.play(s, Config.load(), days=DAYS)
    finally:
        SqliteStore.update = real
    return s, sent


def test_nobody_was_told_anything_untrue(played):
    _, sent = played
    assert [(f["type"], bad) for f, bad, _ in sent.values() if bad] == []
    assert [(f["type"], holes) for f, _, holes in sent.values() if holes] == []
    n = Counter(f["type"] for f, _, _ in sent.values())
    assert n["reply"] >= (150 if DEEP else 15) and n["explanation"] >= 1, n
    print(f"\n{DAYS} days, {dict(n)}, none untrue, none with a blank figure")


def test_every_fix_that_was_meant_to_be_sent_was_looked_at(played):
    s, sent = played
    left = {f["fix_id"] for f in s.select("fixes") if f["type"] in truth.TELLING and f["handed_off_at"]}
    assert left == set(sent)


def test_everyone_reads_a_plain_outcome_for_everything_they_said(played):
    s, _ = played
    turns, seen = s.select("turns_redacted", columns=["turn_id", "person_hash", "question"]), Counter()
    thumbs = {x["turn_id"] for x in s.select("signals", {"thumb": ("in", ["up", "down"])}, columns=["turn_id"])}
    questions = {}
    for t in turns:
        questions.setdefault(t["person_hash"], set()).add(t["question"])
    for person in questions:
        got = views.my_feedback(s, person)
        assert {r["turn_id"] for r in got["feedback"]} >= {t["turn_id"] for t in turns if t["person_hash"] == person and t["turn_id"] in thumbs}
        for r in got["feedback"]:
            seen[r["status"]] += 1
            assert r["status"] in outcome.SAID and r["sentence"] and "None" not in " ".join(filter(None, [r["sentence"], r["next"], r["reply"]]))
            for quoted in re.findall(r'"([^"]*)"', r["reply"] or ""):       # a reply quotes a question: it is this person's own
                assert any(quoted.strip()[:40] in (q or "") or (q or "")[:40] in quoted for q in questions[person]), (person, quoted)
        for r in got["recalls"]:
            assert r["sentence"] and "None" not in r["sentence"]
    assert sum(seen.values()) == len([t for t in turns if t["turn_id"] in thumbs]) and len(seen) >= 4
    print(f"\n{dict(seen)}")


def test_the_board_and_the_log_agree_on_what_was_drafted(played):
    s, _ = played
    said = Counter(a["subject"] for a in s.select("activity_log", {"action": "steward.drafted"}) for _ in a["detail"]["types"])
    there = Counter(f["case_id"] for f in s.select("fixes") if f["type"] not in ("follow_up", "recall_notice"))
    assert said == there
