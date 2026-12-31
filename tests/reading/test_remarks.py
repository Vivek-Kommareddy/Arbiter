"""intake/signals.py and the Reader: what a remark after an answer says. Invented text only."""
import random

import pytest

from intake.signals import Remark, remark
from tests.reading import DEEP

GIVEN = 15_200_000.0
V = lambda d, v=None: Remark(d, v)  # noqa: E731
A = lambda about: Remark("none", None, about)  # noqa: E731

# From the review: each of these gave a direction it does not state, or none where it states one.
REVIEW = [("That is not too high at all, thanks", None), ("Great, no longer too low!", None), ("That is too high. Actually no, it is right", None), ("Is that higher than that of last year?", None),
          ("I expected a chart", A("format")), ("should be by region, not total", A("breakdown")), ("That cannot be that big", V("lower"))]


@pytest.mark.parametrize("text,want", REVIEW + [
    ("That is too high, I expected about 13,000,000.", V("lower", 13e6)), ("Should be higher than that, closer to 20 million.", V("higher", 20e6)), ("That's wrong.", V("different")), ("The real figure is 14.1M", V("lower", 14.1e6)),
    ("Higher than I expected", V("lower")), ("lower than I thought", V("higher")), ("As expected, thanks", None), ("Too high. No, too low.", V("higher")), ("I expected 13M. Never mind, my mistake.", None),
    ("It should be 13M not 15M", V("lower", 13e6)), ("It should not be 15M", V("different")), ("It should not be more than 5M", V("lower")), ("That is higher than last month", None), ("I thought it was great", None),
    ("I meant last month", A("period")), ("It should be for 2025, not 2026", A("period")), ("Wrong table, it should come from main.finance.revenue", A("source")), ("Should be in millions", A("format")),
    ("That looks right, but I expected 20M", V("higher", 20e6)), ("I expected 13", V("different")), ("Not high enough", V("higher")), ("What was net revenue last month?", None), ("", None), (None, None)])
def test_what_a_remark_says(text, want):
    assert remark(text, GIVEN, "usd") == want


# ---- a grammar of remarks: each clause carries what it means ---------------------------------------------
STATE = [("that is too {b}", "lower"), ("that seems too {s}", "higher"), ("this can't be that {b}", "lower"), ("it cannot be that {s}", "higher"), ("it should be {l}", "lower"), ("it should be {m}", "higher"), ("that is {m} than I expected", "lower"),
         ("this is {l} than we thought", "higher"), ("I expected {m}", "higher"), ("I expected {l}", "lower"), ("the figure looks inflated", "lower"), ("the figure is understated", "higher"), ("it is not {b} enough", "higher"), ("that is wrong", "different"),
         ("that does not look right", "different"), ("the number is off", "different")]
VALUE = ["I expected about {v}", "it should be {v}", "it should have been {v}", "I thought it was {v}", "the real figure is {v}", "it is supposed to be {v}", "I was expecting {v}"]
OTHER = [("it should be by {d}, not total", "breakdown"), ("I wanted it broken down by {d}", "breakdown"), ("I meant {p}", "period"), ("it should be for {p}", "period"), ("I expected a chart", "format"), ("I wanted a table", "format"), ("it should come from the certified table", "source"),
         ("wrong table", "source")]
SILENT = ["thanks", "hello team", "we discuss this on monday", "is that too high?", "why is it so low?", "should it be higher?", "did you use the right table?", "that is higher than last month", "I will share this with the team"]
TAKE_BACK = ["never mind", "actually no, it is right", "my mistake", "you are right", "that is not too {b}", "it is no longer too {s}", "that looks correct", "scratch that"]
FILL = dict(b=["high", "big", "large"], s=["low", "small"], m=["higher", "larger", "bigger"], l=["lower", "smaller", "less"], d=["region", "plan", "provider"], p=["last month", "last quarter", "2025", "Q2", "this year"])


def one_remark(rng):
    """(text, the expectation it ends on): up to four clauses, folded here by the rule the product states: the last word counts."""
    now, out = None, []
    fill = lambda s: s.format(**{k: rng.choice(v) for k, v in FILL.items()}, v="{v}")  # noqa: E731
    for _ in range(rng.randrange(1, 5)):
        kind = rng.choice(["state", "value", "other", "silent", "back"])
        if kind == "state":
            text, way = rng.choice(STATE)
            text = fill(text)
            if now and now.about == "value" and way == "different":
                pass
            elif now and now.about == "value":
                now = Remark(way, now.value if now.direction == way else None)
            elif not (now and way == "different"):
                now = Remark(way)
        elif kind == "value":
            v = rng.randrange(20, 400) * 100_000
            way = "lower" if v < GIVEN else "higher" if v > GIVEN else "different"
            text = rng.choice(VALUE).format(v=rng.choice([f"{v:,}", f"${v:,}", f"{v / 1e6:g}M", f"{v / 1e6:g} million"]))
            now = Remark(now.direction if now and now.about == "value" and way == "different" else way, float(v))
        elif kind == "other":
            text, about = rng.choice(OTHER)
            text, now = fill(text), Remark("none", None, about)
        elif kind == "silent":
            text = rng.choice(SILENT)
        else:
            text, now = fill(rng.choice(TAKE_BACK)), None
        out.append(text if text.endswith("?") else text + rng.choice([".", "!", "."]))
    if rng.random() < 0.3:
        out = [t[0].upper() + t[1:] for t in out]
    return " ".join(out), now


def test_a_grammar_of_remarks_is_read_as_it_was_meant():
    """Distinct texts, built from 48 kinds of clause; the longest have four."""
    rng, seen = random.Random(21), {}
    while len(seen) < (20_000 if DEEP else 2_000):
        text, want = one_remark(rng)
        seen[text] = want
    wrong = [(t, w, remark(t, GIVEN, "usd")) for t, w in seen.items() if remark(t, GIVEN, "usd") != w]
    assert not wrong, (len(wrong), wrong[:6])


def test_the_reader_reports_the_last_word_and_stops_at_the_next_answer(stage2):
    """What was said after a later answer is about that answer."""
    from agents.base import Ctx
    from agents.reader.agent import Reader
    from core import util
    from datetime import timedelta
    w = stage2
    case = next(c for c in w.store.select("cases") if (w.store.get("turns", c["turn_id"]) or {}).get("status") == "ok")
    turn = {**w.store.get("turns", case["turn_id"]), "conversation_id": "conv-remarks", "answer": "Net revenue was $15,200,000."}

    def after(*later):
        w.store.delete("turns", {"conversation_id": "conv-remarks"})
        for i, (q, a) in enumerate(later):
            when = util.iso(util.parse_ts(turn["time"]) + timedelta(minutes=i + 1))
            w.store.insert("turns", {**turn, "turn_id": f"remark-{i}", "time": when, "question": q, "answer": a, "cited_assets": [], "tools": []})
        ctx = Ctx(w.store, w.cfg, w.platform, case)
        ctx.turn = turn
        f = Reader().run(ctx)[0]
        return f.claim, f.value
    assert after(("That is too high.", "I read it from the cited source.")) == ("stated_expectation", {"direction": "lower", "expected_value": None, "about": "value"})
    assert after(("That is too high.", "I read it from the cited source."), ("Never mind, my mistake.", "Fine.")) == ("no_expectation", {})
    assert after(("What was gross revenue?", "It was $20,000,000."), ("That is too high.", "I read it from the cited source.")) == ("no_expectation", {})
