"""Behaviour signals and the satisfaction estimate for each turn."""
from __future__ import annotations

import math
import re
from dataclasses import dataclass

from core import answer as figures
from core import util

# ---- what a remark says ------------------------------------------------------------------------------
# A remark is read clause by clause. A clause may state an expectation, take one back, or say nothing about the answer.
# The last word counts. A question states nothing.
_BIG, _SMALL = r"(?:high|big|large|much|many|great)", r"(?:low|small|little|few)"
_MORE, _LESS = r"(?:higher|more|larger|bigger|greater)", r"(?:lower|less|smaller|fewer)"
_NOT = r"(?:\bnot|n't|\bnever|\bno longer|\bhardly|\bcannot|\bno way)"
_MUST = r"(?:should|must|ought to|needs? to|has to|supposed to|expected|expecting|expect|would have thought)"
_EXPECT = r"(?:i(?:'d| would| had| have)?(?: was| am|'m)? ?(?:have )?(?:expect(?:ed|ing)?|thought|think|assumed|believed?)|we (?:expect(?:ed)?|thought)|expected|expecting)"
_ASKING = re.compile(r"^(?:so |and |but |ok |hmm |wait )*(?:is|are|was|were|does|do|did|can|could|would|will|has|have|what|which|why|how|when|where|who|whose|show me|give me|tell me)\b(?!n't| not\b)", re.I)
_TAKEN_BACK = re.compile(r"\b(?:never ?mind|ignore (?:that|me|my)|scratch that|my (?:mistake|bad|error)|i was wrong|i(?:'m| am) wrong|i stand corrected|false alarm|(?:actually|oh|ah),? no\b|no,? wait|you(?:'re| are) right|as (?:i )?expected|"
                         r"what i expected|makes sense|all good|fair enough)\b", re.I)
_FINE = re.compile(r"\b(?:(?:is|'s|are|was|looks?|seems?|sounds?) (?:\w+ )?(?:right|correct|fine|good|great|ok|okay|perfect|accurate|spot on)|(?:perfect|great|exactly|correct)$)", re.I)
_WRONG = re.compile(r"\b(?:wrong|incorrect|inaccurate|off|(?:not|n't) (?:\w+ )?(?:right|correct|accurate|add(?:ing)? up|match(?:ing)?)|(?:does|do|did|can)(?:n't| ?not) (?:be |look |seem |sound )?(?:right|correct|add up|match)|something else|different)\b", re.I)
_LOWER_WORDS = [re.compile(p, re.I) for p in (
    rf"\btoo {_BIG}\b", rf"{_NOT}[^,.;]*\b(?:that|so|this|as) {_BIG}\b", rf"\b{_MORE} than (?:i |we |it |what )?(?:i |we |it )?(?:expected|thought|should|would|had|was expecting|assumed)", rf"\b(?:over(?:stated|estimated|counted)|inflated|double[- ]counted)\b",
    rf"\b{_MUST}\b(?:(?!{_NOT})[^,.;])*\b{_LESS}\b(?! than (?:i|we|it|what)\b)", rf"^(?:\w+ ){{0,3}}{_LESS} than (?:that|this)\b(?! of)", rf"\b(?:should|must|can)(?:n't| ?not| never) (?:be|have been|exceed)\b[^,.;]*\b(?:{_MORE}|over|above) (?:than )?(?=.*\d)", rf"{_NOT} (?:\w+ )?{_SMALL} enough\b")]
_HIGHER_WORDS = [re.compile(p, re.I) for p in (
    rf"\btoo {_SMALL}\b", rf"{_NOT}[^,.;]*\b(?:that|so|this|as) {_SMALL}\b", rf"\b{_LESS} than (?:i |we |it |what )?(?:i |we |it )?(?:expected|thought|should|would|had|was expecting|assumed)", rf"\b(?:under(?:stated|estimated|counted))\b|\b(?:is|are|seems?) (?:\w+ )?missing\b",
    rf"\b{_MUST}\b(?:(?!{_NOT})[^,.;])*\b{_MORE}\b(?! than (?:i|we|it|what)\b| like\b)", rf"^(?:\w+ ){{0,3}}{_MORE} than (?:that|this)\b(?! of)", rf"\b(?:should|must|can)(?:n't| ?not| never) (?:be|have been)\b[^,.;]*\b(?:{_LESS}|under|below) (?:than )?(?=.*\d)", rf"{_NOT} (?:\w+ )?{_BIG} enough\b")]
_DENIED = re.compile(rf"{_NOT} (?:\w+ ){{0,2}}too (?:{_BIG}|{_SMALL})\b", re.I)
_STATES = re.compile(rf"\b(?:{_EXPECT}|should(?: be| have been| say| read| show)?|closer to|nearer(?: to)?|more like|supposed to|must be|ought to|meant|wanted|asked for|was after|(?:real|correct|right|actual|true) (?:\w+ )?(?:is|was)|"
                     r"(?:it(?:'s| is| was)|that(?:'s| is)) (?:actually|really))\b", re.I)
