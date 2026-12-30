"""Small shared helpers: time, ids, text keys."""
from __future__ import annotations

import os
import re
import uuid
from datetime import datetime, timedelta, timezone

_NOW_OVERRIDE: datetime | None = None


def now() -> datetime:
    if _NOW_OVERRIDE is not None:
        return _NOW_OVERRIDE
    env = os.environ.get("ARBITER_NOW")
    return parse_ts(env) if env else datetime.now(timezone.utc)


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
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


_STOP = set(
    "a an the what whats is are was were be been do does did show me us our my i we you tell give "
    "please can could would how much many of for in on at to by and or with from this that it "
    "total number count overall current get find list display see need want know there".split()
)


def tokens(text: str) -> list[str]:
    words = re.findall(r"[a-z][a-z0-9_]+", re.sub(r"\[[A-Z]+\]", " ", text or "").lower())      # a redaction label is not a word
    return [w[:-1] if w.endswith("s") and len(w) > 4 and not w.endswith("ss") else w for w in words if w not in _STOP]


def pattern_key(text: str) -> str:
    """Order-free signature of a question. Rewordings of one question share a key."""
    numbers = {"n" + m.replace(",", "") for m in re.findall(r"(?<![\w.])\d[\d,]*(?:\.\d+)?(?![\w])", re.sub(r"\[[A-Z]+\]", " ", text or ""))}
    return " ".join(sorted(set(tokens(text)) | numbers))


def similarity(a: str, b: str) -> float:
    """Jaccard similarity of two questions or two pattern keys."""
    ta, tb = set(tokens(a)), set(tokens(b))
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


_NUM = re.compile(r"(?<![\w.])[-+]?\$?\s?(\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)\s?(%|k\b|m\b|bn\b|million\b|billion\b|thousand\b)?", re.I)
_MULT = {"k": 1e3, "thousand": 1e3, "m": 1e6, "million": 1e6, "bn": 1e9, "billion": 1e9}


def extract_number(text: str | None) -> float | None:
    """The headline number of an answer: the first number that is not a year or a quarter."""
    if not text:
        return None
    for m in _NUM.finditer(text):
        raw, unit = m.group(1), (m.group(2) or "").lower()
        value = float(raw.replace(",", ""))
        before = text[max(0, m.start() - 2):m.start()].lower()
        if not unit and "," not in raw and "." not in raw and (1900 <= value <= 2100 or before.endswith("q")):
            continue
        if m.group(0).lstrip().startswith("-"):
            value = -value
        return value * _MULT.get(unit, 1)
    return None


def same_number(a: float | None, b: float | None, tolerance: float) -> bool | None:
    if a is None or b is None:
        return None
    if a == b:
        return True
    return abs(a - b) / max(abs(a), abs(b), 1e-9) <= tolerance
