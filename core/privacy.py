"""Redaction, hashing and the small-group floor.

Redaction runs before any text enters the analytics tier. It is pattern based
and runs inside the workspace; nothing is sent anywhere.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import re

# Words that follow "patient", "member" and so on without being a name ("member churn", "patient count").
_NOT_A_NAME = (r"(?!(?:id|ids|count|counts|number|numbers|churn|growth|total|totals|list|data|records?|volume|volumes|rate|rates|"
               r"satisfaction|retention|base|months?|days?|visits?|claims?|costs?|cost|trend|trends|mix|population|panel|segment|segments|"
               r"by|per|in|for|of|and|or|with|who|whose|that|last|this|year|level|type|types|group|groups|status|experience|"
               r"outcomes?|safety|care|acquisition|enrol\w*|enroll\w*|engagement|tenure|lifetime|value|share|portal|services?)\b)")
_WORD = r"[A-Za-z][A-Za-z'\-]+"

_PATTERNS = [
    ("EMAIL", re.compile(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+")),
    ("SSN", re.compile(r"\b\d{3}-\d{2}-\d{4}\b")),
    ("CARD", re.compile(r"(?<!\d)(?:\d{4}[ -]){3}\d{3,4}(?!\d)")),
    ("IBAN", re.compile(r"\b[A-Z]{2}\d{2}[ ]?(?:[A-Z0-9]{4}[ ]?){2,7}[A-Z0-9]{1,4}\b")),
    ("PHONE", re.compile(r"(?<!\d)(?:\+?\d{1,3}[\s.-]?)?(?:\(?\d{3}\)?[\s.-])?\d{3}[\s.-]\d{4}(?!\d)")),
    ("ID", re.compile(r"\b(?:MRN|SSN|NHS|NPI|passport|licen[cs]e|account|acct|card|member\s*(?:id|no|number)|patient\s*(?:id|no|number)|"
                      r"subscriber\s*(?:id|no|number)|claim\s*(?:id|no|number)|policy|invoice|order|customer\s*(?:id|no|number)|employee\s*(?:id|no|number))"
                      r"\s*(?:no\.?|number|id|#)?\s*[:#]?\s*(?=[A-Z0-9-]*\d)[A-Z0-9-]{3,}\b", re.I)),
    ("DOB", re.compile(r"\b(?:DOB|date of birth|born(?: on)?)\s*[:#]?\s*\d{1,4}[/-]\d{1,2}[/-]\d{1,4}\b", re.I)),
    # A name after a title or a role word, in any letter case: "patient john smith", "Dr. Garcia", "customer named Ann Lee".
    ("NAME", re.compile(r"\b(?:patient|member|customer|client|employee|subscriber|claimant|provider|doctor|nurse|dr\.?|mr\.?|mrs\.?|ms\.?|miss)\s+"
                        r"(?:named\s+|called\s+)?" + _NOT_A_NAME + _WORD + r"(?:\s+" + _NOT_A_NAME + _WORD + r")?", re.I)),
    # Two capitalised words in a row that are not at the start of the sentence: most free-standing names.
    ("NAME", re.compile(r"(?<=[a-z,] )(?!(?:" + "|".join(sorted({"Last", "This", "Next", "Year", "Month", "Quarter", "Week", "North", "South", "East", "West", "United", "New",
                         "January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December",
                         "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday", "Genie", "Databricks", "Azure", "Unity"})) + r")\b)"
                        r"[A-Z][a-z]{1,}\s+(?!(?:Q[1-4]|FY\d*|Rate|Count|Total|Revenue|Claims|Members|Cost|Score|Health|Plan|Region|Sales|Finance|Ops|Team)\b)[A-Z][a-z]{1,}\b")),
    ("NUMBER", re.compile(r"(?<![\d.,$%])\d{9,}(?![\d.,%])")),
]


def redact(text: str | None) -> str | None:
    if not text:
        return text
    out = text
    keep = _known_terms()
    for label, pattern in _PATTERNS:
        out = pattern.sub(lambda m, label=label: m.group(0) if label == "NAME" and m.group(0).lower() in keep else f"[{label}]", out)
    return out


_terms: set | None = None


def _known_terms() -> set:
    """Business terms written like names ("Medicare Advantage"), from `privacy.known_terms` in the configuration."""
    global _terms
    if _terms is None:
        try:
            from core.config import Config
            _terms = {str(t).lower() for t in (Config.load().get("privacy.known_terms") or [])}
        except Exception:
            _terms = set()
    return _terms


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


_sizes: dict = {}


def team_sizes(store, ttl: float = 600.0) -> dict[str, int]:
    """How many different people each team has, kept for ten minutes: it is read on every list of cases."""
    import time
    hit = _sizes.get(id(store))
    if hit and time.time() - hit[0] < ttl:
        return hit[1]
    people: dict[str, set] = {}
    for t in store.select("turns_redacted", columns=["team", "person_hash"]):
        people.setdefault(t["team"] or "unknown", set()).add(t["person_hash"])
    out = {k: len(v) for k, v in people.items()}
    _sizes[id(store)] = (time.time(), out)
    return out


def safe_team(store, team: str | None, minimum: int) -> str | None:
    """A team's name is shown only when the team is large enough that it cannot point at one person."""
    if not team or team == "unknown":
        return team
    return team if team_sizes(store).get(team, 0) >= minimum else "a small team"


def apply_floor(groups: list[dict], people_field: str, minimum: int) -> tuple[list[dict], int]:
    """Drop groups with fewer distinct people than the floor. Returns (kept, hidden count)."""
    kept = [g for g in groups if g.get(people_field, 0) >= minimum]
    return kept, len(groups) - len(kept)