_ABOUT = [(kind, re.compile(p, re.I)) for kind, p in (
    ("breakdown", r"\b(?:break(?:down| it down)|broken (?:down|out)|split (?:by|out|per)|grouped by|(?:by|per|for each|each) (?!(?:about|around|roughly|the end|now|then|far|chance|mistake|\d)\b)[a-z]+|not (?:the |a |just the )?(?:total|overall|one number)|(?:individual|separate) (?:figures|numbers|rows))\b"),
    ("source", r"\b(?:(?:wrong|other|different|certified|official|right|correct) (?:table|source|dataset|data set|view|dashboard|report)|(?:from|use|using|based on|come from) (?:the |our )?(?:[\w.]+ ){0,3}(?:table|source|dataset|view|dashboard|report|ledger|system)|[a-z_]\w*\.[a-z_]\w*\.[a-z_]\w*)\b"),
    ("format", r"\b(?:charts?|graphs?|plots?|bars?|lines?|tables?|lists?|bullets?|spreadsheet|csv|excel|pdf|summary|sentence|decimals?|rounded|in (?:millions|thousands|billions|percent|euros|dollars|usd|eur)|as a percentage|format(?:ted)?)\b"),
    ("period", r"\b(?:(?:this|last|previous|prior|current|next|same|whole|full|fiscal|calendar|past) (?:\w+ )?(?:day|week|month|quarter|year|half|period)s?|yesterday|today|year[- ]to[- ]date|ytd|mtd|qtd|q[1-4]|h[12]|(?:19|20)\d\d|"
               r"january|february|march|april|june|july|august|september|october|november|december|(?:wrong|other|different) (?:period|month|quarter|year|week|dates?))\b"))]


@dataclass(frozen=True)
class Remark:
    """What a person said they expected. `direction` is where the right value lies as they see it: higher, lower,
    different, or none when the remark is not about the value but about its period, breakdown, source or format."""
    direction: str = "none"
    value: float | None = None
    about: str = "value"


def _clauses(text: str) -> list[str]:
    out = []
    for m in re.finditer(r"[^.!?;\n]*(?:\.(?=\w)[^.!?;\n]*)*[.!?;\n]?", text):
        s = m[0].strip()
        if not s or s.endswith("?"):
            continue
        parts = re.split(r",?\s+(?:but|however|although|though|whereas)\s+|,\s+(?=(?:i|we|it|that|this|actually|no|not that|closer|more like|should|thanks)\b)|\s+[-\u2013\u2014]+\s+", s.rstrip(".!;"), flags=re.I)
        out += [p.strip(" ,") for p in parts if p and p.strip(" ,")]
    return out


def remark(text: str | None, given: float | None = None, unit: str | None = None) -> Remark | None:
    """The expectation a remark ends on, or None. `given` is the figure the person was answered with, and `unit` its unit."""
    said, _ = follow(None, text, given, unit)
    return said


def follow(before: Remark | None, text: str | None, given: float | None = None, unit: str | None = None) -> tuple[Remark | None, bool]:
    """(the expectation after this remark, did the remark say anything about it): a later remark can take back an earlier one."""
    now, spoke = before, False
    for c in _clauses(re.sub(r"\s+", " ", (text or "")[:4000].replace("\u2019", "'"))):
        if _ASKING.match(c):
            continue
        said = _clause(c, given, unit)
        if said is None:
            continue
        spoke = True
        if said is False:
            now = None
        elif now and now.about == said.about == "value":      # "too high, I expected 13M": one expectation in two clauses
            kept = now.direction if said.direction == "different" else said.direction
            now = Remark(kept, said.value if said.value is not None else now.value if kept == now.direction else None)
        else:
            now = said if not (now and said == Remark("different") and now.about != "value") else now      # "wrong" after "I meant last month" adds nothing
    return now, spoke


def _clause(c: str, given: float | None, unit: str | None) -> Remark | bool | None:
    """The expectation in one clause, False when it says the answer is fine or takes a remark back, None when it says neither."""
    if _DENIED.search(c) or _TAKEN_BACK.search(c):
        return False
    lower, higher = any(p.search(c) for p in _LOWER_WORDS), any(p.search(c) for p in _HIGHER_WORDS)
    states, wrong = _STATES.search(c), _WRONG.search(c)
    refused = re.search(rf"{_NOT} (?:be|have been|expect)|\bdid(?:n't| not) expect", c, re.I)
    rest = c[states.start():] if states else ""
    f = figures.read(rest) if states and not refused else None
    if f and f.value is not None and not (f.unit and re.match(r"(?:charts?|tables?|decimals?|rows?|columns?|digits?|months?|quarters?|years?|weeks?)$", f.unit)):
        value, way = f.value, "lower" if lower else "higher" if higher else "different"
        if given is not None and (not unit or not f.unit or unit == f.unit):
            if f.scale is None and f.unit is None and value and abs(given / value) >= 200:      # "I expected 13" beside $15,200,000: thirteen of what?
                value = None
            elif not (lower or higher) or (value < given) != higher:
                way = "different" if value == given else "lower" if value < given else "higher"
        return Remark(way, value)
    if lower != higher:
        return Remark("lower" if lower else "higher")
    if states or wrong or re.search(r"\bnot\b", c, re.I):
        for kind, p in _ABOUT:
            if p.search(c) and (states or wrong or kind == "breakdown"):
                return Remark(about=kind)
    if wrong and not (states and _FINE.search(c)):
        return Remark("different")
    if _FINE.search(c):
        return False
    if refused or re.search(rf"\b{_EXPECT}\b(?! (?:so|that|this|it)$| (?:it|that|this) (?:was|is) (?:\w+ )?(?:good|great|nice|helpful|useful|clear))|\bi meant\b", c, re.I) and re.search(r"\bexpect|\bmeant\b", c, re.I):
        return Remark("different")
    return None


