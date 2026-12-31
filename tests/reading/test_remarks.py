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


# What a second reviewer broke, and what lies beside it. Many of them say nothing about the figure at all.
SECOND = {None: """Thanks, that's not wrong. | Nothing wrong here | Nothing is wrong with it | It isn't wrong, it is just higher than last year | This is not off at all | Expected. | As we expected, thanks | Just as expected | That is what we expected | sorry, wrong chat | Wrong window, ignore
    wrong person | my colleague is wrong, thanks | he was wrong about that | they were wrong | I have the day off | I expect the report by Friday | We expect to finish by March | I would expect more from you | I expected worse | We expected to hire 12 people this month | We expected 40 people in the room
    We should be more careful | You should look at more data | We need to spend less | The denial rate needs to be lower, we should act | Sales should be higher next year | Our target should be 20 million | The goal should be higher | That is different from last year | We must do more next quarter | they should spend less
    I expected 15.2M and got it | It should be 15.2 million | It should be about 15.2M | It should be under 20 million | It should be at least 10 million | It should not exceed 20M | It should be more than 5M | should it be 13M | Finance had 9.1M last year | Our books say 12 suppliers | Finance has 40 people | you forgot to say hello
    Give me fewer rows | That looks high compared to last month | The board expects 20% growth | I don't think that's wrong | Expect more questions from me | I expected 20M and got it""",
          V("different"): "That is not as expected | This isn't what I expected | Not what we expected | That is off by a factor of 10 | wrong region | wrong number | You're wrong | The denial rate is wrong | our number is wrong here | I wanted gross, not net | you forgot refunds | You left out the refunds | That's a different number from ours | This doesn't match our dashboard | way off",
          V("higher"): "That looks low to me | That seems a bit light | seems low | Not lower, higher | It should be at least 16 million | It should not be lower than 16M | About half what I expected | That is half of what it should be | Shouldn't this be higher",
          V("lower"): "That's double what it should be | twice what I expected | That looks high to me | Not higher, lower | It should never exceed 10M | It should be under 10 million | It can't be more than 10M | It should be at most 14M | It must be less than 15 million | I did not expect it to be so high | this should be lower",
          V("lower", 13.02e6): "Finance has it at 13.02M | Our books say 13.02M | Hmm, our dashboard shows $13.02M | finance reported 13.02 million | I expect 13.02M | I was expecting around 13.02 million here | I expected 13.02M and got 15.2M | I would expect more like 13.02M", V("higher", 20e6): "I expected 20 million, not 13 | We have it at 20M | I expected to see 20M"}


@pytest.mark.parametrize("text,want", [(t.strip(), want) for want, texts in SECOND.items() for t in texts.replace("\n", "|").split("|") if t.strip()])
def test_a_remark_about_something_else_is_no_expectation(text, want):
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
            now = Remark(way, float(v)) if v != GIVEN else None      # the figure they were given: nothing is wrong with it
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


@pytest.mark.parametrize("turn,yes", [({"answer": "Yes, it did.", "cited_assets": ["main.finance.revenue"]}, True), ({"answer": "Yes, it did."}, False), ({"answer": "Net revenue was $4.2M and gross revenue $5.0M."}, True), ({"answer": "", "status": "error"}, True), ({"answer": None}, False)])
def test_what_counts_as_an_answer(turn, yes):
    from intake.signals import is_answering
    assert is_answering(turn) is yes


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
