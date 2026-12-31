"""Weeks of invented use, played through the whole pipeline. Every text is judged at the moment it leaves, by rules written apart from the
code that wrote it, and every screen that sums the history up is held against the rows."""
import os
import random
import re
from collections import Counter
from datetime import timedelta

import pytest

from app.backend import views
from core import outcome, truth, util
from core.config import Config
from core.store import SqliteStore
from product import by_hand, stores

DEEP = os.environ.get("ARBITER_DEEP") == "1"
DAYS = 60 if DEEP else 12
# What happens depends on the moment the history ends (which weekday, how far into the day, what was still waiting) and on who asks
# what. So the clock is the test's own, and there are several histories: (its end, its seed). In the second a reply was approved while
# the connector was down, and the case was opened again for somebody else's question before it was sent.
ENDS = [("2026-12-31T20:56:00Z", 21), ("2026-12-15T09:12:00Z", 43)]
if DEEP:
    ENDS += [("2026-11-03T07:20:00Z", 5), ("2026-11-29T23:40:00Z", 6), ("2027-02-12T12:00:00Z", 38)]


class Clock:
    """The time of the played history, and the ids handed out in it. A run gives the same history on any machine, however slow."""

    def __init__(self, end: str):
        self.end = self.at = util.parse_ts(end)
        self.rng = random.Random(end)

    def now(self):
        self.at += timedelta(milliseconds=2)
        return self.at

    def set(self, at):
        self.at = self.end if at is None else min(at, self.end)

    def advance(self, seconds):
        self.at = min(self.at + timedelta(seconds=max(0, seconds) * util._CLOCK_PACE), self.end)

    def new_id(self, prefix):
        return f"{prefix}_{self.rng.getrandbits(48):012x}"


@pytest.fixture(scope="module", params=ENDS, ids=lambda p: f"{p[0][:10]}-{p[1]}")
def played(request):
    from fixtures import history
    s, sent, real, clock = stores.empty(), {}, SqliteStore.update, Clock(request.param[0])

    def update(self, table, where, values, *a, **k):
        n = real(self, table, where, values, *a, **k)
        if self is s and table == "fixes" and values.get("state") == "handed_off" and where.get("fix_id") and where["fix_id"] not in sent:
            f = self.get("fixes", where["fix_id"])
            if f["state"] == "handed_off" and f["type"] in truth.TELLING:
                sent[f["fix_id"]] = (f, by_hand.lies(f["draft"], by_hand.of(self, f)), by_hand.blanks(f["draft"]))
        return n
    with pytest.MonkeyPatch.context() as m:
        m.setattr(SqliteStore, "update", update)
        for name, fn in (("now", clock.now), ("set_clock", clock.set), ("advance", clock.advance), ("new_id", clock.new_id)):
            m.setattr(util, name, fn)
        history.play(s, Config.load(), days=DAYS, seed_value=request.param[1])
        yield s, sent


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


def test_no_draft_for_an_owner_names_what_is_right_as_what_was_wrong(played):
    """The certified source or agent is never the one to turn away from, and an incident names a table and what was found about it."""
    s, _ = played
    seen = Counter()
    for f in s.select("fixes"):
        part = (f["patch"] or {}).get("part")
        if part in ("source", "agent"):
            assert f["draft"].count(f"`{f['patch']['to']}`") == 1, f["draft"]          # named once: as what it should be
        if f["type"] == "data_incident" and f["cause"] == "data_wrong":
            assert f["title"].split(": ")[1] in f["target"] and f"`{f['title'].split(': ')[1]}`" in f["draft"], f["draft"]
        seen[part or f["type"]] += 1
    assert seen["source"] >= 5 and seen["data_incident"] >= 3, seen
    assert s.count("activity_log", {"action": "fix.not_sent"}) == 0       # nothing that was approved had to go back: what is drafted stays true until it leaves
