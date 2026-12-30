"""Behaviour signals and the satisfaction estimate for each turn."""
from __future__ import annotations

import math
import re

from core import util

# A remark that states what the person expected. The Reader uses the same patterns.
EXPECTATION = re.compile(
    r"\b(too (?:low|high|small|big|large|much|little)|should (?:be|have been)|i (?:expected|thought|was expecting)|"
    r"expected (?:around|about|closer)|that(?:'s| is| looks| seems) (?:wrong|off|not right|incorrect)|"
    r"(?:looks|seems) (?:wrong|off|too)|closer to|i meant|higher than that|lower than that|is missing)\b", re.I)
LOWER = re.compile(r"\b(too high|too big|too large|too much|should be lower|lower than that|less than)\b", re.I)
HIGHER = re.compile(r"\b(too low|too small|too little|should be higher|higher than that|more than|is missing)\b", re.I)

WEIGHTS = {"thumb_up": 3.0, "thumb_down": -3.5, "error": -2.0, "rephrase": -1.2, "cancel": -1.0, "abandon": -0.8,
           "stated_expectation": -1.4, "share": 0.9, "schedule": 1.1, "artifact": 0.9, "notification": 0.7, "follow_ups": 0.3}
BASE_RATE = 0.72


def tool_flags(tools: list, patterns: dict) -> dict:
    names = " ".join(str(t.get("name", "")) if isinstance(t, dict) else str(t) for t in tools or [])
    return {k: bool(re.search(p, names, re.I)) for k, p in patterns.items()}


def is_answering(turn: dict) -> bool:
    return bool(turn.get("cited_assets")) or turn.get("status") == "error" or util.extract_number(turn.get("answer")) is not None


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
            if same_person and EXPECTATION.search(t.get("question") or "") and not is_answering(t):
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
