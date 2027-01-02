"""Small shared helpers: time, ids, text keys."""
from __future__ import annotations

import math
import os
import re
import uuid
from datetime import datetime, timedelta, timezone

_NOW_OVERRIDE: datetime | None = None


def now() -> datetime:
    if _NOW_OVERRIDE is not None:
        return _NOW_OVERRIDE
    if _CLOCK_OFFSET is not None:
        return datetime.now(timezone.utc) + _CLOCK_OFFSET
    env = os.environ.get("ARBITER_NOW")
    return parse_ts(env) if env else datetime.now(timezone.utc)


_CLOCK_OFFSET = None
_CLOCK_PACE = 0.25        # the history runs cases one by one; a workspace runs four workers side by side


def set_clock(start: datetime | None) -> None:
    """The simulator's demo history only: a clock that starts at `start` and then runs. None returns to real time."""
    global _CLOCK_OFFSET
    _CLOCK_OFFSET = None if start is None else min(timedelta(0), start - datetime.now(timezone.utc))


def advance(seconds: float) -> None:
    """Let simulated work take simulated time. Does nothing unless the demo history's clock is running."""
    global _CLOCK_OFFSET
    if _CLOCK_OFFSET is not None and seconds > 0:
        _CLOCK_OFFSET = min(timedelta(0), _CLOCK_OFFSET + timedelta(seconds=seconds * _CLOCK_PACE))       # never past the present


def set_now(value: datetime | None) -> None:
    """Tests only."""
    global _NOW_OVERRIDE
    _NOW_OVERRIDE = value


def iso(ts: datetime | str | None = None) -> str:
    if ts is None:
        ts = now()
    if isinstance(ts, str):
        ts = parse_ts(ts)
    if ts.tzinfo is None:
        ts = ts.replace(tzinfo=timezone.utc)
    return ts.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def parse_ts(value) -> datetime:
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, (int, float)):
        return datetime.fromtimestamp(value / 1000 if value > 1e11 else value, timezone.utc)
    s = str(value).strip().replace("Z", "+00:00").replace(" ", "T", 1)
    dt = datetime.fromisoformat(s)
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def ago(**kw) -> str:
    return iso(now() - timedelta(**kw))


def new_id(prefix: str) -> str:
    """An id for a row. Never one with nine digits in a row: redaction takes those for somebody's number, and would remove the id."""
    while re.search(r"\d{9}", tail := uuid.uuid4().hex[:12]):
        pass
    return f"{prefix}_{tail}"


_STOP = set(
    "a an the what whats is are was were be been do does did show me us our my i we you tell give "
    "please can could would how much many of for in on at to by and or with from this that it "
    "total number figure count overall current get find list display see need want know there".split()
)


# What people wrap around a question: greetings, thanks, and a short lead-in such as "Quick one:" or "For my report:".
_OPENER = re.compile(r"^\s*(?:(?:hi|hello|hey|good (?:morning|afternoon))(?: (?:there|all|team))?\s*[,!.:-]\s*|(?:quick (?:one|question)|i need this (?:today|now|asap)|for my (?:report|deck|meeting))\s*[:,-]\s*)+", re.I)
_CLOSER = re.compile(r"[\s,.!?-]+(?:many )?(?:thanks|thank you|thx|cheers)(?: (?:in advance|a lot|so much))?[\s.!]*$", re.I)


def tokens(text: str) -> list[str]:
    text = _CLOSER.sub("", _OPENER.sub("", text or ""))
    words = re.findall(r"[a-z][a-z0-9_]+", re.sub(r"\[[A-Z]+\]", " ", text or "").lower())      # a redaction label is not a word
    return [w[:-1] if w.endswith("s") and len(w) > 4 and not w.endswith("ss") else w for w in words if w not in _STOP]


def pattern_key(text: str) -> str:
    """Order-free signature of a question. Rewordings of one question share a key."""
    numbers = {"n" + m.replace(",", "") for m in re.findall(r"(?<![\w.])\d[\d,]*(?:\.\d+)?(?![\w])", re.sub(r"\[[A-Z]+\]", " ", text or ""))}
    return " ".join(sorted(set(tokens(text)) | numbers))


def finite(v):
    """The same value with every number that is none (NaN, or without end) replaced by None, however deep it stands."""
    if isinstance(v, float):
        return v if math.isfinite(v) else None
    if isinstance(v, dict):
        return {k: finite(x) for k, x in v.items()}
    return type(v)(finite(x) for x in v) if type(v) in (list, tuple) else v


def similarity(a: str, b: str) -> float:
    """Jaccard similarity of two questions or two pattern keys."""
    ta, tb = set(tokens(a)), set(tokens(b))
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


def extract_number(text: str | None) -> float | None:
    """The one figure a text states, or None when there is none or it is not clear which it is (core/answer.py)."""
    from core import answer      # answer reads text only; imported here so that this module stays free of the others
    return answer.read(text).value


def share(part: float, whole: float) -> float | None:
    """A part of a whole as a page shows it, to three places. Nothing has no share."""
    return round(part / whole, 3) if whole else None


def same_number(a: float | None, b: float | None, tolerance: float) -> bool | None:
    if a is None or b is None:
        return None
    if a == b:
        return True
    return abs(a - b) / max(abs(a), abs(b), 1e-9) <= tolerance
