"""The fixed shape of a finding.

Agents meet only through typed fields. A finding's value may hold numbers,
booleans, closed-list words and identifiers. It may never hold free text, so an
instruction hidden in a user's question or a tool result cannot travel from one
agent to the next.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from board.schema import SUB_CAUSES

# claim type -> {field: kind}. Kinds: num, int, bool, id, ids, enum:<a|b|c>, nums
CLAIMS: dict[str, dict[str, str]] = {
    # Reader
    "stated_expectation": {"direction": "enum:higher|lower|different|none", "expected_value": "num"},
    "no_expectation": {},
    # Verifier
    "answer_correct": {"verified_value": "num", "answer_value": "num", "route": "enum:genie_code|metric_view|second_agent|sim", "difference": "num", "tolerance": "num"},
    "answer_incorrect": {"verified_value": "num", "answer_value": "num", "route": "enum:genie_code|metric_view|second_agent|sim", "difference": "num", "tolerance": "num"},
    "answer_unverifiable": {"reason": "enum:no_route|no_number|route_failed|not_cleared"},
    # Diagnoser
    "context_cause": {"sub_cause": "enum:" + "|".join(SUB_CAUSES), "asset": "id", "experiment": "enum:access_removed|window_match|metric_match|ambiguity|status|ontology_lookup|sql_forensics|deep_dive"},
    "no_context_cause": {"experiments": "int"},
    "source_unhealthy": {"asset": "id", "check": "enum:freshness|quality|changed_just_before", "age_hours": "num"},
    "source_healthy": {"assets": "ids"},
    "dual_definition": {"metric": "id", "definitions": "int"},
    "identity_differs": {"identity": "id"},
    # One row per experiment the Diagnoser ran, whatever it showed: the trail a reviewer reads. The rules do not read it.
    "experiment": {"name": "enum:source_health|status|ambiguity|baseline|access_removed|sql_forensics|window_match|metric_match|ontology_lookup",
                   "outcome": "enum:supports|refutes|inconclusive", "points_to": "id", "subject": "id", "runs": "int", "passed": "int",
                   "value": "num", "compared_with": "num"},
    # Hunter
    "failure_region": {"tested": "int", "failed": "int", "failing_keys": "ids", "passing_keys": "ids",
                       "failing_kinds": "ids", "assets": "ids", "rounds": "int"},
    # Tracer
    "impact": {"tier": "int", "follow_ups": "int", "shared": "bool", "scheduled": "bool",
               "artifact": "bool", "notified": "bool", "similar_turns": "int"},
    "rating_split": {"teams_up": "ids", "teams_down": "ids", "ratings": "int", "follows_team_lines": "bool"},
    # Forensic: what the SQL Genie One ran actually did, against the certified definition
    "sql_diff": {"kind": "enum:source|measure|window|segment|agent|none", "expected": "id", "found": "id", "tables": "ids", "joins": "int",
                 # the whole comparison, one pair per dimension, so a reviewer sees what matched as well as what did not
                 "expected_source": "id", "found_source": "id", "expected_measure": "id", "found_measure": "id", "expected_window": "id",
                 "found_window": "id", "expected_segment": "id", "found_segment": "id", "expected_agent": "id", "found_agent": "id",
                 "aggregates": "ids", "filters": "int"},
    "sql_unavailable": {"reason": "enum:no_sql|no_definition|unparsed"},
    # Analyst: a hypothesis proposed by a hosted model and then tested on the platform
    "deep_dive": {"hypothesis": "id", "probe": "enum:recompute|compare_window|compare_neighbor|lineage_freshness|definition_lookup|rating_review|none",
                  "outcome": "enum:supports|refutes|inconclusive", "rank": "int", "model": "id"},
    # Any agent that switched itself off
    "skipped": {"reason": "enum:flag_off|budget|quiet_hours|stopped|no_identity|not_applicable|suspended|settled"},
}

_ID = re.compile(r"^[A-Za-z0-9_.:\-/ ]{0,160}$")


class FindingError(ValueError):
    pass


def _check(kind: str, name: str, v):
    if v is None:
        return
    if kind in ("num", "int"):
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise FindingError(f"{name}: expected a number")
    elif kind == "bool":
        if not isinstance(v, bool):
            raise FindingError(f"{name}: expected a boolean")
    elif kind == "id":
        if not isinstance(v, str) or not _ID.match(v):
            raise FindingError(f"{name}: expected an identifier, not free text")
    elif kind == "ids":
        if not isinstance(v, list) or any(not isinstance(x, str) or not _ID.match(x) for x in v):
            raise FindingError(f"{name}: expected a list of identifiers")
    elif kind.startswith("enum:"):
        if v not in kind[5:].split("|"):
            raise FindingError(f"{name}: {v!r} is not in the closed list")


@dataclass
class Finding:
    agent: str
    claim: str
    value: dict = field(default_factory=dict)
    evidence: list = field(default_factory=list)   # pointers: {"table": ..., "id": ...}
    confidence: float = 1.0
    cost: float = 0.0
    agent_version: str = "1"

    def validate(self) -> "Finding":
        if self.claim not in CLAIMS:
            raise FindingError(f"unknown claim type {self.claim!r}")
        shape = CLAIMS[self.claim]
        for k, v in self.value.items():
            if k not in shape:
                raise FindingError(f"{self.claim}: unexpected field {k!r}")
            _check(shape[k], k, v)
        for p in self.evidence:
            if not isinstance(p, dict) or set(p) - {"table", "id"} or any(not _ID.match(str(x)) for x in p.values()):
                raise FindingError("evidence must be pointers of the form {table, id}")
        if not 0.0 <= float(self.confidence) <= 1.0:
            raise FindingError("confidence must be between 0 and 1")
        return self