WEIGHTS = {"thumb_up": 3.0, "thumb_down": -3.5, "error": -2.0, "rephrase": -1.2, "cancel": -1.0, "abandon": -0.8,
           "stated_expectation": -1.4, "share": 0.9, "schedule": 1.1, "artifact": 0.9, "notification": 0.7, "follow_ups": 0.3}
BASE_RATE = 0.72


def tool_flags(tools: list, patterns: dict) -> dict:
    names = " ".join(str(t.get("name", "")) if isinstance(t, dict) else str(t) for t in tools or [])
    return {k: bool(re.search(p, names, re.I)) for k, p in patterns.items()}


def is_answering(turn: dict) -> bool:
    """Did this turn give an answer? A figure that can be read two ways is still an answer."""
    return bool(turn.get("cited_assets")) or turn.get("status") == "error" or figures.read(turn.get("answer")).kind != "none"


def conversation_signals(turns: list[dict], shares: list[str], cfg) -> dict[str, dict]:
    """Signals for every turn of one conversation. `turns` are ordered by time."""
    patterns = cfg.get("signals.tool_patterns", {})
    window = cfg.get("signals.rephrase_window_minutes", 10) * 60
    min_sim = cfg.get("signals.rephrase_similarity", 0.5)
    out = {t["turn_id"]: dict(rephrase=False, cancel=t.get("status") == "cancelled", abandon=False,
                              clarifying_question=False, stated_expectation=False, share=False, schedule=False,
                              artifact=False, notification=False, follow_ups=0) for t in turns}
    last_answer = None
    for i, t in enumerate(turns):
        s = out[t["turn_id"]]
        flags = tool_flags(t.get("tools"), patterns)
        s["clarifying_question"] = flags.get("clarifying_question", False)
        target = s if is_answering(t) else (out[last_answer["turn_id"]] if last_answer else s)
        for k in ("schedule", "artifact", "notification"):
            if flags.get(k):
                target[k] = True
        if last_answer and last_answer is not t:
            prev = out[last_answer["turn_id"]]
            same_person = t.get("person_hash") == last_answer.get("person_hash")
            gap = (util.parse_ts(t["time"]) - util.parse_ts(last_answer["time"])).total_seconds()
            if same_person and not is_answering(t) and remark(t.get("question")):
                prev["stated_expectation"] = True
            elif same_person and is_answering(t) and gap <= window and util.similarity(t.get("question"), last_answer.get("question")) >= min_sim:
                prev["rephrase"] = True
            elif is_answering(t):
                for earlier in turns[:i]:
                    if is_answering(earlier):
                        out[earlier["turn_id"]]["follow_ups"] += 1
        if is_answering(t):
            last_answer = t
    if turns and turns[-1].get("status") == "error":
        out[turns[-1]["turn_id"]]["abandon"] = True
    for when in shares:   # a share counts for the last answer given before it
        before = [t for t in turns if is_answering(t) and t["time"] <= when]
        if before:
            out[before[-1]["turn_id"]]["share"] = True
    for s in out.values():
        s["impact_tier"] = 3 if (s["schedule"] or s["artifact"] or s["notification"]) else 2 if s["share"] else 1 if s["follow_ups"] else 0
    return out


def satisfaction(signal: dict, status: str | None) -> dict:
    """An estimate between 0 and 1 with a range, and what it came from."""
    logit = math.log(BASE_RATE / (1 - BASE_RATE))
    basis, weight = [], 0.0
    def add(name, w=1.0):
        nonlocal logit, weight
        logit += WEIGHTS[name]
        basis.append(name)
        weight += w
    if signal.get("thumb") == "up":
        add("thumb_up", 4)
    elif signal.get("thumb") == "down":
        add("thumb_down", 4)
    if status == "error":
        add("error", 2)
    for name in ("rephrase", "cancel", "abandon", "stated_expectation", "share", "schedule", "artifact", "notification"):
        if signal.get(name):
            add(name)
    if signal.get("follow_ups"):
        add("follow_ups", 0.5)
    p = 1 / (1 + math.exp(-logit))
    half = 0.32 / math.sqrt(1 + weight)
    return {"satisfaction": round(p, 3), "low": round(max(0.0, p - half), 3), "high": round(min(1.0, p + half), 3),
            "basis": basis or ["base_rate"]}
