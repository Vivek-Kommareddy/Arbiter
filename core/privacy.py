"""Redaction, hashing and the small-group floor.

Redaction runs before any text enters the analytics tier. It is pattern based
and runs inside the workspace; nothing is sent anywhere.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import re

_PATTERNS = [
    ("EMAIL", re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")),
    ("SSN", re.compile(r"\b\d{3}-\d{2}-\d{4}\b")),
    ("PHONE", re.compile(r"(?<!\d)(?:\+?\d{1,2}[\s.-]?)?\(?\d{3}\)?[\s.-]\d{3}[\s.-]\d{4}(?!\d)")),
    ("ID", re.compile(r"\b(?:MRN|member\s*id|patient\s*id|subscriber\s*id|claim\s*id|policy)\s*[:#]?\s*[A-Z0-9-]{4,}\b", re.I)),
    ("DOB", re.compile(r"\b(?:DOB|date of birth|born(?: on)?)\s*[:#]?\s*\d{1,4}[/-]\d{1,2}[/-]\d{1,4}\b", re.I)),
    ("NAME", re.compile(r"\b(?:patient|member|dr\.?|mr\.?|mrs\.?|ms\.?)\s+(?:named\s+)?[A-Z][a-z]+(?:\s+[A-Z][a-z]+)?")),
    ("NUMBER", re.compile(r"(?<![\d.,$])\d{9,}(?![\d.,])")),
]


def redact(text: str | None) -> str | None:
    if not text:
        return text
    out = text
    for label, pattern in _PATTERNS:
        out = pattern.sub(f"[{label}]", out)
    return out


def hash_person(person: str | None, cfg) -> str | None:
    """A stable, salted hash. Analytics never see who a person is."""
    if not person:
        return None
    salt = os.environ.get(cfg.get("privacy.hash_salt_env", "ARBITER_HASH_SALT"), "")
    if not salt:
        if not cfg.sim:
            raise RuntimeError("the hashing salt is not set; refusing to hash people with an empty salt")
        salt = "invented-data-only"
    return "p_" + hmac.new(salt.encode(), person.strip().lower().encode(), hashlib.sha256).hexdigest()[:16]


def apply_floor(groups: list[dict], people_field: str, minimum: int) -> tuple[list[dict], int]:
    """Drop groups with fewer distinct people than the floor. Returns (kept, hidden count)."""
    kept = [g for g in groups if g.get(people_field, 0) >= minimum]
    return kept, len(groups) - len(kept)
